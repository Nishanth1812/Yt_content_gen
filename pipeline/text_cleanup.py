"""
Shared text cleanup for the generation pipeline.

Single source of truth for two utilities that were previously duplicated:
- strip_production_markers: removes LLM script/stage-direction noise so TTS
  never speaks it aloud.
- preprocess_script_for_drama: adds dramatic pauses to TTS input text.
"""
import re


def strip_production_markers(text: str) -> str:
    if not text:
        return text
    result = text.strip()
    # Asterisk-wrapped markers *footsteps*, *door creaks* must be removed
    # BEFORE the leading/trailing decoration strip, which would otherwise
    # consume the opening '*' and prevent the pair from matching.
    result = re.sub(r'\*[^*]{1,40}\*\s*', '', result)
    result = re.sub(r'^[#*_]+', '', result)
    result = re.sub(r'[#*_]+$', '', result)
    result = result.strip('"').strip()
    result = re.sub(r'\[(?:SFX|SOUND|AUDIO|MUSIC|SCORE|AMBIENCE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:SCENE|SETTING|INT|EXT|LOCATION|CUT TO|FADE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:INT|EXT)\.[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:laugh|chuckle|cough|sigh|gasp|whisper|yawn|cry|sob|scream|shout|pause|beat|silence|breathing|footsteps|door|creak|knock|thud|crash|static|wind|rain)\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[[^\]]{1,50}\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\((?:whispering|whispered|whisper|screaming|shouting|quietly|softly|urgently|trembling|crying|sobbing|laughing|pause|beat|silence|long pause|dramatic pause|under breath|to self|V\.O\.|voiceover)\)', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\s{2,}', ' ', result)
    result = re.sub(r'^[\s,;:]+', '', result)
    result = re.sub(r'\.\s+([a-z])', lambda m: '. ' + m.group(1).upper(), result)
    return result.strip()


def preprocess_script_for_drama(text: str) -> str:
    """
    Add dramatic pauses and pacing to the script text.
    TTS engines respect punctuation for natural pausing.
    """
    # Words that should have a pause after them for dramatic effect
    pause_after_words = [
        'then', 'suddenly', 'but', 'however', 'realized', 'saw', 'heard',
        'noticed', 'felt', 'knew', 'understood', 'watched', 'waited'
    ]

    # Phrases that should have emphasis (add slight pause before)
    tension_phrases = [
        "wasn't alone", "behind me", "wasn't there before", "was watching",
        "was waiting", "in the mirror", "at the door", "in the corner",
        "from inside", "my name", "wasn't mine", "was gone", "was wrong"
    ]

    result = text

    # Add pause after dramatic words (if not already followed by punctuation)
    for word in pause_after_words:
        pattern = rf'\b({word})\s+(?=[a-zA-Z])'
        result = re.sub(pattern, r'\1... ', result, flags=re.IGNORECASE)

    # Add ellipsis before tension phrases for buildup
    for phrase in tension_phrases:
        if phrase.lower() in result.lower():
            pattern = rf'(?<![.…,])\s+({re.escape(phrase)})'
            result = re.sub(pattern, r'. \1', result, flags=re.IGNORECASE)

    # Ensure sentence endings have proper pauses
    twist_endings = ['alone', 'mine', 'me', 'gone', 'there', 'inside']
    for word in twist_endings:
        pattern = rf'(\b{word})\.'
        result = re.sub(pattern, r'\1...', result, flags=re.IGNORECASE)

    # Clean up any double punctuation
    result = re.sub(r'\.{4,}', '...', result)
    result = re.sub(r'\.\s*\.', '.', result)
    result = re.sub(r',\s*\.', '.', result)

    return result