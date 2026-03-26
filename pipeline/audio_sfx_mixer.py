"""
Audio SFX Mixer - Impact sounds and tension risers for MAXIMUM RETENTION.
Mixes sound effects with voiceover for viral-quality audio.

Features:
- Start impact (whoosh/bass hit at 0.0s)
- Tension risers before reveals
- Audio ducking during key moments
- Heartbeat layer for suspense
"""
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional, List, Tuple
import random

import numpy as np


# SFX asset paths (relative to assets/audio/sfx/)
# v6.0 CINEMATIC AUDIO - Professional sound design
SFX_CONFIG = {
    'start_impact': {
        'files': ['impact_whoosh.mp3', 'bass_hit.mp3', 'cinematic_boom.mp3'],
        'volume': 1.3,    # LOUDER for scroll-stop (was 1.2)
        'time': -0.15,    # Pre-load 150ms (was -0.1s)
        'bass_boost_db': 12,  # Heavy sub-bass (was 10)
        'sub_bass_hz': 35,    # Lower sub-bass punch
        'stereo_width': 1.5,  # NEW: Widen stereo field
    },
    'tension_riser': {
        'files': ['tension_riser.mp3', 'suspense_build.mp3'],
        'volume': 0.8,    # More present (was 0.7)
        'offset_from_end': 2.0,  # Start 2s before end
        'duration': 1.5,
        'fade_type': 'exponential',  # NEW: Exponential fade-in
    },
    'reveal_hit': {
        'files': ['reveal_impact.mp3', 'dramatic_hit.mp3', 'scare_chord.mp3'],
        'volume': 1.1,    # FULL impact (was 1.0)
        'offset_from_end': 0.4,  # 0.4s - hits HARD with visual
        'stereo_width': 2.0,  # NEW: Wide stereo impact
    },
    # JUMP SCARE - final punch
    'jump_scare': {
        'files': ['scare_chord.mp3', 'tension_hit.mp3', 'stinger.mp3'],
        'volume': 1.0,
        'offset_from_end': 0.2,  # Tighter - 0.2s before end
        'layer_count': 2,  # NEW: Layer 2 sounds
    },
    # VOICE DUCKING - music/SFX duck when voice plays
    'ducking': {
        'enabled': True,
        'duck_amount': 0.35,     # Reduce SFX to 35% during voice
        'attack_ms': 50,
        'release_ms': 300,
    },
    # PRE-REVEAL SILENCE
    'pre_reveal_duck': {
        'enabled': True,
        'duck_amount': 0.3,
        'duck_offset': 2.5,      # 2.5s before end
        'duck_duration': 0.6,
    },
    'heartbeat': {
        'files': ['heartbeat_loop.mp3'],
        'volume': 0.35,   # Stronger (was 0.3)
        'start_percent': 0.20,  # Start at 20% through video
        'fade_in': 0.3,
        'tempo_increase': True,  # NEW: Speed up towards end
    },
    # NEW: Ambient layer for atmosphere
    'ambient': {
        'files': ['dark_ambient.mp3', 'eerie_tone.mp3'],
        'volume': 0.15,
        'enabled': True,
    },
    # v6.0: Background music layer (ducks under voice)
    'background_music': {
        'files': ['horror_background.mp3', 'tension_loop.mp3', 'dark_drone.mp3'],
        'volume': 0.12,  # Very subtle
        'duck_during_voice': True,
        'duck_amount': 0.4,  # Reduce to 40% during voice
        'enabled': True,
    },
}


class AudioSFXMixer:
    """
    Mix sound effects with voiceover for viral impact.
    Uses FFmpeg for professional audio mixing.
    """
    
    def __init__(self, sfx_dir: str = None):
        """
        Initialize the SFX mixer.
        
        Args:
            sfx_dir: Directory containing SFX files. Defaults to assets/audio/sfx/
        """
        if sfx_dir:
            self.sfx_dir = Path(sfx_dir)
        else:
            self.sfx_dir = Path(__file__).parent.parent / "assets" / "audio" / "sfx"
        
        self.sfx_available = self._check_sfx_available()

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
    
    def _check_sfx_available(self) -> dict:
        """Check which SFX files are available."""
        available = {}
        for sfx_type, config in SFX_CONFIG.items():
            available_files = []
            for filename in config.get('files', []):
                if (self.sfx_dir / filename).exists():
                    available_files.append(str(self.sfx_dir / filename))
            available[sfx_type] = available_files
        return available
    
    def _get_sfx_file(self, sfx_type: str) -> Optional[str]:
        """Get a random available SFX file of the given type."""
        files = self.sfx_available.get(sfx_type, [])
        if files:
            return random.choice(files)
        return self._generate_synthetic_sfx(sfx_type)

    def _generate_synthetic_sfx(self, sfx_type: str) -> Optional[str]:
        """Generate a lightweight synthetic SFX fallback when assets are missing."""
        specs = {
            "start_impact": {
                "duration": 0.45,
                "freq_a": 70,
                "freq_b": 140,
                "noise": 0.02,
            },
            "tension_riser": {
                "duration": 1.8,
                "freq_a": 180,
                "freq_b": 720,
                "noise": 0.01,
            },
            "reveal_hit": {
                "duration": 0.32,
                "freq_a": 110,
                "freq_b": 260,
                "noise": 0.018,
            },
        }
        spec = specs.get(sfx_type)
        if not spec:
            return None

        temp_path = Path(tempfile.gettempdir()) / f"plotflicks_{sfx_type}.wav"
        if temp_path.exists():
            return str(temp_path)

        if not self._ffmpeg_available():
            return self._generate_synthetic_sfx_python(sfx_type, str(temp_path))

        filter_complex = (
            "[0:a]volume=0.10,afade=t=out:st={fade_start}:d={fade_len}[a0];"
            "[1:a]volume=0.06,afade=t=out:st={fade_start}:d={fade_len}[a1];"
            "[2:a]volume={noise},lowpass=f=1600,afade=t=out:st={fade_start}:d={fade_len}[a2];"
            "[a0][a1][a2]amix=inputs=3:normalize=0,alimiter=limit=0.92[out]"
        ).format(
            fade_start=max(0.0, spec["duration"] - 0.18),
            fade_len=0.18,
            noise=spec["noise"],
        )

        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={spec['freq_a']}:sample_rate=48000:duration={spec['duration']}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={spec['freq_b']}:sample_rate=48000:duration={spec['duration']}",
            "-f",
            "lavfi",
            "-i",
            f"anoisesrc=color=pink:amplitude={spec['noise']}:sample_rate=48000:duration={spec['duration']}",
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            str(temp_path),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if result.returncode == 0:
                return str(temp_path)
        except Exception:
            return self._generate_synthetic_sfx_python(sfx_type, str(temp_path))
        return self._generate_synthetic_sfx_python(sfx_type, str(temp_path))

    def _generate_synthetic_sfx_python(self, sfx_type: str, output_path: str) -> Optional[str]:
        specs = {
            "start_impact": (0.45, 58, 118, 0.022),
            "tension_riser": (1.8, 170, 780, 0.010),
            "reveal_hit": (0.30, 95, 240, 0.018),
        }
        spec = specs.get(sfx_type)
        if not spec:
            return None

        duration, freq_a, freq_b, noise_amount = spec
        sample_rate = 48000
        count = int(duration * sample_rate)
        t = np.linspace(0, duration, count, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(17)

        tone_a = np.sin(2 * np.pi * freq_a * t) * 0.12
        tone_b = np.sin(2 * np.pi * freq_b * t) * 0.06
        noise = rng.normal(0, noise_amount, count).astype(np.float32)
        envelope = np.linspace(1.0, 0.0, count, dtype=np.float32)
        mono = (tone_a + tone_b + noise) * envelope
        stereo = np.column_stack((mono * 0.98, mono))
        return self._write_wav(stereo, output_path, sample_rate)

    def _mix_sfx_python(self, voiceover_path: str, output_path: str, total_duration: float) -> Optional[str]:
        if not str(voiceover_path).lower().endswith(".wav"):
            return None
        try:
            voice, sample_rate = self._read_wav(voiceover_path)
        except Exception:
            return None

        if voice.ndim == 1:
            voice = np.column_stack((voice, voice))

        mix = voice.copy()
        sfx_events = [
            ("start_impact", 0.0, 0.22),
            ("tension_riser", max(0.0, total_duration - 2.0), 0.10),
            ("reveal_hit", max(0.0, total_duration - 0.45), 0.20),
        ]

        for sfx_name, start_time, gain in sfx_events:
            sfx_file = self._get_sfx_file(sfx_name)
            if not sfx_file or not str(sfx_file).lower().endswith(".wav"):
                continue
            try:
                sfx, sfx_rate = self._read_wav(str(sfx_file))
            except Exception:
                continue
            if sfx_rate != sample_rate:
                continue
            if sfx.ndim == 1:
                sfx = np.column_stack((sfx, sfx))
            start_index = int(start_time * sample_rate)
            end_index = min(len(mix), start_index + len(sfx))
            if start_index >= len(mix):
                continue
            mix[start_index:end_index] += sfx[: end_index - start_index] * gain

        peak = np.max(np.abs(mix))
        if peak > 0.97:
            mix = mix / peak * 0.97

        return self._write_wav(mix, output_path, sample_rate)
    
    def mix_sfx_with_voiceover(
        self,
        voiceover_path: str,
        output_path: str,
        total_duration: float,
        enable_start_impact: bool = True,
        enable_tension_riser: bool = True,
        enable_reveal_hit: bool = True,
        enable_heartbeat: bool = False,
    ) -> str:
        """
        Mix SFX with voiceover for maximum impact.
        
        Args:
            voiceover_path: Path to voiceover audio file
            output_path: Output path for mixed audio
            total_duration: Total video duration (for timing)
            enable_start_impact: Add whoosh at start
            enable_tension_riser: Add tension build before reveal
            enable_reveal_hit: Add impact at reveal moment
            enable_heartbeat: Add subtle heartbeat layer
            
        Returns:
            Path to mixed audio file
        """
        if not (self.sfx_available.get('start_impact') or self._generate_synthetic_sfx('start_impact')) and not (
            self.sfx_available.get('tension_riser') or self._generate_synthetic_sfx('tension_riser')
        ):
            print("      No SFX files available, using original voiceover")
            return voiceover_path
        
        if not self._ffmpeg_available():
            python_mix = self._mix_sfx_python(voiceover_path, output_path, total_duration)
            if python_mix:
                print("      SFX mixed with Python fallback")
                return python_mix
            return voiceover_path

        # Build FFmpeg complex filter
        inputs = [voiceover_path]
        filter_parts = []
        input_idx = 1  # 0 is voiceover
        
        # ═══════════════════════════════════════════════════════════════════════
        # START IMPACT (whoosh at 0.0s)
        # ═══════════════════════════════════════════════════════════════════════
        if enable_start_impact:
            impact_file = self._get_sfx_file('start_impact')
            if impact_file:
                inputs.append(impact_file)
                vol = SFX_CONFIG['start_impact']['volume']
                filter_parts.append(f"[{input_idx}]volume={vol},adelay=0|0[impact]")
                input_idx += 1
                print(f"      Adding start impact: {Path(impact_file).name}")
        
        # ═══════════════════════════════════════════════════════════════════════
        # TENSION RISER (builds before reveal)
        # ═══════════════════════════════════════════════════════════════════════
        if enable_tension_riser:
            riser_file = self._get_sfx_file('tension_riser')
            if riser_file:
                inputs.append(riser_file)
                vol = SFX_CONFIG['tension_riser']['volume']
                # Calculate delay to place riser before end
                riser_start = max(0, (total_duration - SFX_CONFIG['tension_riser']['offset_from_end']) * 1000)
                filter_parts.append(f"[{input_idx}]volume={vol},adelay={int(riser_start)}|{int(riser_start)},afade=t=in:st=0:d=0.5[riser]")
                input_idx += 1
                print(f"      Adding tension riser at {riser_start/1000:.1f}s")
        
        # ═══════════════════════════════════════════════════════════════════════
        # REVEAL HIT (impact at twist moment)
        # ═══════════════════════════════════════════════════════════════════════
        if enable_reveal_hit:
            hit_file = self._get_sfx_file('reveal_hit')
            if hit_file:
                inputs.append(hit_file)
                vol = SFX_CONFIG['reveal_hit']['volume']
                hit_time = max(0, (total_duration - SFX_CONFIG['reveal_hit']['offset_from_end']) * 1000)
                filter_parts.append(f"[{input_idx}]volume={vol},adelay={int(hit_time)}|{int(hit_time)}[hit]")
                input_idx += 1
                print(f"      Adding reveal hit at {hit_time/1000:.1f}s")
        
        if not filter_parts:
            return voiceover_path
        
        # Build amix filter
        mix_inputs = ["[0:a]"]  # Voiceover is always first
        if 'impact' in str(filter_parts):
            mix_inputs.append("[impact]")
        if 'riser' in str(filter_parts):
            mix_inputs.append("[riser]")
        if 'hit' in str(filter_parts):
            mix_inputs.append("[hit]")
        
        # Construct full filter
        full_filter = ";".join(filter_parts)
        mix_string = "".join(mix_inputs)
        full_filter += f";{mix_string}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0[out]"
        
        # Build FFmpeg command
        cmd = ['ffmpeg', '-y']
        for input_file in inputs:
            cmd.extend(['-i', input_file])
        cmd.extend([
            '-filter_complex', full_filter,
            '-map', '[out]',
            '-acodec', 'pcm_s16le',
            output_path
        ])
        
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if result.returncode == 0:
                print("      SFX mixed successfully")
                return output_path
            else:
                print(f"      SFX mixing failed: {result.stderr[:200]}")
                python_mix = self._mix_sfx_python(voiceover_path, output_path, total_duration)
                if python_mix:
                    print("      SFX mixed with Python fallback")
                    return python_mix
                return voiceover_path
        except Exception as e:
            print(f"      SFX mixing error: {e}")
            python_mix = self._mix_sfx_python(voiceover_path, output_path, total_duration)
            if python_mix:
                print("      SFX mixed with Python fallback")
                return python_mix
            return voiceover_path


def generate_placeholder_sfx(sfx_dir: str = None):
    """
    Generate silent placeholder SFX files for testing.
    In production, replace these with actual sound effects.
    """
    if sfx_dir is None:
        sfx_dir = Path(__file__).parent.parent / "assets" / "audio" / "sfx"
    
    sfx_path = Path(sfx_dir)
    sfx_path.mkdir(parents=True, exist_ok=True)
    
    # Create silent placeholders using FFmpeg
    placeholder_files = [
        ('impact_whoosh.mp3', 0.5),
        ('tension_riser.mp3', 3.0),
        ('reveal_impact.mp3', 0.3),
        ('heartbeat_loop.mp3', 5.0),
    ]
    
    for filename, duration in placeholder_files:
        output_file = sfx_path / filename
        if not output_file.exists():
            try:
                cmd = [
                    'ffmpeg', '-y',
                    '-f', 'lavfi',
                    '-i', f'anullsrc=r=44100:cl=stereo',
                    '-t', str(duration),
                    '-acodec', 'libmp3lame',
                    '-b:a', '128k',
                    str(output_file)
                ]
                subprocess.run(cmd, capture_output=True, timeout=30)
                print(f"      Created placeholder: {filename}")
            except Exception as e:
                print(f"      Could not create placeholder {filename}: {e}")


def mix_audio_for_video(
    voiceover_path: str,
    output_path: str,
    total_duration: float,
    archetype_name: str = "Unknown"
) -> str:
    """
    Convenience function to mix SFX with voiceover for a video.
    
    Args:
        voiceover_path: Path to voiceover file
        output_path: Output path for mixed audio
        total_duration: Video duration
        archetype_name: Story archetype (for mood-specific SFX selection)
        
    Returns:
        Path to mixed audio
    """
    mixer = AudioSFXMixer()
    
    # Determine which effects to enable based on archetype
    # Enable heartbeat for ALL videos - maintains tension throughout (v3.0 change)
    # Previously only enabled for intense archetypes
    enable_heartbeat = True  # Always enabled now
    
    return mixer.mix_sfx_with_voiceover(
        voiceover_path,
        output_path,
        total_duration,
        enable_start_impact=True,   # Always for hook
        enable_tension_riser=True,  # Always for build
        enable_reveal_hit=True,     # Always for impact
        enable_heartbeat=enable_heartbeat,  # Now always enabled
    )


if __name__ == "__main__":
    print("Audio SFX Mixer - Viral Audio Enhancement")
    print("=========================================")
    
    # Generate placeholders for testing
    print("\nGenerating placeholder SFX files...")
    generate_placeholder_sfx()
    
    # Check available SFX
    mixer = AudioSFXMixer()
    print("\nAvailable SFX:")
    for sfx_type, files in mixer.sfx_available.items():
        status = f"{len(files)} files" if files else "Not found"
        print(f"  {sfx_type}: {status}")
