from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.cache import caches
from django.test import TestCase, override_settings
from django.utils import timezone

from banking.models import Account, BankTransaction, CurrencyRate
from banking.seed import load_seed
from common.http import ApiError
from payments import services
from payments.models import Payment, PaymentKind, PaymentStatus

ALFA_ACCOUNT = "BY02BPSB30121962750139330010"
SECOND_ACCOUNT = "BY03BPSB30121692710539330020"
CLIENT_20 = 20
CLIENT_22 = 22
LOW_FUNDS_ACCOUNT = "BY02BPSB30121962750139330011"


class PaymentFlowTests(TestCase):
    def setUp(self):
        load_seed()
        self.base_tx = BankTransaction.objects.count()

    def _balance(self, client_id, iban):
        return Account.objects.get(client_id=client_id, iban=iban).balance

    def _prepare(self, amount="450", client_id=CLIENT_20, account=ALFA_ACCOUNT, counterparty="CP-001"):
        return services.prepare_payment(
            client_id, account, counterparty, amount, "BYN", purpose="канцтовары"
        )

    def test_prepare_creates_draft_without_debit(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        self.assertEqual(payment["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_confirm_api_requires_password_and_limits_failed_attempts(self):
        password = "test-payment-password"
        draft = self._prepare()
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        url = f"/api/v1/payments/{draft['id']}/confirm"
        body = {"client_id": CLIENT_20, "confirmed": True}

        def confirm(**fields):
            return self.client.post(url, {**body, **fields}, content_type="application/json",
                                    headers={"Idempotency-Key": "password-test"})

        with override_settings(PAYMENT_PASSWORD_HASH=""):
            self.assertEqual(confirm(payment_password=password).status_code, 503)

        with override_settings(PAYMENT_PASSWORD_HASH=make_password(password)), patch(
            "payments.authorization.cache", caches["default"]
        ) as payment_cache:
            payment_cache.delete("payment-password-failures")
            self.addCleanup(payment_cache.delete, "payment-password-failures")
            self.assertEqual(confirm().status_code, 400)
            for _ in range(5):
                self.assertEqual(confirm(payment_password="wrong").status_code, 403)
            self.assertEqual(confirm(payment_password=password).status_code, 429)
            self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
            self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before)
            payment_cache.delete("payment-password-failures")
            self.assertEqual(confirm(payment_password=password).json()["status"], PaymentStatus.SUCCEEDED)
            self.assertEqual(confirm().status_code, 400)
            self.assertTrue(confirm(payment_password=password).json()["replayed"])
            self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before - Decimal("450"))

    def test_no_payment_executes_without_explicit_confirmation(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        with self.assertRaises(ApiError) as ctx:
            services.confirm_payment(payment["id"], CLIENT_20, "key-1", confirmed=False)
        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")
        stored = Payment.objects.get(pk=payment["id"])
        self.assertEqual(stored.status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_confirmed_payment_debits_once_and_succeeds(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        result = services.confirm_payment(payment["id"], CLIENT_20, "key-2", confirmed=True)
        self.assertEqual(result["status"], PaymentStatus.SUCCEEDED)
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before - Decimal("450"))
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)

    def test_repeated_confirmation_with_same_key_does_not_double_debit(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        services.confirm_payment(payment["id"], CLIENT_20, "key-3", confirmed=True)
        replay = services.confirm_payment(payment["id"], CLIENT_20, "key-3", confirmed=True)
        self.assertTrue(replay.get("replayed"))
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before - Decimal("450"))
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)

    def test_second_confirmation_with_other_key_is_rejected(self):
        payment = self._prepare()
        services.confirm_payment(payment["id"], CLIENT_20, "key-4", confirmed=True)
        with self.assertRaises(ApiError) as ctx:
            services.confirm_payment(payment["id"], CLIENT_20, "key-5", confirmed=True)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)

    def test_cancelled_draft_cannot_be_confirmed(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        services.cancel_payment(payment["id"], CLIENT_20)
        with self.assertRaises(ApiError):
            services.confirm_payment(payment["id"], CLIENT_20, "key-6", confirmed=True)
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before)

    def test_insufficient_funds_is_blocked(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(amount="500", client_id=CLIENT_22, account=LOW_FUNDS_ACCOUNT, counterparty="CP-006")
        self.assertEqual(ctx.exception.code, "INSUFFICIENT_FUNDS")

    def test_unknown_counterparty_is_blocked(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(counterparty="CP-999")
        self.assertEqual(ctx.exception.code, "COUNTERPARTY_NOT_FOUND")

    def test_limit_exceeded_is_blocked(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(amount="10000.01")
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

    def test_invalid_amounts_are_rejected(self):
        for raw in ("0", "-5", "abc", "1.234"):
            with self.subTest(amount=raw), self.assertRaises(ApiError) as ctx:
                self._prepare(amount=raw)
            self.assertEqual(ctx.exception.code, "INVALID_AMOUNT")

    def test_unsupported_currency_is_blocked(self):
        with self.assertRaises(ApiError) as ctx:
            services.prepare_payment(CLIENT_20, ALFA_ACCOUNT, "CP-001", "450", "JPY")
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_CURRENCY")

    def test_invalid_account_is_blocked(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(account="BY00XXXX00000000000000000000")
        self.assertEqual(ctx.exception.code, "INVALID_ACCOUNT")

    def test_bank_timeout_is_reported_as_failure_not_success(self):
        before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        payment = self._prepare()
        with override_settings(MOCK_BANK_MODE="timeout"):
            result = services.confirm_payment(payment["id"], CLIENT_20, "key-t", confirmed=True)
        self.assertEqual(result["status"], PaymentStatus.FAILED)
        self.assertEqual(result["error_code"], "BANK_TIMEOUT")
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_bank_rejection_is_reported_as_failure(self):
        payment = self._prepare()
        with override_settings(MOCK_BANK_MODE="reject"):
            result = services.confirm_payment(payment["id"], CLIENT_20, "key-r", confirmed=True)
        self.assertEqual(result["status"], PaymentStatus.FAILED)
        self.assertEqual(result["error_code"], "PAYMENT_REJECTED")

    def test_malformed_bank_response_is_reported_as_failure(self):
        payment = self._prepare()
        with override_settings(MOCK_BANK_MODE="malformed"):
            result = services.confirm_payment(payment["id"], CLIENT_20, "key-m", confirmed=True)
        self.assertEqual(result["status"], PaymentStatus.FAILED)
        self.assertEqual(result["error_code"], "BANK_MALFORMED_RESPONSE")

    def test_audit_trail_records_preparation_and_execution(self):
        payment = self._prepare()
        services.confirm_payment(payment["id"], CLIENT_20, "key-a", confirmed=True)
        events = [e["event"] for e in services.payment_audit(payment["id"], CLIENT_20)]
        self.assertIn("PAYMENT_PREPARED", events)
        self.assertIn("CONFIRMED_PROCESSING", events)
        self.assertIn("BANK_SUCCEEDED", events)

    def test_draft_can_be_edited_without_debit_or_transaction(self):
        first_before = self._balance(CLIENT_20, ALFA_ACCOUNT)
        second_before = self._balance(CLIENT_20, SECOND_ACCOUNT)
        payment = self._prepare()

        updated = services.update_payment_draft(
            payment["id"], CLIENT_20,
            account_iban=SECOND_ACCOUNT, amount="300.50", purpose="аренда",
        )

        self.assertEqual(updated["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(updated["account_iban"], SECOND_ACCOUNT)
        self.assertEqual(updated["amount"], "300.50")
        self.assertEqual(updated["purpose"], "аренда")
        self.assertEqual(self._balance(CLIENT_20, ALFA_ACCOUNT), first_before)
        self.assertEqual(self._balance(CLIENT_20, SECOND_ACCOUNT), second_before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)
        events = [e["event"] for e in services.payment_audit(payment["id"], CLIENT_20)]
        self.assertIn("PAYMENT_DRAFT_UPDATED", events)

    def test_invalid_draft_edit_keeps_previous_values(self):
        payment = self._prepare(amount="9000", account=SECOND_ACCOUNT)

        with self.assertRaises(ApiError) as ctx:
            services.update_payment_draft(payment["id"], CLIENT_20, amount="10000.01")

        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")
        stored = Payment.objects.get(pk=payment["id"])
        self.assertEqual(stored.amount, Decimal("9000"))
        self.assertEqual(self._balance(CLIENT_20, SECOND_ACCOUNT), Decimal("19830.00"))

    def test_draft_edit_after_confirmation_is_rejected(self):
        payment = self._prepare()
        services.confirm_payment(payment["id"], CLIENT_20, "key-edit", confirmed=True)

        with self.assertRaises(ApiError) as ctx:
            services.update_payment_draft(payment["id"], CLIENT_20, amount="100")

        self.assertEqual(ctx.exception.code, "PAYMENT_NOT_EDITABLE")
        self.assertEqual(ctx.exception.status, 409)

    def test_draft_edit_rejects_unknown_fields(self):
        payment = self._prepare()
        with self.assertRaises(ApiError) as ctx:
            services.update_payment_draft(payment["id"], CLIENT_20, counterparty_id="CP-002")
        self.assertEqual(ctx.exception.code, "INVALID_ARGUMENT")

    def test_confirmation_revalidates_balance_after_draft_was_created(self):
        payment = self._prepare(amount="100", account=SECOND_ACCOUNT)
        Account.objects.filter(client_id=CLIENT_20, iban=SECOND_ACCOUNT).update(balance=Decimal("50.00"))

        with self.assertRaises(ApiError) as ctx:
            services.confirm_payment(payment["id"], CLIENT_20, "key-low", confirmed=True)

        self.assertEqual(ctx.exception.code, "INSUFFICIENT_FUNDS")
        self.assertEqual(ctx.exception.status, 422)
        stored = Payment.objects.get(pk=payment["id"])
        self.assertEqual(stored.status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)
        events = [e["event"] for e in services.payment_audit(payment["id"], CLIENT_20)]
        self.assertIn("CONFIRM_VALIDATION_FAILED", events)


@override_settings(RATES_CURRENCIES=("USD",))
class CurrencyConversionTests(TestCase):
    """Валютный черновик хранит сумму списания в BYN и исходную валюту отдельно."""

    def setUp(self):
        load_seed()
        self.base_tx = BankTransaction.objects.count()
        CurrencyRate.objects.create(
            code="USD",
            name="Доллар США",
            scale=1,
            official_rate=Decimal("3.2789"),
            rate_date=timezone.localdate(),
            fetched_at=timezone.now(),
            source="НБРБ",
        )

    def _prepare_usd(self, amount="50.00", client_id=CLIENT_20, account=ALFA_ACCOUNT, counterparty="CP-001"):
        return services.prepare_payment(client_id, account, counterparty, amount, "USD", purpose="услуги")

    def test_usd_draft_stores_byn_amount_and_source_rate_without_debit(self):
        before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance
        draft = self._prepare_usd()
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(draft["amount"], "163.95")
        self.assertEqual(draft["currency"], "BYN")
        self.assertEqual(draft["source_amount"], "50.00")
        self.assertEqual(draft["source_currency"], "USD")
        self.assertEqual(draft["exchange_rate"], "3.278900")
        self.assertEqual(draft["rate_date"], timezone.localdate().isoformat())
        self.assertEqual(draft["rate_source"], "НБРБ")
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_balance_and_limit_checks_use_converted_byn_amount(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare_usd("50.00", client_id=CLIENT_22, account=LOW_FUNDS_ACCOUNT, counterparty="CP-006")
        self.assertEqual(ctx.exception.code, "INSUFFICIENT_FUNDS")
        self.assertIn("не хватает 145.95 BYN", ctx.exception.message)

        with self.assertRaises(ApiError) as limit:
            self._prepare_usd("4000.00")
        self.assertEqual(limit.exception.code, "LIMIT_EXCEEDED")

    def test_confirmed_conversion_debits_byn_once_and_replay_is_idempotent(self):
        before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance
        draft = self._prepare_usd()
        result = services.confirm_payment(draft["id"], CLIENT_20, "key-usd", confirmed=True)
        self.assertEqual(result["status"], PaymentStatus.SUCCEEDED)
        self.assertEqual(result["amount"], "163.95")
        self.assertEqual(result["currency"], "BYN")
        replay = services.confirm_payment(draft["id"], CLIENT_20, "key-usd", confirmed=True)
        self.assertTrue(replay.get("replayed"))
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, before - Decimal("163.95"))
        self.assertEqual(BankTransaction.objects.count(), self.base_tx + 1)

    def test_amount_edit_keeps_source_currency_and_recalculates_rate(self):
        draft = self._prepare_usd()
        updated = services.update_payment_draft(draft["id"], CLIENT_20, amount="100.00")
        self.assertEqual(updated["source_currency"], "USD")
        self.assertEqual(updated["source_amount"], "100.00")
        self.assertEqual(updated["amount"], "327.89")
        self.assertEqual(updated["currency"], "BYN")

    def test_purpose_only_edit_preserves_conversion(self):
        draft = self._prepare_usd()
        updated = services.update_payment_draft(draft["id"], CLIENT_20, purpose="консультация")
        self.assertEqual(updated["purpose"], "консультация")
        self.assertEqual(updated["amount"], "163.95")
        self.assertEqual(updated["source_amount"], "50.00")
        self.assertEqual(updated["exchange_rate"], "3.278900")

    def test_edit_to_byn_clears_conversion_and_uses_byn_amount(self):
        draft = self._prepare_usd()
        updated = services.update_payment_draft(
            draft["id"], CLIENT_20, amount="100.00", currency="BYN",
        )
        self.assertEqual(updated["amount"], "100.00")
        self.assertEqual(updated["currency"], "BYN")
        self.assertEqual(updated["source_currency"], "")
        self.assertIsNone(updated["source_amount"])
        self.assertIsNone(updated["exchange_rate"])


class InternalTransferTests(TestCase):
    def setUp(self):
        load_seed()
        self.base_tx = BankTransaction.objects.count()

    def _balance(self, iban):
        return Account.objects.get(client_id=CLIENT_20, iban=iban).balance

    def _prepare(self, amount="100", source=ALFA_ACCOUNT, target=SECOND_ACCOUNT, client_id=CLIENT_20):
        return services.prepare_internal_transfer(client_id, source, target, amount, "BYN")

    def test_prepare_creates_internal_draft_without_debit(self):
        source_before = self._balance(ALFA_ACCOUNT)
        target_before = self._balance(SECOND_ACCOUNT)

        payment = self._prepare()

        self.assertEqual(payment["kind"], PaymentKind.INTERNAL)
        self.assertIsNone(payment["counterparty_id"])
        self.assertEqual(payment["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(payment["recipient_iban"], SECOND_ACCOUNT)
        self.assertEqual(self._balance(ALFA_ACCOUNT), source_before)
        self.assertEqual(self._balance(SECOND_ACCOUNT), target_before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_no_internal_transfer_without_explicit_confirmation(self):
        source_before = self._balance(ALFA_ACCOUNT)
        payment = self._prepare()

        with self.assertRaises(ApiError) as ctx:
            services.confirm_payment(payment["id"], CLIENT_20, "internal-no", confirmed=False)

        self.assertEqual(ctx.exception.code, "CONFIRMATION_REQUIRED")
        self.assertEqual(self._balance(ALFA_ACCOUNT), source_before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_confirmed_internal_transfer_debits_source_and_credits_target_once(self):
        source_before = self._balance(ALFA_ACCOUNT)
        target_before = self._balance(SECOND_ACCOUNT)
        payment = self._prepare()

        result = services.confirm_payment(payment["id"], CLIENT_20, "internal-ok", confirmed=True)

        self.assertEqual(result["status"], PaymentStatus.SUCCEEDED)
        self.assertEqual(self._balance(ALFA_ACCOUNT), source_before - Decimal("100"))
        self.assertEqual(self._balance(SECOND_ACCOUNT), target_before + Decimal("100"))
        transactions = BankTransaction.objects.filter(payment_id=payment["id"]).order_by("direction")
        self.assertEqual(transactions.count(), 2)
        self.assertEqual(transactions[0].direction, "IN")
        self.assertEqual(transactions[0].account_iban, SECOND_ACCOUNT)
        self.assertEqual(transactions[1].direction, "OUT")
        self.assertEqual(transactions[1].account_iban, ALFA_ACCOUNT)

    def test_repeated_internal_confirmation_with_same_key_does_not_double_move_money(self):
        source_before = self._balance(ALFA_ACCOUNT)
        target_before = self._balance(SECOND_ACCOUNT)
        payment = self._prepare()

        services.confirm_payment(payment["id"], CLIENT_20, "internal-replay", confirmed=True)
        replay = services.confirm_payment(payment["id"], CLIENT_20, "internal-replay", confirmed=True)

        self.assertTrue(replay.get("replayed"))
        self.assertEqual(self._balance(ALFA_ACCOUNT), source_before - Decimal("100"))
        self.assertEqual(self._balance(SECOND_ACCOUNT), target_before + Decimal("100"))
        self.assertEqual(BankTransaction.objects.filter(payment_id=payment["id"]).count(), 2)

    def test_internal_transfer_rejects_same_account(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(target=ALFA_ACCOUNT)
        self.assertEqual(ctx.exception.code, "SAME_ACCOUNT")

    def test_internal_transfer_rejects_unknown_target(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(target="BY00XXXX00000000000000000000")
        self.assertEqual(ctx.exception.code, "INVALID_TARGET_ACCOUNT")

    def test_internal_transfer_rejects_insufficient_funds(self):
        Account.objects.filter(client_id=CLIENT_20, iban=ALFA_ACCOUNT).update(balance=Decimal("50.00"))
        with self.assertRaises(ApiError) as ctx:
            self._prepare(amount="100")
        self.assertEqual(ctx.exception.code, "INSUFFICIENT_FUNDS")

    def test_internal_transfer_rejects_limit_exceeded(self):
        with self.assertRaises(ApiError) as ctx:
            self._prepare(amount="10000.01")
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

    def test_cancelled_internal_transfer_moves_nothing(self):
        source_before = self._balance(ALFA_ACCOUNT)
        target_before = self._balance(SECOND_ACCOUNT)
        payment = self._prepare()

        services.cancel_payment(payment["id"], CLIENT_20)

        self.assertEqual(self._balance(ALFA_ACCOUNT), source_before)
        self.assertEqual(self._balance(SECOND_ACCOUNT), target_before)
        self.assertEqual(BankTransaction.objects.count(), self.base_tx)

    def test_internal_draft_can_change_target_without_moving_money(self):
        third = Account.objects.create(
            client_id=CLIENT_20, iban="BY04BPSB30121692710539330030", balance=Decimal("5000.00"),
        )
        payment = self._prepare()
        updated = services.update_payment_draft(
            payment["id"], CLIENT_20, recipient_iban=third.iban, amount="25.50",
        )
        self.assertEqual(updated["recipient_iban"], third.iban)
        self.assertEqual(updated["amount"], "25.50")
        self.assertEqual(self._balance(ALFA_ACCOUNT), Decimal("24950.00"))
        self.assertEqual(self._balance(SECOND_ACCOUNT), Decimal("19830.00"))
        self.assertEqual(third.balance, Decimal("5000.00"))

    def test_transfer_api_prepares_then_existing_confirm_endpoint_executes(self):
        response = self.client.post(
            "/api/v1/transfers",
            {"client_id": CLIENT_20, "account_iban": ALFA_ACCOUNT,
             "target_account_iban": SECOND_ACCOUNT, "amount": "100", "currency": "BYN"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        draft = response.json()
        self.assertEqual(draft["kind"], PaymentKind.INTERNAL)

        with override_settings(PAYMENT_PASSWORD_HASH=make_password("test-payment-password")):
            confirmed = self.client.post(
                f"/api/v1/payments/{draft['id']}/confirm",
                {"client_id": CLIENT_20, "confirmed": True, "payment_password": "test-payment-password"},
                content_type="application/json",
                headers={"Idempotency-Key": "internal-api"},
            )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["status"], PaymentStatus.SUCCEEDED)


class PaymentDraftApiTests(TestCase):
    def setUp(self):
        load_seed()
        self.payment = services.prepare_payment(
            CLIENT_20, ALFA_ACCOUNT, "CP-001", "450", "BYN", purpose="канцтовары",
        )

    def test_patch_updates_draft_and_returns_fresh_card_data(self):
        before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

        response = self.client.patch(
            f"/api/v1/payments/{self.payment['id']}",
            {"client_id": CLIENT_20, "amount": "125.25", "purpose": "материалы"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["amount"], "125.25")
        self.assertEqual(body["purpose"], "материалы")
        self.assertEqual(body["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, before)
        self.assertFalse(BankTransaction.objects.filter(payment_id=self.payment["id"]).exists())

    def test_patch_after_confirmation_returns_conflict(self):
        services.confirm_payment(self.payment["id"], CLIENT_20, "key-api", confirmed=True)
        response = self.client.patch(
            f"/api/v1/payments/{self.payment['id']}",
            {"client_id": CLIENT_20, "amount": "10"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "PAYMENT_NOT_EDITABLE")
