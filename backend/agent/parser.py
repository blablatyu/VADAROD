"""Детерминированный разбор запроса (demo-режим без LLM). Возвращает типизированный intent.

Текст пользователя — недоверенные данные: результат разбора никогда не исполняется напрямую,
а проходит через реестр инструментов и серверную валидацию.
"""

import re
from decimal import Decimal, InvalidOperation

CP_ID_RE = re.compile(r"CP-\d{3}", re.IGNORECASE)
PAY_ID_RE = re.compile(r"pay_[0-9a-f]{16}", re.IGNORECASE)
NAME_RE = re.compile(r"(?:ООО|ИП|ОАО|РУП)\s+[A-Za-zА-Яа-яЁё\-]+")
AMOUNT_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?![\w])\s*(BYN|byn|бел\.?\s*руб\w*|руб\w*)?", re.IGNORECASE)


def _amount(text):
    cleaned = PAY_ID_RE.sub(" ", CP_ID_RE.sub(" ", text))
    candidates = list(AMOUNT_RE.finditer(cleaned))
    if not candidates:
        return None
    with_currency = [m for m in candidates if m.group(3)]
    m = with_currency[0] if with_currency else candidates[0]
    whole = re.sub(r"[ \u00a0]", "", m.group(1))
    frac = m.group(2) or ""
    try:
        value = Decimal(f"{whole}.{frac}" if frac else whole)
    except InvalidOperation:
        return None
    return str(value)


def _purpose(text):
    m = re.search(r"\sза\s+(.+)$", text, re.IGNORECASE)
    if not m:
        return ""
    return m.group(1).strip(" .!?")[:200]


def parse(text):
    t = (text or "").strip()
    low = t.lower()
    result = {
        "intent": "UNKNOWN",
        "amount": None,
        "currency": None,
        "counterparty_query": None,
        "counterparty_id": None,
        "uses_previous_counterparty": bool(re.search(r"\b(ему|ей|им|этому|этой|ему же)\b", low)),
        "payment_id": None,
        "purpose": "",
        "days": None,
    }
    cp = CP_ID_RE.search(t)
    if cp:
        result["counterparty_id"] = cp.group(0).upper()
    name = NAME_RE.search(t)
    if name:
        result["counterparty_query"] = name.group(0)
    pay = PAY_ID_RE.search(t)
    if pay:
        result["payment_id"] = pay.group(0)
    result["amount"] = _amount(t)
    if re.search(r"\b(byn|бел\.?\s*руб|руб)", low):
        result["currency"] = "BYN"
    result["purpose"] = _purpose(t)
    days = re.search(r"(\d+)\s*(дн|day)", low)
    if days:
        result["days"] = int(days.group(1))
    elif "неделю" in low or "недел" in low:
        result["days"] = 7

    if re.search(r"почему|причин", low) and re.search(r"отклон|ошиб|не прошл|не исполн", low):
        result["intent"] = "WHY_REJECTED"
    elif pay or (re.search(r"статус|исполнен|прошёл|прошел|выполнен", low) and re.search(r"платеж|платёж|перевод|последн", low)):
        result["intent"] = "PAYMENT_STATUS"
    elif re.search(r"сделк|договор", low):
        result["intent"] = "DEAL_UNSUPPORTED"
    elif re.search(r"календар|напомин", low):
        result["intent"] = "CALENDAR_UNSUPPORTED"
    elif re.search(r"подготов|перевед|перевод|платеж|платёж|оплат|заплат", low):
        result["intent"] = "PREPARE_PAYMENT"
    elif re.search(r"баланс|остат|сколько денег|на счетах", low):
        result["intent"] = "BALANCE"
    elif re.search(r"транзакц|операц|истори|выписк|поступ|расход|исполненн|сводк|сумм", low):
        result["intent"] = "TRANSACTIONS"
    elif re.search(r"найди|реквизит|контрагент|получател", low) or name or cp:
        result["intent"] = "FIND_COUNTERPARTY"
    elif re.search(r"помощ|что умеешь|help", low):
        result["intent"] = "HELP"
    return result
