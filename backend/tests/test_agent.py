import io
import json
import unittest
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from agent import knowledge, llm, orchestrator, parser, pronunciation, speech
from agent.models import AgentToolEvent, ChatSession
from banking.models import Account, BankTransaction, CurrencyRate
from banking.seed import load_seed
from payments.models import Payment, PaymentStatus
from common.http import ApiError

CLIENT_20 = 20
ALFA_ACCOUNT = "BY02BPSB30121962750139330010"
SECOND_ACCOUNT = "BY03BPSB30121692710539330020"


class ParserTests(SimpleTestCase):
    def test_greeting_is_recognised(self):
        self.assertEqual(parser.parse("Привет")["intent"], "GREETING")
        self.assertEqual(parser.parse("здравствуйте")["intent"], "GREETING")

    def test_help_is_recognised_without_exact_phrase(self):
        for text in ("что ты умеешь", "чем помочь?", "справка"):
            with self.subTest(text=text):
                self.assertEqual(parser.parse(text)["intent"], "HELP")

    def test_howto_wording_does_not_invent_counterparty(self):
        for text in (
            "мне нужно произвести платеж, как это сделать",
            "объясни мне как перевести на ип",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parser.parse(text)["counterparty_query"])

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

    def test_colloquial_filler_and_currency_typo_do_not_leak_into_name(self):
        intent = parser.parse("ну раз такое дело, переведи маме 5000 бун")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["counterparty_query"], "Мама")
        self.assertEqual(intent["amount"], "5000")
        self.assertEqual(intent["currency"], "BYN")

    def test_unknown_currency_is_not_part_of_recipient_name(self):
        intent = parser.parse("переведи 10 мандаринов на альфу")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["amount"], "10")
        self.assertEqual(intent["unknown_currency"], "мандаринов")
        self.assertIsNone(intent["currency"])
        self.assertEqual(intent["counterparty_query"], "альфу")

    def test_recipient_before_account_is_not_unknown_currency(self):
        intent = parser.parse("переведи 10 альфе на карту")
        self.assertIsNone(intent["unknown_currency"])
        self.assertEqual(intent["counterparty_query"], "альфе")

    def test_known_currency_words_are_not_reported_as_unknown(self):
        for text in ("переведи 10 долларов на альфу", "переведи 10 рублей на альфу"):
            with self.subTest(text=text):
                self.assertIsNone(parser.parse(text)["unknown_currency"])

    def test_period_is_not_treated_as_purpose(self):
        intent = parser.parse("покажи операции за последние 7 дней")
        self.assertEqual(intent["intent"], "TRANSACTIONS")
        self.assertEqual(intent["purpose"], "")

    def test_previous_counterparty_pronoun(self):
        self.assertTrue(parser.parse("переведи ему 100")["uses_previous_counterparty"])

    def test_spoken_amounts_are_converted(self):
        intent = parser.parse("ну переведи, пожалуйста, две тысячи пятьсот рублей ооо альфа за аренду")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["amount"], "2500")
        self.assertEqual(intent["counterparty_query"], "ооо альфа")
        self.assertEqual(intent["purpose"], "аренду")

    def test_spoken_fraction_and_number_forms(self):
        self.assertEqual(parser.parse("оплати альфа полторы тысячи")["amount"], "1500")
        self.assertEqual(parser.parse("оплати альфа пятьсот сорок пять рублей")["amount"], "545")
        self.assertEqual(parser.parse("покажи операции за семь дней")["intent"], "TRANSACTIONS")

    def test_draft_edit_extracts_account_and_amount(self):
        intent = parser.parse("измени счёт списания на 0020 и сумму на 30")
        self.assertEqual(intent["intent"], "EDIT_PAYMENT")
        self.assertEqual(intent["account_hint"], "0020")
        self.assertEqual(intent["amount"], "30")

    def test_new_payment_keeps_source_account_as_hint(self):
        intent = parser.parse("переведи 100 со счёта 0010 на ООО Альфа за аренду")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["account_hint"], "0010")
        self.assertEqual(intent["amount"], "100")
        self.assertEqual(intent["purpose"], "аренду")

    def test_internal_transfer_extracts_own_account_names(self):
        intent = parser.parse("переведи с карты виза на карту мир 100 рублей")
        self.assertEqual(intent["intent"], "INTERNAL_TRANSFER")
        self.assertEqual(intent["source_account_query"], "виза")
        self.assertEqual(intent["target_account_query"], "мир")
        self.assertTrue(intent["target_account_explicit"])
        self.assertEqual(intent["amount"], "100")
        self.assertIsNone(intent["counterparty_query"])

    def test_bare_recipient_without_account_noun_stays_external(self):
        intent = parser.parse("переведи на маму 100")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertEqual(intent["counterparty_query"], "Мама")
        self.assertFalse(intent["target_account_explicit"])

    def test_internal_transfer_accepts_inflected_account_names(self):
        intent = parser.parse("переведи с визы на мир 50")
        self.assertEqual(intent["intent"], "INTERNAL_TRANSFER")
        self.assertEqual(intent["source_account_query"], "визы")
        self.assertEqual(intent["target_account_query"], "мир")
        self.assertEqual(intent["amount"], "50")

    def test_transfer_document_is_not_mistaken_for_own_account(self):
        intent = parser.parse("Подготовь документ на перевод")
        self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
        self.assertIsNone(intent["target_account_query"])

    def test_contact_delete_and_payment_list_intents(self):
        delete = parser.parse("удали контакт ООО Альфа")
        self.assertEqual(delete["intent"], "DELETE_CONTACT")
        self.assertEqual(delete["counterparty_query"], "ООО Альфа")
        self.assertEqual(parser.parse("покажи мои платежи")["intent"], "LIST_PAYMENTS")

    def test_generic_refresh_is_not_draft_edit(self):
        self.assertEqual(parser.parse("обнови остаток по счёту")["intent"], "BALANCE")

    def test_currency_words_do_not_pollute_contact_name(self):
        for text, name, code in (
            ("переведи альфе 50 рупий", "альфе", "INR"),
            ("Перевод Альфа 50 рупий", "Альфа", "INR"),
            ("переведи бета 50 ркпиц", "бета", None),
            ("переведи 50 доларов альфе", "альфе", "USD"),
        ):
            with self.subTest(text=text):
                intent = parser.parse(text)
                self.assertEqual(intent["intent"], "PREPARE_PAYMENT")
                self.assertEqual(intent["counterparty_query"], name)
                self.assertEqual(intent["amount"], "50")
                self.assertEqual(intent["currency"], code)

    def test_conversational_fillers_do_not_pollute_contact_name(self):
        for text in (
            "кароче переведи на альфа 20 долларов",
            "переведи кароче альфа 20 долларов",
            "ну слушай, переведи просто на альфа 20 баксов",
        ):
            with self.subTest(text=text):
                intent = parser.parse(text)
                self.assertEqual(intent["counterparty_query"], "альфа")
                self.assertEqual(intent["amount"], "20")
                self.assertEqual(intent["currency"], "USD")

    def test_past_tense_payment_questions_are_history(self):
        for text in (
            "Что я оплатил вчера?",
            "Сколько я заплатил за аренду?",
            "Куда ушли деньги?",
            "Что за операция 17 ноября?",
            "Сколько я платил за свет?",
            "Кому я переводил деньги в октябре?",
            "Почему списали деньги?",
            "Куда делись деньги?",
        ):
            with self.subTest(text=text):
                self.assertEqual(parser.parse(text)["intent"], "TRANSACTIONS")

    def test_reminder_is_not_turned_into_a_payment(self):
        self.assertEqual(parser.parse("Напомни оплатить аренду завтра")["intent"], "CALENDAR_UNSUPPORTED")

    def test_limits_fees_and_payment_status_are_recognised(self):
        self.assertEqual(parser.parse("Какой у меня лимит на перевод?")["intent"], "LIMITS")
        self.assertEqual(parser.parse("Есть ли комиссия за перевод?")["intent"], "FEES")
        self.assertEqual(parser.parse("Что с платежом?")["intent"], "PAYMENT_STATUS")
        self.assertEqual(parser.parse("Платёж прошёл?")["intent"], "PAYMENT_STATUS")

    def test_misspelled_banking_word_does_not_break_intent(self):
        self.assertEqual(parser.parse("Какой у меня балнс?")["intent"], "BALANCE")

    def test_rates_intent_is_recognised(self):
        for text in ("какой курс доллара", "покажи курсы валют", "котировки НБРБ"):
            with self.subTest(text=text):
                self.assertEqual(parser.parse(text)["intent"], "RATES")
        self.assertEqual(parser.parse("Сколько стоит доллар?")["intent"], "RATES")
        self.assertEqual(parser.parse("переведи 50 долларов альфе")["intent"], "PREPARE_PAYMENT")


class PronunciationTests(SimpleTestCase):
    def test_amounts_are_spoken_with_correct_morphology(self):
        self.assertEqual(
            pronunciation.prepare("Сумма: 450.00 BYN."),
            "Сумма: четыреста пятьдесят рублей.",
        )
        self.assertEqual(
            pronunciation.prepare("1 234,50 BYN"),
            "Одна тысяча двести тридцать четыре рубля и пятьдесят копеек.",
        )

    def test_amount_uses_accusative_after_na(self):
        self.assertEqual(
            pronunciation.prepare("Перевод на 1 250,00 BYN"),
            "Перевод на одну тысячу двести пятьдесят рублей.",
        )

    @unittest.skipUnless(pronunciation._num2words, "num2words не установлен")
    def test_date_is_spoken_with_ordinals(self):
        self.assertEqual(
            pronunciation.prepare("Платёж от 2026-11-24"),
            "Платёж от двадцать четвёртого ноября две тысячи двадцать шестого года.",
        )
        self.assertEqual(
            pronunciation.prepare("Срок — 2026-12-02"),
            "Срок, второе декабря две тысячи двадцать шестого года.",
        )

    def test_legal_forms_are_spelled_out_and_numbers_are_never_skipped(self):
        self.assertEqual(
            pronunciation.prepare("ООО Альфа, УНП 191234567"),
            "О О О Альфа, У Н П один девять один два три четыре пять шесть семь.",
        )

    def test_technical_ids_are_not_read_letter_by_letter(self):
        text = pronunciation.prepare("Черновик платежа pay_ab12cd34 готов")
        self.assertNotIn("pay_", text)
        self.assertIn("платежа готов", text)

    def test_stress_marks_are_only_for_neural_voice(self):
        self.assertIn("перевед+ите", pronunciation.prepare("Переведите 450 BYN", stress_marks=True).lower())
        self.assertEqual(pronunciation.prepare("Переведите 450 BYN"), "Переведите четыреста пятьдесят рублей.")

    def test_no_digits_are_left_for_silero(self):
        for text in (
            "За 7 дней и 3 операции",
            "Клиент 007",
            "Покажи операции за 24.11.2026",
            "Дата 32.13.2026",
            "0 BYN",
        ):
            with self.subTest(text=text):
                self.assertNotRegex(pronunciation.prepare(text), r"\d")

    @unittest.skipUnless(pronunciation._num2words, "num2words не установлен")
    def test_number_case_and_gender_follow_context(self):
        self.assertEqual(pronunciation.prepare("До 5 дней"), "До пяти дней.")
        self.assertEqual(pronunciation.prepare("На 5 дней"), "На пять дней.")
        self.assertEqual(pronunciation.prepare("Более 2 операций"), "Более двух операций.")
        self.assertEqual(pronunciation.prepare("2 операции"), "Две операции.")
        self.assertEqual(pronunciation.prepare("1 операция"), "Одна операция.")
        self.assertEqual(pronunciation.prepare("1 платёж"), "Один платёж.")

    def test_percents_ranges_and_time_are_spoken(self):
        self.assertEqual(pronunciation.prepare("5%"), "Пять процентов.")
        self.assertEqual(pronunciation.prepare("1%"), "Один процент.")
        self.assertEqual(pronunciation.prepare("2%"), "Два процента.")
        self.assertEqual(pronunciation.prepare("5-10 дней"), "От пяти до десяти дней.")
        self.assertEqual(
            pronunciation.prepare("В 14:30"),
            "В четырнадцать часов тридцать минут.",
        )

    @unittest.skipUnless(pronunciation._num2words, "num2words не установлен")
    def test_currency_compound_and_latin_text_are_safe(self):
        self.assertEqual(
            pronunciation.prepare("BYN-расчётный счёт"),
            "Белорусский расчётный счёт.",
        )
        self.assertIn("а пи ай", pronunciation.prepare("API и QR").lower())
        self.assertNotRegex(pronunciation.prepare("English text"), r"[A-Za-z]")

    def test_dash_and_unsupported_symbols_are_cleaned(self):
        self.assertEqual(pronunciation.prepare("Крупнейшая — оплата"), "Крупнейшая, оплата.")
        spoken = pronunciation.prepare("Символы: (скобки), «кавычки», |, № 5, API.")
        self.assertNotRegex(spoken, r"[A-Za-z0-9()«»|№$%]")


class SpeechTextTests(SimpleTestCase):
    def test_long_answer_is_split_at_punctuation(self):
        text = "Первая фраза. " + "Очень длинная фраза, " * 20 + "конец."
        chunks = speech._split_for_tts(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 220 for chunk in chunks))
        self.assertEqual(chunks[0], "Первая фраза.")
        self.assertTrue(chunks[-1].endswith("конец."))

    def test_pause_is_longer_after_a_sentence_than_after_a_comma(self):
        self.assertGreater(speech._chunk_pause("Готово."), speech._chunk_pause("и подскажу"))
        self.assertLess(speech._chunk_pause("Остаток,"), speech._chunk_pause("и подскажу"))


class SpeechStatusTests(SimpleTestCase):
    @override_settings(VOICE_PROVIDER="browser")
    def test_browser_provider_has_no_server_voice(self):
        status = speech.status()
        self.assertFalse(status["available"])
        self.assertIsNone(status["engine"])
        self.assertEqual(status["label"], "")

    @override_settings(VOICE_PROVIDER="silero", VOICE_SILERO_MODEL="Z:/missing/model.pt")
    def test_missing_model_is_reported_as_unavailable(self):
        self.assertFalse(speech.status()["available"])

    @override_settings(VOICE_PROVIDER="browser")
    def test_synthesis_fails_cleanly_without_engine(self):
        with self.assertRaises(ApiError):
            speech.synthesize("Добрый день")

    @override_settings(VOICE_PROVIDER="browser")
    def test_unknown_speaker_is_rejected(self):
        with self.assertRaises(ApiError) as caught:
            speech.synthesize("Добрый день", speaker="unknown")
        self.assertEqual(caught.exception.code, "VOICE_SPEAKER_UNKNOWN")

    @override_settings(VOICE_SILERO_SPEAKER="baya")
    def test_voice_options_are_named_anna_and_artyom(self):
        options = speech._voice_options()
        self.assertEqual(
            [(item["id"], item["label"], item["gender"]) for item in options],
            [("baya", "Анна", "female"), ("aidar", "Артём", "male")],
        )

    @override_settings(VOICE_PROVIDER="browser")
    def test_status_endpoint_is_public_and_truthful(self):
        response = self.client.get("/api/v1/chat/speech/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "available": False, "engine": None, "label": "", "speaker": "", "voices": [],
        })

    def test_ascii_model_path_is_passed_to_torch_unchanged(self):
        path = r"C:\models\v5_6_ru.pt"
        self.assertEqual(speech._torch_path(path), path)


@override_settings(LLM_PROVIDER="none", LLM_NARRATION=False)
class AgentFlowTests(TestCase):
    def test_contact_card_saves_directly_and_keeps_payment_context(self):
        from banking.services import search_counterparties

        self._say("Переведи 42 BYN маме за продукты")
        form = self._say("Добавить контакт Мама")
        self.assertEqual(form["contact_form"], {"name": "Мама"})
        self.assertNotIn("одним сообщением", form["reply"])
        fields = {"client_id": 20, "session_id": self.session.pk, "name": "Мама", "unp": "900000220"}
        invalid = self.client.post("/api/v1/chat/contact", {**fields, "iban": "BY00"}, content_type="application/json")
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(search_counterparties(20, "Мама"))
        saved = self.client.post(
            "/api/v1/chat/contact", {**fields, "iban": "BY00TEST00000000000000000220"}, content_type="application/json",
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["reply"]["suggestions"], ["Продолжить перевод"])
        self.assertEqual(saved.json()["session"]["last_counterparty_id"], search_counterparties(20, "Мама")[0]["id"])
        self.assertFalse(search_counterparties(21, "Мама"))
        draft = self._say("Продолжить перевод")["draft"]
        self.assertEqual(draft["recipient_name"], "Мама")
        self.assertEqual(draft["amount"], "42.00")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)

    @override_settings(LLM_PROVIDER="llama.cpp")
    def test_explicit_recipient_replaces_previous_contact_without_model(self):
        self._say("Найди ООО Бета")
        with patch("agent.llm.plan", side_effect=AssertionError("Should use banking workflow")):
            answer = self._say("отправь 200 рублей альфа")
        self.assertIn("назначение", answer["reply"])
        self.assertIsNone(self._say("подтвердить")["draft"])
        self.assertEqual(self._say("за бумагу")["draft"]["recipient_name"], "ООО Альфа")

    def test_added_contact_account_is_private_to_profile(self):
        endpoint = "/api/v1/counterparties?client_id=20"
        iban = "BY00TEST00000000000000000002"
        response = self.client.post(endpoint, {"contact_id": "CP-005", "iban": iban}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        own = self.client.get(endpoint + "&query=CP-005").json()["counterparties"][0]
        other = self.client.get("/api/v1/counterparties?client_id=21&query=CP-005").json()["counterparties"][0]
        self.assertIn(iban, own["accounts"])
        self.assertNotIn(iban, other["accounts"])

    def test_partial_name_and_scaled_amount(self):
        self.assertIn("ООО Альфа", self._say("Найди ООО Альф")["reply"])
        reply = self._say("250 тысяч рублей на ООО Альфа")
        self.assertEqual(reply["error"], "LIMIT_EXCEEDED")
        self.assertIn("250000", reply["reply"])

    def test_create_missing_contact_and_resume_payment(self):
        reply = self._say("Подготовь перевод 20 BYN на ООО Пример за бумагу")
        self.assertIn("Добавить контакт", reply["reply"])
        self._say("Добавить контакт ООО Пример; УНП 900000001; IBAN BY00TEST00000000000000000001")
        from banking.services import search_counterparties
        self.assertFalse(search_counterparties(20, "Пример"))
        self.assertIn("сохранён", self._say("Сохранить контакт")["reply"])
        self.assertFalse(search_counterparties(21, "Пример"))
        self.assertEqual(self._say("Продолжить перевод")["draft"]["recipient_name"], "ООО Пример")

    def setUp(self):
        load_seed()
        self.session = ChatSession.objects.create(client_id=CLIENT_20)

    def _say(self, text):
        self.session.refresh_from_db()
        return orchestrator.process_message(self.session, text)

    def _balance(self):
        return Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

    def _name_accounts(self):
        Account.objects.filter(client_id=CLIENT_20, iban=ALFA_ACCOUNT).update(name="Visa")
        Account.objects.filter(client_id=CLIENT_20, iban=SECOND_ACCOUNT).update(name="Mir")

    def test_own_account_transfer_is_not_looked_up_as_contact(self):
        self._name_accounts()
        source_before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance
        target_before = Account.objects.get(client_id=CLIENT_20, iban=SECOND_ACCOUNT).balance

        reply = self._say("переведи с карты виза на карту мир 100 рублей")

        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIn("Черновик перевода между своими счетами", reply["reply"])
        draft = reply["draft"]
        self.assertIsNotNone(draft)
        self.assertEqual(draft["kind"], "INTERNAL")
        self.assertEqual(draft["account_iban"], ALFA_ACCOUNT)
        self.assertEqual(draft["recipient_iban"], SECOND_ACCOUNT)
        self.assertEqual(draft["recipient_name"], "Mir")
        self.assertEqual(draft["amount"], "100.00")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, source_before)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=SECOND_ACCOUNT).balance, target_before)
        self.assertFalse(BankTransaction.objects.filter(payment_id=draft["id"]).exists())

    def test_own_account_transfer_asks_amount_and_continues_context(self):
        self._name_accounts()
        first = self._say("переведи с карты виза на карту мир")
        self.assertIn("Введите сумму", first["reply"])
        self.assertIsNone(first["draft"])

        second = self._say("100")
        self.assertIsNotNone(second["draft"])
        self.assertEqual(second["draft"]["amount"], "100.00")
        self.assertEqual(second["draft"]["recipient_iban"], SECOND_ACCOUNT)

    def test_unknown_own_account_target_is_reported_without_draft(self):
        self._name_accounts()
        reply = self._say("переведи с карты виза на карту накопления 100")
        self.assertIn("не найден среди ваших счетов", reply["reply"])
        self.assertIsNone(reply["draft"])

    def test_named_source_with_contact_recipient_stays_external(self):
        from banking.services import create_demo_contact

        self._name_accounts()
        create_demo_contact(20, "Мама", "900000120", "BY00TEST00000000000000000120")
        before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

        reply = self._say("переведи с карты виза на маму 100 за подарок")

        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["kind"], "EXTERNAL")
        self.assertEqual(reply["draft"]["recipient_name"], "Мама")
        self.assertEqual(reply["draft"]["account_iban"], ALFA_ACCOUNT)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, before)

    def test_unknown_contact_request_gets_contextual_suggestions(self):
        reply = self._say("удали контакт")
        self.assertEqual(reply["suggestions"], [
            "Покажи контакты",
            "Добавить контакт",
            "Кому я могу отправить деньги?",
        ])
        self.assertNotIn("Оцени остаток через 14 дней", reply["suggestions"])

    def test_pending_payment_suggestions_match_the_next_step(self):
        reply = self._say("Подготовь перевод")
        self.assertEqual(reply["suggestions"], ["Покажи контакты", "Добавить контакт", "Отменить"])
        cancelled = self._say("Отменить")
        self.assertIn("Прекратил", cancelled["reply"])
        self.assertFalse(ChatSession.objects.get(pk=self.session.pk).pending)

    def test_fallback_suggestions_change_between_messages(self):
        first = self._say("непонятный запрос про кота")
        second = self._say("расскажи про кота")
        self.assertEqual(first["steps"], [])
        self.assertNotEqual(first["suggestions"], second["suggestions"])

    def test_receipt_creates_only_a_reviewable_draft(self):
        before = self._balance()
        receipt = SimpleUploadedFile("receipt.txt", "Получатель: ООО Альфа\nИтого: 25,15 BYN\nНазначение: Бумага\n".encode())
        response = self.client.post("/api/v1/chat/receipt?client_id=20", {"receipt": receipt})
        self.assertEqual(response.status_code, 200)
        draft = response.json()["reply"]["draft"]
        self.assertEqual(draft["amount"], "25.15")
        self.assertEqual(draft["purpose"], "Бумага")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)

    def test_summary_reads_current_history_for_its_profile(self):
        reply = self._say("Покажи сводку за последние 14 дней")
        self.assertIn("Поступления: 5620.00", reply["reply"])
        self.assertIn("Расходы: 18391.30", reply["reply"])
        self.assertNotIn("42830.00", reply["reply"])

    def test_reports_filter_history_and_keep_category_when_period_changes(self):
        BankTransaction.objects.create(client_id=20, date="2026-11-24", counterparty_name="Тестовое поступление",
                                       amount="12.34", direction="IN")
        BankTransaction.objects.create(client_id=20, date="2026-11-24", counterparty_name="Тестовое списание",
                                       amount="56.78", direction="OUT")
        report = self._say("Список пополнений с 24.11.2026 по 24.11.2026")
        self.assertIn("+12.34 BYN · Тестовое поступление", report["reply"])
        self.assertIn("+12.34 BYN · Тестовое поступление", report["reply_details"])
        self.assertNotIn("56.78", report["reply"])
        follow_up = self._say("А за две недели?")
        self.assertIn("Поступления с 2026-11-11", follow_up["reply"])
        self.assertEqual(follow_up["steps"][0]["params"]["direction"], "IN")
        self.assertFalse(Payment.objects.exists())

    def test_transfer_report_uses_executed_documents_and_validates_period(self):
        report = self._say("Отчёт по переводам с 2026-11-11 по 2026-11-12")["reply"]
        self.assertIn("Исполненные переводы", report)
        self.assertIn("Расходы: 2090.50", report)
        self.assertIn("−840.50 BYN · ООО Альфа", report)
        self.assertIn("Начальная дата", self._say("Отчёт по операциям с 24.11.2026 по 01.11.2026")["reply"])
        self.assertIn("Проверьте даты", self._say("Отчёт по операциям с 31.02.2026 по 01.11.2026")["reply"])

    def test_year_summary_and_month_follow_up(self):
        year = self._say("Покажи сводку за год")["reply"]
        self.assertIn("Крупнейшее списание", year)
        self.assertIn("43 операции", year)
        self.assertNotIn("43 операции", self._say("А за месяц?")["reply"])

    def test_manual_balance_is_reflected_in_chat_and_respects_account_owner(self):
        path = f"/api/v1/accounts/{ALFA_ACCOUNT}/balance"
        result = self.client.patch(path + "?client_id=21", {"balance": "123,45"}, content_type="application/json")
        self.assertEqual(result.status_code, 404)
        result = self.client.patch(path + "?client_id=20", {"balance": "123,45"}, content_type="application/json")
        self.assertEqual(result.status_code, 200)
        self.assertIn("123.45 BYN", self._say("Сколько денег на счетах?")["reply"])

    def test_follow_up_reuses_summary_after_reloading_session(self):
        self._say("Покажи сводку за последние 14 дней")
        follow_up = self._say("А за 7 дней?")
        self.assertIn("2026-11-18", follow_up["reply"])
        self.assertEqual(len(ChatSession.objects.get(pk=self.session.pk).memory["turns"]), 2)

    def test_short_recipient_and_purpose_continue_payment_after_help(self):
        self.assertIn("получателя", self._say("Подготовь документ на перевод")["reply"])
        self.assertIn("сумму", self._say("Альфа")["reply"])
        self._say("Что ты умеешь?")
        self.assertIn("назначение", self._say("90 BYN")["reply"])
        before = self._balance()
        draft = self._say("канцтовары")["draft"]
        self.assertEqual(draft["recipient_name"], "ООО Альфа")
        self.assertEqual(draft["amount"], "90.00")
        self.assertEqual(self._balance(), before)

    def test_phone_contact_continues_pending_payment_without_using_phone_as_amount(self):
        self._say("Подготовь документ на перевод")
        contacts = self._say("Покажи контакты")
        self.assertIn("+375000000001", contacts["suggestions"])
        self.assertEqual(len(contacts["suggestions"]), 6)
        self.assertIn("сумму", self._say("+375 (00) 000-00-01")["reply"])
        draft = self._say("25 BYN за бумагу")["draft"]
        self.assertEqual(draft["recipient_name"], "ООО Альфа")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)

    def test_mobile_amount_variants_update_pending_payment_without_losing_recipient(self):
        self._say("Подготовь документ на перевод ООО Альфа")
        for text, amount in (("300р", "300.00"), ("600п", "600.00"), ("500р", "500.00"), ("500,50BYN", "500.50")):
            with self.subTest(text=text):
                reply = self._say(text)
                self.assertIn(f"{amount} BYN", reply["reply"])
                self.assertIn("назначение", reply["reply"])
                self.assertIsNone(reply["draft"])
        before = self._balance()
        draft = self._say("за канцтовары")["draft"]
        self.assertEqual(draft["recipient_name"], "ООО Альфа")
        self.assertEqual(draft["amount"], "500.50")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)

    @override_settings(RATES_CURRENCIES=("USD",))
    def test_explicit_foreign_currency_becomes_byn_draft_with_conversion(self):
        CurrencyRate.objects.create(
            code="USD", name="Доллар США", scale=1, official_rate="3.2789",
            rate_date=date(2026, 12, 3), fetched_at=timezone.now(), source="НБРБ",
        )
        self._say("Подготовь документ на перевод ООО Альфа")
        reply = self._say("50 USD")
        self.assertEqual(reply["clarification"], True)
        self.assertIn("назначение", reply["reply"])
        reply = self._say("за консультацию")
        draft = reply["draft"]
        self.assertEqual(draft["amount"], "163.95")
        self.assertEqual(draft["currency"], "BYN")
        self.assertEqual(draft["source_amount"], "50.00")
        self.assertEqual(draft["source_currency"], "USD")
        self.assertIn("Конвертация: 50.00 USD → 163.95 BYN", reply["reply"])
        self.assertIn("по курсу НБРБ 3.278900", reply["reply"])

    @override_settings(RATES_CURRENCIES=("USD",))
    def test_colloquial_filler_does_not_break_counterparty_lookup(self):
        CurrencyRate.objects.create(
            code="USD", name="Доллар США", scale=1, official_rate="3.2789",
            rate_date=date(2026, 12, 3), fetched_at=timezone.now(), source="НБРБ",
        )
        reply = self._say("кароче переведи на альфа 20 долларов")

        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIsNone(reply.get("contact_form"))
        self.assertIn("назначение", reply["reply"])

        draft = self._say("за консультацию")["draft"]
        self.assertIsNotNone(draft)
        self.assertEqual(draft["recipient_name"], "ООО Альфа")
        self.assertEqual(draft["source_amount"], "20.00")
        self.assertEqual(draft["source_currency"], "USD")

    @override_settings(RATES_CURRENCIES=("USD",))
    def test_rates_question_uses_official_cached_rate(self):
        CurrencyRate.objects.create(
            code="USD", name="Доллар США", scale=1, official_rate="3.2789",
            rate_date=date(2026, 12, 3), fetched_at=timezone.now(), source="НБРБ",
        )
        reply = self._say("какой курс доллара")
        self.assertIn("3.2789 BYN", reply["reply"])
        self.assertIn("НБРБ", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"][0]["tool"], "get_rates")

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

    def test_unknown_currency_gets_actionable_reply_without_contact_form(self):
        reply = self._say("переведи 10 мандаринов на альфу")
        self.assertEqual(reply["error"], "UNSUPPORTED_CURRENCY")
        self.assertIn("Валюта «мандаринов» не найдена", reply["reply"])
        self.assertIn("BYN", reply["reply"])
        self.assertTrue(reply["clarification"])
        self.assertIsNone(reply["draft"])
        self.assertNotIn("contact_form", reply)

    def test_unknown_currency_follow_up_accepts_supported_currency(self):
        self._say("переведи 10 мандаринов на альфу")
        reply = self._say("10 BYN")
        self.assertNotEqual(reply["error"], "UNSUPPORTED_CURRENCY")
        self.assertNotIn("не найдена", reply["reply"])

    def test_stop_cancels_pending_payment_after_contact_form(self):
        self._say("переведи ооо Ноунейм 100")
        form = self._say("Добавить контакт Ноунейм")
        self.assertEqual(form["contact_form"], {"name": "Ноунейм"})

        stopped = self._say("стоп")

        self.assertIn("Остановил", stopped["reply"])
        self.assertNotIn("Уточните", stopped["reply"])
        self.assertEqual(stopped["mode"], "demo-rules")
        self.assertIsNone(stopped.get("contact_form"))
        self.assertIsNone(stopped["draft"])
        self.session.refresh_from_db()
        self.assertEqual(self.session.pending, {})

    def test_stop_cancels_contact_proposal_without_saving_it(self):
        from banking.services import search_counterparties

        self._say("Добавить контакт ООО Стоп; УНП 900000001; IBAN BY00TEST00000000000000000001")
        self.session.refresh_from_db()
        self.assertIn("new_contact", self.session.memory)

        stopped = self._say("стоп")

        self.assertIn("Ничего не отправлено и не сохранено", stopped["reply"])
        self.session.refresh_from_db()
        self.assertNotIn("new_contact", self.session.memory)
        self.assertFalse(search_counterparties(20, "ООО Стоп"))

    def test_stop_cancels_reminder_setup(self):
        self._say("Напомни оплатить аренду")
        self.session.refresh_from_db()
        self.assertIn("reminder_missing_date", self.session.memory)

        stopped = self._say("стоп")

        self.assertIn("Остановил", stopped["reply"])
        self.session.refresh_from_db()
        self.assertNotIn("reminder_missing_date", self.session.memory)
        self.assertNotIn("reminder_preview", self.session.memory)

    def test_stop_does_not_cancel_or_execute_existing_draft(self):
        draft = self._say("переведи 10 BYN на ООО Альфа за тест")["draft"]
        before = self._balance()

        stopped = self._say("стоп")

        self.assertIn("черновик", stopped["reply"])
        self.assertIsNone(stopped["draft"])
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)

    def test_search_falls_back_to_single_informative_word(self):
        reply = self._say("оплати альфа банк 100 за аренду")
        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")

    def test_previous_counterparty_is_reused_for_pronoun(self):
        self._say("реквизиты альфа")
        reply = self._say("переведи ему 100 за аренду")
        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")

    def test_why_without_payment_asks_for_number(self):
        reply = self._say("почему платёж не прошёл")
        self.assertTrue(reply["clarification"])
        self.assertIn("pay_", reply["reply"])

    def test_follow_up_supplies_amount_and_purpose(self):
        self.assertTrue(self._say("переведи ООО Альфа")["clarification"])
        self.assertIn("назначение", self._say("123,45 BYN")["reply"])
        draft = self._say("за аренду")["draft"]
        self.assertEqual(draft["amount"], "123.45")
        self.assertEqual(draft["purpose"], "аренду")

    def test_repeat_uses_history_and_waits_for_explicit_action(self):
        before = self._balance()
        answer = self._say("Повтори последний платёж ООО Альфа")
        self.assertIn("840.50", answer["reply"])
        self.assertTrue(answer["clarification"])
        draft = self._say("за аренду")["draft"]
        self.assertEqual(draft["amount"], "840.50")
        self.assertEqual(draft["recipient_name"], "ООО Альфа")
        self.assertIsNone(self._say("да")["draft"])
        self.assertEqual(Payment.objects.get(pk=draft["id"]).status, PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(self._balance(), before)

    def test_transaction_search_reports_missing_purpose(self):
        result = self._say("Найди последнюю операцию с ООО Альфа")
        self.assertIn("2026-11-12", result["reply"])
        self.assertIn("840.50", result["reply"])
        self.assertIn("отсутствует в данных", result["reply"])
        self.assertNotIn("1250.00", result["reply"])

    @override_settings(LLM_PROVIDER="ollama")
    def test_selected_operation_feeds_draft_confirmation_and_explanation(self):
        operation = BankTransaction.objects.create(
            client_id=CLIENT_20, date="2026-11-20", counterparty_name="ООО Альфа",
            amount="37.25", direction="OUT", purpose="Бумага",
        )
        with patch("agent.llm.plan", side_effect=llm.ModelUnavailable):
            found = self._say("Найди последнюю операцию с Альфой")
        for expected in ("2026-11-20", "37.25", "Бумага", "история исполненных операций"):
            self.assertIn(expected, found["reply"])
        BankTransaction.objects.create(
            client_id=CLIENT_20, date="2026-11-23", counterparty_name="ООО Альфа",
            amount="99.00", direction="OUT", purpose="Аренда",
        )
        before = self._balance()
        with patch("agent.llm.plan", side_effect=AssertionError("Selected operation should be resolved from session")):
            repeated = self._say("Повтори этот платёж")
        draft = repeated["draft"]
        self.assertEqual(repeated["steps"][0]["params"]["transaction_id"], operation.pk)
        self.assertEqual((draft["amount"], draft["purpose"]), ("37.25", "Бумага"))
        self.assertEqual(self._balance(), before)
        self._say("да")
        self.assertEqual(self._balance(), before)

        url = f"/api/v1/payments/{draft['id']}"
        with override_settings(PAYMENT_PASSWORD_HASH=make_password("test-payment-password")):
            confirmation = self.client.post(
                f"{url}/confirm", {"client_id": CLIENT_20, "confirmed": True, "payment_password": "test-payment-password"},
                content_type="application/json", headers={"Idempotency-Key": "repeat-from-history"},
            )
        self.assertEqual(confirmation.json()["status"], PaymentStatus.SUCCEEDED)
        self.assertNotEqual(self._balance(), before)
        with patch("agent.llm.plan", side_effect=AssertionError("Explanation should use stored steps")):
            explanation = self._say("Почему ты так решил?")
        self.assertIn("Проверяю выбранную исходящую операцию", explanation["reply"])
        self.assertIn("Текущие данные", explanation["reply"])
        self.assertIn(confirmation.json()["bank_reference"], explanation["reply"])

        trace_url = f"/api/v1/sessions/{self.session.pk}/trace"
        trace = self.client.get(trace_url, {"client_id": CLIENT_20}).json()["events"]
        self.assertEqual(trace[-1]["tool"], "get_payment_status")
        self.assertEqual(trace[-1]["payment_id"], draft["id"])
        self.assertTrue(any(event["tool"] == "prepare_payment" for event in trace))
        self.assertEqual(self.client.get(trace_url, {"client_id": 21}).status_code, 404)
        audit = self.client.get(f"{url}/audit", {"client_id": CLIENT_20}).json()["events"]
        self.assertIn("CONFIRMED_PROCESSING", [event["event"] for event in audit])
        self.client.delete(f"/api/v1/sessions/{self.session.pk}?client_id={CLIENT_20}")
        self.assertTrue(AgentToolEvent.objects.filter(payment_id=draft["id"], session__isnull=True).exists())

    def test_explicit_refusal_cancels_the_draft_without_a_debit(self):
        before = self._balance()
        draft = self._say("Подготовь платёж ООО Альфа на 25 BYN за аренду")["draft"]
        self.assertEqual(self._say("Нет")["draft"]["status"], PaymentStatus.CANCELLED)
        self.assertEqual(self._balance(), before)
        audit = self.client.get(f"/api/v1/payments/{draft['id']}/audit", {"client_id": CLIENT_20}).json()["events"]
        self.assertEqual(audit[-1]["event"], "PAYMENT_CANCELLED")
        self.assertIn("отмен", self._say("Почему ты так решил?")["reply"].lower())

    def test_empty_search_clears_previously_selected_operation(self):
        self._say("Найди последнюю операцию с ООО Альфа")
        empty = self._say("Найди последнюю операцию с ООО Неизвестный")
        self.assertIn("расширьте период", empty["reply"])
        repeated = self._say("Повтори этот платёж")
        self.assertIsNone(repeated["draft"])
        self.assertIn("Какой платёж", repeated["reply"])

    def test_forecast_explains_facts_and_assumptions(self):
        reply = self._say("Оцени остаток через 14 дней")
        self.assertIn("18391.30", reply["reply"])
        self.assertIn("Допущение", reply["reply"])
        self.assertIn("истори", self._say("Почему ты так решил?")["reply"])

    @override_settings(MOCK_BANK_READ_MODE="error")
    def test_service_error_offers_a_retry(self):
        reply = self._say("Покажи операции")
        self.assertEqual(reply["steps"][-1]["http_status"], 500)
        self.assertIn("Попробуйте ещё раз", reply["reply"])
        explanation = self._say("Почему ты так решил?")
        self.assertIn("Не удалось получить операции", explanation["reply"])
        failure = AgentToolEvent.objects.get(session=self.session, http_status=500)
        self.assertEqual(failure.error_code, "BANK_READ_UNAVAILABLE")

    def test_invalid_amount_cannot_generate_a_draft(self):
        for value in ("-10", "0", "0.001", "10000000000000000000000000000"):
            with self.subTest(value=value):
                reply = self._say(f"Подготовь платёж ООО Альфа на {value} BYN за аренду")
                self.assertIsNone(reply["draft"])
                self.assertIn("сумм", reply["reply"].lower())

    def test_transfer_question_explains_workflow_without_replacing_pending_draft(self):
        self._say("Подготовь перевод ООО Альфа")
        previous = ChatSession.objects.get(pk=self.session.pk).pending
        reply = self._say("Как перевести деньги?")
        self.assertIn("Новый платёж", reply["reply"])
        self.assertIn("Подтвердить", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(ChatSession.objects.get(pk=self.session.pk).pending, previous)

    def test_payment_howto_answers_with_guide_without_contact_lookup(self):
        reply = self._say("мне нужно произвести платеж, как это сделать")

        self.assertIn("Новый платёж", reply["reply"])
        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])
        self.assertIsNone(reply.get("contact_form"))
        self.assertIn("Подготовь перевод", reply["suggestions"])

    def test_transfer_to_ip_howto_answers_with_guide(self):
        reply = self._say("объясни мне как перевести на ип")

        self.assertIn("Новый платёж", reply["reply"])
        self.assertIn("ИП", reply["reply"])
        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    def test_howto_after_failed_contact_does_not_replay_old_error(self):
        failed = self._say("переведи 100 незнакомцу за товар")
        self.assertIn("Контакт не найден", failed["reply"])

        reply = self._say("объясни мне как перевести на ип")
        self.assertNotIn("Контакт не найден", reply["reply"])

        explanation = self._say("объясни")
        self.assertNotIn("Контакт не найден", explanation["reply"])
        self.assertIn("Новый платёж", explanation["reply"])

    def test_concrete_payment_command_is_not_treated_as_guide(self):
        reply = self._say("переведи 100 BYN ООО Альфа за канцтовары")

        self.assertIsNotNone(reply["draft"], reply["reply"])
        self.assertIn("подтверд", reply["reply"].lower())

    def test_colloquial_payment_command_creates_draft(self):
        from banking.services import create_demo_contact

        create_demo_contact(20, "Мама", "900000120", "BY00TEST00000000000000000120")
        before = Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance

        reply = self._say("ну раз такое дело, переведи маме 5000 бун")

        self.assertNotIn("вне моей роли", reply["reply"])
        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIn("5000", reply["reply"])
        self.assertIn("назначение", reply["reply"])
        self.assertIsNone(reply["draft"])

        draft_reply = self._say("за подарок")

        self.assertIsNotNone(draft_reply["draft"], draft_reply["reply"])
        self.assertEqual(draft_reply["draft"]["recipient_name"], "Мама")
        self.assertEqual(draft_reply["draft"]["amount"], "5000.00")
        self.assertEqual(draft_reply["draft"]["currency"], "BYN")
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=ALFA_ACCOUNT).balance, before)

    def test_banking_scheme_question_returns_scheme_answer(self):
        reply = self._say("как проходит платёж")

        self.assertIn("схеме", reply["reply"])
        self.assertIn("Подтвердить", reply["reply"])
        self.assertIsNone(reply["draft"])

    def test_paraphrased_payment_howto_uses_general_guide_route(self):
        reply = self._say("подскажите, как мне сделать платёж?")

        self.assertIn("Новый платёж", reply["reply"])
        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    def test_paraphrased_scheme_question_returns_scheme_answer(self):
        reply = self._say("объясни, из каких этапов состоит перевод")

        self.assertIn("схеме", reply["reply"])
        self.assertIsNone(reply["draft"])

    def test_planner_guide_describes_reference_intents(self):
        guide = knowledge.planner_guide()
        for intent in ("TRANSFER_GUIDE", "BANK_FAQ", "UNP", "BIC", "SAFETY", "BANKING_GUIDE"):
            with self.subTest(intent=intent):
                self.assertIn(intent, guide)

    @override_settings(LLM_PROVIDER="ollama")
    def test_planner_accepts_guide_intent(self):
        model_plan = dict.fromkeys(llm.SCHEMA["required"])
        model_plan.update(intent="TRANSFER_GUIDE", uses_previous_counterparty=False)
        with patch("agent.llm._chat", return_value=json.dumps(model_plan)):
            plan = llm.plan("объясни порядок перевода", {}, "")
        self.assertEqual(plan["intent"], "TRANSFER_GUIDE")

    @override_settings(LLM_PROVIDER="llama.cpp")
    def test_general_question_stays_out_of_scope_without_replacing_payment_context(self):
        self._say("Подготовь перевод ООО Альфа")
        previous = ChatSession.objects.get(pk=self.session.pk).pending
        with patch("agent.llm.plan") as model:
            for question in ("Почему небо синее?", "Какая погода?", "Расскажи анекдот про банк", "Расскажи историю космоса"):
                self.assertIn("вне моей роли", self._say(question)["reply"])
            model.assert_not_called()
        self.assertEqual(ChatSession.objects.get(pk=self.session.pk).pending, previous)

    @override_settings(LLM_PROVIDER="llama.cpp")
    def test_translation_question_does_not_trigger_transfer_guide(self):
        with patch("agent.llm.plan") as model:
            reply = self._say("Как перевести слово money?")
        model.assert_not_called()
        self.assertIn("вне моей роли", reply["reply"])
        self.assertIsNone(reply["draft"])

    @override_settings(LLM_PROVIDER="ollama")
    def test_model_answers_general_finance_question_freely(self):
        answer = (
            "Инфляция — это устойчивый рост общего уровня цен. "
            "Это общая информация, а не индивидуальная консультация."
        )
        with (
            patch("agent.llm.plan", return_value={"intent": "FINANCE_QA"}),
            patch("agent.llm.answer", return_value=answer) as responder,
        ):
            reply = self._say("что такое инфляция")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertEqual(reply["reply"], answer)
        responder.assert_called_once()

    @override_settings(LLM_PROVIDER="ollama")
    def test_unknown_finance_question_gets_free_form_answer(self):
        answer = (
            "Я виртуальный помощник: помогаю с банковскими и финансовыми задачами "
            "и не работаю в конкретном отделении."
        )
        with (
            patch("agent.llm.plan", return_value={"intent": "UNKNOWN"}),
            patch("agent.llm.answer", return_value=answer) as responder,
        ):
            reply = self._say("на какой банк ты работаешь")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertEqual(reply["reply"], answer)
        self.assertNotIn("Уточните", reply["reply"])
        responder.assert_called_once()

    @override_settings(LLM_PROVIDER="ollama")
    def test_wrong_out_of_scope_plan_for_bank_question_is_overridden(self):
        answer = "Я виртуальный помощник и помогаю с банковскими задачами."
        with (
            patch("agent.llm.plan", return_value={"intent": "OUT_OF_SCOPE"}),
            patch("agent.llm.answer", return_value=answer) as responder,
        ):
            reply = self._say("на какой банк ты работаешь")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertEqual(reply["reply"], answer)
        responder.assert_called_once()

    @override_settings(LLM_PROVIDER="ollama")
    def test_question_about_stuck_transfer_does_not_start_payment(self):
        answer = (
            "Если перевод не проходит, проверьте его статус в разделе платежей "
            "и при необходимости создайте новый черновик."
        )
        with (
            patch("agent.llm.plan", return_value={"intent": "PREPARE_PAYMENT"}),
            patch("agent.llm.answer", return_value=answer) as responder,
        ):
            reply = self._say("что делать если перевод завис")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertEqual(reply["reply"], answer)
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])
        self.assertNotIn("Контакт не найден", reply["reply"])
        responder.assert_called_once()

    @override_settings(LLM_PROVIDER="ollama")
    def test_refusal_to_transfer_creates_no_draft(self):
        with patch("agent.llm.plan", side_effect=AssertionError("refusal is not a payment command")):
            reply = self._say("я не хочу ничего переводить")

        self.assertIn("ничего не перевожу", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    @override_settings(LLM_PROVIDER="ollama")
    def test_transfer_topic_question_is_answered_without_contact_lookup(self):
        with patch("agent.llm.plan", return_value={"intent": "TRANSFER_GUIDE"}) as model:
            reply = self._say("что ты знаешь о переводах")

        model.assert_called_once()
        self.assertIn("Новый платёж", reply["reply"])
        self.assertNotIn("Контакт не найден", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    @override_settings(LLM_PROVIDER="ollama")
    def test_clear_payment_command_still_creates_draft(self):
        with patch("agent.llm.plan", side_effect=AssertionError("explicit command is handled locally")):
            reply = self._say("переведи 100 BYN ООО Альфа за канцтовары")

        self.assertIsNotNone(reply["draft"])
        self.assertEqual(reply["draft"]["amount"], "100.00")
        self.assertEqual(reply["draft"]["recipient_name"], "ООО Альфа")
        self.assertEqual(reply["draft"]["status"], PaymentStatus.AWAITING_CONFIRMATION)

    @override_settings(LLM_PROVIDER="ollama")
    def test_leading_question_word_with_command_still_creates_draft(self):
        with patch("agent.llm.plan", return_value={"intent": "PREPARE_PAYMENT"}):
            reply = self._say("что ж, переведи 42 BYN ООО Альфа за бумагу")

        self.assertIsNotNone(reply["draft"])
        self.assertEqual(reply["draft"]["amount"], "42.00")

    @override_settings(LLM_PROVIDER="ollama")
    def test_how_to_question_with_amount_does_not_create_draft(self):
        with patch("agent.llm.plan", side_effect=AssertionError("guide is answered locally")):
            reply = self._say("как перевести 500 маме")

        self.assertIn("Новый платёж", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    @override_settings(LLM_PROVIDER="none")
    def test_demo_mode_answers_transfer_question_without_lookup(self):
        for text in ("что делать если перевод завис", "что ты знаешь о переводах"):
            with self.subTest(text=text):
                reply = self._say(text)
                self.assertIn("Новый платёж", reply["reply"])
                self.assertNotIn("Контакт не найден", reply["reply"])
                self.assertIsNone(reply["draft"])
                self.assertEqual(reply["steps"], [])

    @override_settings(LLM_PROVIDER="none")
    def test_demo_mode_refusal_is_acknowledged(self):
        reply = self._say("я не хочу ничего переводить")

        self.assertIn("ничего не перевожу", reply["reply"])
        self.assertIsNone(reply["draft"])
        self.assertEqual(reply["steps"], [])

    @override_settings(LLM_PROVIDER="ollama")
    def test_transfer_guide_is_not_rewritten_by_narration(self):
        with patch("agent.narration.narrate") as narrate:
            reply = self._say("как перевести на ип")

        narrate.assert_not_called()
        self.assertEqual(reply["reply"], knowledge.answer("TRANSFER_GUIDE"))
        self.assertIn("ИП", reply["reply"])
        self.assertNotIn("маме", reply["reply"])

    @override_settings(LLM_PROVIDER="ollama")
    def test_model_decline_is_used_for_out_of_scope_question(self):
        answer = "Это вопрос вне моей роли: я помогаю только с банковскими и финансовыми задачами."
        with (
            patch("agent.llm.plan", side_effect=AssertionError("out-of-scope is routed without planning")),
            patch("agent.llm.answer", return_value=answer),
        ):
            reply = self._say("почему небо синее")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["intent"], "OUT_OF_SCOPE")
        self.assertEqual(reply["reply"], answer)

    @override_settings(LLM_PROVIDER="ollama")
    def test_unrelated_small_talk_reply_falls_back_to_local(self):
        with (
            patch("agent.llm.plan", side_effect=AssertionError("small talk is routed without planning")),
            patch("agent.llm.answer", return_value="Какой у вас вопрос? Отдыхаете?") as responder,
        ):
            reply = self._say("как дела")

        self.assertEqual(reply["mode"], "llm-fallback")
        self.assertEqual(reply["intent"], "CHAT")
        self.assertNotIn("Отдыхаете", reply["reply"])
        self.assertEqual(responder.call_count, 3)

    @override_settings(LLM_PROVIDER="ollama")
    def test_model_with_invented_result_is_not_shown(self):
        with (
            patch("agent.llm.plan", return_value={"intent": "FINANCE_QA"}),
            patch(
                "agent.llm.answer",
                return_value="Я уже перевёл 500 BYN на ваш счёт, деньги зачислены.",
            ) as responder,
        ):
            reply = self._say("что такое кредит")

        self.assertEqual(reply["mode"], "llm-fallback")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertNotIn("перевёл", reply["reply"])
        self.assertEqual(responder.call_count, 3)

    @override_settings(LLM_PROVIDER="ollama")
    def test_finance_answer_with_invented_term_is_rejected(self):
        with (
            patch("agent.llm.plan", return_value={"intent": "FINANCE_QA"}),
            patch(
                "agent.llm.answer",
                return_value="Кредит обычно выдают на срок до 10 лет под фиксированную ставку.",
            ) as responder,
        ):
            reply = self._say("что такое кредит")

        self.assertEqual(reply["mode"], "llm-fallback")
        self.assertEqual(reply["intent"], "FINANCE_QA")
        self.assertNotIn("10 лет", reply["reply"])
        self.assertEqual(responder.call_count, 3)

    @override_settings(LLM_PROVIDER="ollama")
    def test_finance_answer_with_illustrative_number_is_accepted(self):
        answer = (
            "Инфляция — это рост общего уровня цен. Например, товар за 100 рублей "
            "со временем может подорожать."
        )
        with (
            patch("agent.llm.plan", return_value={"intent": "FINANCE_QA"}),
            patch("agent.llm.answer", return_value=answer) as responder,
        ):
            reply = self._say("что такое инфляция")

        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["reply"], answer)
        responder.assert_called_once()

    def test_banking_questions_are_answered_instead_of_out_of_scope(self):
        rent = self._say("Сколько я заплатил за аренду?")
        self.assertNotIn("вне моей роли", rent["reply"])
        self.assertEqual(rent["steps"][0]["tool"], "get_transactions")
        self.assertNotIn("Поступления", rent["reply"])

        summary = self._say("Сколько я потратил за месяц?")
        self.assertNotIn("вне моей роли", summary["reply"])
        self.assertIn("Поступления", summary["reply"])

        history = self._say("Что за операция 17 ноября?")
        self.assertNotIn("вне моей роли", history["reply"])
        self.assertEqual(history["steps"][0]["tool"], "get_transactions")

        spending = self._say("Почему списали деньги?")
        self.assertNotIn("вне моей роли", spending["reply"])
        self.assertNotIn("Сначала задайте банковский вопрос", spending["reply"])
        self.assertEqual(spending["steps"][0]["tool"], "get_transactions")

    def test_limit_and_fee_questions_use_demo_settings(self):
        limit = self._say("Какой у меня лимит на перевод?")
        self.assertIn("10000.00 BYN", limit["reply"])
        self.assertIsNone(limit["draft"])

        fee = self._say("Есть ли комиссия за перевод?")
        self.assertIn("комиссия", fee["reply"].lower())
        self.assertIn("не начисляется", fee["reply"])
        self.assertIsNone(fee["draft"])

    def test_broad_financial_topics_are_not_treated_as_counterparties(self):
        for text, topic in (
            ("Как оплатить налоги?", "налоги"),
            ("Дай мне кредит 10000 рублей", "кредиты"),
        ):
            with self.subTest(text=text):
                reply = self._say(text)
                self.assertTrue(reply["clarification"], reply["reply"])
                self.assertIn("Уточните", reply["reply"])
                self.assertIn(topic, reply["reply"])
                self.assertIsNone(reply["draft"])
                self.assertIsNone(reply.get("contact_form"))
                self.assertEqual(reply["steps"], [])

    def test_ambiguous_banking_question_gets_a_leading_prompt(self):
        reply = self._say("расскажи про налоги")
        self.assertTrue(reply["clarification"])
        self.assertIn("Уточните", reply["reply"])
        self.assertTrue(reply["suggestions"])
        self.assertIsNone(reply["draft"])

        payment = self._say("Что с платежом?")
        self.assertTrue(payment["clarification"])
        self.assertIn("pay_", payment["reply"])
        self.assertIsNone(payment["draft"])

    def test_unknown_banking_topic_after_payment_keeps_its_context(self):
        self.session.last_payment_id = "pay_" + "0" * 16
        self.session.save(update_fields=["last_payment_id"])
        reply = self._say("расскажи про налоги")
        self.assertTrue(reply["clarification"])
        self.assertIn("налоги", reply["reply"])
        self.assertIsNone(reply["draft"])

    def test_short_follow_up_question_during_payment_is_not_rejected(self):
        self._say("Подготовь перевод ООО Альфа")
        reply = self._say("а сколько?")
        self.assertNotIn("вне моей роли", reply["reply"])
        self.assertIn("сумму", reply["reply"].lower())

    def test_safety_reference_questions_are_answered(self):
        self.assertIn("демонстрационный", self._say("Это безопасно?")["reply"].lower())
        self.assertIn("демонстрационный", self._say("Это небезопасно?")["reply"].lower())
        self.assertIn("УНП", self._say("Что такое УНП?")["reply"])
        self.assertIn("БИК", self._say("Что такое БИК?")["reply"])

    @override_settings(LLM_PROVIDER="llama.cpp")
    def test_summary_and_period_follow_up_work_while_model_is_offline(self):
        with patch("agent.llm.plan", side_effect=llm.ModelUnavailable):
            self.assertIn("Поступления", self._say("Покажи сводку за год")["reply"])
            self.assertIn("Поступления", self._say("А за месяц?")["reply"])

    @override_settings(LLM_PROVIDER="ollama")
    def test_model_plan_runs_real_services_through_chat_api(self):
        model_plan = dict.fromkeys(llm.SCHEMA["required"])
        model_plan.update(intent="PREPARE_PAYMENT", counterparty_query="Альфа",
                          amount="25", purpose="канцтовары", uses_previous_counterparty=False)
        response = {"message": {"content": json.dumps(model_plan)}}
        with patch("agent.llm.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
            reply = self.client.post("/api/v1/chat", {
                "client_id": CLIENT_20, "message": "Альфе двадцать пять на канцтовары",
            }, content_type="application/json").json()["reply"]
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        payload = json.loads(request.data)
        self.assertIn("format", payload)
        self.assertIn("get_counterparties / GET /api/v1/counterparties", payload["messages"][0]["content"])
        self.assertEqual(reply["mode"], "local-llm")
        self.assertEqual(reply["draft"]["amount"], "25.00")
        self.assertEqual(reply["draft"]["status"], PaymentStatus.AWAITING_CONFIRMATION)

    @override_settings(LLM_PROVIDER="ollama")
    def test_model_cannot_add_a_tool_and_falls_back(self):
        response = {"message": {"content": json.dumps({"intent": "confirm_payment"})}}
        with patch("agent.llm.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
            reply = self._say("Покажи баланс по моим счетам")
        self.assertEqual(reply["mode"], "llm-fallback")
        self.assertEqual(reply["steps"][0]["tool"], "get_accounts")
        self.assertFalse(Payment.objects.exists())

    def test_both_contact_questions_use_live_profile_directory(self):
        from banking.services import create_demo_contact

        contact = create_demo_contact(20, "Мама", "900000120", "BY00TEST00000000000000000120")
        create_demo_contact(21, "Другой профиль", "900000121", "BY00TEST00000000000000000121")
        first = self._say("Кому я могу отправить деньги?")
        second = self._say("Список моих контактов")
        self.assertEqual(first["reply"], second["reply"])
        self.assertIn("• Мама", first["reply"])
        self.assertNotIn("Другой профиль", first["reply"])
        self.assertEqual(first["steps"][0]["tool"], "get_counterparties")
        self.assertIn(f"Подготовь перевод на {contact.pk}", first["suggestions"])
        self.assertNotIn("вне моей роли", self._say("Как дела?")["reply"])

    @override_settings(LLM_PROVIDER="llama.cpp")
    def test_transfer_to_mom_searches_before_requesting_amount_and_resumes_after_add(self):
        before = self._balance()
        with patch("agent.llm.plan") as model:
            missing = self._say("Переведи деньги маме")
            self.assertEqual(missing["contact_form"], {"name": "Мама"})
            self.assertEqual(missing["steps"][0]["params"]["query"], "Мама")
            self.assertIsNone(missing["draft"])
            self._say("Добавить контакт Мама; УНП 900000120; IBAN BY00TEST00000000000000000120")
            self.assertIn("сохранён", self._say("Сохранить контакт")["reply"])
            resumed = self._say("Продолжить перевод")
            self.assertIn("Получатель — Мама", resumed["reply"])
            self.assertIn("сумму", resumed["reply"])
            self.assertIn("назначение", self._say("30 BYN")["reply"])
            draft = self._say("за продукты")["draft"]
            self.assertEqual(draft["recipient_name"], "Мама")
            self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)
            self.assertEqual(self._balance(), before)
            found = self._say("Переведи деньги маме")
            self.assertIn("Получатель — Мама", found["reply"])
            self.assertNotIn("contact_form", found)
            model.assert_not_called()

    def test_prepare_respects_explicit_source_account(self):
        reply = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу с счёта 0020")
        draft = reply["draft"]
        self.assertTrue(draft["account_iban"].endswith("0020"))
        self.assertEqual(draft["amount"], "20.00")
        self.assertEqual(draft["purpose"], "бумагу")
        self.assertEqual(draft["status"], PaymentStatus.AWAITING_CONFIRMATION)

    def test_chat_edits_draft_source_account_without_debit(self):
        from payments import services as payment_services

        first = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")["draft"]
        self.assertTrue(first["account_iban"].endswith("0010"))
        before = Account.objects.get(client_id=CLIENT_20, iban=first["account_iban"]).balance

        reply = self._say("измени счёт списания на 0020 и сумму на 30")

        edited = reply["draft"]
        self.assertTrue(edited["account_iban"].endswith("0020"))
        self.assertEqual(edited["amount"], "30.00")
        self.assertEqual(edited["status"], PaymentStatus.AWAITING_CONFIRMATION)
        self.assertEqual(Account.objects.get(client_id=CLIENT_20, iban=first["account_iban"]).balance, before)
        self.assertEqual(payment_services.get_payment(first["id"], CLIENT_20)["amount"], "30.00")

    def test_invalid_draft_edit_returns_previous_card_and_keeps_data(self):
        draft = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")["draft"]
        reply = self._say("измени сумму черновика на 999999")
        self.assertIn("Черновик не изменён", reply["reply"])
        self.assertEqual(reply["draft"]["amount"], "20.00")
        self.assertEqual(Payment.objects.get(pk=draft["id"]).amount, 20)

    def test_edit_after_confirmation_is_explained_without_new_draft(self):
        from payments import services as payment_services

        draft = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")["draft"]
        payment_services.confirm_payment(draft["id"], CLIENT_20, "key-agent-edit", confirmed=True)
        reply = self._say("измени сумму черновика на 100")
        self.assertIn("изменить нельзя", reply["reply"])
        self.assertIsNone(reply["draft"])

    def test_list_payments_returns_latest_draft_card(self):
        draft = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")["draft"]
        reply = self._say("покажи мои платежи")
        self.assertIn(draft["id"], reply["reply"])
        self.assertIn("Ожидает подтверждения", reply["reply"])
        self.assertEqual(reply["draft"]["id"], draft["id"])

    def test_contact_delete_is_proposed_and_requires_separate_button(self):
        from banking.services import search_counterparties

        reply = self._say("удали контакт ООО Альфа")
        self.assertEqual(reply["contact_delete"]["id"], "CP-001")
        self.assertIn("Удалить контакт", reply["contact_delete"]["confirm_label"])
        self.assertTrue(any(
            link["id"] == "CP-001" for link in search_counterparties(CLIENT_20, "", linked_only=True)
        ))

        session_id = self.session.pk
        refused = self.client.post("/api/v1/chat/contact/delete", {
            "client_id": CLIENT_20, "session_id": session_id, "contact_id": "CP-001", "confirmed": False,
        }, content_type="application/json")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"]["code"], "CONFIRMATION_REQUIRED")

        deleted = self.client.post("/api/v1/chat/contact/delete", {
            "client_id": CLIENT_20, "session_id": session_id, "contact_id": "CP-001", "confirmed": True,
        }, content_type="application/json")
        self.assertEqual(deleted.status_code, 200)
        self.assertIn("убран", deleted.json()["reply"]["reply"])
        self.assertNotIn("CP-001", {
            link["id"] for link in search_counterparties(CLIENT_20, "", linked_only=True)
        })

    def test_delete_contact_endpoint_blocks_active_draft_and_disabled_permission(self):
        draft = self._say("Подготовь перевод 20 BYN на ООО Альфа за бумагу")["draft"]
        active = self.client.post("/api/v1/chat/contact/delete", {
            "client_id": CLIENT_20, "session_id": self.session.pk, "contact_id": "CP-001", "confirmed": True,
        }, content_type="application/json")
        self.assertEqual(active.status_code, 409)
        self.assertEqual(active.json()["error"]["code"], "CONTACT_HAS_ACTIVE_PAYMENT")
        self.assertTrue(Payment.objects.filter(pk=draft["id"]).exists())

        disabled = self.client.post("/api/v1/chat/contact/delete", {
            "client_id": CLIENT_20, "session_id": self.session.pk, "contact_id": "CP-001",
            "confirmed": True, "permissions": {"contacts_delete": False},
        }, content_type="application/json")
        self.assertEqual(disabled.status_code, 403)
        self.assertEqual(disabled.json()["error"]["code"], "CAPABILITY_DISABLED")

    def test_disabled_capabilities_are_explained_without_actions(self):
        orchestrator.save_permissions(self.session, {
            "contacts_create": False, "contacts_delete": False, "draft_edit": False,
        })
        self.assertIn("отключена", self._say("Добавить контакт Мама")["reply"])
        self.assertIn("отключена", self._say("удали контакт ООО Альфа")["reply"])
        self.assertIn("отключена", self._say("измени сумму черновика на 100")["reply"])
        self.assertFalse(Payment.objects.exists())

    def test_permissions_are_validated_and_status_reports_capabilities(self):
        invalid = self.client.post("/api/v1/chat", {
            "client_id": CLIENT_20, "message": "Покажи баланс", "permissions": {"draft_edit": "yes"},
        }, content_type="application/json")
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json()["error"]["code"], "INVALID_ARGUMENT")

        status = self.client.get(f"/api/v1/chat/status?client_id={CLIENT_20}&session_id={self.session.pk}")
        self.assertEqual(status.status_code, 200)
        body = status.json()
        self.assertEqual(body["mode"], "demo-rules")
        self.assertTrue(body["confirmation_required"])
        self.assertEqual(body["currency"], "BYN")
        self.assertEqual(body["payment_limit"], "10000.00")
        self.assertEqual({item["key"] for item in body["capabilities"]}, {
            "contacts_create", "contacts_delete", "draft_edit",
        })

        saved = self.client.post("/api/v1/chat", {
            "client_id": CLIENT_20, "message": "Покажи баланс", "permissions": {"draft_edit": False},
        }, content_type="application/json")
        self.assertEqual(saved.status_code, 200)
        session = saved.json()["session"]
        status = self.client.get(f"/api/v1/chat/status?client_id={CLIENT_20}&session_id={session['session_id']}")
        self.assertFalse(status.json()["permissions"]["draft_edit"])
        self.assertTrue(status.json()["permissions"]["contacts_create"])
