"""Source normalization, caching, parallel research and evidence ranking."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from filelock import FileLock
from intelligence.contracts.research import EvidenceSource, ResearchDossier, ResearchRequest

RESEARCH_SLICES = ("trend_demand", "competitor_format", "topics_sources")
MAX_EXCERPT_CHARS = 4000


def _utc(value: datetime | str | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def canonicalize_url(value: str) -> str:
    """Normalize an HTTP(S) source URL and remove fragments and default ports."""
    parsed = urlsplit(value.strip())
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("source URL must be an HTTP(S) URL without credentials")
    if any(re.search(r"token|key|secret|auth|signature|password", name, re.I) for name, _ in parse_qsl(parsed.query)):
        raise ValueError("source URL contains a credential-like query parameter")
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parsed.port and not ((scheme == "http" and parsed.port == 80) or (scheme == "https" and parsed.port == 443)):
        host = f"{host}:{parsed.port}"
    return urlunsplit((scheme, host, parsed.path or "/", parsed.query, ""))


def normalize_source(
    url: str,
    *,
    title: str,
    excerpt: str,
    fetched_at: datetime | str | None = None,
    published_at: str | None = None,
    access_method: str = "approved_fetch",
    reliability: str = "medium",
) -> EvidenceSource:
    canonical_url = canonicalize_url(url)
    clean_title = " ".join(str(title).split())[:300]
    clean_excerpt = " ".join(str(excerpt).split())[:MAX_EXCERPT_CHARS]
    if not clean_title or not clean_excerpt:
        raise ValueError("source title and excerpt are required")
    content_hash = hashlib.sha256(f"{clean_title}\n{clean_excerpt}".encode("utf-8")).hexdigest()
    return EvidenceSource(
        source_id=hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:24],
        canonical_url=canonical_url,
        title=clean_title,
        publisher=urlsplit(canonical_url).hostname or "unknown",
        fetched_at=_utc(fetched_at).isoformat(),
        published_at=published_at,
        excerpt=clean_excerpt,
        content_hash=content_hash,
        access_method=access_method,
        reliability=reliability,
    )


class ResearchCache:
    """Small SQLite cache for normalized source extracts; the DB path is trusted config."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._database() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sources (source_id TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS dossiers (cache_key TEXT PRIMARY KEY, cached_at TEXT NOT NULL, payload TEXT NOT NULL)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @contextmanager
    def _database(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, source_id: str, *, now: datetime | None = None, max_age: timedelta = timedelta(days=1)) -> EvidenceSource | None:
        with self._database() as connection:
            row = connection.execute("SELECT fetched_at, payload FROM sources WHERE source_id=?", (source_id,)).fetchone()
        if row is None or _utc(now) - _utc(row[0]) > max_age:
            return None
        return EvidenceSource.model_validate(json.loads(row[1])).model_copy(update={"access_method": "cached"})

    def put(self, source: EvidenceSource) -> None:
        payload = json.dumps(source.model_dump(), ensure_ascii=False, separators=(",", ":"))
        with self._database() as connection:
            connection.execute(
                "INSERT INTO sources(source_id, fetched_at, payload) VALUES (?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET fetched_at=excluded.fetched_at, payload=excluded.payload",
                (source.source_id, source.fetched_at, payload),
            )

    def get_or_fetch(
        self,
        source_id: str,
        fetch: Callable[[], EvidenceSource],
        *,
        now: datetime | None = None,
        max_age: timedelta = timedelta(days=1),
    ) -> EvidenceSource:
        with FileLock(f"{self.path}.{hashlib.sha256(source_id.encode()).hexdigest()}.lock"):
            cached = self.get(source_id, now=now, max_age=max_age)
            if cached is not None:
                return cached
            source = fetch()
            if not isinstance(source, EvidenceSource) or source.source_id != source_id:
                raise ValueError("fetcher returned a source with the wrong ID")
            self.put(source)
            return source

    def get_dossier(
        self,
        cache_key: str,
        *,
        run_id: str,
        now: datetime | None = None,
        max_age: timedelta = timedelta(days=1),
    ) -> ResearchDossier | None:
        with self._database() as connection:
            row = connection.execute(
                "SELECT cached_at, payload FROM dossiers WHERE cache_key=?", (cache_key,)
            ).fetchone()
        if row is None or _utc(now) - _utc(row[0]) > max_age:
            return None
        dossier = ResearchDossier.model_validate(json.loads(row[1]))
        return dossier.model_copy(update={
            "run_id": run_id,
            "sources": [source.model_copy(update={"access_method": "cached"}) for source in dossier.sources],
        })

    def put_dossier(self, cache_key: str, dossier: ResearchDossier, *, now: datetime | None = None) -> None:
        payload = json.dumps(dossier.model_dump(), ensure_ascii=False, separators=(",", ":"))
        with self._database() as connection:
            connection.execute(
                "INSERT INTO dossiers(cache_key, cached_at, payload) VALUES (?, ?, ?) ON CONFLICT(cache_key) DO UPDATE SET cached_at=excluded.cached_at, payload=excluded.payload",
                (cache_key, _utc(now).isoformat(), payload),
            )

    def get_or_fetch_dossier(
        self,
        cache_key: str,
        fetch: Callable[[], ResearchDossier],
        *,
        run_id: str,
        max_age: timedelta = timedelta(days=1),
    ) -> ResearchDossier:
        with FileLock(f"{self.path}.{hashlib.sha256(cache_key.encode()).hexdigest()}.lock"):
            cached = self.get_dossier(cache_key, run_id=run_id, max_age=max_age)
            if cached is not None:
                return cached
            dossier = fetch()
            if not isinstance(dossier, ResearchDossier) or dossier.run_id != run_id:
                raise ValueError("fetcher returned a mismatched research dossier")
            self.put_dossier(cache_key, dossier)
            return dossier


@dataclass(frozen=True)
class ResearchResult:
    run_id: str
    dossiers: tuple[ResearchDossier, ...]
    opportunities: tuple[dict, ...]
    failed_slices: tuple[str, ...]
    skipped: bool
    skip_reason: str | None = None
    hypotheses: tuple[dict, ...] = ()


def run_research_slices(
    run_id: str,
    adapters: Mapping[str, Callable[[ResearchRequest], ResearchDossier]],
    *,
    window: str = "24h",
    capability_refs: list[str] | None = None,
    max_workers: int = 3,
    cache: ResearchCache | None = None,
    cache_max_age: timedelta = timedelta(days=1),
) -> ResearchResult:
    """Run supplied independent slice adapters concurrently and fail each slice closed."""
    selected = [(name, adapters[name]) for name in RESEARCH_SLICES if name in adapters]
    if not selected:
        return ResearchResult(run_id, (), (), (), True, "no research adapters available")
    dossiers: dict[str, ResearchDossier] = {}
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(selected)))) as pool:
        futures = {}
        for name, adapter in selected:
            request = ResearchRequest(run_id=run_id, slice=name, window=window, capability_refs=capability_refs or [])
            cache_key = getattr(adapter, "cache_key", None)
            if cache is not None and callable(cache_key):
                future = pool.submit(
                    cache.get_or_fetch_dossier,
                    cache_key(request),
                    lambda adapter=adapter, request=request: adapter(request),
                    run_id=run_id,
                    max_age=cache_max_age,
                )
            else:
                future = pool.submit(adapter, request)
            futures[future] = name
        for future in as_completed(futures):
            name = futures[future]
            try:
                dossier = future.result()
                if not isinstance(dossier, ResearchDossier) or dossier.run_id != run_id or dossier.slice != name:
                    raise ValueError("adapter returned a mismatched research dossier")
                dossiers[name] = dossier
            except Exception as exc:
                failures.append(name)
                dossiers[name] = ResearchDossier(
                    run_id=run_id,
                    slice=name,
                    limitations=[f"research slice unavailable ({type(exc).__name__})"],
                )
    ordered = tuple(dossiers[name] for name, _ in selected)
    opportunities = rank_opportunities(ordered)
    skipped = not opportunities
    hypotheses = tuple(
        signal
        for dossier in ordered
        for signal in dossier.demand_signals
        if signal.get("status") == "hypothesis" and not signal.get("source_ids")
    )
    return ResearchResult(
        run_id,
        ordered,
        opportunities,
        tuple(sorted(failures)),
        skipped,
        "no source-backed opportunities" if skipped else None,
        hypotheses,
    )


def rank_opportunities(dossiers, *, limit: int = 20) -> tuple[dict, ...]:
    """Rank only candidates backed by source IDs; score measures evidence coverage, not virality."""
    sources = {source.source_id: source for dossier in dossiers for source in dossier.sources}
    ranked = []
    for dossier in dossiers:
        for raw in dossier.opportunities:
            candidate = dict(raw)
            source_ids = candidate.get("source_ids", candidate.get("evidence_ids", []))
            if isinstance(source_ids, str):
                source_ids = [source_ids]
            if not isinstance(source_ids, (list, tuple, set)):
                continue
            ids = sorted({str(source_id) for source_id in source_ids if str(source_id) in sources})
            if not ids:
                continue
            weights = {"high": 1.0, "medium": 0.6, "low": 0.3, "unknown": 0.0}
            evidence_score = round(min(1.0, sum(weights.get(sources[sid].reliability, 0.0) for sid in ids) / 3), 3)
            candidate["source_ids"] = ids
            candidate["evidence_score"] = evidence_score
            ranked.append(candidate)
    ranked.sort(key=lambda item: (-item["evidence_score"], str(item.get("opportunity_id", item.get("title", "")))))
    return tuple(ranked[:max(0, limit)])


def label_hypothesis(text: str) -> dict:
    """Keep LLM-only trend ideas separate from observed, source-backed evidence."""
    return {"statement": str(text).strip(), "status": "hypothesis", "source_ids": [], "evidence_ids": []}


def llm_trend_hypotheses(topics) -> tuple[dict, ...]:
    """Convert generated trend ideas into explicitly unverified hypotheses."""
    output = []
    for topic in topics:
        if isinstance(topic, str):
            text = topic
        else:
            text = getattr(topic, "topic", "")
            reason = getattr(topic, "reason", "")
            if reason:
                text = f"{text}: {reason}"
        if str(text).strip():
            output.append(label_hypothesis(str(text)))
    return tuple(output)


def trending_hypotheses_adapter(searcher: Callable[[], object]):
    """Wrap the legacy LLM trend search as hypotheses, never demand evidence."""
    def run(request: ResearchRequest) -> ResearchDossier:
        topics = searcher()
        hypotheses = [
            {**item, "status": "hypothesis", "evidence_kind": "llm_only"}
            for item in llm_trend_hypotheses(topics or [])
        ]
        return ResearchDossier(
            run_id=request.run_id,
            slice=request.slice,
            coverage="insufficient_coverage",
            demand_signals=hypotheses,
            limitations=["LLM trend ideas are unverified hypotheses, not observed demand."],
        )

    return run


def youtube_niche_adapter(service, config):
    """Adapt the existing bounded, read-only YouTube niche researcher.

    The caller supplies its already-authorized service and explicit queries;
    this adapter never starts OAuth or chooses topics from an LLM response.
    """
    from dataclasses import asdict
    from pipeline.sideplot_niche_research import research_niche

    normalized_config = config.normalized()

    def run(request: ResearchRequest) -> ResearchDossier:
        result = research_niche(service, normalized_config)
        sources = []
        source_ids_by_query: dict[str, list[str]] = {}
        for video in result.videos:
            title = str(video.get("title") or video.get("query") or "YouTube result").strip()
            excerpt = (
                f"{title}; channel {video.get('channel_title') or 'unknown'}; "
                f"published {video.get('published_at') or 'unknown'}; "
                f"duration {video.get('duration_seconds')} seconds; "
                f"public views {video.get('view_count') if video.get('view_count') is not None else 'unavailable'}"
            )
            source = normalize_source(
                str(video.get("url") or ""),
                title=title,
                excerpt=excerpt,
                fetched_at=video.get("fetched_at") or result.generated_at,
                published_at=video.get("published_at") or None,
                access_method="read_only_adapter",
                reliability="medium",
            )
            sources.append(source)
            source_ids_by_query.setdefault(str(video.get("query") or ""), []).append(source.source_id)
        opportunities = []
        for signal in result.evidence:
            query = str(signal.get("query") or "").strip()
            ids = sorted(set(source_ids_by_query.get(query, [])))
            if not query or not ids:
                continue
            opportunities.append({
                "opportunity_id": hashlib.sha256(query.casefold().encode("utf-8")).hexdigest()[:20],
                "premise": query,
                "source_ids": ids,
                "sample_size": int(signal.get("videos_sampled") or len(ids)),
                "evidence_kind": "public_search_sample",
            })
        has_evidence = bool(sources)
        return ResearchDossier(
            run_id=request.run_id,
            slice=request.slice,
            coverage="sufficient" if has_evidence and result.status == "ready" else "partial" if has_evidence else "insufficient_coverage",
            confidence=None,
            sources=sources,
            demand_signals=[{**dict(item), "evidence_kind": "public_search_sample", "retention_claims": False} for item in result.evidence],
            opportunities=opportunities,
            limitations=list(result.caveats) + (["research adapter reported errors"] if result.errors else []),
        )

    dimensions = json.dumps(asdict(normalized_config), sort_keys=True, default=str, separators=(",", ":"))
    run.cache_key = lambda request: hashlib.sha256(
        f"{dimensions}|{request.slice}|{request.window}|{','.join(request.capability_refs)}".encode("utf-8")
    ).hexdigest()
    return run
