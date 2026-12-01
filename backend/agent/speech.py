import io
import logging
import re
import wave
from functools import lru_cache
from threading import Lock

from django.conf import settings

from common.http import ApiError

logger = logging.getLogger(__name__)
_synthesis_lock = Lock()


@lru_cache(maxsize=1)
def _voice(path):
    from piper import PiperVoice
    return PiperVoice.load(path)


def synthesize(text):
    path = settings.PIPER_VOICE_PATH
    if not path:
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503)
    text = re.sub(r"(?m)^[•!✓✕]\s*", "", text)
    text = re.sub(r"\bBYN\b", "белорусских рублей", text)
    text = re.sub(r"\bBY\d{2}[A-Z0-9]{24}\b", "номер счёта на экране", text)
    text = re.sub(r"\bpay_[a-f0-9]+\b", "номер платежа на экране", text)
    try:
        buffer = io.BytesIO()
        with _synthesis_lock, wave.open(buffer, "wb") as target:
            _voice(path).synthesize_wav(text, target)
        return buffer.getvalue()
    except Exception as exc:
        logger.warning("Local speech synthesis failed: %s", type(exc).__name__)
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503) from exc
