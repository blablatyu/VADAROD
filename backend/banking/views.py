from common.http import ApiError, api, json_body, ok, query_int, require_str

from . import services


@api(["GET"])
def clients(request):
    return ok({"clients": services.list_clients()})


@api(["GET"])
def accounts(request):
    return ok({"accounts": services.list_accounts(query_int(request, "client_id"))})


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


@api(["GET"])
def counterparties(request):
    client_id = query_int(request, "client_id")
    query = request.GET.get("query", "")
    return ok({"counterparties": services.search_counterparties(client_id, query)})
