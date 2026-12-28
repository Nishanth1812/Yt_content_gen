"""Public YouTube niche research for Sideplot: read-only, quota-bounded, local-only.

This module answers one question: "what does public YouTube data show about
these explicitly supplied niche queries right now?" It does that with the
YouTube Data API v3, nothing else:

* Read-only. The only credential used is the existing local read-only
  (``youtube.readonly``) OAuth token, and only in :func:`build_service` /
  ``main()``. The research code itself takes an injected ``service`` object;
  tests never touch the network. No paid or billing-gated API is used; quota
  is the only cost and every run is hard-bounded by ``max_calls``.
* Explicit input. The caller supplies the queries. Nothing here invents a
  topic, niche or keyword, and nothing from the output is a licence to copy
  anyone's story, title or format.
* Public data only. Statistics are the public counters on videos.list.
  Competitor retention, watch time and traffic sources are private to each
  channel and are deliberately not collected or estimated.
* Local output only. The JSON report is written to a user-private path
  (default: ``~/SideplotAnalytics/sideplot_niche_research_<date>.json``).
  A path inside the repository is refused. The report contains no tokens,
  keys or private channel data.
* Evidence, not truth. Every record carries its provenance (sample window,
  search selection bias, call budget, caveats). Trends in this file are
  directional public-market signals, never proof that a Sideplot video will
  perform, and never a causal claim about why any video performed.

Run ``python -m pipeline.sideplot_niche_research --query "submarine sirens"
--query "cold war signals"`` to write a report. Use ``--config config.json``
for a reusable explicit query config. Nothing here runs as part of the build;
a scheduler can call ``run_daily(queries)`` (never raises) and consumers read ``latest_report()``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "sideplot_niche_research/v1"
SHORTS_MAX_SECONDS = 60
VIDEO_BATCH = 50
MAX_RESULTS_PER_QUERY_CAP = 50
DEFAULT_MAX_RESULTS_PER_QUERY = 10
DEFAULT_MAX_CALLS = 12
ABSOLUTE_MAX_CALLS = 100
DEFAULT_WINDOW_DAYS = 90
MAX_WINDOW_DAYS = 365
SEARCH_VIDEO_DURATION = "short"  # <4 minutes; a coarse pre-filter only
ALLOWED_ORDERS = frozenset({"relevance", "date", "rating", "title", "viewCount", "videoCount"})
READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
DEFAULT_TOKEN_PATH = Path.home() / ".sideplot_brand_analytics_token.json"
DEFAULT_OUTPUT_DIR = Path.home() / "SideplotAnalytics"
REPO_ROOT = Path(__file__).resolve().parents[2]

_ISO_DURATION = re.compile(r"^P(?!.*[YWRD])T(?:([0-9]+)H)?(?:([0-9]+)M)?(?:([0-9]+)S)?$")
_SEARCH_COST_NOTE = "each search.list call costs 100 quota units; videos.list costs 1 unit per batch of <=50 ids"

_PLANNER_USE = (
    "Directional public-market evidence only. Do not copy stories, titles, hooks or formats from these "
    "videos. Do not treat rank, view counts or ratios in this file as proof of what will work for Sideplot; "
    "combine with Sideplot's own analytics and editorial judgement, and say what side of a hypothesis any "
    "decision rests on. Nothing here is a causal claim."
)

_CAVEATS = (
    "Public YouTube Data API v3 data only. Competitor retention, watch time, traffic sources and audience "
    "demographics are private to each channel and are not collected or estimated.",
    "search.list returns a ranked subset, not a random sample: results carry search selection bias toward "
    "what YouTube surfaces for the query (usually recent, engaging or already-performing videos). Medians "
    "describe that subset, not the niche as a whole.",
    "View, like and comment counters are public totals at fetch time and lag or freeze for some videos; "
    "hidden like/comment counts are recorded as missing, never as zero.",
    "Videos are filtered to an actual contentDetails duration of <=60 seconds; the search-level "
    "videoDuration='short' pre-filter only excludes >=4-minute videos and is not the enforcement of the "
    "60-second rule.",
    "No causality is implied or measured: nothing in this file shows that a topic, format or posting time "
    "will make a Sideplot video perform, or why any listed video performed.",
    "Private, unlisted and deleted videos never appear; zero-result and partial pages are recorded as-is.",
    "Own-channel videos are excluded when the own channel id is known; the exclusion is by channel id, not "
    "by title or handle.",
    "This file contains no OAuth tokens, API keys or private channel analytics, and no data from it is sent "
    "anywhere except the local path you choose.",
    _SEARCH_COST_NOTE + "; max_calls hard-bounds the run.",
)


def parse_duration_seconds(value: Any) -> int | None:
    """Parse a YouTube ISO 8601 duration (PTnHnMnS) into whole seconds.

    Returns ``None`` for anything unexpected rather than guessing; a video
    whose duration cannot be parsed is excluded from the <=60s filter and
    counted, never silently kept.
    """
    text = str(value or "").strip().upper()
    match = _ISO_DURATION.match(text)
    if not match:
        return None
    hours, minutes, seconds = (int(part) for part in match.groups(default="0"))
    if hours == minutes == seconds == 0 and text != "PT0S":
        return None
    return hours * 3600 + minutes * 60 + seconds


def _safe_int(value: Any) -> int | None:
    try:
        if isinstance(value, bool):
            return None
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _safe_error(exc: BaseException) -> dict[str, Any]:
    """An error record that can never carry a URL, key or response body."""
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    if isinstance(status, int):
        return {"status": status, "message": f"HTTP {status} from the YouTube Data API"}
    return {"status": None, "message": type(exc).__name__}


def _chunks(items: Sequence[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield list(items[start:start + size])


def _median(values: Sequence[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _resolve_own_channel_id(service, budget, errors, now_iso) -> str | None:
    if not budget.consume():
        errors.append({"context": "channels.list", "status": None,
                       "message": "call budget exhausted before the own-channel lookup"})
        return None
    try:
        response = service.channels().list(part="id", mine=True, maxResults=1).execute()
    except Exception as exc:  # noqa: BLE001 - reported without details, never fatal
        detail = _safe_error(exc)
        errors.append({"context": "channels.list", **detail})
        return None
    items = response.get("items") if isinstance(response, Mapping) else None
    if not items:
        errors.append({"context": "channels.list", "status": None,
                       "message": "the authorized account returned no channel; own-channel exclusion is unavailable"})
        return None
    channel_id = items[0].get("id") if isinstance(items[0], Mapping) else None
    return str(channel_id) if channel_id else None


class _Budget:
    """Hard cap on YouTube Data API calls for one run."""

    def __init__(self, max_calls: int) -> None:
        self.max_calls = max_calls
        self.used = 0

    def consume(self) -> bool:
        if self.used >= self.max_calls:
            return False
        self.used += 1
        return True


@dataclass(frozen=True)
class NicheResearchConfig:
    """Explicit input for one niche-research run.

    ``queries`` is the only required input and must be supplied by the user;
    nothing in this module invents a topic. The run is bounded by
    ``max_calls`` (hard cap) and ``max_results_per_query`` (clamped to 50,
    the videos.list batch size). ``window_days`` sets the publishedAfter..
    publishedBefore search window and is recorded as the sample window.
    """

    queries: tuple[str, ...]
    own_channel_id: str | None = None
    max_calls: int = DEFAULT_MAX_CALLS
    max_results_per_query: int = DEFAULT_MAX_RESULTS_PER_QUERY
    window_days: int = DEFAULT_WINDOW_DAYS
    order: str = "relevance"
    output_path: Path | None = None

    def normalized(self) -> "NicheResearchConfig":
        seen: list[str] = []
        for raw in self.queries:
            query = re.sub(r"\s+", " ", str(raw or "")).strip()
            if query and query not in seen:
                seen.append(query)
        order = str(self.order or "relevance").strip()
        if order not in ALLOWED_ORDERS:
            raise ValueError(f"order must be one of {sorted(ALLOWED_ORDERS)}, got {order!r}")

        def clamp(value: Any, lo: int, hi: int, default: int) -> int:
            try:
                number = int(value)
            except (TypeError, ValueError):
                number = default
            return max(lo, min(hi, number))

        return replace(
            self,
            queries=tuple(seen),
            max_calls=clamp(self.max_calls, 1, ABSOLUTE_MAX_CALLS, DEFAULT_MAX_CALLS),
            max_results_per_query=clamp(self.max_results_per_query, 1, MAX_RESULTS_PER_QUERY_CAP, DEFAULT_MAX_RESULTS_PER_QUERY),
            window_days=clamp(self.window_days, 1, MAX_WINDOW_DAYS, DEFAULT_WINDOW_DAYS),
            order=order,
        )


@dataclass(frozen=True)
class NicheResearchResult:
    """The structured research record; ``to_dict`` is the only serialisation."""

    status: str
    generated_at: str
    config: NicheResearchConfig
    sample_window: Mapping[str, Any]
    videos: tuple[Mapping[str, Any], ...] = ()
    evidence: tuple[Mapping[str, Any], ...] = ()
    caveats: tuple[str, ...] = ()
    errors: tuple[Mapping[str, Any], ...] = ()
    sources: tuple[Mapping[str, Any], ...] = ()
    calls_used: int = 0
    calls_budget: int = 0
    truncated: bool = False
    own_channel_id: str | None = None
    excluded_own_channel: int = 0
    duration_unknown: int = 0
    over_60s: int = 0
    output_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "generated_at": self.generated_at,
            "status": self.status,
            "planner_use": _PLANNER_USE,
            "input": {
                "queries": list(self.config.queries),
                "order": self.config.order,
                "search_video_duration": f"{SEARCH_VIDEO_DURATION} (coarse pre-filter; actual <=60s filter applied to contentDetails.duration)",
                "max_results_per_query": self.config.max_results_per_query,
                "max_calls": self.config.max_calls,
                "window_days": self.config.window_days,
            },
            "sample_window": dict(self.sample_window),
            "calls": {"budget": self.calls_budget, "used": self.calls_used, "truncated": self.truncated},
            "own_channel": {"id": self.own_channel_id, "excluded_videos": self.excluded_own_channel},
            "filtering": {
                "kept_duration_seconds_max": SHORTS_MAX_SECONDS,
                "over_60s_dropped": self.over_60s,
                "duration_unknown_dropped": self.duration_unknown,
            },
            "videos": [dict(video) for video in self.videos],
            "evidence": [dict(block) for block in self.evidence],
            "caveats": list(self.caveats),
            "sources": [dict(source) for source in self.sources],
            "errors": [dict(error) for error in self.errors],
            "output_path": self.output_path,
        }


def _statistics(response: Mapping[str, Any]) -> dict[str, Any]:
    stats = response.get("statistics") if isinstance(response, Mapping) else None
    stats = stats if isinstance(stats, Mapping) else {}
    views = _safe_int(stats.get("viewCount"))
    likes = _safe_int(stats.get("likeCount"))
    comments = _safe_int(stats.get("commentCount"))
    hidden = likes is None or comments is None
    return {"view_count": views, "like_count": likes, "comment_count": comments, "hidden_statistics": hidden}


def _video_record(item: Mapping[str, Any], query: str, rank: int, now_iso: str) -> dict[str, Any] | None:
    snippet = item.get("snippet") if isinstance(item.get("snippet"), Mapping) else {}
    content = item.get("contentDetails") if isinstance(item.get("contentDetails"), Mapping) else {}
    duration = parse_duration_seconds(content.get("duration"))
    if duration is None or duration > SHORTS_MAX_SECONDS:
        return None
    video_id = str(item.get("id") or "").strip()
    if not video_id:
        return None
    published = str(snippet.get("publishedAt") or "").strip()
    return {
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": str(snippet.get("title") or "").strip(),
        "channel_id": str(snippet.get("channelId") or "").strip(),
        "channel_title": str(snippet.get("channelTitle") or "").strip(),
        "published_at": published,
        "duration_seconds": duration,
        **_statistics(item),
        "query": query,
        "search_rank": rank,
        "source": "youtube_data_api_v3",
        "fetched_at": now_iso,
    }


def _evidence_block(query: str, records: Sequence[Mapping[str, Any]], window: Mapping[str, Any]) -> dict[str, Any]:
    def stats(key: str) -> dict[str, Any] | None:
        values = sorted(float(record[key]) for record in records if isinstance(record.get(key), (int, float)))
        if not values:
            return None
        return {"min": values[0], "median": _median(values), "max": values[-1]}

    published = sorted(str(record["published_at"]) for record in records if record.get("published_at"))
    durations = [float(record["duration_seconds"]) for record in records]
    hidden = sum(1 for record in records if record.get("hidden_statistics"))
    return {
        "query": query,
        "videos_sampled": len(records),
        "sample_window": dict(window),
        "published_range": {"oldest": published[0], "newest": published[-1]} if published else None,
        "duration_seconds": {"min": min(durations), "median": _median(durations), "max": max(durations)} if durations else None,
        "view_count": stats("view_count"),
        "like_count": stats("like_count"),
        "comment_count": stats("comment_count"),
        "videos_with_hidden_statistics": hidden,
        "notes": (
            "Descriptive statistics of the public <=60s videos YouTube returned for this query in the "
            "window. Not a random sample, not a retention measure, not a causal claim; search rank reflects "
            "the query, the window and YouTube's ranking, and may differ on another day."
        ),
    }


def research_niche(
    service: Any,
    config: NicheResearchConfig,
    *,
    today: date | None = None,
    now: datetime | None = None,
) -> NicheResearchResult:
    """Run one bounded niche-research pass against an injected read-only service.

    ``service`` is the object returned by ``build("youtube", "v3", ...)`` (or a
    test fake). Every API call consumes from ``config.max_calls``; when the
    budget runs out the run stops and is marked ``truncated`` instead of
    burning quota. Never raises for API failures: they land in ``errors`` and
    degrade ``status`` to ``partial``/``error``. Raises ``ValueError`` only for
    an invalid config (e.g. an unsupported ``order``).
    """
    config = config.normalized()
    today = today or date.today()
    now = now or datetime.now(timezone.utc)
    now_iso = now.isoformat().replace("+00:00", "Z")
    published_after = date.fromordinal(today.toordinal() - config.window_days)
    window = {
        "published_after": f"{published_after.isoformat()}T00:00:00Z",
        "published_before": f"{today.isoformat()}T00:00:00Z",
        "window_days": config.window_days,
        "order": config.order,
    }
    budget = _Budget(config.max_calls)
    errors: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = [
        {"name": "YouTube Data API v3 search.list", "accessed_at": now_iso, "public_only": True},
        {"name": "YouTube Data API v3 videos.list", "accessed_at": now_iso, "public_only": True},
    ]

    if not config.queries:
        return NicheResearchResult(
            status="no_queries",
            generated_at=now_iso,
            config=config,
            sample_window=window,
            caveats=_CAVEATS + ("No queries were supplied; nothing was requested and no conclusions can be drawn.",),
            sources=tuple(sources),
            calls_used=0,
            calls_budget=budget.max_calls,
        )

    own_channel_id = config.own_channel_id
    if own_channel_id is None:
        own_channel_id = _resolve_own_channel_id(service, budget, errors, now_iso)
        sources.append({"name": "YouTube Data API v3 channels.list", "accessed_at": now_iso, "public_only": True})

    excluded_own = 0
    duration_unknown = 0
    over_60s = 0
    records: list[dict[str, Any]] = []
    per_query: dict[str, list[dict[str, Any]]] = {query: [] for query in config.queries}
    truncated = False

    for query in config.queries:
        if not budget.consume():
            truncated = True
            errors.append({"context": "search.list", "query": query, "status": None,
                           "message": "call budget exhausted before this query was searched"})
            continue
        try:
            response = service.search().list(
                part="snippet",
                q=query,
                type="video",
                videoDuration=SEARCH_VIDEO_DURATION,
                maxResults=config.max_results_per_query,
                publishedAfter=window["published_after"],
                publishedBefore=window["published_before"],
                order=config.order,
                safeSearch="moderate",
            ).execute()
        except Exception as exc:  # noqa: BLE001 - reported without details, never fatal
            detail = _safe_error(exc)
            errors.append({"context": "search.list", "query": query, **detail})
            continue
        items = response.get("items") if isinstance(response, Mapping) else []
        ids: list[str] = []
        rank_by_id: dict[str, int] = {}
        snippet_by_id: dict[str, Mapping[str, Any]] = {}
        for rank, item in enumerate(items or [], start=1):
            if not isinstance(item, Mapping):
                continue
            video_id = str((item.get("id") or {}).get("videoId") or "").strip() if isinstance(item.get("id"), Mapping) else ""
            snippet = item.get("snippet") if isinstance(item.get("snippet"), Mapping) else {}
            if not video_id:
                continue
            channel_id = str(snippet.get("channelId") or "")
            if own_channel_id and channel_id == own_channel_id:
                excluded_own += 1
                continue
            ids.append(video_id)
            rank_by_id[video_id] = rank
            snippet_by_id[video_id] = snippet
        if not ids:
            continue
        for batch in _chunks(ids, VIDEO_BATCH):
            if not budget.consume():
                truncated = True
                errors.append({"context": "videos.list", "query": query, "status": None,
                               "message": "call budget exhausted before video statistics were fetched"})
                break
            try:
                batch_response = service.videos().list(
                    part="snippet,statistics,contentDetails",
                    id=",".join(batch),
                    maxResults=VIDEO_BATCH,
                ).execute()
            except Exception as exc:  # noqa: BLE001
                detail = _safe_error(exc)
                errors.append({"context": "videos.list", "query": query, **detail})
                continue
            returned = batch_response.get("items") if isinstance(batch_response, Mapping) else []
            seen_ids: set[str] = set()
            for item in returned or []:
                if not isinstance(item, Mapping):
                    continue
                video_id = str(item.get("id") or "").strip()
                seen_ids.add(video_id)
                record = _video_record(item, query, rank_by_id.get(video_id, 0), now_iso)
                if record is None:
                    duration = parse_duration_seconds(
                        (item.get("contentDetails") or {}).get("duration")
                        if isinstance(item.get("contentDetails"), Mapping) else None
                    )
                    if duration is None:
                        duration_unknown += 1
                    else:
                        over_60s += 1
                    continue
                records.append(record)
                per_query[query].append(record)
            missing = [video_id for video_id in batch if video_id not in seen_ids]
            if missing:
                errors.append({"context": "videos.list", "query": query, "status": None,
                               "message": f"{len(missing)} of {len(batch)} requested videos were not returned (private, unavailable or deleted)"})

    records.sort(key=lambda record: (record.get("published_at") or "", record.get("video_id") or ""), reverse=True)
    evidence = tuple(_evidence_block(query, per_query[query], window) for query in config.queries)

    caveats = list(_CAVEATS)
    if own_channel_id is None:
        caveats.append("The own channel id was not available, so own-channel exclusion could not be applied; "
                       "treat any Sideplot upload in this file as unvetted.")
    if truncated:
        caveats.append("The call budget was exhausted; later queries or batches were not requested. "
                       "Increase max_calls deliberately if the missing coverage matters.")
    if budget.used >= budget.max_calls:
        caveats.append(f"This run used its full call budget ({budget.used}/{budget.max_calls}).")

    if errors and not records:
        status = "error"
    elif errors or truncated:
        status = "partial"
    elif not records:
        status = "no_results"
    else:
        status = "ready"

    return NicheResearchResult(
        status=status,
        generated_at=now_iso,
        config=config,
        sample_window=window,
        videos=tuple(records),
        evidence=evidence,
        caveats=tuple(caveats),
        errors=tuple(errors),
        sources=tuple(sources),
        calls_used=budget.used,
        calls_budget=budget.max_calls,
        truncated=truncated,
        own_channel_id=own_channel_id,
        excluded_own_channel=excluded_own,
        duration_unknown=duration_unknown,
        over_60s=over_60s,
    )


def default_output_path(today: date | None = None) -> Path:
    today = today or date.today()
    return DEFAULT_OUTPUT_DIR / f"sideplot_niche_research_{today.isoformat()}.json"


def _ensure_private_output(path: Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise ValueError(
            f"Niche research output must go to a user-private local path, not the repository ({REPO_ROOT}). "
            "Choose a path under your home directory instead."
        )
    return resolved


def run(
    config: NicheResearchConfig,
    *,
    service: Any | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> NicheResearchResult:
    """Research, then write the JSON report to the configured private path."""
    config = config.normalized()
    resolved_service = service if service is not None else build_service()
    result = research_niche(resolved_service, config, today=today, now=now)
    output = _ensure_private_output(config.output_path) if config.output_path is not None else _ensure_private_output(default_output_path(today))
    result = replace(result, output_path=str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    try:
        temporary.write_text(json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()
    return result


def build_service(token_path: Path | str | None = None):
    """Build the read-only ``youtube.readonly`` service from the local token.

    Only used by the CLI. Never prints or returns the credentials; the token
    stays on disk where the analytics backend put it.
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("Google API libraries are missing from the project environment.") from exc
    token = Path(token_path).expanduser() if token_path else DEFAULT_TOKEN_PATH
    credentials = Credentials.from_authorized_user_file(str(token), [READONLY_SCOPE]) if token.exists() else None
    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    if not (credentials and credentials.valid):
        raise RuntimeError(
            f"No valid read-only token at {token}. Run `python src/backend/youtube_analytics.py --authorize` first."
        )
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def _load_config(path: Path) -> NicheResearchConfig:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("The niche-research config must be a JSON object.")
    queries = raw.get("queries")
    if not isinstance(queries, (list, tuple)):
        raise ValueError("The niche-research config must contain a 'queries' list.")
    output = raw.get("output_path") or raw.get("output")
    return NicheResearchConfig(
        queries=tuple(str(query) for query in queries),
        own_channel_id=(str(raw["own_channel_id"]) if raw.get("own_channel_id") else None),
        max_calls=raw.get("max_calls", DEFAULT_MAX_CALLS),
        max_results_per_query=raw.get("max_results_per_query", DEFAULT_MAX_RESULTS_PER_QUERY),
        window_days=raw.get("window_days", DEFAULT_WINDOW_DAYS),
        order=raw.get("order", "relevance"),
        output_path=Path(output) if output else None,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, help="JSON config with an explicit 'queries' list")
    parser.add_argument("--query", action="append", default=[], help="niche query; repeat for several")
    parser.add_argument("--own-channel-id", help="channel id to exclude; defaults to the authorized account's channel")
    parser.add_argument("--max-calls", type=int, default=None, help=f"hard cap on API calls (default {DEFAULT_MAX_CALLS})")
    parser.add_argument("--max-results", type=int, default=None, help=f"results per query, max {MAX_RESULTS_PER_QUERY_CAP}")
    parser.add_argument("--window-days", type=int, default=None, help=f"publishedAfter window in days (default {DEFAULT_WINDOW_DAYS})")
    parser.add_argument("--order", default=None, help="YouTube search order: relevance, date, rating, title, viewCount, videoCount")
    parser.add_argument("--output", type=Path, help="private output path (default: ~/SideplotAnalytics/...)")
    parser.add_argument("--token", type=Path, default=None, help="read-only token path (default: the analytics token)")
    args = parser.parse_args(argv)

    try:
        if args.config:
            config = _load_config(args.config)
            config = replace(
                config,
                own_channel_id=args.own_channel_id or config.own_channel_id,
                max_calls=args.max_calls if args.max_calls is not None else config.max_calls,
                max_results_per_query=args.max_results if args.max_results is not None else config.max_results_per_query,
                window_days=args.window_days if args.window_days is not None else config.window_days,
                order=args.order or config.order,
                output_path=args.output or config.output_path,
            )
        else:
            config = NicheResearchConfig(
                queries=tuple(args.query),
                own_channel_id=args.own_channel_id,
                max_calls=args.max_calls if args.max_calls is not None else DEFAULT_MAX_CALLS,
                max_results_per_query=args.max_results if args.max_results is not None else DEFAULT_MAX_RESULTS_PER_QUERY,
                window_days=args.window_days if args.window_days is not None else DEFAULT_WINDOW_DAYS,
                order=args.order or "relevance",
                output_path=args.output,
            )
        if not config.normalized().queries:
            print("No niche queries supplied. Pass --query ... (repeatable) or --config config.json.")
            return 2
        result = run(config, service=build_service(args.token) if args.token else None)
    except ValueError as exc:
        print(f"Niche research config error: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI reports a type, never a credential-bearing message
        print(f"Niche research failed ({type(exc).__name__}); no report was written.")
        return 1

    print(f"Niche research ({result.status}): {len(result.videos)} public <=60s videos for "
          f"{len(result.config.queries)} quer{'y' if len(result.config.queries) == 1 else 'ies'}; "
          f"{result.calls_used}/{result.calls_budget} calls used. Report: {result.output_path}")
    if result.errors:
        print(f"{len(result.errors)} call(s) failed or were skipped; see 'errors' in the report.")
    return 0 if result.status != "no_queries" else 2


if __name__ == "__main__":
    raise SystemExit(main())


# --------------------------------------------------------------------------- orchestrator entry points

def run_daily(
    queries: Sequence[str] | None = None,
    *,
    service: Any | None = None,
    output_path: Path | str | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """One call for a scheduler: research, write the report, never raise.

    ``queries`` default to ``SIDEPLOT_NICHE_QUERIES`` (``;``-separated). Returns
    ``{"status", "path", "videos", "calls_used", "error"}``; ``status`` is
    ``unavailable`` when credentials/network are missing and ``no_queries`` when
    nothing was asked, so a daily job degrades instead of failing.
    """
    chosen = [q.strip() for q in (queries if queries is not None else os.environ.get("SIDEPLOT_NICHE_QUERIES", "").split(";")) if q and q.strip()]
    if not chosen:
        return {"status": "no_queries", "path": None, "videos": 0, "calls_used": 0, "error": "no niche queries supplied"}
    try:
        config = NicheResearchConfig(queries=tuple(chosen), output_path=Path(output_path) if output_path else None, **overrides)
        result = run(config, service=service)
    except Exception as exc:  # noqa: BLE001 - a scheduler must get a status, not a traceback
        return {"status": "unavailable", "path": None, "videos": 0, "calls_used": 0, "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"status": result.status, "path": result.output_path, "videos": len(result.videos),
            "calls_used": result.calls_used, "error": None}


def latest_report(max_age_days: int = 7, directory: Path | str | None = None, today: date | None = None) -> dict[str, Any] | None:
    """The newest ``sideplot_niche_research_<date>.json`` no older than ``max_age_days``, or None."""
    folder = Path(directory) if directory else DEFAULT_OUTPUT_DIR
    today = today or date.today()
    best: tuple[date, Path] | None = None
    for path in folder.glob("sideplot_niche_research_*.json") if folder.is_dir() else ():
        try:
            stamp = date.fromisoformat(path.stem.rsplit("_", 1)[1])
        except ValueError:
            continue
        if 0 <= (today - stamp).days <= max_age_days and (best is None or stamp > best[0]):
            best = (stamp, path)
    if best is None:
        return None
    try:
        report = json.loads(best[1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) and report.get("schema") == SCHEMA else None


def topics_from_report(report: Mapping[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """Real-data topic candidates: the researched queries ranked by median public views.

    Each carries its evidence (sample size, median views, report date). The query is the
    topic; nothing is invented and no video title is copied.
    """
    rows = []
    for block in report.get("evidence") or ():
        views = block.get("view_count") or {}
        if block.get("query") and block.get("videos_sampled") and views.get("median") is not None:
            rows.append({
                "topic": str(block["query"]),
                "median_views": views["median"],
                "videos_sampled": block["videos_sampled"],
                "reason": (f"{block['videos_sampled']} public <=60s YouTube videos, median {views['median']:g} views "
                           f"(YouTube Data API, {str(report.get('generated_at', ''))[:10]})"),
            })
    return sorted(rows, key=lambda r: r["median_views"], reverse=True)[:limit]
