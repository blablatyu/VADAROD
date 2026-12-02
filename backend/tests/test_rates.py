from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.error import URLError

from django.test import TestCase, override_settings
from django.utils import timezone

from banking import rates
from banking.models import CurrencyRate
from common.http import ApiError

PAYLOAD = [
    {
        "Cur_Abbreviation": "USD",
        "Cur_Scale": 1,
        "Cur_OfficialRate": 3.2789,
        "Cur_Name": "Доллар США",
        "Date": "2026-12-03T00:00:00",
    },
    {
        "Cur_Abbreviation": "RUB",
        "Cur_Scale": 100,
        "Cur_OfficialRate": 3.5512,
        "Cur_Name": "Российский рубль",
        "Date": "2026-12-03T00:00:00",
    },
    {
        "Cur_Abbreviation": "XAU",
        "Cur_Scale": 1,
        "Cur_OfficialRate": 9999.9,
        "Cur_Name": "Золото",
        "Date": "2026-12-03T00:00:00",
    },
]


def _row(code="USD", rate="3.2789", scale=1, fetched_at=None):
    return CurrencyRate.objects.create(
        code=code,
        name=f"Тестовая валюта {code}",
        scale=scale,
        official_rate=Decimal(rate),
        rate_date=timezone.localdate(),
        fetched_at=fetched_at or timezone.now(),
        source="НБРБ",
    )


@override_settings(RATES_CURRENCIES=("USD", "RUB"), RATES_TTL_MINUTES=60, RATES_FAILURE_BACKOFF_SECONDS=60)
class RatesServiceTests(TestCase):
    def setUp(self):
        rates._last_attempt_at = None
        rates._last_error = ""

    def test_payload_is_parsed_and_scale_is_applied(self):
        with patch.object(rates, "_download", return_value=PAYLOAD):
            rates.refresh(force=True)

        data = rates.get_rates()
        self.assertEqual([row["code"] for row in data["rates"]], ["RUB", "USD"])
        self.assertEqual(data["source"], "НБРБ")
        self.assertFalse(data["stale"])
        by_code = {row["code"]: row for row in data["rates"]}
        self.assertEqual(by_code["USD"]["unit_rate"], "3.278900")
        self.assertEqual(by_code["RUB"]["unit_rate"], "0.035512")
        self.assertNotIn("XAU", by_code)

    def test_fresh_cache_is_used_without_network(self):
        _row("USD")
        _row("RUB", rate="3.5512", scale=100)
        with patch.object(rates, "_download", side_effect=AssertionError("network must not be used")):
            data = rates.get_rates(["USD"])
        self.assertEqual(data["rates"][0]["unit_rate"], "3.278900")

    def test_convert_to_byn_uses_exact_decimal_arithmetic(self):
        _row("USD")
        _row("RUB", rate="3.5512", scale=100)
        with patch.object(rates, "_download", side_effect=AssertionError("network must not be used")):
            result = rates.convert_to_byn(Decimal("50.00"), "USD")
        self.assertEqual(result["amount"], Decimal("163.95"))
        self.assertEqual(result["source_amount"], Decimal("50.00"))
        self.assertEqual(result["source_currency"], "USD")
        self.assertEqual(result["exchange_rate"], Decimal("3.278900"))
        self.assertEqual(result["rate_source"], "НБРБ")

    def test_byn_conversion_is_a_noop(self):
        result = rates.convert_to_byn(Decimal("10.00"), "BYN")
        self.assertEqual(result["amount"], Decimal("10.00"))
        self.assertIsNone(result["exchange_rate"])
        self.assertEqual(result["source_currency"], "")

    def test_unknown_currency_is_rejected_without_network(self):
        with self.assertRaises(ApiError) as ctx:
            rates.convert_to_byn(Decimal("10.00"), "JPY")
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_CURRENCY")

    def test_stale_cache_is_returned_when_source_is_unavailable(self):
        _row("USD", fetched_at=timezone.now() - timedelta(hours=2))
        _row("RUB", rate="3.5512", scale=100, fetched_at=timezone.now() - timedelta(hours=2))
        with patch.object(rates, "_download", side_effect=URLError("offline")):
            data = rates.get_rates(["USD"])
        self.assertTrue(data["stale"])
        self.assertEqual(data["rates"][0]["unit_rate"], "3.278900")

    def test_no_cache_and_failed_source_raises_instead_of_inventing_rate(self):
        with patch.object(rates, "_download", side_effect=URLError("offline")):
            with self.assertRaises(ApiError) as ctx:
                rates.convert_to_byn(Decimal("10.00"), "USD")
        self.assertEqual(ctx.exception.code, "RATES_UNAVAILABLE")
        self.assertEqual(CurrencyRate.objects.count(), 0)

    def test_malformed_payload_keeps_previous_cache(self):
        _row("USD", fetched_at=timezone.now() - timedelta(hours=2))
        _row("RUB", rate="3.5512", scale=100, fetched_at=timezone.now() - timedelta(hours=2))
        with patch.object(rates, "_download", return_value={"unexpected": True}):
            with self.assertRaises(ApiError):
                rates.refresh(force=True)
        self.assertEqual(CurrencyRate.objects.count(), 2)

    def test_invalid_rate_values_do_not_enter_cache(self):
        payload = [
            {"Cur_Abbreviation": "USD", "Cur_Scale": 1, "Cur_OfficialRate": -1, "Cur_Name": "Доллар", "Date": "2026-12-03"},
            {"Cur_Abbreviation": "RUB", "Cur_Scale": 0, "Cur_OfficialRate": 3.5, "Cur_Name": "Рубль", "Date": "2026-12-03"},
        ]
        with patch.object(rates, "_download", return_value=payload):
            with self.assertRaises(ApiError) as ctx:
                rates.refresh(force=True)
        self.assertEqual(ctx.exception.code, "RATES_UNAVAILABLE")
        self.assertEqual(CurrencyRate.objects.count(), 0)

    def test_api_returns_rates_and_rejects_unknown_currency(self):
        _row("USD")
        _row("RUB", rate="3.5512", scale=100)
        response = self.client.get("/api/v1/rates?currency=usd")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["rates"][0]["code"], "USD")
        self.assertEqual(body["source"], "НБРБ")

        rejected = self.client.get("/api/v1/rates?currency=JPY")
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(rejected.json()["error"]["code"], "UNSUPPORTED_CURRENCY")
