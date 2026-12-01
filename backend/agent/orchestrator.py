"""Оркестратор: разбор запроса → план → последовательные вызовы инструментов → ответ по фактическим результатам.

Ответ формируется только из результатов инструментов (API/сервисов). Модель не объявляет успех сама.
"""

import re
from decimal import Decimal

from django.conf import settings

from common.http import money

from . import parser
from .models import ChatSession
from .tools import run_tool

SUGGESTIONS = [
    "Сколько денег на счетах?",
    "Покажи операции за последние 7 дней",
    "Найди реквизиты ООО Альфа",
    "Подготовь платёж ООО Альфа на 450 BYN за канцтовары",
]

GREETING_TEXT = (
    "Здравствуйте! Я демо-помощник бизнес-банка. Могу показать остатки и операции, "
    "найти контрагента, подготовить платёж и объяснить его статус. "
    "Платёж исполняется только после вашего подтверждения в интерфейсе."
)

HELP_TEXT = (
    "Я помогаю с банковскими задачами в демо-режиме: остатки, операции, поиск контрагентов, "
    "подготовка платежей и статус. Платёж я только готовлю: исполнить его можно после вашего подтверждения. "
    "Ничего не отправляю в банк без вашего подтверждения."
)

LEGAL_FORMS = {"ооо", "оао", "зао", "пао", "руп", "уп", "одо", "ип"}


def _reply(text, steps=None, draft=None, clarification=False, error=None):
    return {
        "reply": text,
        "steps": steps or [],
        "draft": draft,
        "clarification": clarification,
        "error": error,
        "suggestions": SUGGESTIONS if clarification or not steps else [],
        "mode": "demo-rules",
        "llm_configured": settings.LLM_PROVIDER != "none",
    }


def _ok(step):
    return step["status"] == "ok"


def _balance_text(accounts_data):
    lines = []
    total = Decimal("0")
    for acc in accounts_data:
        if acc["balance"] is None:
            lines.append(f"• {acc['iban']}: нет данных об остатке")
        else:
            total += Decimal(acc["balance"])
            lines.append(f"• {acc['iban']}: {acc['balance']} {settings.DEMO_CURRENCY}")
    return lines, total


def handle_balance(session, steps):
    s1 = run_tool("get_accounts", {"client_id": session.client_id}, "Получаю счета клиента")
    steps.append(s1)
    if not _ok(s1):
        return _reply(f"Не удалось получить счета: {s1['error']}", steps)
    accounts = s1["result"]["accounts"]
    if not accounts:
        return _reply("У клиента нет счетов в демо-данных.", steps)
    for acc in accounts:
        if acc["balance"] is not None:
            steps.append(run_tool("get_balance", {"client_id": session.client_id, "account_iban": acc["iban"]}, "Проверяю остаток"))
    lines, total = _balance_text(accounts)
    text = "Остатки по счетам (это текущий остаток по данным имитации банка):\n" + "\n".join(lines)
    text += f"\n\nИтого по счетам с данными: {money(total)} {settings.DEMO_CURRENCY}."
    return _reply(text, steps)


def handle_transactions(session, intent, steps):
    days = intent["days"] or 7
    step = run_tool("get_transactions", {"client_id": session.client_id, "days": days}, "Смотрю операции")
    steps.append(step)
    if not _ok(step):
        return _reply(f"Не удалось получить операции: {step['error']}", steps)
    txs = step["result"]["transactions"]
    if not txs:
        return _reply(f"За последние {days} дн. операций нет в демо-данных.", steps)
    lines = [f"• {t['date']} {t['counterparty']}: {t['amount']} {settings.DEMO_CURRENCY} ({t['status']})" for t in txs[:10]]
    total = sum(Decimal(t["amount"]) for t in txs)
    text = f"Операции за последние {days} дн. (по данным демо, в конце дата {step['result']['date_to']}):\n" + "\n".join(lines)
    text += f"\n\nВсего: {money(total)} {settings.DEMO_CURRENCY}. Это исполненные документы, а не полная выписка по счёту."
    return _reply(text, steps)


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


def _find_cp(session, intent, steps):
    query = intent["counterparty_id"] or intent["counterparty_query"]
    if not query and intent["uses_previous_counterparty"] and session.last_counterparty_id:
        query = session.last_counterparty_id
    if not query:
        return None, None, False
    step = run_tool("get_counterparties", {"client_id": session.client_id, "query": query}, "Ищу получателя в справочнике")
    steps.append(step)
    if not _ok(step):
        return None, step["error"], True
    cps = step["result"]["counterparties"]
    if not cps:
        alt = _retry_query(query)
        if alt and parser._norm(alt) != parser._norm(query):
            retry = run_tool(
                "get_counterparties",
                {"client_id": session.client_id, "query": alt},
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
        return _reply("Такого контрагента нет в справочнике. Реквизиты не подставляю, уточните название или УНП.", steps, clarification=True)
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


def handle_prepare(session, intent, steps):
    if intent["amount"] is None:
        return _reply("Уточните сумму платежа, например: «Подготовь платёж ООО Альфа на 450 BYN».", steps, clarification=True)
    cps, err, queried = _find_cp(session, intent, steps)
    if err:
        return _reply(err, steps, error=err)
    if not queried:
        return _reply("Кому перевести? Назовите получателя, например: «Альфа» или CP-001.", steps, clarification=True)
    if not cps:
        return _reply("Кому перевести? Получатель не найден в справочнике. Реквизиты не подставляю.", steps, clarification=True)
    if len(cps) > 1:
        names = "\n".join(f"• {c['id']} {c['name']}" for c in cps)
        return _reply(f"Уточните получателя:\n{names}", steps, clarification=True)
    cp = cps[0]
    amount = intent["amount"]
    currency = intent["currency"] or settings.DEMO_CURRENCY

    accounts = steps[0]["result"]["accounts"] if steps and steps[0].get("tool") == "get_accounts" and _ok(steps[0]) else None
    if accounts is None:
        s = run_tool("get_accounts", {"client_id": session.client_id}, "Получаю счета клиента")
        steps.append(s)
        if not _ok(s):
            return _reply(f"Не удалось получить счета: {s['error']}", steps, error=s["error"])
        accounts = s["result"]["accounts"]

    candidates = [a for a in accounts if a["balance"] is not None]
    if not candidates:
        return _reply("Нет счёта с данными об остатке для списания.", steps, error="ACCOUNT_UNAVAILABLE")
    best = None
    for acc in sorted(candidates, key=lambda a: Decimal(a["balance"]), reverse=True):
        b = run_tool("get_balance", {"client_id": session.client_id, "account_iban": acc["iban"]}, "Проверяю остаток счёта")
        steps.append(b)
        if _ok(b):
            best = acc
            break
    if best is None:
        return _reply("Не удалось проверить остаток ни по одному счёту.", steps, error="BALANCE_UNAVAILABLE")

    base = {
        "client_id": session.client_id,
        "account_iban": best["iban"],
        "counterparty_id": cp["id"],
        "amount": amount,
        "currency": currency,
        "purpose": intent["purpose"],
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
        return _reply(f"Черновик не создан. {first['message']}", steps, error=first["code"], clarification=first["code"] == "RECIPIENT_ACCOUNT_REQUIRED")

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
    session.save(update_fields=["last_payment_id", "last_counterparty_id"])
    warnings = [c["message"] for c in draft.get("checks", []) if c["level"] == "warn"]
    text = (
        f"Черновик платежа {draft['id']} готов, но не отправлен в банк.\n"
        f"Получатель: {draft['recipient_name']}, УНП {draft['recipient_unp']}.\n"
        f"Сумма: {draft['amount']} {draft['currency']}. Счёт списания: {draft['account_iban']}.\n"
        f"Назначение: {draft['purpose'] or 'не указано'}."
    )
    if warnings:
        text += "\n\n! " + "\n! ".join(warnings)
    text += "\n\nПроверьте карточку и подтвердите или отмените платёж."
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


def handle_why(session, intent, steps):
    if intent["payment_id"]:
        return handle_status(session, intent, steps)
    if session.last_error_message:
        return _reply(f"Последняя причина отказа: {session.last_error_message}", steps, error=session.last_error_code)
    return _reply("Не нашёл отказа в текущем диалоге. Укажите номер платежа (pay_…).", steps, clarification=True)


def process_message(session: ChatSession, text: str):
    intent = parser.parse(text)
    kind = intent["intent"]
    steps = []
    if kind == "GREETING":
        return _reply(GREETING_TEXT)
    if kind == "HELP":
        return _reply(HELP_TEXT)
    if kind == "UNKNOWN":
        return _reply("Не понял запрос. Попробуйте одну из подсказок или уточните задачу.", clarification=True)
    if kind == "DEAL_UNSUPPORTED":
        return _reply("Сделки с договорами в текущей демо-версии не реализованы. Могу подготовить обычный платёж.")
    if kind == "CALENDAR_UNSUPPORTED":
        return _reply("Бизнес-календарь пока в плане и в демо не реализован.")
    if kind == "BALANCE":
        return handle_balance(session, steps)
    if kind == "TRANSACTIONS":
        return handle_transactions(session, intent, steps)
    if kind == "FIND_COUNTERPARTY":
        return handle_find(session, intent, steps)
    if kind == "PREPARE_PAYMENT":
        return handle_prepare(session, intent, steps)
    if kind == "PAYMENT_STATUS":
        return handle_status(session, intent, steps)
    if kind == "WHY_REJECTED":
        return handle_why(session, intent, steps)
    return _reply("Не понял запрос.", clarification=True)
