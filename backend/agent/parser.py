"""Детерминированный разбор запроса (demo-режим без LLM). Возвращает типизированный intent.

Текст пользователя — недоверенные данные: результат разбора никогда не исполняется напрямую,
а проходит через реестр инструментов и серверную валидацию.
"""

import re
from decimal import Decimal, InvalidOperation

CP_ID_RE = re.compile(r"CP-\d{3}", re.IGNORECASE)
PAY_ID_RE = re.compile(r"pay_[0-9a-f]{16}", re.IGNORECASE)
IBAN_RE = re.compile(r"\bBY\d{2}[A-Z0-9]{24}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<!\d)(?:\+375|375|8[ -]?0)[ ()-]*\d{2}[ ()-]*\d{3}[ -]*\d{2}[ -]*\d{2}(?!\d)")

LEGAL_FORMS = r"ООО|ОАО|ЗАО|ПАО|РУП|УП|ОДО|ИП"
# «ООО Альфа», «ооо «Альфа»», «РУП Минскэнерго». Одно слово после организационной формы,
# потому что следующий токен часто предлог («ООО Альфа на 450»).
NAME_RE = re.compile(
    rf"\b(?:{LEGAL_FORMS})(?:\s+|(?=[«\"']))[«\"']?([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9\-]*)",
    re.IGNORECASE,
)
QUOTED_RE = re.compile(r"[«\"']([A-Za-zА-Яа-яЁё0-9][^»\"']{1,40})[»\"']")
MONEY_SUFFIX = r"BYN|RUB|USD|EUR|PLN|CNY|GBP|₽|€|\$|бел\.?\s*руб\w*|руб\w*|[рp]"
AMOUNT_RE = re.compile(
    rf"(?<![\w.,])([-−]?(?:\d{{1,3}}(?:[ \u00a0\u202f]\d{{3}})+|\d+))(?:[.,](\d+))?"
    rf"(?:\s*({MONEY_SUFFIX})(?!\w)|(?!\w|[.,]\d))",
    re.IGNORECASE,
)

# Слова, которые не могут быть названием контрагента в свободной формулировке.
STOPWORDS = {
    # команды
    "переведи", "перевести", "переведите", "перевод", "перечисли", "перечислить",
    "оплати", "оплатить", "оплата", "оплачу", "заплати", "заплатить", "оплач",
    "сделай", "сделать", "подготовь", "подготовить", "отправь", "отправить",
    "скинь", "закинь", "создай", "создать", "найди", "найти", "покажи", "показать",
    "посмотри", "проверь", "проверить", "узнай", "скажи",
    # банковские сущности
    "платеж", "платежа", "платежей", "платежи", "перевода", "реквизиты", "реквизит",
    "документ", "документа", "поручение", "черновик", "номеру", "номер", "телефон", "телефона",
    "счет", "счета", "счетов", "карту", "карта", "деньги", "денег", "сумму", "сумма",
    "баланс", "остаток", "остатки", "операции", "операций", "транзакции", "транзакций",
    "историю", "история", "выписку", "выписка", "статус", "статуса", "договор",
    # уточнения/частицы
    "последний", "последнего", "последние", "последних", "прошлый", "прошлой",
    "текущий", "текущего", "мне", "ему", "ей", "им", "этому", "этой", "этих",
    "пожалуйста", "можно", "нужно", "надо", "плиз", "пожалуйсто",
    # валюта и время
    "рубль", "рублей", "рубля", "руб", "рублях", "byn", "бел", "копеек",
    "сегодня", "завтра", "вчера", "сейчас", "срочно", "неделю", "недели",
    "дней", "дня", "день", "месяц", "месяца", "год", "года",
    # служебные
    "на", "за", "в", "во", "от", "для", "с", "со", "по", "из", "об", "о",
}


def _norm(text):
    """Нормализация для сравнений: регистр и «ё» → «е» (иначе «не прошёл» не ловится)."""
    return (text or "").strip().lower().replace("ё", "е")


def _amount(text):
    text = PHONE_RE.sub(" ", text)
    cleaned = IBAN_RE.sub(" ", PAY_ID_RE.sub(" ", CP_ID_RE.sub(" ", text)))
    cleaned = re.sub(r"\bУНП\s*\d{9}\b", " ", cleaned, flags=re.IGNORECASE)
    candidates = list(AMOUNT_RE.finditer(cleaned))
    if not candidates:
        return None
    with_currency = [m for m in candidates if m.group(3)]
    m = with_currency[0] if with_currency else candidates[0]
    whole = re.sub(r"\s", "", m.group(1)).replace("−", "-")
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
    value = m.group(1).strip(" .!?")[:200]
    # «за последние 7 дней» — это период, а не назначение платежа.
    if re.match(r"(последн|прошл|этот|текущ|\d)", _norm(value)):
        return ""
    return value


def _bare_name(text):
    """Название получателя без организационной формы: «оплати альфа 100» → «альфа».

    Берём слова из части до «за <назначение>», отбрасываем числа, валюту и служебные слова.
    """
    head = re.split(r"\sза\s", text, maxsplit=1, flags=re.IGNORECASE)[0]
    head = IBAN_RE.sub(" ", PAY_ID_RE.sub(" ", CP_ID_RE.sub(" ", head)))
    head = AMOUNT_RE.sub(" ", head)
    head = re.sub(r"\d+(?:[.,]\d+)?", " ", head)
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-]{2,}", head)
    keep = [w for w in tokens if _norm(w) not in STOPWORDS]
    return " ".join(keep) or None


def parse(text):
    t = (text or "").strip()
    low = _norm(t)
    result = {
        "intent": "UNKNOWN",
        "amount": None,
        "currency": None,
        "counterparty_query": None,
        "counterparty_id": None,
        "uses_previous_counterparty": bool(
            re.search(r"\b(ему|ей|им|этому|этой|ему же|ей же)\b", low)
        ),
        "payment_id": None,
        "purpose": "",
        "days": None,
    }

    cp = CP_ID_RE.search(t)
    if cp:
        result["counterparty_id"] = cp.group(0).upper()
    quoted = QUOTED_RE.search(t)
    name = NAME_RE.search(t)
    if quoted:
        result["counterparty_query"] = quoted.group(1).strip()
    elif name:
        result["counterparty_query"] = name.group(0).strip()
    pay = PAY_ID_RE.search(t)
    if pay:
        result["payment_id"] = pay.group(0)
    iban = IBAN_RE.search(t)
    if iban:
        result["recipient_iban"] = iban.group(0).upper()
    result["amount"] = _amount(t)
    phone = PHONE_RE.search(t)
    if phone:
        result["counterparty_query"] = "+375" + re.sub(r"\D", "", phone.group())[-9:]
    currency = re.search(r"(?<![^\W\d_])(BYN|RUB|USD|EUR|PLN|CNY|GBP)(?!\w)", t, re.IGNORECASE)
    if currency:
        result["currency"] = currency.group(1).upper()
    elif re.search(r"₽|российск\w*\s+руб", low):
        result["currency"] = "RUB"
    elif "$" in t:
        result["currency"] = "USD"
    elif "€" in t:
        result["currency"] = "EUR"
    elif re.search(r"\bбел(?:орусск\w*)?\.?\s*руб", low):
        result["currency"] = "BYN"
    result["purpose"] = _purpose(t)
    days = re.search(r"(\d+)\s*(дн|day)", low)
    if days:
        result["days"] = int(days.group(1))
    elif "неделю" in low or "недел" in low:
        result["days"] = 7
    elif re.search(r"\b(?:год|12 месяцев)\b", low):
        result["days"] = 365
    elif re.search(r"\b(?:месяц|30 суток)\b", low):
        result["days"] = 30

    if re.search(r"\bконтакты\b|\bсписок получателей\b|\bкому (?:могу |можно )?перевести\b", low):
        result["intent"] = "CONTACTS"
    elif re.search(r"почему|причин", low) and re.search(
        r"отклон|отказ|ошиб|не прош|не исполн|не удал|заблок|лимит", low
    ):
        result["intent"] = "WHY_REJECTED"
    elif re.search(r"почему|объясни|как (?:ты )?посчитал", low):
        result["intent"] = "EXPLAIN"
    elif pay or re.search(r"статус", low) or (
        re.search(r"исполнен|прош|выполнен", low)
        and re.search(r"платеж|перевод|последн", low)
    ):
        result["intent"] = "PAYMENT_STATUS"
    elif re.search(r"сделк|договор", low):
        result["intent"] = "DEAL_UNSUPPORTED"
    elif re.search(r"календар|напомн", low):
        result["intent"] = "CALENDAR_UNSUPPORTED"
    elif re.search(r"прогноз|хватит|достаточн|сколько останется|остат\w*\s+через", low):
        result["intent"] = "FORECAST"
        if days and not re.search(r"\d[.,\d ]*\s*(?:byn|руб)", low):
            result["amount"] = None
    elif re.search(r"повтор", low) and re.search(r"платеж|перевод|оплат", low):
        result["intent"] = "REPEAT_PAYMENT"
    elif re.search(r"операц|транзакц|истори|выписк", low) or (
        re.search(r"найди|покажи|последн", low) and re.search(r"платеж|перевод", low)
    ):
        result["intent"] = "TRANSACTIONS"
    elif re.search(
        r"подготов|перевед|перевод|перечисл|платеж|оплат|заплат|оплач|отправ|скинь|закин",
        low,
    ):
        result["intent"] = "PREPARE_PAYMENT"
    elif re.search(r"баланс|остат|сколько денег|на счет|счетах|сколько у меня", low):
        result["intent"] = "BALANCE"
    elif re.search(
        r"транзакц|операц|истори|выписк|поступ|расход|приход|движен|исполненн|сводк",
        low,
    ):
        result["intent"] = "TRANSACTIONS"
    elif re.search(r"найди|найти|реквизит|контрагент|получател|кто такой", low) or name or cp or phone:
        result["intent"] = "FIND_COUNTERPARTY"
    elif re.search(r"помощ|помоч|помог|поможет|умеешь|что можешь|кто ты|справк|help|команд", low):
        result["intent"] = "HELP"
    elif re.search(r"привет|здравств|добрый (день|вечер)|доброе утро|хай|hello|hi", low):
        result["intent"] = "GREETING"

    if result["intent"] in ("FIND_COUNTERPARTY", "PREPARE_PAYMENT") and not result["counterparty_query"]:
        result["counterparty_query"] = _bare_name(t)
    if result["intent"] in {"FIND_COUNTERPARTY", "PREPARE_PAYMENT", "REPEAT_PAYMENT", "TRANSACTIONS"}:
        unp = re.search(r"\bУНП\s*(\d{9})\b", t, re.IGNORECASE)
        if unp:
            result["counterparty_query"] = unp.group(1)
    if result["intent"] not in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"}:
        result["purpose"] = ""

    return result
