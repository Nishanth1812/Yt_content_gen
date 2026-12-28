import importlib.util
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.youtube_analytics import import_studio_csv, snapshots_due
from intelligence.services.learning import active_learnings, store_learnings
from pipeline.topic_ledger import TopicLedger, arm_labels, similarity, stamp_arm_labels

_spec = importlib.util.spec_from_file_location("analytics_snapshot", Path(__file__).resolve().parents[1] / "scripts" / "analytics_snapshot.py")
snap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snap)

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def test_ledger_flags_near_duplicates_and_reused_assets(tmp_path):
    ledger = TopicLedger(tmp_path / "l.json")
    ledger.record({"id": "a", "lane": "sideplot", "title": "The lighthouse that never turned off", "premise": "A lighthouse keeper finds the lamp lit for decades", "assets": ["pexels:1"]})
    dup = ledger.check({"title": "The lighthouse that never turned off!", "assets": ["pexels:1", "pexels:2"]})
    assert dup.duplicate and dup.matches[0]["field"] == "title" and dup.reused_assets == ["pexels:1"]
    assert not ledger.check({"title": "Why submarines hum at night", "premise": "Sonar crews hear a hum"}).duplicate
    assert ledger.recent("premise") == ["A lighthouse keeper finds the lamp lit for decades"]
    ledger.record({"id": "a", "status": "published", "video_id": "v1"})  # merge by id, no duplicate row
    assert len(ledger.entries()) == 1 and ledger.entries()[0]["premise"]
    assert similarity("a b c d", "a b c d") == 1.0 and similarity("", "x") == 0.0


def test_ledger_survives_corrupt_file(tmp_path):
    path = tmp_path / "l.json"
    path.write_text("{broken")
    assert TopicLedger(path).entries() == [] and not TopicLedger(path).check("anything").duplicate


def test_arm_labels_and_stamp():
    labels = arm_labels(title="Why does it hum?", hook="Watch the third window", cover_layout="split", pacing="fast")
    assert labels == {"title_pattern": "question", "hook_style": "command", "cover_layout": "split", "pacing_preset": "fast"}
    meta = {}
    assert stamp_arm_labels(meta, title="7 clues")["title_pattern"] == "number" and "experiment_arms" in meta


def test_snapshots_due_windows():
    pub = NOW - timedelta(hours=50)
    assert snapshots_due(pub, (), NOW) == [48]
    assert snapshots_due(pub, (48,), NOW) == []
    assert snapshots_due(NOW - timedelta(hours=100), (), NOW) == []  # 48h missed, 7d not yet
    assert snapshots_due(NOW - timedelta(hours=170), (48,), NOW) == [168]
    assert snapshots_due("garbage", (), NOW) == []


def test_studio_csv_import(tmp_path):
    csv = tmp_path / "s.csv"
    csv.write_text(
        'Content,Video title,Impressions,Impressions click-through rate (%),Views,Stayed to watch (%),Average view duration\n'
        'Total,,"2,000",4.0,900,70,0:20\nabc123,Hum,"1,200",5.5,400,72.5,0:18\n', encoding="utf-8")
    data = import_studio_csv(csv)
    assert list(data) == ["abc123"]
    assert data["abc123"] == {"impressions": 1200.0, "ctr_percent": 5.5, "views": 400.0,
                              "stayed_to_watch_percent": 72.5, "averageViewDuration": 18.0, "swipe_away_percent": 27.5}


def _seed(ledger, lane, n, arm_of):
    for i in range(n):
        ledger.record({"id": f"{lane}{i}", "lane": lane, "status": "published", "video_id": f"{lane}{i}",
                       "published_at": (NOW - timedelta(hours=50)).isoformat(), "arm_labels": arm_labels(title=arm_of(i), pacing="p")})


def test_closed_loop_snapshots_to_active_learnings_offline(tmp_path):
    ledger = TopicLedger(tmp_path / "l.json")
    _seed(ledger, "sideplot", 6, lambda i: "Why does it hum?" if i < 3 else "The hum nobody heard")
    studio = {f"sideplot{i}": {"stayed_to_watch_percent": 80.0 if i < 3 else 50.0 + i, "ctr_percent": 6.0} for i in range(6)}
    summary = snap.run(studio=studio, ledger=ledger, snapshot_path=tmp_path / "s.json", learnings_path=tmp_path / "learn.json", now=NOW)
    assert summary["new_snapshots"] == 6
    assert snap.run(studio=studio, ledger=ledger, snapshot_path=tmp_path / "s.json", learnings_path=tmp_path / "learn.json", now=NOW)["new_snapshots"] == 0
    found = active_learnings("sideplot", path=tmp_path / "learn.json", now=NOW)
    assert found and all(p.scope.startswith("sideplot:") for p in found)
    assert any("DIRECTIONAL" in p.hypothesis for p in found)  # 6 videos = young channel
    assert active_learnings("shorts", path=tmp_path / "learn.json", now=NOW) == ()  # unseeded lane stays empty
    assert active_learnings("sideplot", path=tmp_path / "learn.json", now=NOW + timedelta(days=90)) == ()


def test_no_data_degrades_to_nothing(tmp_path):
    ledger = TopicLedger(tmp_path / "l.json")
    _seed(ledger, "sideplot", 2, lambda i: "x")
    summary = snap.run(ledger=ledger, snapshot_path=tmp_path / "s.json", learnings_path=tmp_path / "n.json", now=NOW)
    assert summary == {"new_snapshots": 0, "learnings": {"sideplot": 0}}
    assert active_learnings("sideplot", path=tmp_path / "missing.json") == ()


def test_niche_research_entry_points(tmp_path, monkeypatch):
    from pipeline import sideplot_niche_research as nr

    monkeypatch.delenv("SIDEPLOT_NICHE_QUERIES", raising=False)
    assert nr.run_daily()["status"] == "no_queries"
    monkeypatch.setattr(nr, "build_service", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no token")))
    unavailable = nr.run_daily(["x"], output_path=tmp_path / "o.json")
    assert unavailable["status"] == "unavailable" and "no token" in unavailable["error"]
    report = {"schema": nr.SCHEMA, "generated_at": "2026-12-09T00:00:00+00:00", "evidence": [
        {"query": "cold war signals", "videos_sampled": 8, "view_count": {"median": 900}},
        {"query": "deep sea", "videos_sampled": 4, "view_count": {"median": 5000}}]}
    (tmp_path / "sideplot_niche_research_2026-12-09.json").write_text(json.dumps(report))
    got = nr.latest_report(directory=tmp_path, today=date(2026, 12, 10))
    assert [t["topic"] for t in nr.topics_from_report(got)] == ["deep sea", "cold war signals"]
    assert nr.latest_report(directory=tmp_path, today=date(2026, 12, 30)) is None


def test_trending_prefers_real_data_and_labels_llm(monkeypatch):
    from pipeline import trending_searcher as ts

    monkeypatch.setattr(ts, "_topics_from_niche_research", lambda: [ts.TrendingTopic("deep sea", "r", verified=True, source="youtube_niche_research")])
    assert ts.search_trending_topics()[0].verified
    parsed = ts._parse_trending_response("1. Haunted lift — creepy — CATEGORY: mystery")
    assert parsed[0].verified is False and "unverified" in parsed[0].reason


def test_title_pipeline_grounding_and_no_clickbait_templates():
    from pipeline.social_metadata import _title_candidates
    from pipeline.title_ctr import score_title, select_best_title

    brief = SimpleNamespace(topic="deep sea cables", script="Cables carry nearly all internet traffic. More later.")
    texts = [t for t, _ in _title_candidates(brief)]
    assert not any("got wrong" in t or "Nobody tells you" in t for t in texts)
    assert any("Cables carry" in t for t in texts)
    _title, data = select_best_title(["Deep sea cables carry the internet", "Watch this twice"], topic="deep sea cables", hook_line="Cables carry the internet")
    assert data["measured_factors"]["topic_opening_fit"] > 0
    assert score_title("Deep sea cables", topic="deep sea cables")["measured_factors"]["topic_opening_fit"] > 0


def test_approval_gates_derive_from_run_qa(tmp_path):
    from intelligence.quality_approval_cli import ApprovalError, gates_from_run_qa
    from pipeline.qa.gates import GateResult, QaReport, Status

    QaReport("r", "sideplot", [GateResult("production", Status.PASS, "", {}, True), GateResult("claims", Status.WARN, "", {}, False),
                               GateResult("render", Status.ERROR, "", {}, True)], "now").write(tmp_path / "qa_report.json")
    assert gates_from_run_qa(tmp_path) == {"production": "pass", "claims": "warn", "render": "fail"}
    with pytest.raises(ApprovalError):
        gates_from_run_qa(tmp_path / "nope")


def test_lane_neutral_content_qa_skips_fruit_checks(tmp_path):
    from pipeline.content_qa import check_lane_neutral

    names = {c["name"] for c in check_lane_neutral(tmp_path)["checks"]}
    assert "text_fruit_match" not in names and "character_colour" not in names and "technical_specs" in names


def test_directional_retention_floor(tmp_path):
    from backend.youtube_analytics import directional_retention_evidence, retention_evidence

    videos = [{"videoId": f"v{i}", "views": 150, "ageDaysAtAsOf": 10, "retentionRefreshedAt": "2026-12-09",
               "retentionCurve": [{"elapsedVideoTimeRatio": r, "relativeRetentionPerformance": 0.5, "audienceWatchRatio": 0.9}
                                  for r in (0.1, 0.5, 0.9)]} for i in range(3)]
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"asOfDate": "2026-12-09", "retentionRefresh": {"refreshedAt": "2026-12-09", "selection": "t"}, "videos": videos}))
    assert retention_evidence(path, today=date(2026, 12, 10)).status == "small_sample"
    evidence = directional_retention_evidence(path, today=date(2026, 12, 10))
    assert evidence.status == "directional" and not evidence.usable and evidence.confidence == "directional"
    assert "Directional" in evidence.guidance


def test_story_beats_avoid_hooks_already_in_the_ledger(tmp_path, monkeypatch):
    import random

    from pipeline import dynamic_story_generator as dsg

    monkeypatch.setenv("TOPIC_LEDGER_PATH", str(tmp_path / "l.json"))
    bank = dsg.CATEGORY_BANKS["mystery"][dsg.STAGE_ORDER[0]]
    seen = set(bank[:-1])
    TopicLedger().record({"lane": "sideplot", "hook": next(iter(seen)), "archetype": "mystery"})
    assert dsg._ledger_recent_hooks("mystery") == [next(iter(seen))]
    for seed in range(20):
        beats = dsg._build_beats("mystery", seed=seed, archetype_name="mystery")
        assert beats[0].text != next(iter(seen))


def test_intelligence_cli_passes_prior_premises_and_records_approval(tmp_path):
    from unittest.mock import Mock

    from intelligence.__main__ import main

    dirs = {"work": tmp_path / "work", "cache": tmp_path / "cache"}
    TopicLedger(dirs["cache"] / "topic_ledger.json").record({"lane": "sideplot", "premise": "A signal from tomorrow"})
    runner = Mock(return_value={"status": "approved", "production_id": "p1", "approval_record": {"premise": "New premise"}})
    code = main(["--agentic", "--production-id", "p1", "--run-id", "r1"], runner=runner, dirs=dirs, environ={},
                store_factory=lambda p: object(), scope_factory=lambda p: object(), model_factory=lambda r: object(),
                stdout=SimpleNamespace(write=lambda s: None), stderr=SimpleNamespace(write=lambda s: None))
    assert code == 0
    assert runner.call_args.kwargs["prior_premises"] == ("A signal from tomorrow",)
    assert TopicLedger(dirs["cache"] / "topic_ledger.json").recent("premise")[-1] == "New premise"
