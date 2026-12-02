"""Скачивает локальную модель Silero v5 для женского «Анны» и мужского «Артёма»."""

import importlib.util
import shutil
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

CHUNK = 1024 * 1024


class Command(BaseCommand):
    help = "Загружает модель Silero v5_6_ru для локальных голосов «Анна» и «Артём»."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Скачать модель заново.")
        parser.add_argument("--url", default=None, help="Переопределить URL модели.")

    def handle(self, *args, **options):
        target = Path(settings.VOICE_SILERO_MODEL)
        if not target.name:
            raise CommandError(
                "Не задан VOICE_SILERO_MODEL. Укажите путь к файлу .pt в backend/.env."
            )
        if target.is_file() and not options["force"]:
            self.stdout.write(self.style.SUCCESS(f"Модель уже на месте: {target}"))
            self._warn_if_torch_missing()
            return

        url = options["url"] or settings.VOICE_SILERO_URL
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".part")
        self.stdout.write(f"Скачиваю модель: {url}")
        downloaded = 0
        next_report = 10
        try:
            with urlopen(url, timeout=60) as response, temporary.open("wb") as out:
                total = int(response.headers.get("Content-Length") or 0)
                while chunk := response.read(CHUNK):
                    out.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        percent = downloaded * 100 // total
                        if percent >= next_report:
                            self.stdout.write(f"  {percent}%")
                            next_report = percent + 10
        except (OSError, URLError) as exc:
            temporary.unlink(missing_ok=True)
            raise CommandError(f"Не удалось скачать модель: {exc}") from exc

        if downloaded < 1024 * 1024:
            temporary.unlink(missing_ok=True)
            raise CommandError("Скачанный файл слишком мал и похож на ошибку сервера.")
        shutil.move(str(temporary), target)
        self.stdout.write(self.style.SUCCESS(f"Готово: {target} ({downloaded // (1024 * 1024)} МБ)"))
        self._warn_if_torch_missing()

    def _warn_if_torch_missing(self):
        if importlib.util.find_spec("torch") is None:
            self.stdout.write(self.style.WARNING(
                "torch не установлен. Выполните: pip install -r backend/requirements-voice.txt"
            ))
