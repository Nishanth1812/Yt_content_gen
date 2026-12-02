"""Tests for the shared stage executor that wraps lane work in the durable run state."""

import json

import pytest

from core.events import EVENTS_FILENAME
from pipeline.run_state import MANIFEST_FILENAME, RunState
from pipeline.stage_executor import execute_stage

INPUTS = {"topic": "missing frame", "seed": 7}


def _persisted_stage(run_dir, name):
    data = json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    return data["stages"][name]


def test_executor_persists_before_work_and_fails(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    observed = {}

    def work():
        observed.update(_persisted_stage(tmp_path, "render"))
        raise RuntimeError("render exploded")

    with pytest.raises(RuntimeError, match="render exploded"):
        execute_stage(state, "render", work)

    assert observed["state"] == "running"  # work saw the attempt already on disk
    persisted = _persisted_stage(tmp_path, "render")
    assert persisted["state"] == "failed"
    assert "render exploded" in persisted["error"]
    assert persisted["attempt"] == 1


def test_executor_success_completes_with_artifacts(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "master.mp4"

    def work():
        artifact.write_bytes(b"video-bytes")
        return [artifact]

    returned = execute_stage(state, "render", work)

    assert list(returned) == [artifact]
    persisted = _persisted_stage(tmp_path, "render")
    assert persisted["state"] == "complete"
    assert [entry["path"] for entry in persisted["artifacts"]] == ["master.mp4"]


def test_executor_resumes_intact_stage_without_running_work(tmp_path):
    first = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "script.json"

    def produce():
        artifact.write_bytes(b"{}")
        return [artifact]

    execute_stage(first, "script", produce)

    resumed = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    calls = []

    def work():
        calls.append("ran")
        return []

    returned = execute_stage(resumed, "script", work)

    assert calls == []
    assert [p.resolve() for p in returned] == [artifact.resolve()]


def test_keyboard_interrupt_records_failed_and_reraises(tmp_path):
    # Decision: an interrupt is recorded as "failed" (never "complete"); a restart reruns it.
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    def work():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute_stage(state, "render", work)

    assert _persisted_stage(tmp_path, "render")["state"] == "failed"
    resumed = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert resumed.can_resume_stage("render") is False


def test_resumed_stage_emits_stage_resumed_event(tmp_path):
    first = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "script.json"

    def produce():
        artifact.write_bytes(b"{}")
        return [artifact]

    execute_stage(first, "script", produce)
    resumed = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    execute_stage(resumed, "script", lambda: [])

    events = [
        json.loads(line)
        for line in (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()
    ]
    resumed_events = [e for e in events if e["event"] == "stage_resumed"]
    assert len(resumed_events) == 1
    assert resumed_events[0]["stage"] == "script"
    assert resumed_events[0]["artifact_count"] == 1


def test_parallel_begins_both_before_work_and_completes_in_order(tmp_path):
    from pipeline.stage_executor import execute_stages_parallel
    state = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
    def job(name):
        def run():
            assert _persisted_stage(tmp_path, 'audio')['state'] == 'running'
            assert _persisted_stage(tmp_path, 'visuals')['state'] == 'running'
            path = tmp_path / name
            path.write_text(name)
            return [path]
        return run
    result = execute_stages_parallel(state, {'audio': job('audio'), 'visuals': job('visuals')}, max_workers=2)
    assert list(result) == ['audio', 'visuals']
    assert all(_persisted_stage(tmp_path, name)['state'] == 'complete' for name in result)
    events = [json.loads(line) for line in (tmp_path / EVENTS_FILENAME).read_text().splitlines()]
    assert [e['stage'] for e in events if e['event'] == 'stage_completed'] == ['audio', 'visuals']


def test_parallel_failure_and_resume_skip(tmp_path):
    from pipeline.stage_executor import execute_stages_parallel
    state = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
    path = tmp_path / 'audio'
    def audio():
        path.write_text('audio')
        return [path]
    def fail():
        raise ValueError('visual failure')
    with pytest.raises(ValueError, match='visual failure'):
        execute_stages_parallel(state, {'audio': audio, 'visuals': fail}, max_workers=2)
    assert _persisted_stage(tmp_path, 'audio')['state'] == 'complete'
    assert _persisted_stage(tmp_path, 'visuals')['state'] == 'failed'
    state = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
    result = execute_stages_parallel(state, {'audio': lambda: pytest.fail('reran audio'), 'visuals': lambda: []}, max_workers=2)
    assert result['audio'] == [path]
    assert _persisted_stage(tmp_path, 'visuals')['state'] == 'complete'


def test_superseded_failure_propagates_fence_instead_of_worker_error(tmp_path):
    from pipeline.run_state import StaleOperationError
    first = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
    def work():
        second = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
        second.begin_stage('audio')
        raise RuntimeError('old worker failure')
    with pytest.raises(StaleOperationError):
        execute_stage(first, 'audio', work)
    assert _persisted_stage(tmp_path, 'audio')['state'] == 'running'
    assert _persisted_stage(tmp_path, 'audio')['attempt'] == 2


def test_parallel_superseded_failure_keeps_new_attempt(tmp_path):
    from pipeline.run_state import StaleOperationError
    from pipeline.stage_executor import execute_stages_parallel
    first = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
    def superseded():
        second = RunState.load_or_create(tmp_path, lane='sideplot', inputs=INPUTS)
        second.begin_stage('audio')
        raise RuntimeError('old worker failure')
    def visuals():
        path = tmp_path / 'visuals'
        path.write_bytes(b'v')
        return [path]
    with pytest.raises(StaleOperationError):
        execute_stages_parallel(first, {'audio': superseded, 'visuals': visuals}, max_workers=2)
    assert _persisted_stage(tmp_path, 'audio')['state'] == 'running'
    assert _persisted_stage(tmp_path, 'audio')['attempt'] == 2
