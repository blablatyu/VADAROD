from common.http import ApiError, api, json_body, ok, require_int, require_str

from . import services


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


@api(["GET"])
def payment_detail(request, payment_id):
    return ok(services.get_payment(payment_id, _client_id_from_request(request)))


@api(["GET"])
def payment_audit(request, payment_id):
    return ok({"events": services.payment_audit(payment_id, _client_id_from_request(request))})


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
        )
    )


@api(["POST"])
def cancel(request, payment_id):
    body = json_body(request)
    return ok(services.cancel_payment(payment_id, require_int(body, "client_id")))
