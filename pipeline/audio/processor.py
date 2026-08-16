"""
Unified Audio Processor for PlotFlicks Pipeline.

Combines all audio stages into a single pipeline:
1. TTS Generation (Chatterbox or edge-tts)
2. Audio Post-Processing (normalization, EQ, compression)
3. SFX Mixing (impact, riser, reveal hit)
4. Background Music Ducking

Provides a simple interface: process_audio(text, archetype, duration)
Returns: (audio_path, duration, stages_completed)
"""
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple, Dict

from core.config import PipelineConfig

from pipeline.audio_generator import generate_enhanced_audio
from pipeline.chatterbox_audio_generator import generate_enhanced_chatterbox_audio
from pipeline.audio_sfx_mixer import mix_audio_for_video
from pipeline.background_music_mixer import add_background_music


class AudioProcessor:
    """
    Unified audio processing pipeline for PlotFlicks videos.

    Stages (all configurable via PipelineConfig):
    - TTS generation
    - Audio post-processing (normalization, EQ, compression)
    - SFX mixing (impact, riser, reveal hit)
    - Background music ducking
    """

    def __init__(self, config: PipelineConfig = None):
        self.config = config or PipelineConfig

        # Stage enable/disable from config
        self.enable_tts = True
        self.enable_processing = True
        self.enable_sfx = True
        self.enable_music = getattr(self.config, "use_background_music", True)
        self._music_mood = "tense"

    def process(
        self,
        text: str,
        archetype_name: str,
        duration: float,
        audio_prompt_path: Optional[str] = None,
        music_mood: str = "tense",
    ) -> Tuple[Optional[str], float, Dict[str, bool]]:
        """
        Process full audio pipeline.

        Args:
            text: Script text for TTS
            archetype_name: Story archetype for voice styling
            duration: Target video duration in seconds
            audio_prompt_path: Optional reference audio for voice cloning
            music_mood: Mood for background music selection

        Returns:
            (final_audio_path, actual_duration, stages_completed_dict)
        """
        stages: Dict[str, bool] = {
            "tts": False,
            "processing": False,
            "sfx": False,
            "music": False,
        }
        self._music_mood = music_mood

        # Step 1: TTS Generation
        audio_path = None
        if self.enable_tts:
            audio_path, duration = self._generate_tts(
                text, archetype_name, duration, audio_prompt_path
            )
            stages["tts"] = audio_path is not None

        if not audio_path:
            return None, duration, stages

        # Step 2: Audio Post-Processing
        if self.enable_processing:
            audio_path = self._process_audio(audio_path, duration)
            stages["processing"] = audio_path is not None

        # Step 3: SFX Mixing
        if self.enable_sfx:
            audio_path = self._add_sfx(audio_path, archetype_name, duration)
            stages["sfx"] = True

        # Step 4: Background Music
        if self.enable_music:
            audio_path = self._add_music(audio_path, archetype_name, duration)
            stages["music"] = True

        return audio_path, duration, stages

    def _generate_tts(
        self,
        text: str,
        archetype_name: str,
        duration: float,
        audio_prompt_path: Optional[str],
    ) -> Tuple[Optional[str], float]:
        """Generate TTS audio and return (path, estimated_duration)."""
        use_chatterbox = getattr(self.config, "use_chatterbox", True)
        out_dir = Path(__file__).parent.parent / "output" / "temp"
        out_dir.mkdir(parents=True, exist_ok=True)

        if use_chatterbox:
            output_path = str(
                out_dir / f"chatterbox_{archetype_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
            )
            try:
                duration = generate_enhanced_chatterbox_audio(
                    text, archetype_name, output_path,
                    audio_prompt_path=audio_prompt_path,
                    apply_processing=False,
                )
                return output_path, duration
            except Exception as e:
                print(f"      Chatterbox TTS failed: {e}, falling back to edge-tts")

        # Edge-TTS fallback
        output_path = str(
            out_dir / f"edgetts_{archetype_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
        )
        try:
            duration = generate_enhanced_audio(
                text, archetype_name, output_path, apply_processing=False
            )
            return output_path, duration
        except Exception as e:
            print(f"      edge-TTS also failed: {e}")
            return None, 0.0

    def _process_audio(self, input_path: str, duration: float) -> str:
        """Apply post-processing (normalization, EQ, compression)."""
        output_path = str(
            Path(input_path).parent / f"{Path(input_path).stem}_processed.wav"
        )

        try:
            from pipeline.chatterbox_audio_generator import apply_audio_post_processing
            result = apply_audio_post_processing(input_path, output_path)
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      Audio processing warning: {e}")
        shutil.copy2(input_path, output_path)
        return output_path

    def _add_sfx(self, voiceover_path: str, archetype_name: str, total_duration: float) -> str:
        """Add start impact, tension riser, and reveal hit SFX."""
        output_path = str(
            Path(voiceover_path).parent / f"{Path(voiceover_path).stem}_with_sfx.wav"
        )

        try:
            result = mix_audio_for_video(
                voiceover_path,
                output_path,
                total_duration,
                archetype_name=archetype_name,
            )
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      SFX mixing warning: {e}")
        shutil.copy2(voiceover_path, output_path)
        return voiceover_path

    def _add_music(
        self, voiceover_path: str, archetype: str, duration: float
    ) -> str:
        """Add background music with ducking during speech."""
        output_path = str(
            Path(voiceover_path).parent / f"{Path(voiceover_path).stem}_with_music.wav"
        )

        try:
            result = add_background_music(
                voiceover_path,
                output_path,
                archetype,
                music_volume=getattr(self.config, "background_music_volume", 0.18),
                fade_in=getattr(self.config, "music_fade_in", 0.5),
                fade_out=getattr(self.config, "music_fade_out", 1.2),
                music_mood=self._music_mood,
            )
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      Background music warning: {e}")
        shutil.copy2(voiceover_path, output_path)
        return voiceover_path


# Convenience function for single-call audio processing
def process_audio(
    text: str,
    archetype_name: str,
    duration: float,
    config: PipelineConfig = None,
    audio_prompt_path: Optional[str] = None,
    music_mood: str = "tense",
) -> Tuple[Optional[str], float, Dict[str, bool]]:
    """
    Process full audio pipeline in a single call.

    Args:
        text: Script text for TTS
        archetype_name: Story archetype for voice styling
        duration: Target video duration in seconds
        config: PipelineConfig class (uses defaults if None)
        audio_prompt_path: Optional reference audio for voice cloning
        music_mood: Mood for background music selection

    Returns:
        (final_audio_path, actual_duration, stages_completed_dict)
    """
    processor = AudioProcessor(config)
    return processor.process(
        text, archetype_name, duration, audio_prompt_path, music_mood
    )