"""
Background music mixer for vertical video voiceovers.
Uses FFmpeg sidechain ducking and can fall back to a procedural music bed
when no licensed music assets are available locally.
"""
import random
import shutil
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from core.subprocess_runner import run_checked


def _failure_note(error: Exception) -> str:
    """Short, log-sized description of a failed ffmpeg run (stderr tail when present)."""
    return (getattr(error, "stderr_tail", "") or str(error)).strip()[-200:]


MOOD_ALIASES = {
    "dark": "brooding",
    "dark_cinematic": "tense",
    "confessional": "brooding",
    "urgent": "high_energy",
    "provocative": "high_energy",
    "paranoid": "tense",
    "uplifting": "uplifting",
}


class BackgroundMusicMixer:
    """Mixes voiceover with either local music or a generated cinematic bed."""

    def __init__(self, music_dir: Optional[Path] = None):
        self.music_dir = music_dir or Path(__file__).parent.parent.parent / "assets" / "music"
        self.music_tracks = self._scan_music_library()

    def _ffmpeg_available(self) -> bool:
        return shutil.which("ffmpeg") is not None

    def _write_wav(self, audio: np.ndarray, output_path: str, sample_rate: int = 48000) -> str:
        clipped = np.clip(audio, -1.0, 1.0)
        pcm = (clipped * 32767).astype(np.int16)
        with wave.open(output_path, "wb") as wav_file:
            wav_file.setnchannels(2 if pcm.ndim == 2 else 1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm.tobytes())
        return output_path

    def _read_wav(self, path: str) -> tuple[np.ndarray, int]:
        with wave.open(path, "rb") as wav_file:
            sample_rate = wav_file.getframerate()
            channels = wav_file.getnchannels()
            frames = wav_file.readframes(wav_file.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            audio = audio.reshape(-1, channels)
        return audio, sample_rate

    def _scan_music_library(self) -> dict:
        if not self.music_dir.exists():
            return {}

        tracks = {
            "tense": [],
            "brooding": [],
            "high_energy": [],
            "uplifting": [],
            "ambient": [],
        }

        for ext in ("*.mp3", "*.wav", "*.ogg", "*.m4a", "*.flac"):
            for file in self.music_dir.glob(ext):
                name = file.name.lower()
                if any(keyword in name for keyword in ("hype", "energy", "pulse", "driving", "trailer")):
                    tracks["high_energy"].append(file)
                elif any(keyword in name for keyword in ("uplift", "motivation", "victory", "rise", "hope")):
                    tracks["uplifting"].append(file)
                elif any(keyword in name for keyword in ("dark", "drone", "brood", "ominous", "shadow")):
                    tracks["brooding"].append(file)
                elif any(keyword in name for keyword in ("tense", "suspense", "thrill", "mystery", "creepy")):
                    tracks["tense"].append(file)
                else:
                    tracks["ambient"].append(file)

        return tracks

    def _normalize_mood(self, music_mood: str, archetype: str = "") -> str:
        normalized = MOOD_ALIASES.get((music_mood or "").lower(), (music_mood or "").lower())
        if normalized in self.music_tracks:
            return normalized

        archetype_lower = archetype.lower()
        if any(keyword in archetype_lower for keyword in ("motivation", "switch", "comeback")):
            return "uplifting"
        if any(keyword in archetype_lower for keyword in ("controvers", "shock", "believe")):
            return "high_energy"
        if any(keyword in archetype_lower for keyword in ("psychology", "confession", "commentary")):
            return "brooding"
        return "tense"

    def select_music(self, archetype: str, duration: float, music_mood: str = "tense") -> Optional[Path]:
        mood = self._normalize_mood(music_mood, archetype)
        candidates = list(self.music_tracks.get(mood, []))
        if not candidates:
            for fallback in ("ambient", "brooding", "tense", "high_energy", "uplifting"):
                candidates.extend(self.music_tracks.get(fallback, []))
                if candidates:
                    break
        if not candidates:
            return None
        return random.choice(candidates)

    def _copy_voice_only(self, voice_path: str, output_path: str) -> str:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(voice_path, output_path)
        return output_path

    def provide_bed(self, duration: float, mood: str, output_path: str) -> Optional[Path]:
        """Return a library track that fits the mood, else a generated bed.

        Callers that need a guaranteed music bed (Sideplot) should not have to
        know whether the local library is populated.
        """
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        track = self.select_music("", duration, mood)
        if track is not None:
            shutil.copyfile(track, output_path)
            return Path(output_path)
        self._create_procedural_bed(duration, mood, output_path)
        produced = Path(output_path)
        return produced if produced.is_file() else None

    def _create_procedural_bed(self, duration: float, mood: str, output_path: str) -> Optional[str]:
        if duration <= 0:
            return None

        mood = self._normalize_mood(mood)
        duration = max(duration, 2.0)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        if not self._ffmpeg_available():
            return self._create_procedural_bed_python(duration, mood, output_path)

        mood_filters = {
            "tense": [
                "[0:a]volume=0.08,lowpass=f=200[a0]",
                "[1:a]volume=0.05,lowpass=f=700,afade=t=in:d=1.0[a1]",
                "[2:a]volume=0.025,highpass=f=120,lowpass=f=1400[a2]",
            ],
            "brooding": [
                "[0:a]volume=0.07,lowpass=f=180[a0]",
                "[1:a]volume=0.04,lowpass=f=550,afade=t=in:d=1.2[a1]",
                "[2:a]volume=0.02,highpass=f=100,lowpass=f=900[a2]",
            ],
            "high_energy": [
                "[0:a]volume=0.10,lowpass=f=260[a0]",
                "[1:a]volume=0.08,highpass=f=120,lowpass=f=1200,afade=t=in:d=0.5[a1]",
                "[2:a]volume=0.02,highpass=f=220,lowpass=f=2500[a2]",
            ],
            "uplifting": [
                "[0:a]volume=0.06,lowpass=f=300[a0]",
                "[1:a]volume=0.05,highpass=f=160,lowpass=f=1600,afade=t=in:d=1.0[a1]",
                "[2:a]volume=0.015,highpass=f=180,lowpass=f=2200[a2]",
            ],
        }

        tone_one = 52 if mood in {"tense", "brooding"} else 92
        tone_two = 110 if mood in {"tense", "brooding"} else 184
        noise_color = "brown" if mood in {"tense", "brooding"} else "pink"

        filter_parts = mood_filters.get(mood, mood_filters["tense"])
        filter_complex = ";".join(
            [
                *filter_parts,
                "[a0][a1][a2]amix=inputs=3:normalize=0,highpass=f=30,"
                f"afade=t=out:st={max(0.0, duration - 1.5):.2f}:d=1.5,"
                "loudnorm=I=-29:LRA=10:TP=-3[out]",
            ]
        )

        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone_one}:sample_rate=48000:duration={duration:.2f}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone_two}:sample_rate=48000:duration={duration:.2f}",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=color={noise_color}:amplitude=0.02:sample_rate=48000:duration={duration:.2f}",
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            output_path,
        ]

        try:
            run_checked(cmd, timeout_s=180, label="music bed")
            return output_path
        except Exception as exc:  # SubprocessFailed / SubprocessTimeout degrade to the Python bed, as at HEAD
            print(f"      Warning: ffmpeg music bed failed: {_failure_note(exc)}")
        return self._create_procedural_bed_python(duration, mood, output_path)

    def _create_procedural_bed_python(self, duration: float, mood: str, output_path: str) -> Optional[str]:
        sample_rate = 48000
        count = int(duration * sample_rate)
        if count <= 0:
            return None

        mood = self._normalize_mood(mood)
        t = np.linspace(0, duration, count, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(42)

        if mood in {"tense", "brooding"}:
            tone_a = np.sin(2 * np.pi * 55 * t) * 0.08
            tone_b = np.sin(2 * np.pi * 110 * t) * 0.04
            noise = rng.normal(0, 0.012, count).astype(np.float32)
        elif mood == "high_energy":
            pulse = (np.sin(2 * np.pi * 2.2 * t) > 0).astype(np.float32)
            tone_a = np.sin(2 * np.pi * 92 * t) * 0.08 * (0.55 + pulse * 0.45)
            tone_b = np.sin(2 * np.pi * 184 * t) * 0.05
            noise = rng.normal(0, 0.008, count).astype(np.float32)
        else:
            tone_a = np.sin(2 * np.pi * 146 * t) * 0.05
            tone_b = np.sin(2 * np.pi * 220 * t) * 0.035
            noise = rng.normal(0, 0.006, count).astype(np.float32)

        fade_in_samples = int(sample_rate * 0.8)
        fade_out_samples = int(sample_rate * 1.2)
        envelope = np.ones(count, dtype=np.float32)
        if fade_in_samples > 0:
            envelope[:fade_in_samples] = np.linspace(0.0, 1.0, fade_in_samples, dtype=np.float32)
        if fade_out_samples > 0:
            envelope[-fade_out_samples:] *= np.linspace(1.0, 0.0, fade_out_samples, dtype=np.float32)

        mono = (tone_a + tone_b + noise) * envelope
        stereo = np.column_stack((mono * 0.95, mono))
        return self._write_wav(stereo, output_path, sample_rate)

    def _mix_audio_with_music_python(self, voice_path: str, music_path: str, output_path: str, music_volume: float) -> Optional[str]:
        if not str(voice_path).lower().endswith(".wav") or not str(music_path).lower().endswith(".wav"):
            return None
        try:
            voice, sample_rate = self._read_wav(voice_path)
            music, music_rate = self._read_wav(music_path)
        except Exception:
            return None

        if sample_rate != music_rate:
            return None

        if voice.ndim == 1:
            voice = np.column_stack((voice, voice))
        if music.ndim == 1:
            music = np.column_stack((music, music))

        if len(music) < len(voice):
            repeats = int(np.ceil(len(voice) / max(len(music), 1)))
            music = np.tile(music, (repeats, 1))
        music = music[: len(voice)]
        voice = voice[: len(music)]

        envelope = np.mean(np.abs(voice), axis=1)
        window = max(1, sample_rate // 22)
        kernel = np.ones(window, dtype=np.float32) / window
        smoothed = np.convolve(envelope, kernel, mode="same")
        duck = 1.0 - np.clip(smoothed * 7.5, 0.0, 0.62)
        duck = duck[:, None]

        mixed = voice + (music * music_volume * duck)
        peak = np.max(np.abs(mixed))
        if peak > 0.97:
            mixed = mixed / peak * 0.97

        return self._write_wav(mixed, output_path, sample_rate)

    def mix_audio_with_music(
        self,
        voice_path: str,
        output_path: str,
        archetype: str,
        music_mood: str = "tense",
        music_volume: float = 0.18,
        fade_in: float = 0.5,
        fade_out: float = 1.2,
        duck_during_speech: bool = True,
    ) -> str:
        if not Path(voice_path).exists():
            print(f"      Warning: Voice track missing for music mix: {voice_path}")
            return output_path

        try:
            from moviepy.audio.io.AudioFileClip import AudioFileClip

            voice_clip = AudioFileClip(voice_path)
            voice_duration = float(voice_clip.duration)
            voice_clip.close()
        except Exception as exc:
            print(f"      Warning: Could not read voice duration for music mix: {exc}")
            return self._copy_voice_only(voice_path, output_path)

        selected_music = self.select_music(archetype, voice_duration, music_mood)
        temp_generated_music = None

        if selected_music is None:
            temp_generated_music = str(Path(output_path).with_suffix(".musicbed.wav"))
            selected_music = self._create_procedural_bed(voice_duration, music_mood, temp_generated_music)

        if selected_music is None:
            print("      Warning: Background music unavailable, using voice-only audio")
            return self._copy_voice_only(voice_path, output_path)

        fade_out_start = max(0.0, voice_duration - fade_out)
        duck_ratio = "10" if duck_during_speech else "1"
        duck_release = "280" if duck_during_speech else "20"

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        filter_complex = (
            "[0:a]aresample=48000,highpass=f=70,"
            "acompressor=threshold=-18dB:ratio=3.2:attack=5:release=70[voice];"
            "[1:a]aresample=48000,atrim=duration={duration},"
            "afade=t=in:d={fade_in},"
            "afade=t=out:st={fade_out_start}:d={fade_out},"
            "volume={music_volume}[music];"
            "[music][voice]sidechaincompress=threshold=0.04:ratio={duck_ratio}:attack=25:release={duck_release}[ducked];"
            "[voice][ducked]amix=inputs=2:weights='1 1':normalize=0,"
            "alimiter=limit=0.96,"
            "loudnorm=I=-13:LRA=6:TP=-1[out]"
        ).format(
            duration=f"{voice_duration:.2f}",
            fade_in=f"{max(0.0, fade_in):.2f}",
            fade_out_start=f"{fade_out_start:.2f}",
            fade_out=f"{max(0.0, fade_out):.2f}",
            music_volume=f"{music_volume:.3f}",
            duck_ratio=duck_ratio,
            duck_release=duck_release,
        )

        if self._ffmpeg_available():
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                voice_path,
                "-stream_loop",
                "-1",
                "-i",
                str(selected_music),
                "-filter_complex",
                filter_complex,
                "-map",
                "[out]",
                "-c:a",
                "pcm_s16le",
                output_path,
            ]
        else:
            cmd = None

        try:
            if cmd is not None:
                try:
                    run_checked(cmd, timeout_s=240, label="music mix")
                except Exception as exc:  # SubprocessFailed / SubprocessTimeout: fall through to the Python mix, as at HEAD
                    print(f"      Warning: Background music mixing failed: {_failure_note(exc)}")
                else:
                    music_name = Path(selected_music).name if isinstance(selected_music, (str, Path)) else "procedural bed"
                    print(f"      Background music mixed: {music_name}")
                    return output_path
            python_mix = self._mix_audio_with_music_python(voice_path, str(selected_music), output_path, music_volume)
            if python_mix:
                print("      Background music mixed with Python fallback")
                return python_mix
        except Exception as exc:
            print(f"      Warning: Background music mixing failed: {exc}")
        finally:
            if temp_generated_music:
                Path(temp_generated_music).unlink(missing_ok=True)

        return self._copy_voice_only(voice_path, output_path)


def add_background_music(
    voice_path: str,
    output_path: str,
    archetype: str,
    music_volume: float = 0.18,
    fade_in: float = 0.5,
    fade_out: float = 1.2,
    music_mood: str = "tense",
) -> str:
    mixer = BackgroundMusicMixer()
    return mixer.mix_audio_with_music(
        voice_path,
        output_path,
        archetype,
        music_mood=music_mood,
        music_volume=music_volume,
        fade_in=fade_in,
        fade_out=fade_out,
    )
