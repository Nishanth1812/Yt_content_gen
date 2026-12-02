"""P1b-6: one final ``qa_report.json`` per run, written once after every gate.

Each runner gets the same cases: a passing early gate followed by a failing
final gate, a passing early gate followed by a raising final gate, the order
of the single write against the gate calls, evidence bound to the output
bytes, and a changed output refused at delivery or admission.

Recorders count every ``finalize_qa_report`` call and every write of a file
named ``qa_report.json``, in call order, next to every gate call.
"""

import ast
import hashlib
import json
import runpy
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

import pipeline.clipnova.runner as clipnova_runner
import pipeline.qa.gates as gates
import pipeline.sideplot_runner as sideplot_runner
from pipeline.artifacts import file_hash
from pipeline.qa.admission import require_admission
from pipeline.qa.gates import GateResult, PublishBlocked, QaReport, Status
from pipeline.sideplot_upload import publish_upload
from tests.test_p1b_lane_blocking import _production, _report, _run, _work
from tests.test_p1b_lane_blocking import _shared_qa_gate as real_shared_qa_gate

import run_pipeline

ROOT = Path(__file__).resolve().parent.parent


class QaRecorder:
    """Ordered log of gate calls, finalize calls and qa_report.json writes."""

    def __init__(self):
        self.events = []

    def gate_indexes(self):
        return [i for i, event in enumerate(self.events) if event[0] == "gate"]

    def finalize_indexes(self):
        return [i for i, event in enumerate(self.events) if event[0] == "finalize"]

    def write_indexes(self):
        return [i for i, event in enumerate(self.events) if event[0] == "write"]


def _spy_finalize(real, recorder):
    def spy(report, run_dir):
        recorder.events.append(("finalize", str(run_dir)))
        return real(report, run_dir)
    return spy


def _spy_write(real, recorder):
    def spy(path, payload, *args, **kwargs):
        if Path(path).name == "qa_report.json":
            recorder.events.append(("write", str(path)))
        return real(path, payload, *args, **kwargs)
    return spy


@contextmanager
def qa_recording(recorder, *modules):
    """Record finalize and qa_report writes everywhere a runner can reach them."""
    with ExitStack() as stack:
        stack.enter_context(patch.object(gates, "finalize_qa_report", _spy_finalize(gates.finalize_qa_report, recorder)))
        stack.enter_context(patch.object(gates, "atomic_write_json", _spy_write(gates.atomic_write_json, recorder)))
        for module in modules:
            stack.enter_context(patch.object(module, "atomic_write_json", _spy_write(module.atomic_write_json, recorder)))
            if hasattr(module, "finalize_qa_report"):
                stack.enter_context(patch.object(module, "finalize_qa_report", _spy_finalize(module.finalize_qa_report, recorder)))
        yield recorder


def assert_single_final_write_after_last_gate(recorder):
    assert recorder.gate_indexes(), "no gate ran"
    assert len(recorder.finalize_indexes()) == 1, recorder.events
    assert len(recorder.write_indexes()) == 1, recorder.events
    assert recorder.finalize_indexes()[0] > max(recorder.gate_indexes()), recorder.events


def _gate(recorder, gate_id, outcome):
    """A gate that records its call, then returns ``outcome`` or raises it."""
    def gate(ctx):
        recorder.events.append(("gate", gate_id))
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    return gate_id, gate


def _passing(gate_id):
    return GateResult(gate_id, Status.PASS, f"{gate_id} ok", {}, False)


def _failing(gate_id):
    return GateResult(gate_id, Status.FAIL, f"{gate_id} failed", {"failed": True}, True)


# --- ClipNova -----------------------------------------------------------------

def _clipnova_exports():
    """Entries under the real ClipNova export folder; a refused export may leave it empty, never populated."""
    parent = clipnova_runner.channel_export_dir("ClipNova")
    return sorted(parent.iterdir()) if parent.exists() else []


def _clipnova_run(tmp_path, monkeypatch, outcomes, *, tamper_after_finalize=False, resume_run_id=None):
    from pipeline.clipnova.highlights import HighlightWindow
    from pipeline.clipnova.runner import run_clipnova_complete

    monkeypatch.setenv("YT_OUTPUT_ROOT", str(tmp_path / "exports"))
    source = tmp_path / "incoming.mp4"
    source.write_bytes(b"input")
    listing = tmp_path / "clips.txt"
    listing.write_text(str(source))
    windows = [HighlightWindow(clip_id="incoming", start=i, end=i + 1, energy_score=1) for i in (0, 1)]
    helpers = runpy.run_path(str(ROOT / "tests" / "test_clipnova_runner.py"))
    recorder = QaRecorder()
    calls = iter(outcomes)

    def validator(path, *args, **kwargs):
        recorder.events.append(("gate", str(path)))
        outcome = next(calls)
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return outcome(Path(path))
        return outcome

    tampered = []
    real_finalize = clipnova_runner.finalize_qa_report

    def finalize_then_tamper(report, run_dir):
        path = real_finalize(report, run_dir)
        if tamper_after_finalize:
            target = Path(report.results[0].evidence["path"])
            target.write_bytes(b"tampered after QA")
            tampered.append(target)
        return path

    with ExitStack() as stack:
        for mock in helpers["_standard_mocks"]():
            stack.enter_context(mock)
        stack.enter_context(patch("pipeline.clipnova.runner.detect_highlights_from_audio", return_value=windows))
        stack.enter_context(patch("pipeline.clipnova.runner.validate_clipnova_output", side_effect=validator))
        if tamper_after_finalize:
            stack.enter_context(patch.object(clipnova_runner, "finalize_qa_report", finalize_then_tamper))
        else:
            stack.enter_context(qa_recording(recorder, clipnova_runner))
        result = run_clipnova_complete(listing, content_root=tmp_path, resume_run_id=resume_run_id)
    return result, recorder, tampered


PASS_MP4 = {"passed": True, "reason": "ok"}


def test_clipnova_early_pass_then_failing_final_gate_persists_the_fail(tmp_path, monkeypatch):
    result, _, _ = _clipnova_run(tmp_path, monkeypatch, [PASS_MP4, {"passed": False, "reason": "broken second"}])
    assert result.status == "failed" and not result.success
    report = QaReport.load(result.final_videos_dir / "qa_report.json")
    assert [r.status for r in report.results] == [Status.PASS, Status.FAIL]
    assert report.blocks_publish


def test_clipnova_early_pass_then_raising_final_gate_persists_an_error(tmp_path, monkeypatch):
    result, _, _ = _clipnova_run(tmp_path, monkeypatch, [PASS_MP4, RuntimeError("qa exploded")])
    assert result.status == "failed" and not result.success
    report = QaReport.load(result.final_videos_dir / "qa_report.json")
    assert [r.status for r in report.results] == [Status.PASS, Status.ERROR]
    assert report.blocks_publish


def test_clipnova_writes_the_verdict_once_after_every_gate(tmp_path, monkeypatch):
    result, recorder, _ = _clipnova_run(tmp_path, monkeypatch, [PASS_MP4, PASS_MP4])
    assert result.status == "complete" and result.success
    assert len(recorder.gate_indexes()) == 2
    assert_single_final_write_after_last_gate(recorder)
    report = QaReport.load(result.final_videos_dir / "qa_report.json")
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS]
    for item in report.results:
        output = Path(item.evidence["path"])
        assert output.is_file()
        assert item.evidence["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
        deliverables = item.evidence["deliverables"]
        assert set(deliverables) == {"master.mp4", "cover.jpg", "metadata.txt"}
        for record in deliverables.values():
            delivered = Path(record["path"])
            assert record["sha256"] == hashlib.sha256(delivered.read_bytes()).hexdigest()
            assert record["size"] == delivered.stat().st_size


def test_clipnova_output_changed_during_qa_is_an_error_and_exports_nothing(tmp_path, monkeypatch):
    def mutate(path):
        path.write_bytes(b"changed while QA ran")
        return {"passed": True, "reason": "ok"}

    result, _, _ = _clipnova_run(tmp_path, monkeypatch, [PASS_MP4, mutate])
    assert result.status == "failed" and not result.success
    report = QaReport.load(result.final_videos_dir / "qa_report.json")
    assert report.results[1].status == Status.ERROR and "changed" in report.results[1].message
    assert report.blocks_publish
    assert _clipnova_exports() == []


def test_clipnova_output_tampered_after_qa_is_refused_at_export(tmp_path, monkeypatch):
    result, _, tampered = _clipnova_run(
        tmp_path, monkeypatch, [PASS_MP4, PASS_MP4], tamper_after_finalize=True,
    )
    assert tampered, "the tamper hook did not run"
    assert result.status == "failed" and not result.success
    assert "QA hash mismatch" in result.reason
    assert _clipnova_exports() == []


# --- Sideplot -----------------------------------------------------------------

def test_sideplot_early_pass_then_failing_final_gate_persists_the_fail(tmp_path):
    recorder = QaRecorder()

    def final_fail(production_qa, master, *, strict=False):
        recorder.events.append(("gate", "production"))
        return GateResult("production", Status.FAIL, "final production fail",
                          {"video_path": str(master), "sha256": file_hash(master), "hard": True}, True)

    with qa_recording(recorder, sideplot_runner), pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "fail", _production(), shared_gate=final_fail)
    work = _work(tmp_path / "fail")
    report = _report(work)
    assert [r.gate_id for r in report.results] == ["render", "deliverables", "production"]
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS, Status.FAIL]
    assert report.blocks_publish
    assert_single_final_write_after_last_gate(recorder)


def test_sideplot_early_pass_then_raising_final_gate_persists_an_error(tmp_path):
    recorder = QaRecorder()

    def final_raises(production_qa, master, *, strict=False):
        recorder.events.append(("gate", "production"))
        raise RuntimeError("final gate crashed")

    with qa_recording(recorder, sideplot_runner), pytest.raises(RuntimeError, match="QA failed: final gate crashed"):
        _run(tmp_path / "raise", _production(), shared_gate=final_raises)
    work = _work(tmp_path / "raise")
    report = _report(work)
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS, Status.ERROR]
    assert report.blocks_publish
    assert json.loads((work / "build_report.json").read_text(encoding="utf-8"))["status"] == "FAILED_QA"


def _recording_gate(recorder, gate_id, real):
    def gate(*args, **kwargs):
        recorder.events.append(("gate", gate_id))
        return real(*args, **kwargs)
    return gate


def test_sideplot_writes_the_verdict_once_after_every_gate(tmp_path):
    recorder = QaRecorder()

    def final_pass(production_qa, master, *, strict=False):
        recorder.events.append(("gate", "production"))
        return real_shared_qa_gate(_production(), master, strict=strict)

    with ExitStack() as stack:
        stack.enter_context(qa_recording(recorder, sideplot_runner))
        stack.enter_context(patch.object(sideplot_runner, "_render_gate", _recording_gate(
            recorder, "render", sideplot_runner._render_gate)))
        stack.enter_context(patch.object(sideplot_runner, "_deliverables_gate", _recording_gate(
            recorder, "deliverables", sideplot_runner._deliverables_gate)))
        work = _run(tmp_path / "ok", _production(), shared_gate=final_pass)
    assert [event[1] for event in recorder.events if event[0] == "gate"] == ["render", "deliverables", "production"]
    assert_single_final_write_after_last_gate(recorder)
    report = _report(work)
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS, Status.PASS]
    master = work / "master.mp4"
    evidence = report.results[2].evidence
    assert evidence["video_path"] == str(master)
    assert evidence["sha256"] == hashlib.sha256(master.read_bytes()).hexdigest()
    assert report.results[0].evidence["sha256"] == evidence["sha256"]
    deliverables = report.results[1].evidence["deliverables"]
    assert set(deliverables) == {"master.mp4", "cover.jpg", "metadata.json", "asset_manifest.json"}
    for name, record in deliverables.items():
        assert record["sha256"] == hashlib.sha256((work / name).read_bytes()).hexdigest()
        assert record["size"] == (work / name).stat().st_size


def test_sideplot_producer_crash_writes_one_blocking_error_report(tmp_path):
    recorder = QaRecorder()
    with qa_recording(recorder, sideplot_runner), pytest.raises(RuntimeError, match="producer boom"):
        _run(tmp_path / "producer", _production(), quality_error=RuntimeError("producer boom"))
    work = _work(tmp_path / "producer")
    assert json.loads((work / "build_report.json").read_text(encoding="utf-8"))["status"] == "FAILED_QA"
    report = _report(work)
    assert [r.gate_id for r in report.results] == ["qa"]
    assert report.results[0].status == Status.ERROR and report.blocks_publish
    assert len(recorder.finalize_indexes()) == 1 and len(recorder.write_indexes()) == 1
    with pytest.raises(PublishBlocked):
        require_admission(work, work / "master.mp4")


def test_sideplot_changed_master_is_refused_at_admission(tmp_path):
    work = _run(tmp_path / "changed", _production())
    videos = tmp_path / "Videos"
    (work / "master.mp4").write_bytes(b"edited after QA")
    with pytest.raises(PublishBlocked, match="changed since QA"):
        require_admission(work, work / "master.mp4")
    with pytest.raises(PublishBlocked):
        publish_upload(work, videos)
    assert not videos.exists()


# --- Shorts (run_pipeline.finalize_shorts_qa) ---------------------------------

def _shorts_video(tmp_path, data=b"short-video"):
    short_dir = tmp_path / "final"
    short_dir.mkdir(parents=True, exist_ok=True)
    video = short_dir / "Short.mp4"
    video.write_bytes(data)
    return short_dir, video


def test_shorts_early_pass_then_failing_final_gate_persists_the_fail(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    recorder = QaRecorder()
    gates_list = [
        _gate(recorder, "technical", _passing("technical")),
        _gate(recorder, "content", _failing("content")),
    ]
    with qa_recording(recorder, run_pipeline):
        report = run_pipeline.finalize_shorts_qa("short_1", short_dir, video, "Banana HR", gates_list)
    persisted = QaReport.load(short_dir / "qa_report.json")
    assert [r.status for r in persisted.results] == [Status.PASS, Status.FAIL]
    assert persisted.blocks_publish and report.blocks_publish


def test_shorts_early_pass_then_raising_final_gate_persists_an_error(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    recorder = QaRecorder()
    gates_list = [
        _gate(recorder, "technical", _passing("technical")),
        _gate(recorder, "content", RuntimeError("checker boom")),
    ]
    with qa_recording(recorder, run_pipeline):
        run_pipeline.finalize_shorts_qa("short_2", short_dir, video, "Banana HR", gates_list)
    persisted = QaReport.load(short_dir / "qa_report.json")
    assert [r.status for r in persisted.results] == [Status.PASS, Status.ERROR]
    assert "checker boom" in persisted.results[1].message
    assert persisted.blocks_publish


def test_shorts_writes_the_verdict_once_after_every_gate(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    recorder = QaRecorder()
    gates_list = [
        _gate(recorder, "technical", _passing("technical")),
        _gate(recorder, "audio", _passing("audio")),
        _gate(recorder, "content", _passing("content")),
    ]
    with qa_recording(recorder, run_pipeline):
        run_pipeline.finalize_shorts_qa("short_3", short_dir, video, "Banana HR", gates_list)
    assert len(recorder.gate_indexes()) == 3
    assert_single_final_write_after_last_gate(recorder)


def test_shorts_evidence_binds_every_result_to_the_output_bytes(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    recorder = QaRecorder()
    gates_list = [
        _gate(recorder, "technical", _passing("technical")),
        _gate(recorder, "content", _passing("content")),
    ]
    run_pipeline.finalize_shorts_qa("short_4", short_dir, video, "Banana HR", gates_list)
    report = QaReport.load(short_dir / "qa_report.json")
    digest = hashlib.sha256(video.read_bytes()).hexdigest()
    for result in report.results:
        assert result.evidence["video_path"] == str(video)
        assert result.evidence["sha256"] == digest


def test_shorts_changed_output_is_refused_at_admission(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    gates_list = [("technical", lambda ctx: _passing("technical"))]
    run_pipeline.finalize_shorts_qa("short_5", short_dir, video, "Banana HR", gates_list)
    assert require_admission(short_dir, video).blocks_publish is False
    video.write_bytes(b"edited after QA")
    with pytest.raises(PublishBlocked, match="changed since QA"):
        require_admission(short_dir, video)


def test_shorts_unreadable_output_blocks(tmp_path):
    short_dir = tmp_path / "final"
    short_dir.mkdir()
    missing = short_dir / "Missing.mp4"
    report = run_pipeline.finalize_shorts_qa(
        "short_6", short_dir, missing, "Banana HR", [("technical", lambda ctx: _passing("technical"))],
    )
    assert report.blocks_publish
    assert any(r.gate_id == "output" and r.status == Status.ERROR for r in report.results)
    with pytest.raises(PublishBlocked):
        require_admission(short_dir, missing)


def test_shorts_thumbnail_is_bound_by_evidence_and_refused_when_changed(tmp_path):
    from pipeline.qa.admission import require_deliverable
    short_dir, video = _shorts_video(tmp_path)
    thumb = short_dir / "thumb.jpg"
    thumb.write_bytes(b"\xff\xd8thumb")
    run_pipeline.finalize_shorts_qa(
        "short_7", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables={"thumbnail.jpg": thumb},
    )
    record = require_deliverable(short_dir, "thumbnail.jpg", thumb)
    assert record["sha256"] == hashlib.sha256(thumb.read_bytes()).hexdigest()
    thumb.write_bytes(b"\xff\xd8changed")
    with pytest.raises(PublishBlocked, match="changed since QA"):
        require_deliverable(short_dir, "thumbnail.jpg", thumb)


def test_shorts_missing_thumbnail_blocks_the_report(tmp_path):
    from pipeline.qa.admission import require_deliverable
    short_dir, video = _shorts_video(tmp_path)
    missing = short_dir / "missing.jpg"
    report = run_pipeline.finalize_shorts_qa(
        "short_8", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables={"thumbnail.jpg": missing},
    )
    assert report.blocks_publish
    with pytest.raises(PublishBlocked):
        require_deliverable(short_dir, "thumbnail.jpg", missing)


def test_shorts_stale_verdict_is_invalidated_or_blocked(tmp_path, monkeypatch):
    short_dir = tmp_path / "final"
    short_dir.mkdir()
    stale = short_dir / "qa_report.json"
    QaReport("old", "shorts", [_passing("content")], datetime.now(timezone.utc).isoformat()).write(stale)
    run_pipeline.invalidate_shorts_qa_report(short_dir)
    assert not stale.exists()

    QaReport("old", "shorts", [_passing("content")], datetime.now(timezone.utc).isoformat()).write(stale)
    real_unlink = Path.unlink

    def locked(self, *args, **kwargs):
        if self.name == "qa_report.json":
            raise PermissionError("locked by another process")
        return real_unlink(self, *args, **kwargs)

    with patch.object(Path, "unlink", locked):
        run_pipeline.invalidate_shorts_qa_report(short_dir)
    assert QaReport.load(stale).blocks_publish


def test_shorts_main_finalizes_exactly_once_and_never_writes_the_report_directly():
    tree = ast.parse((ROOT / "run_pipeline.py").read_text(encoding="utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    finalize_calls = [n for n in ast.walk(main) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "finalize_shorts_qa"]
    assert len(finalize_calls) == 1
    direct = [n for n in ast.walk(main) if isinstance(n, ast.Call) and getattr(n.func, "id", "") in {"finalize_qa_report", "atomic_write_json"}
              and any(isinstance(a, ast.Constant) and a.value == "qa_report.json" for a in ast.walk(n))]
    assert direct == []
    assert not any(isinstance(n, ast.Constant) and n.value == "qa_report.json" for n in ast.walk(main))


def test_clipnova_resume_does_not_reuse_a_qa_report_whose_cover_changed(tmp_path, monkeypatch):
    # M-3: a resumed run must re-check the three shipped files and rerun the gates.
    first, _, _ = _clipnova_run(tmp_path, monkeypatch, [PASS_MP4, PASS_MP4])
    assert first.status == "complete"
    first_report = QaReport.load(first.final_videos_dir / "qa_report.json")
    cover = Path(first_report.results[0].evidence["deliverables"]["cover.jpg"]["path"])
    cover.write_bytes(b"\xff\xd8edited after QA")

    resumed, recorder, _ = _clipnova_run(
        tmp_path, monkeypatch, [PASS_MP4, PASS_MP4], resume_run_id=first.run_id,
    )
    assert recorder.gate_indexes(), "resume reused the prior QA verdict without running any gate"
    report = QaReport.load(resumed.final_videos_dir / "qa_report.json")
    for item in report.results:
        record = item.evidence["deliverables"]["cover.jpg"]
        assert record["sha256"] == hashlib.sha256(Path(record["path"]).read_bytes()).hexdigest()


# --- Shorts: every shipped file is bound, and admission re-checks them ------

def _shorts_shipped(short_dir):
    """The files main() ships with a Shorts video: thumbnail, metadata.txt and post_metadata.json."""
    shipped = {
        "metadata.txt": short_dir / "metadata.txt",
        "post_metadata.json": short_dir / "post_metadata.json",
    }
    shipped["metadata.txt"].write_text("TITLE\nBanana HR\n", encoding="utf-8")
    shipped["post_metadata.json"].write_text('{"title": "Banana HR"}', encoding="utf-8")
    thumb = short_dir / "Short_thumbnail.jpg"
    thumb.write_bytes(b"\xff\xd8thumb")
    shipped["thumbnail.jpg"] = thumb
    return shipped


def test_shorts_metadata_files_are_bound_by_the_verdict(tmp_path):
    from pipeline.qa.admission import deliverable_record
    short_dir, video = _shorts_video(tmp_path)
    shipped = _shorts_shipped(short_dir)
    run_pipeline.finalize_shorts_qa(
        "short_11", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables=shipped,
    )
    for name, path in shipped.items():
        record = deliverable_record(short_dir, name)
        assert record is not None, name
        assert record["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert record["size"] == path.stat().st_size


def test_shorts_thumbnail_that_is_not_a_jpeg_blocks_the_report(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    thumb = short_dir / "thumb.jpg"
    thumb.write_bytes(b"not a jpeg")
    report = run_pipeline.finalize_shorts_qa(
        "short_12", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables={"thumbnail.jpg": thumb},
    )
    assert report.blocks_publish
    assert any(r.status == Status.ERROR and "not a JPEG" in r.message for r in report.results)


@pytest.mark.parametrize("name", ["thumbnail.jpg", "metadata.txt", "post_metadata.json"])
def test_shorts_queue_admission_refuses_a_shipped_file_changed_after_qa(tmp_path, name):
    short_dir, video = _shorts_video(tmp_path)
    shipped = _shorts_shipped(short_dir)
    run_pipeline.finalize_shorts_qa(
        "short_13", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables=shipped,
    )
    run_pipeline.admit_short_for_queue(short_dir, video, shipped)
    shipped[name].write_bytes(b"\xff\xd8changed" if name == "thumbnail.jpg" else b"changed after QA")
    with pytest.raises(PublishBlocked):
        run_pipeline.admit_short_for_queue(short_dir, video, shipped)


def test_shorts_queue_admission_refuses_a_shipped_file_with_no_evidence(tmp_path):
    short_dir, video = _shorts_video(tmp_path)
    shipped = _shorts_shipped(short_dir)
    run_pipeline.finalize_shorts_qa(
        "short_14", short_dir, video, "Banana HR",
        [("technical", lambda ctx: _passing("technical"))], deliverables={"thumbnail.jpg": shipped["thumbnail.jpg"]},
    )
    with pytest.raises(PublishBlocked, match="No QA evidence for metadata.txt"):
        run_pipeline.admit_short_for_queue(short_dir, video, shipped)


def test_shorts_main_passes_every_shipped_file_to_qa_and_to_queue_admission():
    # I-2: main() is not executed by tests, so its wiring is checked on the source tree.
    tree = ast.parse((ROOT / "run_pipeline.py").read_text(encoding="utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    calls = [n for n in ast.walk(main) if isinstance(n, ast.Call)]

    def named(name):
        return [c for c in calls if getattr(c.func, "id", "") == name]

    finalize = named("finalize_shorts_qa")
    assert len(finalize) == 1
    deliverables = {kw.arg: kw.value for kw in finalize[0].keywords}.get("deliverables")
    assert isinstance(deliverables, ast.Name) and deliverables.id == "shipped_files"

    admit = named("admit_short_for_queue")
    assert len(admit) == 1
    assert isinstance(admit[0].args[2], ast.Name) and admit[0].args[2].id == "shipped_files"
    queue_calls = named("QueueManager")
    assert queue_calls and all(admit[0].lineno < call.lineno for call in queue_calls)

    keys = set()
    for node in ast.walk(main):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "shipped_files" and isinstance(node.value, ast.Dict):
                    keys |= {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
                if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                        and target.value.id == "shipped_files" and isinstance(target.slice, ast.Constant)):
                    keys.add(target.slice.value)
    assert {"thumbnail.jpg", "metadata.txt", "post_metadata.json"} <= keys
