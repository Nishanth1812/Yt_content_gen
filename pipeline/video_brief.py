"""Validated, reproducible input for user-directed short-form videos."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass(frozen=True)
class ChannelBrand:
    name: str
    handle: str
    primary_color: str = "#FFFFFF"
    accent_color: str = "#EAB308"
    font: str = "Arial"
    logo: Path | None = None
    voice_reference: Path | None = None
    voice_reference_text: str = ""


@dataclass(frozen=True)
class VideoBrief:
    path: Path
    topic: str
    script: str
    brand: ChannelBrand
    visuals: tuple[Path, ...]
    cta: str = ""
    input_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe snapshot without provider credentials."""
        return {
            "topic": self.topic,
            "script": self.script,
            "brand": {
                "name": self.brand.name,
                "handle": self.brand.handle,
                "primary_color": self.brand.primary_color,
                "accent_color": self.brand.accent_color,
                "font": self.brand.font,
                "logo": str(self.brand.logo) if self.brand.logo else None,
                "voice_reference": (
                    str(self.brand.voice_reference)
                    if self.brand.voice_reference
                    else None
                ),
                "voice_reference_text": self.brand.voice_reference_text,
            },
            "visuals": [str(path) for path in self.visuals],
            "cta": self.cta,
            "input_hash": self.input_hash,
        }


def _required_text(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Brief field '{name}' must be a non-empty string")
    return value


def _media_file(value: Any, field: str, brief_dir: Path) -> Path | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError(f"Brief field '{field}' must be a file path")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = brief_dir / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"Brief media file does not exist: {field}={path}")
    return path


def _fingerprint(payload: Mapping[str, Any], media_paths: list[Path]) -> str:
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    for path in media_paths:
        digest.update(str(path).encode("utf-8"))
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def load_video_brief(path: str | Path) -> VideoBrief:
    """Read and validate a JSON brief, resolving media beside the brief."""
    source = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Brief must be readable valid JSON: {source}") from error
    if not isinstance(payload, Mapping):
        raise ValueError("Brief root must be a JSON object")

    topic = _required_text(payload, "topic").strip()
    script = _required_text(payload, "script")
    brand_data = payload.get("brand")
    if not isinstance(brand_data, Mapping):
        raise ValueError("Brief field 'brand' must be an object")
    name = _required_text(brand_data, "name").strip()
    handle = _required_text(brand_data, "handle").strip()

    colors: dict[str, str] = {}
    for key, default in (("primary_color", "#FFFFFF"), ("accent_color", "#EAB308")):
        color = brand_data.get(key, default)
        if not isinstance(color, str) or not _COLOR.fullmatch(color):
            raise ValueError(f"Brand field '{key}' must be a six-digit hex color")
        colors[key] = color.upper()

    logo = _media_file(brand_data.get("logo"), "brand.logo", source.parent)
    voice_reference = _media_file(
        brand_data.get("voice_reference"), "brand.voice_reference", source.parent
    )
    raw_visuals = payload.get("visuals", [])
    if not isinstance(raw_visuals, list):
        raise ValueError("Brief field 'visuals' must be an array of file paths")
    visuals = tuple(
        media
        for index, value in enumerate(raw_visuals)
        if (media := _media_file(value, f"visuals[{index}]", source.parent)) is not None
    )
    voice_reference_text = brand_data.get("voice_reference_text", "")
    if not isinstance(voice_reference_text, str):
        raise ValueError("Brand field 'voice_reference_text' must be a string")
    cta = payload.get("cta", "")
    if not isinstance(cta, str):
        raise ValueError("Brief field 'cta' must be a string")
    font = brand_data.get("font", "Arial")
    if not isinstance(font, str) or not font.strip():
        raise ValueError("Brand field 'font' must be a non-empty string")

    brand = ChannelBrand(
        name=name,
        handle=handle,
        primary_color=colors["primary_color"],
        accent_color=colors["accent_color"],
        font=font.strip(),
        logo=logo,
        voice_reference=voice_reference,
        voice_reference_text=voice_reference_text,
    )
    canonical = {
        "topic": topic,
        "script": script,
        "brand": {
            "name": name,
            "handle": handle,
            "primary_color": brand.primary_color,
            "accent_color": brand.accent_color,
            "font": brand.font,
            "voice_reference_text": voice_reference_text,
        },
        "cta": cta,
        "visuals": [str(item) for item in visuals],
    }
    media = [item for item in (logo, voice_reference, *visuals) if item is not None]
    return VideoBrief(
        path=source,
        topic=topic,
        script=script,
        brand=brand,
        visuals=visuals,
        cta=cta.strip(),
        input_hash=_fingerprint(canonical, media),
    )
