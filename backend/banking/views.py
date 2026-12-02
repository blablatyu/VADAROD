from common.http import ApiError, api, json_body, ok, query_int, require_str

from . import rates, services


@api(["GET"])
def currency_rates(request):
    raw = request.GET.get("currency") or request.GET.get("currencies")
    currencies = [code.strip().upper() for code in raw.split(",") if code.strip()] if raw else None
    return ok(rates.get_rates(currencies))


@api(["GET"])
def clients(request):
    return ok({"clients": services.list_clients()})


@api(["GET"])
def accounts(request):
    return ok({"accounts": services.list_accounts(query_int(request, "client_id"))})


@api(["PATCH"])
def account_detail(request, iban):
    data = json_body(request)
    client_id = query_int(request, "client_id")
    unknown = sorted(set(data) - {"name", "is_primary"})
    if unknown:
        raise ApiError("INVALID_ARGUMENT", f"Неизвестные поля счёта: {', '.join(unknown)}.", 400)
    if "name" not in data and "is_primary" not in data:
        raise ApiError("INVALID_ARGUMENT", "Укажите название или признак основного счёта.", 400)
    if "name" in data and not isinstance(data["name"], str):
        raise ApiError("INVALID_ACCOUNT_NAME", "Название счёта должно быть текстом.", 400)
    if "is_primary" in data and not isinstance(data["is_primary"], bool):
        raise ApiError("INVALID_ARGUMENT", "Признак основного счёта должен быть включён или выключен.", 400)
    return ok(services.update_account_settings(
        client_id, iban, name=data.get("name"), is_primary=data.get("is_primary"),
    ))


@api(["GET", "PATCH"])
def balance(request, iban):
    client_id = query_int(request, "client_id")
    if request.method == "PATCH":
        return ok(services.set_demo_balance(client_id, iban, require_str(json_body(request), "balance", max_length=20)))
    return ok(services.get_balance(client_id, iban))


@api(["GET"])
def transactions(request):
    client_id = query_int(request, "client_id")
    try:
        limit = int(request.GET.get("limit", 50))
    except ValueError:
        limit = 0
    if not 1 <= limit <= 200:
        raise ApiError("INVALID_ARGUMENT", "Укажите лимит от 1 до 200.", 400)
    return ok(
        {
            "transactions": services.list_transactions(
                client_id,
                date_from=request.GET.get("date_from") or None,
                date_to=request.GET.get("date_to") or None,
                limit=limit,
            ),
            "note": "Исполненные операции демо-данных и платежи этой сессии. Не полная выписка по счёту.",
        }
    )


@api(["GET", "POST"])
def counterparties(request):
    client_id = query_int(request, "client_id")
    if request.method == "POST":
        data = json_body(request)
        iban = require_str(data, "iban", max_length=28).upper()
        if "contact_id" in data:
            services.add_demo_contact_account(client_id, require_str(data, "contact_id", max_length=20), iban)
        else:
            services.create_demo_contact(client_id, require_str(data, "name", max_length=120),
                                         require_str(data, "unp", max_length=9), iban)
        return ok({"saved": True})
    query = request.GET.get("query", "")
    return ok({"counterparties": services.search_counterparties(client_id, query)})


@api(["DELETE"])
def counterparty_detail(request, contact_id):
    return ok(services.delete_demo_contact(query_int(request, "client_id"), contact_id))
