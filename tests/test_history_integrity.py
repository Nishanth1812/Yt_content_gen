"""Corrupt analytics/learnings history must stay on disk; concurrent merges keep both writes."""

import importlib.util
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from intelligence.contracts import LearningProposal
from intelligence.services.learning import LearningsCorrupt, store_learnings
from pipeline.topic_ledger import TopicLedger, arm_labels

_spec = importlib.util.spec_from_file_location(
    "analytics_snapshot", Path(__file__).resolve().parents[1] / "scripts" / "analytics_snapshot.py"
)
snap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snap)

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def _proposal(proposal_id):
    return LearningProposal(
        proposal_id=proposal_id,
        evidence_ids=["v1", "v2"],
        cohort_size=2,
        hypothesis="Descriptive only, not causal.",
        confidence=0.9,
        scope="sideplot:title_pattern",
        expiry="2999-01-01T00:00:00Z",
    )


def _seed_ledger(path, video_id):
    ledger = TopicLedger(path)
    ledger.record({
        "id": video_id,
        "lane": "sideplot",
        "status": "published",
        "video_id": video_id,
        "published_at": (NOW - timedelta(hours=50)).isoformat(),
        "arm_labels": arm_labels(title="Why does it hum?", pacing="p"),
    })
    return ledger


def test_corrupt_snapshot_history_is_preserved_and_surfaced(tmp_path):
    path = tmp_path / "snapshots.json"
    original = b"{not-json snapshots"
    path.write_bytes(original)
    ledger = _seed_ledger(tmp_path / "ledger.json", "sideplot0")
    studio = {"sideplot0": {"stayed_to_watch_percent": 80.0, "ctr_percent": 6.0}}
    with pytest.raises(snap.SnapshotHistoryCorrupt, match="refusing to overwrite"):
        snap.take_snapshots(studio=studio, ledger=ledger, store_path=path, now=NOW)
    assert path.read_bytes() == original
    with pytest.raises(snap.SnapshotHistoryCorrupt):
        snap.run(studio=studio, ledger=ledger, snapshot_path=path, learnings_path=tmp_path / "learn.json", now=NOW)
    assert path.read_bytes() == original


def test_wrong_structure_snapshot_history_is_not_replaced(tmp_path):
    path = tmp_path / "snapshots.json"
    original = json.dumps({"schema": "analytics_snapshots/v1", "snapshots": "nope"}).encode("utf-8")
    path.write_bytes(original)
    ledger = _seed_ledger(tmp_path / "ledger.json", "sideplot0")
    studio = {"sideplot0": {"views": 10.0}}
    with pytest.raises(snap.SnapshotHistoryCorrupt):
        snap.take_snapshots(studio=studio, ledger=ledger, store_path=path, now=NOW)
    assert path.read_bytes() == original


def test_corrupt_learnings_history_is_preserved_and_surfaced(tmp_path):
    path = tmp_path / "learnings.json"
    original = b'{"learnings": ['
    path.write_bytes(original)
    with pytest.raises(LearningsCorrupt, match="refusing to overwrite"):
        store_learnings([_proposal("learn-a")], path=path)
    assert path.read_bytes() == original


def test_missing_history_still_writes_new_files(tmp_path):
    ledger = _seed_ledger(tmp_path / "ledger.json", "sideplot0")
    studio = {"sideplot0": {"stayed_to_watch_percent": 80.0, "ctr_percent": 6.0}}
    snapshots = tmp_path / "snapshots.json"
    learnings = tmp_path / "learnings.json"
    summary = snap.run(
        studio=studio, ledger=ledger, snapshot_path=snapshots, learnings_path=learnings, now=NOW
    )
    assert summary["new_snapshots"] == 1
    assert snapshots.is_file()
    store_learnings([_proposal("learn-a")], path=learnings)
    stored = json.loads(learnings.read_text(encoding="utf-8"))["learnings"]
    assert stored[0]["proposal_id"] == "learn-a"


def test_concurrent_learning_merges_keep_both_proposals(tmp_path):
    path = tmp_path / "learnings.json"
    errors = []

    def write(proposal_id):
        try:
            store_learnings([_proposal(proposal_id)], path=path)
        except Exception as exc:  # noqa: BLE001 - collect for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(f"learn-{i}",)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    stored = json.loads(path.read_text(encoding="utf-8"))["learnings"]
    assert {row["proposal_id"] for row in stored} == {f"learn-{i}" for i in range(8)}


def test_concurrent_snapshot_merges_keep_both_videos(tmp_path):
    path = tmp_path / "snapshots.json"
    errors = []

    def write(video_id):
        try:
            ledger = _seed_ledger(tmp_path / f"{video_id}.json", video_id)
            studio = {video_id: {"stayed_to_watch_percent": 70.0, "ctr_percent": 5.0}}
            snap.take_snapshots(studio=studio, ledger=ledger, store_path=path, now=NOW)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(f"vid{i}",)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    rows = json.loads(path.read_text(encoding="utf-8"))["snapshots"]
    assert {row["snapshot"]["platform_video_id"] for row in rows} == {f"vid{i}" for i in range(6)}
