import asyncio
import edge_tts
from pathlib import Path

# Voice mapping for different archetypes
VOICE_MAPPING = {
    "The Watcher": "en-US-ChristopherNeural",  # Deep, serious male
    "The Loop": "en-US-EricNeural",           # Calm, slightly robotic male
    "The Door": "en-US-GuyNeural",            # Standard male narrator
    "The Mirror": "en-US-MichelleNeural",     # Soft, eerie female
    "The Message": "en-US-RogerNeural",       # Older, raspy male
    "The Visitor": "en-US-SteffanNeural",     # Intense male
    "The Sound": "en-US-AnaNeural",           # Child-like female (creepy)
    "The Memory": "en-US-ChristopherNeural",  # Nostalgic male
    "The Empty Room": "en-US-EricNeural",     # Hollow male
    "The Following": "en-US-GuyNeural",       # Urgent male
    "The Glitch": "en-US-EricNeural",         # Digital/Robotic
    "The Shadow": "en-US-ChristopherNeural",  # Dark male
}

DEFAULT_VOICE = "en-US-ChristopherNeural"

async def _generate_audio_async(text: str, voice: str, output_path: str) -> float:
    """
    Generates audio using edge-tts and returns the duration in seconds.
    """
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_path)
    
    # Calculate duration (approximate or use a library if needed, 
    # but for now we rely on the file being created)
    # To get exact duration without extra heavy libs like librosa/pydub, 
    # we can use moviepy since we already have it.
    try:
        from moviepy.audio.io.AudioFileClip import AudioFileClip
        audioclip = AudioFileClip(output_path)
        duration = audioclip.duration
        audioclip.close()
    except Exception as e:
        print(f"Warning: Could not determine exact audio duration: {e}")
        # Fallback estimate: ~15 chars per second? No, that's too rough.
        # Let's just assume 15s if we fail, or try to read file size.
        duration = 15.0
    
    return duration

def generate_audio(text: str, archetype_name: str, output_path: str) -> float:
    """
    Wrapper to run async generation synchronously.
    Returns the duration of the generated audio in seconds.
    """
    voice = VOICE_MAPPING.get(archetype_name, DEFAULT_VOICE)
    
    # Ensure directory exists
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
    try:
        duration = asyncio.run(_generate_audio_async(text, voice, output_path))
        return duration
    except Exception as e:
        print(f"Error generating audio: {e}")
        raise e
