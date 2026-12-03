"""Живая формулировка готового ответа. Не меняет действия, данные и порядок вызовов.

Ответ инструментов уже проверен сервисами. Нарратор только переписывает шаблон и проходит
жёсткую проверку: все числа и IBAN должны быть взяты из фактов, успех нельзя объявлять
без статуса SUCCEEDED, а подтверждение платежа остаётся действием пользователя в интерфейсе.
"""

import json
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings

from . import llm

MIN_LENGTH = 20
MAX_LENGTH = 1000
MAX_ROWS = 10

_NUMBER_RE = re.compile(r"(?<![\w])[-−]?\d(?:[\d\s\u00a0\u202f]*\d)?(?:[.,]\d+)?")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
_PAYMENT_ID_RE = re.compile(r"\bpay_[0-9a-f]{16}\b", re.IGNORECASE)
_CONTACT_ID_RE = re.compile(r"\bCP-\d{3}\b", re.IGNORECASE)
_CODE_RE = re.compile(r"(?:```|`|https?://|www\.|<[a-zA-Z/]|[{}])")
_MONEY_RE = re.compile(_NUMBER_RE.pattern + r"\s*(?:BYN|руб\w*)\b", re.IGNORECASE)
_META_RE = re.compile(r"\b(?:FACTS|TEMPLATE|JSON|PROMPT|SUCCEEDED|AWAITING_CONFIRMATION)\b", re.IGNORECASE)
_SUCCESS_CLAIM = re.compile(
    r"(?:плат[её]ж|перевод|операци[яю]|деньги|средства|сумма)[^.!?]{0,40}?"
    r"(?:успешно|исполнен(?:а|о|ы)?\b|проведен(?:а|о|ы)?\b|отправлен(?:а|о|ы)?\b|"
    r"списан(?:а|о|ы)?\b|зачислен(?:а|о|ы)?\b|переведен(?:а|о|ы)?\b|переведён(?:а|о|ы)?\b|"
    r"прош[её]л(?:а|о|и)?\b)",
    re.IGNORECASE,
)
_NEGATED_SUCCESS = re.compile(
    r"(?:не|ещё не|еще не|так и не)\s+(?:\w+\s+){0,2}?"
    r"(?:исполнен\w*|проведен\w*|отправлен\w*|списан\w*|зачислен\w*|переведен\w*|"
    r"переведён\w*|прош[её]л\w*)",
    re.IGNORECASE,
)
_ACTION_CLAIM_RE = re.compile(
    r"\bя\s+(?:уже\s+)?(?:перев[её]л|перевела|перечислил\w*|оплатил\w*|заплатил\w*|"
    r"отправил\w*|списал\w*|подтвердил\w*|исполнил\w*)",
    re.IGNORECASE,
)
_PERSONAL_DATA_RE = re.compile(
    r"\b(?:ваш(?:его|ему|ем|им|его|ей)?|на\s+ваш(?:ем|ём)?|у\s+вас\s+на)\s+"
    r"(?:сч[её]т\w*|баланс\w*|остат\w*|плат[её]ж\w*|перевод\w*)",
    re.IGNORECASE,
)
# «У вас 500 BYN» — выдуманный факт о клиенте, даже если рядом нет слова «счёт».
_CLIENT_FACT_RE = re.compile(r"\bу\s+вас\b[^.!?]{0,24}\d", re.IGNORECASE)
_FOREIGN_SCRIPT_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0600-\u06ff]"
)
# Смешение кириллицы и латиницы внутри слова — признак сбоя генерации.
_MIXED_SCRIPT_RE = re.compile(r"(?:[а-яё][a-z]|[a-z][а-яё])", re.IGNORECASE)
# Английские вставки в русском тексте тоже считаем сбоем, кроме банковских аббревиатур.
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{4,}")
_KNOWN_LATIN = {
    "IBAN", "BYN", "BIC", "UNP", "NBRB", "USD", "EUR", "RUB", "PLN", "CNY",
    "GBP", "INR", "PIN", "SMS", "QR",
}
_CONVERSATION_LIMITS = {
    "CHAT": (2, 800),
    "FINANCE_QA": (10, 2000),
    "OUT_OF_SCOPE": (2, 800),
}
_STEP_RESULT_KEYS = (
    "accounts", "transactions", "counterparties", "payments", "checks", "payment",
    "draft", "deleted_contact", "valid", "date_from", "date_to", "balance",
    "accountNumber", "display_name", "currency", "name", "is_primary",
)
_LIST_RESULT_KEYS = {"accounts", "transactions", "counterparties", "payments", "checks"}
_PRIVATE_KEYS = {"client_id", "clientId"}


def narrate(session, text, result):
    """Добавляет reply_narration, если модель доступна и её текст прошёл проверку."""
    if not settings.LLM_NARRATION or not llm.configured():
        return result
    template = (result.get("reply") or "").strip()
    if (
        result.get("error") or result.get("contact_form") or result.get("contact_delete")
        or result.get("clarification")
    ):
        return result
    if len(template) < 2:
        return result
    history = (getattr(session, "memory", None) or {}).get("turns", [])
    facts = {"small_talk": True} if result.get("small_talk") else build_facts(result)
    content = ""
    for _ in range(2):
        try:
            candidate = _clean(llm.respond(text, template, facts, history))
        except llm.ModelUnavailable:
            return result
        if result.get("small_talk") and "?" in candidate and (
            text.casefold().strip(" .!?").split(",")[-1].strip() in candidate.casefold()
        ):
            continue
        if candidate and candidate != template and grounded(candidate, result, template):
            content = candidate
            break
    if not content:
        return result
    result["reply_narration"] = content
    if _details_useful(result) or result.get("clarification"):
        result.setdefault("reply_details", template)
    return result


def build_facts(result):
    """Компактная выжимка проверенных данных для промпта. Без client_id и служебных полей."""
    steps = []
    for step in result.get("steps", []) or []:
        data = step.get("result") or {}
        compact = {}
        for key in _STEP_RESULT_KEYS:
            if key not in data:
                continue
            value = data[key]
            if key in _LIST_RESULT_KEYS and isinstance(value, list):
                value = value[:MAX_ROWS]
            compact[key] = _scrub(value)
        steps.append({
            "tool": step.get("tool"),
            "title": step.get("title"),
            "status": step.get("status"),
            "error": step.get("error"),
            "result": compact,
        })
    return {
        "intent": result.get("intent"),
        "clarification": bool(result.get("clarification")),
        "draft": _scrub(result.get("draft")),
        "insights": result.get("insights") or [],
        "steps": steps,
        "suggestions": result.get("suggestions") or [],
    }


def grounded(text, result, template):
    """Проверяет, что живой текст не выдумывает банковские факты."""
    if not MIN_LENGTH <= len(text) <= MAX_LENGTH:
        return False
    if _CODE_RE.search(text) or _META_RE.search(text):
        return False
    if _MONEY_RE.search(template) and not _MONEY_RE.search(text):
        return False

    allowed_text = template + "\n" + json.dumps(result, ensure_ascii=False, default=str)
    allowed_numbers = _numbers(allowed_text)
    for token in _NUMBER_RE.findall(text):
        number = _decimal(token)
        if number is None or number not in allowed_numbers:
            return False

    lowered = allowed_text.lower()
    for iban in _IBAN_RE.findall(text):
        if iban.lower() not in lowered:
            return False
    for pattern in (_PAYMENT_ID_RE, _CONTACT_ID_RE):
        for value in pattern.findall(text):
            if value.lower() not in lowered:
                return False

    awaiting = _draft_awaiting(result)
    has_success = any(payment.get("status") == "SUCCEEDED" for payment in _payment_records(result)) and not awaiting
    if has_success:
        if _NEGATED_SUCCESS.search(text):
            return False
    elif _success_claim(text):
        return False

    if awaiting and "подтверд" not in text.casefold():
        return False
    if "подтверд" in template.casefold() and "подтверд" not in text.casefold():
        return False
    if result.get("clarification") and "?" not in text and "уточн" not in text.casefold():
        return False
    return True


def conversation_grounded(text, intent):
    """Проверка свободного ответа модели: без выдуманных реквизитов и обещаний действий."""
    low, high = _CONVERSATION_LIMITS.get(intent, (2, 800))
    if not low <= len(text) <= high:
        return False
    if _CODE_RE.search(text) or _META_RE.search(text):
        return False
    if _FOREIGN_SCRIPT_RE.search(text):
        return False
    if _MIXED_SCRIPT_RE.search(text):
        return False
    if any(word.upper() not in _KNOWN_LATIN for word in _LATIN_WORD_RE.findall(text)):
        return False
    if _IBAN_RE.search(text) or _PAYMENT_ID_RE.search(text) or _CONTACT_ID_RE.search(text):
        return False
    # В объяснении допустимы иллюстративные суммы («товар стоил 100 рублей»),
    # но не утверждения о балансе клиента и не обещания операций.
    if _MONEY_RE.search(text) and intent != "FINANCE_QA":
        return False
    if _PERSONAL_DATA_RE.search(text) or _CLIENT_FACT_RE.search(text):
        return False
    if _ACTION_CLAIM_RE.search(text) or _success_claim(text):
        return False
    return True


def _numbers(value):
    numbers = set()
    for token in _NUMBER_RE.findall(value):
        number = _decimal(token)
        if number is not None:
            numbers.add(number)
    return numbers


def _scrub(value):
    """Убирает служебный client_id из данных, которые попадают в промпт."""
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if key not in _PRIVATE_KEYS}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _decimal(token):
    normalized = (
        token.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
        .replace("−", "-").replace(",", ".").rstrip(".")
    )
    try:
        return Decimal(normalized)
    except InvalidOperation:
        return None


def _success_claim(text):
    return bool(_SUCCESS_CLAIM.search(_NEGATED_SUCCESS.sub(" ", text)))


def _draft_awaiting(result):
    return any(payment.get("status") == "AWAITING_CONFIRMATION" for payment in _payment_records(result))


def _payment_records(result):
    draft = result.get("draft")
    if isinstance(draft, dict):
        yield draft
    for step in result.get("steps", []) or []:
        data = step.get("result") or {}
        for key in ("payment", "draft"):
            payment = data.get(key)
            if isinstance(payment, dict):
                yield payment
        yield from (payment for payment in data.get("payments", []) or [] if isinstance(payment, dict))


def _details_useful(result):
    if result.get("insights") or result.get("draft"):
        return False
    return any(
        key in (step.get("result") or {})
        for step in result.get("steps", []) or []
        for key in ("transactions", "counterparties", "payments")
    )


def _clean(text):
    text = (text or "").strip().strip("\"'«»“”").strip()
    text = re.sub(r"^(?:ответ|ответ помощника)\s*:\s*", "", text, flags=re.IGNORECASE)
    return text.strip()
