import json
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from .models import Account, BankTransaction, Client, Counterparty, CounterpartyAccount


def _transaction_fields(row):
    return {
        "date": date.fromisoformat(row["date"]),
        "counterparty_name": row["counterparty"],
        "amount": Decimal(row["amount"]),
        "direction": row.get("direction", "OUT"),
        "purpose": row.get("purpose", ""),
    }


@transaction.atomic
def append_demo_history():
    with open(settings.DEMO_SEED_PATH, encoding="utf-8") as fh:
        seed = json.load(fh)
    count = 0
    for row in seed["history"]:
        if row["doc_no"].startswith("DEMO-HISTORY-") and Client.objects.filter(pk=row["client_id"]).exists():
            _, created = BankTransaction.objects.get_or_create(
                client_id=row["client_id"], doc_no=row["doc_no"], defaults=_transaction_fields(row),
            )
            count += created
    return count + _append_year_history()


def _append_year_history():
    anchor = date.fromisoformat(settings.DEMO_TODAY)
    count = 0
    for client in Client.objects.all():
        names = list(client.counterparties.values_list("name", flat=True)) or ["ООО Сервис", "ООО Торг"]
        account = client.accounts.filter(balance__isnull=False).first()
        for month in range(12):
            for index, (direction, purpose) in enumerate((
                ("IN", "Оплата от покупателя"), ("OUT", "Закупка материалов"), ("OUT", "Обслуживание оборудования"),
            )):
                _, created = BankTransaction.objects.get_or_create(
                    client=client, doc_no=f"DEMO-YEAR-{client.pk}-{month}-{index}",
                    defaults={
                        "account_iban": account.iban if account else "",
                        "date": anchor - timedelta(days=14 + month * 31 + index * 3),
                        "counterparty_name": names[(month + index) % len(names)],
                        "amount": Decimal(12000 + (client.pk * 6217 + month * 3571 + index * 9973) % 320000) / 100,
                        "direction": direction,
                        "purpose": purpose,
                    },
                )
                count += created
    return count


def load_seed(path=None):
    """Пересоздаёт синтетические демо-данные банка из JSON. Данные не реальные."""
    with open(path or settings.DEMO_SEED_PATH, encoding="utf-8") as fh:
        seed = json.load(fh)

    with transaction.atomic():
        BankTransaction.objects.all().delete()
        Account.objects.all().delete()
        Client.objects.all().delete()
        CounterpartyAccount.objects.all().delete()
        Counterparty.objects.all().delete()

        for cp in seed["counterparties"]:
            counterparty = Counterparty.objects.create(id=cp["id"], name=cp["name"], unp=cp["unp"])
            for iban in cp["accounts"]:
                CounterpartyAccount.objects.create(counterparty=counterparty, iban=iban)

        for item in seed["clients"]:
            client = Client.objects.create(id=item["id"], name=item["name"])
            account_ibans = []
            for acc in item["accounts"]:
                balance = acc["balance"]
                Account.objects.create(
                    iban=acc["iban"],
                    client=client,
                    balance=Decimal(balance) if balance is not None else None,
                    note=acc.get("note", ""),
                    name=acc.get("name", ""),
                )
                account_ibans.append(acc["iban"])
            if account_ibans:
                client.primary_account_iban = account_ibans[0]
                client.save(update_fields=["primary_account_iban"])
            for cp_id in seed["links"].get(str(item["id"]), []):
                client.counterparties.add(Counterparty.objects.get(id=cp_id))

        for row in seed.get("history", []):
            BankTransaction.objects.create(
                client_id=row["client_id"],
                doc_no=row["doc_no"],
                **_transaction_fields(row),
            )
        if path is None:
            _append_year_history()

    return seed
