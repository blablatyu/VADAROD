import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from agent import llm, narration

DRAFT_TEMPLATE = (
    "Черновик перевода на 42,00 BYN получателю ООО Альфа готов. "
    "Подтвердите платёж кнопкой в карточке."
)
DRAFT_RESULT = {
    "reply": DRAFT_TEMPLATE,
    "draft": {
        "id": "pay_0123456789abcdef",
        "status": "AWAITING_CONFIRMATION",
        "recipient_name": "ООО Альфа",
        "amount": "42.00",
        "currency": "BYN",
    },
}
LIVE_DRAFT_TEXT = (
    "Подготовил черновик на 42,00 BYN для ООО Альфа. "
    "Проверьте детали и подтвердите платёж в карточке."
)
SUCCEEDED_RESULT = {
    "reply": "Платёж исполнен.",
    "steps": [{
        "tool": "execute_payment",
        "status": "ok",
        "result": {"payment": {"status": "SUCCEEDED", "amount": "42.00"}},
    }],
}


def session(turns=None):
    return SimpleNamespace(memory={"turns": turns or []})


class GroundedTests(SimpleTestCase):
    def test_accepts_text_taken_from_facts(self):
        self.assertTrue(narration.grounded(LIVE_DRAFT_TEXT, DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_accepts_different_number_formatting(self):
        result = {"reply": "Итого 1234,5 BYN.", "insights": []}
        text = "Общая сумма по счёту составляет 1 234,50 BYN."
        self.assertTrue(narration.grounded(text, result, result["reply"]))

    def test_rejects_invented_amount(self):
        text = "Подготовил черновик на 999,00 BYN для ООО Альфа. Подтвердите платёж."
        self.assertFalse(narration.grounded(text, DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_rejects_invented_iban(self):
        text = (
            "Черновик на 42,00 BYN готов, счёт BY99BPSB30121962750139330010. "
            "Подтвердите платёж."
        )
        self.assertFalse(narration.grounded(text, DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_rejects_success_claim_without_succeeded_status(self):
        text = "Платёж на 42,00 BYN исполнен, деньги списаны. Подтвердите платёж."
        self.assertFalse(narration.grounded(text, DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_requires_confirmation_word_for_awaiting_draft(self):
        text = "Черновик на 42,00 BYN для ООО Альфа готов к работе."
        self.assertFalse(narration.grounded(text, DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_rejects_code_and_urls(self):
        self.assertFalse(narration.grounded(
            "Черновик на 42,00 BYN готов. Подробности: https://example.com", DRAFT_RESULT, DRAFT_TEMPLATE,
        ))
        self.assertFalse(narration.grounded(
            "Черновик на 42,00 BYN готов. Код: `pay`", DRAFT_RESULT, DRAFT_TEMPLATE,
        ))

    def test_rejects_too_short_text(self):
        self.assertFalse(narration.grounded("Готово.", DRAFT_RESULT, DRAFT_TEMPLATE))

    def test_allows_success_text_with_succeeded_status(self):
        text = "Платёж на 42,00 BYN успешно исполнен."
        self.assertTrue(narration.grounded(text, SUCCEEDED_RESULT, SUCCEEDED_RESULT["reply"]))

    def test_rejects_negated_success_even_with_succeeded_status(self):
        text = "Перевод не был исполнен, проверьте детали операции."
        self.assertFalse(narration.grounded(text, SUCCEEDED_RESULT, SUCCEEDED_RESULT["reply"]))

    def test_build_facts_excludes_client_id(self):
        result = {
            "steps": [{
                "tool": "get_accounts",
                "title": "Счета",
                "status": "ok",
                "result": {
                    "accounts": [{"iban": "BY02BPSB30121962750139330010", "client_id": 20}],
                },
            }],
        }
        facts = narration.build_facts(result)
        serialized = json.dumps(facts, ensure_ascii=False)
        self.assertIn("BY02BPSB30121962750139330010", serialized)
        self.assertNotIn("client_id", serialized)


class ConversationGroundedTests(SimpleTestCase):
    def test_accepts_plain_russian_answer(self):
        text = "Это вопрос вне моей роли: я помогаю только с банковскими и финансовыми задачами."
        self.assertTrue(narration.conversation_grounded(text, "OUT_OF_SCOPE"))

    def test_rejects_foreign_script(self):
        self.assertFalse(narration.conversation_grounded("Это вопрос вне моей роли 天空.", "OUT_OF_SCOPE"))

    def test_rejects_mixed_cyrillic_and_latin_word(self):
        self.assertFalse(narration.conversation_grounded("Вопрос оdefinition любви вне моей роли.", "OUT_OF_SCOPE"))

    def test_rejects_english_insertions(self):
        self.assertFalse(narration.conversation_grounded("Кредит выдают под проценты с графиком repayment.", "FINANCE_QA"))

    def test_allows_known_banking_acronyms(self):
        text = "Данные в BYN, для перевода нужны IBAN и УНП."
        self.assertTrue(narration.conversation_grounded(text, "FINANCE_QA"))

    def test_rejects_invented_action_and_money(self):
        text = "Я уже перевёл 500 BYN на ваш счёт, деньги зачислены."
        self.assertFalse(narration.conversation_grounded(text, "FINANCE_QA"))

    def test_rejects_invented_requisites(self):
        text = "Перевод готов, счёт BY99BPSB30121962750139330010."
        self.assertFalse(narration.conversation_grounded(text, "FINANCE_QA"))

    def test_allows_illustrative_money_in_finance_answer(self):
        text = (
            "Инфляция — это рост общего уровня цен. Если товар стоил 100 рублей, "
            "со временем он может подорожать."
        )
        self.assertTrue(narration.conversation_grounded(text, "FINANCE_QA"))

    def test_rejects_money_in_small_talk(self):
        self.assertFalse(narration.conversation_grounded("Рад помочь, вот 100 рублей.", "CHAT"))

    def test_rejects_invented_client_balance(self):
        self.assertFalse(narration.conversation_grounded("У вас 500 BYN на счету.", "FINANCE_QA"))


@override_settings(LLM_PROVIDER="ollama", LLM_NARRATION=True)
class NarrateTests(SimpleTestCase):
    def _narrate(self, content, result=None):
        result = result or dict(DRAFT_RESULT)
        with patch("agent.llm.respond", return_value=content):
            narration.narrate(session(), "подготовь перевод", result)
        return result

    def test_adds_narration_without_touching_actions(self):
        result = self._narrate(LIVE_DRAFT_TEXT)
        self.assertEqual(result["reply_narration"], LIVE_DRAFT_TEXT)
        self.assertEqual(result["reply"], DRAFT_TEMPLATE)
        self.assertEqual(result["draft"], DRAFT_RESULT["draft"])
        self.assertNotIn("reply_details", result)

    def test_skips_errors_and_cards_that_require_confirmation(self):
        for marker in ("error", "contact_form", "contact_delete", "clarification"):
            result = dict(DRAFT_RESULT)
            result[marker] = {"x": 1} if marker != "error" else "LIMIT_EXCEEDED"
            with patch("agent.llm.respond") as respond:
                narration.narrate(session(), "текст", result)
            respond.assert_not_called()
            self.assertNotIn("reply_narration", result)

    @override_settings(LLM_NARRATION=False)
    def test_skips_when_narration_disabled(self):
        with patch("agent.llm.respond") as respond:
            narration.narrate(session(), "текст", dict(DRAFT_RESULT))
        respond.assert_not_called()

    @override_settings(LLM_PROVIDER="none")
    def test_skips_when_provider_is_rules(self):
        with patch("agent.llm.respond") as respond:
            narration.narrate(session(), "текст", dict(DRAFT_RESULT))
        respond.assert_not_called()

    def test_falls_back_when_model_unavailable(self):
        result = dict(DRAFT_RESULT)
        with patch("agent.llm.respond", side_effect=llm.ModelUnavailable("offline")):
            narration.narrate(session(), "текст", result)
        self.assertNotIn("reply_narration", result)

    def test_falls_back_when_text_is_not_grounded(self):
        result = self._narrate(
            "Подготовил черновик на 999,00 BYN. Подтвердите платёж в карточке.",
        )
        self.assertNotIn("reply_narration", result)

    def test_adds_details_for_transaction_list(self):
        template = "Последние операции: 25,00 BYN — ООО Альфа."
        result = {
            "reply": template,
            "steps": [{
                "tool": "get_transactions",
                "status": "ok",
                "result": {"transactions": [{"amount": "25.00", "counterparty": "ООО Альфа"}]},
            }],
        }
        result = self._narrate("Вот последняя операция на 25,00 BYN от ООО Альфа.", result)
        self.assertIn("reply_narration", result)
        self.assertEqual(result["reply_details"], template)

    def test_no_details_for_balance_cards(self):
        result = {
            "reply": "На счетах 24 950,00 BYN.",
            "steps": [{
                "tool": "get_accounts",
                "status": "ok",
                "result": {"accounts": [{"balance": "24950.00"}]},
            }],
            "insights": [{"kind": "balances", "total": "24950.00", "currency": "BYN"}],
        }
        result = self._narrate("На ваших счетах в сумме 24 950,00 BYN.", result)
        self.assertIn("reply_narration", result)
        self.assertNotIn("reply_details", result)
