from django.core.management.base import BaseCommand, CommandError

from banking import rates
from common.http import ApiError


class Command(BaseCommand):
    help = "Загрузить официальные курсы НБРБ для конвертации демо-платежей."

    def handle(self, *args, **options):
        try:
            rates.refresh(force=True)
        except ApiError as exc:
            raise CommandError(exc.message) from exc
        data = rates.get_rates()
        for row in data["rates"]:
            self.stdout.write(f"{row['code']}: {row['unit_rate']} BYN за 1 {row['code']} (на {row['rate_date']})")
        self.stdout.write(self.style.SUCCESS(f"Курсы обновлены: {data['fetched_at']}"))
