import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_file(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_env_file(BASE_DIR / ".env")

PAYMENT_PASSWORD_HASH = os.environ.get("PAYMENT_PASSWORD_HASH", "")
PAYMENT_PASSKEY_ORIGINS = tuple(
    origin.strip() for origin in os.environ.get(
        "PAYMENT_PASSKEY_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173",
    ).split(",") if origin.strip()
)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "banking",
    "payments",
    "agent",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = []
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Minsk"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"

DEMO_CURRENCY = os.environ.get("DEMO_CURRENCY", "BYN")
PAYMENT_LIMIT = Decimal(os.environ.get("PAYMENT_LIMIT", "10000"))
# Официальные курсы НБРБ для конвертации демо-платежей. Внешние данные, не банковская операция.
RATES_SOURCE_URL = os.environ.get("RATES_SOURCE_URL", "https://api.nbrb.by/exrates/rates?periodicity=0")
RATES_CURRENCIES = tuple(
    code.strip().upper()
    for code in os.environ.get("RATES_CURRENCIES", "USD,EUR,RUB,PLN,CNY,GBP,INR").split(",")
    if code.strip()
)
RATES_TTL_MINUTES = int(os.environ.get("RATES_TTL_MINUTES") or "60")
RATES_TIMEOUT = float(os.environ.get("RATES_TIMEOUT") or "5")
RATES_FAILURE_BACKOFF_SECONDS = int(os.environ.get("RATES_FAILURE_BACKOFF_SECONDS") or "60")
MOCK_BANK_MODE = os.environ.get("MOCK_BANK_MODE", "ok")
MOCK_BANK_READ_MODE = os.environ.get("MOCK_BANK_READ_MODE", "ok")
DEMO_SEED_PATH = BASE_DIR / "data" / "demo_seed.json"
DEMO_TODAY = os.environ.get("DEMO_TODAY", "2026-11-24")
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "none")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen2.5:1.5b")
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "30"))
LLM_VISION_MODEL = os.environ.get("LLM_VISION_MODEL", "")
# Живая формулировка готового ответа. Модель переписывает шаблон, но не влияет на действия.
LLM_NARRATION = os.environ.get("LLM_NARRATION", "1").strip().lower() not in {"0", "false", "no", "off"}
LLM_RESPONDER_MODEL = os.environ.get("LLM_RESPONDER_MODEL", "")
LLM_RESPONDER_TIMEOUT = float(os.environ.get("LLM_RESPONDER_TIMEOUT") or "15")
LLM_RESPONDER_TEMPERATURE = float(os.environ.get("LLM_RESPONDER_TEMPERATURE") or "0.4")

# Локальный нейроголос. auto: Silero (если установлен torch и модель), затем Piper.
VOICE_PROVIDER = os.environ.get("VOICE_PROVIDER", "auto")
VOICE_SILERO_MODEL = os.environ.get("VOICE_SILERO_MODEL") or str(
    BASE_DIR / "data" / "voices" / "v5_6_ru.pt"
)
# Голоса Silero v5: baya — Анна (женский), aidar — Артём (мужской).
VOICE_SILERO_SPEAKER = os.environ.get("VOICE_SILERO_SPEAKER") or "baya"
VOICE_SILERO_RATE = int(os.environ.get("VOICE_SILERO_RATE") or "48000")
VOICE_SILERO_URL = os.environ.get("VOICE_SILERO_URL") or (
    "https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
)
PIPER_VOICE_PATH = os.environ.get("PIPER_VOICE_PATH", "")

REMINDER_SMS_URL = os.environ.get("REMINDER_SMS_URL", "")
REMINDER_SMS_TOKEN = os.environ.get("REMINDER_SMS_TOKEN", "")
REMINDER_SMS_RECIPIENTS = os.environ.get("REMINDER_SMS_RECIPIENTS", "")
