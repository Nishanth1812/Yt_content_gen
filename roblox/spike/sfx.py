"""Lay synthesized effects (heartbeat, ticks, dings, buzzer, whoosh) under narration.wav -> mix.wav."""
import json
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


def main() -> None:
    timing = json.loads((HERE / "timing.json").read_text(encoding="utf-8"))
    with wave.open(str(HERE / "narration.wav"), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        rate = w.getframerate()
        voice = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768 * 0.85  # headroom for effects
    fx = np.zeros_like(voice)
    starts = np.cumsum([0] + [shot["dur"] for shot in timing])

    def at(shot: int, word: str | None = None, nth: int = 0) -> float:
        """Story second where shot (1-based) starts, or where it says word."""
        start = starts[shot - 1]
        if word is None:
            return start
        return start + [t for t, w in timing[shot - 1]["words"] if w == word][nth]

    def add(second: float, sound: np.ndarray) -> None:
        i = int(second * rate)
        part = sound[: len(fx) - i]
        fx[i : i + len(part)] += part

    def tone(freq: float, length: float, decay: float, gain: float) -> np.ndarray:
        t = np.arange(int(length * rate)) / rate
        return gain * np.sin(2 * np.pi * freq * t) * np.exp(-t * decay) * np.minimum(t * 400, 1)

    def ding() -> np.ndarray:
        return tone(1318, 0.9, 5, 0.11) + tone(1976, 0.9, 7, 0.07)

    def heartbeat(first: int, last: int, gap: float) -> None:
        for second in np.arange(at(first), starts[last] - 0.3, gap):
            add(second, tone(58, 0.25, 18, 0.35))
            add(second + 0.17, tone(52, 0.25, 20, 0.25))

    heartbeat(1, 2, 0.75)
    heartbeat(9, 11, 0.62)
    heartbeat(13, 14, 0.5)
    heartbeat(18, 20, 0.5)
    for second in np.arange(at(3), at(3) + timing[2]["dur"] * 0.85, 0.11):
        add(second, tone(2100, 0.03, 120, 0.06))
    for second in (at(4, "name."), at(5, "Her"), at(16, "hundred,"), at(24, "mine."),
                   *(at(22, "One", n) for n in range(3))):
        add(second, ding())
    buzz = sum(tone(f, 0.7, 2, 0.05) for f in (110, 117, 233, 349))
    add(at(21), buzz)
    noise = np.convolve(np.random.default_rng(1).uniform(-1, 1, int(0.6 * rate)), np.ones(24) / 24, "same")
    add(at(17), noise * np.sin(np.linspace(0, np.pi, len(noise))) ** 2 * 0.5)

    mix = np.clip(voice + fx, -0.98, 0.98)
    assert len(mix) == len(voice) and np.abs(fx).max() < 0.6, "effects too loud"
    with wave.open(str(HERE / "mix.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())
    print(f"mix.wav {len(mix) / rate:.2f}s, effects peak {np.abs(fx).max():.2f}, clipped {(np.abs(voice + fx) > 0.98).sum()}")


if __name__ == "__main__":
    main()
