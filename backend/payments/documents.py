"""Каноническое представление платежа для криптографической подписи.

Один и тот же документ используется ключом доступа (WebAuthn) и демо-ЭЦП.
Подпись привязана к ключу идемпотентности и updated_at: любое изменение
черновика после подписания делает её недействительной.
"""

import hashlib
import json


def _value(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def payment_document(payment, confirmation_key):
    fields = (
        "id", "client_id", "kind", "status", "account_iban", "counterparty_id",
        "recipient_name", "recipient_unp", "recipient_iban", "amount", "currency",
        "source_amount", "source_currency", "exchange_rate", "rate_date", "rate_source",
        "purpose", "updated_at",
    )
    return {
        **{field: _value(getattr(payment, field)) for field in fields},
        "confirmation_key": confirmation_key,
    }


def canonical_json(document):
    return json.dumps(document, sort_keys=True, ensure_ascii=False)


def payment_digest(document):
    return hashlib.sha256(canonical_json(document).encode("utf-8")).digest()
