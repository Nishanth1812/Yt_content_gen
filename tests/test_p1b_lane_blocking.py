"""P1b lane blocking: Sideplot QA verdicts, build outcome, queue admission, Shorts content QA.

The Sideplot cases drive ``run_sideplot`` with the render stages mocked (the
same harness the analytics tests use) and vary only the production-QA verdict
and the build outcome.
"""

import ast
import json
import os
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

import pipeline.sideplot_runner as sideplot_runner
from pipeline.artifacts import file_hash, slugify
from pipeline.qa import production_qa as pq
from pipeline.qa.admission import require_admission
from pipeline.qa.gates import GateContext, GateResult, PublishBlocked, QaReport, Status, run_gates
from pipeline.sideplot_runner import _invalidate_qa_report, _shared_qa_gate, run_sideplot
from pipeline.sideplot_upload import publish_upload

ROOT = Path(__file__).resolve().parent.parent
PROBE = {
    "width": 1080, "height": 1920, "fps": 30.0, "video_duration_seconds": 16.0,
    "video_frames": 480, "video_codec": "h264", "audio_codec": "aac",
    "audio_present": True, "duration_seconds": 16.0,
}
OBJECTIVE = ["video.resolution", "audio.loudness", "video.black_frames", "sync.stream_start"]
EDITORIAL = "captions.hook_readable"


def _failure(name, severity="error"):
    """Same shape as ``GateResult.to_dict()`` for a measured failing gate."""
    return {
        "name": name, "passed": False, "measured": "measured-bad", "expected": "measured-good",
        "detail": "defect", "severity": severity, "status": "fail",
    }


def _crash(name):
    """A gate whose checker raised: produced by the real ``_gate`` wrapper."""
    def boom(_inputs):
        raise RuntimeError("probe exploded")

    return pq._gate(name)(boom)(None).to_dict()


def _production(failures=(), warnings=(), error=None):
    if error is not None:
        return {"error": error}
    return {"passed": not failures, "failures": list(failures), "warnings": list(warnings), "gates": []}


def _run(tmp_path, production_qa, *, strict=False, shared_gate=None, package_overrides=None,
         prune_error=None, acquire_error=None, resume_run_id=None, quality_error=None, visual_error=None, audio_error=None):
    """Drive run_sideplot with the render mocked; return the work dir or raise."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    package_file = tmp_path / "package.json"
    scene_seconds = (8.0, 8.0)
    package = {
        "schema_version": 1, "content_id": "p1b_lane", "series": "internet_sideplot",
        "topic": "A strange signal", "platforms": ["youtube_shorts"],
        "target_duration": sum(scene_seconds), "format": {"resolution": "1080x1920", "fps": 30},
        "assets": [],
        "scenes": [
            {"id": f"s{i}", "narration": "A door opened.", "visual_asset_id": "v", "duration_hint": s}
            for i, s in enumerate(scene_seconds)
        ],
        "captions": {"timing": "narration"},
        "metadata": {"youtube_description": "A story.", "instagram_caption": "A story."},
        "intent": {"fiction": True},
        "hook": {"overlay_text": "THE DOOR"},
        **(package_overrides or {}),
    }
    package_file.write_text(json.dumps(package), encoding="utf-8")
    package["_package_path"] = str(package_file)
    qa_payload = {
        "summary": {"status": "PASS", "production_qa_status": "passed", "caption_timing": "narration"},
        "errors": [], "warnings": [], "media": PROBE, "production_qa": production_qa,
    }

    def fake_run(command, *args, **kwargs):
        # The final encode is the only ffmpeg call whose last argument is master.mp4.
        if command and str(command[-1]).endswith("master.mp4"):
            Path(command[-1]).write_bytes(b"rendered-master-bytes")

    def fake_cover(package_, visuals, duration, work, **kwargs):
        (Path(work) / "cover.jpg").write_bytes(b"\xff\xd8cover-bytes")
        return {"source": "visual.mp4", "frame_time": 0.5, "text": ""}

    with ExitStack() as stack:
        stack.enter_context(patch("pipeline.sideplot_runner.load_package", return_value=package))
        stack.enter_context(patch("pipeline.sideplot_runner.shutil.which", return_value="/usr/bin/tool"))
        stack.enter_context(patch("pipeline.sideplot_runner.sideplot_tts_provider", return_value=""))
        stack.enter_context(patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=False))
        stack.enter_context(patch.dict(os.environ, {"SIDEPLOT_STRICT_QA": "1" if strict else ""}, clear=False))
        if acquire_error is not None:
            stack.enter_context(patch("pipeline.sideplot_runner.acquire_assets", side_effect=acquire_error))
        else:
            stack.enter_context(patch("pipeline.sideplot_runner.acquire_assets", return_value=({}, [])))
        def fake_narration(package, destination, *, force):
            destination.mkdir(parents=True, exist_ok=True)
            paths = []
            for i, seconds in enumerate(scene_seconds):
                path = destination / f"voice_{i}.wav"
                path.write_bytes(b"voice audio")
                paths.append((path, seconds))
            return paths, 1
        stack.enter_context(patch("pipeline.sideplot_runner._generate_narration", side_effect=fake_narration))
        def fake_visuals(package, scenes, assets, scratch, duration):
            if visual_error:
                raise visual_error
            path = scratch / "visual.mp4"
            path.write_bytes(b"visual bytes")
            return path
        def fake_mix(package, scenes, assets, duration, output, narration):
            if audio_error:
                raise audio_error
            output.write_bytes(b"mix bytes")
            narration.write_bytes(b"narration bytes")
        stack.enter_context(patch("pipeline.sideplot_runner._render_visuals", side_effect=fake_visuals))
        stack.enter_context(patch("pipeline.sideplot_runner._mix_audio", side_effect=fake_mix))
        stack.enter_context(patch(
            "pipeline.sideplot_runner._caption_events",
            return_value=([("A door opened.", 0.0, 2.0)], "narration"),
        ))
        stack.enter_context(patch("pipeline.sideplot_runner._write_ass", return_value=None))
        stack.enter_context(patch("pipeline.sideplot_runner._run", side_effect=fake_run))
        stack.enter_context(patch("pipeline.sideplot_runner._cover_frame", side_effect=fake_cover))
        stack.enter_context(patch("pipeline.sideplot_runner._write_cut_review", return_value=None))
        stack.enter_context(patch("pipeline.sideplot_runner.probe_media", return_value=PROBE))
        if quality_error is not None:
            stack.enter_context(patch("pipeline.sideplot_runner._quality_report", side_effect=quality_error))
        else:
            stack.enter_context(patch("pipeline.sideplot_runner._quality_report", return_value=([], qa_payload)))
        if prune_error is not None:
            stack.enter_context(patch("pipeline.sideplot_runner._prune_outputs", side_effect=prune_error))
        if shared_gate is not None:
            stack.enter_context(patch("pipeline.sideplot_runner._shared_qa_gate", side_effect=shared_gate))

        def fake_content(ctx):
            path = Path(ctx.video_path)
            return GateResult(
                "content", Status.PASS, "content checks passed",
                {"video_path": str(path), "sha256": file_hash(path), "checks": []}, True,
            )

        stack.enter_context(patch("pipeline.content_qa.content_gate", side_effect=fake_content))
        return run_sideplot(
            package_file, output_root=tmp_path / "out", resume_run_id=resume_run_id,
        )


def _work(tmp_path):
    # out/cache/{assets,voice}/<id> are shared caches, not run work dirs
    return next(p for p in (tmp_path / "out").glob("*/*") if p.parent.name != "cache")


def _status(work: Path) -> str:
    return json.loads((work / "build_report.json").read_text(encoding="utf-8"))["status"]


def _report(work: Path) -> QaReport:
    return QaReport.load(work / "qa_report.json")


def _production_result(work: Path):
    """The shared production verdict; the render verdict now comes first, ahead of it."""
    return next(result for result in _report(work).results if result.gate_id == "production")


def _no_ready_verdict(work: Path) -> bool:
    """A stale READY verdict is gone: the report was removed or now blocks."""
    if not (work / "qa_report.json").exists():
        return True
    return _report(work).blocks_publish


def _master_video(tmp_path: Path) -> Path:
    video = tmp_path / "master.mp4"
    video.write_bytes(b"video")
    return video


# --- shared objective verdict (unit) -----------------------------------------

@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("name", OBJECTIVE)
def test_objective_error_gate_is_a_hard_fail_in_both_modes(tmp_path, name, strict):
    result = _shared_qa_gate(_production([_failure(name)]), _master_video(tmp_path), strict=strict)
    assert result.status == Status.FAIL
    assert result.evidence["hard"] is True and result.blocks_publish is True
    assert name in result.evidence["failed_gates"]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("name", ["video.fps", EDITORIAL])
def test_checker_crash_is_a_hard_error_even_for_editorial_gates(tmp_path, name, strict):
    result = _shared_qa_gate(_production([_crash(name)]), _master_video(tmp_path), strict=strict)
    assert result.status == Status.ERROR
    assert result.blocks_publish is True and result.evidence["hard"] is True


def test_checker_error_key_is_an_error(tmp_path):
    result = _shared_qa_gate(_production(error="production QA failed to run: boom"), _master_video(tmp_path))
    assert result.status == Status.ERROR and result.blocks_publish


def test_editorial_only_failure_keeps_old_behaviour_unless_strict(tmp_path):
    video = _master_video(tmp_path)
    lenient = _shared_qa_gate(_production([_failure(EDITORIAL)]), video, strict=False)
    assert lenient.status == Status.WARN and lenient.blocks_publish is False
    strict = _shared_qa_gate(_production([_failure(EDITORIAL)]), video, strict=True)
    assert strict.status == Status.FAIL and strict.evidence["hard"] is True


def test_clean_render_passes_and_unmeasured_warnings_do_not_block(tmp_path):
    video = _master_video(tmp_path)
    clean = _shared_qa_gate(_production(), video)
    assert clean.status == Status.PASS and clean.blocks_publish is False
    unmeasured = _shared_qa_gate(_production(warnings=[_failure("audio.voice_drift", "warning")]), video)
    assert unmeasured.status == Status.PASS and unmeasured.blocks_publish is False


def test_checker_exception_is_captured_as_error_by_the_gate_runner(tmp_path):
    video = _master_video(tmp_path)

    def explode(ctx):
        raise RuntimeError("checker exploded")

    report = run_gates([("production", explode)], GateContext("r", "sideplot", tmp_path, video, {}))
    assert report.results[0].status == Status.ERROR
    assert report.blocks_publish


# --- Sideplot run verdicts ----------------------------------------------------

@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("name", OBJECTIVE)
def test_objective_failure_blocks_ready_and_admission(tmp_path, name, strict):
    with pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "run", _production([_failure(name)]), strict=strict)
    work = _work(tmp_path / "run")
    assert _status(work) == "FAILED_QA"
    assert _report(work).blocks_publish
    with pytest.raises(PublishBlocked):
        require_admission(work, work / "master.mp4")


@pytest.mark.parametrize("strict", [False, True])
def test_checker_crash_blocks_ready_and_admission(tmp_path, strict):
    with pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "run", _production([_crash("video.fps")]), strict=strict)
    work = _work(tmp_path / "run")
    assert _status(work) == "FAILED_QA"
    assert _production_result(work).status == Status.ERROR
    with pytest.raises(PublishBlocked):
        require_admission(work, work / "master.mp4")


def test_checker_error_prevents_ready_for_review(tmp_path):
    with pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "error", _production(error="production QA failed to run: boom"))
    work = _work(tmp_path / "error")
    assert _status(work) == "FAILED_QA"
    assert _production_result(work).status == Status.ERROR


def test_checker_exception_prevents_ready_for_review(tmp_path):
    with pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "raise", _production(), shared_gate=RuntimeError("checker exploded"))
    work = _work(tmp_path / "raise")
    assert _status(work) == "FAILED_QA"
    assert _production_result(work).status == Status.ERROR


def test_clean_render_is_ready_and_admissible(tmp_path):
    work = _run(tmp_path / "clean", _production())
    assert _status(work) == "READY_FOR_REVIEW"
    present = {result.gate_id for result in _report(work).results}
    assert {"content", "claims"} <= present
    assert present & {"story_timing", "first_two_seconds"}
    assert require_admission(work, work / "master.mp4").run_id


def test_editorial_only_failure_keeps_old_behaviour_ready_and_uploadable(tmp_path):
    work = _run(tmp_path / "editorial", _production([_failure(EDITORIAL)]), strict=False)
    assert _status(work) == "READY_FOR_REVIEW"
    assert _report(work).blocks_publish is False
    upload = publish_upload(work, tmp_path / "Videos")
    assert upload.is_dir()


def test_editorial_failure_under_strict_blocks_ready(tmp_path):
    with pytest.raises(RuntimeError, match="QA failed"):
        _run(tmp_path / "strict", _production([_failure(EDITORIAL)]), strict=True)
    assert _status(_work(tmp_path / "strict")) == "FAILED_QA"


# --- build outcome and stale reports -----------------------------------------

def test_test_only_render_is_reviewable_but_never_uploaded(tmp_path):
    work = _run(tmp_path / "test_only", _production(), package_overrides={"test_only": True})
    assert _status(work) == "TEST_ONLY_RENDER"
    videos = tmp_path / "Videos"
    with pytest.raises(PublishBlocked, match="build status"):
        publish_upload(work, videos)
    assert not videos.exists()


def test_failure_after_qa_is_failed_stage_and_never_admissible(tmp_path):
    with pytest.raises(RuntimeError, match="disk full"):
        _run(tmp_path / "late", _production(), prune_error=RuntimeError("disk full"))
    work = _work(tmp_path / "late")
    assert _status(work) == "FAILED_STAGE"
    assert _no_ready_verdict(work), "a READY QA report must not survive a post-QA failure"
    with pytest.raises(PublishBlocked):
        require_admission(work, work / "master.mp4")
    videos = tmp_path / "Videos"
    with pytest.raises(PublishBlocked):
        publish_upload(work, videos)
    assert not videos.exists()


def test_resume_cannot_admit_a_stale_ready_report(tmp_path):
    base = tmp_path / "resume"
    ready = _run(base, _production())
    manifest = json.loads((ready / "manifest.json").read_text(encoding="utf-8"))
    manifest["status"] = "FAILED_STAGE"
    (ready / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (ready / "build_report.json").write_text(json.dumps({"status": "FAILED_STAGE"}), encoding="utf-8")
    assert _report(ready).blocks_publish is False  # the stale READY report is still on disk

    (ready / ".checkpoints" / "assets" / "assets.json").write_text("corrupt")
    with pytest.raises(RuntimeError):
        _run(base, _production(), resume_run_id=ready.name, acquire_error=RuntimeError("download failed"))
    assert _no_ready_verdict(ready), "resume must invalidate the stale READY report"
    with pytest.raises(PublishBlocked):
        require_admission(ready, ready / "master.mp4")


def test_missing_build_report_refuses_upload_even_with_a_clean_qa_report(tmp_path):
    work = _run(tmp_path / "nobuild", _production())
    (work / "build_report.json").unlink()
    with pytest.raises(PublishBlocked):
        publish_upload(work, tmp_path / "Videos")


def test_invalidation_falls_back_to_a_blocking_report_when_unlink_fails(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    QaReport("old", "sideplot", [GateResult("production", Status.PASS, "ok", {}, False)], "now").write(work / "qa_report.json")
    with patch.object(Path, "unlink", side_effect=PermissionError("locked")):
        _invalidate_qa_report(work)
    report = _report(work)
    assert report.blocks_publish
    assert [(r.gate_id, r.status) for r in report.results] == [("qa_invalidated", Status.ERROR)]


def test_invalidation_removes_a_stale_report(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "qa_report.json").write_text("{}", encoding="utf-8")
    _invalidate_qa_report(work)
    assert not (work / "qa_report.json").exists()
    _invalidate_qa_report(work)  # nothing to invalidate is not an error


# --- queue admission on the Sideplot upload boundary -------------------------

def test_publish_admission_refuses_missing_unreadable_and_changed_reports(tmp_path):
    work = _run(tmp_path / "admit", _production())
    videos = tmp_path / "Videos"
    report_path = work / "qa_report.json"
    saved = report_path.read_bytes()

    report_path.unlink()
    with pytest.raises(PublishBlocked):
        publish_upload(work, videos)

    report_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(PublishBlocked):
        publish_upload(work, videos)

    report_path.write_bytes(saved)
    (work / "master.mp4").write_bytes(b"edited-after-qa")
    with pytest.raises(PublishBlocked):
        publish_upload(work, videos)
    assert not videos.exists()


def test_publish_admission_passes_the_qa_verified_artifact(tmp_path):
    work = _run(tmp_path / "ok", _production())
    upload = publish_upload(work, tmp_path / "Videos")
    assert sorted(p.name for p in upload.iterdir()) == ["cover.jpg", "master.mp4", "metadata.txt"]


def test_refused_admission_creates_no_export_folder(tmp_path):
    work = _run(tmp_path / "spy", _production())
    videos = tmp_path / "Videos"
    with patch("pipeline.qa.admission.require_admission", side_effect=PublishBlocked("refused")):
        with pytest.raises(PublishBlocked):
            publish_upload(work, videos)
    assert not videos.exists(), "admission must run before any Video_N folder is reserved"


def test_publish_upload_consults_require_admission_with_the_run_artifact(tmp_path):
    work = _run(tmp_path / "spy2", _production())
    calls = []
    import pipeline.qa.admission as admission

    original = admission.require_admission

    def spy(run_dir, video_path):
        calls.append((Path(run_dir), Path(video_path)))
        return original(run_dir, video_path)

    with patch.object(admission, "require_admission", side_effect=spy):
        publish_upload(work, tmp_path / "Videos")
    assert calls == [(work, work / "master.mp4")]


# --- Shorts (run_pipeline) wiring ---------------------------------------------

def _main_source_tree():
    tree = ast.parse((ROOT / "run_pipeline.py").read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")


def _finalize_source_tree():
    tree = ast.parse((ROOT / "run_pipeline.py").read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "finalize_shorts_qa")


def test_run_pipeline_admission_is_called_only_inside_the_queue_branch():
    main = _main_source_tree()
    text = (ROOT / "run_pipeline.py").read_text(encoding="utf-8")
    guards = [
        node for node in ast.walk(main)
        if isinstance(node, ast.If) and any(
            isinstance(call, ast.Call) and getattr(call.func, "id", "") == "admit_short_for_queue"
            for call in ast.walk(node)
        )
    ]
    assert len(guards) == 1
    guard_test = ast.get_source_segment(text, guards[0].test)
    assert "enable_queue" in guard_test and "qa_passed" in guard_test


def test_run_pipeline_content_qa_is_a_gate_not_a_fail_open_try():
    text = (ROOT / "run_pipeline.py").read_text(encoding="utf-8")
    assert "WARNING — checker error" not in text
    # The gates and the single verdict write live in finalize_shorts_qa; main supplies content_gate.
    names = {n.id for n in ast.walk(_main_source_tree()) if isinstance(n, ast.Name)}
    names |= {n.id for n in ast.walk(_finalize_source_tree()) if isinstance(n, ast.Name)}
    assert {"run_gates", "content_gate", "finalize_qa_report"} <= names


def test_content_checker_exception_blocks_admission_and_is_not_a_pass(tmp_path):
    from pipeline.content_qa import content_gate

    video = tmp_path / "final.mp4"
    video.write_bytes(b"short-video")
    with patch("pipeline.content_qa.check_final_video", side_effect=RuntimeError("checker boom")):
        report = run_gates(
            [("content", content_gate)],
            GateContext("short_1", "shorts", tmp_path, video, {"archetype_name": "Banana HR"}),
        )
    assert report.results[0].status == Status.ERROR
    assert report.blocks_publish


def test_content_blocking_fail_keeps_wrong_fruit_check_and_blocks(tmp_path):
    from pipeline.content_qa import content_gate

    video = tmp_path / "final.mp4"
    video.write_bytes(b"short-video")
    checks = {"passed": False, "checks": [{"name": "text_fruit_match", "passed": False, "detail": "wrong fruit"}]}
    with patch("pipeline.content_qa.check_final_video", return_value=checks), \
            patch("pipeline.content_qa._freeze_intervals", return_value=[]):
        report = run_gates(
            [("content", content_gate)],
            GateContext("short_2", "shorts", tmp_path, video, {"archetype_name": "Banana HR"}),
        )
    result = report.results[0]
    assert result.status == Status.FAIL and result.blocks_publish
    assert any(c["name"] == "text_fruit_match" and not c["passed"] for c in result.evidence["checks"])


def test_cli_reports_a_qa_refused_upload_clearly_and_exits_nonzero(tmp_path, capsys):
    from types import SimpleNamespace

    from pipeline import sideplot as cli

    package = tmp_path / "package.json"
    package.write_text("{}", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    master = work / "master.mp4"
    master.write_bytes(b"video")
    digest = file_hash(master)
    evidence = {"video_path": str(master), "sha256": digest}
    QaReport(
        "cli", "sideplot",
        [
            GateResult("production", Status.PASS, "ok", evidence, False),
            GateResult("content", Status.PASS, "ok", evidence, False),
            GateResult("claims", Status.PASS, "ok", {}, False),
            GateResult("story_timing", Status.PASS, "ok", {}, False),
        ],
        "now",
    ).write(work / "qa_report.json")
    with patch.object(cli, "refresh_planning_report", return_value={"withCurves": 6, "requested": 8}), \
            patch.object(cli, "planning_cues", return_value=SimpleNamespace(guidance="none")), \
            patch.object(cli, "run_sideplot", return_value=work), \
            patch.object(cli, "publish_upload", side_effect=PublishBlocked("build status 'TEST_ONLY_RENDER'")):
        code = cli.main(["--package", str(package), "--publish"])
    captured = capsys.readouterr()
    assert code != 0
    assert "Upload blocked by QA: build status 'TEST_ONLY_RENDER'" in captured.err
    assert "render failed" not in captured.err


# --- start-of-run / resume invalidation guards --------------------------------

def _stale_ready_work(base: Path) -> Path:
    """A run whose QA verdict and build report both read READY, then the manifest was left mid-flight."""
    ready = _run(base, _production())
    manifest = json.loads((ready / "manifest.json").read_text(encoding="utf-8"))
    manifest["status"] = "FAILED_STAGE"
    (ready / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (ready / "build_report.json").write_text(json.dumps({"status": "READY_FOR_REVIEW"}), encoding="utf-8")
    assert _report(ready).blocks_publish is False  # the stale READY verdict is on disk
    return ready


def _abort_resume_and_check(base: Path, ready: Path, tmp_path: Path) -> None:
    """Resume a stale run that dies before any QA verdict; nothing stale may remain admissible."""
    (ready / ".checkpoints" / "assets" / "assets.json").write_text("corrupt")
    with pytest.raises(KeyboardInterrupt):
        _run(base, _production(), resume_run_id=ready.name, acquire_error=KeyboardInterrupt())
    assert _no_ready_verdict(ready), "stale QA verdict survived a resume that never reached QA"
    build = ready / "build_report.json"
    assert not build.exists() or json.loads(build.read_text(encoding="utf-8")).get("status") != "READY_FOR_REVIEW", \
        "stale READY build report survived a resume that never reached QA"
    with pytest.raises(PublishBlocked):
        require_admission(ready, ready / "master.mp4")
    with pytest.raises(PublishBlocked):
        publish_upload(ready, tmp_path / "Videos")
    assert not (tmp_path / "Videos").exists()


def test_killed_resume_cannot_leave_a_stale_ready_verdict(tmp_path):
    ready = _stale_ready_work(tmp_path / "kill")
    _abort_resume_and_check(tmp_path / "kill", ready, tmp_path / "kill")


@pytest.mark.parametrize("mutant", ["qa_only", "build_only", "both"])
def test_guard_detects_removed_start_of_run_invalidation(tmp_path, monkeypatch, mutant):
    """Mutation check: turn each start-of-run invalidation call into a no-op; the guard above must fail."""
    base = tmp_path / mutant
    ready = _stale_ready_work(base)
    if mutant in {"qa_only", "both"}:
        monkeypatch.setattr(sideplot_runner, "_invalidate_qa_report", lambda work: None)
    if mutant in {"build_only", "both"}:
        monkeypatch.setattr(sideplot_runner, "_remove_stale_build_report", lambda work: None)
    with pytest.raises(AssertionError, match="survived"):
        _abort_resume_and_check(base, ready, tmp_path / mutant)


def test_unlink_failure_at_resume_start_leaves_a_blocking_verdict(tmp_path):
    base = tmp_path / "locked"
    ready = _stale_ready_work(base)
    real_unlink = Path.unlink

    def locked_unlink(self, *args, **kwargs):
        if self.name in {"qa_report.json", "build_report.json"}:
            raise PermissionError("locked by another process")
        return real_unlink(self, *args, **kwargs)

    with patch.object(Path, "unlink", locked_unlink):
        with pytest.raises(RuntimeError, match="stale build report"):
            _run(base, _production(), resume_run_id=ready.name)
    assert _report(ready).blocks_publish, "the stale READY verdict must be overwritten by a blocking one"
    with pytest.raises(PublishBlocked):
        require_admission(ready, ready / "master.mp4")


def test_stale_build_report_is_removed_even_when_qa_invalidation_fails(tmp_path):
    base = tmp_path / "both"
    ready = _stale_ready_work(base)
    real_unlink = Path.unlink

    def locked_qa_unlink(self, *args, **kwargs):
        if self.name == "qa_report.json":
            raise PermissionError("locked by another process")
        return real_unlink(self, *args, **kwargs)

    with patch.object(Path, "unlink", locked_qa_unlink), \
            patch("pipeline.qa.gates.QaReport.write", side_effect=OSError("disk gone")):
        with pytest.raises(RuntimeError, match="cannot invalidate stale QA report"):
            _run(base, _production(), resume_run_id=ready.name)
    assert not (ready / "build_report.json").exists(), "the stale READY build report must still be removed"
    with pytest.raises(PublishBlocked):
        publish_upload(ready, tmp_path / "Videos")


# --- the two objective gates behind the still-image fixture ------------------

def test_frozen_and_static_shot_errors_alone_block_ready(tmp_path):
    failures = [_failure("video.frozen_frames"), _failure("video.static_shot")]
    with pytest.raises(RuntimeError) as blocked:
        _run(tmp_path / "still", _production(failures))
    assert str(blocked.value) == "QA failed: objective production QA failed: video.frozen_frames, video.static_shot"
    work = _work(tmp_path / "still")
    assert _status(work) == "FAILED_QA"
    assert _production_result(work).evidence["failed_gates"] == ["video.frozen_frames", "video.static_shot"]
    with pytest.raises(PublishBlocked):
        require_admission(work, work / "master.mp4")
