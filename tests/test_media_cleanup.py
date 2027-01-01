"""Synthetic media cleanup: FFmpeg temp dirs and proven work-dir pruning."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.publish_queue import PublishQueue
from pipeline.render import RenderError, RenderOptions, Shot, ShotPlan, render_short


def _minimal_plan(asset: Path, duration: float = 1.0) -> ShotPlan:
    shot = Shot(asset_path=str(asset), start=0.0, end=duration)
    return ShotPlan(shots=(shot,), duration=duration, width=540, height=960, fps=30)


def _seed_job(
    db_path: Path,
    *,
    job_id: str,
    record_id: str,
    state: str,
    run_dir: Path,
    video_name: str = "master.mp4",
) -> None:
    video = run_dir / video_name
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"stub")
    payload = {
        "id": record_id,
        "job_id": job_id,
        "channel": "shorts",
        "video_path": str(video),
        "run_dir": str(run_dir),
        "video_sha256": "0" * 64,
        "title": "title",
        "publish_at_utc": "2026-01-01T00:00:00+00:00",
        "approval_hash": "digest",
    }
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,"
            "tags,publish_at_utc,approval_hash,state) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                "shorts",
                str(video),
                "0" * 64,
                "title",
                "",
                "[]",
                "2026-01-01T00:00:00+00:00",
                "",
                state,
            ),
        )
        db.execute(
            "INSERT INTO legacy_records(id,data) VALUES (?,?)",
            (record_id, json.dumps(payload)),
        )


class TestFfmpegRendererWorkdirs:
    @pytest.mark.ffmpeg
    def test_owned_temp_dir_removed_after_success(self, tmp_path):
        from tests.test_ffmpeg_renderer import write_png, write_wav

        asset = write_png(tmp_path / "a.png")
        audio = write_wav(tmp_path / "a.wav", 1.0)
        plan = _minimal_plan(asset)
        out = tmp_path / "out.mp4"
        temp_root = tempfile.gettempdir()
        before = {p for p in os.listdir(temp_root) if p.startswith("ffshort_render_")}

        render_short(
            plan,
            audio,
            out,
            options=RenderOptions(preset="ultrafast", crf=32, width=540, height=960),
        )
        after = {p for p in os.listdir(temp_root) if p.startswith("ffshort_render_")}
        assert before == after

    @pytest.mark.ffmpeg
    def test_caller_workdir_survives_failure_and_success(self, tmp_path, monkeypatch):
        from tests.test_ffmpeg_renderer import write_png, write_wav
        from pipeline.render import ffmpeg_renderer

        asset = write_png(tmp_path / "a.png")
        audio = write_wav(tmp_path / "a.wav", 1.0)
        plan = _minimal_plan(asset)
        caller = tmp_path / "caller_work"
        caller.mkdir()
        keeper = caller / "keeper.txt"
        keeper.write_text("stay", encoding="utf-8")
        calls = {"n": 0}

        real_run = ffmpeg_renderer._run

        def flaky_run(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RenderError("injected segment failure")
            return real_run(*args, **kwargs)

        monkeypatch.setattr(ffmpeg_renderer, "_run", flaky_run)

        with pytest.raises(RenderError):
            render_short(
                plan,
                audio,
                tmp_path / "fail.mp4",
                options=RenderOptions(
                    preset="ultrafast",
                    crf=32,
                    width=540,
                    height=960,
                    workdir=str(caller),
                ),
            )
        assert keeper.is_file()
        assert caller.is_dir()

        render_short(
            plan,
            audio,
            tmp_path / "ok.mp4",
            options=RenderOptions(
                preset="ultrafast",
                crf=32,
                width=540,
                height=960,
                workdir=str(caller),
            ),
        )
        assert keeper.is_file()


class TestProvenPruneDirs:
    def test_exact_run_dir_requires_terminal_job_and_age(self, tmp_path):
        from scripts.prune_work_dirs import find_prunable, proven_prunable_run_dirs

        db_path = tmp_path / "queue.sqlite3"
        PublishQueue(db_path)
        work = tmp_path / "work"
        run = work / "run_exact"
        _seed_job(
            db_path,
            job_id="job1",
            record_id="rec1",
            state="SCHEDULED",
            run_dir=run,
        )
        old = time.time() - 40 * 86400
        os.utime(run, (old, old))

        eligible = proven_prunable_run_dirs(db_path)
        assert run.resolve() in eligible
        assert find_prunable([work], eligible, 14) == [run.resolve()]

    def test_active_dependent_blocks_prune(self, tmp_path):
        from scripts.prune_work_dirs import proven_prunable_run_dirs

        db_path = tmp_path / "queue.sqlite3"
        PublishQueue(db_path)
        run = tmp_path / "work" / "shared_run"
        _seed_job(db_path, job_id="done", record_id="r1", state="SCHEDULED", run_dir=run)
        _seed_job(db_path, job_id="live", record_id="r2", state="QUEUED", run_dir=run)
        assert run.resolve() not in proven_prunable_run_dirs(db_path)

    def test_dry_run_and_apply_report_delete_failures(self, tmp_path, capsys):
        from scripts import prune_work_dirs as prune_mod

        db_path = tmp_path / "queue.sqlite3"
        PublishQueue(db_path)
        work = tmp_path / "work"
        run = work / "old_run"
        _seed_job(db_path, job_id="j", record_id="r", state="CANCELLED", run_dir=run)
        old = time.time() - 40 * 86400
        os.utime(run, (old, old))
        eligible = prune_mod.proven_prunable_run_dirs(db_path)

        with patch("backend.publish_state.default_publish_db", return_value=db_path):
            assert prune_mod.main(["--root", str(work)]) == 0
        assert "would delete" in capsys.readouterr().out
        assert run.is_dir()

        with patch("backend.publish_state.default_publish_db", return_value=db_path), patch.object(
            prune_mod.shutil, "rmtree", side_effect=OSError("denied")
        ):
            code = prune_mod.main(["--root", str(work), "--apply"])
        assert code == 1
        assert "ERROR failed to delete" in capsys.readouterr().err

    def test_legacy_name_mode_still_supported(self, tmp_path):
        from scripts.prune_work_dirs import find_prunable

        work = tmp_path / "work"
        (work / "run_published").mkdir(parents=True)
        old = time.time() - 40 * 86400
        os.utime(work / "run_published", (old, old))
        assert [p.name for p in find_prunable([work], {"run_published"}, 14)] == ["run_published"]