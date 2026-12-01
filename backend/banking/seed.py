import json
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from .models import Account, BankTransaction, Client, Counterparty, CounterpartyAccount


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
            for acc in item["accounts"]:
                balance = acc["balance"]
                Account.objects.create(
                    iban=acc["iban"],
                    client=client,
                    balance=Decimal(balance) if balance is not None else None,
                    note=acc.get("note", ""),
                )
            for cp_id in seed["links"].get(str(item["id"]), []):
                client.counterparties.add(Counterparty.objects.get(id=cp_id))

        for row in seed.get("history", []):
            BankTransaction.objects.create(
                client_id=row["client_id"],
                date=date.fromisoformat(row["date"]),
                counterparty_name=row["counterparty"],
                amount=Decimal(row["amount"]),
                doc_no=row["doc_no"],
                purpose=row.get("purpose", ""),
            )

    return seed
