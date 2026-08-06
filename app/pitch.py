"""Объективное измерение высоты голоса (F0) по образцу записи.

LLM оценивает высоту на слух и часто ограничивается «средняя» — здесь
частота считается из сигнала автокорреляцией, что даёт конкретные герцы,
ноту и диапазон.
"""

import math
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

F0_MIN, F0_MAX = 60.0, 450.0  # границы человеческого голоса
SR = 16000
FRAME = 1024
HOP = 512

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


class PitchError(Exception):
    pass


def _to_wav(audio_bytes: bytes) -> np.ndarray:
    with tempfile.TemporaryDirectory(prefix="pitch-") as tmp:
        src = Path(tmp) / "src"
        src.write_bytes(audio_bytes)
        out = Path(tmp) / "a.wav"
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-t", "30", "-ac", "1",
             "-ar", str(SR), "-c:a", "pcm_s16le", str(out)],
            capture_output=True, timeout=120,
        )
        if proc.returncode != 0 or not out.exists():
            raise PitchError("не удалось прочитать аудио")
        with wave.open(str(out), "rb") as w:
            raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64)


def _frame_f0(frame: np.ndarray) -> float | None:
    """Основная частота кадра автокорреляцией; None — если не тон."""
    frame = frame - frame.mean()
    energy = np.sqrt((frame ** 2).mean())
    if energy < 300:  # тишина/шум на фоне 16-битного сигнала
        return None
    corr = np.correlate(frame, frame, mode="full")[len(frame) - 1:]
    if corr[0] <= 0:
        return None
    lo = int(SR / F0_MAX)
    hi = min(int(SR / F0_MIN), len(corr) - 1)
    if hi <= lo:
        return None
    seg = corr[lo:hi]
    lag = int(np.argmax(seg)) + lo
    if corr[lag] / corr[0] < 0.3:  # слабая периодичность — не голос
        return None
    return SR / lag


def _note(freq: float) -> str:
    midi = round(69 + 12 * math.log2(freq / 440.0))
    return f"{NOTES[midi % 12]}{midi // 12 - 1}"


def analyze(audio_bytes: bytes) -> dict:
    """Возвращает медиану F0, диапазон, ноту и словесную характеристику."""
    samples = _to_wav(audio_bytes)
    if samples.size < FRAME:
        raise PitchError("запись слишком короткая")

    f0s = []
    for start in range(0, samples.size - FRAME, HOP):
        f0 = _frame_f0(samples[start:start + FRAME])
        if f0:
            f0s.append(f0)
    if len(f0s) < 5:
        raise PitchError("в записи не найден голос")

    arr = np.array(f0s)
    # отбрасываем выбросы (октавные ошибки автокорреляции)
    lo, hi = np.percentile(arr, [10, 90])
    core = arr[(arr >= lo) & (arr <= hi)]
    median = float(np.median(core))

    if median < 110:
        label = "очень низкий (бас)"
    elif median < 140:
        label = "низкий мужской (баритон)"
    elif median < 175:
        label = "средний мужской (тенор)"
    elif median < 200:
        label = "высокий мужской / низкий женский"
    elif median < 230:
        label = "низкий женский (альт)"
    elif median < 270:
        label = "средний женский (меццо)"
    else:
        label = "высокий женский (сопрано)"

    return {
        "median_hz": round(median),
        "low_hz": round(float(np.percentile(arr, 10))),
        "high_hz": round(float(np.percentile(arr, 90))),
        "note": _note(median),
        "label": label,
        "voiced_frames": len(f0s),
    }


def describe(audio_bytes: bytes) -> str:
    """Готовая фраза для промпта."""
    d = analyze(audio_bytes)
    return (
        f"высота голоса ≈{d['median_hz']} Гц (нота {d['note']}, {d['label']}), "
        f"рабочий диапазон {d['low_hz']}–{d['high_hz']} Гц"
    )
