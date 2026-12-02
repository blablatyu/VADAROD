from django.test import TestCase

from agent import orchestrator, parser
from agent.models import ChatSession
from banking import services
from banking.models import Account, Client
from banking.seed import load_seed
from payments.models import Payment, PaymentStatus

CLIENT_20 = 20
FIRST_ACCOUNT = "BY02BPSB30121962750139330010"
SECOND_ACCOUNT = "BY03BPSB30121692710539330020"


class AccountSettingsTests(TestCase):
    def setUp(self):
        load_seed()

    def _patch(self, iban, payload, client_id=CLIENT_20):
        return self.client.patch(
            f"/api/v1/accounts/{iban}?client_id={client_id}", payload, content_type="application/json",
        )

    def test_account_list_marks_primary_and_uses_friendly_names(self):
        body = self.client.get(f"/api/v1/accounts?client_id={CLIENT_20}").json()
        first, second = body["accounts"]
        self.assertEqual(first["display_name"], "Основной счёт")
        self.assertTrue(first["is_primary"])
        self.assertEqual(second["display_name"], "Счёт • 0020")
        self.assertFalse(second["is_primary"])

    def test_rename_and_move_primary_account(self):
        response = self._patch(SECOND_ACCOUNT, {"name": "Резервный", "is_primary": True})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["name"], "Резервный")
        self.assertEqual(body["display_name"], "Резервный")
        self.assertTrue(body["is_primary"])

        accounts = self.client.get(f"/api/v1/accounts?client_id={CLIENT_20}").json()["accounts"]
        self.assertFalse(accounts[0]["is_primary"])
        self.assertEqual(accounts[0]["display_name"], "Счёт • 0010")
        self.assertEqual(Client.objects.get(pk=CLIENT_20).primary_account_iban, SECOND_ACCOUNT)

    def test_account_settings_are_private_and_do_not_touch_money(self):
        before = Account.objects.get(client_id=CLIENT_20, iban=SECOND_ACCOUNT).balance

        missing = self._patch(SECOND_ACCOUNT, {"name": "Чужой"}, client_id=21)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "ACCOUNT_NOT_FOUND")
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=SECOND_ACCOUNT).name, "")

        rejected = self._patch(SECOND_ACCOUNT, {"name": "Резервный", "balance": "999999.00"})
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.json()["error"]["code"], "INVALID_ARGUMENT")

        saved = self._patch(SECOND_ACCOUNT, {"name": "Резервный", "is_primary": True})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=SECOND_ACCOUNT).balance, before)
        self.assertFalse(Payment.objects.exists())

    def test_invalid_account_settings_are_rejected(self):
        too_long = self._patch(SECOND_ACCOUNT, {"name": "x" * 81})
        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(too_long.json()["error"]["code"], "INVALID_ACCOUNT_NAME")

        newline = self._patch(SECOND_ACCOUNT, {"name": "Счёт\nдва"})
        self.assertEqual(newline.status_code, 400)
        self.assertEqual(newline.json()["error"]["code"], "INVALID_ACCOUNT_NAME")

        wrong_type = self._patch(SECOND_ACCOUNT, {"is_primary": "yes"})
        self.assertEqual(wrong_type.status_code, 400)
        self.assertEqual(wrong_type.json()["error"]["code"], "INVALID_ARGUMENT")

        empty = self._patch(SECOND_ACCOUNT, {})
        self.assertEqual(empty.status_code, 400)
        self.assertEqual(empty.json()["error"]["code"], "INVALID_ARGUMENT")

    def test_clearing_primary_falls_back_to_first_account(self):
        services.update_account_settings(CLIENT_20, SECOND_ACCOUNT, is_primary=True)
        body = self._patch(SECOND_ACCOUNT, {"is_primary": False}).json()
        self.assertFalse(body["is_primary"])
        self.assertEqual(services.primary_account_iban(Client.objects.get(pk=CLIENT_20)), FIRST_ACCOUNT)
        accounts = self.client.get(f"/api/v1/accounts?client_id={CLIENT_20}").json()["accounts"]
        self.assertTrue(accounts[0]["is_primary"])


class PrimaryAccountAgentTests(TestCase):
    def setUp(self):
        load_seed()
        self.session = ChatSession.objects.create(client_id=CLIENT_20)

    def _say(self, text):
        self.session.refresh_from_db()
        return orchestrator.process_message(self.session, text)

    def test_draft_uses_primary_account_when_account_is_not_named(self):
        services.update_account_settings(CLIENT_20, SECOND_ACCOUNT, name="Резервный", is_primary=True)
        reply = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")
        draft = reply["draft"]
        self.assertEqual(draft["account_iban"], SECOND_ACCOUNT)
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
        balance_step = next(step for step in reply["steps"] if step["tool"] == "get_balance")
        self.assertIn("основного счёта", balance_step["title"])
        self.assertEqual(Payment.objects.get(pk=draft["id"]).account_iban, SECOND_ACCOUNT)

    def test_explicit_ordinal_overrides_primary_account(self):
        services.update_account_settings(CLIENT_20, SECOND_ACCOUNT, is_primary=True)
        reply = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу с первого счёта")
        self.assertEqual(reply["draft"]["account_iban"], FIRST_ACCOUNT)

        numbered = self._say("Подготовь перевод 25 BYN на ООО Альфа за бумагу со счёта 2")
        self.assertEqual(numbered["draft"]["account_iban"], SECOND_ACCOUNT)
        self.assertEqual(numbered["draft"]["amount"], "25.00")

    def test_balance_reply_includes_structured_totals_for_all_accounts(self):
        reply = self._say("Покажи баланс по моим счетам")
        insight = next(item for item in reply["insights"] if item["kind"] == "balances")
        self.assertEqual(insight["currency"], "BYN")
        self.assertEqual(insight["total"], "44780.00")
        self.assertEqual(insight["unknown_count"], 0)
        self.assertEqual([account["iban"] for account in insight["accounts"]], [FIRST_ACCOUNT, SECOND_ACCOUNT])
        self.assertEqual([account["is_primary"] for account in insight["accounts"]], [True, False])
        self.assertEqual(insight["accounts"][0]["display_name"], "Основной счёт")
        self.assertIn("Основной счёт", reply["reply"])
        self.assertNotIn(FIRST_ACCOUNT, reply["reply"])

    def test_summary_reply_includes_structured_expense_metrics(self):
        reply = self._say("Покажи сводку за последние 14 дней")
        insight = next(item for item in reply["insights"] if item["kind"] == "summary")
        self.assertEqual(insight["currency"], "BYN")
        self.assertEqual(insight["incoming"], "5620.00")
        self.assertEqual(insight["outgoing"], "18391.30")
        self.assertEqual(insight["net"], "-12771.30")
        self.assertGreater(insight["count"], 0)
        self.assertIsNotNone(insight["largest"])
        self.assertLessEqual(insight["date_from"], insight["date_to"])

    def test_parser_reads_ordinal_account_without_using_it_as_amount(self):
        asserted = parser.parse("переведи 100 с первого счёта на ООО Альфа")
        self.assertEqual(asserted["account_ordinal"], 1)
        self.assertEqual(asserted["amount"], "100")
        self.assertEqual(parser.parse("переведи 100 со счёта 2 на ООО Альфа")["account_ordinal"], 2)
        self.assertIsNone(parser.parse("переведи 100 со счёта 0010 на ООО Альфа")["account_ordinal"])
        self.assertIsNone(parser.parse("переведи 100 на 20 счетов")["account_ordinal"])
