"""
AI-powered story generator for short-form viral videos.
Builds hook-first scripts across dark mystery, commentary, psychology,
motivation, and unsettling story categories.

v8.0 — Blueprint-first generation with DECLARE->ASSESS->ISOLATE->PROCESS->BUILD->REVEAL.
"""
import os
import re
import random
import time
import json
import hashlib
from dataclasses import dataclass
from typing import List, Tuple, Optional
from pathlib import Path

from dotenv import load_dotenv

# Story generation cache: key = (archetype_name, min_words, max_words, provider, trending_hash)
# value = (raw_llm_text, timestamp)
_story_cache: dict[tuple[str, int, int, str, str], tuple[str, float]] = {}

# Cache TTL in seconds (24 hours)
_CACHE_TTL: int = 86400

# Disk cache file for cross-run persistence
_CACHE_DIR: Path = Path(__file__).parent.parent / "output" / "cache"
_CACHE_FILE: Path = _CACHE_DIR / "story_cache.json"


def _load_story_cache() -> None:
    """Load the persisted story cache from disk on startup."""
    global _story_cache
    try:
        if _CACHE_FILE.exists():
            with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _story_cache = {
                (entry["archetype"], entry["min_words"], entry["max_words"],
                 entry["provider"], entry["trending_hash"]): (entry["raw"], entry["ts"])
                for entry in raw
            }
    except Exception:
        _story_cache = {}


def _save_story_cache() -> None:
    """Persist the story cache to disk."""
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "archetype": key[0], "min_words": key[1], "max_words": key[2],
                "provider": key[3], "trending_hash": key[4],
                "raw": value[0], "ts": value[1],
            }
            for key, value in _story_cache.items()
        ]
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception:
        pass


def _trending_hash(trending_topics: Optional[list[str]]) -> str:
    """Hash trending topics so cache varies with trending context."""
    if not trending_topics:
        return "none"
    joined = "|".join(sorted(trending_topics))
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:12]


load_dotenv(dotenv_path=Path(__file__).parent.parent / '.env')
_load_story_cache()

from core.constraints import ContentConstraints
from core.archetypes import StoryArchetype
from pipeline.story_generator import StoryOutput, StoryBlueprint

load_dotenv(dotenv_path=Path(__file__).parent.parent / '.env')

# --- GROQ rate limiting ---
_last_groq_call_time: float = 0.0
_GROQ_MIN_INTERVAL: float = float(os.getenv("GROQ_MIN_INTERVAL", "5.0"))
_GROQ_MAX_BACKOFF: float = float(os.getenv("GROQ_MAX_BACKOFF", "60.0"))


def _parse_retry_after(error_msg: str) -> float | None:
    match = re.search(r'try again in ([\d.]+)s', error_msg)
    return float(match.group(1)) if match else None


def _wait_groq_rate_limit():
    global _last_groq_call_time
    now = time.time()
    elapsed = now - _last_groq_call_time
    if _last_groq_call_time > 0 and elapsed < _GROQ_MIN_INTERVAL:
        time.sleep(_GROQ_MIN_INTERVAL - elapsed)
    _last_groq_call_time = time.time()


def _groq_call_with_retry(client, model, messages, temperature, max_tokens, max_retries):
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            _wait_groq_rate_limit()
            return client.chat.completions.create(
                model=model, messages=messages,
                temperature=temperature, max_tokens=max_tokens,
            )
        except Exception as e:
            last_exc = e
            err = str(e)
            if "429" in err or "rate_limit" in err:
                if attempt < max_retries:
                    retry_after = _parse_retry_after(err)
                    delay = retry_after if retry_after else min(5.0 * (2 ** attempt) + random.uniform(0, 2.0), _GROQ_MAX_BACKOFF)
                    delay = min(delay, _GROQ_MAX_BACKOFF)
                    print(f"      Rate limited, retrying in {delay:.0f}s (attempt {attempt + 2}/{max_retries + 1})...")
                    time.sleep(delay)
                    continue
            raise
    raise last_exc


@dataclass
class AIConfig:
    provider: str = "groq"
    gemini_model: str = "gemini-2.0-flash-exp"
    groq_model: str = "compound-beta"
    groq_fallback_model: str = "llama-3.3-70b-versatile"
    temperature: float = 0.85
    max_retries: int = 2


VIRAL_SHORTS_SYSTEM_PROMPT = """You are a short-form video writer. Write dark, cinematic scripts that are impossible to scroll past.

RULES:
- Speakable text ONLY. No [SFX], (whispering), *footsteps*, [MUSIC], stage directions, or action markers.
- 6 stages in order, each 1-2 sentences: [DECLARE] hook 3-7 words, [ASSESS] context, [ISOLATE] problem, [PROCESS] deepening, [BUILD] escalation, [REVEAL] twist/payoff.
- Every sentence 8 words max. "He looked calm. That was the scary part." not "This entire situation developed over a long period of time."
- Pick one viral driver: SHOCK, TENSION, CONTROVERSY, RECOGNITION, EMOTIONAL SWING, or CONFESSION.
- Include at least one concrete detail (number, quote, object, behavior). Not "it was intense" but "the typing bubble stayed on screen for a minute."
- Add comment bait: a detail viewers will debate or quote.
- Final line must land hard — twist, reframe, or challenge.
- 30-60 words total, 5-7 sentences, first sentence 3-7 words.
- No filler intros, no hashtags, no emojis."""


def _category_specific_requirements(archetype: StoryArchetype) -> str:
    guidance = {
        "mystery": "Center the script on a hidden clue, missing context, or reveal people need to replay to catch.",
        "reddit_story": "Use a first-person confession with escalating social or emotional stakes and a final implication viewers will debate.",
        "psychology": "Expose a human behavior pattern, manipulation tactic, or mindset trap that feels painfully recognizable.",
        "shock": "Escalate fast toward a specific detail or reveal that sounds almost unbelievable but still concrete.",
        "controversy": "Make the core claim bold enough to trigger comments, but grounded enough that people will argue seriously.",
        "social_commentary": "Target a modern-life tension like status, loneliness, attention, money, image, or dating with one sharp insight.",
        "motivation": "Open on pain, failure, or self-doubt, then pivot into a hard-earned reversal instead of generic inspiration.",
        "unbelievable": "Make it feel impossible at first, then justify the story with one concrete timestamp, quote, or visual detail.",
        "conspiracy": "Create a pattern-recognition spiral using coincidence, surveillance, repetition, or a detail that feels too precise.",
        "creepy_story": "Tell it like a personal memory with a normal opening that turns increasingly wrong.",
    }
    return guidance.get(archetype.content_category, "Write for high-retention vertical video with a dark cinematic edge.")


def _build_generation_prompt(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    trending_topics: Optional[list[str]] = None,
) -> str:
    trending_section = ""
    if trending_topics:
        bullets = "\n".join(f"  • {t}" for t in trending_topics)
        trending_section = f"""
CURRENTLY TRENDING:
{bullets}
Weave ONE of these into your story to feel current. Don't copy directly, use its emotional engine.
"""

    return f"""Write a viral Shorts script.

Archetype: {archetype.name} — {archetype.description}
{trending_section}
Format (use these exact markers):
[DECLARE] hook (4-8 words)
[ASSESS] context
[ISOLATE] key problem
[PROCESS] deepening
[BUILD] escalation peak
[REVEAL] twist/payoff

Category goal: {_category_specific_requirements(archetype)}

Rules: {constraints.min_word_count}-{constraints.max_word_count} words, all 6 stages, one concrete detail, one comment-bait moment, final line is a twist/reframe. Sound natural spoken aloud.

Write ONLY the 6 stage-marked lines."""


# ---------------------------------------------------------------------------
# Blueprint extraction from stage-marked LLM output
# ---------------------------------------------------------------------------

STAGE_NAMES = ["declare", "assess", "isolate", "process", "build", "reveal"]
STAGE_PATTERN = re.compile(
    r'\[(DECLARE|ASSESS|ISOLATE|PROCESS|BUILD|REVEAL)\]\s*(.+?)(?=\n\s*\[|\Z)',
    re.IGNORECASE | re.DOTALL,
)
MARKER_CLEANUP = re.compile(r'\[(?:DECLARE|ASSESS|ISOLATE|PROCESS|BUILD|REVEAL)\]\s*', re.IGNORECASE)


def _extract_blueprint_and_script(text: str, archetype: StoryArchetype) -> tuple[StoryBlueprint, str]:
    """Parse stage-marked LLM output into a StoryBlueprint and clean script."""
    if not text:
        bp = _heuristic_blueprint("", archetype)
        return bp, ""

    matches = STAGE_PATTERN.findall(text)
    found: dict[str, str] = {}
    for stage_name, content in matches:
        found[stage_name.lower()] = content.strip()

    has_all = len(found) >= 6
    if not has_all:
        clean = MARKER_CLEANUP.sub("", text).strip()
        clean = re.sub(r'\s+', ' ', clean)
        bp = _heuristic_blueprint(clean if len(clean) > 20 else "", archetype)
        return bp, clean if len(clean) > 20 else ""

    blueprint = StoryBlueprint(
        topic=archetype.content_category.replace("_", " ").title(),
        emotional_hook_type=_detect_emotional_hook(found),
        target_audience="everyone",
        declare=found.get("declare", ""),
        assess=found.get("assess", ""),
        isolate=found.get("isolate", ""),
        process=found.get("process", ""),
        build=found.get("build", ""),
        reveal=found.get("reveal", ""),
        concrete_detail=_extract_concrete_detail(found),
        comment_bait=_extract_comment_bait(found),
        loop_trigger=found.get("reveal", ""),
        archetype_name=archetype.name,
        content_category=archetype.content_category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
    )

    lines = [found.get(s, "") for s in STAGE_NAMES]
    clean_script = " ".join(line for line in lines if line)
    clean_script = re.sub(r'\s+', ' ', clean_script).strip()
    return blueprint, clean_script


def _heuristic_blueprint(text: str, archetype: StoryArchetype) -> StoryBlueprint:
    """Fallback: approximate stage structure from unmarked script."""
    if not text or len(text.strip()) < 10:
        return StoryBlueprint(
            topic=archetype.content_category.replace("_", " ").title(),
            emotional_hook_type="curiosity",
            target_audience="everyone",
            archetype_name=archetype.name,
            content_category=archetype.content_category,
            mood=archetype.mood,
            music_mood=archetype.music_mood,
            visual_style=archetype.preferred_visual,
        )

    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]

    stage_texts = [""] * 6
    for i, sentence in enumerate(sentences):
        idx = min(i, 5)
        if stage_texts[idx]:
            stage_texts[idx] += " " + sentence
        else:
            stage_texts[idx] = sentence

    return StoryBlueprint(
        topic=archetype.content_category.replace("_", " ").title(),
        emotional_hook_type=_detect_hook_type(text),
        target_audience="everyone",
        declare=stage_texts[0],
        assess=stage_texts[1],
        isolate=stage_texts[2],
        process=stage_texts[3],
        build=stage_texts[4],
        reveal=stage_texts[5],
        concrete_detail=_find_concrete_sentence(sentences),
        comment_bait=_create_comment_bait(sentences),
        loop_trigger=stage_texts[5] if stage_texts[5] else "",
        archetype_name=archetype.name,
        content_category=archetype.content_category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
    )


def _detect_emotional_hook(stages: dict) -> str:
    full = " ".join(stages.values()).lower()
    if any(w in full for w in ("scared", "afraid", "terrified", "fear", "creepy", "wrong")):
        return "fear"
    if any(w in full for w in ("lied", "betrayed", "unfair", "deserved", "hate")):
        return "injustice"
    if any(w in full for w in ("realized", "noticed", "pattern", "clue", "hidden", "secret")):
        return "curiosity"
    if any(w in full for w in ("you", "your", "we", "everyone", "nobody", "people")):
        return "recognition"
    if any(w in full for w in ("argue", "debate", "opinion", "wrong", "truth")):
        return "controversy"
    return "curiosity"


def _detect_hook_type(text: str) -> str:
    t = text.lower()
    if any(w in t for w in ("scared", "afraid", "terrified", "fear", "creepy")):
        return "fear"
    if any(w in t for w in ("lied", "betrayed", "unfair", "hate")):
        return "injustice"
    if any(w in t for w in ("realized", "pattern", "clue", "secret", "hidden")):
        return "curiosity"
    if any(w in t for w in ("you", "your", "we", "everyone")):
        return "recognition"
    return "curiosity"


def _extract_concrete_detail(stages: dict) -> str:
    for name in ("build", "process", "isolate", "reveal"):
        text = stages.get(name, "")
        # Look for sentences with numbers, quotes, or specific objects
        if re.search(r'\d|".*?"|\'.*?\'|text|message|phone|door|room|photo|screen|corner', text, re.IGNORECASE):
            return text[:120]
    return stages.get("reveal", "")[:120]


def _extract_comment_bait(stages: dict) -> str:
    reveal = stages.get("reveal", "")
    if "?" in reveal:
        return reveal[:120]
    return f"What would you do if you noticed the {stages.get('isolate', '')[:40].lower()}?"


def _find_concrete_sentence(sentences: list) -> str:
    for s in sentences:
        if re.search(r'\d|".*?"|\'.*?\'', s):
            return s[:120]
    return sentences[-1][:120] if sentences else ""


def _create_comment_bait(sentences: list) -> str:
    for s in sentences:
        if "?" in s:
            return s[:120]
    if sentences:
        return f"Would you have noticed what was wrong?"
    return ""


# ---------------------------------------------------------------------------
# AI Generators (Gemini + Groq)
# ---------------------------------------------------------------------------


class GeminiGenerator:
    def __init__(self, config: AIConfig):
        self.config = config
        self.client = None
        self._current_key: Optional[str] = None

    def _initialize(self) -> bool:
        if self.client:
            return True
        try:
            import google.generativeai as genai
            from core.api_keys import gemini_keys
            kr = gemini_keys()
            key = kr.current()
            if not key:
                return False
            genai.configure(api_key=key)
            self.client = genai.GenerativeModel(self.config.gemini_model)
            self._current_key = key
            return True
        except Exception as e:
            print(f"      Warning: Gemini init failed: {e}")
            return False

    def generate(
        self,
        prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 256,
    ) -> Optional[str]:
        from core.api_keys import gemini_keys
        kr = gemini_keys()
        attempts = max(kr.count, 1) * 2

        for attempt in range(attempts):
            if attempt > 0 or self.client is None:
                try:
                    import google.generativeai as genai
                    key = kr.current()
                    if not key:
                        return None
                    genai.configure(api_key=key)
                    self.client = genai.GenerativeModel(self.config.gemini_model)
                    self._current_key = key
                except Exception:
                    return None

            try:
                response = self.client.generate_content(
                    prompt,
                    generation_config={"temperature": temperature, "max_output_tokens": max_tokens},
                )
                if response.text:
                    return response.text.strip()
                return None
            except Exception as e:
                if kr.is_ratelimit_error(e) and kr.count > 1:
                    rotated = kr.rotate()
                    self.client = None  # Force re-init
                    print(f"      Gemini rate limited, rotating key ({kr.count} keys)")
                    continue
                print(f"      Gemini error: {e}")
                return None
        return None


class GroqGenerator:
    def __init__(self, config: AIConfig):
        self.config = config
        self.client = None

    def _initialize(self) -> bool:
        if self.client:
            return True
        try:
            from groq import Groq
            from core.api_keys import groq_keys
            key = groq_keys().current()
            if not key:
                return False
            self.client = Groq(api_key=key)
            return True
        except Exception as e:
            print(f"      Warning: Groq init failed: {e}")
            return False

    def generate(
        self,
        prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 300,
    ) -> Optional[str]:
        from core.api_keys import groq_keys
        kr = groq_keys()
        attempts = max(kr.count, 1) * 2

        for attempt in range(attempts):
            if attempt > 0 or self.client is None:
                try:
                    from groq import Groq
                    key = kr.current()
                    if not key:
                        return None
                    self.client = Groq(api_key=key)
                except Exception:
                    return None

            models_to_try = [self.config.groq_model, self.config.groq_fallback_model]
            for model in models_to_try:
                try:
                    response = _groq_call_with_retry(
                        self.client, model,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=temperature,
                        max_tokens=max_tokens,
                        max_retries=self.config.max_retries,
                    )
                    if response.choices and response.choices[0].message.content:
                        content = response.choices[0].message.content.strip()
                        if content and len(content) > 20:
                            return content
                except Exception as e:
                    err = str(e)
                    if kr.is_ratelimit_error(e) and kr.count > 1:
                        rotated = kr.rotate()
                        self.client = None
                        break  # Break model loop to rotate and retry
                    if "429" in err or "rate_limit" in err:
                        break  # Let outer retry loop handle with rotated key
                    print(f"      Groq model {model} failed: {e}")
                    continue
            else:
                break  # Exhausted models without rotation trigger
        return None


# ---------------------------------------------------------------------------
# Metadata generation (AI-enhanced)
# ---------------------------------------------------------------------------


class AIMetadataGenerator:
    def __init__(self, config: AIConfig):
        self.config = config
        self.gemini = GeminiGenerator(config)
        self.groq = GroqGenerator(config)

    def generate_title(self, story_text: str, archetype_name: str) -> Optional[str]:
        prompt = f"""Write a YouTube Shorts title (max 45 chars) for this:

Story: {story_text[:200]}
Archetype: {archetype_name}

Must create a curiosity gap. Favor: timestamp hook, controversy, POV, rewatch CTA. No emojis.

Only output the title."""

        gen = _pick_generator(self.config.provider, self.config)
        result = gen.generate(prompt, temperature=0.9, max_tokens=64)
        if result:
            return result.strip().strip('"').strip("'")[:60]

        fallback = "groq" if self.config.provider == "gemini" else "gemini"
        gen2 = _pick_generator(fallback, self.config)
        result = gen2.generate(prompt, temperature=0.9, max_tokens=64)
        if result:
            return result.strip().strip('"').strip("'")[:60]

        return None

# ---------------------------------------------------------------------------
# Production marker cleanup
# ---------------------------------------------------------------------------


def strip_production_markers(text: str) -> str:
    if not text:
        return text
    result = text.strip()
    result = re.sub(r'^[#*_]+', '', result)
    result = re.sub(r'[#*_]+$', '', result)
    result = result.strip('"').strip()
    result = re.sub(r'\[(?:SFX|SOUND|AUDIO|MUSIC|SCORE|AMBIENCE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:SCENE|SETTING|INT|EXT|LOCATION|CUT TO|FADE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:INT|EXT)\.[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:laugh|chuckle|cough|sigh|gasp|whisper|yawn|cry|sob|scream|shout|pause|beat|silence|breathing|footsteps|door|creak|knock|thud|crash|static|wind|rain)\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[[^\]]{1,50}\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\((?:whispering|whispered|whisper|screaming|shouting|quietly|softly|urgently|trembling|crying|sobbing|laughing|pause|beat|silence|long pause|dramatic pause|under breath|to self|V\.O\.|voiceover)\)', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\*[^*]{1,40}\*\s*', '', result)
    result = re.sub(r'\s{2,}', ' ', result)
    result = re.sub(r'^[\s,;:]+', '', result)
    result = re.sub(r'\.\s+([a-z])', lambda m: '. ' + m.group(1).upper(), result)
    return result.strip()


def _parse_story_to_beats(story_text: str, target_duration: float) -> List[Tuple[str, float, float]]:
    sentences = re.split(r'(?<=[.!?])\s+', story_text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        return [(story_text, 0.0, target_duration)]

    total_words = sum(len(s.split()) for s in sentences)
    base_time_per_word = target_duration / max(total_words, 1)

    beats = []
    current_time = 0.0
    for sentence in sentences:
        word_count = len(sentence.split())
        duration = word_count * base_time_per_word
        if "..." in sentence:
            duration += 0.5
        if sentence.endswith("?"):
            duration += 0.3
        end_time = current_time + duration
        beats.append((sentence, current_time, end_time))
        current_time = end_time

    if current_time > 0:
        scale = target_duration / current_time
        beats = [(text, start * scale, end * scale) for text, start, end in beats]
    return beats


# ---------------------------------------------------------------------------
# Main AI story generation entry point
# ---------------------------------------------------------------------------


def _raw_to_story(raw_text: str, archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    """Convert raw LLM text into a StoryOutput."""
    blueprint, story_text = _extract_blueprint_and_script(raw_text, archetype)

    if not story_text or len(story_text.split()) < 10:
        story_text = strip_production_markers(raw_text)
        blueprint = _heuristic_blueprint(story_text, archetype)

    story_text = strip_production_markers(story_text)
    word_count = len(story_text.split())

    if word_count < constraints.min_word_count:
        print(f"      Warning: Story slightly short ({word_count} words)")
    if word_count > constraints.max_word_count:
        words = story_text.split()[:constraints.max_word_count]
        story_text = " ".join(words)
        if not story_text.rstrip().endswith(('.', '!', '?', '\u2014', '...')):
            story_text = story_text.rstrip() + "..."
        word_count = len(story_text.split())

    estimated_duration = word_count / 2.6
    estimated_duration = max(float(constraints.min_duration), min(float(constraints.max_duration), estimated_duration))
    subtitle_script = _parse_story_to_beats(story_text, estimated_duration)
    hook_line = subtitle_script[0][0] if subtitle_script else story_text[:50]

    print(f"      AI Generated: {word_count} words, ~{estimated_duration:.1f}s" +
          (f", 6-stage blueprint" if blueprint.is_complete() else ""))

    return StoryOutput(
        voice_script=story_text,
        subtitle_script=subtitle_script,
        hook_line=hook_line,
        duration_seconds=estimated_duration,
        content_category=archetype.content_category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
        blueprint=blueprint,
        emotional_hook_type=blueprint.emotional_hook_type,
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
    )


def _pick_generator(provider: str, config: AIConfig):
    if provider == "gemini":
        return GeminiGenerator(config)
    return GroqGenerator(config)


def _call_llm(prompt: str, provider: str, config: AIConfig, max_tokens: int = 300) -> Optional[str]:
    """Call the primary LLM provider, fallback to the other on failure."""
    gen = _pick_generator(provider, config)
    temp = config.temperature
    result = gen.generate(prompt, temperature=temp, max_tokens=max_tokens)

    if not result:
        fallback = "groq" if provider == "gemini" else "gemini"
        print(f"      {provider.upper()} failed, trying {fallback.upper()}...")
        gen2 = _pick_generator(fallback, config)
        result = gen2.generate(prompt, temperature=temp, max_tokens=max_tokens)

    return result


BATCH_PROMPT_SUFFIX = """
Write 3 DIFFERENT story variants. Each must have a UNIQUE hook angle.
Separate them with "---VARIANT 2---" and "---VARIANT 3---".

Variant 1:
[DECLARE] ...
[ASSESS] ...
[ISOLATE] ...
[PROCESS] ...
[BUILD] ...
[REVEAL] ...

---VARIANT 2---
[DECLARE] ...
[ASSESS] ...
[ISOLATE] ...
[PROCESS] ...
[BUILD] ...
[REVEAL] ...

---VARIANT 3---
[DECLARE] ...
[ASSESS] ...
[ISOLATE] ...
[PROCESS] ...
[BUILD] ...
[REVEAL] ...
"""


def generate_ai_story(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    provider: str = "groq",
    trending_topics: Optional[list[str]] = None,
) -> StoryOutput:
    """Generate a single story (backward-compatible wrapper)."""
    return batch_generate_stories(archetype, constraints, provider, trending_topics, count=1)[0]


def batch_generate_stories(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    provider: str = "groq",
    trending_topics: Optional[list[str]] = None,
    count: int = 3,
) -> list[StoryOutput]:
    """Generate N story candidates in a single API call."""
    
    # Check cache first
    cache_key = (archetype.name, constraints.min_word_count, constraints.max_word_count,
                 provider, _trending_hash(trending_topics))
    now = time.time()
    
    if cache_key in _story_cache:
        cached_raw, cached_timestamp = _story_cache[cache_key]
        if now - cached_timestamp < _CACHE_TTL:
            if cached_raw == "__template_fallback__":
                from pipeline.dynamic_story_generator import generate_dynamic_story
                print(f"      Cache hit: template fallback (no LLM raw text)")
                return [generate_dynamic_story(archetype, constraints)]
            print(f"      Cache hit: reusing cached story variants")
            variants = _split_batch_response(cached_raw, count)
            stories = [_raw_to_story(v, archetype, constraints) for v in variants]
            return stories
        else:
            # Cache expired, remove it
            del _story_cache[cache_key]
    
    config = AIConfig(provider=provider)
    
    if trending_topics is None:
        try:
            from pipeline.trending_searcher import search_trending_topics
            raw = search_trending_topics(provider="gemini")
            trending_topics = [f"{t.topic} — {t.reason}" for t in raw] if raw else []
            if trending_topics:
                print(f"      Trending topics found: {len(trending_topics)}")
                for i, t in enumerate(trending_topics, 1):
                    print(f"        #{i} {t}")
        except Exception:
            trending_topics = []
    
    user_prompt = _build_generation_prompt(archetype, constraints, trending_topics)
    combined = f"{VIRAL_SHORTS_SYSTEM_PROMPT}\n\n{user_prompt}"
    
    if count <= 1:
        prompt = combined + "\n\nWrite ONLY the 6 stage-marked lines, nothing else."
    else:
        prompt = combined + BATCH_PROMPT_SUFFIX
    
    raw_text = _call_llm(prompt, provider, config)
    
    if not raw_text:
        print("      Falling back to template generation...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        stories = [generate_dynamic_story(archetype, constraints)]
        # Cache the template fallback raw marker
        _story_cache[cache_key] = ("__template_fallback__", now)
        _save_story_cache()
        return stories
    
    variants = _split_batch_response(raw_text, count)
    stories = [_raw_to_story(v, archetype, constraints) for v in variants]
    print(f"      Batch: {len(stories)} story variants generated")
    
    # Cache the raw text and persist
    _story_cache[cache_key] = (raw_text, now)
    _save_story_cache()
    
    # Enforce cache size limit (keep last 20 entries)
    if len(_story_cache) > 20:
        # Remove oldest entries
        sorted_keys = sorted(_story_cache.keys(), key=lambda k: _story_cache[k][1])
        for key in sorted_keys[:5]:
            del _story_cache[key]
        _save_story_cache()
    
    return stories


def _split_batch_response(text: str, expected: int) -> list[str]:
    """Split a batched response into individual variant texts."""
    parts = re.split(r'---\s*VARIANT\s+\d+\s*---', text, flags=re.IGNORECASE)
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) >= expected:
        return parts[:expected]
    if len(parts) > 0:
        return parts
    return [text]



