"""Read-only YouTube Analytics report for the authenticated channel."""

import argparse
import json
import math
import os
import re
import statistics
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping


SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
TOKEN_PATH = Path.home() / ".sideplot_brand_analytics_token.json"
BRAND_TOKEN_PATH = TOKEN_PATH
CLIENT_SECRETS = Path(__file__).with_name("client_secrets.json")
BASE_METRICS = "views,averageViewDuration,averageViewPercentage,likes,shares"
PLANNING_REPORT_PATH = Path.home() / "SideplotAnalytics" / "sideplot_report.json"
#: The established Sideplot Brand channel identity. The id is the one recorded
#: in the existing planning report and the title matches the scheduler's
#: expected Brand channel. It is used only to *refuse* other channels: a file is
#: never assumed to be Sideplot just because of its filename.
EXPECTED_SIDEPLOT_CHANNEL_ID = "UCVNwqFSbPsk8uv2KEraspIQ"
EXPECTED_SIDEPLOT_CHANNEL_TITLE = "Sideplot"
#: The one filename shape the normal dated export writes (see ``main``). Only
#: these are considered when a fresh machine needs a planning report seeded.
_DATED_REPORT_NAME = re.compile(r"^youtube_analytics_(\d{4}-\d{2}-\d{2})\.json$")
RETENTION_MIN_VIEWS = 500
RETENTION_MIN_AGE_DAYS = 28
RETENTION_MAX_AGE_DAYS = 365
RETENTION_MAX_VIDEOS = 8
RETENTION_MIN_SAMPLE = 5
#: Young-channel floors for a clearly labelled "directional" read (never a planning cue).
DIRECTIONAL_MIN_VIEWS = 100
DIRECTIONAL_MIN_AGE_DAYS = 3
DIRECTIONAL_MIN_SAMPLE = 3
RETENTION_MAX_AGE_DAYS_CACHED = 30
#: Where a curve is sampled. These are positions in the video, not seconds.
RETENTION_SEGMENTS: tuple[float, ...] = (0.10, 0.50, 0.90)
_SEGMENT_LABELS = ("10%", "50%", "90%")
#: Share of the sampled videos that must agree on the weakest segment before a
#: segment ranking is treated as a pattern rather than as disagreement.
RETENTION_MIN_AGREEMENT = 0.5
#: Median spread (max-min) above which a segment position is too noisy to act on.
RETENTION_MAX_SPREAD = 0.30
#: A segment this far below the peer midpoint is a real underperformance.
RETENTION_WEAK_RELATIVE = 0.50
#: Two segments this close are not distinguishable in a sample this small.
RETENTION_MIN_GAP = 0.10


def refresh_retention_curves(analytics, report, *, today=None, limit=RETENTION_MAX_VIDEOS):
    """Refresh at most eight eligible single-video retention reports."""
    today = today or date.today()
    as_of = date.fromisoformat(report["asOfDate"])
    if not 0 <= (today - as_of).days <= RETENTION_MAX_AGE_DAYS_CACHED:
        raise ValueError("The local view-count snapshot is missing or over 30 days old; refresh it first.")
    videos = report.get("videos")
    if not isinstance(videos, list):
        raise ValueError("The local analytics report has no video list.")
    try:
        cap = min(RETENTION_MAX_VIDEOS, max(0, int(limit)))
    except (TypeError, ValueError):
        cap = RETENTION_MAX_VIDEOS

    candidates = []
    for video in videos:
        if not isinstance(video, dict) or not isinstance(video.get("views"), (int, float)):
            continue
        try:
            published = date.fromisoformat(str(video["publishedAt"])[:10])
        except (KeyError, ValueError):
            continue
        age = (as_of - published).days
        if RETENTION_MIN_AGE_DAYS <= age <= RETENTION_MAX_AGE_DAYS and video["views"] >= RETENTION_MIN_VIEWS:
            candidates.append((published, video))
    candidates.sort(key=lambda pair: pair[0], reverse=True)

    completed = 0
    for published, video in candidates[:cap]:
        response = analytics.reports().query(
            ids="channel==MINE",
            startDate=published.isoformat(),
            endDate=as_of.isoformat(),
            metrics="audienceWatchRatio,relativeRetentionPerformance",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video['videoId']}",
            sort="elapsedVideoTimeRatio",
        ).execute()
        headers = [column["name"] for column in response.get("columnHeaders", [])]
        curve = [dict(zip(headers, row)) for row in response.get("rows", [])]
        video["retentionCurve"] = curve
        video["retentionRefreshedAt"] = today.isoformat()
        completed += bool(curve)

    report["retentionRefresh"] = {
        "refreshedAt": today.isoformat(),
        "baseAsOfDate": report["asOfDate"],
        "selection": "published 28-365 days before snapshot; at least 500 lifetime views",
        "requested": min(len(candidates), cap),
        "withCurves": completed,
        "maxVideoRequests": RETENTION_MAX_VIDEOS,
    }
    return report


def _is_planning_path(path: Path) -> bool:
    """Whether ``path`` is the standard planning report, not a dated export."""
    return path == Path(PLANNING_REPORT_PATH).expanduser()


def channel_identity(report: Any) -> tuple[str, str]:
    """The (channel id, title) a report claims, or empty strings when absent."""
    channel = report.get("channel") if isinstance(report, Mapping) else None
    if not isinstance(channel, Mapping):
        return "", ""
    return (
        str(channel.get("channelId") or "").strip(),
        str(channel.get("title") or "").strip(),
    )


def channel_identity_status(report: Any) -> str:
    """``match``, ``wrong`` or ``unknown`` for a report's channel identity.

    A channel id is authoritative when present. An older export that carries
    only the Brand title is still a ``match`` (that is how the scheduler
    identifies the channel), but a positively different id or title is always
    ``wrong``. A report with no identity at all is ``unknown``: it may be read
    when a caller names it explicitly, but it is never auto-selected.
    """
    channel_id, title = channel_identity(report)
    if channel_id:
        return "match" if channel_id == EXPECTED_SIDEPLOT_CHANNEL_ID else "wrong"
    if title:
        return "match" if title.casefold() == EXPECTED_SIDEPLOT_CHANNEL_TITLE.casefold() else "wrong"
    return "unknown"


def _wrong_channel_message(name: str) -> str:
    return (
        f"{name} does not belong to the expected Sideplot channel; refusing to use it as Sideplot "
        "analytics. Run `python -m backend.youtube_analytics` with the Sideplot Brand channel selected."
    )


def _unverifiable_message(name: str) -> str:
    return (
        f"{name} has no verifiable channel identity; refusing to auto-seed an unidentified report as "
        "Sideplot analytics. Refresh an explicitly named report instead."
    )


def latest_dated_report(directory=None):
    """Newest valid dated export in the local report directory, or ``None``.

    Read-only and offline. Only the documented
    ``youtube_analytics_YYYY-MM-DD.json`` shape is considered, so an unrelated
    JSON file in the folder is never mistaken for a channel export. The date in
    the filename is the snapshot date ``main`` used to name the file.

    This is a filename-only helper. Auto-seeding and the read-only fallback use
    :func:`select_sideplot_dated_report`, which also checks the channel identity.
    """
    folder = Path(directory) if directory is not None else Path(PLANNING_REPORT_PATH).expanduser().parent
    try:
        entries = tuple(folder.iterdir())
    except OSError:
        return None
    candidates = []
    for entry in entries:
        match = _DATED_REPORT_NAME.match(entry.name)
        if match is None or not entry.is_file():
            continue
        try:
            stamp = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        candidates.append((stamp, entry))
    return max(candidates, key=lambda pair: pair[0])[1] if candidates else None


def select_sideplot_dated_report(directory=None) -> tuple[Path | None, str, str]:
    """Newest dated export positively identified as Sideplot, or a blocker.

    Returns ``(path, status, reason)`` where ``status`` is ``selected`` or one
    of ``no_export``, ``wrong_channel``, ``unverifiable``. Both auto-seeding and
    the read-only fallback use this instead of trusting a filename: a newer
    export from another channel is refused rather than seeding Sideplot.
    """
    folder = Path(directory) if directory is not None else Path(PLANNING_REPORT_PATH).expanduser().parent
    try:
        entries = tuple(folder.iterdir())
    except OSError:
        entries = ()
    candidates = []
    for entry in entries:
        match = _DATED_REPORT_NAME.match(entry.name)
        if match is None or not entry.is_file():
            continue
        try:
            stamp = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        candidates.append((stamp, entry))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    if not candidates:
        return None, "no_export", (
            "No local Sideplot Analytics report found. Run `python -m backend.youtube_analytics --authorize` "
            "once to write a dated snapshot, then refresh retention."
        )
    problem: tuple[str, str] | None = None
    for _stamp, entry in candidates:
        try:
            report = _read_json_report(entry)
        except ValueError:
            if problem is None:
                problem = ("unverifiable", f"{entry.name} is malformed; refusing to auto-seed it as Sideplot analytics.")
            continue
        identity = channel_identity_status(report)
        if identity == "match":
            return entry, "selected", ""
        if problem is None:
            problem = (
                ("wrong_channel", _wrong_channel_message(entry.name))
                if identity == "wrong"
                else ("unverifiable", _unverifiable_message(entry.name))
            )
    return None, *(problem or ("unverifiable", "No usable Sideplot dated export was found."))


def _read_json_report(path: Path) -> dict[str, Any]:
    """Load a local report dict, or raise a clear error; never touches the net."""
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"The local analytics report {Path(path).name} is missing or malformed; regenerate it first."
        ) from exc
    if not isinstance(report, dict):
        raise ValueError(f"The local analytics report {Path(path).name} is malformed; regenerate it first.")
    return report


def refresh_planning_report(report_path=PLANNING_REPORT_PATH, token_path=BRAND_TOKEN_PATH):
    """Refresh the local planning report with at most eight read-only queries.

    A fresh machine has only the dated export written by
    ``python -m backend.youtube_analytics``. When the standard planning report
    does not exist yet it is seeded from the newest valid dated export in
    memory, then written once, atomically, after the refresh succeeds. An
    explicitly named report is refreshed in place; dated exports are never
    modified and nothing is written when the refresh fails.
    """
    path = Path(report_path).expanduser()
    if path.exists():
        report = _read_json_report(path)
        if channel_identity_status(report) == "wrong":
            raise ValueError(_wrong_channel_message(path.name))
    elif _is_planning_path(path):
        seed, _status, reason = select_sideplot_dated_report(path.parent)
        if seed is None:
            raise ValueError(reason)
        report = _read_json_report(seed)
    else:
        raise ValueError(
            f"The local analytics report is missing: {path}. Run `python -m backend.youtube_analytics` first."
        )
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("Google API libraries are missing from the project environment.") from exc
    credentials = _credentials(token_path, CLIENT_SECRETS, authorize=False)
    analytics = build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
    refreshed = refresh_retention_curves(analytics, report)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(refreshed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return refreshed["retentionRefresh"]


def _curve_points(video):
    curve = video.get("retentionCurve")
    if not isinstance(curve, list):
        return None
    points = {}
    for target in RETENTION_SEGMENTS:
        matches = [
            row for row in curve
            if isinstance(row, dict)
            and isinstance(row.get("elapsedVideoTimeRatio"), (int, float))
            and not isinstance(row.get("elapsedVideoTimeRatio"), bool)
            and abs(row["elapsedVideoTimeRatio"] - target) <= 0.03
        ]
        if not matches:
            return None
        row = min(matches, key=lambda item: abs(item["elapsedVideoTimeRatio"] - target))
        relative = row.get("relativeRetentionPerformance")
        absolute = row.get("audienceWatchRatio")
        if (
            not isinstance(relative, (int, float)) or isinstance(relative, bool)
            or not math.isfinite(relative) or not 0 <= relative <= 1
        ):
            return None
        if (
            not isinstance(absolute, (int, float)) or isinstance(absolute, bool)
            or not math.isfinite(absolute) or absolute < 0
        ):
            return None
        points[target] = (relative, absolute)
    return points


@dataclass(frozen=True)
class RetentionEvidence:
    """What the cached local retention curves do and do not support.

    Every number travels with its provenance: snapshot dates and their age,
    sample size, the cohort window the videos were selected from, the spread
    inside each segment, and the caveats that make the numbers readable.
    ``status`` is ``ready`` only when the report is present, fresh and holds
    enough comparable curves; every other status is a reason the evidence
    cannot be used, and ``reason`` says what to do about it. Nothing here
    leaves the machine: the report is a local file written by read-only
    Analytics requests, and this class only reads it.
    """

    status: str
    reason: str = ""
    source: str = ""
    as_of: str = ""
    curves_refreshed_at: str = ""
    snapshot_age_days: int | None = None
    curve_age_days: int | None = None
    sample_size: int = 0
    min_views: int = RETENTION_MIN_VIEWS
    age_window: tuple[int, int] = (RETENTION_MIN_AGE_DAYS, RETENTION_MAX_AGE_DAYS)
    video_ages: tuple[int, ...] = ()
    median_views: float | None = None
    selection: str = ""
    segments: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    weakest: str = ""
    agreement: float = 0.0
    spread: float = 0.0
    confidence: str = "none"
    caveats: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """True only for a ready sample whose videos agree with each other."""
        return self.status == "ready" and self.confidence == "usable"

    @property
    def confidence_reason(self) -> str:
        """Why the sample is or is not strong enough, in one clause."""
        return _confidence_reason(self.agreement, self.spread, self.weakest, self.confidence)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "source": self.source,
            "as_of": self.as_of,
            "curves_refreshed_at": self.curves_refreshed_at,
            "snapshot_age_days": self.snapshot_age_days,
            "curve_age_days": self.curve_age_days,
            "sample_size": self.sample_size,
            "min_views": self.min_views,
            "age_window": list(self.age_window),
            "video_ages": list(self.video_ages),
            "median_views": self.median_views,
            "selection": self.selection,
            "segments": {label: dict(values) for label, values in self.segments.items()},
            "weakest": self.weakest,
            "agreement": round(self.agreement, 3),
            "spread": round(self.spread, 4),
            "confidence": self.confidence,
            "confidence_reason": self.confidence_reason,
            "caveats": list(self.caveats),
        }

    @property
    def guidance(self) -> str:
        return _format_guidance(self)


def _report_error(status: str, message: str, source: str = "") -> RetentionEvidence:
    return RetentionEvidence(status=status, reason=message, source=source)


def _load_report(report_path) -> tuple[dict[str, Any] | None, RetentionEvidence | None, str]:
    """Read the local report, or return the evidence that explains why not.

    On a fresh machine the only local file may be a dated export. It is read
    read-only, and only when its channel identity positively matches Sideplot,
    so the planning loop can say "no curves yet, refresh" instead of pretending
    no report exists; curves are still only created by ``refresh_planning_report``.
    The returned string is the basename of the file actually consulted.
    """
    path = Path(report_path).expanduser()
    source = path.name
    if not path.exists() and _is_planning_path(path):
        seed, status, reason = select_sideplot_dated_report(path.parent)
        if seed is not None:
            path, source = seed, seed.name
        elif status in ("wrong_channel", "unverifiable"):
            return None, RetentionEvidence(status="wrong_channel", reason=reason), source
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return None, _report_error(
            "no_report",
            "No readable local Sideplot Analytics report. Run `python -m backend.youtube_analytics --authorize` "
            "once, then `python -m pipeline.sideplot_feedback --refresh`.",
        ), source
    except ValueError:
        return None, _report_error(
            "malformed",
            "The local Sideplot Analytics report is malformed; regenerate it before using retention guidance.",
        ), source
    if not isinstance(report, dict) or not isinstance(report.get("videos"), list):
        return None, _report_error(
            "malformed",
            "The local Sideplot Analytics report is malformed; regenerate it before using retention guidance.",
        ), source
    if channel_identity_status(report) == "wrong":
        return None, RetentionEvidence(
            status="wrong_channel", reason=_wrong_channel_message(source)
        ), source
    return report, None, source


def directional_retention_evidence(report_path=PLANNING_REPORT_PATH, *, today=None) -> RetentionEvidence:
    """Same report with young-channel floors; status is ``directional`` and never usable as a cue."""
    return retention_evidence(report_path, today=today, directional=True)


def retention_evidence(report_path=PLANNING_REPORT_PATH, *, today=None, directional=False) -> RetentionEvidence:
    """Read the cached curves as evidence-bound planning input.

    Never raises and never touches the network: a missing, malformed, stale or
    small report is returned as a named status with a reason, so callers can
    fall back to planning without analytics instead of failing the build.
    """
    today = today or date.today()
    min_views = DIRECTIONAL_MIN_VIEWS if directional else RETENTION_MIN_VIEWS
    min_age = DIRECTIONAL_MIN_AGE_DAYS if directional else RETENTION_MIN_AGE_DAYS
    min_sample = DIRECTIONAL_MIN_SAMPLE if directional else RETENTION_MIN_SAMPLE
    report, unavailable, source = _load_report(report_path)
    if unavailable is not None:
        return replace(unavailable, source=source)

    try:
        as_of = date.fromisoformat(str(report["asOfDate"]))
    except (KeyError, TypeError, ValueError):
        return _report_error(
            "malformed",
            "The local Sideplot Analytics report has no valid snapshot date; regenerate it before using retention guidance.",
            source,
        )
    snapshot_age = (today - as_of).days
    if not 0 <= snapshot_age <= RETENTION_MAX_AGE_DAYS_CACHED:
        return RetentionEvidence(
            status="stale_snapshot",
            reason=(
                f"The view-count snapshot is stale ({as_of}); regenerate it with `python -m backend.youtube_analytics` "
                "before comparing retention."
            ),
            as_of=as_of.isoformat(),
            snapshot_age_days=snapshot_age,
            source=source,
        )

    refresh_info = report.get("retentionRefresh")
    refreshed_at = refresh_info.get("refreshedAt") if isinstance(refresh_info, Mapping) else None
    try:
        curve_date = date.fromisoformat(str(refreshed_at))
    except (TypeError, ValueError):
        return RetentionEvidence(
            status="no_curves",
            reason="No retention curves are cached. Run `python -m pipeline.sideplot_feedback --refresh` (up to eight read-only video queries).",
            as_of=as_of.isoformat(),
            snapshot_age_days=snapshot_age,
            source=source,
        )
    curve_age = (today - curve_date).days
    if not 0 <= curve_age <= RETENTION_MAX_AGE_DAYS_CACHED:
        return RetentionEvidence(
            status="stale_curves",
            reason=f"Cached retention curves are stale ({curve_date}); run `python -m pipeline.sideplot_feedback --refresh` before using them.",
            as_of=as_of.isoformat(),
            curves_refreshed_at=curve_date.isoformat(),
            snapshot_age_days=snapshot_age,
            curve_age_days=curve_age,
            source=source,
        )

    sample: list[dict[float, tuple[float, float]]] = []
    ages: list[int] = []
    views: list[float] = []
    for video in report["videos"]:
        if not isinstance(video, dict) or video.get("retentionRefreshedAt") != refreshed_at:
            continue
        video_views, video_age = video.get("views"), video.get("ageDaysAtAsOf")
        # A NaN/Infinity view count is not a measurement: NaN slips past the
        # >= floor and would poison the median (and emit invalid JSON), while
        # Infinity would do the same. Reject them before the sample is built.
        if (
            not isinstance(video_views, (int, float)) or isinstance(video_views, bool)
            or not math.isfinite(video_views)
            or not isinstance(video_age, (int, float)) or isinstance(video_age, bool)
            or not math.isfinite(video_age)
        ):
            continue
        if video_views < min_views or not min_age <= video_age <= RETENTION_MAX_AGE_DAYS:
            continue
        points = _curve_points(video)
        if points is None:
            continue
        sample.append(points)
        ages.append(int(video_age))
        views.append(float(video_views))

    common = {
        "source": source,
        "as_of": as_of.isoformat(),
        "curves_refreshed_at": curve_date.isoformat(),
        "snapshot_age_days": snapshot_age,
        "curve_age_days": curve_age,
        "min_views": min_views,
        "age_window": (min_age, RETENTION_MAX_AGE_DAYS),
        "video_ages": tuple(sorted(ages)),
        "median_views": round(statistics.median(views), 1) if views else None,
        "selection": str(refresh_info.get("selection", "")) if isinstance(refresh_info, Mapping) else "",
    }
    if len(sample) < min_sample:
        return RetentionEvidence(
            status="small_sample",
            reason=(
                f"Only {len(sample)} fresh, complete curves meet the age/view floor; at least "
                f"{min_sample} are required for segment guidance. No story change is supported; "
                "refresh again when more videos qualify."
            ),
            sample_size=len(sample),
            **common,
        )

    segments: dict[str, dict[str, float]] = {}
    for target, label in zip(RETENTION_SEGMENTS, _SEGMENT_LABELS):
        relative = [points[target][0] for points in sample]
        watched = [points[target][1] for points in sample]
        segments[label] = {
            "relative_median": round(statistics.median(relative), 4),
            "relative_min": round(min(relative), 4),
            "relative_max": round(max(relative), 4),
            "watch_ratio_median": round(statistics.median(watched), 4),
            "videos": len(relative),
        }

    # Each video's own weakest segment. A median alone hides a sample that
    # disagrees with itself, and that disagreement is exactly the case where a
    # structural cue would be noise dressed up as evidence.
    per_video = [min(RETENTION_SEGMENTS, key=lambda target: points[target][0]) for points in sample]
    weakest_target = min(
        RETENTION_SEGMENTS, key=lambda target: segments[_label(target)]["relative_median"]
    )
    weakest = _label(weakest_target)
    agreement = sum(1 for target in per_video if _label(target) == weakest) / len(sample)
    spread = max(
        segments[label]["relative_max"] - segments[label]["relative_min"] for label in _SEGMENT_LABELS
    )
    confidence = (
        "usable" if agreement >= RETENTION_MIN_AGREEMENT and spread <= RETENTION_MAX_SPREAD else "thin"
    )

    caveats = [
        "Curves are lifetime windows of videos with different ages "
        f"({min(ages)}-{max(ages)} days at snapshot), so the medians mix cohorts that have had different time "
        "to accumulate watch time.",
        "audienceWatchRatio is segment plays per view, not the fraction of viewers still watching; it can "
        "exceed 1.00 when viewers replay a segment.",
        "relativeRetentionPerformance compares a video with similar-length YouTube videos; 0.50 is the peer "
        "midpoint, not a target.",
        f"Aggregated over {len(sample)} videos, these positions cannot show what in a story caused retention.",
    ]
    if confidence != "usable":
        caveats.append(
            f"The sample is too thin for a structural cue: {_confidence_reason(agreement, spread, weakest, confidence)}; "
            "the segment ranking is not a pattern this sample supports."
        )

    if directional:
        confidence = "directional"
        caveats.append(
            f"DIRECTIONAL ONLY: {len(sample)} young-channel videos (>= {min_views} views, >= {min_age} days) "
            "is below the 5-video planning floor; read it as a hint to test, not a pattern."
        )
        return RetentionEvidence(
            status="directional",
            reason=(
                f"Directional only ({len(sample)} videos, young channel): {weakest} is the weakest segment for "
                f"{agreement:.0%} of them. Not enough to change story structure; test one controlled variation."
            ),
            sample_size=len(sample),
            segments=segments,
            weakest=weakest,
            agreement=agreement,
            spread=spread,
            confidence=confidence,
            caveats=tuple(caveats),
            **common,
        )
    return RetentionEvidence(
        status="ready",
        sample_size=len(sample),
        segments=segments,
        weakest=weakest,
        agreement=agreement,
        spread=spread,
        confidence=confidence,
        caveats=tuple(caveats),
        **common,
    )


def _label(target: float) -> str:
    """The printed label of a sample position, e.g. ``0.10 -> "10%"``."""
    return _SEGMENT_LABELS[RETENTION_SEGMENTS.index(target)]


def _confidence_reason(agreement: float, spread: float, weakest: str, confidence: str) -> str:
    """Why the sample is or is not strong enough, in one clause."""
    if confidence == "usable":
        return (
            f"{agreement:.0%} of the sampled videos share {weakest} as their own weakest segment and the "
            f"widest segment spread is {spread:.2f}"
        )
    if agreement < RETENTION_MIN_AGREEMENT:
        return f"only {agreement:.0%} of the sampled videos have {weakest} as their own weakest segment"
    return f"the widest segment spread is {spread:.2f}"


def _segment_advice(evidence: RetentionEvidence) -> str:
    """One candidate planning cue, or an explicit refusal to give one."""
    if evidence.confidence != "usable":
        return (
            f"the sample is too thin ({evidence.confidence_reason}), so it cannot separate a pattern from noise; "
            "keep the current story structure and test one controlled variation instead of changing it. This is "
            "not a causal conclusion."
        )
    relative = [evidence.segments[label]["relative_median"] for label in _SEGMENT_LABELS]
    weakest_index = _SEGMENT_LABELS.index(evidence.weakest)
    gap = max(relative[i] for i in range(3) if i != weakest_index) - relative[weakest_index]
    if gap < RETENTION_MIN_GAP:
        return (
            "No segment is at least 0.10 below the strongest; avoid a data-driven structure change and test "
            "one controlled variation instead."
        )
    if relative[weakest_index] >= RETENTION_WEAK_RELATIVE:
        return (
            "No single weak segment is isolated; keep the established story arc and collect more comparable "
            "curves before changing structure."
        )
    direction = {
        0: "address the weakest section sooner: state the premise/stakes in the opening line.",
        1: "address the weakest section sooner: move a concrete escalation earlier and trim setup.",
        2: "address the weakest section sooner: bring the reveal forward and make the final implication concise.",
    }[weakest_index]
    return direction + " Keep the current story intent; this is a test, not a causal conclusion."


def _format_guidance(evidence: RetentionEvidence) -> str:
    """The printed form of the evidence, with its provenance in the same breath."""
    if evidence.status != "ready":
        return evidence.reason
    relative_text = "/".join(
        f"{evidence.segments[label]['relative_median']:.2f}" for label in _SEGMENT_LABELS
    )
    watched_text = "/".join(
        f"{evidence.segments[label]['watch_ratio_median']:.2f}" for label in _SEGMENT_LABELS
    )
    return (
        f"Sideplot retention sample: {evidence.sample_size} videos, each >={RETENTION_MIN_VIEWS} lifetime views and "
        f"{RETENTION_MIN_AGE_DAYS}-{RETENTION_MAX_AGE_DAYS} days old at snapshot {evidence.as_of} "
        f"(sampled ages {min(evidence.video_ages)}-{max(evidence.video_ages)} days); "
        f"curves refreshed {evidence.curves_refreshed_at}. "
        f"At elapsed {_SEGMENT_LABELS[0]}/{_SEGMENT_LABELS[1]}/{_SEGMENT_LABELS[2]}, median YouTube "
        f"relativeRetentionPerformance (0.50 is the peer midpoint for similar-length videos) was {relative_text}; "
        f"{evidence.weakest} is the weakest segment for {evidence.agreement:.0%} of the sampled videos. "
        f"Candidate planning cue: {_segment_advice(evidence)} Median audienceWatchRatio was {watched_text} segment "
        "plays per view; it is not the fraction of viewers remaining and can exceed 1.00 when viewers replay a "
        "segment. Curves are lifetime windows of different ages; these aggregate positions cannot identify story causes."
    )


def planning_guidance(report_path=PLANNING_REPORT_PATH, *, today=None):
    """Give local, evidence-bound pre-writing guidance from fresh retention curves."""
    return retention_evidence(report_path, today=today).guidance


# ---------------------------------------------------------------------------
# Actionable, provenance-bound feedback for individual videos.
#
# The aggregate RetentionEvidence above is deliberately cohort-level and never
# names a video. This section is the per-video counterpart: it reads the same
# local report and says what is actually known about one video, keeps the
# lifetime/age provenance beside every number, and names the signals people
# ask for that this report cannot supply instead of inventing a look-alike.
# Nothing here writes files, touches the network or changes the scheduler.
# ---------------------------------------------------------------------------

#: Signals commonly requested in feedback that this read-only YouTube Analytics
#: report does not contain. A look-alike metric is never substituted for them.
UNAVAILABLE_SIGNAL_NOTES: tuple[tuple[str, str], ...] = (
    (
        "completion_rate",
        "not a metric in this report; averageViewPercentage is an average, not the share of viewers who finished",
    ),
    (
        "rewatch_rate",
        "not reported; audienceWatchRatio is segment plays per view, not a viewer-level rewatch rate",
    ),
    (
        "swipe_away_rate",
        "not in the API report; import a YouTube Studio CSV (import_studio_csv) for swipe-away and CTR",
    ),
    (
        "instagram_metrics",
        "this report reads the authenticated YouTube channel only; no Instagram data is read or inferred",
    ),
)


@dataclass(frozen=True)
class VideoSignal:
    """One signal: its value plus the provenance that makes it readable."""

    name: str
    value: str
    source: str


@dataclass(frozen=True)
class VideoFeedback:
    """Actionable, evidence-bound feedback for one video in the local report.

    ``signals`` hold only measured values with their provenance. ``unavailable``
    lists requested signals the report cannot supply (including missing
    optional metrics) with the reason, so nothing is fabricated and no unsafe
    rate is derived. ``publication`` comes only from the local schedule state;
    analytics can never confirm an upload.
    """

    video_id: str
    as_of: str = ""
    age_days: int | None = None
    signals: tuple[VideoSignal, ...] = ()
    unavailable: tuple[VideoSignal, ...] = ()
    retention_cue: str = ""
    publication: str = ""
    advice: str = ""
    caveats: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        def signal(item: VideoSignal) -> dict[str, str]:
            return {"name": item.name, "value": item.value, "source": item.source}

        return {
            "video_id": self.video_id,
            "as_of": self.as_of,
            "age_days": self.age_days,
            "signals": [signal(item) for item in self.signals],
            "unavailable": [signal(item) for item in self.unavailable],
            "retention_cue": self.retention_cue,
            "publication": self.publication,
            "advice": self.advice,
            "caveats": list(self.caveats),
        }

    @property
    def formatted(self) -> str:
        """Local, readable form; identifies the video by id, never by title."""
        age = f", age {self.age_days}d" if self.age_days is not None else ""
        lines = [f"video {self.video_id} (snapshot {self.as_of}{age})"]
        lines.extend(f"  {item.name}: {item.value} [{item.source}]" for item in self.signals)
        lines.extend(f"  {item.name}: {item.value} - {item.source}" for item in self.unavailable)
        lines.extend((
            f"  retention: {self.retention_cue}",
            f"  publication: {self.publication}",
        ))
        if self.advice != self.retention_cue:
            lines.append(f"  next step: {self.advice}")
        lines.extend(f"  note: {caveat}" for caveat in self.caveats)
        return "\n".join(lines)


def read_report(report_path) -> dict[str, Any] | None:
    """Return the local report dict, or ``None`` when it is missing/malformed."""
    report, _, _ = _load_report(report_path)
    return report


def _count_signal(name: str, video: Mapping[str, Any], key: str, unit: str, as_of: str) -> VideoSignal | None:
    """A guarded non-negative count; no value is assumed for missing metrics."""
    value = video.get(key)
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return VideoSignal(name, f"{int(value):,} {unit}", f"lifetime count to snapshot {as_of}")
    return None


def _video_curve_view(video: Mapping[str, Any], report: Mapping[str, Any], today: date):
    """A fresh, complete curve and its status, without changing any cached data."""
    refresh_info = report.get("retentionRefresh")
    refreshed_at = refresh_info.get("refreshedAt") if isinstance(refresh_info, Mapping) else None
    if not refreshed_at or video.get("retentionRefreshedAt") != refreshed_at:
        return None, "no fresh retention curve was sampled for this video"
    try:
        curve_date = date.fromisoformat(str(refreshed_at))
        snapshot_date = date.fromisoformat(str(report["asOfDate"]))
    except (TypeError, ValueError, KeyError):
        return None, "the cached curve has no valid snapshot date"
    if not 0 <= (today - snapshot_date).days <= RETENTION_MAX_AGE_DAYS_CACHED:
        return None, "the view-count snapshot is stale"
    if not 0 <= (today - curve_date).days <= RETENTION_MAX_AGE_DAYS_CACHED:
        return None, "the cached retention curve is stale"
    points = _curve_points(video)
    if points is None:
        return None, "the cached retention curve is incomplete"
    return points, ""


def _video_cue(points: Mapping[float, tuple[float, float]]) -> str:
    """One single-video structural cue, or a refusal to pick a weak segment."""
    weakest = min(RETENTION_SEGMENTS, key=lambda target: points[target][0])
    relative = {target: points[target][0] for target in RETENTION_SEGMENTS}
    gap = max(value for target, value in relative.items() if target != weakest) - relative[weakest]
    label = _label(weakest)
    if relative[weakest] >= RETENTION_WEAK_RELATIVE or gap < RETENTION_MIN_GAP:
        return (
            f"{label} is this video's own weakest sampled segment, but the gap to the strongest is small; "
            "keep the current structure and test one controlled variation."
        )
    direction = {
        0: "state the premise and stakes in the opening line",
        1: "move a concrete escalation earlier and trim setup",
        2: "bring the reveal forward and make the final implication concise",
    }[RETENTION_SEGMENTS.index(weakest)]
    return (
        f"{label} is this video's own weakest sampled segment ({relative[weakest]:.2f} peer-relative); "
        f"in the next cut, {direction}. A single video's curve is an observation, not a causal conclusion."
    )


def video_feedback(
    report, *, state=None, today=None, video_id=None, state_problem: str = ""
) -> tuple[VideoFeedback, ...]:
    """Build actionable feedback for each video, grounded in actual local data.

    ``state`` is the schedule-state mapping (read-only by the caller); only its
    persisted ``status``/``publish_at`` may confirm a completion. ``video_id``,
    when given, limits the result to one video. ``state_problem`` lets a caller
    that could not read or parse the state file say why it is unusable; an
    absent state file stays a valid "no schedule record" answer. Never raises
    on a malformed report or state; missing/malformed pieces become explicit
    unavailable signals rather than guessed values.
    """
    today = today or date.today()
    if not isinstance(report, Mapping) or not isinstance(report.get("videos"), list):
        return ()
    as_of = str(report.get("asOfDate", ""))
    signals_by_id: dict[str, Mapping[str, Any]] = {}
    records = state.get("videos") if isinstance(state, Mapping) else None
    # Invalid state is not evidence that a video is absent from it: say the
    # state is unusable instead of claiming "no matching record". Only a
    # well-formed (possibly empty) state may answer "no record matched".
    if not state_problem:
        if state is not None and not isinstance(state, Mapping):
            state_problem = "schedule state is not a JSON object"
        elif isinstance(state, Mapping) and "videos" in state and not isinstance(records, Mapping):
            state_problem = "schedule state 'videos' is not a JSON object"
    if isinstance(records, Mapping):
        for record in records.values():
            if isinstance(record, Mapping) and isinstance(record.get("video_id"), str) and record["video_id"]:
                signals_by_id[record["video_id"]] = record
            elif not state_problem:
                state_problem = "schedule state has a malformed video record"

    feedback: list[VideoFeedback] = []
    for video in report["videos"]:
        if not isinstance(video, Mapping):
            continue
        vid = str(video.get("videoId", ""))
        if not vid or (video_id is not None and vid != video_id):
            continue

        measured: list[VideoSignal] = []
        unavailable: list[VideoSignal] = []
        for name, key, unit in (
            ("views", "views", "views"),
            ("shares", "shares", "shares"),
            ("likes", "likes", "likes"),
            ("engagedViews", "engagedViews", "engaged views"),
        ):
            signal = _count_signal(name, video, key, unit, as_of)
            if signal is not None:
                measured.append(signal)
            elif key == "engagedViews":
                unavailable.append(VideoSignal(name, "unavailable", "optional engagedViews metric not returned for this video"))
            else:
                unavailable.append(VideoSignal(name, "unavailable", f"no valid '{key}' metric in this report"))

        duration = video.get("averageViewDuration")
        if (
            isinstance(duration, (int, float))
            and not isinstance(duration, bool)
            and math.isfinite(duration)
            and duration >= 0
        ):
            measured.append(VideoSignal(
                "averageViewDuration", f"{duration:g} seconds",
                f"lifetime average to snapshot {as_of}",
            ))
        else:
            unavailable.append(VideoSignal(
                "averageViewDuration", "unavailable", "no valid duration in this report",
            ))

        pct = video.get("averageViewPercentage")
        if (
            isinstance(pct, (int, float))
            and not isinstance(pct, bool)
            and math.isfinite(pct)
            and 0 <= pct <= 100
        ):
            measured.append(VideoSignal(
                "averageViewPercentage", f"{pct:g}%",
                "lifetime average to snapshot; not a completion rate",
            ))
        else:
            unavailable.append(VideoSignal(
                "averageViewPercentage", "unavailable", "no valid percentage in this report",
            ))

        for name, reason in UNAVAILABLE_SIGNAL_NOTES:
            unavailable.append(VideoSignal(name, "unavailable", reason))

        points, reason = _video_curve_view(video, report, today)
        if points is None:
            retention_cue = f"unavailable - {reason}; refresh with `python -m pipeline.sideplot_feedback --refresh`."
            advice = (
                "No fresh per-video curve to act on: refresh retention before changing structure. "
                "Reach and average-view percentage alone cannot identify a story cause."
            )
        else:
            retention_cue = _video_cue(points)
            advice = retention_cue

        record = signals_by_id.get(vid)
        if state_problem:
            publication = f"Sideplot schedule unavailable ({state_problem}); publication not confirmed"
        elif record is None:
            publication = "no matching Sideplot schedule record for this video_id"
        else:
            status = str(record.get("status", "")).strip().lower() or "unknown"
            if status == "completed":
                publication = f"Sideplot schedule: completed; publish_at {record.get('publish_at') or 'unknown'}"
            else:
                publication = f"Sideplot schedule: status '{status}' (not confirmed completed)"

        age = video.get("ageDaysAtAsOf")
        age_days = int(age) if isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age) else None
        caveats = (
            "Lifetime totals to the snapshot date; YouTube reporting may lag, so this is not a complete-through-date figure.",
            "No rate is derived by dividing a count by views: views may be zero or stale, and averageViewPercentage is not a completion rate.",
            "This report does not rank videos or imply causes; compare metrics with age in mind.",
            "Publication status comes only from the local schedule state; analytics cannot confirm an upload.",
        )
        feedback.append(VideoFeedback(
            video_id=vid,
            as_of=as_of,
            age_days=age_days,
            signals=tuple(measured),
            unavailable=tuple(unavailable),
            retention_cue=retention_cue,
            publication=publication,
            advice=advice,
            caveats=caveats,
        ))
    return tuple(feedback)


def build_report(videos, rows, as_of, channel=None):
    metrics = {row["video"]: row for row in rows}
    records = []
    start_date = min((video["publishedAt"][:10] for video in videos), default=as_of.isoformat())
    for video in videos:
        published = datetime.fromisoformat(video["publishedAt"].replace("Z", "+00:00")).date()
        data = metrics.get(video["id"], {})
        records.append({
            "videoId": video["id"],
            "title": video["title"],
            "publishedAt": published.isoformat(),
            "ageDaysAtAsOf": (as_of - published).days,
            **{key: data.get(key) for key in ("views", "engagedViews", "averageViewDuration", "averageViewPercentage", "likes", "shares")},
        })
    return {
        "asOfDate": as_of.isoformat(),
        "analyticsStartDate": start_date,
        "dataFreshnessNote": "asOfDate is the requested Analytics API end date; YouTube reporting may lag, so it does not confirm data is complete through that date.",
        "ageNote": (
            "Videos have different ages; compare metrics with age in mind. Views and watch metrics here are "
            "lifetime totals to the snapshot date, not first-seven-day figures. "
            "This report does not rank videos or imply causes."
        ),
        "channel": channel,
        "videos": records,
    }



# ---------------------------------------------------------------------------
# Post-publish snapshots (48 h / 7 d) and YouTube Studio CSV import.
# Offline helpers only: no network, no credentials.
# ---------------------------------------------------------------------------

SNAPSHOT_AGES_HOURS = (48, 168)
#: A snapshot is only comparable if taken close to its target age; later is "missed".
SNAPSHOT_GRACE_HOURS = {48: 36, 168: 72}


def _as_utc(value) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def snapshots_due(published_at, taken=(), now=None) -> list[int]:
    """Target ages (hours) whose snapshot is due now and not yet taken.

    A target is due once the video is at least that old and still inside its grace window,
    so a lifetime counter read days late is never filed as a 48 h figure.
    """
    published = _as_utc(published_at)
    if published is None:
        return []
    age = ((_as_utc(now) if now is not None else datetime.now(timezone.utc)) - published).total_seconds() / 3600
    return [h for h in SNAPSHOT_AGES_HOURS
            if h not in set(taken) and h <= age <= h + SNAPSHOT_GRACE_HOURS[h]]


def _csv_number(value):
    text = str(value or "").strip().replace(",", "").replace("%", "")
    if ":" in text:  # m:ss or h:mm:ss durations -> seconds
        try:
            total = 0.0
            for part in text.split(":"):
                total = total * 60 + float(part)
            return total
        except ValueError:
            return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


_STUDIO_COLUMNS = (  # (substring of the normalised header, output key); first match wins
    ("clickthrough", "ctr_percent"),
    ("impressions", "impressions"),
    ("stayedtowatch", "stayed_to_watch_percent"),
    ("swipe", "swipe_away_percent"),
    ("averagepercentage", "averageViewPercentage"),
    ("averageviewduration", "averageViewDuration"),
    ("views", "views"),
)


def import_studio_csv(path) -> dict[str, dict[str, float]]:
    """Parse a YouTube Studio table export into ``{video_id: metrics}``.

    Understands impressions, CTR, views, stayed-to-watch, swipe-away and average view
    duration/percentage; swipe-away is derived as ``100 - stayed_to_watch`` when only
    the latter is exported. Unknown columns and the totals row are ignored.
    """
    import csv

    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        normalised = {re.sub(r"[^a-z]", "", str(k).lower()): v for k, v in row.items() if k}
        video_id = str(normalised.get("content") or normalised.get("videoid") or "").strip()
        if not video_id or video_id.lower() == "total":
            continue
        metrics: dict[str, float] = {}
        for header, raw in normalised.items():
            if header in {"content", "videoid", "videotitle", "videopublishtime", "duration"}:
                continue
            key = next((name for needle, name in _STUDIO_COLUMNS if needle in header), None)
            value = _csv_number(raw)
            if key and value is not None and key not in metrics:
                metrics[key] = value
        if "swipe_away_percent" not in metrics and "stayed_to_watch_percent" in metrics:
            metrics["swipe_away_percent"] = round(100 - metrics["stayed_to_watch_percent"], 4)
        out[video_id] = metrics
    return out


def _analytics_rows(analytics, metrics, as_of, start_date, channel_id, video_ids):
    rows, page_size = [], 200
    for offset in range(0, len(video_ids), 500):
        video_filter = ",".join(video_ids[offset:offset + 500])
        start_index = 1
        while True:
            result = analytics.reports().query(
                ids=f"channel=={channel_id}", startDate=start_date, endDate=as_of.isoformat(),
                metrics=metrics, dimensions="video", filters=f"video=={video_filter}", sort="video",
                startIndex=start_index, maxResults=page_size,
            ).execute()
            headers = [column["name"] for column in result.get("columnHeaders", [])]
            page = [dict(zip(headers, values)) for values in result.get("rows", [])]
            rows.extend(page)
            if len(page) < page_size:
                break
            start_index += len(page)
    return rows


def fetch_report(youtube, analytics, as_of=None, channel_id=None):
    as_of = as_of or date.today()
    channel_response = youtube.channels().list(part="snippet,contentDetails", mine=True).execute()
    items = channel_response.get("items", [])
    if not items:
        raise RuntimeError("YouTube returned no channel for this account.")
    if channel_id:
        items = [item for item in items if item["id"] == channel_id]
        if not items:
            raise RuntimeError("The selected channel is not available to this authorized account.")
    elif len(items) > 1:
        raise RuntimeError("This account has multiple channels. Re-run with --channel-id set to the intended channel ID.")
    selected_channel = items[0]
    if channel_identity_status({
        "channel": {
            "channelId": selected_channel["id"],
            "title": selected_channel["snippet"]["title"],
        }
    }) == "wrong":
        raise RuntimeError(
            "The selected YouTube channel is not the expected Sideplot Brand channel; refusing to write "
            "a Sideplot analytics report for it. Re-run with the Sideplot channel selected."
        )
    uploads_id = selected_channel["contentDetails"]["relatedPlaylists"]["uploads"]
    video_ids, page_token = [], None
    while True:
        params = {"part": "contentDetails", "playlistId": uploads_id, "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        page = youtube.playlistItems().list(**params).execute()
        video_ids.extend(item["contentDetails"]["videoId"] for item in page.get("items", []))
        page_token = page.get("nextPageToken")
        if not page_token:
            break

    videos = []
    for offset in range(0, len(video_ids), 50):
        result = youtube.videos().list(part="snippet", id=",".join(video_ids[offset:offset + 50])).execute()
        videos.extend({"id": item["id"], "title": item["snippet"]["title"], "publishedAt": item["snippet"]["publishedAt"]} for item in result.get("items", []))

    ids = [video["id"] for video in videos]
    start_date = min((video["publishedAt"][:10] for video in videos), default=as_of.isoformat())
    rows = _analytics_rows(analytics, BASE_METRICS, as_of, start_date, selected_channel["id"], ids)
    try:
        engaged = _analytics_rows(analytics, "engagedViews", as_of, start_date, selected_channel["id"], ids)
    except Exception as exc:
        if "engagedViews" not in str(exc):
            raise
        engaged = []
    engaged_by_video = {row["video"]: row.get("engagedViews") for row in engaged}
    for row in rows:
        row["engagedViews"] = engaged_by_video.get(row["video"])
    channel = {"channelId": selected_channel["id"], "title": selected_channel["snippet"]["title"]}
    return build_report(videos, rows, as_of, channel)


def _credentials(token_path, client_secrets, authorize):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise RuntimeError("Google API libraries are missing; install the project's Google API dependencies.") from exc

    token_path = Path(token_path).expanduser()
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES) if token_path.exists() else None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as exc:
            if not authorize:
                raise RuntimeError(
                    "The analytics token could not be refreshed; run again with --authorize."
                ) from exc
        else:
            token_path.write_text(creds.to_json(), encoding="utf-8")
    if creds and creds.valid:
        return creds
    if not authorize:
        raise RuntimeError(f"No valid read-only analytics token at {token_path}. Run again with --authorize.")
    client_secrets = Path(client_secrets).expanduser()
    if not client_secrets.is_file():
        raise RuntimeError(f"OAuth client file not found: {client_secrets}")
    creds = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES).run_local_server(port=0)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch read-only lifetime metrics for your YouTube channel videos.")
    parser.add_argument("--authorize", action="store_true", help="open Google OAuth consent when no valid token exists")
    parser.add_argument("--token", type=Path, default=TOKEN_PATH, help="separate read-only token path")
    parser.add_argument("--client-secrets", type=Path, default=CLIENT_SECRETS)
    parser.add_argument("--channel-id", help="choose one channel when the authorized account has multiple")
    parser.add_argument("--output", type=Path, help="JSON report path (written only after successful API reads)")
    args = parser.parse_args(argv)
    try:
        from googleapiclient.discovery import build

        creds = _credentials(args.token, args.client_secrets, args.authorize)
        report = fetch_report(build("youtube", "v3", credentials=creds), build("youtubeAnalytics", "v2", credentials=creds), channel_id=args.channel_id)
        output = args.output or Path.home() / "SideplotAnalytics" / f"youtube_analytics_{report['asOfDate']}.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Saved {len(report['videos'])} video records to {output}")
        return 0
    except Exception as exc:
        print(f"YouTube analytics report failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
