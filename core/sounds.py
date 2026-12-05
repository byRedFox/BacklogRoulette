"""Звуки барабана и затвора.

Часть пакета core (раньше — один файл core.py)."""

import math
import os
import random
import struct
import tempfile
import wave

# --- Звуки барабана ---------------------------------------------------------
# Звуки синтезируются в коде — никаких чужих файлов и лицензий.
SAMPLE_RATE = 44100


def _write_wav(path, samples):
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        f.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32767)) for s in samples))


def _tick_samples():
    """Короткий деревянный щелчок, как у колеса фортуны."""
    rng = random.Random(7)
    samples = []
    for i in range(int(SAMPLE_RATE * 0.03)):
        t = i / SAMPLE_RATE
        tone = math.sin(2 * math.pi * 1900 * t) * math.exp(-t * 260)
        noise = (rng.random() * 2 - 1) * math.exp(-t * 600)
        samples.append(0.55 * tone + 0.25 * noise)
    return samples


def _win_samples():
    """Мягкий «дзынь» из трёх нот — когда барабан остановился."""
    samples = []
    notes = [(784.0, 0.0), (988.0, 0.07), (1319.0, 0.14)]  # соль, си, ми
    duration = 1.1
    for i in range(int(SAMPLE_RATE * duration)):
        t = i / SAMPLE_RATE
        value = 0.0
        for freq, start in notes:
            if t >= start:
                local = t - start
                attack = min(1.0, local / 0.01)
                value += attack * math.exp(-local * 4.5) * (
                    math.sin(2 * math.pi * freq * local) + 0.3 * math.sin(2 * math.pi * freq * 2 * local))
        samples.append(0.28 * value)
    return samples


def _shutter_samples():
    """Щелчок затвора фотоаппарата — два коротких сухих щелчка (шторка открылась и закрылась). Снимок сделан."""
    rng = random.Random(7)  # один и тот же шум — звук всегда одинаковый
    samples, low = [], 0.0
    clicks = [(0.0, 0.9, 150.0), (0.07, 0.65, 120.0)]  # начало, громкость, как быстро стихает
    for i in range(int(SAMPLE_RATE * 0.2)):
        t = i / SAMPLE_RATE
        low += 0.35 * (rng.uniform(-1.0, 1.0) - low)  # шум без резкого шипения
        value = 0.0
        for start, gain, decay in clicks:
            if t >= start:
                local = t - start
                value += gain * math.exp(-local * decay) * (0.75 * low + 0.25 * math.sin(2 * math.pi * 1700 * local))
        samples.append(0.55 * value)
    return samples


def _shot_fail_samples():
    """Два низких коротких «бип» — снимок не получился (впереди не окно игры, окно свёрнуто, кадр чёрный)."""
    samples = []
    for i in range(int(SAMPLE_RATE * 0.3)):
        t = i / SAMPLE_RATE
        local = t if t < 0.12 else t - 0.16
        value = 0.0
        if t < 0.12 or 0.16 <= t < 0.28:
            value = math.sin(2 * math.pi * 330 * local) * min(1.0, local / 0.005, (0.12 - local) / 0.02)
        samples.append(0.25 * value)
    return samples


def generate_sounds():
    """Создаёт WAV-файлы звуков во временной папке. Возвращает {"tick", "win", "shot", "shot_fail": путь}."""
    folder = os.path.join(tempfile.gettempdir(), "MySteamRandom")
    os.makedirs(folder, exist_ok=True)
    makers = {"tick": _tick_samples, "win": _win_samples, "shot": _shutter_samples, "shot_fail": _shot_fail_samples}
    paths = {name: os.path.join(folder, f"{name}.wav") for name in makers}
    for name, make in makers.items():
        if not os.path.exists(paths[name]):
            _write_wav(paths[name], make())
    return paths
