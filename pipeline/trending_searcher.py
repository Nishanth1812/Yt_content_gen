"""
Trending topic searcher for YouTube Shorts content.
Scans broadly across ALL niches to find what's currently resonating,
then returns topics with suggested categories so the pipeline can
pick the strongest trend to create content for.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TrendingTopic:
    topic: str
    reason: str
    suggested_category: str = "mystery"


TRENDING_PROMPT = """You are a YouTube Shorts trend analyst. Identify what's currently working across ALL Shorts niches right now (June 2026).

Categories to scan: horror, psychology, mystery, motivation, social commentary, shock, reddit confessions, conspiracy, controversy, creepy_story.

Return 5 topics with the highest potential for retention, CTR, comment engagement, and rewatchability.

Format each line as:
1. [Topic 2-6 words] — [why it's working, emotional trigger] — CATEGORY: [one of: mystery/reddit_story/psychology/shock/controversy/social_commentary/motivation/unbelievable/conspiracy/creepy_story]

No preamble. No extra text."""

VALID_CATEGORIES = {
    "mystery", "reddit_story", "psychology", "shock", "controversy",
    "social_commentary", "motivation", "unbelievable", "conspiracy", "creepy_story",
}


def search_trending_topics(provider: str = "gemini") -> list[TrendingTopic]:
    """Search for current trending topics across ALL YouTube Shorts niches.

    Returns a list of TrendingTopic objects sorted by relevance,
    or an empty list on failure.
    """
    try:
        if provider == "gemini":
            return _search_via_gemini()
        return _search_via_groq()
    except Exception as e:
        print(f"      Warning: Trending search failed: {e}")
        return []


def _search_via_gemini() -> list[TrendingTopic]:
    import google.generativeai as genai
    from core.api_keys import gemini_keys

    kr = gemini_keys()
    attempts = max(kr.count, 1) * 2

    for attempt in range(attempts):
        key = kr.current()
        if not key:
            return []

        try:
            genai.configure(api_key=key)
            model = genai.GenerativeModel("gemini-2.0-flash")
            response = model.generate_content(
                TRENDING_PROMPT,
                generation_config={"temperature": 0.8, "max_output_tokens": 768},
            )
            if response.text:
                return _parse_trending_response(response.text.strip())
            return []
        except Exception as e:
            if kr.is_ratelimit_error(e) and kr.count > 1:
                kr.rotate()
                print(f"      Gemini rate limited, rotating key ({kr.count} keys)")
                continue
            print(f"      Trending search error: {e}")
            return []

    return []


def _search_via_groq() -> list[TrendingTopic]:
    from groq import Groq
    from core.api_keys import groq_keys

    kr = groq_keys()
    attempts = max(kr.count, 1) * 2

    for attempt in range(attempts):
        key = kr.current()
        if not key:
            return []

        try:
            client = Groq(api_key=key)
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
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
                reason=reason,
                suggested_category=category,
            ))

    return topics[:5]
