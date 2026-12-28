"""Generate a Sideplot cover image with an image model.

The cover is the one image in the package that is allowed to be synthetic, and
it is labelled as such: it never claims to be evidence, it only has to make the
viewer stop. The model, endpoint and key all come from configuration.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import SIDELPLOT_PROFILE, SideplotProfile

DEFAULT_MODEL = "inclusionai/ming-image-0.1-design"
DEFAULT_ENDPOINT = "https://openrouter.ai/api/v1/images/generations"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
#: Only a near-silhouette subject gets help. A frame-extracted cover is still
#: the exact master frame, so moderately lit covers must stay untouched.
SUBJECT_LUMINANCE_FLOOR = 22.0
#: Gentle, local lift applied only to a too-dark subject region, never to the
#: whole frame or to a frame that already reads clearly.
SUBJECT_LIFT = 1.6


@dataclass(frozen=True)
class ThumbnailResult:
    path: Path
    model: str
    prompt: str
    revised_prompt: str = ""
    source_url: str = ""


def cover_prompt(topic: str, hook: str, *, profile: SideplotProfile | None = None) -> str:
    """A cover prompt that reads as a documentary still, not an ad."""
    profile = profile or SIDELPLOT_PROFILE
    return (
        f"Vertical 9:16 key art for a short documentary short about {topic}. "
        f"Subject: {hook.rstrip('.')}. "
        "Mood: clean, modern, calm, slightly cinematic, credible, understated. "
        "Photographic, shallow depth of field, restrained colour, one clearly readable focal subject "
        "sharply lit against a darker uncluttered background, "
        "dark uncluttered space in the lower third for a caption, "
        "no text, no logos, no watermarks, no people's faces in close-up, "
        "no clickbait, no exclamation marks."
    )


def generate_thumbnail(
    prompt: str,
    destination: str | Path,
    *,
    model: str = "",
    api_key: str = "",
    endpoint: str = "",
    reference_image: str | Path | None = None,
    size: str = "1024x1024",
    timeout: float = 180.0,
) -> ThumbnailResult:
    """Render one cover image and save it locally."""
    model = model or os.getenv("SIDELPLOT_THUMBNAIL_MODEL", DEFAULT_MODEL)
    api_key = api_key or os.getenv("OPENROUTER_API_KEY", "").strip()
    endpoint = endpoint or os.getenv("OPENROUTER_IMAGE_ENDPOINT", DEFAULT_ENDPOINT).strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is required to generate a thumbnail")
    payload: dict[str, Any] = {"model": model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
    if size:
        payload["size"] = size
    if reference_image:
        payload["image"] = _as_data_url(Path(reference_image))

    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = (error.read().decode("utf-8", "ignore") or "")[:400]
        raise RuntimeError(f"Thumbnail request failed with HTTP {error.code}: {detail}") from error

    data = (body.get("data") or [{}])[0]
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    if data.get("b64_json"):
        target.write_bytes(base64.b64decode(data["b64_json"]))
    elif data.get("url"):
        _download(data["url"], target)
    else:
        raise RuntimeError("Thumbnail response contained neither image data nor a URL")
    return ThumbnailResult(
        path=target,
        model=model,
        prompt=prompt,
        revised_prompt=str(data.get("revised_prompt", "")),
        source_url=str(data.get("url", "")),
    )


def _as_data_url(path: Path) -> str:
    import mimetypes

    media_type = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{media_type};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def _download(url: str, destination: Path) -> None:
    from pipeline.sideplot_media import download_verified_url

    download_verified_url(url, destination)


def fit_cover(
    source: str | Path,
    destination: str | Path,
    *,
    profile: SideplotProfile | None = None,
) -> Path:
    """Fit supplied cover art to the exact delivery size without distorting it.

    Used when an operator brings their own thumbnail: the image is scaled and
    centre-cropped to 1080x1920, never stretched.
    """
    from PIL import Image

    profile = profile or SIDELPLOT_PROFILE
    target_w, target_h = profile.width, profile.height
    with Image.open(source) as image:
        picture = image.convert("RGB")
        scale = max(target_w / picture.width, target_h / picture.height)
        resized = picture.resize(
            (max(target_w, round(picture.width * scale)), max(target_h, round(picture.height * scale))),
            Image.LANCZOS,
        )
        left = (resized.width - target_w) // 2
        top = (resized.height - target_h) // 2
        canvas = resized.crop((left, top, left + target_w, top + target_h))
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=94)
    return output


def install_cover(
    run_dir: str | Path,
    image: str | Path,
    *,
    profile: SideplotProfile | None = None,
    note: str = "",
) -> Path:
    """Install operator-supplied cover art as the run's single cover file."""
    profile = profile or SIDELPLOT_PROFILE
    folder = Path(run_dir)
    cover = fit_cover(image, folder / "thumbnail.jpg", profile=profile)
    # A review folder holds one cover. The frame-extracted default is replaced,
    # not shadowed by a duplicate under a second name.
    (folder / "cover.jpg").unlink(missing_ok=True)
    _record_cover(folder, "thumbnail.jpg", "operator_supplied", Path(image).name, note)
    return cover


def _record_cover(folder: Path, filename: str, model: str, source: str, note: str = "") -> None:
    metadata_path = folder / "metadata.json"
    if not metadata_path.is_file():
        return
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    record: dict[str, Any] = {
        "file": filename,
        "model": model,
        "synthetic": model not in {"operator_supplied", "frame_from_master"},
        "source": source,
        "size": f"{SIDELPLOT_PROFILE.width}x{SIDELPLOT_PROFILE.height}",
    }
    if note:
        record["note"] = note
    metadata["cover"] = filename
    metadata["thumbnail"] = record
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")


def _lift_dark_subject(canvas: Any) -> Any:
    """Lift a too-dark focal subject in place, feathered into the frame.

    Only the central subject region is touched, and only when it is actually
    dark. A frame whose subject already reads clearly is returned unchanged, so
    this never becomes a global brightening pass over every cover or frame.
    """
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageStat

    width, height = canvas.size
    box = (round(width * 0.15), round(height * 0.05),
           round(width * 0.85), round(height * 0.68))
    region = canvas.crop(box)
    if ImageStat.Stat(region.convert("L")).mean[0] >= SUBJECT_LUMINANCE_FLOOR:
        return canvas
    lifted = ImageEnhance.Brightness(region).enhance(SUBJECT_LIFT)
    region_w, region_h = region.size
    inset = max(1, min(region_w, region_h) // 12)
    mask = Image.new("L", (region_w, region_h), 0)
    ImageDraw.Draw(mask).rectangle((inset, inset, region_w - inset, region_h - inset), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=inset))
    result = canvas.copy()
    result.paste(lifted, (box[0], box[1]), mask)
    return result


#: Shorts overlays its UI on the top and bottom of the frame; cover text stays between these lines
#: on the 1080x1920 reference frame (the old 0.72 * 1920 placement sat below the 1250px line).
SAFE_TOP_Y = 330
SAFE_BOTTOM_Y = 1250
TEXT_COLOUR = (244, 241, 234)
#: WCAG-style minimum for large display text.
MIN_CONTRAST = 3.0


def _luminance(rgb: tuple[float, float, float]) -> float:
    def channel(value: float) -> float:
        value /= 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_behind(canvas: Any, box: tuple[int, int, int, int], scrim: float) -> float:
    """Contrast ratio of the cover text against the region it will sit on, after a dark scrim."""
    from PIL import ImageStat

    region = canvas.crop(box)
    mean = [value * (1.0 - scrim) for value in ImageStat.Stat(region).mean[:3]]
    text, back = _luminance(TEXT_COLOUR), _luminance(tuple(mean))
    return (text + 0.05) / (back + 0.05)


def compose_cover_candidates(
    thumbnail: str | Path,
    destination: str | Path,
    text: str,
    *,
    profile: SideplotProfile | None = None,
    keep_top: float = 1.0,
) -> tuple[Path, dict[str, Any]]:
    """Render up to three covers (text low, middle, high inside the safe zone) and keep the most legible.

    Legibility is the contrast of the text colour against the picture behind it, measured on the
    frame itself, with a slight penalty for busy backgrounds. The record lists every candidate.
    """
    from PIL import Image, ImageDraw, ImageStat

    profile = profile or SIDELPLOT_PROFILE
    source = Image.open(thumbnail).convert("RGB")
    if keep_top < 1.0:
        source = source.crop((0, 0, source.width, max(1, round(source.height * keep_top))))
    target_w, target_h = profile.width, profile.height
    scale = max(target_w / source.width, target_h / source.height)
    resized = source.resize((max(1, round(source.width * scale)), max(1, round(source.height * scale))), Image.LANCZOS)
    left = (resized.width - target_w) // 2
    top = (resized.height - target_h) // 2
    base = _lift_dark_subject(resized.crop((left, top, left + target_w, top + target_h)))
    safe_top, safe_bottom = round(SAFE_TOP_Y * target_h / 1920), round(SAFE_BOTTOM_Y * target_h / 1920)
    lines = _wrap(str(text), 14)[:3]
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not lines:
        base.save(output, "JPEG", quality=94)
        return output, {"path": str(output), "text": "", "candidates": []}

    font = _font(max(64, min(150, (target_w - 200) // max(1, max(len(line) for line in lines)))))
    line_height = int(font.size * 1.2)
    block_h = line_height * len(lines)
    band = safe_bottom - safe_top - block_h
    anchors = {"low": safe_bottom - 40 - block_h, "middle": safe_top + band // 2, "high": safe_top + 40}
    scrim = 0.38
    scored = []
    for name, y0 in anchors.items():
        y0 = max(safe_top, min(y0, safe_bottom - block_h))
        box = (0, y0 - 20, target_w, y0 + block_h + 20)
        region = base.crop(box)
        busy = ImageStat.Stat(region.convert("L")).stddev[0] / 255.0
        ratio = _contrast_behind(base, box, scrim)
        scored.append({"position": name, "y": y0, "contrast": round(ratio, 2), "score": round(ratio - 2.0 * busy, 3)})
    best = max(scored, key=lambda item: item["score"])

    canvas = base.copy().convert("RGBA")
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(layer)
    ldraw.rectangle((0, best["y"] - 20, target_w, best["y"] + block_h + 20), fill=(8, 10, 14, round(255 * scrim)))
    canvas = Image.alpha_composite(canvas, layer).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    y = best["y"]
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font)
        x = (target_w - (box[2] - box[0])) // 2
        draw.text((x, y), line, font=font, fill="#f4f1ea", stroke_width=6, stroke_fill="#101216")
        y += line_height
    canvas.save(output, "JPEG", quality=94)
    return output, {
        "path": str(output),
        "text": " ".join(lines),
        "position": best["position"],
        "contrast": best["contrast"],
        "legible": best["contrast"] >= MIN_CONTRAST,
        "candidates": scored,
    }


def compose_cover(
    thumbnail: str | Path,
    destination: str | Path,
    text: str,
    *,
    profile: SideplotProfile | None = None,
    keep_top: float = 1.0,
) -> Path:
    """Fit the cover to 9:16 and set the title inside the Shorts safe zone (see compose_cover_candidates).

    ``keep_top`` trims the bottom of a frame lifted from the video, so the
    burned-in caption never collides with the cover title. A generated image
    has no captions and keeps its full height.
    """
    return compose_cover_candidates(thumbnail, destination, text, profile=profile, keep_top=keep_top)[0]


def _wrap(text: str, limit: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in str(text).split():
        candidate = f"{current} {word}".strip()
        if len(candidate) > limit and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _font(size: int) -> Any:
    from PIL import ImageFont

    bundled = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "Montserrat-ExtraBold.ttf"
    for candidate in (str(bundled), "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


def generate_cover(
    run_dir: str | Path,
    *,
    title: str,
    topic: str,
    model: str = "",
    reference_frame: str | Path | None = None,
    profile: SideplotProfile | None = None,
) -> Path:
    """Produce ``thumbnail.jpg`` and promote it to the package ``cover.jpg``."""
    profile = profile or SIDELPLOT_PROFILE
    folder = Path(run_dir)
    prompt = cover_prompt(topic, title, profile=profile)
    raw = generate_thumbnail(
        prompt,
        folder / ".thumbnail_raw.png",
        model=model,
        reference_image=reference_frame,
        size="1024x1024",
    )
    cover = compose_cover(raw.path, folder / "thumbnail.jpg", title, profile=profile)
    (folder / "cover.jpg").unlink(missing_ok=True)
    _record_cover(folder, "thumbnail.jpg", raw.model, "generated")
    (folder / ".thumbnail_raw.png").unlink(missing_ok=True)
    return cover
