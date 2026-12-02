import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, close_old_connections
from django.utils import timezone

from agent.reminders import deliver_due_sms


class Command(BaseCommand):
    help = "Обрабатывает очередь СМС-напоминаний."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true", help="Проверять очередь каждые 15 секунд.")
        parser.add_argument("--simulate-only", action="store_true", help="Запускать только без настроенного СМС-шлюза.")

    def handle(self, *args, **options):
        if options["simulate_only"] and settings.REMINDER_SMS_URL:
            raise CommandError("СМС-шлюз настроен. Обработчик имитации не запущен.")
        while True:
            close_old_connections()
            try:
                sent, failed = deliver_due_sms(timezone.now())
            except OperationalError:
                if not options["watch"]:
                    raise
                self.stderr.write("База недоступна. Повторю проверку очереди.")
            else:
                if sent or failed or not options["watch"]:
                    self.stdout.write(f"Обработано: {sent}. Ошибок доставки: {failed}.")
            if not options["watch"]:
                return
            time.sleep(15)
