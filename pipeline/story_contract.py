"""Structured LLM response contract for script and production planning."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping


STAGES = ("declare", "assess", "isolate", "process", "build", "reveal")


@dataclass(frozen=True)
class StoryBrief:
    topic: str = ""
    constraints: Any = field(default_factory=dict)
    author_content: str = ""
    fiction: bool = False


@dataclass(frozen=True)
class StoryAttempt:
    provider: str
    model: str = ""
    error: str = ""


class StoryProviderError(RuntimeError):
    def __init__(self, message: str, attempts: list[StoryAttempt] | None = None):
        super().__init__(message)
        self.attempts = list(attempts or [])


def _extract_json_object(raw_text: str) -> Any | None:
    text = (raw_text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Some providers add one sentence before the JSON. Restrict recovery to
    # the first balanced-looking object so arbitrary prose is never trusted as
    # a valid production contract.
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


def validate_contract(payload: Mapping[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return False, ["contract must be an object"]

    stages = payload.get("stages")
    if not isinstance(stages, Mapping):
        errors.append("stages must be an object containing all six narrative stages")
    else:
        for stage in STAGES:
            if not str(stages.get(stage, "")).strip():
                errors.append(f"stages.{stage} is required")

    narration = str(payload.get("narration", "")).strip()
    if not narration:
        errors.append("narration is required")

    hook = str(payload.get("hook", "")).strip()
    if not hook:
        errors.append("hook is required")

    visual_beats = payload.get("visual_beats", [])
    if visual_beats is not None and not isinstance(visual_beats, list):
        errors.append("visual_beats must be an array")

    narration_segments = payload.get("narration_segments", [])
    if narration_segments is not None:
        if not isinstance(narration_segments, list):
            errors.append("narration_segments must be an array")
        else:
            for index, segment in enumerate(narration_segments):
                if not isinstance(segment, Mapping):
                    errors.append(f"narration_segments[{index}] must be an object")
                elif not str(segment.get("text", "")).strip():
                    errors.append(f"narration_segments[{index}].text is required")

    return not errors, errors


def parse_contract_variants(raw_text: str) -> list[dict[str, Any]]:
    """Return valid structured variants; legacy marker text returns []."""
    payload = _extract_json_object(raw_text)
    if isinstance(payload, Mapping) and isinstance(payload.get("variants"), list):
        candidates = payload["variants"]
    elif isinstance(payload, Mapping):
        candidates = [payload]
    elif isinstance(payload, list):
        candidates = payload
    else:
        return []

    variants: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        valid, _ = validate_contract(candidate)
        if valid:
            variants.append(dict(candidate))
    return variants


def contract_to_marked_text(contract: Mapping[str, Any]) -> str:
    """Bridge structured output into the existing six-stage parser."""
    stages = contract.get("stages")
    if isinstance(stages, Mapping):
        lines = [f"[{stage.upper()}] {str(stages.get(stage, '')).strip()}" for stage in STAGES]
        return "\n".join(lines)
    return str(contract.get("narration", "")).strip()


def contract_summary(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only safe, small production fields for manifests and logs."""
    return {
        "concept": str(contract.get("concept", "")).strip(),
        "hook": str(contract.get("hook", "")).strip(),
        "audience_promise": str(contract.get("audience_promise", "")).strip(),
        "visual_beats": contract.get("visual_beats", []),
        "narration_segments": contract.get("narration_segments", []),
        "audio_cues": contract.get("audio_cues", []),
        "audio_direction": str(contract.get("audio_direction", "")).strip(),
        "self_critique": contract.get("self_critique", {}),
    }
