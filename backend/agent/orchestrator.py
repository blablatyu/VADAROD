"""Оркестратор: разбор запроса → план → последовательные вызовы инструментов → ответ по фактическим результатам.

Ответ формируется только из результатов инструментов (API/сервисов). Модель не объявляет успех сама.
"""

import re
from datetime import date
from random import choice
from decimal import Decimal
from difflib import get_close_matches

from django.conf import settings
from django.db import transaction
from banking.services import create_demo_contact

from common.http import ApiError, money
from payments.services import cancel_payment, parse_amount

from . import knowledge, llm, narration, parser, reminders
from .models import AgentToolEvent, ChatSession
from .tools import run_tool

_SUGGESTION_GROUPS = (
    (re.compile(r"контакт|получател|контрагент|кому|справочник"), (
        "Покажи контакты",
        "Добавить контакт",
        "Кому я могу отправить деньги?",
    )),
    (re.compile(r"реквизит|унп|iban"), (
        "Найди реквизиты ООО Альфа",
        "Покажи контакты",
        "Подготовь перевод",
    )),
    (re.compile(r"прогноз|через \d+ дн|хватит ли"), (
        "Оцени остаток через 14 дней",
        "Покажи последние операции",
        "Сделай сводку за месяц",
    )),
    (re.compile(r"статус|исполнен|отклон|прош[её]л"), (
        "Статус последнего платежа",
        "Покажи последние операции",
        "Подготовь перевод",
    )),
    (re.compile(r"сводк|оборот|потрат|расход|доход|прибыл"), (
        "Сделай сводку за месяц",
        "Покажи последние операции",
        "Оцени остаток через 14 дней",
    )),
    (re.compile(r"операц|истори|транзакц|выписк|списан|поступлен"), (
        "Покажи последние операции",
        "Найди последнюю операцию с ООО Альфа",
        "Сделай сводку за месяц",
    )),
    (re.compile(r"перевод|перевест|перечисл|оплат|платеж|заплат"), (
        "Подготовь перевод",
        "Покажи контакты",
        "Сколько денег на счетах?",
    )),
    (re.compile(r"лимит|ограничен|максимальн"), (
        "Какой лимит на перевод?",
        "Подготовь перевод",
        "Сколько денег на счетах?",
    )),
    (re.compile(r"комисси|тариф|стоимость|сколько стоит"), (
        "Есть ли комиссия за перевод?",
        "Подготовь перевод",
        "Покажи последние операции",
    )),
    (re.compile(r"безопас|мошенник|доверять|реальные деньги"), (
        "Это безопасно?",
        "Что ты умеешь?",
        "Подготовь перевод",
    )),
    (re.compile(r"баланс|остат|счет|деньг|денег|средств"), (
        "Сколько денег на счетах?",
        "Покажи последние операции",
        "Оцени остаток через 14 дней",
    )),
)
_DEFAULT_SUGGESTIONS = (
    ("Сколько денег на счетах?", "Покажи последние операции", "Подготовь перевод"),
    ("Кому я могу отправить деньги?", "Покажи контакты", "Оцени остаток через 14 дней"),
    ("Что ты умеешь?", "Найди реквизиты ООО Альфа", "Сделай сводку за месяц"),
)

GREETING_TEXT = (
    "Здравствуйте! Я демо-помощник бизнес-банка. Могу показать остатки и операции, "
    "найти контрагента, подготовить платёж и объяснить его статус. "
    "Платёж исполняется только после вашего подтверждения в интерфейсе."
)
OUT_OF_SCOPE_TEXT = (
    "Это вне моей роли в демо. Я помогаю с платежами, счетами, операциями и курсами: "
    "могу показать остатки, найти операцию или подготовить платёж."
)

# Интенты, которым доверяем без дополнительных банковских слов. Сюда не входят
# UNKNOWN/FOLLOW_UP и неподдержанные сценарии (сделки, календарь).
_TRUSTED_INTENTS = {
    "BALANCE", "RATES", "TRANSACTIONS", "SUMMARY", "FORECAST", "LIMITS", "FEES",
    "PREPARE_PAYMENT", "INTERNAL_TRANSFER", "REPEAT_PAYMENT", "PAYMENT_STATUS",
    "LIST_PAYMENTS", "FIND_COUNTERPARTY", "CONTACTS", "EDIT_PAYMENT", "DELETE_CONTACT",
    "EXPLAIN", "WHY_REJECTED", "HELP", "GREETING",
}
# Слова, которые однозначно уводят в другую тему. Используются только когда рядом
# нет банковского слова, поэтому «анекдот про банк» и «оплатить билет» не блокируются.
_OFF_TOPIC_RE = re.compile(
    r"\b(?:погод\w*|неб(?:о|а|у|ом|е|еса|ес|есам|есами|есах)\b|анекдот\w*|шутк\w*|стих\w*|песн\w*|космос\w*|рецепт\w*|"
    r"футбол\w*|матч\w*|фильм\w*|сериал\w*|музык\w*|президент\w*|политик\w*|"
    r"новост\w*|гороскоп\w*|праздник\w*|билет\w*|кот(?:ы|а|у|ом|е|и|ов|ам|ами|ах)?|"
    r"собак\w*|борщ\w*|кулинар\w*|спорт\w*|отдых\w*)\b",
    re.IGNORECASE,
)
_BANKING_VOCAB = (
    "банк", "платеж", "перевод", "баланс", "остаток", "счет", "карта", "деньги",
    "средства", "операция", "транзакция", "выписка", "списание", "поступление",
    "расход", "доход", "контрагент", "получатель", "реквизиты", "черновик",
    "комиссия", "тариф", "лимит", "валюта", "курс", "налог", "зарплата", "возврат",
    "кредит", "банкомат", "касса", "безопасность", "мошенник",
)

LEGAL_FORMS = {"ооо", "оао", "зао", "пао", "руп", "уп", "одо", "ип"}

DEFAULT_PERMISSIONS = {
    "contacts_create": True,
    "contacts_delete": True,
    "draft_edit": True,
}
PERMISSION_INFO = (
    (
        "contacts_create",
        "Создание контактов",
        "Ассистент предлагает карточку контакта и сохраняет её только после кнопки «Сохранить контакт».",
    ),
    (
        "contacts_delete",
        "Удаление контактов",
        "Ассистент может предложить удалить контакт из справочника, но само удаление — только по кнопке в чате.",
    ),
    (
        "draft_edit",
        "Редактирование черновика",
        "Можно изменить счёт списания, сумму, назначение или счёт получателя до подтверждения платежа.",
    ),
)
PERMISSION_TITLES = {key: title for key, title, _ in PERMISSION_INFO}


def permissions(session):
    """Возможности ассистента, выбранные в настройках профиля. Хранятся в сессии и проверяются сервером."""
    stored = (getattr(session, "memory", None) or {}).get("permissions")
    if not isinstance(stored, dict):
        stored = {}
    return {
        key: stored[key] if isinstance(stored.get(key), bool) else default
        for key, default in DEFAULT_PERMISSIONS.items()
    }


def save_permissions(session, raw):
    if raw is None:
        return permissions(session)
    if not isinstance(raw, dict):
        raise ApiError("INVALID_ARGUMENT", "Поле «permissions» должно быть объектом.", 400)
    unknown = sorted(set(raw) - set(DEFAULT_PERMISSIONS))
    if unknown:
        raise ApiError("INVALID_ARGUMENT", f"Неизвестные настройки ИИ: {', '.join(unknown)}.", 400)
    for key, value in raw.items():
        if not isinstance(value, bool):
            raise ApiError("INVALID_ARGUMENT", f"Настройка «{key}» должна быть включена или выключена.", 400)
    state = permissions(session) | raw
    session.memory = {**(session.memory or {}), "permissions": state}
    session.save(update_fields=["memory"])
    return state


def _permission_denied(key):
    return _reply(
        f"Возможность «{PERMISSION_TITLES[key]}» отключена в настройках ИИ. "
        "Включите её в разделе «Настройка ИИ», чтобы я мог помочь с этим действием."
    )


def assistant_status(session=None):
    state = permissions(session) if session is not None else dict(DEFAULT_PERMISSIONS)
    configured = llm.configured()
    return {
        "mode": "local-llm" if configured else "demo-rules",
        "llm_configured": configured,
        "provider": settings.LLM_PROVIDER if configured else "none",
        "model": settings.LLM_MODEL if configured else "",
        "currency": settings.DEMO_CURRENCY,
        "payment_limit": money(settings.PAYMENT_LIMIT),
        "confirmation_required": True,
        "permissions": state,
        "capabilities": [
            {"key": key, "title": title, "description": description, "enabled": state[key]}
            for key, title, description in PERMISSION_INFO
        ],
        "simulated": True,
    }


_ACCOUNT_NAME_STOPWORDS = {
    "карта", "карты", "карту", "карте", "картой", "картою", "счет", "счета", "счету",
    "счетом", "счете", "счетов", "счетам", "мой", "моя", "мое", "моей", "моего", "мою",
    "свой", "своя", "свое", "своей", "своего", "свою", "рубль", "рублей", "рубля", "руб",
    "byn", "бел", "на", "с", "со", "за",
    "перевод", "перевода", "переводу", "платеж", "платежа", "платежу",
    "оплата", "оплаты", "оплату", "документ", "документа", "поручение", "реквизиты",
}
_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
})
_ACCOUNT_ALIASES = {
    "виза": "visa", "визу": "visa", "визы": "visa", "визой": "visa", "визе": "visa",
    "мир": "mir", "миру": "mir", "мира": "mir", "миром": "mir", "мире": "mir",
    "мастеркард": "mastercard", "мастеркарду": "mastercard", "мастеркарда": "mastercard",
    "белкарт": "belkart", "белкарту": "belkart", "белкарта": "belkart",
}
_ACCOUNT_NAME_SUFFIXES = (
    "ами", "ями", "ого", "ому", "ыми", "ими", "ей", "ой", "ом", "ем", "ах", "ях", "ый",
    "ий", "ая", "яя", "ое", "ее", "ые", "ие", "ую", "юю", "а", "я", "у", "ю", "ы", "и", "е", "о",
)


def _account_name_forms(value):
    normalized = parser._norm(value)
    words = [
        word for word in re.findall(r"[a-zа-я0-9\-]+", normalized)
        if word not in _ACCOUNT_NAME_STOPWORDS
    ]
    if not words:
        return set()
    bases = {" ".join(words), *words}
    forms = set()
    for base in bases:
        variants = {
            base,
            base.translate(_TRANSLIT),
            _ACCOUNT_ALIASES.get(base, base),
        }
        for variant in list(variants):
            for suffix in _ACCOUNT_NAME_SUFFIXES:
                if variant.endswith(suffix) and len(variant) - len(suffix) >= 3:
                    variants.add(variant[:-len(suffix)])
                    break
        forms.update(variants)
    return {form for form in forms if form}


def _account_matches(account, query):
    normalized = parser._norm(query).strip(" .,!?;:«»\"'")
    if normalized in {"основной", "основного", "основному", "основным", "primary"}:
        if account.get("is_primary"):
            return True
    if re.fullmatch(r"\d{3,4}", normalized):
        return account["iban"].endswith(normalized)
    query_forms = _account_name_forms(normalized)
    name_forms = _account_name_forms(account.get("name") or "")
    display_forms = _account_name_forms(account.get("display_name") or "")
    return bool(query_forms & (name_forms | display_forms))


def _account_label(account):
    return f"{account.get('display_name') or 'Счёт'} (…{account['iban'][-4:]})"


def _available_accounts(accounts):
    return ", ".join(_account_label(account) for account in accounts) or "счетов нет"


def _match_accounts_by_name(accounts, query):
    matches = [account for account in accounts if _account_matches(account, query)]
    if len(matches) == 1:
        return matches[0], None
    if matches:
        names = ", ".join(_account_label(account) for account in matches)
        return None, f"Названию «{query}» соответствует несколько счетов: {names}. Уточните IBAN или последние 4 цифры."
    return None, (
        f"Счёт «{query}» не найден среди ваших счетов. Доступны: {_available_accounts(accounts)}. "
        "Для перевода внешнему получателю используйте контакт из справочника."
    )


def _account_match(accounts, intent):
    full_iban = intent.get("account_iban")
    hint = intent.get("account_hint")
    ordinal = intent.get("account_ordinal")
    name_query = intent.get("source_account_query")
    if not full_iban and not hint and not ordinal and not name_query:
        return None, None
    if full_iban:
        matches = [account for account in accounts if account["iban"] == full_iban]
        label = full_iban
    elif hint:
        matches = [account for account in accounts if account["iban"].endswith(hint)]
        label = f"…{hint}"
    elif ordinal:
        if 1 <= ordinal <= len(accounts):
            return accounts[ordinal - 1], None
        return None, f"Счёта №{ordinal} нет среди ваших счетов. Доступны: {_available_accounts(accounts)}."
    else:
        return _match_accounts_by_name(accounts, name_query)
    if len(matches) == 1:
        return matches[0], None
    if matches:
        names = ", ".join(_account_label(account) for account in matches)
        return None, f"По номеру {label} подходит несколько счетов: {names}. Уточните полный IBAN."
    return None, f"Счёт {label} не найден среди ваших счетов. Доступны: {_available_accounts(accounts)}."


def _reply(text, steps=None, draft=None, clarification=False, error=None, insights=None):
    return {
        "reply": text,
        "steps": steps or [],
        "draft": draft,
        "clarification": clarification,
        "error": error,
        "suggestions": [],
        "insights": insights or [],
        "mode": "demo-rules",
        "llm_configured": llm.configured(),
    }


def _dynamic_suggestions(session, text):
    """Подсказки под текущий запрос и состояние диалога, а не общий список."""
    pending = session.pending or {}
    awaiting = pending.get("_awaiting")
    if pending.get("intent") == "INTERNAL_TRANSFER" and awaiting:
        options = {
            "amount": ["100 BYN", "Отменить"],
            "target": ["Отменить"],
            "source": ["Отменить"],
        }
        if awaiting in options:
            return options[awaiting]
    if pending.get("intent") in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"} and awaiting:
        options = {
            "recipient": ["Покажи контакты", "Добавить контакт", "Отменить"],
            "amount": ["100 BYN", "Отменить"],
            "purpose": ["за канцтовары", "Отменить"],
            "iban": ["Покажи контакты", "Отменить"],
        }
        if awaiting in options:
            return options[awaiting]
    normalized = parser._norm(text)
    for pattern, items in _SUGGESTION_GROUPS:
        if pattern.search(normalized):
            return list(items)
    turns = (session.memory or {}).get("turns", [])
    return list(_DEFAULT_SUGGESTIONS[len(turns) % len(_DEFAULT_SUGGESTIONS)])


def _ok(step):
    return step["status"] == "ok"


def _conversion_line(item):
    """Строка конвертации для черновика, сумма которого в валюте, отличной от валюты списания."""
    if not item or not item.get("source_currency") or not item.get("source_amount"):
        return ""
    return (
        f"Конвертация: {item['source_amount']} {item['source_currency']} → "
        f"{item['amount']} {item['currency']} по курсу {item.get('rate_source') or 'НБРБ'} "
        f"{item['exchange_rate']} на {item['rate_date']}."
    )


def _balance_text(accounts_data):
    lines = []
    total = Decimal("0")
    for acc in accounts_data:
        label = acc.get("display_name") or f"Счёт • {acc['iban'][-4:]}"
        if acc["balance"] is None:
            lines.append(f"• {label} · …{acc['iban'][-4:]}: нет данных об остатке")
        else:
            total += Decimal(acc["balance"])
            lines.append(f"• {label} · …{acc['iban'][-4:]}: {acc['balance']} {settings.DEMO_CURRENCY}")
    return lines, total


def _read_balances(session, steps):
    s1 = run_tool("get_accounts", {"client_id": session.client_id}, "Получаю счета клиента")
    steps.append(s1)
    if not _ok(s1):
        return None
    accounts = []
    for acc in s1["result"]["accounts"]:
        step = run_tool("get_balance", {"client_id": session.client_id, "account_iban": acc["iban"]}, "Читаю остаток счёта")
        steps.append(step)
        balance = step["result"]["balance"] if _ok(step) else None
        accounts.append({**acc, "balance": balance})
    return accounts


def _balance_insight(accounts_data, total):
    known = [acc for acc in accounts_data if acc["balance"] is not None]
    return {
        "kind": "balances",
        "accounts": [
            {
                "iban": acc["iban"],
                "display_name": acc.get("display_name") or f"Счёт • {acc['iban'][-4:]}",
                "balance": acc["balance"],
                "currency": acc.get("currency", settings.DEMO_CURRENCY),
                "is_primary": bool(acc.get("is_primary")),
            }
            for acc in accounts_data
        ],
        "total": money(total) if known else None,
        "currency": settings.DEMO_CURRENCY,
        "known_count": len(known),
        "unknown_count": len(accounts_data) - len(known),
    }


def handle_balance(session, steps, account_hint=None, account_ordinal=None):
    accounts = _read_balances(session, steps)
    if accounts is None:
        return _reply(f"Не удалось получить счета: {steps[-1]['error']} Попробуйте ещё раз.", steps)
    if not accounts:
        return _reply("У клиента нет счетов в демо-данных.", steps)
    if account_hint:
        accounts = [account for account in accounts if account["iban"].endswith(account_hint)]
        if not accounts:
            return _reply(f"Счёт …{account_hint} не найден среди ваших счетов.", steps, clarification=True)
    elif account_ordinal is not None:
        if not 1 <= account_ordinal <= len(accounts):
            return _reply(f"Счёта №{account_ordinal} нет среди ваших счетов.", steps, clarification=True)
        accounts = [accounts[account_ordinal - 1]]
    lines, total = _balance_text(accounts)
    if all(acc["balance"] is None for acc in accounts):
        return _reply("Остатки по счетам недоступны. Попробуйте ещё раз чуть позже.", steps)
    if len(accounts) == 1:
        account = accounts[0]
        text = (
            f"{account.get('display_name') or 'Счёт'} · …{account['iban'][-4:]}: "
            f"{account['balance']} {settings.DEMO_CURRENCY}."
        )
    else:
        text = (
            "Остатки по счетам (данные имитации банка):\n" + "\n".join(lines)
            + f"\n\nИтого по счетам с данными: {money(total)} {settings.DEMO_CURRENCY}."
        )
    return _reply(text, steps, insights=[_balance_insight(accounts, total)])


def _rate_value(value):
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (TypeError, ValueError, ArithmeticError):
        return str(value)


def handle_rates(session, intent, steps):
    code = intent.get("currency")
    step = run_tool(
        "get_rates", {"currencies": code} if code else {}, "Запрашиваю официальный курс НБРБ",
    )
    steps.append(step)
    if not _ok(step):
        return _reply(f"Не удалось получить официальный курс: {step['error']}", steps, error=step["error_code"])
    data = step["result"]
    rates = data["rates"]
    if not rates:
        return _reply("Официальный курс пока недоступен. Повторите позже.", steps, error="RATES_UNAVAILABLE")
    lines = [f"• 1 {row['code']} — {_rate_value(row['unit_rate'])} BYN" for row in rates]
    text = (
        f"Официальный курс НБРБ на {rates[0]['rate_date']}:\n" + "\n".join(lines)
        + "\n\nКурс применяется при подготовке платежа в валюте: сумма пересчитывается в BYN."
    )
    if data.get("stale"):
        text += "\n\nПоказан последний успешно загруженный курс: источник временно недоступен."
    result = _reply(text, steps)
    result["suggestions"] = ["Подготовь перевод 50 USD", "Сколько денег на счетах?"]
    return result


def _transaction_query(intent):
    return intent["counterparty_id"] or intent["counterparty_query"]


def handle_transactions(session, intent, steps):
    session.memory.pop("last_transaction_id", None)
    query = _transaction_query(intent)
    args = {"client_id": session.client_id, "days": intent["days"] or (30 if query else 7)}
    if intent.get("latest_only"):
        args["limit"] = 1
    if query:
        cps, err, _ = _find_cp(session, intent, steps)
        if err:
            return _reply(f"Справочник недоступен. Повторите поиск позже. {err}", steps, error=err)
        if cps and len(cps) > 1:
            names = ", ".join(cp["name"] for cp in cps)
            return _reply(f"Уточните контрагента: {names}.", steps, clarification=True)
        args["query"] = cps[0]["name"] if cps else query
        args["exact_counterparty"] = bool(cps)
    step = run_tool("get_transactions", args, "Ищу операции в истории")
    steps.append(step)
    if not _ok(step):
        return _reply(f"Не удалось получить операции: {step['error']} Попробуйте ещё раз или измените период.", steps)
    txs = step["result"]["transactions"]
    if not txs:
        return _reply("Операции не найдены. Уточните контрагента или расширьте период поиска.", steps, clarification=True)
    if len(txs) == 1:
        session.memory["last_transaction_id"] = txs[0]["id"]
    lines = [
        f"• {t['date']} · {t['counterparty']} · {t['amount']} {settings.DEMO_CURRENCY}. "
        f"Назначение: {t['purpose'] or 'отсутствует в данных'}."
        for t in txs[:1 if intent.get("latest_only") else 10]
    ]
    text = f"Источник — история исполненных операций демо-банка до {step['result']['date_to']}.\n\n" + "\n".join(lines)
    if len(txs) > 10 and not intent.get("latest_only"):
        text += "\n\nПоказаны 10 последних операций. Уточните период или контрагента, чтобы сузить поиск."
    return _reply(text, steps)


def _operations_label(count):
    if count % 10 == 1 and count % 100 != 11:
        return "операция"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "операции"
    return "операций"


_REPORT_DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4})"
_REPORT_RANGE = re.compile(rf"\bс\s+({_REPORT_DATE})\s+(?:по|до)\s+({_REPORT_DATE})\b")
_REPORT_CATEGORY = re.compile(r"\b(?:поступлен|пополнен|списан|расход|перевод|операци|транзакц|платеж)\w*")


def _report_intent(text, rules):
    period = _REPORT_RANGE.search(text)
    if period:
        return {"days": None, "report_period": period.groups()}
    return {"days": rules["days"], "report_period": None}


def handle_summary(session, intent, steps):
    args = {"client_id": session.client_id, "limit": 200}
    period = intent.get("report_period")
    if period:
        try:
            start, end = (
                date.fromisoformat(value) if "-" in value else date(*map(int, reversed(value.split("."))))
                for value in period
            )
        except ValueError:
            return _reply("Проверьте даты. Пример: с 01.11.2026 по 24.11.2026.")
        if start > end:
            return _reply("Начальная дата должна быть не позже конечной.")
        args.update(date_from=start.isoformat(), date_to=end.isoformat())
    else:
        args["days"] = intent["days"] if intent["days"] is not None else 30
    category = intent.get("report_category")
    if intent.get("report_direction"):
        args["direction"] = intent["report_direction"]
    if category == "TRANSFERS":
        args["transfers_only"] = True
    step = run_tool("get_transactions", args, "Читаю операции для отчёта")
    steps.append(step)
    if not _ok(step):
        return _reply(f"Не удалось построить сводку. {step['error']}", steps)
    result = step["result"]
    rows = result["transactions"]
    if not rows:
        return _reply(f"С {result['date_from']} по {result['date_to']} подходящих операций нет. Попробуйте изменить период.", steps)
    if len(rows) == 200:
        return _reply("Для сводки выбрано слишком много операций. Укажите более короткий период.", steps)
    incoming = sum(Decimal(row["amount"]) for row in rows if row["direction"] == "IN")
    outgoing = sum(Decimal(row["amount"]) for row in rows if row["direction"] == "OUT")
    currency = settings.DEMO_CURRENCY
    largest = max((row for row in rows if row["direction"] == "OUT"), key=lambda row: Decimal(row["amount"]), default=None)
    largest_line = f"\nКрупнейшее списание: {largest['counterparty']} · {largest['amount']} {currency} ({largest['date']})" if largest else ""
    insight = {
        "kind": "summary",
        "date_from": result["date_from"],
        "date_to": result["date_to"],
        "count": len(rows),
        "incoming": money(incoming),
        "outgoing": money(outgoing),
        "net": money(incoming - outgoing),
        "currency": currency,
        "largest": {
            "counterparty": largest["counterparty"],
            "amount": largest["amount"],
            "date": largest["date"],
        } if largest else None,
    }
    title = {"IN": "Поступления", "OUT": "Списания", "TRANSFERS": "Исполненные переводы"}.get(category, "Сводка")
    details = ""
    if intent.get("report_details"):
        lines = [
            f"• {row['date']} · {'+' if row['direction'] == 'IN' else '−'}{row['amount']} {currency} · "
            f"{row['counterparty']}" + (f" · {row['purpose']}" if row["purpose"] else "")
            for row in rows[:20]
        ]
        details = "\n\n" + "\n".join(lines)
        if len(rows) > 20:
            details += f"\nПоказаны 20 последних из {len(rows)}. Итоги включают все найденные операции."
    response = _reply(
        f"{title} с {result['date_from']} по {result['date_to']} · {len(rows)} {_operations_label(len(rows))}\n\n"
        f"Поступления: {money(incoming)} {currency}\nРасходы: {money(outgoing)} {currency}\n"
        f"Разница: {money(incoming - outgoing)} {currency}{largest_line}{details}\n\n"
        "По истории исполненных операций демо-банка."
        + (" Учтены исполненные платежи приложения и импортированные платёжные документы." if category == "TRANSFERS" else ""),
        steps,
        insights=[insight],
    )
    if details:
        response["reply_details"] = f"{title}{details}"
        if category == "TRANSFERS":
            response["reply_details"] += "\n\nУчтены исполненные платежи приложения и импортированные платёжные документы."
    return response


def handle_repeat(session, intent, steps):
    query = _transaction_query(intent)
    selected_id = intent.get("transaction_id")
    if not query and not selected_id:
        selected_id = session.memory.get("last_transaction_id")
    if not query and not selected_id and session.last_counterparty_id and intent["uses_previous_counterparty"]:
        query = session.last_counterparty_id
    if not (query or selected_id):
        return _reply("Какой платёж повторить? Найдите его в истории или укажите контрагента.", steps, clarification=True)
    args = {"client_id": session.client_id, "direction": "OUT", "limit": 1}
    cp = None
    if selected_id:
        args["transaction_id"] = selected_id
    else:
        cps, err, _ = _find_cp(session, {**intent, "counterparty_query": query}, steps)
        if err:
            return _reply(f"Не удалось проверить получателя. Повторите запрос позже. {err}", steps, error=err)
        if not cps or len(cps) != 1:
            return _reply("Уточните название или УНП получателя для повторного платежа.", steps, clarification=True)
        cp = cps[0]
        args.update(query=cp["name"], exact_counterparty=True)
    title = "Проверяю выбранную исходящую операцию" if selected_id else "Ищу последнюю исходящую операцию получателю"
    step = run_tool("get_transactions", args, title)
    steps.append(step)
    if not _ok(step):
        return _reply(f"История недоступна. Повторите запрос позже. {step['error']}", steps)
    transactions = step["result"]["transactions"]
    if not transactions:
        intent.pop("transaction_id", None)
        if selected_id:
            session.memory.pop("last_transaction_id", None)
        return _reply("Нет подходящей исходящей операции. Уточните получателя или задайте сумму для нового платежа.", steps, clarification=True)
    previous = transactions[0]
    if cp is None:
        historical_name = previous["counterparty"]
        cps, err, _ = _find_cp(session, {
            **intent, "counterparty_id": None, "counterparty_query": historical_name,
            "uses_previous_counterparty": False,
        }, steps)
        if err:
            return _reply(f"Не удалось проверить получателя из истории. {err}", steps, error=err)
        exact = [entry for entry in cps or [] if parser._norm(entry["name"]) == parser._norm(historical_name)]
        if len(exact) != 1:
            return _reply("Получатель из истории не совпал с одной записью справочника. Проверьте реквизиты и начните новый платёж.", steps)
        cp = exact[0]
    intent["transaction_id"] = previous["id"]
    purpose = intent["purpose"] or previous["purpose"]
    if not purpose:
        intent["_awaiting"] = "purpose"
        return _reply(
            f"Найдена операция от {previous['date']} на {previous['amount']} {settings.DEMO_CURRENCY}. "
            "В истории отсутствует назначение. Уточните его, например: «за канцтовары».",
            steps, clarification=True,
        )
    prepare_intent = {
        **intent, "counterparty_id": cp["id"], "amount": intent["amount"] or previous["amount"], "purpose": purpose,
    }
    result = handle_prepare(session, prepare_intent, steps, counterparty=cp)
    if result["clarification"]:
        intent.update(prepare_intent)
    result["reply"] = f"Операция из истории от {previous['date']} на {previous['amount']} {settings.DEMO_CURRENCY}.\n\n" + result["reply"]
    return result


def handle_forecast(session, intent, steps):
    currency = settings.DEMO_CURRENCY
    if intent["currency"] and intent["currency"] != currency:
        return _reply(f"Прогноз доступен в валюте {currency}. Уточните сумму в этой валюте.", clarification=True)
    try:
        amount = parse_amount(intent["amount"]) if intent["amount"] is not None else None
    except ApiError as exc:
        return _reply(exc.message, clarification=True)
    days = intent["days"] or 14
    accounts = _read_balances(session, steps)
    if not accounts or all(a["balance"] is None for a in accounts):
        return _reply("Остатки недоступны. Попробуйте снова чуть позже.", steps)
    _, total = _balance_text(accounts)
    missing = any(a["balance"] is None for a in accounts)
    history = run_tool("get_transactions", {
        "client_id": session.client_id, "days": days, "direction": "OUT", "limit": 200,
    }, "Читаю прошлые списания для прогноза")
    steps.append(history)
    facts = f"Факт: известный остаток по счетам — {money(total)} {currency}."
    if missing:
        facts += " По части счетов данных об остатке нет."
    txs = history["result"]["transactions"] if _ok(history) else []
    if not txs or len(txs) == 200:
        reason = "История недоступна." if not _ok(history) else (
            "История превысила лимит выборки." if txs else "За этот период в доступной истории нет списаний."
        )
        text = f"{facts}\n\n{reason} Прогноз на {days} дн. рассчитать нельзя."
        if amount is not None:
            best = max(Decimal(a["balance"]) for a in accounts if a["balance"] is not None)
            text += f" Наибольший известный остаток на одном счёте — {money(best)} {currency}, запрошено {money(amount)} {currency}."
        return _reply(text, steps)
    spent = sum(Decimal(t["amount"]) for t in txs)
    extra = amount if amount is not None else Decimal(0)
    estimate = total - spent - extra
    extra_text = f" Учитываю дополнительно {money(extra)} {currency} по вашему запросу." if extra else ""
    decision = "Возможен дефицит." if estimate < 0 else "По этому сценарию суммарный остаток положительный."
    if estimate == 0:
        decision = "По этому сценарию свободный остаток равен нулю."
    return _reply(
        f"{facts} В доступной истории за {days} дн. списано {money(spent)} {currency}.\n\n"
        f"Допущение: за следующие {days} дн. списания повторятся.{extra_text} "
        f"Расчётный остаток — {money(estimate)} {currency}. {decision} "
        "Расчёт суммарный. Будущих поступлений и обязательных платежей в демо-данных нет.",
        steps,
    )


def _retry_query(query):
    """Из «ооо альфа банк» оставляет самое информативное слово — «альфа».

    Нужно, когда свободная формулировка не совпала с названием целиком.
    """
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё\-]{3,}", query or "")
    tokens = [
        w for w in tokens
        if parser._norm(w) not in parser.STOPWORDS and parser._norm(w) not in LEGAL_FORMS
    ]
    return max(tokens, key=len) if tokens else None


def _find_cp(session, intent, steps, linked_only=False):
    query = intent["counterparty_id"] or intent["counterparty_query"]
    if not query and intent["uses_previous_counterparty"] and session.last_counterparty_id:
        query = session.last_counterparty_id
    if not query:
        return None, None, False
    args = {"client_id": session.client_id, "query": query, "linked_only": linked_only}
    step = run_tool("get_counterparties", args, "Ищу получателя в справочнике")
    steps.append(step)
    if not _ok(step):
        return None, step["error"], True
    cps = step["result"]["counterparties"]
    if not cps:
        alt = _retry_query(query)
        if alt and parser._norm(alt) != parser._norm(query):
            retry = run_tool(
                "get_counterparties",
                {**args, "query": alt},
                "Уточняю поиск получателя",
            )
            steps.append(retry)
            if _ok(retry) and retry["result"]["counterparties"]:
                cps = retry["result"]["counterparties"]
    return cps, None, True


def handle_find(session, intent, steps):
    cps, err, queried = _find_cp(session, intent, steps)
    if err:
        return _reply(err, steps, error=err)
    if not queried:
        return _reply("Кого искать? Назовите контрагента или его УНП.", steps, clarification=True)
    if not cps:
        return _offer_contact(intent, steps)
    if len(cps) > 1:
        names = "\n".join(f"• {c['id']} {c['name']}" for c in cps)
        return _reply(f"Найдено несколько получателей, уточните:\n{names}", steps, clarification=True)
    cp = cps[0]
    session.last_counterparty_id = cp["id"]
    session.save(update_fields=["last_counterparty_id"])
    warn = "" if cp["linked"] else "\n\n! Получатель не привязан к этому клиенту. Платёж будет заблокирован."
    text = (
        f"{cp['name']}, УНП {cp['unp']}.\nСчета: {', '.join(cp['accounts'])}.\n"
        f"Банк: {cp['bank']}, BIC {cp['bic']}.{warn}"
    )
    return _reply(text, steps)


def _offer_contact(intent, steps):
    query = _transaction_query(intent)
    result = _reply("Контакт не найден. Уточните имя или выберите «Добавить контакт». Понадобятся демо-УНП и IBAN.",
                    steps, clarification=True)
    result["suggestions"] = [f"Добавить контакт {query}" if query else "Добавить контакт"]
    result["contact_form"] = {"name": query or ""}
    return result


def handle_prepare(session, intent, steps, counterparty=None, accounts=None):
    if intent.get("unknown_currency"):
        intent["_awaiting"] = "amount"
        return _reply(
            f"Валюта «{intent['unknown_currency']}» не найдена. "
            f"Демо-переводы доступны в {settings.DEMO_CURRENCY}. "
            f"Укажите сумму в {settings.DEMO_CURRENCY}, например «10 {settings.DEMO_CURRENCY}».",
            steps, clarification=True, error="UNSUPPORTED_CURRENCY",
        )
    parsed_amount = None
    currency = (intent["currency"] or settings.DEMO_CURRENCY).upper()
    if intent["amount"] is not None:
        try:
            parsed_amount = parse_amount(intent["amount"])
        except ApiError as exc:
            intent["_awaiting"] = "amount"
            return _reply(exc.message, steps, clarification=True, error=exc.code)
        if currency == settings.DEMO_CURRENCY and parsed_amount > settings.PAYMENT_LIMIT:
            intent.update(amount=None, _awaiting="amount")
            return _reply(f"Сумма {money(parsed_amount)} {currency} превышает лимит {money(settings.PAYMENT_LIMIT)} {currency}. "
                          "Введите меньшую сумму.", steps, clarification=True, error="LIMIT_EXCEEDED")
    cps, err, queried = ([counterparty], None, True) if counterparty else _find_cp(session, intent, steps, linked_only=True)
    if err:
        return _reply(err, steps, error=err)
    if not queried:
        intent["_awaiting"] = "recipient"
        if parsed_amount is None:
            return _reply("Кому перевести? Укажите получателя и сумму, например «ООО Альфа 450 BYN».",
                          steps, clarification=True)
        return _reply("Кому перевести? Укажите имя, номер CP или демо-телефон. Список можно открыть запросом «Покажи контакты».", steps, clarification=True)
    if not cps:
        intent["_awaiting"] = "recipient"
        return _offer_contact(intent, steps)
    if len(cps) > 1:
        intent["_awaiting"] = "recipient"
        names = "\n".join(f"• {c['id']} {c['name']}" for c in cps)
        return _reply(f"Уточните получателя:\n{names}", steps, clarification=True)
    cp = cps[0]
    intent["counterparty_id"] = cp["id"]
    if parsed_amount is None:
        intent["_awaiting"] = "amount"
        return _reply(f"Получатель — {cp['name']}. Введите сумму в BYN или валюте, например «300» или «50 USD».",
                      steps, clarification=True)
    if not intent["purpose"]:
        intent["_awaiting"] = "purpose"
        return _reply(f"Сумма — {money(parsed_amount)} {currency}. Укажите назначение платежа, например «за канцтовары».",
                      steps, clarification=True)
    amount = intent["amount"]

    if currency != settings.DEMO_CURRENCY:
        rate_step = run_tool(
            "get_rates", {"currencies": currency}, f"Проверяю официальный курс {currency}",
        )
        steps.append(rate_step)
        if not _ok(rate_step):
            return _reply(
                f"Курс {currency} сейчас недоступен: {rate_step['error']} "
                "Можно указать сумму в BYN.",
                steps, clarification=True, error=rate_step["error_code"],
            )

    if accounts is None:
        s = run_tool("get_accounts", {"client_id": session.client_id}, "Получаю счета клиента")
        steps.append(s)
        if not _ok(s):
            return _reply(f"Не удалось получить счета: {s['error']}", steps, error=s["error"])
        accounts = s["result"]["accounts"]

    selected, account_error = _account_match(accounts, intent)
    if account_error:
        intent["_awaiting"] = "account"
        return _reply(f"Черновик не создан. {account_error}", steps, clarification=True, error="INVALID_ACCOUNT")

    explicit_account = selected is not None
    if selected is None:
        selected = next((account for account in accounts if account.get("is_primary")), None)
        if selected is None and accounts:
            selected = accounts[0]
    if selected is None:
        return _reply("Нет счёта для списания.", steps, error="ACCOUNT_UNAVAILABLE")

    b = run_tool(
        "get_balance",
        {"client_id": session.client_id, "account_iban": selected["iban"]},
        "Проверяю остаток счёта" if explicit_account else "Проверяю остаток основного счёта",
    )
    steps.append(b)
    if not _ok(b):
        return _reply(f"Не удалось проверить выбранный счёт: {b['error']}", steps, error=b["error_code"])
    if selected["balance"] is None:
        available = ", ".join(
            f"{a.get('display_name') or a['iban']} (…{a['iban'][-4:]})"
            for a in accounts if a["balance"] is not None
        ) or "нет счетов с данными"
        return _reply(
            f"По счёту «{selected.get('display_name') or selected['iban']}» нет данных об остатке. "
            f"Выберите другой счёт: {available}.",
            steps, clarification=True, error="ACCOUNT_UNAVAILABLE",
        )
    best = selected

    base = {
        "client_id": session.client_id,
        "account_iban": best["iban"],
        "counterparty_id": cp["id"],
        "amount": amount,
        "currency": currency,
        "purpose": intent["purpose"],
        "recipient_iban": intent.get("recipient_iban"),
    }
    v = run_tool("validate_payment", base, "Проверяю платёж")
    steps.append(v)
    if not _ok(v):
        return _reply(f"Проверка не пройдена: {v['error']}", steps, error=v["error_code"])
    blocking = [c for c in v["result"]["checks"] if c["level"] == "error"]
    if blocking:
        first = blocking[0]
        session.last_error_code = first["code"]
        session.last_error_message = first["message"]
        session.save(update_fields=["last_error_code", "last_error_message"])
        message = first["message"]
        needs_iban = first["code"] in {"RECIPIENT_ACCOUNT_REQUIRED", "COUNTERPARTY_ACCOUNT_MISMATCH"}
        if needs_iban:
            intent["_awaiting"] = "iban"
            message += "\n" + "\n".join(cp["accounts"])
        return _reply(f"Черновик не создан. {message}", steps, error=first["code"], clarification=needs_iban)

    p = run_tool("prepare_payment", base, "Создаю черновик (без списания)")
    steps.append(p)
    if not _ok(p):
        session.last_error_code = p["error_code"] or ""
        session.last_error_message = p["error"] or ""
        session.save(update_fields=["last_error_code", "last_error_message"])
        return _reply(f"Черновик не создан: {p['error']}", steps, error=p["error_code"])

    draft = p["result"]["draft"]
    session.last_payment_id = draft["id"]
    session.last_counterparty_id = cp["id"]
    session.last_error_code = ""
    session.last_error_message = ""
    session.save(update_fields=["last_payment_id", "last_counterparty_id", "last_error_code", "last_error_message"])
    warnings = [c["message"] for c in draft.get("checks", []) if c["level"] == "warn"]
    account_label = f"{best.get('display_name') or 'Счёт'} · …{best['iban'][-4:]}"
    conversion = _conversion_line(draft)
    text = (
        f"Черновик платежа {draft['id']} готов, но не отправлен в банк.\n"
        f"Получатель: {draft['recipient_name']}, УНП {draft['recipient_unp']}.\n"
        f"Сумма: {draft['amount']} {draft['currency']}. Счёт списания: {account_label}.\n"
        + (f"{conversion}\n" if conversion else "")
        + f"Назначение: {draft['purpose'] or 'не указано'}."
    )
    if warnings:
        text += "\n\n! " + "\n! ".join(warnings)
    text += "\n\nПроверьте карточку и подтвердите или отмените платёж."
    return _reply(text, steps, draft=draft)


def _account_choice_suggestions(accounts, exclude_iban=None, prefix="На карту"):
    values = [
        f"{prefix} {account.get('name') or account['iban'][-4:]}"
        for account in accounts if account["iban"] != exclude_iban
    ]
    return [*values[:3], "Отменить"]


def handle_internal_transfer(session, intent, steps):
    parsed_amount = None
    currency = intent["currency"] or settings.DEMO_CURRENCY
    if intent["amount"] is not None:
        try:
            parsed_amount = parse_amount(intent["amount"])
        except ApiError as exc:
            intent["_awaiting"] = "amount"
            return _reply(exc.message, steps, clarification=True, error=exc.code)
        if currency != settings.DEMO_CURRENCY:
            intent.update(amount=None, currency=None, _awaiting="amount")
            return _reply(
                f"Демо-переводы доступны в {settings.DEMO_CURRENCY}. Введите сумму в этой валюте.",
                steps, clarification=True, error="UNSUPPORTED_CURRENCY",
            )
        if parsed_amount > settings.PAYMENT_LIMIT:
            intent.update(amount=None, _awaiting="amount")
            return _reply(
                f"Сумма {money(parsed_amount)} {currency} превышает лимит "
                f"{money(settings.PAYMENT_LIMIT)} {currency}. Введите меньшую сумму.",
                steps, clarification=True, error="LIMIT_EXCEEDED",
            )

    s = run_tool("get_accounts", {"client_id": session.client_id}, "Получаю счета клиента")
    steps.append(s)
    if not _ok(s):
        return _reply(f"Не удалось получить счета: {s['error']}", steps, error=s["error"])
    accounts = s["result"]["accounts"]
    if len(accounts) < 2:
        return _reply("Для перевода между своими счетами нужно минимум два счёта.", steps)

    source, account_error = _account_match(accounts, intent)
    if account_error:
        intent["_awaiting"] = "source"
        result = _reply(f"Перевод не создан. {account_error}", steps, clarification=True, error="INVALID_ACCOUNT")
        result["suggestions"] = _account_choice_suggestions(accounts, prefix="С карты")
        return result

    target = None
    target_query = intent.get("target_account_query")
    if target_query:
        target, target_error = _match_accounts_by_name(accounts, target_query)
        if target_error:
            # «с карты Visa на маму»: без слова «карта» адресат может быть контактом.
            if not intent.get("target_account_explicit"):
                fallback = {
                    **intent, "intent": "PREPARE_PAYMENT", "counterparty_query": target_query,
                    "target_account_query": None,
                }
                return handle_prepare(session, fallback, steps, accounts=accounts)
            intent["_awaiting"] = "target"
            result = _reply(f"Перевод не создан. {target_error}", steps, clarification=True, error="INVALID_TARGET_ACCOUNT")
            result["suggestions"] = _account_choice_suggestions(accounts, source["iban"] if source else None)
            return result

    if source is None:
        primary = next((account for account in accounts if account.get("is_primary")), None)
        if primary and (target is None or primary["iban"] != target["iban"]):
            source = primary
        else:
            others = [
                account for account in accounts
                if target is None or account["iban"] != target["iban"]
            ]
            if len(others) == 1:
                source = others[0]
            else:
                intent["_awaiting"] = "source"
                result = _reply(
                    "С какого из ваших счетов списать перевод? "
                    f"Доступны: {_available_accounts(others)}.",
                    steps, clarification=True,
                )
                result["suggestions"] = _account_choice_suggestions(
                    accounts, target["iban"] if target else None, prefix="С карты",
                )
                return result

    if target is None:
        others = [account for account in accounts if account["iban"] != source["iban"]]
        if len(others) == 1:
            target = others[0]
        else:
            intent["_awaiting"] = "target"
            result = _reply(
                "На какой из ваших счетов зачислить перевод? "
                f"Доступны: {_available_accounts(others)}.",
                steps, clarification=True,
            )
            result["suggestions"] = _account_choice_suggestions(accounts, source["iban"])
            return result

    if source["iban"] == target["iban"]:
        intent["_awaiting"] = "target"
        result = _reply(
            "Счёт списания и зачисления совпадают. Выберите другой счёт для зачисления.",
            steps, clarification=True, error="SAME_ACCOUNT",
        )
        result["suggestions"] = _account_choice_suggestions(accounts, source["iban"])
        return result

    if parsed_amount is None:
        intent["_awaiting"] = "amount"
        return _reply(
            f"Перевод {_account_label(source)} → {_account_label(target)}. "
            f"Введите сумму в {settings.DEMO_CURRENCY}, например «300» или «300,50».",
            steps, clarification=True,
        )

    b = run_tool(
        "get_balance",
        {"client_id": session.client_id, "account_iban": source["iban"]},
        "Проверяю остаток счёта списания",
    )
    steps.append(b)
    if not _ok(b):
        return _reply(f"Не удалось проверить счёт списания: {b['error']}", steps, error=b["error_code"])
    if b["result"]["balance"] is None:
        available = ", ".join(
            _account_label(account) for account in accounts if account.get("balance") is not None
        ) or "нет счетов с данными"
        return _reply(
            f"По счёту {_account_label(source)} нет данных об остатке. Выберите другой счёт: {available}.",
            steps, clarification=True, error="ACCOUNT_UNAVAILABLE",
        )

    base = {
        "client_id": session.client_id,
        "account_iban": source["iban"],
        "target_account_iban": target["iban"],
        "amount": intent["amount"],
        "currency": currency,
        "purpose": intent["purpose"],
    }
    v = run_tool("validate_internal_transfer", base, "Проверяю перевод между счетами")
    steps.append(v)
    if not _ok(v):
        return _reply(f"Проверка не пройдена: {v['error']}", steps, error=v["error_code"])
    blocking = [check for check in v["result"]["checks"] if check["level"] == "error"]
    if blocking:
        first = blocking[0]
        session.last_error_code = first["code"]
        session.last_error_message = first["message"]
        session.save(update_fields=["last_error_code", "last_error_message"])
        message = first["message"]
        if first["code"] in {"SAME_ACCOUNT", "INVALID_TARGET_ACCOUNT"}:
            intent["_awaiting"] = "target"
            message += "\nДоступны: " + _available_accounts(accounts)
            clarification = True
        elif first["code"] in {"INSUFFICIENT_FUNDS", "LIMIT_EXCEEDED", "UNSUPPORTED_CURRENCY"}:
            intent["_awaiting"] = "amount"
            clarification = True
        else:
            clarification = False
        return _reply(f"Перевод не создан. {message}", steps, error=first["code"], clarification=clarification)

    p = run_tool("prepare_internal_transfer", base, "Создаю черновик перевода (без списания)")
    steps.append(p)
    if not _ok(p):
        session.last_error_code = p["error_code"] or ""
        session.last_error_message = p["error"] or ""
        session.save(update_fields=["last_error_code", "last_error_message"])
        return _reply(f"Черновик не создан: {p['error']}", steps, error=p["error_code"])

    draft = p["result"]["draft"]
    session.last_payment_id = draft["id"]
    session.last_counterparty_id = ""
    session.last_error_code = ""
    session.last_error_message = ""
    session.save(update_fields=["last_payment_id", "last_counterparty_id", "last_error_code", "last_error_message"])
    warnings = [check["message"] for check in draft.get("checks", []) if check["level"] == "warn"]
    text = (
        f"Черновик перевода между своими счетами {draft['id']} готов, но деньги не списаны.\n"
        f"Списание: {_account_label(source)}.\n"
        f"Зачисление: {_account_label(target)}.\n"
        f"Сумма: {draft['amount']} {draft['currency']}.\n"
        f"Назначение: {draft['purpose'] or 'не указано'}."
    )
    if warnings:
        text += "\n\n! " + "\n! ".join(warnings)
    text += "\n\nПроверьте карточку и подтвердите или отмените перевод."
    return _reply(text, steps, draft=draft)


def handle_status(session, intent, steps):
    payment_id = intent["payment_id"] or session.last_payment_id
    if not payment_id:
        return _reply("Укажите номер платежа (pay_…) или сначала подготовьте платёж.", steps, clarification=True)
    s = run_tool("get_payment_status", {"client_id": session.client_id, "payment_id": payment_id}, "Запрашиваю статус платежа")
    steps.append(s)
    if not _ok(s):
        return _reply(f"Не удалось получить статус: {s['error']}", steps, error=s["error_code"])
    pay = s["result"]["payment"]
    text = f"Платёж {pay['id']}: {pay['status_label']}."
    if pay["bank_reference"]:
        text += f" Референс имитации: {pay['bank_reference']}."
    if pay["error_message"]:
        text += f" {pay['error_message']}"
    return _reply(text, steps, draft=pay if pay["status"] == "AWAITING_CONFIRMATION" else None)


def handle_list_payments(session, intent, steps):
    step = run_tool("get_payments", {"client_id": session.client_id, "limit": 10}, "Открываю последние платежи")
    steps.append(step)
    if not _ok(step):
        return _reply(f"Не удалось получить платежи: {step['error']}", steps, error=step["error_code"])
    rows = step["result"]["payments"]
    if not rows:
        return _reply("Платежей пока нет. Могу подготовить первый черновик.", steps)
    lines = [
        f"• {row['id']} · {row['status_label']} · {row['amount']} {row['currency']} · "
        f"{row['recipient_name']} · {row['created_at'][:10]}"
        for row in rows
    ]
    draft = next((row for row in rows if row["status"] == "AWAITING_CONFIRMATION"), None)
    text = "Последние платежи (данные имитации банка):\n\n" + "\n".join(lines)
    if draft:
        text += f"\n\nЧерновик {draft['id']} ещё не отправлен. Его можно изменить или подтвердить в карточке."
    return _reply(text, steps, draft=draft)


def _current_draft(session, intent, steps):
    payment_id = intent.get("payment_id") or session.last_payment_id
    if payment_id:
        step = run_tool("get_payment_status", {"client_id": session.client_id, "payment_id": payment_id}, "Проверяю черновик")
        steps.append(step)
        if not _ok(step):
            return None, f"Не удалось получить платёж: {step['error']}"
        payment = step["result"]["payment"]
        if payment["status"] == "AWAITING_CONFIRMATION":
            return payment, None
        return None, (
            f"Платёж {payment['id']} в статусе «{payment['status_label']}» изменить нельзя. "
            "Редактирование доступно только до подтверждения."
        )
    step = run_tool("get_payments", {"client_id": session.client_id, "limit": 50}, "Ищу черновик, ожидающий подтверждения")
    steps.append(step)
    if not _ok(step):
        return None, f"Не удалось получить платежи: {step['error']}"
    for payment in step["result"]["payments"]:
        if payment["status"] == "AWAITING_CONFIRMATION":
            return payment, None
    return None, "Нет черновика, ожидающего подтверждения. Сначала подготовьте платёж."


def _draft_changes(session, intent, steps):
    changes = {}
    if intent.get("account_iban"):
        changes["account_iban"] = intent["account_iban"]
    elif intent.get("account_hint"):
        step = run_tool("get_accounts", {"client_id": session.client_id}, "Сверяю выбранный счёт списания")
        steps.append(step)
        if not _ok(step):
            return None, f"Не удалось получить счета: {step['error']}"
        selected, error = _account_match(step["result"]["accounts"], intent)
        if error:
            return None, error
        changes["account_iban"] = selected["iban"]
    if intent.get("amount") is not None:
        changes["amount"] = intent["amount"]
    if intent.get("currency"):
        changes["currency"] = intent["currency"]
    if intent.get("purpose"):
        changes["purpose"] = intent["purpose"]
    if intent.get("recipient_iban"):
        changes["recipient_iban"] = intent["recipient_iban"]
    return changes, None


def handle_edit_payment(session, intent, steps):
    if not permissions(session)["draft_edit"]:
        return _permission_denied("draft_edit")
    current, error = _current_draft(session, intent, steps)
    if error:
        return _reply(error, steps, clarification=True)
    changes, error = _draft_changes(session, intent, steps)
    if error:
        return _reply(f"Черновик не изменён. {error}", steps, draft=current, clarification=True)
    if not changes:
        return _reply(
            f"Черновик {current['id']} ждёт подтверждения. Что изменить: счёт списания, сумму, "
            "назначение или счёт получателя? Например: «измени счёт списания на 0010».",
            steps, draft=current, clarification=True,
        )

    step = run_tool(
        "update_payment_draft",
        {"client_id": session.client_id, "payment_id": current["id"], **changes},
        "Проверяю и сохраняю изменения черновика",
    )
    steps.append(step)
    if not _ok(step):
        return _reply(f"Черновик не изменён: {step['error']}", steps, draft=current, error=step["error_code"])

    draft = step["result"]["draft"]
    session.last_payment_id = draft["id"]
    session.save(update_fields=["last_payment_id"])
    conversion = _conversion_line(draft)
    text = (
        f"Черновик {draft['id']} обновлён, но не отправлен в банк.\n"
        f"Получатель: {draft['recipient_name']}, УНП {draft['recipient_unp']}.\n"
        f"Сумма: {draft['amount']} {draft['currency']}. Счёт списания: {draft['account_iban']}.\n"
        + (f"{conversion}\n" if conversion else "")
        + f"Счёт получателя: {draft['recipient_iban']}.\n"
        f"Назначение: {draft['purpose'] or 'не указано'}."
    )
    warnings = [check["message"] for check in draft.get("checks", []) if check["level"] == "warn"]
    if warnings:
        text += "\n\n! " + "\n! ".join(warnings)
    text += "\n\nДеньги не списаны. Проверьте карточку и подтвердите платёж."
    return _reply(text, steps, draft=draft)


def _active_payment_for_contact(session, contact_id, steps):
    step = run_tool("get_payments", {"client_id": session.client_id, "limit": 200}, "Проверяю активные черновики контакта")
    steps.append(step)
    if not _ok(step):
        return None, f"Не удалось проверить активные платежи: {step['error']}"
    for payment in step["result"]["payments"]:
        if payment["counterparty_id"] == contact_id and payment["status"] in {"AWAITING_CONFIRMATION", "PROCESSING"}:
            return payment, None
    return None, None


def handle_delete_contact(session, intent, steps):
    if not permissions(session)["contacts_delete"]:
        return _permission_denied("contacts_delete")
    cps, error, queried = _find_cp(session, intent, steps, linked_only=True)
    if error:
        return _reply(error, steps, error=error)
    if not queried:
        return _reply("Какой контакт удалить? Назовите имя из справочника или номер CP.", steps, clarification=True)
    if not cps:
        return _reply("Контакт не найден в вашем справочнике. Уточните имя или номер CP.", steps, clarification=True)
    if len(cps) > 1:
        names = "\n".join(f"• {cp['id']} {cp['name']}" for cp in cps)
        return _reply(f"Уточните контакт для удаления:\n{names}", steps, clarification=True)

    contact = cps[0]
    active, error = _active_payment_for_contact(session, contact["id"], steps)
    if error:
        return _reply(error, steps, error="PAYMENTS_UNAVAILABLE")
    if active:
        draft = active if active["status"] == "AWAITING_CONFIRMATION" else None
        return _reply(
            f"Сначала подтвердите или отмените черновик {active['id']} для «{contact['name']}». "
            "После этого контакт можно будет удалить.",
            steps, draft=draft, error="CONTACT_HAS_ACTIVE_PAYMENT",
        )

    notice = (
        "Контакт будет удалён из вашего справочника, история платежей сохранится."
        if contact.get("private")
        else "Контакт будет убран из вашего справочника, общая запись демо-банка останется."
    )
    result = _reply(
        f"Удалить контакт «{contact['name']}»?\n{notice}\n\n"
        "Удаление выполняется только отдельной кнопкой подтверждения.",
        steps,
    )
    result["contact_delete"] = {
        "id": contact["id"],
        "name": contact["name"],
        "scope": "private" if contact.get("private") else "directory",
        "notice": notice,
        "confirm_label": "Удалить контакт",
    }
    result["suggestions"] = ["Покажи контакты"]
    return result


def delete_contact(session, contact_id, confirmed=False):
    """Удаляет контакт только после отдельного действия пользователя в интерфейсе."""
    if not permissions(session)["contacts_delete"]:
        return _permission_denied("contacts_delete")
    step = run_tool(
        "delete_contact",
        {"client_id": session.client_id, "contact_id": contact_id, "confirmed": confirmed},
        "Удаляю контакт из справочника",
    )
    if not _ok(step):
        result = _reply(step["error"] or "Контакт не удалён.", [step], error=step["error_code"])
        _record_steps(session, result)
        raise ApiError(step["error_code"] or "CONTACT_NOT_DELETED", step["error"], step["http_status"] or 400)

    removed = step["result"]["deleted_contact"]
    result = _reply(
        f"Контакт «{removed['name']}» "
        + ("удалён из вашего справочника. История платежей сохранена." if removed["deleted"]
           else "убран из вашего справочника. Общая запись демо-банка осталась без изменений."),
        [step],
    )
    result["suggestions"] = ["Покажи контакты"]
    if session.last_counterparty_id == contact_id:
        session.last_counterparty_id = ""
    if (session.pending or {}).get("counterparty_id") == contact_id:
        session.pending = {}
    memory = dict(session.memory or {})
    memory.pop("new_contact", None)
    session.memory = memory
    session.save(update_fields=["last_counterparty_id", "pending", "memory"])
    _record_steps(session, result)
    return result


def handle_why(session, intent, steps):
    if intent["payment_id"]:
        return handle_status(session, intent, steps)
    if session.last_error_message:
        return _reply(f"Последняя причина отказа: {session.last_error_message}", steps, error=session.last_error_code)
    if session.last_payment_id:
        return handle_status(session, intent, steps)
    return _reply("Не нашёл отказа в текущем диалоге. Укажите номер платежа (pay_…).", steps, clarification=True)


def handle_explain(session, steps):
    if not session.last_explanation:
        return _reply("Сначала задайте банковский вопрос, чтобы я мог объяснить, откуда взял ответ.")
    payment_id = session.memory.get("explanation_payment_id")
    if not payment_id:
        return _reply(session.last_explanation)
    status = handle_status(session, {"payment_id": payment_id}, steps)
    return _reply(f"Что было известно при предыдущем ответе\n\n{session.last_explanation}\n\nТекущие данные\n{status['reply']}", steps)


_AWAITING_QUESTIONS = {
    "recipient": (
        "Кому перевести? Назовите имя, номер CP или демо-телефон.",
        ["Покажи контакты", "Добавить контакт", "Отменить"],
    ),
    "amount": ("Какая сумма? Например, «300 BYN» или «50 USD».", ["100 BYN", "Отменить"]),
    "purpose": ("Укажите назначение платежа, например «за канцтовары».", ["за канцтовары", "Отменить"]),
    "source": ("С какого счёта списать? Назовите счёт или последние 4 цифры.", ["Отменить"]),
    "target": ("На какой счёт зачислить? Назовите счёт или последние 4 цифры.", ["Отменить"]),
    "iban": ("Уточните счёт получателя из справочника.", ["Покажи контакты", "Отменить"]),
    "account": ("Уточните счёт списания.", ["Отменить"]),
}


def _clarification_reply(session, text=""):
    """Наводящий вопрос вместо «не понял»: опирается на незавершённый платёж и контекст."""
    pending = session.pending or {}
    awaiting = pending.get("_awaiting")
    if pending and awaiting:
        question, suggestions = _AWAITING_QUESTIONS.get(
            awaiting,
            ("Уточните получателя, сумму и назначение платежа.", ["Отменить"]),
        )
        result = _reply(f"Продолжаем оформление. {question}", clarification=True)
        result["suggestions"] = list(suggestions)
        return result
    if pending:
        result = _reply(
            "Продолжаем оформление платежа? Уточните получателя, сумму или назначение.",
            clarification=True,
        )
        result["suggestions"] = ["Продолжить перевод", "Отменить"]
        return result
    # Контекст последнего платежа уместен только для короткой отсылки «а что с ним?»,
    # а не для любого незнакомого банковского вопроса вроде «расскажи про налоги».
    payment_follow_up = re.fullmatch(
        r"(?:а\s+)?(?:что|как|ну)?\s*(?:с\s+(?:ним|ней|платежом|переводом|этим)|"
        r"статус|там|он|она|оно|это)?\s*[?.!]*",
        (text or "").lower(),
    )
    if session.last_payment_id and payment_follow_up:
        result = _reply(
            "Уточните, что нужно: статус последнего платежа, остатки или последние операции?",
            clarification=True,
        )
        result["suggestions"] = [
            "Статус последнего платежа", "Сколько денег на счетах?", "Покажи последние операции",
        ]
        return result
    fragment = (text or "").strip(" .!?;:«»\"'")
    prefix = f"Уточните, что сделать с «{fragment[:40]}»." if fragment else "Уточните, пожалуйста, задачу."
    result = _reply(
        f"{prefix} Могу показать остатки, найти операции, подготовить платёж или проверить курс.",
        clarification=True,
    )
    result["suggestions"] = ["Сколько денег на счетах?", "Покажи последние операции", "Подготовь перевод"]
    return result


def handle_limits(session, steps):
    currency = settings.DEMO_CURRENCY
    result = _reply(
        f"Лимит одного демо-платежа — {money(settings.PAYMENT_LIMIT)} {currency}. "
        f"Для валютного платежа лимит проверяется по сумме списания в {currency}. "
        "Ограничение проверяется при подготовке, изменении и подтверждении платежа.",
        steps,
    )
    result["suggestions"] = ["Подготовь перевод", "Сколько денег на счетах?"]
    return result


def handle_fees(session, steps):
    result = _reply(knowledge.answer("FEES"), steps)
    result["suggestions"] = ["Подготовь перевод", "Какой лимит на перевод?"]
    return result


def _dispatch(session, intent, text=""):
    kind = intent["intent"]
    steps = []
    if kind == "GREETING":
        return _reply(GREETING_TEXT)
    if kind == "HELP":
        return _reply(knowledge.answer("HELP"))
    if kind == "CONTACTS":
        step = run_tool("get_counterparties", {"client_id": session.client_id, "linked_only": True}, "Открываю демо-контакты")
        if not _ok(step):
            return _reply(step["error"], [step])
        contacts = [cp for cp in step["result"]["counterparties"] if cp["linked"]]
        if not contacts:
            return _reply("У этого профиля пока нет демо-контактов.", [step])
        lines = [f"• {cp['name']}" + (f" · {cp['demo_phone']}" if cp["demo_phone"] else "") for cp in contacts]
        result = _reply("Демо-контакты\n\n" + "\n".join(lines), [step])
        identifiers = [cp["demo_phone"] or cp["id"] for cp in contacts]
        result["suggestions"] = [
            value if session.pending.get("intent") == "PREPARE_PAYMENT" else f"Подготовь перевод на {value}"
            for value in identifiers
        ]
        return result
    if kind in {"UNKNOWN", "FOLLOW_UP"}:
        return _clarification_reply(session, text)
    if kind == "DEAL_UNSUPPORTED":
        return _reply("Сделки с договорами в текущей демо-версии не реализованы. Могу подготовить обычный платёж.")
    if kind == "CALENDAR_UNSUPPORTED":
        return _reply("Чтобы посмотреть ближайшие события, напишите «Мои напоминания».")
    if kind == "BALANCE":
        return handle_balance(session, steps, intent.get("account_hint"), intent.get("account_ordinal"))
    if kind == "RATES":
        return handle_rates(session, intent, steps)
    if kind == "LIMITS":
        return handle_limits(session, steps)
    if kind == "FEES":
        return handle_fees(session, steps)
    if kind == "TRANSFER_GUIDE":
        return _transfer_guide(session)
    if kind in {"BANK_FAQ", "UNP", "BIC", "SAFETY", "BANKING_GUIDE"}:
        return _guide_reply(session, kind)
    if kind == "TRANSACTIONS":
        return handle_transactions(session, intent, steps)
    if kind == "SUMMARY":
        return handle_summary(session, intent, steps)
    if kind == "FORECAST":
        return handle_forecast(session, intent, steps)
    if kind == "REPEAT_PAYMENT":
        return handle_repeat(session, intent, steps)
    if kind == "FIND_COUNTERPARTY":
        return handle_find(session, intent, steps)
    if kind == "PREPARE_PAYMENT":
        return handle_prepare(session, intent, steps)
    if kind == "INTERNAL_TRANSFER":
        return handle_internal_transfer(session, intent, steps)
    if kind == "PAYMENT_STATUS":
        return handle_status(session, intent, steps)
    if kind == "LIST_PAYMENTS":
        return handle_list_payments(session, intent, steps)
    if kind == "EDIT_PAYMENT":
        return handle_edit_payment(session, intent, steps)
    if kind == "DELETE_CONTACT":
        return handle_delete_contact(session, intent, steps)
    if kind == "WHY_REJECTED":
        return handle_why(session, intent, steps)
    if kind == "EXPLAIN":
        return handle_explain(session, steps)
    return _reply("Не понял запрос.", clarification=True)


_CONTEXT_INTENTS = {
    "PREPARE_PAYMENT", "INTERNAL_TRANSFER", "REPEAT_PAYMENT", "EDIT_PAYMENT",
    "FIND_COUNTERPARTY", "TRANSACTIONS", "FORECAST",
}
_PERIOD_INTENTS = {"TRANSACTIONS", "FORECAST", "SUMMARY"}


def _continue_request(text, intent, pending):
    if not pending:
        return intent
    internal_follow_up = (
        pending.get("intent") == "INTERNAL_TRANSFER"
        and intent["intent"] in {"FOLLOW_UP", "UNKNOWN", "FIND_COUNTERPARTY", "PREPARE_PAYMENT", "INTERNAL_TRANSFER"}
        and not intent.get("counterparty_query")
        and not intent.get("counterparty_id")
    )
    if not internal_follow_up and intent["intent"] not in {"FOLLOW_UP", "UNKNOWN", "FIND_COUNTERPARTY"}:
        return intent
    if intent["intent"] == "FIND_COUNTERPARTY" and re.search(r"найди|реквизит|покажи|кто", parser._norm(text)):
        return intent
    extra = {key: value for key, value in intent.items() if key != "intent" and value}
    # Незнакомая валюта снимается, как только пользователь назвал сумму в
    # поддерживаемой валюте (или в валюте, которую разбор уже распознал).
    if pending.get("unknown_currency") or extra.get("unknown_currency"):
        if extra.get("currency") or (extra.get("amount") and not intent.get("unknown_currency")):
            extra["unknown_currency"] = None
        elif not extra.get("unknown_currency"):
            extra["unknown_currency"] = pending["unknown_currency"]
    if pending.get("intent") == "INTERNAL_TRANSFER":
        awaiting = pending.get("_awaiting")
        if awaiting == "amount" and not extra.get("amount"):
            normalized = parser._norm(text).strip()
            mistyped_amount = re.fullmatch(r"([0-9]+(?:[.,][0-9]{1,2})?)\s*п", normalized)
            if mistyped_amount:
                extra["amount"] = mistyped_amount[1].replace(",", ".")
            elif re.fullmatch(r"[-−]?\d+(?:[.,]\d{1,2})?", normalized):
                extra["amount"] = normalized.replace(",", ".")
        if awaiting in {"source", "target"} and not extra.get("source_account_query") and not extra.get("target_account_query"):
            candidate = parser._bare_name(text)
            if candidate:
                key = "source_account_query" if awaiting == "source" else "target_account_query"
                extra[key] = candidate
        if text.lower().startswith("за "):
            extra["purpose"] = text[3:].strip(" .!?")[:200]
        extra.pop("counterparty_query", None)
        extra.pop("counterparty_id", None)
        return {**pending, **extra}
    if pending.get("_awaiting") in {"amount", "purpose"} and intent["intent"] == "UNKNOWN" and not extra.get("amount"):
        mistyped_amount = re.fullmatch(r"([0-9]+(?:[.,][0-9]{1,2})?)\s*п", parser._norm(text))
        if mistyped_amount:
            return {**pending, "amount": mistyped_amount[1].replace(",", ".")}
        if pending["_awaiting"] == "amount" or re.match(r"^[-−]?\d", text.strip()):
            return {**pending, "amount": None}
    if pending.get("_awaiting") == "purpose" and intent["intent"] in {"UNKNOWN", "FOLLOW_UP"} and not any(
        extra.get(key) for key in ("amount", "counterparty_query", "counterparty_id", "recipient_iban", "purpose")
    ):
        return {**pending, "purpose": text.removeprefix("за ").strip(" .!?")[:200]}
    if not extra.get("purpose") and pending["intent"] in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"}:
        extra["purpose"] = parser._purpose(" " + text) or pending["purpose"]
    if text.lower().startswith("за "):
        extra["purpose"] = text[3:].strip(" .!?")[:200]
    has_recipient = _transaction_query(pending) or _transaction_query(intent)
    if not has_recipient and not extra.get("recipient_iban") and not text.lower().startswith("за "):
        candidate = parser._bare_name(text)
        if candidate:
            extra["counterparty_query"] = candidate
    elif not any(extra.get(key) for key in ("counterparty_query", "counterparty_id", "amount", "recipient_iban")) and extra.get("purpose") == pending.get("purpose"):
        candidate = parser._bare_name(text)
        if candidate:
            extra["counterparty_query"] = candidate
    if extra.get("counterparty_query"):
        extra["counterparty_id"] = None
        if extra["counterparty_query"] != pending.get("counterparty_query"):
            extra.setdefault("recipient_iban", None)
    elif extra.get("counterparty_id") and extra["counterparty_id"] != pending.get("counterparty_id"):
        extra["counterparty_query"] = None
        extra.setdefault("recipient_iban", None)
    return {**pending, **extra}


def _save_context(session, intent, result, keep_pending=False):
    kind = intent["intent"]
    if not keep_pending:
        session.pending = intent if kind in _CONTEXT_INTENTS and result["clarification"] else {}
    if kind in _CONTEXT_INTENTS or kind in {
        "BALANCE", "PAYMENT_STATUS", "SUMMARY", "CONTACTS",
        "EDIT_PAYMENT", "LIST_PAYMENTS", "DELETE_CONTACT",
    }:
        session.memory.pop("explanation_payment_id", None)
        payment = result["draft"]
        if kind == "PAYMENT_STATUS" and result["steps"] and _ok(result["steps"][-1]):
            payment = result["steps"][-1]["result"]["payment"]
        if payment:
            session.memory["explanation_payment_id"] = payment["id"]
        summaries = [step["title"] + (f" — {step['error']}" if step["error"] else "") for step in result["steps"]]
        prefix = "Шаги: " + " → ".join(summaries) + ".\n\n" if summaries else ""
        session.last_explanation = prefix + result["reply"]
    if kind in _PERIOD_INTENTS:
        session.memory["last_period_intent"] = intent
    session.save(update_fields=["pending", "last_explanation", "memory"])


def _record_steps(session, result):
    events = []
    for step in result["steps"]:
        data = step["result"] or {}
        payment = data.get("payment") or data.get("draft") or {}
        outcome = {key: len(data[key]) for key in ("accounts", "transactions", "counterparties", "checks") if key in data}
        if "valid" in data:
            outcome["valid"] = data["valid"]
        if payment:
            outcome["payment_status"] = payment["status"]
        events.append(AgentToolEvent(
            session=session, request_id=step["request_id"], tool=step["tool"],
            http_status=step["http_status"], error_code=step["error_code"] or "",
            payment_id=payment.get("id", ""), outcome=outcome,
        ))
    AgentToolEvent.objects.bulk_create(events)


def process_message(session: ChatSession, text: str):
    # Keep reminder contents out of the model's conversation history.
    reminder_reply = reminders.chat(session, text)
    if reminder_reply is not None:
        reply, suggestions = reminder_reply
        session.save(update_fields=["memory"])
        result = {**_reply(reply), "suggestions": suggestions}
        if "Сохранить напоминание" in suggestions:
            result["reminder"] = session.memory["reminder_preview"]["event_json"]
        return result
    result = _process_message(session, text)
    if not result["suggestions"] and not result.get("contact_form") and (result["clarification"] or not result["steps"]):
        result["suggestions"] = _dynamic_suggestions(session, text)
    if not (result.get("model_reply") or result.get("skip_narration")) and result["reply"] != OUT_OF_SCOPE_TEXT:
        result = narration.narrate(session, text, result)
    if result.get("reply_narration"):
        result["mode"] = "local-llm"
    result.pop("small_talk", None)
    result.pop("model_reply", None)
    result.pop("skip_narration", None)
    _record_steps(session, result)
    turns = session.memory.get("turns", [])
    visible = result.get("reply_narration") or result["reply"]
    session.memory["turns"] = [*turns, {"user": text[:1000], "assistant": visible[:1200]}][-40:]
    session.save(update_fields=["memory"])
    return result


def _remember_explanation(session, result):
    """Справочный ответ становится последним объяснением, а не старая ошибка."""
    session.last_explanation = result["reply"]
    memory = dict(session.memory or {})
    memory.pop("explanation_payment_id", None)
    session.memory = memory
    session.save(update_fields=["last_explanation", "memory"])


def _transfer_guide(session=None):
    result = _reply(knowledge.answer("TRANSFER_GUIDE"))
    result["suggestions"] = ["Подготовь перевод", "Покажи контакты"]
    # Инструкция выверена; нарратор не должен подменять её деталями из истории диалога.
    result["skip_narration"] = True
    if session is not None:
        _remember_explanation(session, result)
    return result


# Справочный вопрос объясняет порядок или реквизиты, но не запускает платёж.
_GUIDE_QUESTION_RE = re.compile(
    r"(?:^|[\s,.;:!?])(?:как|каким\s+образом|что\s+такое|что\s+значит|"
    r"объясни(?:те)?|расскажи(?:те)?|подскажи(?:те)?|"
    r"где\s+(?:посмотреть|найти|указан\w*)|можно\s+ли)\b",
    re.IGNORECASE,
)
# «Объясни» — локальный разбор прошлого ответа только для коротких уточнений.
# «Объясни, что такое эквайринг» — новый вопрос, его разбирает модель.
_EXPLAIN_FOLLOW_UP_RE = re.compile(
    r"(?:а\s+)?(?:"
    r"объясни(?:те)?(?:\s+(?:пожалуйста|это|мне))?|"
    r"поясни(?:те)?(?:\s+(?:пожалуйста|это))?|"
    r"почему(?:\s+ты)?(?:\s+так)?(?:\s+(?:решил\w*|считаешь|думаешь|решили))?|"
    r"откуда(?:\s+ты)?(?:\s+это)?(?:\s+(?:взял\w*|узнал\w*))?|"
    r"как\s+ты\s+(?:посчитал\w*|получил\w*|узнал\w*|понял\w*)|"
    r"(?:расскажи(?:те)?\s+)?подробнее"
    r")"
)
_GUIDE_DATA_INTENTS = {
    "BALANCE", "RATES", "TRANSACTIONS", "SUMMARY", "FORECAST",
    "PAYMENT_STATUS", "WHY_REJECTED", "LIMITS", "FEES",
}
_GUIDE_HINTS = (
    (re.compile(r"\b(?:iban|и[бб]ан)\b"), "BANK_FAQ"),
    (re.compile(r"\bунп\b"), "UNP"),
    (re.compile(r"\b(?:бик|bic)\b"), "BIC"),
    (re.compile(r"безопас|реальн\w*\s+деньг|мошенник|доверя"), "SAFETY"),
    (re.compile(r"комисси|тариф|сколько\s+стоит|стоимость"), "FEES"),
    (re.compile(r"лимит|максимальн|сколько\s+можно"), "LIMITS"),
)
_SCHEME_RE = re.compile(r"схем|этап|как\s+(?:это\s+)?(?:работает|устроен|проходит)|из\s+чего\s+состоит")
_SCHEME_TOPIC_RE = re.compile(r"платеж|перевод|перечисл|операц|сч[её]т|банк")
_GUIDE_PAYMENT_RE = re.compile(r"перевест|перевод|перечисл|платеж|оплат|заплат|отправ\w*\s+деньг|сч[её]т")
_GUIDE_SUGGESTIONS = {
    "TRANSFER_GUIDE": ["Подготовь перевод", "Покажи контакты"],
    "BANK_FAQ": ["Подготовь перевод", "Покажи контакты"],
    "UNP": ["Подготовь перевод", "Покажи контакты"],
    "BIC": ["Подготовь перевод", "Покажи контакты"],
    "SAFETY": ["Что ты умеешь?", "Подготовь перевод"],
    "BANKING_GUIDE": ["Подготовь перевод", "Как подтвердить платёж?"],
}


def _is_explain_follow_up(normalized):
    return bool(_EXPLAIN_FOLLOW_UP_RE.fullmatch(normalized))

# Широкие финансовые темы не входят в демо. Их нельзя превращать в получателя платежа.
_SCOPE_TOPICS = (
    (re.compile(r"\bналог\w*"), "налоги"),
    (re.compile(r"\b(?:кредит\w*|ипотек\w*|займ\w*|заем\w*|овердрафт\w*)"), "кредиты"),
    (re.compile(r"\b(?:эквайринг\w*|вклад\w*|депозит\w*|страхов\w*|инвестиц\w*)"), "этот финансовый продукт"),
)
_SCOPE_DATA_INTENTS = {
    "BALANCE", "RATES", "TRANSACTIONS", "SUMMARY", "FORECAST",
    "PAYMENT_STATUS", "WHY_REJECTED", "EXPLAIN", "LIST_PAYMENTS",
}
_SCOPE_TOPIC_WORDS = {
    "налог", "налоги", "налогов", "налогам", "налогах", "налогом",
    "кредит", "кредиты", "кредита", "кредитов", "кредитам", "кредитах",
    "ипотека", "ипотеку", "ипотеки", "займ", "займа", "займы", "заем", "заема",
    "эквайринг", "вклад", "вклады", "вклада", "депозит", "депозиты",
    "страховка", "страховку", "инвестиции", "инвестиций",
}
_SCOPE_REQUEST_RE = re.compile(
    r"\b(?:как|где|когда|можно|подскаж\w*|объясн\w*|расскаж\w*|помог\w*|"
    r"нужн\w*|хочу|хотел\w*|дай(?:те)?|оформ\w*|получ\w*|откр\w*|покаж\w*)\b",
    re.IGNORECASE,
)


def _topic_only(query):
    words = parser._norm(query or "").split()
    return bool(words) and all(
        word in _SCOPE_TOPIC_WORDS or word in parser.STOPWORDS for word in words
    )


def _scope_topic(normalized, rules):
    """Возвращает широкую финансовую тему, которую демо не раскрывает, или None."""
    if rules["intent"] in _SCOPE_DATA_INTENTS:
        return None
    query = rules.get("counterparty_query")
    if query and not _topic_only(query):
        return None
    topic = next((label for pattern, label in _SCOPE_TOPICS if pattern.search(normalized)), None)
    if not topic:
        return None
    if not (
        _topic_only(query)
        or _SCOPE_REQUEST_RE.search(normalized)
        or _GUIDE_QUESTION_RE.search(normalized)
    ):
        return None
    return topic


def _scope_topic_reply(normalized, rules):
    """Налоги и кредиты — вне демо; не ищем их как получателя платежа."""
    topic = _scope_topic(normalized, rules)
    if not topic:
        return None
    result = _reply(
        f"Тема «{topic}» в демо не раскрывается. Уточните задачу: могу показать остатки, "
        "операции или подготовить платёж.",
        clarification=True,
    )
    result["suggestions"] = ["Сколько денег на счетах?", "Покажи последние операции", "Подготовь перевод"]
    return result


# Команда — это побуждение с глаголом, а не любое упоминание «перевода».
# Вводные слова («ну», «кароче», «мне надо») не мешают распознать команду.
_PAY_COMMAND_RE = re.compile(
    r"^(?:(?:ну|ладно|так|короче|кароче|слушай(?:те)?|давай(?:те)?|пожалуйста|плиз|"
    r"мне|надо|нужно|хочу|хотел(?:а)?)[\s,]+)*"
    r"(?:переведи(?:те)?|оплати(?:те)?|заплати(?:те)?|подготовь(?:те)?|"
    r"отправь(?:те)?|перечисли(?:те)?|скинь(?:те)?|закинь(?:те)?|"
    r"сделай(?:те)?\s+(?:перевод|плат[её]ж|оплату))\b",
    re.IGNORECASE,
)
# Смена состояния допустима только по явной команде, без ожидающего черновика.
_STATE_CHANGING_INTENTS = {
    "PREPARE_PAYMENT", "INTERNAL_TRANSFER", "REPEAT_PAYMENT", "EDIT_PAYMENT", "DELETE_CONTACT",
}
# Вопрос, отрицание или рассуждение: сначала понять просьбу, потом что-то менять.
_QUESTION_RE = re.compile(
    r"^(?:(?:а|и|ну|так|ладно|короче|слушай(?:те)?|скажи(?:те)?)[\s,]+)*"
    r"(?:что|как|почему|зачем|где|когда|кто|сколько|какой|какая|какие|каких|"
    r"можно\s+ли|есть\s+ли|стоит\s+ли|расскажи(?:те)?|объясни(?:те)?|интересно|"
    r"подскажи(?:те)?|напомни(?:те)?)\b",
    re.IGNORECASE,
)
# Вопрос о порядке: даже с глаголом «перевести» это просьба объяснить, а не команда.
_STRONG_QUESTION_RE = re.compile(
    r"^(?:(?:а|и|ну|так|ладно|короче|слушай(?:те)?)[\s,]+)*"
    r"(?:как|каким\s+образом|что\s+такое|что\s+значит|почему|зачем|где|когда|кто|"
    r"можно\s+ли|есть\s+ли|стоит\s+ли|расскажи(?:те)?|объясни(?:те)?|"
    r"подскажи(?:те)?|интересно|напомни(?:те)?)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(?:не\s+(?:хочу|хотел\w*|надо|нужно|буду|стану|перевод\w*|плат\w*|оплач\w*|"
    r"отправ\w*|нужен|нужна)|ничего\s+не)\b",
    re.IGNORECASE,
)
# Побуждение к платежу в любом месте фразы: «не хочу переводить Ивану, переведи Петру».
_PAY_VERB_RE = re.compile(
    r"\b(?:переведи(?:те)?|оплати(?:те)?|заплати(?:те)?|подготовь(?:те)?|"
    r"отправь(?:те)?|перечисли(?:те)?|скинь(?:те)?|закинь(?:те)?)\b",
    re.IGNORECASE,
)


def _starts_as_question(text):
    return bool(_QUESTION_RE.search(text))


def _is_refusal(text):
    return bool(_NEGATION_RE.search(text)) and not _PAY_VERB_RE.search(text)


def _question_or_negation(text):
    if _is_refusal(text) or _STRONG_QUESTION_RE.search(text):
        return True
    # «Что ж, переведи 500 маме» — команда, несмотря на вводное «что».
    if _PAY_VERB_RE.search(text):
        return False
    return _starts_as_question(text)


# Ответ на отказ в демо-режиме: без модели, но по смыслу сообщения.
_NO_PAYMENT_TEXT = (
    "Понял, ничего не перевожу и не отправляю. Могу показать баланс, последние "
    "операции или подготовить платёж, когда понадобится."
)
# «Стоп» — команда остановки, а не тема для уточнения. Полный разбор фразы
# остаётся за моделью, но одиночную команду обрабатываем сразу.
_STOP_RE = re.compile(
    r"(?:стоп|останови(?:те)?(?:сь)?|прекрати(?:те)?|хватит|отбой|"
    r"не\s+надо|не\s+нужно|передумал(?:а)?)"
    r"(?:\s+(?:это|всё|все))?(?:\s*,?\s*(?:пожалуйста|пожалуйсто))?",
    re.IGNORECASE,
)


def _stop_reply(session, normalized):
    """Сбрасывает подготовку платежа, карточку контакта и настройку напоминания."""
    if not _STOP_RE.fullmatch(normalized):
        return None
    had_pending = bool(session.pending)
    had_contact = bool(session.memory.get("new_contact"))
    had_reminder = bool(session.memory.pop("reminder_preview", None))
    had_reminder = bool(session.memory.pop("reminder_missing_date", None)) or had_reminder
    if had_contact:
        session.memory.pop("new_contact", None)
    if had_pending:
        session.pending = {}
    if had_pending or had_contact or had_reminder:
        session.save(update_fields=["pending", "memory"])
        result = _reply("Остановил. Ничего не отправлено и не сохранено.")
    else:
        result = _reply(
            "Сейчас ничего не выполняется. Если открыт черновик, "
            "отмените его кнопкой «Отмена» в карточке."
        )
    # Ответ на команду не переписываем моделью и не помечаем как сбой модели.
    result["skip_narration"] = True
    return result


def _broad_finance_topic(normalized, rules):
    """Общий финансовый вопрос (не команда) о теме, которую демо не раскрывает."""
    if rules["intent"] in _SCOPE_DATA_INTENTS and not (
        rules["intent"] == "EXPLAIN" and not _is_explain_follow_up(normalized)
    ):
        return False
    if rules.get("counterparty_id") or rules.get("recipient_iban") or rules.get("account_iban"):
        return False
    if _PAY_COMMAND_RE.search(normalized):
        return False
    if not any(pattern.search(normalized) for pattern, _ in _SCOPE_TOPICS):
        return False
    return bool(
        _SCOPE_REQUEST_RE.search(normalized)
        or _GUIDE_QUESTION_RE.search(normalized)
        or _topic_only(rules.get("counterparty_query"))
    )


def _guide_intent(normalized, rules):
    """Возвращает справочный интент для вопроса о порядке, а не для команды."""
    if rules["intent"] in _GUIDE_DATA_INTENTS:
        return None
    if not _GUIDE_QUESTION_RE.search(normalized) or not _BANKING_TERMS.search(normalized):
        return None
    if re.search(r"как\s+(?:ты\s+)?(?:посчитал|получил|узнал)", normalized):
        return None
    # Конкретный получатель или реквизиты означают команду, даже если есть «как».
    if (
        rules["counterparty_id"] or rules.get("recipient_iban") or rules.get("account_iban")
        or parser.NAME_RE.search(normalized) or parser.IBAN_RE.search(normalized)
        or parser.PHONE_RE.search(normalized) or parser.CP_ID_RE.search(normalized)
    ):
        return None
    for pattern, intent in _GUIDE_HINTS:
        if pattern.search(normalized):
            return intent
    if _SCHEME_RE.search(normalized) and _SCHEME_TOPIC_RE.search(normalized):
        return "BANKING_GUIDE"
    if _GUIDE_PAYMENT_RE.search(normalized):
        return "TRANSFER_GUIDE"
    return None


def _guide_reply(session, kind):
    if kind == "TRANSFER_GUIDE":
        return _transfer_guide(session)
    if kind == "FEES":
        result = handle_fees(session, [])
    elif kind == "LIMITS":
        result = handle_limits(session, [])
    else:
        result = _reply(knowledge.answer(kind))
        result["suggestions"] = list(_GUIDE_SUGGESTIONS.get(kind, ["Подготовь перевод"]))
        _remember_explanation(session, result)
    # Справочный ответ выверен: нарратору нечего в нём переписывать.
    result["skip_narration"] = True
    return result


_BANKING_TERMS = re.compile(
    r"\b(?:банк\w*|плат[её]ж\w*|перевод\w*|перевест\w*|перевед\w*|перев[её]л\w*|перечисл\w*|"
    r"оплат\w*|заплат\w*|оплач\w*|плат(?:ить|ите|ишь|ит|ил\w*|ила|или)\b|"
    r"контрагент\w*|получател\w*|контакт\w*|справочник\w*|черновик\w*|реквизит\w*|"
    r"баланс\w*|остат\w*|сч[её]т\w*|счет\w*|деньг\w*|денег\w*|средств\w*|рубл\w*|"
    r"транзакц\w*|операц\w*|расход\w*|поступлен\w*|доход\w*|списан\w*|зачислен\w*|выписк\w*|"
    r"курс\w*|котиров\w*|валют\w*|доллар\w*|евро|юан\w*|фунт\w*|злот\w*|рупи\w*|"
    r"byn|usd|eur|ип|ооо|оао|зао|пао|руп|одо|унп|iban|и[бб]ан|бик|"
    r"лимит\w*|комисси\w*|тариф\w*|налог\w*|зарплат\w*|аванс\w*|возврат\w*|долг\w*|"
    r"кредит\w*|овердрафт\w*|карт(?:а|ы|е|у|ой|ам|ами|ах)\b|эквайринг\w*|касс\w*|"
    r"наличн\w*|банкомат\w*|безопас\w*|мошенник\w*|подтвержд\w*|отмен\w*|"
    r"статус\w*|покупк\w*|трат\w*|потрат\w*)\b",
    re.IGNORECASE,
)


def _fuzzy_banking_word(text):
    """Ловит опечатки в банковских словах: «балнс», «перевсти», «камиссия»."""
    for word in re.findall(r"[а-яa-z]{4,}", text):
        if get_close_matches(word, _BANKING_VOCAB, n=1, cutoff=0.87):
            return True
    return False


def _banking_request(normalized, rules, faq, summary_requested, period_follow_up):
    return bool(
        faq or summary_requested or period_follow_up
        or _BANKING_TERMS.search(normalized)
        or _fuzzy_banking_word(normalized)
        or rules["intent"] in _TRUSTED_INTENTS
        or rules["counterparty_id"] or rules.get("recipient_iban") or rules["payment_id"]
    )


@transaction.atomic
def save_contact(session, fields):
    if not permissions(session)["contacts_create"]:
        return _permission_denied("contacts_create")
    contact = create_demo_contact(session.client_id, **fields)
    session.memory.pop("new_contact", None)
    session.last_counterparty_id = contact.pk
    result = _reply(f"Демо-контакт «{contact.name}» сохранён.")
    if session.pending.get("intent") == "PREPARE_PAYMENT" and session.pending.get("_awaiting") == "recipient":
        session.pending.update(counterparty_id=contact.pk, counterparty_query=None, recipient_iban=None)
        result["suggestions"] = ["Продолжить перевод"]
    session.save(update_fields=["pending", "last_counterparty_id", "memory"])
    return result


def _contact_message(session, text, normalized):
    proposal = session.memory.get("new_contact")
    if normalized == "сохранить контакт" and proposal:
        try:
            return save_contact(session, proposal)
        except ApiError as exc:
            session.memory.pop("new_contact", None)
            return _reply(exc.message, error=exc.code, clarification=True)
    if normalized == "отменить добавление контакта" and proposal:
        session.memory.pop("new_contact", None)
        return _reply("Добавление контакта отменено.")
    if normalized == "продолжить перевод" and session.pending.get("intent") == "PREPARE_PAYMENT":
        intent = session.pending.copy()
        result = handle_prepare(session, intent, [])
        _save_context(session, intent, result)
        return result
    command = re.match(r"^(?:добавь(?:те)?|добавить|создай(?:те)?|создать)\s+контакт\b\s*(.*)", text, re.I | re.S)
    if not command:
        return None
    if not permissions(session)["contacts_create"]:
        return _permission_denied("contacts_create")
    details = command[1].strip()
    unp = re.search(r"\bУНП\s*[:=]?\s*(\d{9})\b", details, re.I)
    iban = parser.IBAN_RE.search(details)
    name = re.split(r"\b(?:УНП|IBAN)\b", details, maxsplit=1, flags=re.I)[0].strip(' ;,«»"')
    if not unp or not iban or not 2 <= len(name) <= 120:
        session.memory.pop("new_contact", None)
        result = _reply("Заполните карточку демо-контакта и нажмите «Сохранить контакт».")
        result.update(contact_form={"name": name[:120]}, suggestions=[])
        return result
    fields = {"name": name, "unp": unp[1], "iban": iban[0].upper()}
    session.memory["new_contact"] = fields
    result = _reply(f"Добавить «{name}» в демо-справочник?\nУНП: {fields['unp']}\nIBAN: {fields['iban']}")
    result["suggestions"] = ["Сохранить контакт", "Отменить добавление контакта"]
    return result


def _small_talk_reply(normalized):
    """Короткие светские реплики для режима без модели."""
    if re.fullmatch(r"привет|приветствую|здравствуй(?:те)?|добрый (?:день|вечер)|доброе утро", normalized):
        return {**_reply(GREETING_TEXT), "small_talk": True}
    if re.fullmatch(r"(?:(?:привет|здравствуй(?:те)?|добрый день)[, !.]+)?(?:как дела|как ты|как настроение)", normalized):
        return {**_reply(choice((
            "Привет! Всё хорошо. Давай вернёмся к работе. С чего начнём?",
            "Всё в порядке, спасибо! Что посмотрим сегодня?",
            "Спасибо, что спросили. Я на связи. Чем помочь с делами?",
        ))), "small_talk": True}
    if re.fullmatch(r"(?:спасибо(?: большое)?|огромное спасибо|благодарю|выручил(?:а)?|очень помог(?:ла)?)(?: за помощь)?", normalized):
        return {**_reply("Пожалуйста! Если понадобится помощь, я на связи."), "small_talk": True}
    if re.fullmatch(r"(?:пока|до свидания|до встречи|увидимся|спокойной ночи)", normalized):
        return {**_reply("До связи! Хорошего дня."), "small_talk": True}
    if re.fullmatch(r"(?:ты тут|ты здесь|ты на связи|на связи|как сам|как сама|как вы|что нового|чем занят(?:а|ы)?)", normalized):
        return {**_reply(choice((
            "Я здесь и готов помочь. Что посмотрим?",
            "На связи. Можем проверить остатки, операции или подготовить платёж.",
        ))), "small_talk": True}
    return None


def _is_small_talk(normalized):
    """Светская реплика: приветствие, благодарность, прощание, «как дела»."""
    return _small_talk_reply(normalized) is not None


def _faq_reply(session, faq):
    if not faq:
        return None
    if faq != "TRANSFER_GUIDE" and knowledge.has_answer(faq):
        if faq in {"BANK_FAQ", "UNP", "BIC", "SAFETY", "BANKING_GUIDE"}:
            return _guide_reply(session, faq)
        return _reply(knowledge.answer(faq))
    if faq == "TRANSFER_GUIDE":
        return _transfer_guide(session)
    return None


def _merge_model_intent(plan, rules):
    """План модели задаёт интент, а точные параметры из правил заполняют пропуски."""
    intent = {**rules, "intent": plan["intent"]}
    for key in llm.TEXT_FIELDS:
        if plan.get(key) not in (None, ""):
            intent[key] = plan[key]
    if plan.get("days") is not None:
        intent["days"] = plan["days"]
    if plan.get("uses_previous_counterparty"):
        intent["uses_previous_counterparty"] = True
    return intent


def _model_reply_result(session, text, reply, intent, mode="local-llm"):
    result = _reply(reply)
    result.update(mode=mode, model_reply=True, intent=intent)
    result["suggestions"] = _dynamic_suggestions(session, text)
    return result


_CONVERSATIONAL_INTENTS = {"CHAT", "FINANCE_QA", "OUT_OF_SCOPE"}
_GUIDE_INTENTS = {"TRANSFER_GUIDE", "BANK_FAQ", "UNP", "BIC", "SAFETY", "BANKING_GUIDE"}
# Подстраховка, если небольшая модель ошиблась с разговорным интентом.
_FINANCE_TERMS = re.compile(
    r"\b(?:финанс\w*|экономик\w*|инфляц\w*|дефляц\w*|налог\w*|бюджет\w*|кредит\w*|"
    r"ипотек\w*|займ\w*|заем\w*|вклад\w*|депозит\w*|страхов\w*|инвестиц\w*|акци\w*|"
    r"облигац\w*|дивиденд\w*|хедж\w*|бирж\w*|брокер\w*|капитал\w*|лизинг\w*|"
    r"факторинг\w*|аудит\w*|патент\w*|пошлин\w*|ндс\b|ндфл\b|усн\b|енвд\b|"
    r"эквайринг\w*|предпринимател\w*|бизнес\w*|прибыл\w*|убыт\w*|выручк\w*|"
    r"бухгалтер\w*|отчетност\w*|подоходн\w*|пенси\w*|зарплат\w*|сбережен\w*|"
    r"накоплен\w*|криптовалют\w*|блокчейн\w*|биткоин\w*|токен\w*|"
    r"банк\w*|плат[её]ж\w*|перевод\w*|сч[её]т\w*|баланс\w*|процент\w*|ставк\w*)\b",
    re.IGNORECASE,
)
_HELP_QUESTION_RE = re.compile(
    r"(?:что\s+(?:ты|вы)\s+(?:умеешь|можешь)|"
    r"чем\s+(?:ты|вы)\s+можешь\s+помочь|"
    r"какие\s+(?:у\s+(?:тебя|вас)\s+)?возможности|"
    r"(?:твои|ваши)\s+возможности|"
    r"что\s+умеет\s+помощник|как\s+пользоваться\s+помощником)",
    re.IGNORECASE,
)
# Общий финансовый ответ не должен превращаться в рассказ о процедурах демо-банка.
_DEMO_PROCEDURE_RE = re.compile(
    r"(?:демо-?банк|в\s+демо(?:-|\s)?(?:режиме|банке)|"
    r"комисси\w*\s+не\s+начисля|созда\w*\s+контакт|"
    r"подтверд\w*\s+и\s+отправ\w*|симуляц\w*)",
    re.IGNORECASE,
)
# В общем ответе нельзя называть точные ставки и сроки, но иллюстративные суммы допустимы.
_SPECIFIC_FINANCE_RE = re.compile(
    r"(?:ставк\w*[^.!?]{0,24}\d|\d+\s*(?:%|процент\w*)"
    r"|(?:до|на\s+срок|сроком|в\s+течение)\s+\d+\s*(?:лет|год\w*|месяц\w*|дн\w*))",
    re.IGNORECASE,
)
_OUT_OF_SCOPE_RE = re.compile(
    r"(?:вне\s+(?:моей\s+)?(?:роли|компетенц\w*|темы)|"
    r"за\s+пределами\s+(?:моей\s+)?(?:роли|компетенц\w*|банковск\w*|финансов\w*)|"
    r"не\s+относ\w*\s+к\s+(?:\w+\s+){0,2}?(?:банк\w*|финанс\w*|мо\w+\s+рол\w*|моим\s+возможностям)|"
    r"не\s+связан\w*\s+с\s+(?:банк\w*|финанс\w*)|"
    r"не\s+входит\s+в\s+(?:мои\s+)?(?:возможности|компетенц\w*|роль|тему)|"
    r"не\s+(?:могу|умею)\s+(?:ответить|помочь|обсуждать|комментировать)|"
    r"не\s+по\s+(?:моей|банковской)\s+теме|не\s+моя\s+тема|"
    r"только\s+(?:по\s+)?(?:банковск\w*|финансов\w*)|"
    r"помогаю\s+(?:только\s+)?(?:с\s+)?(?:банковск\w*|финансов\w*)|"
    r"(?:банковск\w*|финансов\w*)\s+(?:задач|вопрос|тем|обслуж\w*)|"
    r"мо\w+\s+рол\w*|демо-?банк)",
    re.IGNORECASE,
)
_BAD_TAX_DETAIL_RE = re.compile(
    r"(?:алимент|налог\s+на\s+имущество|транспортн\w*\s+налог|земельн\w*\s+налог)",
    re.IGNORECASE,
)
_ADVICE_TOPIC_RE = re.compile(
    r"\b(?:налог\w*|кредит\w*|ипотек\w*|займ\w*|заем\w*|инвестиц\w*|страхов\w*)\b",
    re.IGNORECASE,
)
_ADVICE_DISCLAIMER = " Это общая информация, а не индивидуальная консультация."
_CHAT_BAD_RE = re.compile(
    r"(?:чек-?лист|подтвержд\w*|черновик\w*|сч[её]т\s+списания|назначени\w*)",
    re.IGNORECASE,
)
# Какие слова ожидаются в светском ответе на конкретную реплику.
_CHAT_REPLY_RULES = (
    (re.compile(r"спасибо|благодар"), re.compile(r"пожалуйста|рад\w*|обращайтесь|не\s+за\s+что")),
    (re.compile(r"как\s+(?:дела|ты|настроение)"), re.compile(r"хорошо|отлично|в\s+порядке|прекрасно|нормально|на\s+связи")),
    (re.compile(r"пока|до\s+свидания|до\s+встречи|увидимся|спокойной\s+ночи"), re.compile(r"до\s+свидания|до\s+связи|до\s+встречи|всего\s+доброго|хорошего\s+дня|пока")),
    (re.compile(r"привет|здравствуй|добрый\s+(?:день|вечер)|доброе\s+утро"), re.compile(r"привет|здравствуй|добрый|доброе|рад\w*")),
)


_CHAT_RECIPROCAL_RE = re.compile(
    r"(?:(?:а\s+)?(?:у\s+вас|у\s+тебя|вы\s+как|ты\s+как|вам\s+как|тебе\s+как)|"
    r"(?:и|а)\s+(?:вам|тебе)\s*\?|"
    r"как\s+(?:вы|ты|сам\w*|здоровье)|здоровье\s*\?|"
    r"вс[её]\s+хорошо\s*\?|отдыха\w*|что\s+нового)",
    re.IGNORECASE,
)


def _chat_reply_ok(text, reply):
    """Светский ответ должен соответствовать реплике, а не быть случайной фразой."""
    low = text.casefold()
    rlow = reply.casefold()
    if re.search(r"как\s+(?:дела|ты|настроение)", low) and _CHAT_RECIPROCAL_RE.search(reply):
        return False
    for question, expected in _CHAT_REPLY_RULES:
        if question.search(low):
            return bool(expected.search(rlow))
    return True


def _sane_conversational_intent(normalized, kind):
    """Не даёт модели назвать светской репликой обычный вопрос или наоборот."""
    if kind in {"CHAT", "GREETING"}:
        if _is_small_talk(normalized):
            return "CHAT"
        return "FINANCE_QA" if _FINANCE_TERMS.search(normalized) else "OUT_OF_SCOPE"
    if kind == "OUT_OF_SCOPE" and _FINANCE_TERMS.search(normalized) and not _OFF_TOPIC_RE.search(normalized):
        # Вопрос про банк или финансы — не повод отказываться, даже если планировщик ошибся.
        return "FINANCE_QA"
    if kind == "FINANCE_QA" and not _FINANCE_TERMS.search(normalized):
        return "OUT_OF_SCOPE"
    if kind == "HELP" and not _HELP_QUESTION_RE.search(normalized):
        return "FINANCE_QA" if _FINANCE_TERMS.search(normalized) else "OUT_OF_SCOPE"
    return kind


def _echoes_dialogue(reply, recent):
    low = reply.casefold().strip()
    for turn in recent[-3:]:
        question = (turn.get("user") or "").casefold().strip(" ?.!")
        if len(question) >= 8 and (low.startswith(question) or f"«{question}" in low):
            return True
    return False


def _conversation_reply_ok(text, reply, kind, recent):
    if not narration.conversation_grounded(reply, kind):
        return False
    if _echoes_dialogue(reply, recent):
        return False
    if kind == "FINANCE_QA" and _DEMO_PROCEDURE_RE.search(reply):
        return False
    if kind == "FINANCE_QA" and _SPECIFIC_FINANCE_RE.search(reply):
        # Общий ответ не должен называть точные ставки, суммы или сроки.
        return False
    if kind == "FINANCE_QA" and "налог" in text.casefold() and _BAD_TAX_DETAIL_RE.search(reply):
        return False
    if kind == "OUT_OF_SCOPE" and not _OUT_OF_SCOPE_RE.search(reply):
        return False
    if kind == "CHAT" and not _chat_reply_ok(text, reply):
        return False
    if kind == "CHAT" and not _BANKING_TERMS.search(text) and _CHAT_BAD_RE.search(reply):
        return False
    return True


def _conversation_hint(kind, text):
    if kind == "OUT_OF_SCOPE":
        return (
            "Скажи прямо, что вопрос вне твоей роли, и коротко предложи банковскую "
            "или финансовую задачу. Не начинай новую финансовую тему."
        )
    if kind == "CHAT":
        low = text.casefold()
        if "спасибо" in low or "благодар" in low:
            return (
                "Поблагодари в ответ одним коротким предложением, например «Пожалуйста, "
                "рад помочь». Не упоминай платежи, подтверждение и банковские процедуры."
            )
        if "как дела" in low or "как ты" in low:
            return (
                "Коротко ответь, что всё хорошо, и предложи помощь. "
                "Не задавай никаких вопросов о собеседнике и его состоянии, даже «всё хорошо?»."
            )
        return "Поздоровайся или попрощайся коротко и естественно. Не упоминай банковские процедуры."
    if kind == "FINANCE_QA":
        return (
            "Предыдущий ответ нарушил правила. Не повторяй прошлые вопросы, не упоминай "
            "демо-банк, комиссии, контакты и подтверждение платежа, не перечисляй конкретные "
            "виды налогов. Не называй точные ставки, проценты и сроки; бытовой пример "
            "с числами допустим. Ответь только на текущий вопрос."
        )
    return "Ответь коротко и естественно на текущую реплику."


def _answer_conversation(text, kind, recent):
    """Свободный ответ с повторными попытками, если модель нарушила ограничения."""
    hint = None
    for _ in range(3):
        reply = llm.answer(text, kind, recent, hint=hint)
        if _conversation_reply_ok(text, reply, kind, recent):
            if kind == "FINANCE_QA" and _ADVICE_TOPIC_RE.search(text) and "консультац" not in reply.casefold():
                reply = reply.rstrip() + _ADVICE_DISCLAIMER
            return reply
        hint = _conversation_hint(kind, text)
    raise llm.ModelUnavailable


def _model_turn(session, text, normalized, rules, faq, pending, recent, forced_intent=None):
    """Один ход модели: свободный ответ или разбор команды с проверенными инструментами."""
    plan = None
    if forced_intent:
        kind = forced_intent
    else:
        plan = llm.plan(
            text, pending, session.last_counterparty_id, recent, session.last_payment_id,
        )
        kind = plan["intent"]
        sane = _sane_conversational_intent(normalized, kind)
        if sane != kind:
            plan = llm.plan(
                text, pending, session.last_counterparty_id, recent, session.last_payment_id,
                hint=(
                    "CHAT и GREETING допустимы только для светских реплик. HELP — только для "
                    "вопросов о возможностях помощника. Текущее сообщение — не светская реплика "
                    "и не вопрос о возможностях. Выбери FINANCE_QA для общего финансового вопроса, "
                    "OUT_OF_SCOPE для темы вне банка или рабочий интент для команды."
                ),
            )
            kind = _sane_conversational_intent(normalized, plan["intent"])

    if kind in _GUIDE_INTENTS:
        intent = {**rules, "intent": kind}
        result = _dispatch(session, intent, text)
        _save_context(session, intent, result)
        result["mode"] = "local-llm"
        result["intent"] = kind
        return result

    if kind in _CONVERSATIONAL_INTENTS:
        reply = _answer_conversation(text, kind, recent)
        return _model_reply_result(session, text, reply, kind)

    if kind == "HELP":
        intent = {**rules, "intent": "HELP"}
        result = _dispatch(session, intent, text)
        _save_context(session, intent, result)
        result["mode"] = "local-llm"
        result["intent"] = "HELP"
        # Возможности демо перечислены точно; не даём нарратору добавить несуществующие.
        result["skip_narration"] = True
        return result

    if kind in {"UNKNOWN", "FOLLOW_UP"}:
        # Модель не выбрала рабочий интент, но вопрос банковский: отвечаем свободно,
        # а не показываем шаблонное «Уточните…». Платёж из такого ответа не исполняется.
        if _FINANCE_TERMS.search(normalized):
            reply = _answer_conversation(text, "FINANCE_QA", recent)
            return _model_reply_result(session, text, reply, "FINANCE_QA")
        reply = _answer_conversation(text, "OUT_OF_SCOPE", recent)
        return _model_reply_result(session, text, reply, "OUT_OF_SCOPE")
    if plan is None:
        return None

    intent = _merge_model_intent(plan, rules)
    intent = _continue_request(text, intent, pending)
    if intent["intent"] in _STATE_CHANGING_INTENTS and not pending and _question_or_negation(normalized):
        # Пользователь спрашивает, рассуждает или отказывается от перевода. Сначала
        # отвечаем по смыслу; черновик и списание из такого сообщения не появляются.
        kind = "FINANCE_QA" if _FINANCE_TERMS.search(normalized) else "OUT_OF_SCOPE"
        reply = _answer_conversation(text, kind, recent)
        return _model_reply_result(session, text, reply, kind)
    if intent["intent"] in {"UNKNOWN", "FOLLOW_UP"}:
        return None
    result = _dispatch(session, intent, text)
    interrupted_payment = pending.get("intent") in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"} and intent["intent"] not in {
        "PREPARE_PAYMENT", "REPEAT_PAYMENT",
    }
    _save_context(
        session, intent, result,
        keep_pending=interrupted_payment or intent["intent"] in {"EXPLAIN", "WHY_REJECTED"},
    )
    result["mode"] = "local-llm"
    result["intent"] = intent["intent"]
    return result


def _process_message(session: ChatSession, text: str):
    normalized = parser._norm(text).strip(" .!?")
    stop_reply = _stop_reply(session, normalized)
    if stop_reply is not None:
        return stop_reply
    contact_reply = _contact_message(session, text, normalized)
    if contact_reply is not None:
        return contact_reply
    translation = re.search(
        r"\bперев(?:ести|еди(?:те)?|од)\b.*(?:\b(?:слово|фраз[ау]|текст|статью|предложение|язык[ае]?)\b|\bна (?:английский|русский|белорусский)\b)",
        normalized,
    )
    creative_request = re.match(r"^(?:расскажи|придумай|напиши)\s+(?:(?:мне|короткий|короткую)\s+)*(?:анекдот|шутку|стих|песню)\b", normalized)
    if translation or creative_request:
        return _reply(OUT_OF_SCOPE_TEXT)
    if re.search(r"\b(?:не)?безопасн\w*|\bмошенник\w*|\bафер\w*|\bдоверя\w*", normalized):
        return _reply(knowledge.answer("SAFETY"))
    faq = knowledge.match(text)
    if not llm.configured():
        faq_reply = _faq_reply(session, faq)
        if faq_reply is not None:
            return faq_reply
        small = _small_talk_reply(normalized)
        if small is not None:
            return small
    if normalized in {"подтвердить", "подтвердить платеж", "подтверждаю", "отправляй"}:
        return _reply("Проверьте получателя и сумму и нажмите «Подтвердить» в карточке черновика.")
    if normalized in {"да", "нет", "отмена", "отмени", "отменить", "отмените"} and (
        session.pending or session.last_payment_id or session.memory.get("new_contact")
    ):
        if normalized != "да":
            had_contact = bool(session.memory.pop("new_contact", None))
            if session.pending:
                session.pending = {}
                session.save(update_fields=["pending", "memory"])
                return _reply("Прекратил подготовку запроса.")
            if had_contact:
                session.save(update_fields=["memory"])
                return _reply("Добавление контакта отменено. Ничего не сохранено.")
            if session.memory.get("explanation_payment_id") == session.last_payment_id:
                try:
                    payment = cancel_payment(session.last_payment_id, session.client_id)
                except ApiError as exc:
                    return _reply(exc.message, error=exc.code)
                return _reply("Черновик отменён. Списания не было.", draft=payment)
        return _reply("Для подтверждения или отмены воспользуйтесь кнопками в карточке черновика.")

    if not llm.configured() and _OFF_TOPIC_RE.search(normalized) and not (
        _BANKING_TERMS.search(normalized) or _fuzzy_banking_word(normalized)
    ):
        return _reply(OUT_OF_SCOPE_TEXT)

    pending = session.pending
    mode = "demo-rules"
    model_enabled = llm.configured()
    model_failed = False
    rules = parser.parse(text)
    if faq:
        rules["intent"] = faq
    # Вопрос или отказ с упоминанием перевода не должен превращаться в поиск получателя.
    if (
        not pending
        and rules["intent"] in _STATE_CHANGING_INTENTS
        and _question_or_negation(normalized)
    ):
        scope = _scope_topic_reply(normalized, rules)
        if scope:
            return scope
        if _is_refusal(normalized):
            return _reply(_NO_PAYMENT_TEXT)
        guide = _guide_intent(normalized, rules)
        if guide:
            return _guide_reply(session, guide)
        if not model_enabled:
            if _GUIDE_PAYMENT_RE.search(normalized):
                return _transfer_guide(session)
            return _reply(_NO_PAYMENT_TEXT)
    if not model_enabled:
        scope = _scope_topic_reply(normalized, rules)
        if scope:
            return scope
        guide = _guide_intent(normalized, rules)
        if guide:
            return _guide_reply(session, guide)
    intent = rules
    recent = session.memory.get("turns", [])[-8:]
    report_heading = re.search(r"\b(?:отчет|список|сводк\w*)\b", normalized)
    report_subject = _REPORT_CATEGORY.search(normalized)
    report_list = bool(report_heading and report_subject or re.match(r"^(?:(?:сделай|составь|покажи) )?отчет (?:за|с) ", normalized) or re.match(
        r"^(?:покажи(?:те)?|выведи(?:те)?|перечисли(?:те)?)(?: мне)?\s+"
        r"(?:все\s+|мои\s+|входящие\s+|исходящие\s+|исполненные\s+)*"
        r"(?:поступлен|пополнен|списан|расход|переводы|платежи)\w*\b",
        normalized,
    ))
    if rules["intent"] == "LIST_PAYMENTS" and rules["days"] is None and not _REPORT_RANGE.search(normalized):
        report_list = report_list and bool(re.search(r"\b(?:отчет|сводк\w*|исполненн\w*)\b", normalized))
    summary_requested = report_list or re.search(
        r"сводк|оборот|итог"
        # Итог по всем операциям — только если после глагола нет конкретного получателя
        # или назначения: «Сколько я заплатил за аренду?» должно искать операции.
        r"|сколько (?:мы |я )?(?:всего )?(?:потрат\w*|тратил\w*|покупал\w*|израсходовал\w*|"
        r"получил\w*|заплатил\w*|оплатил\w*|перев[её]л\w*|заработал\w*)(?: всего)?"
        r"(?:\s+за\s+(?:\d+\s*(?:день|дня|дней)|месяц|год|неделю|полугодие)|[?.!]*$)"
        r"|сколько (?:всего )?(?:доход|расход|приход|поступлен)"
        r"|сколько (?:денег )?(?:поступило|поступили|пришло|пришли|ушло|ушли)",
        normalized,
    )
    previous_period = session.memory.get("last_period_intent")
    period_follow_up = previous_period and not pending and (
        re.fullmatch(r"(?:а )?за (?:последн\w* )?(?:\w+(?: \w+)* (?:день|дня|дней|недел\w*|месяц\w*)|неделю|месяц|год)", normalized)
        and rules["days"] is not None
        or previous_period["intent"] == "SUMMARY" and _REPORT_RANGE.fullmatch(normalized.removeprefix("а "))
    )
    small_talk = _is_small_talk(normalized)
    explicit_bank_request = _banking_request(normalized, rules, faq, summary_requested, period_follow_up)
    # Пока идёт оформление, короткий вопрос («а сколько?», «а если больше?») — это продолжение
    # диалога, а не повод отвечать «это не банковский вопрос».
    pending_detail = bool(pending) and not _OFF_TOPIC_RE.search(normalized) and (
        rules["amount"] is not None
        or len(normalized.split()) <= 7
        or rules["intent"] not in {"UNKNOWN", "FOLLOW_UP"}
    )
    if not (explicit_bank_request or small_talk or pending_detail) and not model_enabled:
        return _reply(OUT_OF_SCOPE_TEXT)
    forced_intent = None
    if model_enabled:
        if small_talk:
            forced_intent = "CHAT"
        elif _OFF_TOPIC_RE.search(normalized) and not (
            _BANKING_TERMS.search(normalized) or _fuzzy_banking_word(normalized)
        ):
            forced_intent = "OUT_OF_SCOPE"
        elif not pending and _broad_finance_topic(normalized, rules):
            forced_intent = "FINANCE_QA"
        elif not pending:
            guide = _guide_intent(normalized, rules)
            if guide and rules.get("amount") is None and not _PAY_COMMAND_RE.search(normalized):
                forced_intent = guide
    known_local_workflow = summary_requested or period_follow_up or rules["intent"] in {
        "REPEAT_PAYMENT", "WHY_REJECTED", "EDIT_PAYMENT", "DELETE_CONTACT", "LIST_PAYMENTS",
        "INTERNAL_TRANSFER",
    } or (rules["intent"] == "EXPLAIN" and _is_explain_follow_up(normalized)) or bool(rules.get("account_hint")) or bool(rules.get("account_ordinal")) or (
        settings.LLM_PROVIDER == "llama.cpp"
        and rules["intent"] != "UNKNOWN"
    )
    # Явная команда переводит сразу в рабочий сценарий. Простое упоминание перевода
    # («что делать, если перевод завис») командой не считается и уходит модели.
    named_transfer = (
        rules["intent"] == "PREPARE_PAYMENT"
        and bool(_transaction_query(rules))
        and bool(_PAY_COMMAND_RE.search(normalized))
        and bool(_BANKING_TERMS.search(normalized))
        and (rules["amount"] is not None or not _GUIDE_QUESTION_RE.search(normalized))
    )
    if model_enabled and (
        forced_intent or not (named_transfer or known_local_workflow or pending_detail)
    ):
        try:
            model_result = _model_turn(
                session, text, normalized, rules, faq, pending, recent,
                forced_intent=forced_intent,
            )
            if model_result is not None:
                return model_result
        except llm.ModelUnavailable:
            model_failed = True
            mode = "llm-fallback"
    if model_failed:
        fallback = _faq_reply(session, faq)
        fallback_intent = faq
        if fallback is None:
            fallback = _small_talk_reply(normalized)
            fallback_intent = "CHAT"
        if fallback is None and _OFF_TOPIC_RE.search(normalized) and not (
            _BANKING_TERMS.search(normalized) or _fuzzy_banking_word(normalized)
        ):
            fallback = _reply(OUT_OF_SCOPE_TEXT)
            fallback_intent = "OUT_OF_SCOPE"
        if fallback is None:
            fallback = _scope_topic_reply(normalized, rules)
            fallback_intent = "FINANCE_QA"
        if fallback is None:
            guide = _guide_intent(normalized, rules)
            if guide:
                fallback = _guide_reply(session, guide)
                fallback_intent = guide
        if fallback is not None:
            fallback["mode"] = "llm-fallback"
            if fallback_intent:
                fallback["intent"] = fallback_intent
            return fallback
    if summary_requested:
        incoming = re.search(r"\b(?:поступлен|пополнен|входящ)\w*", normalized)
        outgoing = re.search(r"\b(?:списан|расход|исходящ)\w*", normalized)
        transfers = re.search(r"\b(?:перевод|платеж)\w*", normalized)
        category = "TRANSFERS" if transfers else None
        direction = "IN" if incoming and not outgoing else "OUT" if outgoing and not incoming else None
        intent = {
            **rules, **_report_intent(normalized, rules), "intent": "SUMMARY",
            "report_category": category or direction, "report_direction": direction, "report_details": report_list,
        }
    elif period_follow_up:
        intent = {**previous_period, **_report_intent(normalized, rules)}
    elif rules["intent"] in {
        "CONTACTS", "HELP", "EDIT_PAYMENT", "DELETE_CONTACT", "LIST_PAYMENTS", "INTERNAL_TRANSFER",
    } or parser.PHONE_RE.search(text) or (
        rules["intent"] == "PREPARE_PAYMENT" and intent["intent"] != "PREPARE_PAYMENT"
        and (rules["counterparty_query"] or rules["counterparty_id"])
    ):
        intent = rules
    elif pending and rules["intent"] in {"UNKNOWN", "FIND_COUNTERPARTY"} and not re.search(
        r"найди|реквизит|покажи|кто", normalized
    ):
        intent = rules
    intent = _continue_request(text, intent, pending)
    if intent["intent"] == "TRANSACTIONS":
        intent["latest_only"] = bool(re.search(r"последн(?:яя|юю|ий|его|ее)|крайнюю", normalized)) or intent.get("latest_only", False)
    result = _dispatch(session, intent, text)
    interrupted_payment = pending.get("intent") in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"} and intent["intent"] not in {"PREPARE_PAYMENT", "REPEAT_PAYMENT"}
    _save_context(session, intent, result, keep_pending=interrupted_payment or intent["intent"] in {"EXPLAIN", "WHY_REJECTED"})
    result["mode"] = mode
    result["intent"] = intent["intent"]
    return result


def process_receipt(session, fields):
    intent = {**parser.parse(""), **fields, "intent": "PREPARE_PAYMENT"}
    steps = []
    query = fields["counterparty_query"]
    step = run_tool("get_counterparties", {"client_id": session.client_id, "query": query, "linked_only": True}, "Сверяю получателя из чека")
    steps.append(step)
    if not _ok(step):
        result = _reply(f"Не удалось проверить получателя из чека. {step['error']}", steps)
        _record_steps(session, result)
        return result
    candidates = [
        cp for cp in step["result"]["counterparties"]
        if parser._norm(query) in {parser._norm(cp["name"]), cp["id"].lower(), cp["unp"]}
    ]
    if len(candidates) != 1:
        intent["counterparty_query"] = None
        result = _reply("Получатель из чека не совпал со справочником. Укажите его точное название, УНП или номер CP.", steps, clarification=True)
    else:
        intent["counterparty_id"] = candidates[0]["id"]
        result = handle_prepare(session, intent, steps, counterparty=candidates[0])
    _save_context(session, intent, result)
    _record_steps(session, result)
    if result["draft"]:
        result["reply"] = "Подготовил черновик по чеку. Сверьте сумму, получателя и назначение.\n\n" + result["reply"]
    return result
