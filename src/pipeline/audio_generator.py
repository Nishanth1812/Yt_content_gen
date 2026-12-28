"""
Enhanced Audio Generator with voice processing and ambient mixing.
Generates professional voiceovers for YouTube Shorts.
"""
import asyncio
import os
import shutil
from pathlib import Path

from core.subprocess_runner import run_checked, SubprocessFailed, SubprocessTimeout
from pipeline.text_cleanup import preprocess_script_for_drama


# Voice mapping for different archetypes with style options
# v7.0: TIGHTER RATES - kept within +/-3% for natural pacing while maintaining emotion
VOICE_PROFILES = {
    "Unsettling Mystery": {"voice": "en-US-ChristopherNeural", "rate": "-3%", "pitch": "-3Hz"},
    "Reddit Confession": {"voice": "en-US-EricNeural", "rate": "-1%", "pitch": "-2Hz"},
    "Dark Psychology": {"voice": "en-US-AndrewNeural", "rate": "-2%", "pitch": "-2Hz"},
    "Shocking Reveal": {"voice": "en-US-RogerNeural", "rate": "+2%", "pitch": "+1Hz"},
    "Controversial Take": {"voice": "en-US-GuyNeural", "rate": "+2%", "pitch": "-1Hz"},
    "Social Commentary": {"voice": "en-US-AriaNeural", "rate": "-1%", "pitch": "+0Hz"},
    "Motivational Switch": {"voice": "en-US-ChristopherNeural", "rate": "+1%", "pitch": "+2Hz"},
    "You Won't Believe This": {"voice": "en-US-SteffanNeural", "rate": "+3%", "pitch": "+0Hz"},
    "Conspiracy Spiral": {"voice": "en-US-EricNeural", "rate": "-3%", "pitch": "-3Hz"},
    "Creepy Personal Story": {"voice": "en-US-MichelleNeural", "rate": "-3%", "pitch": "-1Hz"},
}

DEFAULT_PROFILE = {
    "voice": "en-US-ChristopherNeural",
    "rate": "-2%",
    "pitch": "-2Hz",
}


async def _generate_audio_async(
    text: str, 
    voice: str, 
    rate: str,
    pitch: str,
    output_path: str
) -> float:
    """
    Generate audio using edge-tts with voice styling.
    Returns duration in seconds.
    """
    # Create communicate object with SSML-like rate and pitch
    import edge_tts

    communicate = edge_tts.Communicate(
        text, 
        voice,
        rate=rate,
        pitch=pitch,
    )
    await communicate.save(output_path)
    
    # Get audio duration using moviepy
    try:
        from moviepy.audio.io.AudioFileClip import AudioFileClip
        audioclip = AudioFileClip(output_path)
        duration = audioclip.duration
        audioclip.close()
    except Exception as e:
        print(f"      Warning: Could not determine audio duration: {e}")
        # Fallback: estimate ~12 chars per second for slowed speech
        duration = len(text) / 10.0
    
    return duration


def generate_audio(text: str, archetype_name: str, output_path: str) -> float:
    """
    Generate enhanced voiceover audio with archetype-specific styling.
    
    Args:
        text: Script to convert to speech
        archetype_name: Story archetype for voice selection
        output_path: Path to save audio file
        
    Returns:
        Duration of generated audio in seconds
    """
    # Get voice profile for archetype
    profile = VOICE_PROFILES.get(archetype_name, DEFAULT_PROFILE)
    # Keep a natural, provider-supported default while allowing a user-owned
    # voice choice in .env without modifying code. The cache key includes
    # these values so voice changes never reuse stale audio.
    voice = os.getenv("PLOTFLICKS_TTS_VOICE", profile["voice"]).strip() or profile["voice"]
    rate = os.getenv("PLOTFLICKS_TTS_RATE", profile["rate"]).strip() or profile["rate"]
    pitch = os.getenv("PLOTFLICKS_TTS_PITCH", profile["pitch"]).strip() or profile["pitch"]
    
    # Preprocess text for dramatic effect
    processed_text = preprocess_script_for_drama(text)
    
    print(f"      Voice: {voice} | Rate: {rate} | Pitch: {pitch}")
    
    # Ensure output directory exists
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
    try:
        duration = asyncio.run(
            _generate_audio_async(processed_text, voice, rate, pitch, output_path)
        )
        return duration
    except Exception as e:
        print(f"      Error generating audio: {e}")
        raise e


def apply_audio_processing(input_path: str, output_path: str) -> str:
    """
    Apply audio post-processing for professional sound.
    Uses ffmpeg for normalization and EQ.
    
    Args:
        input_path: Path to raw audio
        output_path: Path for processed audio
        
    Returns:
        Path to processed audio
    """
    
    try:
        # FFmpeg command for:
        # 1. Loudness normalization to -14 LUFS (YouTube standard)
        # 2. Add slight high-pass filter to remove rumble
        # 3. Add gentle compression for consistent volume
        cmd = [
            'ffmpeg', '-y', '-i', input_path,
            '-af', (
                'highpass=f=80,'  # Remove low rumble
                'acompressor=threshold=-20dB:ratio=3:attack=5:release=100,'  # Gentle compression
                'loudnorm=I=-14:LRA=7:TP=-2'  # YouTube loudness standard
            ),
            '-ar', '48000',
            '-ac', '2',
            '-acodec', 'pcm_s16le',
            output_path
        ]
        
        # run_checked raises SubprocessFailed / SubprocessTimeout (re-raised below)
        # instead of returning a non-zero result, so a failed ffmpeg pass is no
        # longer silently replaced by the unprocessed audio.
        run_checked(cmd, timeout_s=60, label="audio processing")
        return output_path

    except (SubprocessFailed, SubprocessTimeout):
        raise
    except Exception as e:
        print(f"      Warning: Could not process audio ({e}), using original")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(input_path, output_path)
        return output_path


def generate_enhanced_audio(
    text: str, 
    archetype_name: str, 
    output_path: str,
    apply_processing: bool = True
) -> float:
    """
    Generate and optionally process voiceover audio.
    
    Args:
        text: Script to convert
        archetype_name: Archetype for voice styling
        output_path: Final output path
        apply_processing: Whether to apply post-processing
        
    Returns:
        Audio duration in seconds
    """
    if apply_processing:
        # Generate to temp file first
        temp_path = str(Path(output_path).with_suffix('.temp.mp3'))
        try:
            duration = generate_audio(text, archetype_name, temp_path)

            # Apply processing
            apply_audio_processing(temp_path, output_path)
        finally:
            # Remove the raw take even when processing raises.
            try:
                Path(temp_path).unlink(missing_ok=True)
            except Exception:
                pass

        return duration
    else:
        return generate_audio(text, archetype_name, output_path)
