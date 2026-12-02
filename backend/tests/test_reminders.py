from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings

from agent.models import ChatSession, Reminder, ReminderSms
from agent.orchestrator import process_message
from agent.reminders import deliver_due_sms
from banking.seed import load_seed
from payments.models import Payment


@override_settings(REMINDER_SMS_URL="")
class ReminderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load_seed()
        cls.session = ChatSession.objects.create(client_id=20)

    def setUp(self):
        self.start = datetime(2026, 12, 3, 10, tzinfo=ZoneInfo("Europe/Minsk"))
        clock = patch("django.utils.timezone.now", return_value=self.start)
        clock.start()
        self.addCleanup(clock.stop)

    def say(self, text):
        self.session.refresh_from_db()
        return process_message(self.session, text)

    def test_missing_date_is_clarified_before_returning_structured_reminder(self):
        reply = self.say("Напомни подготовить отчёт за 3 дня и 2 часа")
        self.assertIn("На какую дату", reply["reply"])
        self.assertNotIn("reminder", reply)
        reply = self.say("Через неделю")
        self.assertEqual(reply["reminder"], {
            "title": "подготовить отчёт", "category": "task", "date": "2026-12-10", "time": "10:00",
            "recurrence": {"type": "once"}, "sms_notifications": ["3d", "2h"],
        })
        self.say("Сохранить напоминание")
        self.assertEqual(Reminder.objects.get().category, "task")

    def test_preview_persists_on_confirmation_and_delivers_each_offset_once(self):
        reply = self.say("Мне нужно ежемесячно оплачивать рассрочку 11 числа. Напоминай мне об оплате каждые 4 месяца за неделю, день, 2 часа и 15 минут.")
        self.assertIn("Сохранить напоминание", reply["suggestions"])
        self.assertEqual(reply["reminder"]["recurrence"], {"type": "custom_months", "interval": 4, "day_of_month": 11})
        self.assertFalse(Reminder.objects.exists())
        self.say("Сохранить напоминание")
        self.say("Сохранить напоминание")
        item = Reminder.objects.get()
        self.assertEqual(item.interval_months, 4)
        self.assertEqual(item.lead_minutes, [10080, 4320, 1440, 120, 15])
        due = item.next_due
        for minutes in item.lead_minutes:
            now = due - timedelta(minutes=minutes)
            self.assertEqual(deliver_due_sms(now), (1, 0))
            self.assertEqual(deliver_due_sms(now), (0, 0))
        deliver_due_sms(due)
        item.refresh_from_db()
        self.assertEqual((item.next_due.month, item.next_due.day), (4, 11))
        self.assertEqual(ReminderSms.objects.filter(simulated=True).count(), 5)
        self.assertIn("имитация", self.say("Журнал СМС")["reply"])
        self.assertFalse(Payment.objects.exists())

    def test_daily_schedule_sends_three_days_before_future_occurrence_and_can_cancel(self):
        self.say('Напомни "Посещение выставки" 10.12.2026 в 10:00 ежедневно')
        self.say("Сохранить напоминание")
        item = Reminder.objects.get()
        now = item.next_due - timedelta(days=2)
        self.assertEqual(deliver_due_sms(now), (2, 0))
        self.assertTrue(ReminderSms.objects.filter(due=now + timedelta(days=3)).exists())
        other = ChatSession.objects.create(client_id=21)
        self.assertIn("не найдено", process_message(other, f"Отмени напоминание {item.pk}")["reply"])
        self.say(f"Отмени напоминание №{item.pk}")
        self.assertEqual(deliver_due_sms(now + timedelta(days=1)), (0, 0))

    @override_settings(REMINDER_SMS_URL="https://sms.example.invalid/send", REMINDER_SMS_TOKEN="test-token",
                       REMINDER_SMS_RECIPIENTS="20=+375000000001")
    def test_gateway_failure_reuses_same_delivery_key(self):
        self.say('Напомни "Оплатить счёт" 10.12.2026')
        self.say("Сохранить напоминание")
        now = Reminder.objects.get().next_due - timedelta(days=3)
        with patch("agent.reminders.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = OSError("timeout")
            self.assertEqual(deliver_due_sms(now), (0, 1))
            first = send.call_args.args[0]
            send.side_effect = None
            send.return_value.__enter__.return_value.status = 202
            self.assertEqual(deliver_due_sms(now + timedelta(minutes=2)), (1, 0))
            retry = send.call_args.args[0]
            self.assertEqual(first.get_header("Idempotency-key"), retry.get_header("Idempotency-key"))
        self.assertFalse(ReminderSms.objects.get().simulated)
