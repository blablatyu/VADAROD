"""Локальный русский нейроголос.

Приоритет: Silero v5 (женский «Анна» и мужской «Артём», автоматическая расстановка
ударений и «ё»), затем Piper, затем голос браузера на стороне клиента. Сеть во время
работы не нужна: модель скачивается один раз командой `manage.py setup_voice`.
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
    "aidar": "Артём",
    "eugene": "Евгений",
    "baya": "Анна",
    "kseniya": "Ксения",
    "xenia": "Ксения",
}
_SILERO_GENDERS = {
    "aidar": "male",
    "eugene": "male",
    "baya": "female",
    "kseniya": "female",
    "xenia": "female",
}
# Голоса, которые показываем в интерфейсе: Анна (женский) и Артём (мужской).
_VOICE_CHOICES = ("baya", "aidar")
_PIPER_LABEL = "Дмитрий · нейроголос"

# Дыхание между фразами: после точки пауза заметнее, после запятой — короче.
_SENTENCE_PAUSE = 0.24
_CLAUSE_PAUSE = 0.11
_CHUNK_PAUSE = 0.16
_LEAD_SILENCE = 0.12
_TAIL_SILENCE = 0.15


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
        speaker = getattr(settings, "VOICE_SILERO_SPEAKER", "baya")
        return f"{_SILERO_SPEAKERS.get(speaker, speaker)} · нейроголос"
    if engine == "piper":
        return _PIPER_LABEL
    return ""


def _voice_options():
    """Голоса для селектора интерфейса: Анна и Артём, плюс активный нестандартный."""
    active = getattr(settings, "VOICE_SILERO_SPEAKER", "baya")
    speakers = list(_VOICE_CHOICES)
    if active in _SILERO_SPEAKERS and active not in speakers:
        speakers.append(active)
    return [
        {
            "id": speaker,
            "label": _SILERO_SPEAKERS[speaker],
            "gender": _SILERO_GENDERS.get(speaker, "female"),
        }
        for speaker in speakers
    ]


def status():
    """Доступность серверного голоса и список голосов для настроек интерфейса."""
    engine = _engine()
    return {
        "available": engine is not None,
        "engine": engine,
        "label": _label(),
        "speaker": getattr(settings, "VOICE_SILERO_SPEAKER", "baya") if engine == "silero" else "",
        "voices": _voice_options() if engine == "silero" else [],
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
    """Режем длинный ответ на фразы по знакам препинания.

    Так интонация и паузы звучат естественнее: сначала пробуем разрыв на запятой
    или тире, и только потом — по ближайшему пробелу.
    """
    chunks = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        sentence = sentence.strip()
        while len(sentence) > limit:
            window = sentence[:limit]
            cuts = [match.end() for match in re.finditer(r"[,;:—–](?=\s)", window)]
            cut = cuts[-1] if cuts else -1
            if cut < 60:
                cut = sentence.rfind(" ", 0, limit)
                cut = cut if cut > 40 else limit
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            chunks.append(sentence)
    return chunks or [text]


def _chunk_pause(text):
    """Пауза после фрагмента: после точки дольше, после запятой короче."""
    tail = text.rstrip()
    if tail.endswith((".", "!", "?", "…")):
        return _SENTENCE_PAUSE
    if tail.endswith((",", ";", ":", "—", "–")):
        return _CLAUSE_PAUSE
    return _CHUNK_PAUSE


def _fade_edges(samples, sample_rate, seconds=0.006):
    """Короткие плавные края убирают щелчки на стыках фраз."""
    import numpy as np

    length = min(int(sample_rate * seconds), samples.size // 2)
    if length <= 0:
        return samples
    ramp = np.linspace(0.0, 1.0, length, dtype="float32")
    samples[:length] *= ramp
    samples[-length:] *= ramp[::-1]
    return samples


def _normalize_level(samples, target_rms=0.1):
    """Выравнивает громкость фраз, чтобы ответ не «прыгал» по амплитуде.

    Цель — примерно −20 dBFS RMS: тише пиков, но с запасом для мягкого
    ограничения. Постоянное смещение убирается, чтобы не было низкого гула.
    """
    import numpy as np

    if not samples.size:
        return samples
    samples = samples - float(np.mean(samples))
    peak = float(np.max(np.abs(samples)))
    if peak <= 1e-6:
        return samples
    rms = float(np.sqrt(np.mean(np.square(samples))))
    gain = target_rms / rms if rms > 1e-6 else 1.0
    gain = min(gain, 0.95 / peak)
    return samples * gain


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
    parts = [np.zeros(int(sample_rate * _LEAD_SILENCE), dtype="float32")]
    for chunk in _split_for_tts(text):
        samples = _normalize_level(_silero_chunk(model, chunk, speaker, sample_rate))
        parts.append(_fade_edges(samples, sample_rate))
        parts.append(np.zeros(int(sample_rate * _chunk_pause(chunk)), dtype="float32"))
    parts.append(np.zeros(int(sample_rate * _TAIL_SILENCE), dtype="float32"))
    audio = np.concatenate(parts)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 0.98:
        audio *= 0.96 / peak
    return _wav(audio, sample_rate)


def _piper_wav(text, path):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        _piper_voice(str(path)).synthesize_wav(text, target)
    return buffer.getvalue()


@lru_cache(maxsize=32)
def _synthesize_cached(engine, text, speaker):
    if engine == "silero":
        return _silero_wav(
            text,
            _silero_path(),
            speaker,
            int(getattr(settings, "VOICE_SILERO_RATE", 48000)),
        )
    return _piper_wav(text, _piper_path())


def _speaker_or_default(speaker):
    selected = speaker or getattr(settings, "VOICE_SILERO_SPEAKER", "baya")
    if selected not in _SILERO_SPEAKERS:
        raise ApiError("VOICE_SPEAKER_UNKNOWN", "Такой голос недоступен.", 400)
    return selected


def synthesize(text, speaker=None):
    engine = _engine()
    selected = _speaker_or_default(speaker)
    if engine is None:
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503)
    spoken = pronunciation.prepare(text, stress_marks=(engine == "silero"))
    if not spoken:
        raise ApiError("VOICE_EMPTY", "Нечего озвучивать.", 400)
    try:
        with _lock:
            return _synthesize_cached(engine, spoken, selected)
    except ApiError:
        raise
    except Exception as exc:
        logger.warning("Local speech synthesis failed: %s", type(exc).__name__)
        raise ApiError("VOICE_UNAVAILABLE", "Локальный нейроголос недоступен.", 503) from exc
