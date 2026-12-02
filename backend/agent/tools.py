"""Реестр инструментов агента. LLM может вызывать только эти функции; аргументы проверяются на сервере.

Инструменты вызывают те же сервисы, что и HTTP API. Инструмента подтверждения платежа здесь нет намеренно:
исполнение возможно только через POST /api/v1/payments/{id}/confirm по действию пользователя.
"""

import re
import uuid
import logging
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.db import DatabaseError

from banking import rates as rates_service
from banking import services as banking
from common.http import ApiError
from payments import services as payments

IBAN_RE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$")
logger = logging.getLogger(__name__)


def _int(v, name):
    if isinstance(v, bool) or not isinstance(v, int):
        raise ApiError("INVALID_ARGUMENT", f"Параметр «{name}» должен быть целым числом.", 400)
    return v


def _str(v, name, max_length=200, required=True):
    if v is None or v == "":
        if required:
            raise ApiError("INVALID_ARGUMENT", f"Параметр «{name}» обязателен.", 400)
        return ""
    if not isinstance(v, str) or len(v) > max_length:
        raise ApiError("INVALID_ARGUMENT", f"Параметр «{name}» некорректен.", 400)
    return v.strip()


def _iban_arg(v, name="account_iban"):
    s = _str(v, name, 34)
    if not IBAN_RE.match(s):
        raise ApiError("INVALID_ACCOUNT", "Некорректный номер счёта.", 400)
    return s


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    read_only: bool
    handler: callable


def _get_accounts(args, ctx):
    return {"accounts": banking.list_accounts(args["client_id"])}


def _get_balance(args, ctx):
    client_id = args["client_id"]
    accounts = banking.list_accounts(client_id)
    if args["account_iban"] not in {a["iban"] for a in accounts}:
        raise ApiError("INVALID_ACCOUNT", "Счёт не принадлежит клиенту.", 404)
    return banking.get_balance(client_id, args["account_iban"])


def _get_transactions(args, ctx):
    date_from = args.get("date_from")
    date_to = args.get("date_to")
    if args.get("days"):
        end = date.fromisoformat(settings.DEMO_TODAY)
        newest_payment = banking.latest_payment_date(args["client_id"])
        if newest_payment:
            end = max(end, newest_payment)
        date_to = end.isoformat()
        date_from = (end - timedelta(days=args["days"] - 1)).isoformat()
    return {
        "transactions": banking.list_transactions(
            args["client_id"], date_from=date_from, date_to=date_to, limit=args.get("limit", 50),
            query=args.get("query"), direction=args.get("direction"),
            transaction_id=args.get("transaction_id"), exact_counterparty=args.get("exact_counterparty", False),
            transfers_only=args.get("transfers_only", False),
        ),
        "date_from": date_from,
        "date_to": date_to,
    }


def _get_counterparties(args, ctx):
    return {"counterparties": banking.search_counterparties(
        args["client_id"], args.get("query", ""), linked_only=args.get("linked_only", False),
    )}


def _get_rates(args, ctx):
    raw = args.get("currencies") or ""
    currencies = [code.strip().upper() for code in raw.split(",") if code.strip()] or None
    return rates_service.get_rates(currencies)


def _validate_payment(args, ctx):
    checks, _ = payments.validate_payment(
        args["client_id"],
        args["account_iban"],
        args["counterparty_id"],
        args["amount"],
        args["currency"],
        args.get("recipient_iban"),
        args.get("purpose", ""),
    )
    return {"valid": not any(c["level"] == "error" for c in checks), "checks": checks}


def _prepare_payment(args, ctx):
    draft = payments.prepare_payment(
        args["client_id"],
        args["account_iban"],
        args["counterparty_id"],
        args["amount"],
        args["currency"],
        args.get("recipient_iban"),
        args.get("purpose", ""),
    )
    return {"draft": draft}


def _validate_internal_transfer(args, ctx):
    checks, _ = payments.validate_internal_transfer(
        args["client_id"],
        args["account_iban"],
        args["target_account_iban"],
        args["amount"],
        args["currency"],
        args.get("purpose", ""),
    )
    return {"valid": not any(c["level"] == "error" for c in checks), "checks": checks}


def _prepare_internal_transfer(args, ctx):
    draft = payments.prepare_internal_transfer(
        args["client_id"],
        args["account_iban"],
        args["target_account_iban"],
        args["amount"],
        args["currency"],
        args.get("purpose", ""),
    )
    return {"draft": draft}


def _get_payment_status(args, ctx):
    return {"payment": payments.get_payment(args["payment_id"], args["client_id"])}


def _get_payments(args, ctx):
    return {"payments": payments.list_payments(args["client_id"], args.get("limit", 20))}


def _update_payment_draft(args, ctx):
    changes = {
        key: args[key]
        for key in payments.EDITABLE_FIELDS
        if key in args
    }
    return {"draft": payments.update_payment_draft(args["payment_id"], args["client_id"], **changes)}


def _delete_contact(args, ctx):
    if args.get("confirmed") is not True:
        raise ApiError(
            "CONFIRMATION_REQUIRED",
            "Удаление контакта требует отдельного подтверждения пользователя в интерфейсе.",
            400,
        )
    return {"deleted_contact": banking.delete_demo_contact(args["client_id"], args["contact_id"])}


SPECS = {
    "get_accounts": (
        _get_accounts, True, "Получить бизнес-счета клиента",
        {"client_id": ("int", True)},
    ),
    "get_balance": (
        _get_balance, True, "Получить остаток по счёту",
        {"client_id": ("int", True), "account_iban": ("iban", True)},
    ),
    "get_transactions": (
        _get_transactions, True, "Получить исполненные операции",
        {"client_id": ("int", True), "days": ("int", False), "date_from": ("str", False),
         "date_to": ("str", False), "limit": ("int", False), "query": ("str", False),
         "direction": ("str", False), "transaction_id": ("int", False), "exact_counterparty": ("bool", False),
         "transfers_only": ("bool", False)},
    ),
    "get_counterparties": (
        _get_counterparties, True, "Найти контрагента в справочнике",
        {"client_id": ("int", True), "query": ("str", False), "linked_only": ("bool", False)},
    ),
    "get_rates": (
        _get_rates, True, "Получить официальные курсы НБРБ",
        {"currencies": ("str", False)},
    ),
    "validate_payment": (
        _validate_payment, True, "Проверить платёж (без создания)",
        {"client_id": ("int", True), "account_iban": ("iban", True), "counterparty_id": ("str", True),
         "amount": ("str", True), "currency": ("str", True), "recipient_iban": ("iban", False), "purpose": ("str", False)},
    ),
    "prepare_payment": (
        _prepare_payment, False, "Создать черновик платежа (без списания)",
        {"client_id": ("int", True), "account_iban": ("iban", True), "counterparty_id": ("str", True),
         "amount": ("str", True), "currency": ("str", True), "recipient_iban": ("iban", False), "purpose": ("str", False)},
    ),
    "validate_internal_transfer": (
        _validate_internal_transfer, True, "Проверить перевод между своими счетами (без создания)",
        {"client_id": ("int", True), "account_iban": ("iban", True), "target_account_iban": ("iban", True),
         "amount": ("str", True), "currency": ("str", True), "purpose": ("str", False)},
    ),
    "prepare_internal_transfer": (
        _prepare_internal_transfer, False, "Создать черновик перевода между своими счетами (без списания)",
        {"client_id": ("int", True), "account_iban": ("iban", True), "target_account_iban": ("iban", True),
         "amount": ("str", True), "currency": ("str", True), "purpose": ("str", False)},
    ),
    "get_payment_status": (
        _get_payment_status, True, "Получить статус платежа",
        {"client_id": ("int", True), "payment_id": ("str", True)},
    ),
    "get_payments": (
        _get_payments, True, "Получить последние платежи и черновики",
        {"client_id": ("int", True), "limit": ("int", False)},
    ),
    "update_payment_draft": (
        _update_payment_draft, False, "Изменить черновик платежа (без списания)",
        {"client_id": ("int", True), "payment_id": ("str", True), "account_iban": ("iban", False),
         "amount": ("str", False), "currency": ("str", False), "recipient_iban": ("iban", False),
         "purpose": ("str", False)},
    ),
    "delete_contact": (
        _delete_contact, False, "Удалить контакт из справочника (после подтверждения)",
        {"client_id": ("int", True), "contact_id": ("str", True), "confirmed": ("bool", True)},
    ),
}

TOOLS = {
    name: Tool(name=name, title=title, read_only=read_only, handler=handler)
    for name, (handler, read_only, title, _) in SPECS.items()
}


def _validate_args(name, raw):
    if not isinstance(raw, dict):
        raise ApiError("INVALID_ARGUMENT", "Аргументы инструмента должны быть объектом.", 400)
    spec = SPECS[name][3]
    unknown = set(raw) - set(spec)
    if unknown:
        raise ApiError("INVALID_ARGUMENT", f"Неизвестные параметры: {', '.join(sorted(unknown))}.", 400)
    clean = {}
    for key, (kind, required) in spec.items():
        value = raw.get(key)
        if value is None and not required:
            continue
        if kind == "int":
            clean[key] = _int(value, key)
        elif kind == "bool":
            if not isinstance(value, bool):
                raise ApiError("INVALID_ARGUMENT", f"Параметр «{key}» должен быть логическим.", 400)
            clean[key] = value
        elif kind == "iban":
            clean[key] = _iban_arg(value, key)
        else:
            clean[key] = _str(value, key, 200 if key != "payment_id" else 40, required=required)
    if "days" in clean and not 1 <= clean["days"] <= 365:
        raise ApiError("INVALID_ARGUMENT", "Параметр «days» вне диапазона 1–365.", 400)
    if "limit" in clean and not 1 <= clean["limit"] <= 200:
        raise ApiError("INVALID_ARGUMENT", "Параметр «limit» вне диапазона 1–200.", 400)
    if "direction" in clean and clean["direction"] not in {"IN", "OUT"}:
        raise ApiError("INVALID_ARGUMENT", "Укажите входящие или исходящие операции.", 400)
    return clean


def run_tool(name, raw_args, title=None):
    """Выполняет инструмент и возвращает структурированный шаг для таймлайна."""
    request_id = f"req_{uuid.uuid4().hex[:10]}"
    if name not in TOOLS:
        return _step(name, raw_args, request_id, 400, "error", None, f"Инструмент «{name}» не зарегистрирован.", title)
    try:
        args = _validate_args(name, raw_args)
        result = TOOLS[name].handler(args, None)
        return _step(name, args, request_id, 200, "ok", result, None, title)
    except ApiError as exc:
        return _step(name, raw_args, request_id, exc.status, "error", None, exc.message, title, exc.code)
    except DatabaseError:
        logger.exception("Banking service failure for %s (%s)", name, request_id)
        return _step(name, raw_args, request_id, 503, "error", None,
                     "Сервис демо-банка недоступен. Повторите запрос позже.", title, "BANK_UNAVAILABLE")


def _step(name, args, request_id, http_status, status, result, error, title, error_code=None):
    return {
        "tool": name,
        "title": title or TOOLS[name].title if name in TOOLS else (title or name),
        "params": {k: v for k, v in (args or {}).items() if k != "client_id"} if isinstance(args, dict) else {},
        "request_id": request_id,
        "http_status": http_status,
        "status": status,
        "result": result,
        "error_code": error_code,
        "error": error,
        "simulated": True,
    }
