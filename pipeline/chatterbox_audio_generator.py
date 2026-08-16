"""
Chatterbox TTS Audio Generator - High-quality voice synthesis with CPU support.
Uses Chatterbox Turbo TTS model with automatic fallback to edge-tts.
"""
import asyncio
import contextlib
import io
import logging
import os
import shutil
import warnings
from pathlib import Path
from typing import Optional, Tuple
import tempfile

os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "true")

# Suppress deprecation warnings from torch/transformers (these are from Chatterbox dependencies)
warnings.filterwarnings("ignore", message=".*torch.backends.cuda.sdp_kernel.*")
warnings.filterwarnings("ignore", message=".*past_key_values.*tuple of tuples.*")
warnings.filterwarnings("ignore", message=".*scaled_dot_product_attention.*")
warnings.filterwarnings("ignore", category=FutureWarning, module="torch")
warnings.filterwarnings("ignore", category=UserWarning, module="transformers")
warnings.filterwarnings("ignore", category=FutureWarning, module="transformers")

logging.getLogger("transformers").setLevel(logging.ERROR)
logging.getLogger("torch").setLevel(logging.ERROR)
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)


@contextlib.contextmanager
def _quiet_third_party_output():
    """Silence noisy library stdout/stderr while keeping our own status prints."""
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        yield


# Voice profiles mapping archetypes to voice characteristics
# v6.0: EMOTIONAL HUMAN-LIKE VOICE (higher exaggeration = more expressive)
VOICE_PROFILES = {
    "Unsettling Mystery": {"style": "suspenseful", "exaggeration": 0.48, "cfg_weight": 0.52},
    "Reddit Confession": {"style": "confessional", "exaggeration": 0.52, "cfg_weight": 0.52},
    "Dark Psychology": {"style": "measured", "exaggeration": 0.43, "cfg_weight": 0.50},
    "Shocking Reveal": {"style": "urgent", "exaggeration": 0.58, "cfg_weight": 0.56},
    "Controversial Take": {"style": "assertive", "exaggeration": 0.50, "cfg_weight": 0.52},
    "Social Commentary": {"style": "reflective", "exaggeration": 0.44, "cfg_weight": 0.49},
    "Motivational Switch": {"style": "determined", "exaggeration": 0.54, "cfg_weight": 0.55},
    "You Won't Believe This": {"style": "urgent", "exaggeration": 0.60, "cfg_weight": 0.58},
    "Conspiracy Spiral": {"style": "paranoid", "exaggeration": 0.56, "cfg_weight": 0.55},
    "Creepy Personal Story": {"style": "eerie", "exaggeration": 0.50, "cfg_weight": 0.52},
}

DEFAULT_PROFILE = {
    "style": "narrator",
    "exaggeration": 0.50,  # Expressive storytelling
    "cfg_weight": 0.5,
}


class ChatterboxAudioGenerator:
    """
    High-quality TTS using Chatterbox Turbo with CPU support.
    Automatically falls back to edge-tts if Chatterbox is unavailable.
    """
    
    def __init__(self, device: str = "cpu"):
        """
        Initialize the Chatterbox audio generator.
        
        Args:
            device: Device to run on ('cpu' or 'cuda')
        """
        self.device = device
        self.model = None
        self.model_loaded = False
        self.use_fallback = False
        
    def _load_model(self) -> bool:
        """Load the Chatterbox Turbo model. Returns True if successful."""
        if self.model_loaded:
            return True
            
        try:
            import torch
            from chatterbox.tts import ChatterboxTTS
            try:
                from transformers.utils import logging as transformers_logging
                transformers_logging.set_verbosity_error()
                transformers_logging.disable_progress_bar()
            except Exception:
                pass
            
            print(f"      Loading Chatterbox TTS on {self.device}...")
            
            # Force CPU mode
            if self.device == "cpu":
                torch.set_default_device("cpu")
            
            with _quiet_third_party_output():
                try:
                    self.model = ChatterboxTTS.from_pretrained(
                        device=self.device,
                        attn_implementation="eager",
                    )
                except TypeError:
                    self.model = ChatterboxTTS.from_pretrained(device=self.device)
            self.model_loaded = True
            print("      Chatterbox TTS loaded successfully")
            return True
            
        except ImportError as e:
            print(f"      Warning: Chatterbox not installed: {e}")
            self.use_fallback = True
            return False
        except Exception as e:
            print(f"      Warning: Chatterbox load failed: {e}")
            self.use_fallback = True
            return False
    
    def _strip_paralinguistic_tags(self, text: str) -> str:
        """
        Comprehensively strip ALL production/stage direction markers from text.
        
        This is a safety net to catch any markers that slip through story generation.
        Removes markers that would be spoken literally by TTS engines:
        - [SFX: ...], [SCENE: ...], [SOUND: ...], [MUSIC: ...]
        - (whispering), (screaming), (pause), (beat)
        - *footsteps*, *door creaks*, *action descriptions*
        - [PAUSE], [BEAT], [character actions]
        """
        import re
        
        if not text:
            return text
        
        result = text.strip()
        
        # ═══════════════════════════════════════════════════════════════════════
        # BRACKETED MARKERS [...]
        # ═══════════════════════════════════════════════════════════════════════
        # Sound effects: [SFX: door creaking], [SOUND: thunder], [AUDIO: static]
        result = re.sub(r'\[(?:SFX|SOUND|AUDIO|MUSIC|SCORE|AMBIENCE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
        
        # Scene/setting directions: [SCENE: dark room], [SETTING: bedroom]
        result = re.sub(r'\[(?:SCENE|SETTING|INT|EXT|LOCATION|CUT TO|FADE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
        
        # Paralinguistic markers: [laugh], [gasp], [pause], [beat], [silence]
        result = re.sub(r'\[(?:laugh|chuckle|cough|sigh|gasp|whisper|yawn|cry|sob|scream|shout|pause|beat|silence|breathing|footsteps|door|creak|knock|thud|crash|static|wind|rain)\]\s*', '', result, flags=re.IGNORECASE)
        
        # Generic bracketed markers (limited length to preserve legitimate content)
        result = re.sub(r'\[[^\]]{1,50}\]\s*', '', result, flags=re.IGNORECASE)
        
        # ═══════════════════════════════════════════════════════════════════════
        # PARENTHESIZED MARKERS (...)
        # ═══════════════════════════════════════════════════════════════════════
        # Voice directions: (whispering), (screaming), (softly), (urgently)
        result = re.sub(r'\((?:whispering|whispered|whisper|screaming|shouting|quietly|softly|urgently|trembling|crying|sobbing|laughing|pause|beat|silence|long pause|dramatic pause|under breath|to self|V\.O\.|voiceover)\)', '', result, flags=re.IGNORECASE)
        
        # ═══════════════════════════════════════════════════════════════════════
        # ASTERISK-WRAPPED MARKERS *...*
        # ═══════════════════════════════════════════════════════════════════════
        # Action markers: *footsteps*, *door creaks*, *lights flicker*
        result = re.sub(r'\*[^*]{1,40}\*\s*', '', result)
        
        # ═══════════════════════════════════════════════════════════════════════
        # CLEANUP
        # ═══════════════════════════════════════════════════════════════════════
        # Remove double spaces
        result = re.sub(r'\s{2,}', ' ', result)
        
        # Remove orphaned punctuation at start
        result = re.sub(r'^[\s,;:]+', '', result)
        
        return result.strip()
    
    def _preprocess_for_drama(self, text: str) -> str:
        """Add dramatic pauses using punctuation."""
        import re
        
        pause_words = [
            'then', 'suddenly', 'but', 'however', 'realized', 'saw', 'heard',
            'noticed', 'felt', 'knew', 'understood', 'watched', 'waited'
        ]
        
        result = text
        
        for word in pause_words:
            pattern = rf'\b({word})\s+(?=[a-zA-Z])'
            result = re.sub(pattern, r'\1... ', result, flags=re.IGNORECASE)
        
        # Clean up multiple ellipsis
        result = re.sub(r'\.{4,}', '...', result)
        result = re.sub(r'\.\s*\.', '.', result)
        
        return result
    
    def generate_with_chatterbox(
        self,
        text: str,
        archetype_name: str,
        output_path: str,
        audio_prompt_path: Optional[str] = None
    ) -> Tuple[bool, float]:
        """
        Generate audio using Chatterbox TTS.
        
        Args:
            text: Script to convert to speech
            archetype_name: Story archetype for voice styling
            output_path: Path to save audio file
            audio_prompt_path: Optional reference audio for voice cloning
            
        Returns:
            Tuple of (success, duration_seconds)
        """
        if not self._load_model():
            return False, 0.0
        
        try:
            import torch
            import torchaudio as ta
            
            # Get voice profile
            profile = VOICE_PROFILES.get(archetype_name, DEFAULT_PROFILE)
            
            # Preprocess text - strip any paralinguistic markers for TTS compatibility
            processed_text = self._strip_paralinguistic_tags(text)
            processed_text = self._preprocess_for_drama(processed_text)
            
            print(f"      Generating with Chatterbox (CPU mode)...")
            print(f"      Style: {profile['style']} | Exaggeration: {profile['exaggeration']}")
            
            # Generate audio
            with torch.no_grad():
                with _quiet_third_party_output():
                    if audio_prompt_path and os.path.exists(audio_prompt_path):
                        wav = self.model.generate(
                            processed_text,
                            audio_prompt_path=audio_prompt_path,
                            exaggeration=profile['exaggeration'],
                            cfg_weight=profile['cfg_weight'],
                        )
                    else:
                        wav = self.model.generate(
                            processed_text,
                            exaggeration=profile['exaggeration'],
                            cfg_weight=profile['cfg_weight'],
                        )
            
            # Ensure output directory exists
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            
            # Save audio
            ta.save(output_path, wav, self.model.sr)
            
            # Calculate duration
            duration = wav.shape[1] / self.model.sr
            
            print(f"      Generated: {Path(output_path).name} ({duration:.1f}s)")
            return True, duration
            
        except Exception as e:
            print(f"      Chatterbox generation failed: {e}")
            return False, 0.0
    
    def generate_with_edge_tts(
        self,
        text: str,
        archetype_name: str,
        output_path: str
    ) -> float:
        """
        Fallback to edge-tts for audio generation.
        
        Args:
            text: Script to convert to speech
            archetype_name: Story archetype for voice selection
            output_path: Path to save audio file
            
        Returns:
            Duration in seconds
        """
        import time
        
        # Retry logic for network issues
        max_retries = 3
        for attempt in range(max_retries):
            try:
                from pipeline.audio_generator import generate_audio as edge_generate
                return edge_generate(text, archetype_name, output_path)
            except Exception as e:
                error_str = str(e).lower()
                if 'getaddrinfo' in error_str or 'dns' in error_str or 'connect' in error_str:
                    if attempt < max_retries - 1:
                        print(f"      Network error (attempt {attempt + 1}/{max_retries}), retrying in 3s...")
                        time.sleep(3)
                        continue
                    else:
                        raise ConnectionError(
                            f"❌ Network error: Cannot connect to speech servers.\n"
                            f"      Please check your internet connection and try again.\n"
                            f"      Original error: {e}"
                        )
                raise


def generate_chatterbox_audio(
    text: str,
    archetype_name: str,
    output_path: str,
    audio_prompt_path: Optional[str] = None,
    force_fallback: bool = False
) -> float:
    """
    Generate high-quality audio with Chatterbox TTS, falling back to edge-tts.
    
    Args:
        text: Script to convert to speech
        archetype_name: Story archetype for voice styling
        output_path: Path to save audio file
        audio_prompt_path: Optional reference audio for voice cloning
        force_fallback: If True, skip Chatterbox and use edge-tts directly
        
    Returns:
        Duration of generated audio in seconds
    """
    generator = ChatterboxAudioGenerator(device="cpu")
    
    if force_fallback:
        print("      Using edge-tts (fallback mode)...")
        return generator.generate_with_edge_tts(text, archetype_name, output_path)
    
    # Try Chatterbox first
    success, duration = generator.generate_with_chatterbox(
        text, archetype_name, output_path, audio_prompt_path
    )
    
    if success:
        return duration
    
    # Fall back to edge-tts
    print("      Falling back to edge-tts...")
    return generator.generate_with_edge_tts(text, archetype_name, output_path)


def apply_audio_post_processing(input_path: str, output_path: str) -> str:
    """
    v6.1 TTS-OPTIMIZED MASTERING CHAIN - Clean, artifact-free audio
    
    - Gentle low/highpass to remove rumble and harshness
    - Wide-Q shelving EQ for natural tone shaping
    - De-ess at 7.5kHz to tame sibilants
    - Light compression with smooth release
    - Loudness normalization at -13 LUFS
    - Clean limiter for peak control
    
    Args:
        input_path: Path to raw TTS audio
        output_path: Path for mastered audio
        
    Returns:
        Path to mastered audio
    """
    import subprocess
    
    def run_chain(filter_chain: str, success_message: str) -> bool:
        cmd = [
            'ffmpeg', '-y', '-i', input_path,
            '-af', filter_chain,
            '-ar', '48000',
            '-ac', '2',
            '-acodec', 'pcm_s16le',
            output_path
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180
        )
        if result.returncode == 0:
            print(success_message)
            return True
        return False

    try:
        premium_chain = (
            'highpass=f=80,'
            'lowpass=f=14000,'
            'equalizer=f=100:t=q:w=2:g=3,'
            'equalizer=f=250:t=q:w=2:g=-2,'
            'equalizer=f=2500:t=q:w=2:g=2,'
            'equalizer=f=5000:t=q:w=2:g=1,'
            'equalizer=f=7500:t=q:w=2:g=-3,'
            'acompressor=threshold=-20dB:ratio=4:attack=5:release=70:knee=6:makeup=2,'
            'loudnorm=I=-13:LRA=5:TP=-1.5,'
            'alimiter=limit=0.92:attack=1:release=50'
        )
        if run_chain(premium_chain, "      Broadcast mastering applied"):
            return output_path

        fallback_chain = (
            'highpass=f=80,'
            'lowpass=f=14000,'
            'equalizer=f=2500:t=q:w=2:g=1.5,'
            'equalizer=f=7500:t=q:w=2:g=-3,'
            'acompressor=threshold=-20dB:ratio=3.5:attack=5:release=80,'
            'loudnorm=I=-13:LRA=6:TP=-2'
        )
        if run_chain(fallback_chain, "      Fallback mastering applied"):
            return output_path

        print(f"      Warning: Mastering failed, using original")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(input_path, output_path)
        return output_path

    except Exception as e:
        print(f"      Warning: Could not master audio ({e}), using original")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(input_path, output_path)
        return output_path


def generate_enhanced_chatterbox_audio(
    text: str,
    archetype_name: str,
    output_path: str,
    audio_prompt_path: Optional[str] = None,
    apply_processing: bool = True
) -> float:
    """
    Generate and optionally process Chatterbox audio with VIRAL optimization.
    
    Args:
        text: Script to convert
        archetype_name: Archetype for voice styling
        output_path: Final output path
        audio_prompt_path: Optional reference audio
        apply_processing: Whether to apply post-processing
        
    Returns:
        Audio duration in seconds
    """
    if apply_processing:
        # Generate to temp file first
        temp_path = str(Path(output_path).with_suffix('.temp.wav'))
        duration = generate_chatterbox_audio(
            text, archetype_name, temp_path, audio_prompt_path
        )
        
        # Apply processing
        apply_audio_post_processing(temp_path, output_path)
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass
        
        return duration
    else:
        return generate_chatterbox_audio(
            text, archetype_name, output_path, audio_prompt_path
        )



