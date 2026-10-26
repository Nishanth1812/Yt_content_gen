"""Decide the voice-drift metric using a real speaker-verification model.

MFCC cosine distance turned out to measure phonetic content rather than
timbre (two halves of the SAME file scored 1.0). Resemblyzer's GE2E speaker
embeddings are trained for exactly this job: speaker-discriminative and
content-invariant.

Ground truth groups:
  A  one file split in half                 -> same voice, same content
  B  three calls of identical text          -> same content, voice re-rolled?
  C  windows of ONE call                    -> same voice, different words
  D  separate calls of different sentences  -> different voice AND content
  E  calls of the same text with a reference-> same voice (reference-locked)

Run:  .venv-impl\\Scripts\\python.exe scripts/calibrate_speaker_metric.py
"""
from __future__ import annotations

import os
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PROBE = Path(os.environ.get("TEMP", ".")) / "tts_probe"
OUT = ROOT / "output" / "voice_probe"
ANCHOR = ROOT / "assets" / "audio" / "voice_anchor.wav"

from resemblyzer import VoiceEncoder, preprocess_wav  # noqa: E402

encoder = VoiceEncoder()


def embed(path: Path) -> np.ndarray:
    wav = preprocess_wav(path)
    # `embed_utterance` splits the utterance into 1.6 s partials and always
    # returns at least one embedding, so short clips are fine as they are.
    return encoder.embed_utterance(wav)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def report(name: str, paths: list[Path]) -> None:
    if len(paths) < 2:
        print(f"  {name:<46} n={len(paths)} (too few)")
        return
    vectors = [embed(p) for p in paths]
    sims = [cosine(vectors[i], vectors[j]) for i, j in combinations(range(len(vectors)), 2)]
    print(
        f"  {name:<46} n={len(paths):<2} "
        f"speaker_sim  min={min(sims):.3f} mean={np.mean(sims):.3f} max={max(sims):.3f}"
    )
    return sims


def main() -> int:
    groups: dict[str, list[Path]] = {}

    single = OUT / "single.wav"
    if single.is_file():
        halves = sorted(OUT.glob("grpA_*.wav"))
        groups["A_same_file_halves"] = halves
        groups["C_windows_of_one_call"] = sorted(OUT.glob("single_w*.wav"))

    groups["D_separate_calls"] = sorted(OUT.glob("seg*.wav"))
    groups["B_identical_text_separate_calls"] = sorted(
        PROBE.glob("call*_norm.wav")
    ) or sorted(PROBE.glob("call*.wav"))

    if ANCHOR.is_file():
        groups["E_anchor_vs_same_file_halves"] = [ANCHOR] + sorted(OUT.glob("grpA_*.wav"))

    print("\nspeaker-embedding similarity (1.0 = same speaker)")
    print()
    for name, paths in groups.items():
        report(name, paths)

    # Cross-group comparison: anchor vs single-call windows, and anchor vs
    # per-segment calls. If the anchor is a real pin, similarity to it should
    # be much higher for reference-locked material.
    if ANCHOR.is_file():
        anchor_vec = embed(ANCHOR)
        for label, pattern in (
            ("anchor vs windows_of_one_call", OUT.glob("single_w*.wav")),
            ("anchor vs separate_calls", OUT.glob("seg*.wav")),
            ("anchor vs identical_text_calls", PROBE.glob("call*_norm.wav")),
        ):
            paths = sorted(pattern)
            if not paths:
                continue
            sims = [cosine(anchor_vec, embed(p)) for p in paths]
            print(
                f"  {label:<46} n={len(paths):<2} "
                f"speaker_sim  min={min(sims):.3f} mean={np.mean(sims):.3f} max={max(sims):.3f}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
