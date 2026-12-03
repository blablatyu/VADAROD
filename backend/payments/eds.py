"""Демо-ЭЦП: публичный ключ на сервере, приватный ключ и подпись — в браузере.

Сервер доверяет только восстановленному из БД документу и проверенной подписи.
Клиент не может передать свой вариант документа или digest. Приватный ключ
(поле JWK ``d``) на сервер не принимается и не сохраняется.
"""

import base64
import binascii
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.db import transaction
from django.utils import timezone

from banking import services as banking
from common.http import ApiError

from .documents import canonical_json, payment_digest, payment_document
from .models import AuditEvent, PaymentEdsKey

ALGORITHM = PaymentEdsKey.ALGORITHM
_SIGNATURE_BYTES = 64
_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


def _audit(client_id, event, **detail):
    AuditEvent.objects.create(client_id=client_id, event=event, detail=detail)


def _decode_base64url(value, expected_length=None, field="значение"):
    if not isinstance(value, str) or not 1 <= len(value) <= 512 or not _BASE64URL_RE.match(value):
        raise ApiError("EDS_KEY_INVALID", f"Некорректное поле «{field}» ключа ЭЦП.", 400)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, binascii.Error) as exc:
        raise ApiError("EDS_KEY_INVALID", f"Некорректное поле «{field}» ключа ЭЦП.", 400) from exc
    if expected_length is not None and len(raw) != expected_length:
        raise ApiError("EDS_KEY_INVALID", f"Некорректная длина поля «{field}».", 400)
    return raw


def _normalize_public_jwk(raw):
    """Принимает только публичный EC P-256 ключ и проверяет, что точка на кривой."""
    if not isinstance(raw, dict):
        raise ApiError("EDS_KEY_INVALID", "Публичный ключ ЭЦП должен быть JWK-объектом.", 400)
    if raw.get("kty") != "EC" or raw.get("crv") != "P-256":
        raise ApiError("EDS_KEY_INVALID", "Поддерживается только ключ EC P-256.", 400)
    if "d" in raw:
        raise ApiError("EDS_KEY_INVALID", "Приватный ключ нельзя передавать на сервер.", 400)
    x = _decode_base64url(raw.get("x"), 32, "x")
    y = _decode_base64url(raw.get("y"), 32, "y")
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "x": base64.urlsafe_b64encode(x).decode("ascii").rstrip("="),
        "y": base64.urlsafe_b64encode(y).decode("ascii").rstrip("="),
    }
    _public_key(jwk)
    return jwk


def _public_key(jwk):
    try:
        return ec.EllipticCurvePublicNumbers(
            int.from_bytes(_decode_base64url(jwk.get("x"), 32, "x"), "big"),
            int.from_bytes(_decode_base64url(jwk.get("y"), 32, "y"), "big"),
            ec.SECP256R1(),
        ).public_key()
    except (ValueError, TypeError) as exc:
        raise ApiError("EDS_KEY_INVALID", "Публичный ключ ЭЦП некорректен.", 400) from exc


def _fingerprint(jwk):
    canonical = json.dumps(jwk, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _key_dict(key):
    return {
        "id": key.id,
        "label": key.label,
        "algorithm": key.algorithm,
        "fingerprint": key.fingerprint,
        "created_at": key.created_at.isoformat(),
        "active": key.revoked_at is None,
    }


def _active_key(client_id, key_id=None):
    keys = PaymentEdsKey.objects.filter(client_id=client_id, revoked_at__isnull=True)
    if key_id is not None:
        return keys.filter(id=key_id).first()
    return keys.order_by("-created_at").first()


def register_key(client_id, public_jwk, label="Демо-ЭЦП"):
    """Регистрирует публичный ключ. Предыдущий активный ключ клиента отзывается."""
    banking.get_client(client_id)
    jwk = _normalize_public_jwk(public_jwk)
    fingerprint = _fingerprint(jwk)
    label = (label or "").strip()[:80] or "Демо-ЭЦП"
    with transaction.atomic():
        previous = list(
            PaymentEdsKey.objects.select_for_update().filter(client_id=client_id, revoked_at__isnull=True)
        )
        now = timezone.now()
        for key in previous:
            key.revoked_at = now
            key.save(update_fields=["revoked_at"])
            _audit(
                client_id, "EDS_KEY_REVOKED", key_id=key.id, fingerprint=key.fingerprint,
                reason="replaced",
            )
        key = PaymentEdsKey.objects.create(
            client_id=client_id, label=label, algorithm=ALGORITHM,
            public_jwk=jwk, fingerprint=fingerprint,
        )
        _audit(
            client_id, "EDS_KEY_REGISTERED", key_id=key.id, fingerprint=fingerprint,
            algorithm=ALGORITHM,
        )
    return _key_dict(key)


def list_keys(client_id):
    banking.get_client(client_id)
    return [_key_dict(key) for key in PaymentEdsKey.objects.filter(client_id=client_id)]


def revoke_key(client_id, key_id):
    banking.get_client(client_id)
    with transaction.atomic():
        key = PaymentEdsKey.objects.select_for_update().filter(id=key_id, client_id=client_id).first()
        if key is None:
            raise ApiError("EDS_KEY_NOT_FOUND", "Ключ ЭЦП не найден.", 404)
        if key.revoked_at is None:
            key.revoked_at = timezone.now()
            key.save(update_fields=["revoked_at"])
            _audit(client_id, "EDS_KEY_REVOKED", key_id=key.id, fingerprint=key.fingerprint, reason="revoked")
    return _key_dict(key)


def payment_options(client_id, payment, confirmation_key, key_id=None):
    """Документ для подписи. Собирается на сервере из актуального черновика."""
    if key_id is not None and not isinstance(key_id, str):
        raise ApiError("INVALID_ARGUMENT", "Поле «key_id» должно быть строкой.", 400)
    active = _active_key(client_id, key_id) if key_id else _active_key(client_id)
    if active is None:
        if key_id:
            raise ApiError("EDS_KEY_REVOKED", "Этот ключ ЭЦП не найден или отозван. Выпустите новый.", 409)
        if PaymentEdsKey.objects.filter(client_id=client_id).exists():
            raise ApiError("EDS_KEY_REVOKED", "Ключ ЭЦП отозван. Выпустите новый ключ.", 409)
        return {"required": False}
    document = payment_document(payment, confirmation_key)
    return {
        "required": True,
        "key_id": active.id,
        "fingerprint": active.fingerprint,
        "algorithm": active.algorithm,
        "document": canonical_json(document),
        "digest_sha256": payment_digest(document).hex(),
    }


def verify_payment(payment, confirmation_key, proof):
    """Проверяет подпись до смены статуса платежа.

    Возвращает None, если у клиента никогда не было ключа ЭЦП (старый демо-режим).
    Если ключи есть, отсутствие или недействительность подписи — ошибка.
    """
    keys = PaymentEdsKey.objects.filter(client_id=payment.client_id)
    if not keys.exists():
        if proof in (None, {}, ""):
            return None
        raise ApiError("EDS_KEY_INVALID", "Ключ ЭЦП не найден. Обновите страницу.", 409)
    if not keys.filter(revoked_at__isnull=True).exists():
        # Отзыв последнего ключа не должен отключать защиту и возвращать старый демо-режим.
        raise ApiError("EDS_KEY_REVOKED", "Ключ ЭЦП отозван. Выпустите новый ключ.", 409)
    if not isinstance(proof, dict):
        raise ApiError("EDS_REQUIRED", "Подтвердите платёж демо-ЭЦП.", 403)
    key_id = proof.get("key_id")
    if not isinstance(key_id, str) or not 1 <= len(key_id) <= 40:
        raise ApiError("EDS_SIGNATURE_INVALID", "В подтверждении нет идентификатора ключа ЭЦП.", 403)
    key = keys.filter(id=key_id, revoked_at__isnull=True).first()
    if key is None:
        raise ApiError("EDS_KEY_REVOKED", "Ключ ЭЦП не найден или отозван. Выпустите новый.", 409)

    try:
        signature = _decode_base64url(proof.get("signature"), _SIGNATURE_BYTES, "signature")
    except ApiError as exc:
        raise ApiError(
            "EDS_SIGNATURE_INVALID",
            "Подпись ЭЦП некорректна. Платёж не исполнен.",
            403,
        ) from exc
    # Web Crypto возвращает подпись ECDSA как r || s; cryptography ждёт DER.
    der_signature = encode_dss_signature(
        int.from_bytes(signature[:_SIGNATURE_BYTES // 2], "big"),
        int.from_bytes(signature[_SIGNATURE_BYTES // 2:], "big"),
    )
    document = payment_document(payment, confirmation_key)
    try:
        _public_key(key.public_jwk).verify(
            der_signature, canonical_json(document).encode("utf-8"), ec.ECDSA(hashes.SHA256()),
        )
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise ApiError(
            "EDS_SIGNATURE_INVALID",
            "Подпись ЭЦП недействительна. Платёж не исполнен, проверьте реквизиты и подпишите заново.",
            403,
        ) from exc
    return {
        "key_id": key.id,
        "fingerprint": key.fingerprint,
        "algorithm": key.algorithm,
        "digest_sha256": payment_digest(document).hex(),
    }
