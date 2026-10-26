"""
Shared text cleanup for the generation pipeline.

Single source of truth for two utilities that were previously duplicated:
- strip_production_markers: removes LLM script/stage-direction noise so TTS
  never speaks it aloud.
- preprocess_script_for_drama: preserves caption words and punctuation while
  removing production markers before TTS.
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
    Prepare text for TTS without changing the spoken word sequence.

    Subtitle timings are generated from the original narration before TTS.
    Inserting ellipses or periods here creates untracked pauses and makes the
    captions drift locally even when the final duration is rescaled. Natural
    punctuation already present in the script is retained; vocal emphasis is
    left to the selected neural voice and the audio mix.
    """
    result = strip_production_markers(text)
    result = re.sub(r"\s+", " ", result).strip()
    return result
