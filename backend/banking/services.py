
from common.http import ApiError, money
from django.conf import settings
from django.db import transaction
from decimal import Decimal
import re

from .models import Account, BankTransaction, Client, Counterparty


def get_client(client_id):
    try:
        return Client.objects.get(id=client_id)
    except (Client.DoesNotExist, ValueError, TypeError):
        raise ApiError("CLIENT_NOT_FOUND", "Клиент не найден.", 404)


def list_clients():
    return [{"id": c.id, "name": c.name} for c in Client.objects.all()]


def account_dict(acc):
    return {
        "iban": acc.iban,
        "client_id": acc.client_id,
        "balance": money(acc.balance),
        "currency": settings.DEMO_CURRENCY,
        "note": acc.note,
        "simulated": True,
    }


def list_accounts(client_id):
    client = get_client(client_id)
    return [account_dict(a) for a in client.accounts.all()]


def get_balance(client_id, iban):
    try:
        acc = Account.objects.get(client_id=client_id, iban=iban)
    except Account.DoesNotExist:
        raise ApiError("ACCOUNT_NOT_FOUND", "Счёт не найден.", 404)
    return {
        "accountNumber": acc.iban,
        "clientId": acc.client_id,
        "balance": money(acc.balance),
        "note": acc.note,
        "simulated": True,
    }


def list_transactions(client_id, date_from=None, date_to=None, limit=50, query=None, direction=None):
    get_client(client_id)
    qs = BankTransaction.objects.filter(client_id=client_id)
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    if query:
        qs = qs.filter(counterparty_name__icontains=query)
    if direction:
        qs = qs.filter(direction=direction)
    return [
        {
            "id": t.id,
            "date": t.date.isoformat(),
            "counterparty": t.counterparty_name,
            "amount": money(t.amount),
            "currency": settings.DEMO_CURRENCY,
            "direction": t.direction,
            "status": t.status,
            "doc_no": t.doc_no,
            "purpose": t.purpose,
            "payment_id": t.payment_id,
        }
        for t in qs[:limit]
    ]


def latest_payment_date(client_id):
    return BankTransaction.objects.filter(client_id=client_id).exclude(payment_id="").values_list("date", flat=True).first()


@transaction.atomic
def set_demo_balance(client_id, iban, value):
    if not re.fullmatch(r"[0-9]{1,16}(?:[.,][0-9]{1,2})?", value):
        raise ApiError("INVALID_BALANCE", "Введите неотрицательный остаток с точностью до двух знаков.", 400)
    account = Account.objects.select_for_update().filter(client_id=client_id, iban=iban).first()
    if account is None:
        raise ApiError("ACCOUNT_NOT_FOUND", "Счёт не найден.", 404)
    account.balance = Decimal(value.replace(",", "."))
    account.save(update_fields=["balance"])
    return account_dict(account)


def _demo_phone(counterparty_id):
    suffix = counterparty_id.removeprefix("CP-")
    return f"+3750000{suffix.zfill(5)}" if suffix.isascii() and suffix.isdigit() else ""


def search_counterparties(client_id, query=""):
    client = get_client(client_id)
    linked_ids = set(client.counterparties.values_list("id", flat=True))
    qs = Counterparty.objects.prefetch_related("accounts")
    if query:
        q = query.strip().lower()
        qs = [c for c in qs if q in c.id.lower() or q in c.name.lower() or q == c.unp
              or (c.id in linked_ids and q == _demo_phone(c.id))]
    else:
        qs = list(qs)
    return [
        {
            "id": c.id,
            "name": c.name,
            "unp": c.unp,
            "accounts": [a.iban for a in c.accounts.all()],
            "linked": c.id in linked_ids,
            "demo_phone": _demo_phone(c.id) if c.id in linked_ids else "",
            "bank": "ОАО «СБЕР БАНК» Г.МИНСК",
            "bic": "BPSBBY2X",
        }
        for c in qs
    ]

