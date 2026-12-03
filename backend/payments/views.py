from common.http import ApiError, api, json_body, ok, require_int, require_str

from . import eds, passkeys, services
from .authorization import verify_payment_password
from .models import Payment, PaymentPasskey, PaymentStatus


def _client_id_from_request(request):
    return require_int({"client_id": _to_int(request.GET.get("client_id"))}, "client_id")


def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@api(["GET", "POST"])
def payments(request):
    if request.method == "GET":
        return ok({"payments": services.list_payments(_client_id_from_request(request))})
    body = json_body(request)
    client_id = require_int(body, "client_id")
    payload = services.prepare_payment(
        client_id=client_id,
        account_iban=require_str(body, "account_iban", 34),
        counterparty_id=require_str(body, "counterparty_id", 20),
        amount_raw=body.get("amount"),
        currency=str(body.get("currency") or "").strip().upper(),
        recipient_iban=body.get("recipient_iban") or None,
        purpose=str(body.get("purpose") or "")[:200],
    )
    return ok(payload, 201)


@api(["POST"])
def transfers(request):
    body = json_body(request)
    payload = services.prepare_internal_transfer(
        client_id=require_int(body, "client_id"),
        account_iban=require_str(body, "account_iban", 34),
        target_account_iban=require_str(body, "target_account_iban", 34),
        amount_raw=body.get("amount"),
        currency=str(body.get("currency") or "").strip().upper(),
        purpose=str(body.get("purpose") or "")[:200],
    )
    return ok(payload, 201)


@api(["POST"])
def validate(request):
    body = json_body(request)
    checks, _ = services.validate_payment(
        require_int(body, "client_id"),
        require_str(body, "account_iban", 34),
        require_str(body, "counterparty_id", 20),
        body.get("amount"),
        str(body.get("currency") or "").strip().upper(),
        body.get("recipient_iban") or None,
    )
    return ok({"valid": not any(c["level"] == "error" for c in checks), "checks": checks})


@api(["GET", "PATCH"])
def payment_detail(request, payment_id):
    if request.method == "PATCH":
        body = json_body(request)
        client_id = require_int(body, "client_id")
        changes = {}
        for key in ("account_iban", "recipient_iban"):
            if key in body:
                changes[key] = require_str(body, key, 34).upper()
        if "amount" in body:
            raw = body["amount"]
            if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
                raise ApiError("INVALID_ARGUMENT", "Поле «amount» должно быть числом.", 400)
            changes["amount"] = str(raw)[:24]
        if "currency" in body:
            changes["currency"] = require_str(body, "currency", 3).upper()
        if "purpose" in body:
            purpose = body["purpose"]
            if not isinstance(purpose, str):
                raise ApiError("INVALID_ARGUMENT", "Поле «purpose» должно быть строкой.", 400)
            changes["purpose"] = purpose[:200]
        return ok(services.update_payment_draft(payment_id, client_id, **changes))
    return ok(services.get_payment(payment_id, _client_id_from_request(request)))


@api(["GET"])
def payment_audit(request, payment_id):
    return ok({"events": services.payment_audit(payment_id, _client_id_from_request(request))})


@api(["POST"])
def passkey_registration_options(request):
    verify_payment_password(json_body(request).get("payment_password"))
    return ok(passkeys.registration_options(request.headers.get("Origin")))


@api(["POST"])
def passkey_register(request):
    body = json_body(request)
    passkeys.register(request.headers.get("Origin"), body.get("token"), body.get("credential"))
    return ok({"enrolled": True}, 201)


@api(["GET"])
def passkey_status(request):
    return ok({"enrolled": PaymentPasskey.objects.exists()})


@api(["GET", "POST"])
def eds_keys(request):
    if request.method == "GET":
        return ok({"keys": eds.list_keys(_client_id_from_request(request))})
    body = json_body(request)
    label = body.get("label")
    if label is not None and not isinstance(label, str):
        raise ApiError("INVALID_ARGUMENT", "Поле «label» должно быть строкой.", 400)
    return ok({"key": eds.register_key(require_int(body, "client_id"), body.get("public_jwk"), label or "Демо-ЭЦП")}, 201)


@api(["DELETE"])
def eds_key_detail(request, key_id):
    return ok({"key": eds.revoke_key(_client_id_from_request(request), key_id)})


@api(["POST"])
def payment_eds_options(request, payment_id):
    body = json_body(request)
    client_id = require_int(body, "client_id")
    key = require_str(body, "confirmation_key", max_length=80)
    key_id = body.get("key_id")
    if key_id is not None and (not isinstance(key_id, str) or not key_id.strip()):
        raise ApiError("INVALID_ARGUMENT", "Поле «key_id» должно быть строкой.", 400)
    payment = Payment.objects.filter(pk=payment_id, client_id=client_id).first()
    if payment is None:
        raise ApiError("PAYMENT_NOT_FOUND", "Платёж не найден.", 404)
    if payment.status != PaymentStatus.AWAITING_CONFIRMATION:
        if payment.idempotency_key == key:
            return ok({"required": False})
        raise ApiError("INVALID_STATE_TRANSITION", "Этот платёж уже обработан.", 409)
    if body.get("updated_at") != payment.updated_at.isoformat():
        raise ApiError("PAYMENT_CHANGED", "Черновик изменился. Проверьте обновлённые реквизиты.", 409)
    return ok(eds.payment_options(client_id, payment, key, key_id))


@api(["POST"])
def payment_signature_options(request, payment_id):
    body = json_body(request)
    client_id = require_int(body, "client_id")
    key = require_str(body, "confirmation_key", max_length=80)
    payment = Payment.objects.filter(pk=payment_id, client_id=client_id).first()
    if payment is None:
        raise ApiError("PAYMENT_NOT_FOUND", "Платёж не найден.", 404)
    if payment.status != PaymentStatus.AWAITING_CONFIRMATION:
        # A retry returns the prior result without signing or executing again.
        if payment.idempotency_key == key:
            return ok({"required": False})
        raise ApiError("INVALID_STATE_TRANSITION", "Этот платёж уже обработан.", 409)
    if body.get("updated_at") != payment.updated_at.isoformat():
        raise ApiError("PAYMENT_CHANGED", "Черновик изменился. Проверьте обновлённые реквизиты.", 409)
    return ok(passkeys.payment_options(request.headers.get("Origin"), payment, key))


@api(["POST"])
def confirm(request, payment_id):
    body = json_body(request)
    key = request.headers.get("Idempotency-Key", "").strip()
    return ok(
        services.confirm_payment(
            payment_id,
            require_int(body, "client_id"),
            key,
            body.get("confirmed"),
            origin=request.headers.get("Origin"),
            passkey_proof=body.get("passkey_proof"),
            eds_proof=body.get("eds_proof"),
        )
    )


@api(["POST"])
def cancel(request, payment_id):
    body = json_body(request)
    return ok(services.cancel_payment(payment_id, require_int(body, "client_id")))
