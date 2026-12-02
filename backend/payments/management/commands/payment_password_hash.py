import warnings
from getpass import GetPassWarning, getpass

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Запрашивает пароль платежей и выводит строку с хешем для backend/.env."

    def handle(self, *args, **options):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                password = getpass("Новый пароль платежей: ")
                repeated = getpass("Повторите пароль: ")
        except (GetPassWarning, EOFError) as exc:
            raise CommandError("Откройте команду в интерактивном терминале.") from exc
        if not 12 <= len(password) <= 128 or not password.strip():
            raise CommandError("Введите пароль длиной от 12 до 128 символов.")
        if password != repeated:
            raise CommandError("Пароли не совпали.")
        self.stdout.write(f"PAYMENT_PASSWORD_HASH={make_password(password)}")
