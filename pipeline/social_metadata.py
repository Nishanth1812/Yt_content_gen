"""Copy-ready posting metadata derived from a supplied topic and script."""

from __future__ import annotations

import re
from typing import Any


def _hashtags(topic: str, script: str) -> list[str]:
    ignored = {"about", "after", "before", "because", "could", "every", "first", "from", "have", "into", "just", "more", "most", "that", "their", "there", "these", "this", "through", "what", "when", "where", "which", "with", "would"}
    words = re.findall(r"[\w]+", f"{topic} {script}", re.UNICODE)
    tags = []
    seen = set()
    for word in words:
        tag = word.casefold()
        if len(tag) < 4 or tag in ignored or tag in seen:
            continue
        seen.add(tag)
        tags.append(f"#{tag}")
        if len(tags) == 5:
            break
    return tags


def build_social_metadata(brief, pexels_sources: list[dict]) -> dict[str, Any]:
    hook = brief.script.strip().splitlines()[0].strip()
    hook = re.split(r"(?<=[.!?])\s+", hook, maxsplit=1)[0].strip()
    title = hook.rstrip(".!? ") or brief.topic.strip()
    hashtags = _hashtags(brief.topic, brief.script)
    credits = [
        f"Stock footage: {item.get('creator', 'Pexels creator')} on Pexels — {item.get('video_url', '')}"
        for item in pexels_sources
        if item.get("provider") == "pexels" and item.get("video_url")
    ]
    credit_text = "\n".join(credits)
    handle = brief.brand.handle
    youtube = {
        "title": title[:100],
        "description": f"{brief.topic}\n\n{brief.cta}\n\n{handle}\n\n{credit_text}".strip(),
        "tags": [tag[1:] for tag in hashtags],
        "pinned_comment": f"What stood out to you about {brief.topic}?",
        "video_file": "final.mp4",
        "thumbnail_file": "thumbnail.jpg",
    }
    instagram = {
        "caption": "\n\n".join(part for part in (title, brief.cta, handle, " ".join(hashtags), credit_text) if part),
        "hashtags": hashtags,
        "cover_note": title,
        "alt_text": f"Vertical captioned video about {brief.topic}.",
        "video_file": "final.mp4",
        "thumbnail_file": "thumbnail.jpg",
    }
    return {
        "youtube": youtube,
        "instagram": instagram,
        "stock_credits": credits,
    }
