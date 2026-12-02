import hashlib
import json
import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json,
    verify_authentication_response, verify_registration_response,
)
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorAttachment, AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

from common.http import ApiError

from .models import PaymentPasskey

_TTL = 120


def _origin(origin):
    if origin not in settings.PAYMENT_PASSKEY_ORIGINS:
        raise ApiError("PASSKEY_ORIGIN", "Откройте приложение по разрешённому адресу для ключа доступа.", 403)
    return urlsplit(origin).hostname


def _challenge(options, purpose, origin, credential_id=None):
    token = bytes_to_base64url(options.challenge)
    cache.set("passkey:" + token, (purpose, origin, options.challenge, credential_id), _TTL)
    return {"token": token, "options": json.loads(options_to_json(options))}


def _load(token, purpose, origin):
    if not isinstance(token, str) or not 1 <= len(token) <= 128:
        raise ApiError("PASSKEY_REQUIRED", "Подтвердите действие ключом доступа.", 403)
    record = cache.get("passkey:" + token)
    if not record or record[:2] != (purpose, origin):
        raise ApiError("PASSKEY_EXPIRED", "Подтверждение устарело. Повторите действие.", 409)
    return record[2:]


def registration_options(origin):
    rp_id = _origin(origin)
    if PaymentPasskey.objects.exists():
        raise ApiError("PASSKEY_ALREADY_SET", "Ключ доступа уже подключён.", 409)
    options = generate_registration_options(
        rp_id=rp_id, rp_name="Демо бизнес-банка", user_name="payment-owner",
        user_display_name="Владелец демо-стенда", timeout=_TTL * 1000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    return _challenge(options, "register", origin)


def register(origin, token, credential):
    rp_id = _origin(origin)
    challenge, _ = _load(token, "register", origin)
    if not isinstance(credential, dict):
        raise ApiError("PASSKEY_INVALID", "Устройство не подтвердило регистрацию ключа.", 403)
    try:
        result = verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, require_user_verification=True,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as exc:
        raise ApiError("PASSKEY_INVALID", "Устройство не подтвердило регистрацию ключа.", 403) from exc
    _, created = PaymentPasskey.objects.get_or_create(pk=1, defaults={
        "credential_id": result.credential_id, "public_key": result.credential_public_key,
        "sign_count": result.sign_count,
    })
    cache.delete("passkey:" + token)
    if not created:
        raise ApiError("PASSKEY_ALREADY_SET", "Ключ доступа уже подключён.", 409)


def _document(payment, key):
    fields = (
        "id", "client_id", "kind", "status", "account_iban", "counterparty_id",
        "recipient_name", "recipient_unp", "recipient_iban", "amount", "currency",
        "source_amount", "source_currency", "exchange_rate", "rate_date", "rate_source", "purpose", "updated_at",
    )
    return {**{field: str(getattr(payment, field)) for field in fields}, "confirmation_key": key}


def _digest(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")).digest()


def payment_options(origin, payment, key):
    passkey = PaymentPasskey.objects.filter(pk=1).first()
    if not passkey:
        return {"required": False}
    rp_id = _origin(origin)
    document = _document(payment, key)
    digest = _digest(document)
    options = generate_authentication_options(
        rp_id=rp_id, challenge=secrets.token_bytes(32) + digest, timeout=_TTL * 1000,
        allow_credentials=[PublicKeyCredentialDescriptor(id=bytes(passkey.credential_id))],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return {"required": True, **_challenge(options, digest, origin, bytes(passkey.credential_id))}


def verify_payment(payment, key, origin, proof):
    passkey = PaymentPasskey.objects.select_for_update().filter(pk=1).first()
    if not passkey:
        return None
    if not isinstance(proof, dict):
        raise ApiError("PASSKEY_REQUIRED", "Подтвердите платёж ключом доступа.", 403)
    rp_id = _origin(origin)
    document = _document(payment, key)
    digest = _digest(document)
    token = proof.get("token")
    challenge, credential_id = _load(token, digest, origin)
    if credential_id != bytes(passkey.credential_id):
        raise ApiError("PASSKEY_EXPIRED", "Ключ изменился. Подтвердите платёж заново.", 409)
    credential = proof.get("credential")
    if not isinstance(credential, dict):
        raise ApiError("PASSKEY_INVALID", "Устройство не подтвердило подпись платежа.", 403)
    try:
        result = verify_authentication_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, credential_public_key=bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count, require_user_verification=True,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as exc:
        raise ApiError("PASSKEY_INVALID", "Устройство не подтвердило подпись платежа.", 403) from exc
    if result.credential_id != credential_id or not cache.delete("passkey:" + token):
        raise ApiError("PASSKEY_INVALID", "Подтверждение недействительно. Повторите действие.", 403)
    passkey.sign_count = result.new_sign_count
    passkey.save(update_fields=["sign_count"])
    return {
        "document": document, "digest_sha256": digest.hex(), "origin": origin, "rp_id": rp_id,
        "challenge": token, "public_key": bytes_to_base64url(passkey.public_key), "assertion": credential,
    }
