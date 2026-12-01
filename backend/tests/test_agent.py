from django.test import SimpleTestCase, TestCase

from agent import orchestrator, parser
from agent.models import ChatSession
from banking.models import Account, BankTransaction
from banking.seed import load_seed
from payments.models import PaymentStatus

CLIENT_20 = 20
ALFA_ACCOUNT = "BY02BPSB30121962750139330010"


class ParserTests(SimpleTestCase):
    def test_greeting_is_recognised(self):
        self.assertEqual(parser.parse("Привет")["intent"], "GREETING")
        self.assertEqual(parser.parse("здравствуйте")["intent"], "GREETING")

    def test_help_is_recognised_without_exact_phrase(self):
        for text in ("что ты умеешь", "чем помочь?", "справка"):
            with self.subTest(text=text):
                self.assertEqual(parser.parse(text)["intent"], "HELP")

    def test_why_rejected_ignores_yo_letter(self):
        self.assertEqual(parser.parse("почему платёж не прошёл")["intent"], "WHY_REJECTED")
        self.assertEqual(parser.parse("почему отклонили перевод")["intent"], "WHY_REJECTED")

    def test_calendar_intent_recognises_napomni(self):
        self.assertEqual(parser.parse("напомни завтра")["intent"], "CALENDAR_UNSUPPORTED")

    def test_lowercase_legal_form_is_extracted(self):
        intent = parser.parse("переведи ооо альфа 450 рублей за аренду")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["counterparty_query"], "ооо альфа")
        self.assertEqual(intent["amount"], "450")
        self.assertEqual(intent["purpose"], "аренду")

    def test_bare_counterparty_name_is_extracted(self):
        intent = parser.parse("оплати альфа 100")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["counterparty_query"], "альфа")
        self.assertEqual(intent["amount"], "100")

    def test_period_is_not_treated_as_purpose(self):
        intent = parser.parse("покажи операции за последние 7 дней")
        self.assertEqual(intent["intent"], "TRANSACTIONS")
        self.assertEqual(intent["purpose"], "")

    def test_previous_counterparty_pronoun(self):
        self.assertTrue(parser.parse("переведи ему 100")["uses_previous_counterparty"])


class AgentFlowTests(TestCase):
    def setUp(self):
        load_seed()
        self.session = ChatSession.objects.create(client_id=CLIENT_20)

    def _say(self, text):
        self.session.refresh_from_db()
        return orchestrator.process_message(self.session, text)

    def _balance(self):
        return Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

    def test_greeting_gets_friendly_reply(self):
        reply = self._say("привет")
        self.assertIn("Здравствуйте", reply["reply"])
        self.assertEqual(reply["steps"], [])

    def test_find_by_lowercase_name_returns_requisites(self):
        reply = self._say("реквизиты альфа")
        self.assertIn("ООО Альфа", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertTrue(any(s["tool"] == "get_counterparties" for s in reply["steps"]))

    def test_find_without_name_asks_clarification(self):
        reply = self._say("найди реквизиты")
        self.assertTrue(reply["clarification"])
        self.assertIn("Кого искать", reply["reply"])

    def test_prepare_with_free_form_name_creates_draft_without_debit(self):
        before = self._balance()
        before_tx = BankTransaction.objects.count()
        reply = self._say("переведи ооо альфа 450 рублей за аренду")
        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")
        self.assertEqual(self._balance(), before)
        self.assertEqual(BankTransaction.objects.count(), before_tx)

    def test_prepare_without_counterparty_asks_who(self):
        reply = self._say("переведи 100")
        self.assertTrue(reply["clarification"])
        self.assertIsNone(reply["draft"])
        self.assertIn("Кому перевести", reply["reply"])

    def test_prepare_without_amount_asks_amount(self):
        reply = self._say("переведи альфа")
        self.assertTrue(reply["clarification"])
        self.assertIsNone(reply["draft"])
        self.assertIn("сумму", reply["reply"].lower())

    def test_unknown_counterparty_is_not_invented(self):
        reply = self._say("переведи ооо Ноунейм 100")
        self.assertTrue(reply["clarification"])
        self.assertIsNone(reply["draft"])

    def test_search_falls_back_to_single_informative_word(self):
        reply = self._say("оплати альфа банк 100")
        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")

    def test_previous_counterparty_is_reused_for_pronoun(self):
        self._say("реквизиты альфа")
        reply = self._say("переведи ему 100")
        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")

    def test_why_without_payment_asks_for_number(self):
        reply = self._say("почему платёж не прошёл")
        self.assertTrue(reply["clarification"])
        self.assertIn("pay_", reply["reply"])
