"""Бизнес-правила платежей. Деньги — только Decimal. Списание возможно только через confirm_payment."""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from banking import gateway, rates, services as banking
from banking.gateway import BankError
from banking.models import Account, BankTransaction, Counterparty
from common.http import ApiError, money

from . import eds
from .models import ALLOWED_TRANSITIONS, AuditEvent, Payment, PaymentKind, PaymentStatus
from .passkeys import verify_payment as verify_passkey_payment

ACTIVE_STATUSES = [PaymentStatus.AWAITING_CONFIRMATION, PaymentStatus.PROCESSING, PaymentStatus.SUCCEEDED]


def audit(client_id, event, payment=None, **detail):
    AuditEvent.objects.create(client_id=client_id, payment=payment, event=event, detail=detail)


def transition(payment, new_status):
    if new_status not in ALLOWED_TRANSITIONS[PaymentStatus(payment.status)]:
        raise ApiError(
            "INVALID_STATE_TRANSITION",
            f"Переход {payment.status} → {new_status} недопустим.",
            409,
        )
    payment.status = new_status


def parse_amount(raw):
    try:
        value = Decimal(str(raw).replace(",", ".").replace(" ", ""))
    except (InvalidOperation, ValueError):
        raise ApiError("INVALID_AMOUNT", "Сумма должна быть числом.", 400)
    if not value.is_finite() or value <= 0:
        raise ApiError("INVALID_AMOUNT", "Сумма должна быть больше нуля.", 400)
    if value.adjusted() > 15:
        raise ApiError("INVALID_AMOUNT", "Сумма превышает допустимую длину.", 400)
    if value != value.quantize(Decimal("0.01")):
        raise ApiError("INVALID_AMOUNT", "Сумма не может содержать больше двух знаков после запятой.", 400)
    return value


def _check(code, level, message):
    return {"code": code, "level": level, "message": message}


def validate_payment(client_id, account_iban, counterparty_id, amount_raw, currency, recipient_iban=None, purpose="",
                     exclude_payment_id=None):
    """Проверяет черновик на сервере. Ничего не сохраняет и не списывает.

    Возвращает (checks, context). Если есть level == 'error', платёж создавать нельзя.
    """
    checks = []
    client = banking.get_client(client_id)
    requested_currency = (currency or settings.DEMO_CURRENCY).upper()

    try:
        source_amount = parse_amount(amount_raw)
    except ApiError as exc:
        return [_check(exc.code, "error", exc.message)], {}

    conversion = None
    amount = source_amount
    if requested_currency != settings.DEMO_CURRENCY:
        try:
            conversion = rates.convert_to_byn(source_amount, requested_currency)
        except ApiError as exc:
            return [_check(exc.code, "error", exc.message)], {}
        amount = conversion["amount"]
        checks.append(_check(
            "AMOUNT_OK", "ok",
            f"{money(source_amount)} {requested_currency} = {money(amount)} {settings.DEMO_CURRENCY} "
            f"по курсу НБРБ {format(conversion['exchange_rate'].normalize(), 'f')} "
            f"на {conversion['rate_date'].isoformat()}.",
        ))
    else:
        checks.append(_check("AMOUNT_OK", "ok", f"Сумма {money(amount)} {requested_currency} корректна."))
    if amount > settings.PAYMENT_LIMIT:
        checks.append(_check("LIMIT_EXCEEDED", "error", f"Сумма превышает лимит демо-платежа {money(settings.PAYMENT_LIMIT)} {settings.DEMO_CURRENCY}."))

    account = Account.objects.filter(iban=account_iban, client=client).first()
    if account is None:
        checks.append(_check("INVALID_ACCOUNT", "error", "Счёт не найден среди счетов клиента."))
    elif account.balance is None:
        checks.append(_check("ACCOUNT_UNAVAILABLE", "error", "По счёту нет данных об остатке. Проверьте счёт."))
    else:
        if account.balance < amount:
            shortfall = amount - account.balance
            checks.append(_check("INSUFFICIENT_FUNDS", "error", f"Недостаточно средств: остаток {money(account.balance)}, не хватает {money(shortfall)} {settings.DEMO_CURRENCY}."))
        else:
            checks.append(_check("BALANCE_OK", "ok", f"Остаток {money(account.balance)} {settings.DEMO_CURRENCY} покрывает платёж."))
        if account.note:
            checks.append(_check("ACCOUNT_NOTE", "warn", account.note))

    counterparty = Counterparty.objects.prefetch_related("accounts").filter(
        id=counterparty_id, archived_at__isnull=True,
    ).first()
    recipient = None
    if counterparty is None:
        checks.append(_check("COUNTERPARTY_NOT_FOUND", "error", "Получатель не найден в справочнике. Реквизиты не подставлены."))
    else:
        if not client.counterparties.filter(id=counterparty.id).exists():
            checks.append(_check("COUNTERPARTY_NOT_LINKED", "error", f"{counterparty.name} не привязан к клиенту."))
        cp_ifaces = [a.iban for a in banking.recipient_accounts(counterparty, client_id)]
        if not cp_ifaces:
            checks.append(_check("RECIPIENT_ACCOUNT_UNAVAILABLE", "error", "У получателя нет счёта в справочнике."))
        elif recipient_iban is None and len(cp_ifaces) > 1:
            checks.append(_check("RECIPIENT_ACCOUNT_REQUIRED", "error", "У получателя несколько счетов. Уточните, на какой перевести."))
        elif recipient_iban is not None and recipient_iban not in cp_ifaces:
            checks.append(_check("COUNTERPARTY_ACCOUNT_MISMATCH", "error", "Указанный счёт не относится к этому получателю."))
        else:
            recipient_iban = recipient_iban or cp_ifaces[0]
            checks.append(_check("RECIPIENT_OK", "ok", f"Получатель {counterparty.name}, УНП {counterparty.unp}."))
            recipient = {"name": counterparty.name, "unp": counterparty.unp, "iban": recipient_iban}

        since = timezone.now() - timedelta(days=7)
        similar = Payment.objects.filter(
            client=client, counterparty=counterparty, amount=amount, status__in=ACTIVE_STATUSES, created_at__gte=since
        )
        if exclude_payment_id:
            similar = similar.exclude(pk=exclude_payment_id)
        dup = similar.exists() or BankTransaction.objects.filter(
            client=client, counterparty_name=counterparty.name, amount=amount
        ).exists()
        if dup:
            checks.append(_check("DUPLICATE_WARNING", "warn", f"Похожий платёж {money(amount)} {settings.DEMO_CURRENCY} этому получателю уже есть. Проверьте, что это не дубль."))

    ctx = {
        "amount": amount,
        "source_amount": conversion["source_amount"] if conversion else None,
        "source_currency": conversion["source_currency"] if conversion else "",
        "exchange_rate": conversion["exchange_rate"] if conversion else None,
        "rate_date": conversion["rate_date"] if conversion else None,
        "rate_source": conversion["rate_source"] if conversion else "",
        "client": client,
        "account": account,
        "counterparty": counterparty,
        "recipient": recipient,
        "purpose": purpose,
    }
    return checks, ctx


def validate_internal_transfer(client_id, account_iban, target_account_iban, amount_raw, currency, purpose="",
                               exclude_payment_id=None):
    """Проверяет перевод между счетами клиента. Ничего не сохраняет и не списывает."""
    checks = []
    client = banking.get_client(client_id)
    currency = (currency or settings.DEMO_CURRENCY).upper()

    try:
        amount = parse_amount(amount_raw)
    except ApiError as exc:
        return [_check(exc.code, "error", exc.message)], {}
    checks.append(_check("AMOUNT_OK", "ok", f"Сумма {money(amount)} {currency} корректна."))

    if currency != settings.DEMO_CURRENCY:
        checks.append(_check(
            "UNSUPPORTED_CURRENCY", "error",
            f"Валюта {currency} не поддерживается. Доступна {settings.DEMO_CURRENCY}.",
        ))
    if amount > settings.PAYMENT_LIMIT:
        checks.append(_check(
            "LIMIT_EXCEEDED", "error",
            f"Сумма превышает лимит демо-перевода {money(settings.PAYMENT_LIMIT)} {settings.DEMO_CURRENCY}.",
        ))

    source = Account.objects.filter(iban=account_iban, client=client).first()
    target = Account.objects.filter(iban=target_account_iban, client=client).first()

    if source is None:
        checks.append(_check("INVALID_ACCOUNT", "error", "Счёт списания не найден среди счетов клиента."))
    elif source.balance is None:
        checks.append(_check("ACCOUNT_UNAVAILABLE", "error", "По счёту списания нет данных об остатке."))
    else:
        if source.balance < amount:
            shortfall = amount - source.balance
            checks.append(_check(
                "INSUFFICIENT_FUNDS", "error",
                f"Недостаточно средств: остаток {money(source.balance)}, не хватает {money(shortfall)} {settings.DEMO_CURRENCY}.",
            ))
        else:
            checks.append(_check("BALANCE_OK", "ok", f"Остаток {money(source.balance)} {settings.DEMO_CURRENCY} покрывает перевод."))
        if source.note:
            checks.append(_check("ACCOUNT_NOTE", "warn", source.note))

    if target is None:
        checks.append(_check("INVALID_TARGET_ACCOUNT", "error", "Счёт зачисления не найден среди счетов клиента."))
    elif source is not None and target.iban == source.iban:
        checks.append(_check("SAME_ACCOUNT", "error", "Счёт списания и счёт зачисления должны различаться."))
    else:
        checks.append(_check(
            "TARGET_ACCOUNT_OK", "ok",
            f"Зачисление на счёт {banking.account_display_name(target, banking.primary_account_iban(client))}.",
        ))
        if target.note:
            checks.append(_check("TARGET_ACCOUNT_NOTE", "warn", target.note))

    if source is not None and target is not None and source.iban != target.iban:
        since = timezone.now() - timedelta(days=7)
        similar = Payment.objects.filter(
            client=client,
            kind=PaymentKind.INTERNAL,
            account_iban=source.iban,
            recipient_iban=target.iban,
            amount=amount,
            status__in=ACTIVE_STATUSES,
            created_at__gte=since,
        )
        if exclude_payment_id:
            similar = similar.exclude(pk=exclude_payment_id)
        if similar.exists():
            checks.append(_check(
                "DUPLICATE_WARNING", "warn",
                f"Похожий перевод {money(amount)} {settings.DEMO_CURRENCY} между этими счетами уже есть. Проверьте, что это не дубль.",
            ))

    ctx = {
        "amount": amount,
        "client": client,
        "account": source,
        "target": target,
        "purpose": purpose,
    }
    return checks, ctx


def _payment_dict(p, checks=None):
    data = {
        "id": p.id,
        "status": p.status,
        "status_label": PaymentStatus(p.status).label,
        "client_id": p.client_id,
        "kind": p.kind,
        "account_iban": p.account_iban,
        "counterparty_id": p.counterparty_id,
        "recipient_name": p.recipient_name,
        "recipient_unp": p.recipient_unp,
        "recipient_iban": p.recipient_iban,
        "amount": money(p.amount),
        "currency": p.currency,
        "source_amount": money(p.source_amount) if p.source_amount is not None else None,
        "source_currency": p.source_currency,
        "exchange_rate": format(p.exchange_rate, "f") if p.exchange_rate is not None else None,
        "rate_date": p.rate_date.isoformat() if p.rate_date else None,
        "rate_source": p.rate_source,
        "purpose": p.purpose,
        "bank_reference": p.bank_reference,
        "error_code": p.error_code,
        "error_message": p.error_message,
        "created_at": p.created_at.isoformat(),
        "updated_at": p.updated_at.isoformat(),
        "simulated": True,
    }
    if checks is not None:
        data["checks"] = checks
    return data


def prepare_payment(client_id, account_iban, counterparty_id, amount_raw, currency, recipient_iban=None, purpose=""):
    """Создаёт черновик и переводит его в AWAITING_CONFIRMATION. Деньги не списывает."""
    currency = (currency or settings.DEMO_CURRENCY).upper()
    checks, ctx = validate_payment(client_id, account_iban, counterparty_id, amount_raw, currency, recipient_iban, purpose)
    errors = [c for c in checks if c["level"] == "error"]
    if errors:
        first = errors[0]
        raise ApiError(first["code"], first["message"], 422)

    with transaction.atomic():
        payment = Payment(
            client_id=client_id,
            account_iban=account_iban,
            kind=PaymentKind.EXTERNAL,
            counterparty=ctx["counterparty"],
            recipient_name=ctx["recipient"]["name"],
            recipient_unp=ctx["recipient"]["unp"],
            recipient_iban=ctx["recipient"]["iban"],
            amount=ctx["amount"],
            currency=settings.DEMO_CURRENCY,
            source_amount=ctx["source_amount"],
            source_currency=ctx["source_currency"],
            exchange_rate=ctx["exchange_rate"],
            rate_date=ctx["rate_date"],
            rate_source=ctx["rate_source"],
            purpose=purpose or "",
            status=PaymentStatus.DRAFT,
        )
        payment.save()
        audit(
            client_id, "PAYMENT_PREPARED", payment, amount=money(payment.amount),
            currency=payment.currency, source_amount=money(ctx["source_amount"]) if ctx["source_amount"] else None,
            source_currency=ctx["source_currency"], exchange_rate=format(ctx["exchange_rate"], "f") if ctx["exchange_rate"] else None,
            rate_date=ctx["rate_date"].isoformat() if ctx["rate_date"] else None,
            counterparty_id=counterparty_id,
        )
        transition(payment, PaymentStatus.AWAITING_CONFIRMATION)
        payment.save(update_fields=["status", "updated_at"])
        audit(client_id, "AWAITING_CONFIRMATION", payment)
    return _payment_dict(payment, checks)


def prepare_internal_transfer(client_id, account_iban, target_account_iban, amount_raw, currency, purpose=""):
    """Создаёт черновик перевода между своими счетами. Деньги не списывает."""
    currency = (currency or settings.DEMO_CURRENCY).upper()
    checks, ctx = validate_internal_transfer(
        client_id, account_iban, target_account_iban, amount_raw, currency, purpose,
    )
    errors = [c for c in checks if c["level"] == "error"]
    if errors:
        first = errors[0]
        raise ApiError(first["code"], first["message"], 422)

    target = ctx["target"]
    target_name = banking.account_display_name(target, banking.primary_account_iban(ctx["client"]))
    with transaction.atomic():
        payment = Payment(
            client_id=client_id,
            account_iban=account_iban,
            kind=PaymentKind.INTERNAL,
            counterparty=None,
            recipient_name=target_name,
            recipient_unp="",
            recipient_iban=target.iban,
            amount=ctx["amount"],
            currency=currency,
            purpose=purpose or "Перевод между своими счетами",
            status=PaymentStatus.DRAFT,
        )
        payment.save()
        audit(
            client_id, "PAYMENT_PREPARED", payment,
            amount=money(payment.amount), kind=PaymentKind.INTERNAL, target_account_iban=target.iban,
        )
        transition(payment, PaymentStatus.AWAITING_CONFIRMATION)
        payment.save(update_fields=["status", "updated_at"])
        audit(client_id, "AWAITING_CONFIRMATION", payment)
    return _payment_dict(payment, checks)


EDITABLE_FIELDS = ("account_iban", "amount", "currency", "purpose", "recipient_iban")


def update_payment_draft(payment_id, client_id, **changes):
    """Меняет черновик до подтверждения. Повторно проверяет данные и не списывает деньги."""
    unknown = set(changes) - set(EDITABLE_FIELDS)
    if unknown:
        raise ApiError("INVALID_ARGUMENT", f"Нельзя изменить поля: {', '.join(sorted(unknown))}.", 400)
    changes = {key: value for key, value in changes.items() if value is not None}
    if not changes:
        raise ApiError("INVALID_ARGUMENT", "Укажите хотя бы одно изменение черновика.", 400)

    with transaction.atomic():
        payment = _get_payment(payment_id, client_id, lock=True)
        if payment.status != PaymentStatus.AWAITING_CONFIRMATION:
            raise ApiError(
                "PAYMENT_NOT_EDITABLE",
                f"Черновик в статусе «{PaymentStatus(payment.status).label}» больше нельзя изменить.",
                409,
            )

        before = {
            "account_iban": payment.account_iban,
            "amount": money(payment.amount),
            "currency": payment.currency,
            "source_amount": money(payment.source_amount) if payment.source_amount is not None else None,
            "source_currency": payment.source_currency,
            "purpose": payment.purpose,
            "recipient_iban": payment.recipient_iban,
        }
        account_iban = changes.get("account_iban", payment.account_iban)
        amount_changed = "amount" in changes
        currency_changed = "currency" in changes
        # Сумму валютного черновика правим в исходной валюте, иначе «измени на 100» молча
        # превратило бы 100 USD в 100 BYN. Явно переданная валюта всегда главнее.
        implied_currency = payment.source_currency if amount_changed else payment.currency
        currency = (changes.get("currency") or implied_currency or settings.DEMO_CURRENCY).upper()
        amount_raw = changes.get("amount", money(payment.amount))
        if currency_changed and not amount_changed:
            if currency == payment.source_currency and payment.source_amount is not None:
                amount_raw = money(payment.source_amount)
            elif currency != payment.currency:
                raise ApiError("INVALID_ARGUMENT", "Укажите сумму в новой валюте черновика.", 400)
        purpose = changes.get("purpose", payment.purpose)
        recipient_iban = changes.get("recipient_iban", payment.recipient_iban) or None

        if payment.kind == PaymentKind.INTERNAL:
            checks, ctx = validate_internal_transfer(
                client_id, account_iban, recipient_iban, amount_raw, currency,
                purpose, exclude_payment_id=payment.id,
            )
        else:
            checks, ctx = validate_payment(
                client_id, account_iban, payment.counterparty_id, amount_raw, currency, recipient_iban,
                purpose, exclude_payment_id=payment.id,
            )
        errors = [check for check in checks if check["level"] == "error"]
        if errors:
            first = errors[0]
            raise ApiError(first["code"], f"Черновик не изменён. {first['message']}", 422)

        payment.account_iban = account_iban
        payment.amount = ctx["amount"]
        payment.purpose = purpose or ""
        if payment.kind == PaymentKind.INTERNAL:
            payment.currency = currency
            payment.source_amount = None
            payment.source_currency = ""
            payment.exchange_rate = None
            payment.rate_date = None
            payment.rate_source = ""
            payment.recipient_iban = ctx["target"].iban
            payment.recipient_name = banking.account_display_name(
                ctx["target"], banking.primary_account_iban(ctx["client"]),
            )
            payment.recipient_unp = ""
        else:
            payment.currency = settings.DEMO_CURRENCY
            payment.recipient_iban = ctx["recipient"]["iban"]
            # Правка только назначения не должна пересчитывать уже показанный курс.
            if amount_changed or currency_changed:
                payment.source_amount = ctx["source_amount"]
                payment.source_currency = ctx["source_currency"]
                payment.exchange_rate = ctx["exchange_rate"]
                payment.rate_date = ctx["rate_date"]
                payment.rate_source = ctx["rate_source"]
        payment.save(update_fields=[
            "account_iban", "amount", "currency", "purpose", "recipient_iban",
            "recipient_name", "recipient_unp", "source_amount", "source_currency",
            "exchange_rate", "rate_date", "rate_source", "updated_at",
        ])
        audit(
            client_id, "PAYMENT_DRAFT_UPDATED", payment,
            before=before,
            after={
                "account_iban": payment.account_iban,
                "amount": money(payment.amount),
                "currency": payment.currency,
                "source_amount": money(payment.source_amount) if payment.source_amount is not None else None,
                "source_currency": payment.source_currency,
                "purpose": payment.purpose,
                "recipient_iban": payment.recipient_iban,
            },
        )
    return _payment_dict(payment, checks)


def confirm_payment(
    payment_id, client_id, idempotency_key, confirmed, *, origin=None, passkey_proof=None, eds_proof=None,
):
    """Исполняет платёж только после явного подтверждения, ЭЦП и с уникальным ключом идемпотентности."""
    if confirmed is not True:
        raise ApiError("CONFIRMATION_REQUIRED", "Платёж не исполнен: нужно явное подтверждение пользователя.", 400)
    if not idempotency_key or len(idempotency_key) > 80:
        raise ApiError("IDEMPOTENCY_KEY_REQUIRED", "Нужен заголовок Idempotency-Key.", 400)

    validation_failure = None
    result = None
    with transaction.atomic():
        payment = _get_payment(payment_id, client_id, lock=True)

        if payment.idempotency_key == idempotency_key:
            audit(client_id, "CONFIRM_REPLAYED", payment, idempotency_key=idempotency_key)
            return _payment_dict(payment) | {"replayed": True}

        if payment.status != PaymentStatus.AWAITING_CONFIRMATION:
            raise ApiError(
                "PAYMENT_ALREADY_CONFIRMED" if payment.idempotency_key else "INVALID_STATE_TRANSITION",
                f"Платёж в статусе «{PaymentStatus(payment.status).label}», повторное подтверждение невозможно.",
                409,
            )
        if Payment.objects.filter(idempotency_key=idempotency_key).exists():
            raise ApiError("IDEMPOTENCY_KEY_REUSED", "Ключ идемпотентности уже использован.", 409)

        # ЭЦП сильнее пароля/ключа доступа и заменяет их, если у клиента выпущен ключ.
        # Проверка идёт до любой смены статуса и списания.
        eds_signature = eds.verify_payment(payment, idempotency_key, eds_proof)
        signature = None
        if eds_signature is None:
            signature = verify_passkey_payment(payment, idempotency_key, origin, passkey_proof)
        # Остаток и лимиты могли измениться после подготовки черновика.
        if payment.kind == PaymentKind.INTERNAL:
            checks, _ = validate_internal_transfer(
                client_id, payment.account_iban, payment.recipient_iban, money(payment.amount),
                payment.currency, payment.purpose, exclude_payment_id=payment.id,
            )
        else:
            checks, _ = validate_payment(
                client_id, payment.account_iban, payment.counterparty_id, money(payment.amount),
                payment.currency, payment.recipient_iban, payment.purpose, exclude_payment_id=payment.id,
            )
        errors = [check for check in checks if check["level"] == "error"]
        if errors:
            validation_failure = errors[0]
        else:
            if eds_signature:
                audit(client_id, "PAYMENT_SIGNED_EDS", payment, **eds_signature)
            if signature:
                audit(client_id, "PAYMENT_SIGNED_WEBAUTHN", payment, **signature)
            payment.idempotency_key = idempotency_key
            transition(payment, PaymentStatus.PROCESSING)
            payment.save(update_fields=["status", "idempotency_key", "updated_at"])
            audit(client_id, "CONFIRMED_PROCESSING", payment)

            try:
                bank_result = gateway.execute_transfer(payment)
                if not bank_result.get("bank_reference") or bank_result.get("status") != "Исполнен":
                    raise gateway.BankMalformed()
                transition(payment, PaymentStatus.SUCCEEDED)
                payment.bank_reference = bank_result["bank_reference"]
                audit(client_id, "BANK_SUCCEEDED", payment, bank_reference=payment.bank_reference)
            except BankError as exc:
                transition(payment, PaymentStatus.FAILED)
                payment.error_code = exc.code
                payment.error_message = exc.message
                audit(client_id, "BANK_FAILED", payment, error_code=exc.code)
            payment.save()
            result = _payment_dict(payment) | {"replayed": False}

    if validation_failure:
        audit(
            client_id, "CONFIRM_VALIDATION_FAILED", payment,
            error_code=validation_failure["code"], message=validation_failure["message"],
        )
        raise ApiError(
            validation_failure["code"],
            f"Платёж не исполнен: {validation_failure['message']}",
            422,
        )
    return result


def cancel_payment(payment_id, client_id):
    with transaction.atomic():
        payment = _get_payment(payment_id, client_id, lock=True)
        transition(payment, PaymentStatus.CANCELLED)
        payment.save(update_fields=["status", "updated_at"])
        audit(client_id, "PAYMENT_CANCELLED", payment)
    return _payment_dict(payment)


def _get_payment(payment_id, client_id, lock=False):
    qs = Payment.objects.filter(id=payment_id, client_id=client_id)
    if lock:
        qs = qs.select_for_update()
    payment = qs.first()
    if payment is None:
        raise ApiError("PAYMENT_NOT_FOUND", "Платёж не найден.", 404)
    return payment


def get_payment(payment_id, client_id):
    return _payment_dict(_get_payment(payment_id, client_id))


def list_payments(client_id, limit=50):
    banking.get_client(client_id)
    return [_payment_dict(p) for p in Payment.objects.filter(client_id=client_id)[:limit]]


def payment_audit(payment_id, client_id):
    _get_payment(payment_id, client_id)
    return [
        {"event": e.event, "detail": e.detail, "created_at": e.created_at.isoformat()}
        for e in AuditEvent.objects.filter(payment_id=payment_id)
    ]
