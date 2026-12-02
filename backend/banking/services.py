
from common.http import ApiError, money
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from uuid import uuid4
from decimal import Decimal
import re

from .models import Account, BankTransaction, Client, Counterparty, CounterpartyAccount


def get_client(client_id):
    try:
        return Client.objects.get(id=client_id)
    except (Client.DoesNotExist, ValueError, TypeError):
        raise ApiError("CLIENT_NOT_FOUND", "Клиент не найден.", 404)


def list_clients():
    return [{"id": c.id, "name": c.name} for c in Client.objects.all()]


def primary_account_iban(client):
    configured = (client.primary_account_iban or "").strip()
    if configured and client.accounts.filter(iban=configured).exists():
        return configured
    return client.accounts.order_by("iban").values_list("iban", flat=True).first() or ""


def account_display_name(account, primary_iban):
    custom = (account.name or "").strip()
    if custom:
        return custom
    if account.iban == primary_iban:
        return "Основной счёт"
    return f"Счёт • {account.iban[-4:]}"


def account_dict(acc, primary_iban=None):
    primary = primary_account_iban(acc.client) if primary_iban is None else primary_iban
    return {
        "iban": acc.iban,
        "client_id": acc.client_id,
        "name": acc.name,
        "display_name": account_display_name(acc, primary),
        "is_primary": acc.iban == primary,
        "balance": money(acc.balance),
        "currency": settings.DEMO_CURRENCY,
        "note": acc.note,
        "simulated": True,
    }


def list_accounts(client_id):
    client = get_client(client_id)
    primary = primary_account_iban(client)
    return [account_dict(a, primary) for a in client.accounts.all()]


def get_balance(client_id, iban):
    try:
        acc = Account.objects.get(client_id=client_id, iban=iban)
    except Account.DoesNotExist:
        raise ApiError("ACCOUNT_NOT_FOUND", "Счёт не найден.", 404)
    primary = primary_account_iban(acc.client)
    return {
        "accountNumber": acc.iban,
        "clientId": acc.client_id,
        "balance": money(acc.balance),
        "currency": settings.DEMO_CURRENCY,
        "name": acc.name,
        "display_name": account_display_name(acc, primary),
        "is_primary": acc.iban == primary,
        "note": acc.note,
        "simulated": True,
    }


@transaction.atomic
def update_account_settings(client_id, iban, name=None, is_primary=None):
    """Меняет название счёта и основной счёт профиля. Баланс и реквизиты не затрагиваются."""
    try:
        client = Client.objects.select_for_update().get(pk=client_id)
    except (Client.DoesNotExist, ValueError, TypeError):
        raise ApiError("CLIENT_NOT_FOUND", "Клиент не найден.", 404)
    account = Account.objects.select_for_update().filter(client=client, iban=iban).first()
    if account is None:
        raise ApiError("ACCOUNT_NOT_FOUND", "Счёт не найден.", 404)
    if name is not None:
        if not isinstance(name, str) or len(name) > 80 or re.search(r"[\x00-\x1f\x7f]", name):
            raise ApiError(
                "INVALID_ACCOUNT_NAME",
                "Название счёта должно быть текстом до 80 символов без переносов строк.",
                400,
            )
        account.name = name.strip()
        account.save(update_fields=["name"])
    if is_primary is not None:
        if not isinstance(is_primary, bool):
            raise ApiError("INVALID_ARGUMENT", "Признак основного счёта должен быть включён или выключен.", 400)
        if is_primary:
            client.primary_account_iban = account.iban
        elif client.primary_account_iban == account.iban:
            client.primary_account_iban = ""
        client.save(update_fields=["primary_account_iban"])
    return account_dict(account, primary_account_iban(client))


def list_transactions(client_id, date_from=None, date_to=None, limit=50, query=None, direction=None,
                      transaction_id=None, exact_counterparty=False, transfers_only=False):
    get_client(client_id)
    if settings.MOCK_BANK_READ_MODE == "error":
        raise ApiError("BANK_READ_UNAVAILABLE", "Демо-банк временно не может открыть историю.", 500)
    qs = BankTransaction.objects.filter(client_id=client_id)
    if transaction_id is not None:
        qs = qs.filter(pk=transaction_id)
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    if query:
        qs = qs.filter(counterparty_name=query) if exact_counterparty else qs.filter(counterparty_name__icontains=query)
    if direction:
        qs = qs.filter(direction=direction)
    if transfers_only:
        # Импортированные платёжные документы имеют числовой номер и не имеют payment_id.
        qs = qs.filter(~Q(payment_id="") | Q(doc_no__regex=r"^[0-9]+$", direction="OUT"))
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


def create_demo_contact(client_id, name, unp, iban):
    if not 2 <= len(name) <= 120 or not re.fullmatch(r"[0-9]{9}", unp) or not re.fullmatch(r"BY[0-9]{2}[A-Z0-9]{24}", iban):
        raise ApiError(
            "INVALID_CONTACT",
            "Укажите имя, УНП из девяти цифр и белорусский IBAN из 28 символов, начинающийся с BY.",
        )
    client = get_client(client_id)
    existing = CounterpartyAccount.objects.select_related("counterparty").filter(iban=iban).first()
    if existing is not None:
        contact = existing.counterparty
        if contact.owner_id == client_id and contact.archived_at is not None:
            with transaction.atomic():
                contact.archived_at = None
                contact.name = name
                contact.unp = unp
                contact.save(update_fields=["archived_at", "name", "unp"])
                client.counterparties.add(contact)
            return contact
        raise ApiError("CONTACT_EXISTS", "Счёт уже есть в демо-справочнике. Найдите контакт по названию.", 409)
    try:
        with transaction.atomic():
            contact = Counterparty.objects.create(id=f"CT-{uuid4().hex[:16]}", owner=client, name=name, unp=unp)
            CounterpartyAccount.objects.create(counterparty=contact, iban=iban)
            client.counterparties.add(contact)
    except IntegrityError as exc:
        raise ApiError("CONTACT_EXISTS", "Счёт уже есть в демо-справочнике. Найдите контакт по названию.", 409) from exc
    return contact


def _contact_name(value):
    value = value.casefold().replace("ё", "е")
    return re.sub(r"^(?:ооо|оао|зао|ип|руп|уп|одо)\s+", "", value).strip(' «»"')


def recipient_accounts(counterparty, client_id):
    return counterparty.accounts.filter(Q(owner__isnull=True) | Q(owner_id=client_id))


def add_demo_contact_account(client_id, contact_id, iban):
    if not re.fullmatch(r"BY[0-9]{2}[A-Z0-9]{24}", iban):
        raise ApiError("INVALID_CONTACT", "Введите белорусский демо-IBAN из 28 символов, начинающийся с BY.")
    contact = get_client(client_id).counterparties.filter(pk=contact_id).first()
    if contact is None:
        raise ApiError("CONTACT_NOT_FOUND", "Контакт не найден в справочнике профиля.", 404)
    try:
        with transaction.atomic():
            if not recipient_accounts(contact, client_id).filter(iban=iban).exists():
                CounterpartyAccount.objects.get_or_create(counterparty=contact, owner_id=client_id, iban=iban)
    except IntegrityError as exc:
        raise ApiError("CONTACT_EXISTS", "Этот IBAN уже принадлежит другой записи.", 409) from exc


def _active_payment_id(client_id, contact_id):
    from payments.models import Payment, PaymentStatus

    return (
        Payment.objects.filter(
            client_id=client_id,
            counterparty_id=contact_id,
            status__in=[PaymentStatus.AWAITING_CONFIRMATION, PaymentStatus.PROCESSING],
        )
        .values_list("id", flat=True)
        .first()
    )


@transaction.atomic
def delete_demo_contact(client_id, contact_id):
    """Убирает контакт из справочника профиля, не затрагивая чужие данные и историю платежей."""
    client = get_client(client_id)
    contact = Counterparty.objects.select_for_update().filter(pk=contact_id).first()
    linked = contact is not None and client.counterparties.filter(pk=contact_id).exists()
    if contact is None or (contact.owner_id is not None and contact.owner_id != client_id):
        raise ApiError("CONTACT_NOT_FOUND", "Контакт не найден в справочнике профиля.", 404)
    if contact.owner_id is None and not linked:
        raise ApiError("CONTACT_NOT_FOUND", "Контакт не найден в справочнике профиля.", 404)

    active_payment = _active_payment_id(client_id, contact_id)
    if active_payment:
        raise ApiError(
            "CONTACT_HAS_ACTIVE_PAYMENT",
            f"Сначала подтвердите или отмените черновик {active_payment}. После этого контакт можно удалить.",
            409,
        )

    if contact.owner_id is None:
        # Общий демо-справочник: удаляем только связь с профилем, запись банка остаётся.
        client.counterparties.remove(contact)
        return {
            "id": contact.pk,
            "name": contact.name,
            "removed": True,
            "deleted": False,
            "scope": "directory",
        }

    client.counterparties.remove(contact)
    if contact.archived_at is None:
        contact.archived_at = timezone.now()
        contact.save(update_fields=["archived_at"])
    return {
        "id": contact.pk,
        "name": contact.name,
        "removed": True,
        "deleted": True,
        "scope": "private",
    }


def search_counterparties(client_id, query="", linked_only=False):
    client = get_client(client_id)
    linked_ids = set(client.counterparties.values_list("id", flat=True))
    qs = Counterparty.objects.filter(
        Q(owner__isnull=True) | Q(owner_id=client_id), archived_at__isnull=True,
    ).prefetch_related("accounts")
    if linked_only:
        qs = qs.filter(pk__in=linked_ids)
    if query:
        q = query.strip().lower()
        candidates = list(qs)
        name = _contact_name(query)
        exact = [c for c in candidates if q == c.id.lower() or (name and name == _contact_name(c.name))
                 or q == c.unp or (c.id in linked_ids and q == _demo_phone(c.id))]
        qs = exact or [c for c in candidates if name and name in _contact_name(c.name)]
        if not qs and len(name) >= 4 and name[-1] in "еуы":
            qs = [c for c in candidates if _contact_name(c.name) == name[:-1] + "а"]
        if not qs and len(name) >= 5 and name.endswith("ой"):
            qs = [c for c in candidates if _contact_name(c.name) == name[:-2] + "а"]
    else:
        qs = list(qs)
    return [
        {
            "id": c.id,
            "name": c.name,
            "unp": c.unp,
            "accounts": [a.iban for a in recipient_accounts(c, client_id)],
            "linked": c.id in linked_ids,
            "private": c.owner_id is not None,
            "demo_phone": _demo_phone(c.id) if c.id in linked_ids else "",
            "bank": "ОАО «СБЕР БАНК» Г.МИНСК",
            "bic": "BPSBBY2X",
        }
        for c in qs
    ]

