"""Turn a finished narration script into a Roblox story entry."""

from __future__ import annotations

import json
import re
from pathlib import Path

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", value.lower())
    return slug or "story"


def split_script(text: str) -> list[str]:
    """One shot per spoken line. Blank lines and sentence ends both split."""
    lines: list[str] = []
    for block in text.replace("\r\n", "\n").split("\n"):
        piece = " ".join(block.split())
        if not piece or piece.startswith("#"):
            continue
        if piece.upper().startswith(("VOICE:", "VISUAL:", "SFX:", "TEXT:", "MOVE:", "TRANSITION:")):
            if piece.upper().startswith("VOICE:"):
                piece = piece.split(":", 1)[1].strip()
            else:
                continue
        parts = [part.strip() for part in _SENTENCE.split(piece) if part.strip()]
        lines.extend(parts or [piece])
    if len(lines) < 4:
        raise ValueError("a Roblox script needs at least four spoken lines")
    return lines


def _line_ids(count: int) -> list[str]:
    ids = ["hook"]
    for index in range(1, count - 1):
        ids.append(f"line{index + 1}")
    ids.append("loop")
    return ids


def story_from_script(
    text: str,
    *,
    slug: str,
    topic: str = "",
    title: str = "",
) -> dict:
    """Build a stories.json entry the Roblox builder can lint, voice and render."""
    spoken = split_script(text)
    ids = _line_ids(len(spoken))
    hook = spoken[0]
    chosen = title.strip() or "The TOWN Rule 😳"
    if not any(ord(char) >= 0x2600 for char in chosen):
        chosen = f"{chosen} 😳"
    if len(re.findall(r"\b[A-Z]{2,}\b", chosen)) != 1:
        chosen = "The TOWN Rule 😳"
    titles = [
        chosen,
        "Your CRUSH Heard Everything 😳",
        "Never SAY That Here 🤫",
        "The RULE Found You First 💀",
        "One LOOK Changed Lunch 😳",
    ]
    titles = list(dict.fromkeys(titles))
    while len(titles) < 5:
        titles.append(f"The TOWN Secret {len(titles)} 😳")
    mid = max(1, len(ids) // 2)
    return {
        "meta": {
            "title": titles[0],
            "titles": titles,
            "hook_type": "story",
            "trigger": "surprise",
            "short": True,
            "stakes": ids[min(2, mid - 1)],
            "head_fake": ids[min(mid, len(ids) - 2)],
            "payoff": ids[max(mid, len(ids) - 2)],
            "send_to": "your crush",
            "hook": hook,
            "question": "What would you do in this town?",
            "hashtags": "#roblox #robloxstory #storytime #crush",
            "alt": topic.strip() or hook,
        },
        "lines": [[line_id, line, 0.05, []] for line_id, line in zip(ids, spoken)],
        "slug": slug,
    }


def load_script(path: Path, *, slug: str = "", topic: str = "", title: str = "") -> tuple[str, dict]:
    """Read a .txt script or a stories.json-style object and return slug plus story."""
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    chosen = slugify(slug or path.stem)
    if path.suffix.lower() == ".json":
        payload = json.loads(raw)
        if "lines" in payload and "meta" in payload:
            return chosen, payload
        if chosen in payload:
            return chosen, payload[chosen]
        raise ValueError(f"{path} is not a Roblox story object")
    return chosen, story_from_script(raw, slug=chosen, topic=topic, title=title)
