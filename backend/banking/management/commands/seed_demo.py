from django.core.management.base import BaseCommand

from banking.seed import load_seed
from payments.models import AuditEvent, Payment


class Command(BaseCommand):
    help = "Пересоздать синтетические демо-данные (банк и платежи)."

    def handle(self, *args, **options):
        AuditEvent.objects.all().delete()
        Payment.objects.all().delete()
        load_seed()
        self.stdout.write(self.style.SUCCESS("Демо-данные загружены (синтетические, SIMULATED)."))
