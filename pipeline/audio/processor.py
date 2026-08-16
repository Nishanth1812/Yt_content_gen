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
import asyncio
import os
import tempfile
from pathlib import Path
from typing import Optional, Tuple, Dict, Any

from core.config import PipelineConfig
from core.constraints import ContentConstraints
from core.archetypes import StoryArchetype

# Import audio generation modules
from pipeline.audio_generator import generate_enhanced_audio, generate_audio
from pipeline.chatterbox_audio_generator import (
    generate_enhanced_chatterbox_audio,
    generate_chatterbox_audio,
    ChatterboxAudioGenerator,
)
from pipeline.audio_sfx_mixer import mix_audio_for_video, AudioSFXMixer
from pipeline.background_music_mixer import add_background_music, BackgroundMusicMixer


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
        self.config = config or PipelineConfig()
        
        # Stage enable/disable from config
        self.enable_tts = True
        self.enable_processing = self.config.use_chatterbox or True  # Always process
        self.enable_sfx = True
        self.enable_music = getattr(self.config, "use_background_music", True)
    
    def process(
        self,
        text: str,
        archetype_name: str,
        duration: float,
        audio_prompt_path: Optional[str] = None,
    ) -> Tuple[Optional[str], float, Dict[str, bool]]:
        """
        Process full audio pipeline.
        
        Args:
            text: Script text for TTS
            archetype_name: Story archetype for voice styling
            duration: Target video duration in seconds
            audio_prompt_path: Optional reference audio for voice cloning
            
        Returns:
            (final_audio_path, actual_duration, stages_completed_dict)
        """
        stages: Dict[str, bool] = {
            "tts": False,
            "processing": False,
            "sfx": False,
            "music": False,
        }
        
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
            stages["processing"] = True
        
        # Step 3: SFX Mixing
        if self.enable_sfx:
            audio_path = self._add_sfx(audio_path, duration)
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
        from core.config import PipelineConfig as PC
        
        use_chatterbox = getattr(PC, "use_chatterbox", True)
        
        if use_chatterbox:
            output_path = str(
                Path(__file__).parent.parent / "output" / "temp" 
                / f"chatterbox_{archetype_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
            )
            try:
                duration = generate_enhanced_chatterbox_audio(
                    text, archetype_name, output_path,
                    apply_processing=False,
                )
                return output_path, duration
            except Exception as e:
                print(f"      Chatterbox TTS failed: {e}, falling back to edge-tts")
                # Fall through to edge-tts
        
        # Edge-TTS fallback
        output_path = str(
            Path(__file__).parent.parent / "output" / "temp" 
            / f"edgetts_{archetype_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
        )
        try:
            from pipeline.audio_generator import generate_enhanced_audio as edge_generate
            duration = edge_generate(text, archetype_name, output_path, apply_processing=False)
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
            return result
        except Exception as e:
            print(f"      Audio processing warning: {e}")
            # Copy original if processing fails
        shutil.copy2(input_path, output_path)
        return output_path
    
    def _add_sfx(self, voiceover_path: str, total_duration: float) -> str:
        """Add start impact, tension riser, and reveal hit SFX."""
        output_path = str(
            Path(voiceover_path).parent / f"{Path(voiceover_path).stem}_with_sfx.wav"
        )
        
        try:
            result = mix_audio_for_video(
                voiceover_path,
                output_path,
                total_duration,
                archetype_name="Unknown",  # TODO: pass archetype
            )
            return result if result else voiceover_path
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
                music_mood=getattr(self, "_get_music_mood", lambda: "tense")(),
            )
            return result if result else voiceover_path
        except Exception as e:
            print(f"      Background music warning: {e}")
            shutil.copy2(voiceover_path, output_path)
            return voiceover_path
    
    def _get_music_mood(self) -> str:
        """Get mood for music selection - to be called from context."""
        # This is a placeholder; in practice, mood comes from story archetype
        return "tense"


# Convenience function for single-call audio processing
def process_audio(
    text: str,
    archetype_name: str,
    duration: float,
    config: PipelineConfig = None,
    audio_prompt_path: Optional[str] = None,
) -> Tuple[Optional[str], float, Dict[str, bool]]:
    """
    Process full audio pipeline in a single call.
    
    Args:
        text: Script text for TTS
        archetype_name: Story archetype for voice styling
        duration: Target video duration in seconds
        config: PipelineConfig instance (uses defaults if None)
        audio_prompt_path: Optional reference audio for voice cloning
        
    Returns:
        (final_audio_path, actual_duration, stages_completed_dict)
    """
    processor = AudioProcessor(config)
    return processor.process(
        text, archetype_name, duration, audio_prompt_path
    )