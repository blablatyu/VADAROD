"""Имитация банковского API (SIMULATED). Не связан с реальным банком и не двигает реальные деньги.

Режим сбоя задаётся MOCK_BANK_MODE: ok | timeout | reject | malformed.
Списание происходит только в режиме ok и только внутри транзакции.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from .models import Account, BankTransaction


class BankError(Exception):
    code = "BANK_ERROR"
    message = "Ошибка имитации банка."

    def __init__(self, message=None):
        super().__init__(message or self.message)
        self.message = message or self.message


class BankTimeout(BankError):
    code = "BANK_TIMEOUT"
    message = "Имитация банка не ответила вовремя. Платёж не исполнен, попробуйте позже."


class BankRejected(BankError):
    code = "PAYMENT_REJECTED"
    message = "Имитация банка отклонила платёж."


class BankMalformed(BankError):
    code = "BANK_MALFORMED_RESPONSE"
    message = "Имитация банка вернула некорректный ответ. Статус платежа не подтверждён."


class BankInsufficientFunds(BankError):
    code = "INSUFFICIENT_FUNDS"
    message = "Недостаточно средств на счёте."


class BankInvalidTarget(BankError):
    code = "INVALID_TARGET_ACCOUNT"
    message = "Счёт зачисления не найден или совпадает со счётом списания."


def _account_label(account):
    if account.name:
        return account.name
    return f"Счёт • {account.iban[-4:]}"


def execute_transfer(payment):
    """Имитирует исполнение платежа. Возвращает данные ответа банка при успехе."""
    mode = settings.MOCK_BANK_MODE
    if mode == "timeout":
        raise BankTimeout()
    if mode == "reject":
        raise BankRejected()
    if mode == "malformed":
        raise BankMalformed()

    with transaction.atomic():
        ibans = {payment.account_iban}
        if payment.kind == "INTERNAL":
            ibans.add(payment.recipient_iban)
        accounts = {
            account.iban: account
            for account in Account.objects.select_for_update()
            .filter(client_id=payment.client_id, iban__in=ibans)
            .order_by("iban")
        }
        source = accounts.get(payment.account_iban)
        if source is None or source.balance is None or source.balance < payment.amount:
            raise BankInsufficientFunds()

        target = None
        if payment.kind == "INTERNAL":
            target = accounts.get(payment.recipient_iban)
            if target is None or target.iban == source.iban:
                raise BankInvalidTarget()

        source.balance = source.balance - Decimal(payment.amount)
        source.save(update_fields=["balance"])
        BankTransaction.objects.create(
            client_id=payment.client_id,
            account_iban=payment.account_iban,
            date=payment.created_at.date(),
            counterparty_name=payment.recipient_name,
            amount=payment.amount,
            purpose=payment.purpose,
            payment_id=payment.id,
        )
        if target is not None:
            target.balance = target.balance + Decimal(payment.amount)
            target.save(update_fields=["balance"])
            BankTransaction.objects.create(
                client_id=payment.client_id,
                account_iban=target.iban,
                date=payment.created_at.date(),
                counterparty_name=_account_label(source),
                amount=payment.amount,
                direction="IN",
                purpose=payment.purpose,
                payment_id=payment.id,
            )
    return {"bank_reference": f"SIM-{uuid.uuid4().hex[:12].upper()}", "status": "Исполнен"}
