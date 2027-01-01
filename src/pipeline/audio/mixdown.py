"""Professional EBU R128 audio mixdown for vertical short-form video.

This module is the single source of truth for loudness in the render
pipeline. It replaces the four ad-hoc loudness targets that used to live in
separate mixer modules with one measured, two-pass loudnorm workflow:

* :func:`measure_loudness` - EBU R128 integrated / true-peak / LRA readout.
* :func:`normalize_loudness` - true two-pass linear loudnorm (voice chain).
* :func:`build_music_bed` - looped, band-limited, faded music bed.
* :func:`mix_master` - voice + ducked music + limited SFX, then two-pass
  loudnorm on the mixed result (never on the voice alone).

All writes are atomic: ffmpeg renders to a temporary file beside the
destination and :func:`os.replace` publishes it only after success, so a
crash can never leave a half-written master.

Only ffmpeg/ffprobe are required; no third-party Python dependencies.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from core.subprocess_runner import SubprocessFailed, run_checked

__all__ = [
    "DEFAULT_TARGET_LUFS",
    "DEFAULT_TRUE_PEAK_DB",
    "DEFAULT_LRA",
    "SAMPLE_RATE",
    "resolve_ffmpeg_binary",
    "resolve_ffprobe_binary",
    "LoudnessMeasurement",
    "MixResult",
    "measure_loudness",
    "normalize_loudness",
    "build_music_bed",
    "mix_master",
]

DEFAULT_TARGET_LUFS = -14.0
DEFAULT_TRUE_PEAK_DB = -1.0
DEFAULT_LRA = 7.0
SAMPLE_RATE = 48000

#: Integrated loudness reported for digital silence / near-silence (-inf).
SILENT_LUFS = -70.0
#: At or below this the source has no usable programme material.
SILENT_SKIP_THRESHOLD = -60.0

#: Voice bus: rumble filter and a gentle, slow compressor so the Fish TTS
#: keeps its natural resonance instead of the "processed podcast" sheen that
#: a de-esser + fast compressor added. makeup is LINEAR (1.4 ~ +2.9 dB).
VOICE_CHAIN = (
    "highpass=f=85:poles=2,"
    "acompressor=threshold=0.063:ratio=2.5:attack=10:release=150:"
    "makeup=1.4:knee=3:detection=rms"
)

#: Force every bus to one sample rate / layout so sidechaincompress and
#: amix negotiate cleanly regardless of the TTS or music channel layout.
BUS_NORMALIZE = (
    f"aresample={SAMPLE_RATE}:resampler=soxr,"
    "aformat=sample_fmts=fltp:channel_layouts=stereo"
)

#: Linear -1.5 dBFS (10 ** (-1.5/20) == 0.841): AAC adds ~0.3 dB true-peak overshoot, so -1.0 landed above the -0.8 dBTP QA gate.
FINAL_LIMITER = "alimiter=limit=0.841:attack=5:release=50:level=disabled"

#: soxr tail keeps a dynamic-mode loudnorm (192 kHz) at 48 kHz.
OUTPUT_RESAMPLE = f"aresample={SAMPLE_RATE}:resampler=soxr"

_WINGET_PACKAGES = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"

_JSON_OBJECT_RE = re.compile(r"\{[^{}]*\}")


@dataclass(frozen=True)
class LoudnessMeasurement:
    """EBU R128 measurement of one audio file (or one mix bus)."""

    integrated_lufs: float
    true_peak_db: float
    loudness_range: float
    lra_target: float = 0.0
    normalization_type: str = ""


@dataclass(frozen=True)
class MixResult:
    """Final master plus the measured level of every contributing bus."""

    path: str
    duration_seconds: float
    loudness: LoudnessMeasurement
    voice_lufs: float = 0.0
    music_lufs: float = 0.0
    sfx_lufs: float = 0.0


# ---------------------------------------------------------------------------
# Binary / subprocess helpers
# ---------------------------------------------------------------------------


def resolve_binary(name: str, env_vars: tuple[str, ...]) -> str:
    """Resolve an FFmpeg tool from an override, PATH, or an existing WinGet install."""
    for env_var in env_vars:
        override = os.environ.get(env_var, "").strip()
        if override:
            if Path(override).is_file():
                return override
            raise RuntimeError(f"{env_var} is set to {override!r} but that file does not exist")

    on_path = shutil.which(name)
    if on_path:
        return on_path

    if _WINGET_PACKAGES.is_dir():
        for candidate in sorted(_WINGET_PACKAGES.glob(f"Gyan.FFmpeg*/**/bin/{name}.exe")):
            if candidate.is_file():
                return str(candidate)

    raise RuntimeError(
        f"Could not find {name}: put it on PATH or set FFMPEG_BIN"
    )


def resolve_ffmpeg_binary() -> str:
    """Resolve ffmpeg from FFMPEG_BIN/FFMPEG_PATH, PATH, or WinGet."""
    return resolve_binary("ffmpeg", ("FFMPEG_BIN", "FFMPEG_PATH", "FFMPEG_BINARY"))


def resolve_ffprobe_binary() -> str:
    """Resolve ffprobe from FFPROBE_BIN/FFPROBE_PATH, PATH, or WinGet."""
    return resolve_binary("ffprobe", ("FFPROBE_BIN", "FFPROBE_PATH", "FFPROBE_BINARY"))


def _resolve_binary(env_var: str, name: str) -> str:
    """Backward-compatible alias for the former private resolver."""
    return resolve_binary(name, (env_var,))


def _ffmpeg_binary() -> str:
    """Path to the ffmpeg executable (cached by the OS/PATH lookup)."""
    return resolve_ffmpeg_binary()


def _ffprobe_binary() -> str:
    """Path to the ffprobe executable, sitting beside ffmpeg by default."""
    return resolve_ffprobe_binary()


def _run(cmd: list[str], label: str = "audio tool"):
    """Run an audio tool with a bounded deadline; ``label`` names the operation in timeout errors."""
    try:
        return run_checked(cmd, timeout_s=300, label=label)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Audio tool not found: {cmd[0]}") from exc
    except SubprocessFailed as exc:
        tail = exc.stderr_tail.strip().splitlines()[-12:]
        raise RuntimeError(f"ffmpeg failed ({exc.returncode}): " + " | ".join(tail)) from exc


def _run_capture_stderr(cmd: list[str], label: str) -> str:
    return _run(cmd, label=label).stderr_tail


def _atomic_target(dst: Path) -> Path:
    """Create a unique temp path beside ``dst`` (same filesystem for replace)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        dir=str(dst.parent), prefix=f".{dst.stem}.", suffix=dst.suffix or ".tmp"
    )
    os.close(fd)
    return Path(name)


def _publish(temp: Path, dst: Path) -> None:
    """Atomically move a finished render into place."""
    os.replace(temp, dst)


def _discard(path: Path) -> None:
    """Best-effort temp cleanup; never mask the original failure."""
    try:
        path.unlink()
    except OSError:
        pass


def _to_float(value: object, default: float) -> float:
    """Parse a loudnorm numeric string, mapping ``-inf``/``nan`` to default."""
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"", "-inf", "inf", "nan", "-nan", "n/a"}:
        return default
    try:
        number = float(text)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def _measurement_from_loudnorm(payload: dict[str, object]) -> LoudnessMeasurement:
    """Build a :class:`LoudnessMeasurement` from a loudnorm JSON object."""
    return LoudnessMeasurement(
        integrated_lufs=_to_float(payload.get("input_i"), SILENT_LUFS),
        true_peak_db=_to_float(payload.get("input_tp"), SILENT_LUFS),
        loudness_range=_to_float(payload.get("input_lra"), 0.0),
        lra_target=_to_float(payload.get("target_offset"), 0.0),
        normalization_type=str(payload.get("normalization_type") or ""),
    )


def _output_measurement_from_loudnorm(payload: dict[str, object]) -> LoudnessMeasurement:
    """Prefer loudnorm pass-2 ``output_*`` fields when present."""
    integrated = payload.get("output_i", payload.get("input_i"))
    true_peak = payload.get("output_tp", payload.get("input_tp"))
    lra = payload.get("output_lra", payload.get("input_lra"))
    return LoudnessMeasurement(
        integrated_lufs=_to_float(integrated, SILENT_LUFS),
        true_peak_db=_to_float(true_peak, SILENT_LUFS),
        loudness_range=_to_float(lra, 0.0),
        lra_target=_to_float(payload.get("target_offset"), 0.0),
        normalization_type=str(payload.get("normalization_type") or ""),
    )


def _last_loudnorm_json(stderr: str) -> dict[str, object]:
    """Return the last loudnorm JSON object printed on stderr.

    loudnorm emits a pretty-printed block; the surrounding ffmpeg log lines
    make a full ``json.loads(stderr)`` impossible, so scan for the last
    brace-delimited object that actually contains ``input_i``.
    """
    for match in reversed(_JSON_OBJECT_RE.findall(stderr or "")):
        try:
            payload = json.loads(match)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "input_i" in payload:
            return payload
    raise RuntimeError(
        "Could not parse loudnorm measurement from ffmpeg output"
    )


def _probe_duration(path: Path) -> float:
    """Container/stream duration in seconds via ffprobe (0.0 if unknown)."""
    base = [
        _ffprobe_binary(),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    try:
        out = _run(base, label="probe duration").stdout.strip()
    except RuntimeError:
        return 0.0
    duration = _to_float(out, 0.0)
    return max(0.0, duration)


def _loudnorm_filter(
    target_lufs: float,
    true_peak_db: float,
    lra: float,
    measured: dict[str, object] | None = None,
    linear: bool = False,
    print_format: str = "json",
) -> str:
    """Build the loudnorm filter string for pass 1 (measure) or pass 2."""
    parts = [
        f"I={target_lufs:g}",
        f"TP={true_peak_db:g}",
        f"LRA={lra:g}",
    ]
    if measured is not None:
        parts.extend(
            [
                f"measured_I={_to_float(measured.get('input_i'), 0.0):g}",
                f"measured_TP={_to_float(measured.get('input_tp'), 0.0):g}",
                f"measured_LRA={_to_float(measured.get('input_lra'), 0.0):g}",
                f"measured_thresh={_to_float(measured.get('input_thresh'), 0.0):g}",
                f"offset={_to_float(measured.get('target_offset'), 0.0):g}",
            ]
        )
    if linear:
        parts.append("linear=true")
    parts.append(f"print_format={print_format}")
    return "loudnorm=" + ":".join(parts)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def measure_loudness(path: str | Path) -> LoudnessMeasurement:
    """Measure EBU R128 loudness of ``path`` with ffmpeg's loudnorm.

    A silent file legitimately measures about -70 LUFS; that value is
    returned faithfully (``-inf`` is mapped to :data:`SILENT_LUFS`) and is
    never silently replaced with 0.0. No exception is raised for quiet
    material - the caller decides what to do with it.
    """
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Audio file not found: {source}")

    cmd = [
        _ffmpeg_binary(),
        "-hide_banner",
        "-nostats",
        "-i",
        str(source),
        "-af",
        _loudnorm_filter(
            DEFAULT_TARGET_LUFS, DEFAULT_TRUE_PEAK_DB, DEFAULT_LRA
        ),
        "-f",
        "null",
        "-",
    ]
    payload = _last_loudnorm_json(_run_capture_stderr(cmd, "loudnorm measure"))

    return LoudnessMeasurement(
        integrated_lufs=_to_float(payload.get("input_i"), SILENT_LUFS),
        true_peak_db=_to_float(payload.get("input_tp"), SILENT_LUFS),
        loudness_range=_to_float(payload.get("input_lra"), 0.0),
        lra_target=_to_float(payload.get("target_offset"), 0.0),
        normalization_type=str(payload.get("normalization_type") or ""),
    )


def normalize_loudness(
    src: str | Path,
    dst: str | Path,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    true_peak_db: float = DEFAULT_TRUE_PEAK_DB,
    lra: float = DEFAULT_LRA,
    *,
    apply_voice_chain: bool = True,
) -> LoudnessMeasurement:
    """Two-pass linear loudnorm of ``src`` into 48 kHz stereo ``dst``.

    By default, pass 1 measures the processed voice signal (full
    :data:`VOICE_CHAIN` prepended) and pass 2 repeats that chain. Set
    ``apply_voice_chain=False`` when normalizing a finished mix so the voice
    processing is not applied to music and effects.

    Near-silent input (integrated <= -60 LUFS) is copied unchanged and
    reported with ``normalization_type="skipped-silent"`` rather than
    amplified into noise.
    """
    source = Path(src)
    destination = Path(dst)
    if not source.is_file():
        raise FileNotFoundError(f"Audio file not found: {source}")

    # Pass 1: measure after the voice chain (never the raw source). Reuse this
    # pass for the near-silent skip so we never decode the file twice up front.
    chain = f"{VOICE_CHAIN}," if apply_voice_chain else ""
    pass1_cmd = [
        _ffmpeg_binary(),
        "-hide_banner",
        "-nostats",
        "-i",
        str(source),
        "-af",
        f"{chain}{_loudnorm_filter(target_lufs, true_peak_db, lra)}",
        "-f",
        "null",
        "-",
    ]
    measured = _last_loudnorm_json(_run_capture_stderr(pass1_cmd, "loudnorm pass 1"))
    pass1_level = _measurement_from_loudnorm(measured)
    if pass1_level.integrated_lufs <= SILENT_SKIP_THRESHOLD:
        temp = _atomic_target(destination)
        try:
            shutil.copyfile(source, temp)
            _publish(temp, destination)
        except BaseException:
            _discard(temp)
            raise
        return replace(pass1_level, normalization_type="skipped-silent")

    temp = _atomic_target(destination)
    try:
        # Pass 2: same chain + feedback + linear gain, resampled to 48 kHz.
        # print_format=json (not summary) so the honoured normalization_type
        # can be read back and exposed on the result.
        pass2_chain = (
            f"{chain}{_loudnorm_filter(target_lufs, true_peak_db, lra, measured, linear=True)},"
            f"{OUTPUT_RESAMPLE}"
        )
        cmd = [
            _ffmpeg_binary(),
            "-hide_banner",
            "-nostats",
            "-y",
            "-i",
            str(source),
            "-af",
            pass2_chain,
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s24le",
            str(temp),
        ]
        pass2_stderr = _run_capture_stderr(cmd, "loudnorm pass 2")
        try:
            applied = _last_loudnorm_json(pass2_stderr)
        except RuntimeError:
            applied = measured

        applied_level = _output_measurement_from_loudnorm(applied)
        verified = measure_loudness(temp)
        normalization_type = str(
            applied.get("normalization_type")
            or applied_level.normalization_type
            or verified.normalization_type
            or ""
        )
        result = replace(
            verified,
            lra_target=_to_float(measured.get("target_offset"), 0.0),
            normalization_type=normalization_type,
        )
        _publish(temp, destination)
    except BaseException:
        _discard(temp)
        raise
    return result


def build_music_bed(
    src: str | Path,
    dst: str | Path,
    duration_seconds: float,
    fade_in: float = 0.5,
    fade_out: float = 1.2,
    gain_db: float = -8.0,
) -> str:
    """Loop ``src`` into a band-limited, faded 48 kHz stereo music bed.

    The source is repeated with ``-stream_loop -1`` and cut to
    ``duration_seconds``; fades are clamped to the bed length so short
    beds never produce an invalid ``afade`` offset.
    """
    source = Path(src)
    destination = Path(dst)
    if not source.is_file():
        raise FileNotFoundError(f"Music source not found: {source}")

    duration = max(float(duration_seconds), 0.05)
    fade_in_s = max(0.0, min(float(fade_in), duration))
    fade_out_s = max(0.0, min(float(fade_out), duration))
    fade_out_start = max(0.0, duration - fade_out_s)

    filters = [
        "highpass=f=120",
        "lowpass=f=9000",
        f"volume={float(gain_db):g}dB",
        f"afade=t=in:st=0:d={fade_in_s:g}",
        f"afade=t=out:st={fade_out_start:g}:d={fade_out_s:g}",
    ]

    temp = _atomic_target(destination)
    try:
        cmd = [
            _ffmpeg_binary(),
            "-hide_banner",
            "-nostats",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            str(source),
            "-t",
            f"{duration:g}",
            "-af",
            ",".join(filters),
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s24le",
            str(temp),
        ]
        _run(cmd, label="build music bed")
        _publish(temp, destination)
    except BaseException:
        _discard(temp)
        raise
    return str(destination)


def _mix_filter_complex(
    has_music: bool,
    has_sfx: bool,
    music_gain_db: float,
    sfx_gain_db: float,
) -> str:
    """Build the validated mix graph for the available buses."""
    voice_in = f"[0:a]{BUS_NORMALIZE},{VOICE_CHAIN}"

    if not has_music and not has_sfx:
        return (
            f"{voice_in}[voice];"
            f"[voice]{FINAL_LIMITER},{OUTPUT_RESAMPLE}[out]"
        )

    if has_music and not has_sfx:
        return (
            f"{voice_in}[voice0];"
            "[voice0]asplit=2[voice][sc];"
            f"[1:a]{BUS_NORMALIZE},highpass=f=120,lowpass=f=9000,"
            f"volume={float(music_gain_db):g}dB[music];"
            "[music][sc]sidechaincompress=threshold=0.05:ratio=6:attack=20:"
            "release=300:knee=2.8:detection=rms:link=average:level_sc=1[ducked];"
            "[ducked][voice]amix=inputs=2:duration=longest:"
            "dropout_transition=0:normalize=0[mix];"
            f"[mix]{FINAL_LIMITER},{OUTPUT_RESAMPLE}[out]"
        )

    if has_music and has_sfx:
        return (
            f"{voice_in}[voice0];"
            "[voice0]asplit=2[voice][sc];"
            f"[1:a]{BUS_NORMALIZE},highpass=f=120,lowpass=f=9000,"
            f"volume={float(music_gain_db):g}dB[music];"
            "[music][sc]sidechaincompress=threshold=0.05:ratio=6:attack=20:"
            "release=300:knee=2.8:detection=rms:link=average:level_sc=1[ducked];"
            f"[2:a]{BUS_NORMALIZE},volume={float(sfx_gain_db):g}dB,"
            "alimiter=limit=0.5:attack=5:release=50:level=disabled[sfx];"
            "[ducked][voice][sfx]amix=inputs=3:duration=longest:"
            "dropout_transition=0:normalize=0[mix];"
            f"[mix]{FINAL_LIMITER},{OUTPUT_RESAMPLE}[out]"
        )

    # Voice + SFX only: no duck graph, so no asplit is needed.
    return (
        f"{voice_in}[voice];"
        f"[1:a]{BUS_NORMALIZE},volume={float(sfx_gain_db):g}dB,"
        "alimiter=limit=0.5:attack=5:release=50:level=disabled[sfx];"
        "[voice][sfx]amix=inputs=2:duration=longest:"
        "dropout_transition=0:normalize=0[mix];"
        f"[mix]{FINAL_LIMITER},{OUTPUT_RESAMPLE}[out]"
    )


def mix_master(
    voice: str | Path,
    dst: str | Path,
    music: str | Path | None = None,
    sfx: str | Path | None = None,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    true_peak_db: float = DEFAULT_TRUE_PEAK_DB,
    lra: float = DEFAULT_LRA,
    music_gain_db: float = -2.0,
    sfx_gain_db: float = -6.0,
) -> MixResult:
    """Mix voice + ducked music + limited SFX, then two-pass loudnorm.

    The mix graph is intentionally built with ``asplit`` (sidechaincompress
    needs a control input) and ``amix=...:normalize=0`` - the default
    ``normalize=1`` attenuates a 3-input mix by ~9.5 dB, which a later
    loudnorm would then undo by lifting the noise floor.

    Loudnorm runs on the *mixed* file, never on the voice alone, because the
    final ``alimiter`` makes a single-pass voice measurement invalid. Each
    bus is measured separately for reporting only.
    """
    voice_path = Path(voice)
    destination = Path(dst)
    if not voice_path.is_file():
        raise FileNotFoundError(f"Voice track not found: {voice_path}")

    music_path = Path(music) if music is not None else None
    sfx_path = Path(sfx) if sfx is not None else None
    for label, candidate in (("Music", music_path), ("SFX", sfx_path)):
        if candidate is not None and not candidate.is_file():
            raise FileNotFoundError(f"{label} track not found: {candidate}")

    inputs: list[str] = ["-i", str(voice_path)]
    if music_path is not None:
        inputs.extend(["-i", str(music_path)])
    if sfx_path is not None:
        inputs.extend(["-i", str(sfx_path)])

    graph = _mix_filter_complex(
        music_path is not None, sfx_path is not None, music_gain_db, sfx_gain_db
    )

    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, mix_name = tempfile.mkstemp(
        dir=str(destination.parent),
        prefix=f".{destination.stem}.mix.",
        suffix=".wav",
    )
    os.close(fd)
    mix_temp = Path(mix_name)
    mix_duration = 0.0
    try:
        cmd = [
            _ffmpeg_binary(),
            "-hide_banner",
            "-nostats",
            "-y",
            *inputs,
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "2",
            "-c:a",
            "pcm_s24le",
            str(mix_temp),
        ]
        _run(cmd, label="master mix")
        mix_duration = _probe_duration(mix_temp)

        voice_measure = measure_loudness(voice_path)
        music_measure = measure_loudness(music_path) if music_path else None
        sfx_measure = measure_loudness(sfx_path) if sfx_path else None

        # Two-pass loudnorm on the MIXED result produces the final master.
        loudness = normalize_loudness(
            mix_temp,
            destination,
            target_lufs=target_lufs,
            true_peak_db=true_peak_db,
            lra=lra,
            apply_voice_chain=False,
        )
    finally:
        _discard(mix_temp)

    duration = _probe_duration(destination)
    if duration <= 0.0:
        duration = mix_duration or _probe_duration(voice_path)

    return MixResult(
        path=str(destination),
        duration_seconds=duration,
        loudness=loudness,
        voice_lufs=voice_measure.integrated_lufs,
        music_lufs=music_measure.integrated_lufs if music_measure else 0.0,
        sfx_lufs=sfx_measure.integrated_lufs if sfx_measure else 0.0,
    )
