from django.core.management.base import BaseCommand

from banking.seed import append_demo_history


class Command(BaseCommand):
    help = "Добавить синтетическую историю, сохранив текущие платежи и остатки."

    def handle(self, *args, **options):
        self.stdout.write(f"Добавлено демо-операций: {append_demo_history()}")
