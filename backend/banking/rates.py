"""Официальные курсы НБРБ для демо-конвертации.

Курс — внешние справочные данные, а не результат банковской операции. Он обновляется по TTL,
кешируется в БД и при недоступности источника не подменяется выдуманным значением.
"""

import json
import logging
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.error import URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from common.http import ApiError

from .models import CurrencyRate

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
UNIT = Decimal("0.000001")
_last_attempt_at = None
_last_error = ""


def supported_codes():
    currencies = tuple(dict.fromkeys(settings.RATES_CURRENCIES))
    return tuple(code for code in currencies if code != settings.DEMO_CURRENCY)


def _now():
    return timezone.now()


def _fresh_enough(rows, now):
    if not rows:
        return False
    codes = {row.code for row in rows}
    if set(supported_codes()) - codes:
        return False
    threshold = now - timedelta(minutes=settings.RATES_TTL_MINUTES)
    return all(row.fetched_at >= threshold for row in rows)


def _download():
    request = Request(
        settings.RATES_SOURCE_URL,
        headers={"User-Agent": "SberBusinessDemo/1.0 (+educational simulation)"},
    )
    with urlopen(request, timeout=settings.RATES_TIMEOUT) as response:
        raw = response.read(1_000_000)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, list):
        raise ValueError("unexpected rates payload")
    return data


def _parse_row(row):
    if not isinstance(row, dict):
        return None
    code = str(row.get("Cur_Abbreviation") or "").upper()
    if code not in supported_codes():
        return None
    try:
        scale = int(row["Cur_Scale"])
        official_rate = Decimal(str(row["Cur_OfficialRate"]))
        rate_date = date.fromisoformat(str(row["Date"])[:10])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    if scale <= 0 or not official_rate.is_finite() or official_rate <= 0:
        return None
    return {
        "code": code,
        "name": str(row.get("Cur_Name") or code)[:100],
        "scale": scale,
        "official_rate": official_rate,
        "rate_date": rate_date,
    }


def refresh(force=False):
    """Загружает курс НБРБ и обновляет кеш. При ошибке сети старые данные сохраняются."""
    global _last_attempt_at, _last_error
    now = _now()
    rows = list(CurrencyRate.objects.all())
    if not force and _fresh_enough(rows, now):
        return rows
    _last_attempt_at = now
    try:
        payload = _download()
        parsed = [row for row in (_parse_row(item) for item in payload) if row]
        if not parsed:
            raise ValueError("no supported rates in payload")
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        _last_error = str(exc)
        logger.warning("NBRB rates refresh failed: %s", exc)
        raise ApiError(
            "RATES_UNAVAILABLE",
            "Официальный курс НБРБ временно недоступен. Повторите позже или укажите сумму в BYN.",
            503,
        ) from exc

    with transaction.atomic():
        for item in parsed:
            CurrencyRate.objects.update_or_create(
                code=item["code"],
                defaults={
                    "name": item["name"],
                    "scale": item["scale"],
                    "official_rate": item["official_rate"],
                    "rate_date": item["rate_date"],
                    "fetched_at": now,
                    "source": "НБРБ",
                },
            )
    _last_error = ""
    return list(CurrencyRate.objects.all())


def _refresh_allowed(now):
    if _last_attempt_at is None:
        return True
    backoff = timedelta(seconds=settings.RATES_FAILURE_BACKOFF_SECONDS)
    return now - _last_attempt_at >= backoff


def _row_dict(row):
    unit_rate = (row.official_rate / row.scale).quantize(UNIT, rounding=ROUND_HALF_UP)
    return {
        "code": row.code,
        "name": row.name,
        "scale": row.scale,
        "official_rate": format(row.official_rate, "f"),
        "unit_rate": format(unit_rate, "f"),
        "rate_date": row.rate_date.isoformat(),
        "source": row.source,
    }


def get_rates(currencies=None):
    """Возвращает последние известные официальные курсы, обновляя кеш по TTL."""
    now = _now()
    codes = tuple(dict.fromkeys(
        code.strip().upper() for code in (currencies or supported_codes()) if code.strip()
    ))
    unknown = [code for code in codes if code not in supported_codes()]
    if unknown:
        raise ApiError(
            "UNSUPPORTED_CURRENCY",
            f"Валюта {unknown[0]} не поддерживается. Доступны: {', '.join(supported_codes())}.",
            422,
        )
    rows = list(CurrencyRate.objects.all())
    if not _fresh_enough(rows, now) and _refresh_allowed(now):
        try:
            rows = refresh(force=True)
        except ApiError:
            rows = list(CurrencyRate.objects.all())
    selected = [row for row in rows if row.code in codes]
    if not selected:
        raise ApiError(
            "RATES_UNAVAILABLE",
            "Официальный курс НБРБ ещё не загружен. Повторите позже или укажите сумму в BYN.",
            503,
        )
    threshold = now - timedelta(minutes=settings.RATES_TTL_MINUTES)
    stale = bool(_last_error) or any(row.fetched_at < threshold for row in selected)
    fetched_at = max(row.fetched_at for row in selected)
    return {
        "rates": [_row_dict(row) for row in sorted(selected, key=lambda item: item.code)],
        "source": "НБРБ",
        "fetched_at": fetched_at.isoformat(),
        "stale": stale,
    }


def convert_to_byn(amount, code):
    """Переводит сумму в валюте code в BYN по последнему официальному курсу НБРБ."""
    code = (code or "").upper()
    if code == settings.DEMO_CURRENCY:
        return {
            "amount": amount,
            "source_amount": None,
            "source_currency": "",
            "exchange_rate": None,
            "rate_date": None,
            "rate_source": "",
        }
    if code not in supported_codes():
        raise ApiError(
            "UNSUPPORTED_CURRENCY",
            f"Валюта {code or '—'} не поддерживается. Доступны: {settings.DEMO_CURRENCY}, "
            f"{', '.join(supported_codes())}.",
            422,
        )
    data = get_rates([code])
    rate = data["rates"][0]
    unit_rate = Decimal(rate["unit_rate"])
    byn_amount = (amount * unit_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    if byn_amount <= 0:
        raise ApiError("INVALID_AMOUNT", "Сумма после конвертации должна быть больше нуля.", 400)
    return {
        "amount": byn_amount,
        "source_amount": amount,
        "source_currency": code,
        "exchange_rate": unit_rate,
        "rate_date": date.fromisoformat(rate["rate_date"]),
        "rate_source": rate["source"],
    }
