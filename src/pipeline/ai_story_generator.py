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
_CACHE_DIR: Path = Path(__file__).parent.parent.parent / "output" / "cache"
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


load_dotenv(dotenv_path=Path(__file__).parent.parent.parent / '.env')
_load_story_cache()

from core.constraints import ContentConstraints, fruit_coherence_issue
from core.archetypes import StoryArchetype
from pipeline.story_generator import StoryOutput, StoryBlueprint
from pipeline.performance_plan import build_performance_plan
from pipeline.story_contract import (
    contract_to_marked_text,
    parse_contract_variants,
)
from core.gemini_client import generate_gemini_text
from core.model_config import (
    GEMINI_MODEL,
    GROQ_FALLBACK_MODEL,
    GROQ_MODEL,
)

load_dotenv(dotenv_path=Path(__file__).parent.parent.parent / '.env')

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
    gemini_model: str = GEMINI_MODEL
    groq_model: str = GROQ_MODEL
    groq_fallback_model: str = GROQ_FALLBACK_MODEL
    temperature: float = 0.85
    max_retries: int = 2


VIRAL_SHORTS_SYSTEM_PROMPT = """You are the senior writer and retention editor for a multi-niche YouTube Shorts channel.

Your job is to create concise, original, speakable stories that earn attention through
clarity, specificity, emotional movement, and a satisfying payoff. Viral potential is
a hypothesis to test, never a promise. Write for a real viewer, not an algorithm.

NON-NEGOTIABLE QUALITY RULES:
- Use the category voice requested by the user while keeping a consistent, human brand:
  eerie and restrained for mystery, intimate for confession, sharp for psychology,
  grounded and provocative for commentary, direct for motivation, and fast for shock.
- Open with a clear hook of 3-6 spoken words that can be understood in the first 1.5 seconds.
- Build six distinct beats: DECLARE, ASSESS, ISOLATE, PROCESS, BUILD, REVEAL.
- Include one concrete, visualizable detail: a timestamp, quote, object, behavior, or number.
- Escalate meaningfully. Each beat must add information, pressure, or emotional consequence.
- End with a twist, reframe, implication, or honest challenge that rewards rewatching.
- Use natural spoken English. Keep most sentences short, but vary rhythm so it does not sound robotic.
- Make any comment prompt specific to the story. Never use empty engagement bait.
- Do not invent real-world claims, statistics, identities, crimes, or "true story" status.
  If a premise is fictional, write it as fiction or an unsettling hypothetical.
- For the animated-fruit lane, create an original absurd comedy micro-story starring
  one talking fruit character (banana, orange, apple, grapes, lemon, or pineapple)
  with a small supporting cast, one understandable impossible rule, and a visual
  payoff. Keep it bright, silly, and loopable. Do not use horror, darkness,
  existing mascots, copyrighted characters, or imitate a known viral series.
- Do not imitate a living creator, quote copyrighted material, use hashtags, emojis, or stage directions.
- Return JSON only, matching the requested contract. No markdown fences and no explanation."""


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
        "surreal": (
            "Write an original animated micro-story about a non-human or abstract protagonist "
            "in an impossible but visually simple world. Give it one clear rule, one "
            "escalating consequence, a specific visual prop, and a satisfying twist or "
            "emotional payoff. Avoid cats, brands, existing mascots, and real-world claims."
        ),
        "fruit_animated": (
            "Write an absurd 20-30 second comedy starring one talking fruit (banana, "
            "orange, apple, grapes, lemon, or pineapple) in a mundane human setting "
            "like an office, DMV, or gym. Hook in the first 4 words. One impossible "
            "rule, one escalating consequence, one visual payoff that rewards a "
            "rewatch, and a playful comment question. Bright, silly, loopable — "
            "never scary, dark, or preachy."
        ),
    }
    return guidance.get(archetype.content_category, "Write for high-retention vertical video with a dark cinematic edge.")


def build_candidate_trend_plan(
    trending_topics: Optional[list[str]],
    primary_trend: Optional[str],
    count: int,
) -> list[str]:
    """Assign distinct ranked trend topics to story candidate slots."""
    limit = max(0, int(count))
    if limit == 0:
        return []

    assigned: list[str] = []
    seen: set[str] = set()

    def add_topic(value: object) -> None:
        topic = str(value or "").split(" — ", 1)[0].strip()
        normalized = " ".join(topic.lower().split())
        if topic and normalized not in seen:
            seen.add(normalized)
            assigned.append(topic)

    add_topic(primary_trend)
    for topic in trending_topics or []:
        add_topic(topic)

    return assigned[:limit]


def _build_generation_prompt(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    trending_topics: Optional[list[str]] = None,
    primary_trend: Optional[str] = None,
    candidate_trends: Optional[list[str]] = None,
) -> str:
    trending_section = ""
    primary = " ".join(str(primary_trend or "").split()).strip()
    if not primary and trending_topics:
        primary = str(trending_topics[0]).split(" — ", 1)[0].strip()

    secondary_topics = [
        str(topic).strip()
        for topic in (trending_topics or [])
        if str(topic).strip() and str(topic).split(" — ", 1)[0].strip() != primary
    ]
    assigned_trends = [
        " ".join(str(topic).split()).strip()
        for topic in (candidate_trends or [])
        if " ".join(str(topic).split()).strip()
    ]
    is_surreal = archetype.content_category in {"surreal", "fruit_animated"}
    if assigned_trends and not is_surreal:
        trend_reasons: dict[str, str] = {}
        for raw_topic in trending_topics or []:
            raw_text = str(raw_topic or "").strip()
            title, _, reason = raw_text.partition(" — ")
            normalized_title = " ".join(title.lower().split())
            if normalized_title and reason.strip():
                trend_reasons[normalized_title] = reason.strip()
        assignments = "\n".join(
            (
                f"CANDIDATE {index} TREND (MANDATORY): {topic}"
                + (
                    f" — SIGNAL: {trend_reasons.get(' '.join(topic.lower().split()), '')}"
                    if trend_reasons.get(" ".join(topic.lower().split()))
                    else ""
                )
            )
            for index, topic in enumerate(assigned_trends, start=1)
        )
        trending_section = f"""
TREND IDEA BANK (MANDATORY CANDIDATE ASSIGNMENTS):
{assignments}
Each candidate must make its assigned trend recognizable in the concept,
narration, or hook. Do not silently substitute a generic story or merge the
assignments together. The first assignment is the strongest fallback, not a
requirement for every candidate.
"""
    elif primary and not is_surreal:
        secondary = "\n".join(f"  • {topic}" for topic in secondary_topics[:4])
        secondary_section = (
            f"\nSECONDARY TREND SIGNALS (optional inspiration):\n{secondary}\n"
            if secondary
            else ""
        )
        trending_section = f"""
    PRIMARY TREND (MANDATORY): {primary}
The primary trend above is the central subject of this story. Every candidate must
make it recognizable in the concept, narration, or hook. Create a fresh scenario or
angle around it; do not replace it with a generic category story or claim it is true.
{secondary_section}
"""
    elif is_surreal and (primary or secondary_topics):
        sparks = secondary_topics[:4]
        if primary:
            sparks.insert(0, primary)
        spark_lines = "\n".join(f"  • {topic}" for topic in sparks)
        trending_section = f"""
OPTIONAL CULTURAL SPARKS (NOT MANDATORY):
{spark_lines}
Use at most one spark as a loose starting point. The story must remain an original fictional animated world and must not mention cats, brands, or copy a known series.
"""

    return f"""Write one high-quality Shorts story package.

Archetype: {archetype.name} — {archetype.description}
{trending_section}
Category goal: {_category_specific_requirements(archetype)}

Rules: {constraints.min_word_count}-{constraints.max_word_count} narration words, all 6 stages, one concrete detail, one useful visual plan, one natural comment prompt, and a final twist/reframe. Sound natural spoken aloud.

Return exactly this JSON shape:
{{
  "concept": "the distinct story idea",
  "trend_topic": "the exact assigned trend topic",
  "audience_promise": "what the viewer will feel or learn",
  "hook": "3-6 spoken words",
  "stages": {{
    "declare": "...", "assess": "...", "isolate": "...",
    "process": "...", "build": "...", "reveal": "..."
  }},
  "narration": "the complete spoken script",
  "narration_segments": [
    {{"id": "hook", "text": "spoken beat", "emotion": "whispering", "delivery": "slow", "intensity": 0.5, "pause_after": 0.2, "beat_role": "hook"}}
  ],
  "visual_beats": [{{"start": 0, "end": 2, "direction": "specific visual"}}],
  "audio_direction": "voice and sound mood",
  "comment_prompt": "a specific question grounded in the story",
  "loop_trigger": "what makes a second viewing useful",
  "self_critique": {{"novelty": 1-10, "retention_risk": "short risk note", "claim_risk": "none or explain"}}
}}
Write only valid JSON."""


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
        if self._current_key:
            return True
        try:
            from core.api_keys import gemini_keys, openrouter_keys
            key = openrouter_keys().current() or gemini_keys().current()
            if not key:
                return False
            self._current_key = key
            self.client = True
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
        try:
            return generate_gemini_text(
                None,
                prompt,
                model=self.config.gemini_model,
                max_output_tokens=max_tokens,
            )
        except Exception as error:
            print(f"      AI generation failed (OpenRouter → Gemini fallback): {error}")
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
                        kr.rotate()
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

from pipeline.text_cleanup import strip_production_markers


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
# Raw JSON recovery
# ---------------------------------------------------------------------------

_JSON_START = re.compile(r"^\s*[\{\[]")
_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)
_STAGE_MARKER_START = re.compile(
    r"^\s*\[(?:DECLARE|ASSESS|ISOLATE|PROCESS|BUILD|REVEAL)\]", re.IGNORECASE
)


def _looks_like_json_payload(text: str) -> bool:
    """True when the provider answered with a JSON object/array, not prose.

    Legacy stage-marker scripts start with ``[DECLARE]`` and must keep flowing
    through the marker parser, so they are explicitly not JSON.
    """
    body = str(text or "").strip()
    fenced = _JSON_FENCE.search(body)
    if fenced:
        body = fenced.group(1).strip()
    if _STAGE_MARKER_START.match(body):
        return False
    return bool(_JSON_START.match(body))


def _json_string_field(raw_text: str, field: str) -> str:
    """Pull a top-level string field out of possibly-truncated JSON."""
    pattern = re.compile(
        r'"' + re.escape(field) + r'"\s*:\s*"((?:[^"\\]|\\.)*)"',
        re.DOTALL,
    )
    match = pattern.search(raw_text or "")
    if not match:
        return ""
    try:
        return str(json.loads('"' + match.group(1) + '"'))
    except (json.JSONDecodeError, TypeError):
        return match.group(1)


def _salvage_contract(raw_text: str) -> Optional[dict]:
    """Recover a usable story contract from JSON the strict parser rejected.

    A truncated or slightly malformed package still contains real narration.
    Recover it instead of letting the raw JSON blob fall through as the script,
    which is what produced multi-line JSON "hooks".
    """
    narration = _json_string_field(raw_text, "narration").strip()
    if not narration:
        return None

    contract: dict = {"narration": narration}
    hook = _json_string_field(raw_text, "hook").strip()
    if hook:
        contract["hook"] = hook

    for field in (
        "concept",
        "comment_prompt",
        "loop_trigger",
        "audience_promise",
        "audio_direction",
    ):
        value = _json_string_field(raw_text, field).strip()
        if value:
            contract[field] = value

    stages = {
        stage: _json_string_field(raw_text, stage).strip()
        for stage in STAGE_NAMES
    }
    if all(stages.values()):
        contract["stages"] = stages
    return contract


def _derive_hook_line(story_text: str, blueprint: Optional[StoryBlueprint], max_words: int) -> str:
    """Build a compliant opening hook from the story's own first beat."""
    candidates: List[str] = []
    if blueprint is not None:
        declare = str(getattr(blueprint, "declare", "") or "").strip()
        if declare:
            candidates.append(declare)
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", (story_text or "").strip())
        if sentence.strip()
    ]
    candidates.extend(sentences[:1])
    if (story_text or "").strip():
        candidates.append((story_text or "").strip())

    for candidate in candidates:
        words = candidate.split()
        if not words:
            continue
        hook = " ".join(words[:max_words]).strip().rstrip(",;:-—")
        if hook and not hook.endswith((".", "!", "?")):
            hook += "."
        return hook
    return ""


def _resolve_hook_line(
    raw_hook: str,
    story_text: str,
    blueprint: Optional[StoryBlueprint],
    constraints: ContentConstraints,
) -> str:
    """Return a short, feed-safe hook.

    A valid model hook is kept verbatim. A JSON blob or an over-long field is
    replaced with the story's own opening line so a good story is not thrown
    away by the ``opening_hook_max_words`` gate.
    """
    max_words = int(getattr(constraints, "opening_hook_max_words", 8) or 8)
    candidate = " ".join(str(raw_hook or "").split()).strip()
    if (
        candidate
        and not _looks_like_json_payload(candidate)
        and len(candidate.split()) <= max_words
    ):
        return candidate

    derived = _derive_hook_line(story_text, blueprint, max_words)
    return derived or candidate


# ---------------------------------------------------------------------------
# Main AI story generation entry point
# ---------------------------------------------------------------------------


def _raw_to_story(
    raw_text: str,
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    contract: Optional[dict] = None,
    trend_topic: str = "",
) -> StoryOutput:
    """Convert raw LLM text into a StoryOutput."""
    blueprint, story_text = _extract_blueprint_and_script(raw_text, archetype)

    # Keep the blueprint derived from the six stages, but use the model's
    # narration as the spoken source of truth when a structured contract is
    # available. This prevents production metadata from silently replacing
    # the actual script the model wrote.
    if contract:
        contract_narration = str(contract.get("narration", "")).strip()
        if contract_narration:
            story_text = contract_narration

    if not story_text or len(story_text.split()) < 10:
        story_text = strip_production_markers(raw_text)
        blueprint = _heuristic_blueprint(story_text, archetype)

    story_text = strip_production_markers(story_text)
    performance_plan = build_performance_plan(contract or {}, story_text)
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
    hook_line = _resolve_hook_line(
        str(contract.get("hook", "")) if contract else "",
        story_text,
        blueprint,
        constraints,
    )

    print(f"      AI Generated: {word_count} words, ~{estimated_duration:.1f}s" +
          (f", 6-stage blueprint" if blueprint.is_complete() else ""))

    if contract:
        blueprint.topic = str(contract.get("concept", blueprint.topic))
        blueprint.target_audience = str(contract.get("audience_promise", blueprint.target_audience))
        blueprint.comment_bait = str(contract.get("comment_prompt", blueprint.comment_bait))
        blueprint.loop_trigger = str(contract.get("loop_trigger", blueprint.loop_trigger))
        blueprint.concrete_detail = str(contract.get("concrete_detail", blueprint.concrete_detail))
    if trend_topic:
        blueprint.topic = trend_topic

    return StoryOutput(
        voice_script=story_text,
        subtitle_script=subtitle_script,
        hook_line=hook_line,
        duration_seconds=estimated_duration,
        content_category=archetype.content_category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
        visual_mode=archetype.visual_mode,
        blueprint=blueprint,
        emotional_hook_type=blueprint.emotional_hook_type,
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
        concept=str(contract.get("concept", "")) if contract else "",
        audience_promise=str(contract.get("audience_promise", "")) if contract else "",
        trend_topic=trend_topic,
        visual_beats=contract.get("visual_beats", []) if contract else [],
        audio_direction=str(contract.get("audio_direction", "")) if contract else "",
        self_critique=contract.get("self_critique", {}) if contract else {},
        performance_plan=performance_plan,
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
Write one story package for every assigned candidate slot. Each must use a UNIQUE
concept and hook angle, and must include the exact assigned trend_topic.
Return one valid JSON object with a "variants" array containing one package per slot.
"""


def generate_ai_story(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    provider: str = "groq",
    trending_topics: Optional[list[str]] = None,
    primary_trend: Optional[str] = None,
) -> StoryOutput:
    """Generate a single story (backward-compatible wrapper)."""
    return batch_generate_stories(
        archetype,
        constraints,
        provider,
        trending_topics,
        count=1,
        primary_trend=primary_trend,
    )[0]


def batch_generate_stories(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    provider: str = "groq",
    trending_topics: Optional[list[str]] = None,
    count: int = 3,
    primary_trend: Optional[str] = None,
    candidate_trends: Optional[list[str]] = None,
) -> list[StoryOutput]:
    """Generate N story candidates in a single API call."""
    
    is_surreal = archetype.content_category in {"surreal", "fruit_animated"}
    normalized_primary = "" if is_surreal else " ".join(str(primary_trend or "").split()).strip()
    config = AIConfig(provider=provider)
    
    if trending_topics is None and not is_surreal:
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

    if not normalized_primary and trending_topics and not is_surreal:
        normalized_primary = str(trending_topics[0]).split(" — ", 1)[0].strip()

    assigned_trends = [] if is_surreal else build_candidate_trend_plan(
        candidate_trends or trending_topics,
        normalized_primary,
        count,
    )

    # Resolve trend context before consulting the cache. A fresh run must not
    # reuse an evergreen story under the "no trend" cache key after a new trend
    # scan becomes available.
    cache_topics = (
        ([normalized_primary] if normalized_primary else [])
        + (trending_topics or [])
        + [f"__candidate-trend-assignments-v1__:{count}"]
    )
    cache_key = (archetype.name, constraints.min_word_count, constraints.max_word_count,
                 provider, _trending_hash(cache_topics))
    now = time.time()

    # Multi-candidate runs skip the cache: old batched entries are truncated JSON that only parse as canned templates.
    if count <= 1 and cache_key in _story_cache:
        cached_raw, cached_timestamp = _story_cache[cache_key]
        if now - cached_timestamp < _CACHE_TTL:
            if cached_raw == "__template_fallback__":
                from pipeline.dynamic_story_generator import generate_dynamic_story
                print(f"      Cache hit: template fallback (no LLM raw text)")
                fallback_trends = list(assigned_trends)
                if not fallback_trends:
                    fallback_trends = (
                        [None] * max(1, count)
                        if is_surreal or not normalized_primary
                        else [normalized_primary]
                    )
                fallback_trends.extend(
                    [fallback_trends[-1]] * max(0, count - len(fallback_trends))
                )
                return [
                    generate_dynamic_story(
                        archetype,
                        constraints,
                        trend_topic=trend,
                    )
                    for trend in fallback_trends
                ]
            print(f"      Cache hit: reusing cached story variants")
            return _stories_from_raw(
                cached_raw,
                archetype,
                constraints,
                count,
                trend_topic="" if is_surreal else normalized_primary,
                candidate_trends=assigned_trends,
            )
        # Cache expired; remove it before generating fresh trend-locked text.
        del _story_cache[cache_key]

    user_prompt = _build_generation_prompt(
        archetype,
        constraints,
        trending_topics,
        primary_trend=normalized_primary,
        candidate_trends=assigned_trends,
    )
    combined = f"{VIRAL_SHORTS_SYSTEM_PROMPT}\n\n{user_prompt}"
    
    if count > 1:
        # One batched reply of N full JSON packages gets cut off mid-JSON by the provider,
        # so every parse failed and canned templates won. Ask once per candidate instead.
        # shortcut: multi-candidate results are not cached, add per-slot caching if API cost matters.
        stories = []
        from pipeline.dynamic_story_generator import generate_dynamic_story

        for slot in range(count):
            # A failed/timed-out slot must fall back with its OWN assigned
            # trend, not the run's primary trend: claiming a topic the slot was
            # never assigned is fabricated context and corrupts scoring.
            slot_trend = (
                assigned_trends[slot]
                if slot < len(assigned_trends)
                else ("" if is_surreal else normalized_primary)
            )
            slot_prompt = (
                f"{combined}\n\nThis is candidate {slot + 1} of {count}. Use a concept and hook "
                "angle clearly different from the other candidates. Return one JSON story package."
            )
            slot_raw = _call_llm(slot_prompt, provider, config, max_tokens=1800)
            if not slot_raw:
                print(
                    f"      Warning: AI candidate {slot + 1}/{count} failed (empty reply); using canned template"
                )
                stories.append(
                    generate_dynamic_story(
                        archetype, constraints, trend_topic=slot_trend or None
                    )
                )
                continue
            slot_stories = _stories_from_raw(
                slot_raw,
                archetype,
                constraints,
                1,
                trend_topic=slot_trend,
                candidate_trends=assigned_trends[slot:slot + 1],
            )
            if not slot_stories or not slot_stories[0].voice_script:
                print(
                    f"      Warning: AI candidate {slot + 1}/{count} failed (empty reply); using canned template"
                )
                stories.append(
                    generate_dynamic_story(
                        archetype, constraints, trend_topic=slot_trend or None
                    )
                )
                continue
            stories.extend(slot_stories)
        print(f"      Batch: {len(stories)} story variants generated ({count} separate AI calls)")
        return stories

    prompt = combined
    # A full JSON story package is ~1.2-1.5k tokens; 650 truncated responses mid-JSON.
    raw_text = _call_llm(prompt, provider, config, max_tokens=1800)
    
    if not raw_text:
        print("      Falling back to template generation...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        fallback_trends = list(assigned_trends)
        if not fallback_trends:
            fallback_trends = (
                [None] * max(1, count)
                if is_surreal or not normalized_primary
                else [normalized_primary]
            )
        fallback_trends.extend(
            [fallback_trends[-1]] * max(0, count - len(fallback_trends))
        )
        stories = [
            generate_dynamic_story(archetype, constraints, trend_topic=trend)
            for trend in fallback_trends
        ]
        # Cache the template fallback raw marker
        _story_cache[cache_key] = ("__template_fallback__", now)
        _save_story_cache()
        return stories
    
    stories = _stories_from_raw(
        raw_text,
        archetype,
        constraints,
        count,
        trend_topic="" if is_surreal else normalized_primary,
        candidate_trends=assigned_trends,
    )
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


def _stories_from_raw(
    raw_text: str,
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    count: int,
    trend_topic: str = "",
    candidate_trends: Optional[list[str]] = None,
) -> list[StoryOutput]:
    assigned_trends = [
        " ".join(str(topic).split()).strip()
        for topic in (candidate_trends or [])
        if " ".join(str(topic).split()).strip()
    ]
    if not assigned_trends and trend_topic:
        assigned_trends = [trend_topic]

    def trend_for(index: int) -> str:
        if index < len(assigned_trends):
            return assigned_trends[index]
        return trend_topic or (assigned_trends[-1] if assigned_trends else "")

    contracts = parse_contract_variants(raw_text)
    if not contracts and _looks_like_json_payload(raw_text):
        # The strict parser rejected the package (usually truncation or a
        # missing field). Salvage the real narration instead of shipping the
        # JSON blob as prose, which used to become the hook line.
        salvaged = _salvage_contract(raw_text)
        contracts = [salvaged] if salvaged else []

    json_payload = _looks_like_json_payload(raw_text)
    if contracts:
        stories = [
            _raw_to_story(
                contract_to_marked_text(contract),
                archetype,
                constraints,
                contract,
                trend_topic=trend_for(index),
            )
            for index, contract in enumerate(contracts[:count])
        ]
    elif json_payload:
        # Unparseable JSON is never a story. Let the top-up below fill these
        # slots with coherent templates instead of JSON-as-narration.
        print("      Warning: provider returned unparseable JSON; using templates for this slot")
        stories = []
    else:
        variants = _split_batch_response(raw_text, count)
        stories = [
            _raw_to_story(
                variant,
                archetype,
                constraints,
                trend_topic=trend_for(index),
            )
            for index, variant in enumerate(variants[:count])
        ]

    # The animated-fruit lane must stay on one fruit. Prefer AI candidates that
    # name the requested fruit and no other; failing candidates are dropped so
    # the coherent per-fruit template tops the slot up.
    if archetype.content_category == "fruit_animated" and stories:
        coherent = [
            story
            for story in stories
            if fruit_coherence_issue(archetype.name, story.voice_script) is None
        ]
        if len(coherent) != len(stories):
            print(
                "      Dropped "
                f"{len(stories) - len(coherent)} AI candidate(s) that mixed fruit characters"
            )
        stories = coherent

    # Providers occasionally return fewer valid variants than requested. Do
    # not silently reduce the selection pool; deterministic candidates top up
    # the missing slots and keep the requested candidate contract truthful.
    if len(stories) < count:
        from pipeline.dynamic_story_generator import generate_dynamic_story

        print(f"      Warning: only {len(stories)}/{count} AI stories parsed; topping up with canned templates")
        for index in range(len(stories), count):
            stories.append(
                generate_dynamic_story(
                    archetype,
                    constraints,
                    trend_topic=trend_for(index) or None,
                )
            )
    return stories[:count]


def _split_batch_response(text: str, expected: int) -> list[str]:
    """Split a batched response into individual variant texts."""
    parts = re.split(r'---\s*VARIANT\s+\d+\s*---', text, flags=re.IGNORECASE)
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) >= expected:
        return parts[:expected]
    if len(parts) > 0:
        return parts
    return [text]
