"""
Trending topic searcher for YouTube Shorts content.
Real data first: a fresh ``sideplot_niche_research`` report (public YouTube Data
API numbers) supplies verified topics. Only when none exists does it ask an LLM,
and those suggestions are labelled UNVERIFIED (``verified=False``): a model has
no live view of YouTube, so they are brainstorm angles, not measured trends.
"""

import re
from datetime import date
from dataclasses import dataclass


@dataclass
class TrendingTopic:
    topic: str
    reason: str
    suggested_category: str = "mystery"
    verified: bool = False  # True only for topics backed by a real-data report
    source: str = "llm_unverified"


TRENDING_PROMPT = f"""You are a YouTube Shorts trend analyst. Suggest angles that may be working across ALL Shorts niches right now ({date.today():%B %Y}).

Categories to scan: horror, psychology, mystery, motivation, social commentary, shock, reddit confessions, conspiracy, controversy, creepy_story.

Return 5 distinct topics with the highest current potential for retention, CTR, comment engagement, and rewatchability. Rank them from strongest to weakest. Prefer specific searchable subjects over generic categories. Do not invent a claim that requires verification; describe a trend angle that can be fictionalized safely in the story.

Format each line as:
1. [Topic 2-6 words] — [why it's working, emotional trigger] — CATEGORY: [one of: mystery/reddit_story/psychology/shock/controversy/social_commentary/motivation/unbelievable/conspiracy/creepy_story]

No preamble. No extra text."""

VALID_CATEGORIES = {
    "mystery", "reddit_story", "psychology", "shock", "controversy",
    "social_commentary", "motivation", "unbelievable", "conspiracy", "creepy_story",
}


def search_trending_topics(provider: str = "gemini") -> list[TrendingTopic]:
    """Search for current trending topics across ALL YouTube Shorts niches.

    Returns real-data topics when a fresh niche-research report exists
    (``verified=True``), else LLM suggestions labelled unverified, else [] on failure.
    """
    real = _topics_from_niche_research()
    if real:
        return real
    try:
        if provider == "gemini":
            return _search_via_gemini()
        return _search_via_groq()
    except Exception as e:
        print(f"      Warning: Trending search failed: {e}")
        return []


def _topics_from_niche_research() -> list[TrendingTopic]:
    try:
        from pipeline.sideplot_niche_research import latest_report, topics_from_report

        report = latest_report()
        rows = topics_from_report(report) if report else []
    except Exception:  # noqa: BLE001 - no report, no credentials, bad file: fall through to the LLM path
        return []
    return [TrendingTopic(row["topic"], row["reason"], "mystery", verified=True, source="youtube_niche_research")
            for row in rows]


def _search_via_gemini() -> list[TrendingTopic]:
    from core.gemini_client import generate_gemini_text
    from core.model_config import GEMINI_MODEL

    try:
        text = generate_gemini_text(
            None,
            TRENDING_PROMPT,
            model=GEMINI_MODEL,
            max_output_tokens=768,
        )
        return _parse_trending_response(text) if text else []
    except Exception as error:
        print(f"      Trending search error (OpenRouter → Gemini fallback): {error}")
        return []


def _search_via_groq() -> list[TrendingTopic]:
    from groq import Groq
    from core.api_keys import groq_keys
    from core.model_config import GROQ_FAST_MODEL

    kr = groq_keys()
    attempts = max(kr.count, 1) * 2

    for attempt in range(attempts):
        key = kr.current()
        if not key:
            return []

        try:
            client = Groq(api_key=key)
            response = client.chat.completions.create(
                model=GROQ_FAST_MODEL,
                messages=[{"role": "user", "content": TRENDING_PROMPT}],
                temperature=0.8,
                max_tokens=768,
            )
            if response.choices:
                return _parse_trending_response(response.choices[0].message.content.strip())
            return []
        except Exception as e:
            if kr.is_ratelimit_error(e) and kr.count > 1:
                kr.rotate()
                print(f"      Groq rate limited, rotating key ({kr.count} keys)")
                continue
            print(f"      Trending search error: {e}")
            return []

    return []


def _parse_trending_response(text: str) -> list[TrendingTopic]:
    """Parse the structured response into TrendingTopic objects."""
    topics: list[TrendingTopic] = []

    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue

        match = re.match(r"^\d+[\.\)]\s*(.*)", line)
        if not match:
            continue

        content = match.group(1).strip()

        # Try to extract category
        category = "mystery"
        cat_match = re.search(r"CATEGORY:\s*(\w+)", content, re.IGNORECASE)
        if cat_match:
            cat = cat_match.group(1).lower()
            if cat in VALID_CATEGORIES:
                category = cat
            content = content[: cat_match.start()].strip().rstrip("-–— ")

        # Split on em-dash or hyphen surrounded by spaces
        parts = re.split(r"\s*[—–\-]\s*", content, maxsplit=1)
        topic = parts[0].strip().rstrip(",")
        reason = parts[1].strip() if len(parts) > 1 else ""

        if topic and len(topic) > 3:
            topics.append(TrendingTopic(
                topic=topic,
                reason=f"[unverified LLM suggestion] {reason}".strip(),
                suggested_category=category,
            ))

    return topics[:5]
