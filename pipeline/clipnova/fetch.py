"""ClipNova auto-discovery of trending gaming clips.

Uses the YouTube Data API v3 (``YOUTUBE_API_KEY``) to pull the most popular
gaming videos from the last 24 hours, and optionally the Twitch Helix API
(``TWITCH_CLIENT_ID`` + ``TWITCH_CLIENT_SECRET``) for top game clips. Sources
are returned as ``ClipSource`` entries ready for the normal download/stage
pipeline.
"""

from __future__ import annotations

import os
import urllib.request
from datetime import datetime, timedelta, timezone

from .models import ClipSource

_YOUTUBE_GAMING_CATEGORY = "20"  # Gaming
_YOUTUBE_DAYS_BACK = 1


class FetchError(RuntimeError):
    """Raised when no trending gaming clips can be discovered."""


def _slugify(text: str) -> str:
    import re

    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip(".-")
    return slug[:60] or "clip"


def _load_env() -> None:
    """Load .env from the project root once; ignore failures."""
    try:
        from dotenv import load_dotenv
        from pathlib import Path

        load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")
    except Exception:
        pass


def _youtube_api_key() -> str:
    _load_env()
    key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not key:
        raise FetchError("YOUTUBE_API_KEY is not set; add it to .env to auto-fetch clips")
    return key


def fetch_trending_sources(
    max_clips: int = 3,
    max_source_minutes: int = 30,
    region: str = "US",
    exclude_keys: set[str] | None = None,
) -> list[ClipSource]:
    """Discover trending gaming clips and return them as sources.

    YouTube is attempted first. If ``TWITCH_CLIENT_ID`` and
    ``TWITCH_CLIENT_SECRET`` are present in the environment, Twitch clips are
    appended. Videos longer than ``max_source_minutes`` minutes are skipped.
    Sources whose identity key appears in ``exclude_keys`` are dropped.

    Raises:
        FetchError: when nothing could be discovered.
    """
    sources: list[ClipSource] = []
    errors: list[str] = []
    exclude_keys = set(exclude_keys or ())

    _load_env()
    try:
        sources.extend(_fetch_youtube(max_clips, max_source_minutes, region))
    except FetchError as exc:
        errors.append(str(exc))

    twitch_id = os.getenv("TWITCH_CLIENT_ID", "").strip()
    twitch_secret = os.getenv("TWITCH_CLIENT_SECRET", "").strip()
    if twitch_id and twitch_secret:
        try:
            sources.extend(_fetch_twitch(max_clips, twitch_id, twitch_secret))
        except FetchError as exc:
            errors.append(str(exc))
    else:
        errors.append("Twitch auto-fetch skipped (set TWITCH_CLIENT_ID/TWITCH_CLIENT_SECRET)")

    from .used_clips import source_key
    excluded = {s for s in sources if source_key(s) in exclude_keys}
    if excluded:
        print(f"      Skipped {len(excluded)} already-rendered clip(s)")
    sources = [s for s in sources if source_key(s) not in exclude_keys]

    if not sources:
        detail = "; ".join(errors) or "no sources discovered"
        raise FetchError(f"No trending gaming clips found: {detail}")
    return sources[: max_clips * 2]


def _fetch_youtube(
    max_clips: int, max_source_minutes: int, region: str
) -> list[ClipSource]:
    import json
    import urllib.parse

    api_key = _youtube_api_key()
    published_after = (
        datetime.now(timezone.utc) - timedelta(days=_YOUTUBE_DAYS_BACK)
    ).isoformat()

    params = {
        "part": "snippet,contentDetails,statistics",
        "chart": "mostPopular",
        "videoCategoryId": _YOUTUBE_GAMING_CATEGORY,
        "regionCode": region,
        "maxResults": max(50, max_clips * 4),
        "publishedAfter": published_after,
        "key": api_key,
    }
    url = "https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
    except Exception as exc:
        raise FetchError(f"YouTube API request failed: {exc}") from exc

    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise FetchError(f"YouTube API returned invalid JSON: {exc}") from exc
    if "error" in data:
        raise FetchError(f"YouTube API error: {data['error']}")

    sources: list[tuple[ClipSource, int]] = []
    for item in data.get("items", []):
        snippet = item.get("snippet", {})
        if snippet.get("liveBroadcastContent") in ("live", "upcoming"):
            continue
        duration = _iso8601_to_seconds(item.get("contentDetails", {}).get("duration", ""))
        if duration <= 0 or duration > max_source_minutes * 60:
            continue

        video_id = item.get("id")
        if not video_id:
            continue
        title = snippet.get("title", "") or "trending gaming clip"
        views = int(item.get("statistics", {}).get("viewCount", "0") or 0)
        sources.append(
            (
                ClipSource(
                    clip_id=_slugify(title) or f"yt-{video_id}",
                    download_url=f"https://www.youtube.com/watch?v={video_id}",
                    title=title,
                    game="Gaming",
                    tags=("trending", "gaming", "viral", "shorts"),
                ),
                views,
            )
        )

    if not sources:
        raise FetchError("YouTube returned no trending gaming videos in the last 24 hours")
    sources.sort(key=lambda pair: pair[1], reverse=True)
    return [source for source, _ in sources[:max_clips]]


def _fetch_twitch(
    max_clips: int, client_id: str, client_secret: str
) -> list[ClipSource]:
    token = _twitch_app_token(client_id, client_secret)
    headers = {
        "Client-ID": client_id,
        "Authorization": f"Bearer {token}",
    }

    games = _twitch_get(
        "https://api.twitch.tv/helix/games/top?first=5", headers
    ).get("data", [])
    if not games:
        raise FetchError("Twitch returned no top games")

    sources: list[ClipSource] = []
    for game in games:
        game_id = game.get("id")
        if not game_id:
            continue
        clips = _twitch_get(
            f"https://api.twitch.tv/helix/clips?game_id={game_id}&first=5&started_at="
            f"{(datetime.now(timezone.utc) - timedelta(days=1)).isoformat()}"
            f"&ended_at={datetime.now(timezone.utc).isoformat()}",
            headers,
        ).get("data", [])
        for clip in clips:
            clip_id = clip.get("id")
            url = clip.get("url")
            if not clip_id or not url:
                continue
            sources.append(
                ClipSource(
                    clip_id=f"twitch-{clip_id}",
                    download_url=url,
                    title=clip.get("title", "") or f"{game.get('name', 'Gaming')} clip",
                    game=game.get("name", "Gaming"),
                    tags=("trending", "gaming", "viral", "shorts"),
                )
            )
            if len(sources) >= max_clips:
                return sources
    if not sources:
        raise FetchError("Twitch returned no clips for the top games")
    return sources


def _twitch_app_token(client_id: str, client_secret: str) -> str:
    import urllib.parse
    import urllib.request

    data = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        }
    ).encode()
    request = urllib.request.Request(
        "https://id.twitch.tv/oauth2/token", data=data, method="POST"
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = response.read()
    import json

    body = json.loads(payload)
    token = body.get("access_token")
    if not token:
        raise FetchError("Twitch token request failed")
    return token


def _twitch_get(url: str, headers: dict) -> dict:
    import json
    import urllib.request

    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _iso8601_to_seconds(duration: str) -> int:
    """Convert an ISO-8601 duration (``PT1H2M3S``) to total seconds."""
    import re

    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not match:
        return 0
    hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds
