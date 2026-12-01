"""Локальный русский нейроголос.

Приоритет: Silero v5 (мужской голос, автоматическая расстановка ударений и «ё»),
затем Piper, затем голос браузера на стороне клиента. Сеть во время работы не нужна:
модель скачивается один раз командой `manage.py setup_voice`.
"""

import importlib.util
import io
import logging
import os
import re
import wave
from functools import lru_cache
from pathlib import Path
from threading import Lock

from django.conf import settings

from common.http import ApiError

from . import pronunciation

logger = logging.getLogger(__name__)

_lock = Lock()
_SILERO_SPEAKERS = {
    "aidar": "Айдар",
    "eugene": "Евгений",
    "baya": "Бая",
    "kseniya": "Ксения",
    "xenia": "Ксения",
}
_PIPER_LABEL = "Дмитрий · нейроголос"


def _silero_path():
    value = getattr(settings, "VOICE_SILERO_MODEL", "")
    if not value:
        return None
    path = Path(value)
    return path if path.is_file() else None


def _piper_path():
    value = getattr(settings, "PIPER_VOICE_PATH", "")
    if not value:
        return None
    path = Path(value)
    return path if path.is_file() else None


def _engine():
    provider = getattr(settings, "VOICE_PROVIDER", "auto")
    silero = importlib.util.find_spec("torch") is not None and _silero_path() is not None
    piper = _piper_path() is not None
    if provider == "silero":
        return "silero" if silero else None
    if provider == "piper":
        return "piper" if piper else None
    if provider == "browser":
        return None
    return "silero" if silero else "piper" if piper else None


def _label():
    engine = _engine()
    if engine == "silero":
        speaker = getattr(settings, "VOICE_SILERO_SPEAKER", "aidar")
        return f"{_SILERO_SPEAKERS.get(speaker, speaker)} · нейроголос"
    if engine == "piper":
        return _PIPER_LABEL
    return ""


def status():
    """Доступность серверного голоса для настроек интерфейса."""
    engine = _engine()
    return {
        "available": engine is not None,
        "engine": engine,
        "label": _label(),
        "speaker": getattr(settings, "VOICE_SILERO_SPEAKER", "aidar") if engine == "silero" else "",
    }


def _torch_path(path):
    """PyTorch на Windows не открывает файл по пути с кириллицей.

    `PackageImporter` использует узкий fopen, поэтому для таких путей берём
    короткое 8.3-имя (например, ``C:\\Users\\4CFA~1\\...``). Если короткие имена
    отключены, возвращаем исходный путь: ошибка загрузки будет обработана выше.
    """
    text = str(path)
    if text.isascii():
        return text
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer))
        if length and buffer.value.isascii():
            return buffer.value
    except (AttributeError, OSError):
        pass
    return text


@lru_cache(maxsize=1)
def _silero_model(path):
    import torch

    torch.set_grad_enabled(False)
    try:
        torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    except (RuntimeError, ValueError):
        pass
    model = torch.package.PackageImporter(_torch_path(path)).load_pickle("tts_models", "model")
    model.to(torch.device("cpu"))
    if hasattr(model, "eval"):
        model.eval()
    return model


@lru_cache(maxsize=1)
def _piper_voice(path):
    from piper import PiperVoice

    return PiperVoice.load(path)


def _split_for_tts(text, limit=220):
    """Режем длинный ответ на фразы: так интонация и паузы звучат естественнее."""
    chunks = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 40 else limit
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            chunks.append(sentence)
    return chunks or [text]


def _silero_chunk(model, text, speaker, sample_rate):
    try:
        audio = model.apply_tts(text=text, speaker=speaker, sample_rate=sample_rate)
    except TypeError:
        # В v4 у apply_tts есть явные флаги; в v5 автоударение включено всегда.
        audio = model.apply_tts(
            text=text, speaker=speaker, sample_rate=sample_rate, put_accent=True, put_yo=True,
        )
    return audio.detach().cpu().numpy().astype("float32").reshape(-1)


def _wav(samples, sample_rate):
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(sample_rate)
        target.writeframes(pcm.tobytes())
    return buffer.getvalue()


def _silero_wav(text, path, speaker, sample_rate):
    import numpy as np

    model = _silero_model(str(path))
    silence = np.zeros(int(sample_rate * 0.12), dtype="float32")
    parts = []
    for chunk in _split_for_tts(text):
        parts.extend((_silero_chunk(model, chunk, speaker, sample_rate), silence))
    return _wav(np.concatenate(parts[:-1]), sample_rate)


def _piper_wav(text, path):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        _piper_voice(str(path)).synthesize_wav(text, target)
    return buffer.getvalue()


@lru_cache(maxsize=16)
def _synthesize_cached(engine, text):
    if engine == "silero":
        return _silero_wav(
            text,
            _silero_path(),
            getattr(settings, "VOICE_SILERO_SPEAKER", "aidar"),
            int(getattr(settings, "VOICE_SILERO_RATE", 48000)),
        )
    return _piper_wav(text, _piper_path())


def synthesize(text):
    engine = _engine()
    if engine is None:
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503)
    spoken = pronunciation.prepare(text, stress_marks=(engine == "silero"))
    if not spoken:
        raise ApiError("VOICE_EMPTY", "Нечего озвучивать.", 400)
    try:
        with _lock:
            return _synthesize_cached(engine, spoken)
    except ApiError:
        raise
    except Exception as exc:
        logger.warning("Local speech synthesis failed: %s", type(exc).__name__)
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503) from exc
