"""ClipNova voiceover — edge-tts synthesis and audio mixing helpers.

Synthesizes the commentary script into an MP3 with edge-tts, then mixes the
voiceover over the clip's own (ducked) game audio for a reaction-video feel.
"""

import asyncio
import shutil
from core.subprocess_runner import run_checked
import tempfile
from pathlib import Path


def synthesize_voiceover(
    text: str,
    output_path: Path,
    voice: str = "en-US-ChristopherNeural",
    rate: str = "+5%",
    timeout_seconds: float = 60.0,
) -> float:
    """Synthesize ``text`` into speech audio at ``output_path`` via edge-tts.

    Returns the audio duration in seconds, or 0.0 when synthesis fails or
    times out.
    """
    import edge_tts

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    async def _save() -> None:
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        await asyncio.wait_for(
            communicate.save(str(output_path)),
            timeout=timeout_seconds,
        )

    try:
        asyncio.run(_save())
    except asyncio.TimeoutError:
        print(
            f"      Warning: Voiceover synthesis timed out after "
            f"{timeout_seconds:.0f}s; continuing without voiceover"
        )
        return 0.0
    except Exception as exc:
        print(f"      Warning: Voiceover synthesis failed: {exc}")
        return 0.0

    duration = 0.0
    try:
        from moviepy.audio.io.AudioFileClip import AudioFileClip

        with AudioFileClip(str(output_path)) as clip:
            duration = clip.duration
    except Exception:
        duration = max(2.0, len(text.split()) / 3.0)
    return duration


def build_mixed_audio(
    voiceover_path: Path,
    game_audio,
    game_volume: float = 0.25,
    voice_volume: float = 1.0,
):
    """Return a moviepy AudioClip mixing voiceover over ducked game audio.

    Args:
        voiceover_path: Path to the synthesized commentary MP3.
        game_audio: The source clip's original AudioClip (or None).
        game_volume: Multiplier applied to the game audio (ducking).
        voice_volume: Multiplier applied to the voiceover.

    Returns:
        A composite AudioClip, or just the game audio (or None) when no
        voiceover file exists.
    """
    from moviepy.audio.io.AudioFileClip import AudioFileClip

    voiceover_path = Path(voiceover_path)
    if not voiceover_path.exists():
        return game_audio

    voiceover = AudioFileClip(str(voiceover_path)).volumex(voice_volume)
    if game_audio is None:
        return voiceover

    game = game_audio.volumex(game_volume)

    if hasattr(voiceover, "set_duration") and game.duration is not None:
        voiceover = voiceover.set_duration(min(voiceover.duration, game.duration))

    try:
        from moviepy.audio.AudioClip import CompositeAudioClip

        return CompositeAudioClip([game, voiceover])
    except Exception:
        return game


def mix_audio_files(
    game_audio_path: Path,
    voiceover_path: Path | None,
    output_path: Path,
    game_volume: float = 0.25,
    voice_volume: float = 1.0,
) -> bool:
    """Mix ducked game audio with a voiceover into ``output_path`` via ffmpeg.

    Returns True on success. This avoids moviepy's temp-audio locking bug on
    Windows (WinError 32 on ``TEMP_MPY_wvf_snd.mp4``) by doing the mix with a
    single ffmpeg process and writing a standalone audio file.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    game_audio_path = Path(game_audio_path)
    voiceover_path = Path(voiceover_path) if voiceover_path else None
    if not game_audio_path.exists() or voiceover_path is None or not voiceover_path.exists():
        return False
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH")

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found on PATH")
    for source in (game_audio_path, voiceover_path):
        probe = run_checked(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries",
             "stream=index", "-of", "csv=p=0", str(source)],
            timeout_s=300, label="audio probe",
        )
        if not probe.stdout.strip():
            return False

    with tempfile.TemporaryDirectory(dir=output_path.parent) as temp_dir:
        game_wav = Path(temp_dir) / "game.wav"
        voice_wav = Path(temp_dir) / "voice.wav"

        def _to_wav(source: Path, target: Path) -> bool:
            run_checked(
                [
                    ffmpeg,
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(source),
                    "-vn",
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(target),
                ],
                timeout_s=300, label="audio decode",
            )
            return True

        if not _to_wav(game_audio_path, game_wav):
            return False
        if not _to_wav(voiceover_path, voice_wav):
            return False

        output_path.unlink(missing_ok=True)
        try:
            run_checked(
                [
                    ffmpeg,
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(game_wav),
                    "-i",
                    str(voice_wav),
                    "-filter_complex",
                    (
                        f"[0:a]volume={game_volume:.2f}[g];"
                        f"[1:a]volume={voice_volume:.2f}[v];"
                        f"[g][v]amix=inputs=2:duration=first:dropout_transition=0[a]"
                    ),
                    "-map",
                    "[a]",
                    "-acodec",
                    "libmp3lame",
                    "-q:a",
                    "2",
                    str(output_path),
                ],
                timeout_s=300, label="audio mix",
            )
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise RuntimeError("ffmpeg did not produce a nonempty audio mix")
        except BaseException:
            output_path.unlink(missing_ok=True)
            raise
    return output_path.exists()
