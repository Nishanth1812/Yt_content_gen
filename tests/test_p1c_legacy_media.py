"""P1c-6: legacy audio and deadline failures must be explicit, never silent."""
import os
import sys
import time
from types import SimpleNamespace

import moviepy.editor
import pytest

from core.subprocess_runner import SubprocessTimeout
from pipeline import advanced_visual_assembler as ava
from pipeline import visual_assembler


# ── M1: run_ffmpeg_with_progress honours its deadline ─────────────────────────

HOLD_STDOUT_OPEN = """
import os, pathlib, sys, time
pathlib.Path(os.environ["CHILD_PIDFILE"]).write_text(str(os.getpid()))
time.sleep(30)
"""

PROGRESS_THEN_EXIT = """
import sys
path = sys.argv[sys.argv.index("-progress") + 1]
with open(path, "w") as handle:
    handle.write("out_time_ms=5000000\\nprogress=continue\\n")
"""

EXIT_WITH_CODE = """
import sys
sys.exit(3)
"""


def _write_child(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return str(path)


def _process_is_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def test_progress_run_past_deadline_raises_and_reaps_child(tmp_path, monkeypatch):
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("CHILD_PIDFILE", str(pid_file))
    child = _write_child(tmp_path, "hold.py", HOLD_STDOUT_OPEN)
    cmd = [sys.executable, child, str(tmp_path / "out.mp4")]

    start = time.monotonic()
    with pytest.raises(SubprocessTimeout) as excinfo:
        ava.run_ffmpeg_with_progress(cmd, duration=10.0, label="test remux", timeout=3)
    elapsed = time.monotonic() - start

    assert excinfo.value.label == "test remux"
    assert elapsed < 20, "deadline must not wait for the child to close stdout"
    child_pid = int(pid_file.read_text())
    assert not _process_is_alive(child_pid), "child must be killed and reaped after deadline"


def test_progress_run_reports_percent_and_returns_zero_on_success(tmp_path, capsys):
    child = _write_child(tmp_path, "progress.py", PROGRESS_THEN_EXIT)
    cmd = [sys.executable, child, str(tmp_path / "out.mp4")]

    code = ava.run_ffmpeg_with_progress(cmd, duration=10.0, label="remux", timeout=30)

    assert code == 0
    output = capsys.readouterr().out
    assert "remux: 50%" in output
    assert "remux: 100%" in output


def test_progress_run_nonzero_exit_is_returned_not_raised(tmp_path):
    child = _write_child(tmp_path, "exit3.py", EXIT_WITH_CODE)
    cmd = [sys.executable, child, str(tmp_path / "out.mp4")]

    assert ava.run_ffmpeg_with_progress(cmd, duration=10.0, label="remux", timeout=30) == 3


# ── M2: visual_assembler fails loudly when requested narration audio breaks ──

class _StubVideoClip:
    duration = 10.0
    size = (1080, 1920)

    def __init__(self, *args, **kwargs):
        pass


def _visual_inputs(tmp_path):
    visual = tmp_path / "visual.mp4"
    visual.write_bytes(b"stub")
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"stub")
    return visual, audio


def _call_assemble_video(tmp_path, visual, audio_path):
    return visual_assembler.assemble_video(
        SimpleNamespace(duration_seconds=10.0),
        str(visual),
        str(tmp_path / "out.mp4"),
        audio_path=str(audio_path) if audio_path is not None else None,
        target_resolution=(1080, 1920),
        target_fps=30,
    )


def test_visual_assembler_requested_audio_load_failure_raises(tmp_path, monkeypatch):
    visual, audio = _visual_inputs(tmp_path)
    monkeypatch.setattr(moviepy.editor, "VideoFileClip", _StubVideoClip)

    def broken_audio(path):
        raise OSError("corrupt narration")

    monkeypatch.setattr(moviepy.editor, "AudioFileClip", broken_audio)
    with pytest.raises(RuntimeError, match="narration audio could not be loaded"):
        _call_assemble_video(tmp_path, visual, audio)
    assert not (tmp_path / "out.mp4").exists()


def test_visual_assembler_requested_audio_missing_file_raises(tmp_path, monkeypatch):
    visual, _ = _visual_inputs(tmp_path)
    monkeypatch.setattr(moviepy.editor, "VideoFileClip", _StubVideoClip)
    with pytest.raises(FileNotFoundError, match="narration audio not found"):
        _call_assemble_video(tmp_path, visual, tmp_path / "absent.mp3")


# ── M3: advanced_visual_assembler fails loudly when requested narration audio breaks ──

def _advanced_inputs(tmp_path):
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"stub")
    return audio


def test_advanced_assembler_requested_audio_load_failure_raises(tmp_path, monkeypatch):
    audio = _advanced_inputs(tmp_path)

    def broken_audio(path):
        raise OSError("corrupt narration")

    monkeypatch.setattr(moviepy.editor, "AudioFileClip", broken_audio)
    with pytest.raises(RuntimeError, match="narration audio could not be loaded"):
        ava.assemble_advanced_video(
            SimpleNamespace(duration_seconds=10.0), [], str(tmp_path / "out.mp4"), audio_path=str(audio)
        )
    assert not (tmp_path / "out.mp4").exists()


def test_advanced_assembler_requested_audio_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="narration audio not found"):
        ava.assemble_advanced_video(
            SimpleNamespace(duration_seconds=10.0), [], str(tmp_path / "out.mp4"),
            audio_path=str(tmp_path / "absent.mp3"),
        )


class _FakeFinal:
    def __init__(self, set_audio_error=None):
        self.set_audio_error = set_audio_error
        self.calls = []

    def set_audio(self, clip):
        self.calls.append(("set_audio", clip))
        if self.set_audio_error is not None:
            raise self.set_audio_error
        return "audio-attached"

    def without_audio(self):
        self.calls.append(("without_audio",))
        return "muted"


def test_attach_requested_audio_failure_raises_not_silent():
    final = _FakeFinal(set_audio_error=ValueError("codec mismatch"))
    with pytest.raises(RuntimeError, match="narration audio could not be attached"):
        ava.attach_requested_audio(final, object())
    assert [c[0] for c in final.calls] == ["set_audio"]


def test_attach_requested_audio_success_attaches():
    final = _FakeFinal()
    clip = object()
    assert ava.attach_requested_audio(final, clip) == "audio-attached"
    assert final.calls == [("set_audio", clip)]


def test_attach_without_requested_audio_stays_muted():
    final = _FakeFinal()
    assert ava.attach_requested_audio(final, None) == "muted"
    assert final.calls == [("without_audio",)]


class _TrackedClip:
    duration = 10.0
    size = (1080, 1920)
    instances: list["_TrackedClip"] = []

    def __init__(self, *args, **kwargs):
        self.closed = False
        self.instances.append(self)

    def subclip(self, *args, **kwargs):
        return self

    def resize(self, *args, **kwargs):
        return self

    def crop(self, **kwargs):
        return self

    def fl_image(self, *args, **kwargs):
        return self

    def fl(self, *args, **kwargs):
        return self

    def fx(self, *args, **kwargs):
        return self

    def close(self):
        self.closed = True


class _StubAudioClip:
    duration = 10.0

    def close(self):
        pass


def test_visual_assembler_closes_clips_when_encode_fails(tmp_path, monkeypatch):
    _TrackedClip.instances.clear()
    visual, audio = _visual_inputs(tmp_path)
    monkeypatch.setattr(moviepy.editor, "VideoFileClip", _TrackedClip)
    monkeypatch.setattr(moviepy.editor, "AudioFileClip", lambda *a, **k: _StubAudioClip())
    monkeypatch.setattr(
        "pipeline.advanced_visual_assembler.attach_requested_audio",
        lambda final, clip: final,
    )
    monkeypatch.setattr(
        "pipeline.advanced_visual_assembler.build_kinetic_subtitle_clips",
        lambda *a, **k: [],
    )

    class _BrokenFinal:
        def write_videofile(self, *args, **kwargs):
            raise RuntimeError("encode failed")

    monkeypatch.setattr(moviepy.editor, "CompositeVideoClip", lambda *a, **k: _BrokenFinal())

    with pytest.raises(RuntimeError, match="encode failed"):
        _call_assemble_video(tmp_path, visual, audio)
    assert _TrackedClip.instances and all(c.closed for c in _TrackedClip.instances)


def test_close_moviepy_clips_swallows_close_errors():
    class Broken:
        def close(self):
            raise OSError("already closed")

    ava.close_moviepy_clips(Broken(), None)

