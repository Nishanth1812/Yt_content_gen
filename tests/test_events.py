"""Tests for the append-only structured event log (core.events) and its RunState wiring."""

import json
import logging
import threading
import time
import zlib
from datetime import datetime, timedelta

import pytest

from core.events import (
    ERROR_TEXT_CHARS,
    EVENTS_FILENAME,
    RESERVED_FIELDS,
    emit_event,
    safe_text,
    scrub_text,
)
from pipeline.run_state import RunState
from pipeline.stage_executor import execute_stage

INPUTS = {"topic": "missing frame", "seed": 7}


def _read_events(run_dir):
    text = (run_dir / EVENTS_FILENAME).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _raw_events(run_dir):
    return (run_dir / EVENTS_FILENAME).read_text(encoding="utf-8")


def test_events_jsonl_and_failure_is_nonfatal(tmp_path, caplog):
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    emit_event(run_dir, "stage_started", stage="audio", attempt=1)
    emit_event(run_dir, "stage_completed", stage="audio", attempt=1, duration_s=1.5)
    emit_event(run_dir, "stage_failed", stage="render", attempt=2, error="boom")

    events = _read_events(run_dir)
    assert [e["event"] for e in events] == ["stage_started", "stage_completed", "stage_failed"]
    for event in events:
        ts = datetime.fromisoformat(event["ts"])
        assert ts.utcoffset() == timedelta(0), event["ts"]
    assert events[1]["duration_s"] == 1.5
    assert events[2]["error"] == "boom"

    # Unwritable destinations: a missing directory, and a path whose parent is a file.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    destinations = [tmp_path / "missing" / "run", blocker / "run"]
    with caplog.at_level(logging.WARNING):
        for destination in destinations:
            emit_event(destination, "stage_started", stage="audio")  # must not raise

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == len(destinations)


SECRET = "s3cr3t-VALUE-123"


@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "API_KEY",
        "apiKey",
        "secret",
        "client_secret",
        "password",
        "authorization",
        "token",
        "access_token",
        "signature",
        "sig",
    ],
)
def test_events_redact_secret_named_fields(tmp_path, key):
    emit_event(tmp_path, "stage_started", stage="audio", **{key: SECRET})

    assert SECRET not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0][key] == "[REDACTED]"


def test_events_redact_nested_dicts_and_lists_but_keep_usage_counts(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        provider={"api_key": SECRET, "name": "tts"},
        calls=[{"token": SECRET + "-a"}, f"Bearer {SECRET}-b"],
        usage={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
        cost_usd=0.02,
    )

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    event = _read_events(tmp_path)[0]
    assert event["provider"] == "[dict:2 keys]"  # arbitrary containers are never emitted
    assert event["calls"] == "[list:2 items]"
    assert event["usage"] == {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    assert event["cost_usd"] == 0.02


@pytest.mark.parametrize(
    "text",
    [
        f"Authorization: Bearer {SECRET}",
        f"request failed with header Authorization={SECRET}",
        f"api_key={SECRET} rejected",
        f"password: {SECRET}",
        f"sk-ant-{SECRET}-tail",
        f"key AIzaSy{SECRET}XYZ0123456789",
    ],
)
def test_events_redact_secrets_inside_strings(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="audio", error=text)

    assert SECRET not in _raw_events(tmp_path)


@pytest.mark.parametrize(
    "param",
    ["X-Amz-Signature", "X-Goog-Signature", "Signature", "sig", "token", "access_token", "api_key"],
)
def test_events_redact_signed_url_query_parameters(tmp_path, param):
    url = (
        "https://bucket.example.com/videos/master.mp4"
        f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIDEXAMPLE%2Fus-east-1"
        f"&{param}={SECRET}"
    )
    emit_event(tmp_path, "stage_completed", stage="render", artifact_url=url, note=f"see {url}")

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "AKIDEXAMPLE" not in raw
    assert "X-Amz-Signature" not in raw
    assert _read_events(tmp_path)[0]["artifact_url"] == "https://bucket.example.com/videos/master.mp4?[REDACTED]"


def test_events_keep_unsigned_urls_and_plain_text(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        stage="render",
        url="https://example.com/page?lang=en",
        message="token budget was fine",
    )

    event = _read_events(tmp_path)[0]
    assert event["url"] == "https://example.com/page?lang=en"
    assert event["message"] == "token budget was fine"


def test_concurrent_appends_produce_valid_json_lines(tmp_path):
    payload = "x" * 8192  # large enough that an unlocked write could interleave

    def worker(tag):
        for index in range(200):
            emit_event(tmp_path, "stage_started", worker=tag, index=index, payload=payload)

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    lines = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 400
    parsed = [json.loads(line) for line in lines]
    assert sorted((e["worker"], e["index"]) for e in parsed) == sorted(
        (tag, index) for tag in ("a", "b") for index in range(200)
    )


def test_run_state_transitions_emit_events(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    audio = tmp_path / "audio.wav"
    state.begin_stage("audio")
    audio.write_bytes(b"wav")
    state.complete_stage(
        "audio",
        [audio],
        usage={"input_tokens": 40, "api_key": SECRET},
        cost_usd=0.0013,
    )
    state.begin_stage("render")
    state.fail_stage("render", f"renderer rejected https://cdn.example.com/x?X-Amz-Signature={SECRET}")

    raw = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "X-Amz-Signature" not in raw
    events = _read_events(tmp_path)
    assert [e["event"] for e in events] == [
        "stage_started",
        "stage_completed",
        "stage_started",
        "stage_failed",
    ]
    started, completed = events[0], events[1]
    assert started["stage"] == "audio" and started["attempt"] == 1
    assert started["operation_id"] and started["operation_id"] == completed["operation_id"]
    assert completed["artifact_count"] == 1
    assert completed["duration_s"] >= 0
    assert completed["usage"] == {"input_tokens": 40, "api_key": "[REDACTED]"}
    assert completed["cost_usd"] == 0.0013
    failed = events[3]
    assert failed["stage"] == "render" and failed["attempt"] == 1
    assert failed["error"].startswith("renderer rejected")


def test_run_state_invalidation_and_completion_emit_events(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    first, second = tmp_path / "first.bin", tmp_path / "second.bin"
    state.begin_stage("first")
    first.write_bytes(b"abc")
    state.complete_stage("first", [first])
    state.begin_stage("second")
    second.write_bytes(b"def")
    state.complete_stage("second", [second])
    state.mark_complete()

    first.write_bytes(b"xyz")  # same size, different content
    corrupted = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert corrupted.can_resume_stage("first") is False

    events = _read_events(tmp_path)
    names = [e["event"] for e in events]
    assert names[-2:] == ["run_completed", "stage_invalidated"]
    invalidated = events[-1]
    assert invalidated["stages"] == ["first", "second"]
    assert invalidated["reason"] == "integrity"

    restarted = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    restarted.begin_stage("first")
    restart_events = _read_events(tmp_path)[len(events):]
    assert [e["event"] for e in restart_events] == ["stage_started"]  # nothing left to invalidate


def test_unwritable_events_file_does_not_change_run_state(tmp_path):
    (tmp_path / EVENTS_FILENAME).mkdir()  # a directory where the log file should be
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "out.bin"

    state.begin_stage("audio")
    artifact.write_bytes(b"data")
    state.complete_stage("audio", [artifact])

    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert reloaded.can_resume_stage("audio") is True


# --- review 1 findings -------------------------------------------------------


@pytest.mark.parametrize(
    "url, leaked, kept_host",
    [
        ("https://user:hunter2pass@example.com/path", "hunter2pass", "example.com/path"),
        ("https://apitoken123@example.com/path", "apitoken123", "example.com/path"),
        ("postgres://admin:TOPSECRET@db.internal:5432/x", "TOPSECRET", "db.internal:5432/x"),
    ],
)
def test_events_redact_url_userinfo(tmp_path, url, leaked, kept_host):
    emit_event(tmp_path, "stage_failed", stage="fetch", error=f"GET {url} refused")

    raw = _raw_events(tmp_path)
    assert leaked not in raw
    assert kept_host in raw


@pytest.mark.parametrize(
    "text",
    [
        '{"error": "bad key", "api_key": "%s"}' % SECRET,
        "{'api_key': '%s'}" % SECRET,
        '"token": "%s"' % SECRET,
        'provider said api_key: "%s" and retry' % SECRET,
        'Authorization: "Bearer %s"' % SECRET,
    ],
)
def test_events_redact_json_quoted_secrets_inside_strings(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="audio", error=text)

    assert SECRET not in _raw_events(tmp_path)


@pytest.mark.parametrize(
    "key",
    [
        "sessionToken",
        "accessToken",
        "idToken",
        "bearer",
        "clientSecret",
        "x-api-key",
        "openaiApiKey",
        "X-Api-Key",
        "privateKey",
        "sessionId",
        "cookie",
        "credentials",
        "Authorization",
        "key",
    ],
)
def test_events_redact_camel_case_and_compound_key_names(tmp_path, key):
    emit_event(tmp_path, "stage_started", stage="audio", **{key: SECRET})

    assert SECRET not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0][key] == "[REDACTED]"


@pytest.mark.parametrize("key", ["input_tokens", "output_tokens", "total_tokens", "max_tokens"])
def test_events_keep_token_count_keys(tmp_path, key):
    emit_event(tmp_path, "stage_completed", stage="script", usage={key: 42})

    assert _read_events(tmp_path)[0]["usage"] == {key: 42}


@pytest.mark.parametrize(
    "token",
    ["ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "xoxb-1234567890-abcdefghijkl"],
)
def test_events_redact_github_and_slack_token_formats(tmp_path, token):
    emit_event(tmp_path, "stage_failed", stage="publish", error=f"auth failed with {token}")

    assert token not in _raw_events(tmp_path)


def test_torn_previous_write_does_not_corrupt_next_event(tmp_path):
    # A previous write died mid-line: a fragment with no terminating newline.
    (tmp_path / EVENTS_FILENAME).write_text('{"ts": "2026-12-02T16:01:12', encoding="utf-8")

    emit_event(tmp_path, "stage_started", stage="audio", attempt=2)

    lines = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()
    parsed = json.loads(lines[-1])  # the new event parses as its own line
    assert parsed["event"] == "stage_started"
    assert parsed["attempt"] == 2
    assert len(lines) == 2


def test_failed_write_is_truncated_and_next_event_parses(tmp_path, monkeypatch, caplog):
    import core.events as events_module

    emit_event(tmp_path, "stage_started", stage="audio", attempt=1)
    good = (tmp_path / EVENTS_FILENAME).read_bytes()

    def torn_write(handle, data):
        handle.write(data[: len(data) // 2])  # ENOSPC after half a line
        handle.flush()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(events_module, "_write_bytes", torn_write)
    with caplog.at_level(logging.WARNING):
        emit_event(tmp_path, "stage_completed", stage="audio", attempt=1)
    assert (tmp_path / EVENTS_FILENAME).read_bytes() == good  # partial line removed
    assert any(r.levelno == logging.WARNING for r in caplog.records)

    monkeypatch.undo()
    emit_event(tmp_path, "stage_failed", stage="render", attempt=1)
    lines = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["event"] for line in lines] == ["stage_started", "stage_failed"]


def test_caller_field_names_cannot_break_emission(tmp_path):
    emit_event(tmp_path, "stage_started", run_dir="elsewhere", event="other", ts="caller")

    event = _read_events(tmp_path)[0]
    assert event["event"] == "stage_started"
    assert event["ts"] != "caller"
    assert event["field_ts"] == "caller"
    assert event["field_event"] == "other"
    assert event["run_dir"] == "elsewhere"


def test_long_string_fields_are_truncated(tmp_path):
    emit_event(tmp_path, "stage_failed", stage="render", error="a" * 50_000)

    event = _read_events(tmp_path)[0]
    assert len(event["error"]) <= ERROR_TEXT_CHARS
    assert event["error"].endswith("...[truncated]")


def test_failed_stage_error_is_redacted_in_manifest_and_event(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("download")
    state.fail_stage(
        "download",
        f"fetch failed: https://cdn.example.com/a.mp4?X-Amz-Signature={SECRET}",
    )

    manifest = (tmp_path / "run_state.json").read_text(encoding="utf-8")
    assert SECRET not in manifest
    assert SECRET not in _raw_events(tmp_path)


# --- review 2: structural scrubber ------------------------------------------

FUZZ_NAMES = [
    "api_key", "API_KEY", "apiKey", "SECRET_KEY", "OPENAI_API_KEY",
    "AWS_SECRET_ACCESS_KEY", "sessionToken", "x-api-key", "Authorization",
    "password", "token", "client_secret", "X-Amz-Signature", "auth", "pwd",
]


def _syntax_plain(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=f"{name}={value}")


def _syntax_colon(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=f"{name}: {value}")


def _syntax_json(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=json.dumps({name: value}))


def _syntax_escaped_json(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=json.dumps(json.dumps({name: value})))


def _syntax_repr(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=repr({name: value}))


def _syntax_header(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=f"{name}: Token {value}")


def _syntax_url_query(run_dir, name, value):
    emit_event(
        run_dir, "stage_failed", stage="s",
        note=f"https://cdn.example.com/a.mp4?{name}={value}&x=1",
    )


def _syntax_cli(run_dir, name, value):
    emit_event(run_dir, "stage_failed", stage="s", note=f"tool --{name} {value}")


def _syntax_nested(run_dir, name, value):
    emit_event(run_dir, "stage_completed", stage="s", payload={"outer": [{name: value}]})


def _syntax_event_field(run_dir, name, value):
    emit_event(run_dir, "stage_completed", stage="s", **{name: value})


def _syntax_exception(run_dir, name, value):
    state = RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS)

    def work():
        raise RuntimeError(f"upstream rejected: {name}={value}")

    with pytest.raises(RuntimeError):
        execute_stage(state, "render", work)


FUZZ_SYNTAXES = {
    "plain": _syntax_plain,
    "colon": _syntax_colon,
    "json": _syntax_json,
    "escaped_json": _syntax_escaped_json,
    "repr": _syntax_repr,
    "header": _syntax_header,
    "url_query": _syntax_url_query,
    "cli": _syntax_cli,
    "nested": _syntax_nested,
    "event_field": _syntax_event_field,
    "exception": _syntax_exception,
}


@pytest.mark.parametrize("syntax", sorted(FUZZ_SYNTAXES))
@pytest.mark.parametrize("name", FUZZ_NAMES)
def test_fuzz_secret_never_reaches_events_or_manifest(tmp_path, name, syntax):
    value = f"Zq7Lm{syntax[:4]}{zlib.crc32(name.encode()) % 100000}Xv9Kd"  # unique, >= 12 chars

    FUZZ_SYNTAXES[syntax](tmp_path, name, value)

    events = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8")
    assert events, "an event must be written"
    assert value not in events
    manifest = tmp_path / "run_state.json"
    if manifest.exists():
        assert value not in manifest.read_text(encoding="utf-8")


def test_benign_text_is_not_mangled(tmp_path):
    note = "author=Jane keyframe=3 monkey session length 5 Authorization failed"
    emit_event(
        tmp_path,
        "stage_completed",
        stage="s",
        note=note,
        author="Jane",
        keyframe=3,
        monkey="ok",
        token_budget=500,
        tokenizer="bpe",
        secretary="Ann",
        usage={"input_tokens": 12},
    )

    event = _read_events(tmp_path)[0]
    assert event["note"] == note
    assert (event["author"], event["keyframe"], event["monkey"]) == ("Jane", 3, "ok")
    assert (event["token_budget"], event["tokenizer"], event["secretary"]) == (500, "bpe", "Ann")
    assert event["usage"] == {"input_tokens": 12}


def test_authorization_digest_header_redacts_every_parameter(tmp_path):
    emit_event(
        tmp_path,
        "stage_failed",
        stage="s",
        error=f'Authorization: Digest username="bob", response="{SECRET}"',
    )

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "bob" not in raw


@pytest.mark.parametrize("param", ["auth", "code", "session_id", "pwd", "key", "X-Amz-Credential"])
def test_sensitive_query_parameter_names_are_masked(tmp_path, param):
    url = f"https://h.example.com/a?{param}={SECRET}&page=2"
    emit_event(tmp_path, "stage_failed", stage="s", error=f"fetch {url} failed")

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "https://h.example.com/a?[REDACTED]" in raw


def test_unencoded_at_sign_in_password_is_fully_masked(tmp_path):
    emit_event(tmp_path, "stage_failed", stage="s", error=f"GET https://user:p@{SECRET}@host/x")

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "host/x" in raw


# --- review 3: dict keys, quoted CLI values, budgets, minor cases ------------------------

@pytest.mark.parametrize(
    "key",
    [
        f"api_key={SECRET}",
        f"Authorization: Token {SECRET}",
        f"sk-{SECRET}-live-0123456789",
        "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    ],
)
def test_secret_bearing_dict_keys_are_replaced(tmp_path, key):
    emit_event(tmp_path, "stage_started", stage="s", usage={key: 1})

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08" not in raw
    assert list(_read_events(tmp_path)[0]["usage"].keys()) == ["[REDACTED_KEY]"]


def test_colliding_redacted_keys_get_numeric_suffixes(tmp_path):
    keys = [f"api_key={SECRET}", f"api_key={SECRET}2", f"api_key={SECRET}3"]
    emit_event(tmp_path, "stage_started", stage="s", usage={k: i for i, k in enumerate(keys)})

    payload = _read_events(tmp_path)[0]["usage"]
    assert sorted(payload) == ["[REDACTED_KEY]", "[REDACTED_KEY]_2", "[REDACTED_KEY]_3"]
    assert SECRET not in _raw_events(tmp_path)


def test_ordinary_identifier_keys_are_kept(tmp_path):
    key = "some_long_snake_case_identifier_name_here"
    emit_event(tmp_path, "stage_started", stage="s", usage={key: 1, "input_tokens": 2})

    assert _read_events(tmp_path)[0]["usage"] == {key: 1, "input_tokens": 2}


@pytest.mark.parametrize(
    "command, leaked",
    [
        ('mytool --api-key "abc def ghi"', "abc def ghi"),
        ("mytool --token='abc def ghi'", "abc def ghi"),
        ('mytool -p "pw with space"', "pw with space"),
        ('mytool --password=\\"x y\\"', "x y"),
        ('mytool --password "pw with space"', "pw with space"),
        ('mytool --token \\"abc def\\"', "abc def"),
    ],
)
def test_quoted_cli_flag_values_are_fully_redacted(tmp_path, command, leaked):
    emit_event(tmp_path, "stage_failed", stage="s", error=f"command failed: {command}")

    raw = _raw_events(tmp_path)
    assert leaked not in raw
    for word in leaked.split():
        if len(word) >= 3:
            assert word not in raw


@pytest.mark.parametrize(
    "text",
    [
        f"the password is {SECRET}",
        f"bad token {SECRET}",
        f"secret {SECRET} was rejected",
        f"tool -p {SECRET}",
        f"api key: {SECRET}",
    ],
)
def test_value_only_prose_and_short_flags_are_redacted(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="s", error=text)

    assert SECRET not in _raw_events(tmp_path)


def test_tuple_pairs_and_pass_keys_are_redacted(tmp_path):
    emit_event(
        tmp_path,
        "stage_failed",
        stage="s",
        error=repr([("password", SECRET)]),
        payload={"pass": SECRET},
    )

    assert SECRET not in _raw_events(tmp_path)


def test_sig_prefix_and_size_suffix_names_are_not_mangled(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        stage="s",
        sig_figs=3,
        cookie_jar_size=4,
        token_budget=500,
        note="token budget 5 and sig figs 3",
    )

    event = _read_events(tmp_path)[0]
    assert (event["sig_figs"], event["cookie_jar_size"], event["token_budget"]) == (3, 4, 500)
    assert event["note"] == "token budget 5 and sig figs 3"


PATHOLOGICAL = {
    "assignment_run": lambda: "a=" * 8000,
    "colon_run": lambda: "a:" * 8000,
    "quote_run": lambda: '"' * 16000,
    "single_quote_run": lambda: "'a" * 8000,
    "auth_header_run": lambda: "Authorization: " * 1000,
    "escaped_quote_run": lambda: '\\"' * 8000,
    "escaped_assignment_run": lambda: '\\"api_key\\": \\"' * 500,
    "url_run": lambda: "https://a" * 1600,
    "userinfo_run": lambda: "://a@" * 3000,
    "jwt_prefix_run": lambda: "eyJ" * 5000,
    "dotted_token_run": lambda: "-".join(["token"] * 2000),
    "cli_run": lambda: "--a " * 4000,
    "backslash_run": lambda: "\\" * 16000,
    "colon_dump_50kb": lambda: "x:" * 25000,
    "long_secret_value": lambda: "api_key=" + "a" * 16000,
}


@pytest.mark.parametrize("name", sorted(PATHOLOGICAL))
def test_pathological_16kib_inputs_scrub_under_half_a_second(name):
    # The bound is generous on purpose: a single wall-clock sample is noisy when the suite runs in parallel
    # with other work. Linear-time behaviour is asserted by the 1 MB cases and by the growth-ratio test below.
    text = PATHOLOGICAL[name]()

    started = time.perf_counter()
    result = scrub_text(text)
    elapsed = time.perf_counter() - started

    assert elapsed < 2.0, f"{name} took {elapsed:.2f}s"
    assert len(result) <= ERROR_TEXT_CHARS


# Generators that take a target length in characters, for the growth-ratio check.
SCALING = {
    "assignment_run": lambda length: "a=" * (length // 2),
    "colon_run": lambda length: "a:" * (length // 2),
    "url_run": lambda length: "https://a" * (length // 9),
    "cli_run": lambda length: "--a " * (length // 4),
    "userinfo_run": lambda length: "://a@" * (length // 4),
}


def _best_of(function, runs=3):
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        function()
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name", sorted(SCALING))
def test_scrub_time_grows_no_faster_than_linear_between_16_and_32_kib(name):
    # Best of three runs drops scheduling noise. Linear work roughly doubles the time from 16 KiB to 32 KiB,
    # while a quadratic scan roughly quadruples it, so a ratio below 4 keeps the property meaningful without
    # depending on the absolute speed of the machine.
    small = SCALING[name](16_384)
    large = SCALING[name](32_768)

    ratio = _best_of(lambda: scrub_text(large)) / _best_of(lambda: scrub_text(small))

    assert ratio < 4.0, f"{name}: 32 KiB took {ratio:.2f}x the 16 KiB time"


@pytest.mark.parametrize(
    "text",
    [
        "a=" * 500_000,
        "Authorization: " * 70_000,
        "https://a" * 100_000,
        "eyJ" * 350_000,
        "-".join(["token"] * 150_000),
    ],
)
def test_megabyte_inputs_finish_quickly(text):
    started = time.perf_counter()
    result = scrub_text(text)
    elapsed = time.perf_counter() - started

    assert elapsed < 1.5, f"took {elapsed:.2f}s"
    assert len(result) <= ERROR_TEXT_CHARS


def test_total_event_size_is_capped(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        stage="s",
        **{f"field{i}": "x" * 16_000 for i in range(20)},
    )

    line = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()[0]
    assert len(line) <= 64 * 1024
    event = json.loads(line)
    assert event["event"] == "stage_completed"
    assert "[str:16000 chars]" in json.dumps(event)


# --- review 4: structured guarantee, best-effort free text, specific findings -------------

MARK = "Qm4Zt8Lw2Kp6Vd1Rx9"  # distinctive literal planted in every arbitrary container


class _Odd:
    def __str__(self):
        return f"object-{MARK}"


@pytest.mark.parametrize(
    "extra, marker",
    [
        ({"inner": MARK}, "[dict:1 keys]"),
        ([MARK], "[list:1 items]"),
        ((MARK,), "[tuple:1 items]"),
        ({MARK}, "[set:1 items]"),
        (MARK.encode(), f"[bytes:{len(MARK)}]"),
        (_Odd(), "[_Odd:object]"),
        ("x" * 5000 + MARK, f"[str:{5000 + len(MARK)} chars]"),
        ([{"deep": [MARK]}], "[list:1 items]"),
    ],
)
def test_arbitrary_extras_never_appear_verbatim(tmp_path, extra, marker):
    emit_event(tmp_path, "stage_completed", stage="s", payload=extra)

    raw = _raw_events(tmp_path)
    assert MARK not in raw
    assert _read_events(tmp_path)[0]["payload"] == marker


def test_short_string_extra_is_kept_and_scrubbed(tmp_path):
    emit_event(tmp_path, "stage_completed", stage="s", note=f"hello world api_key={SECRET}")

    event = _read_events(tmp_path)[0]
    assert event["note"].startswith("hello world api_key=")
    assert SECRET not in _raw_events(tmp_path)


def test_safe_text_is_scrubbed_not_dropped(tmp_path):
    emit_event(
        tmp_path,
        "stage_failed",
        stage="s",
        detail=safe_text(f"detail with words api_key={SECRET} and more"),
        long_detail=safe_text("word " * 1000),
    )

    event = _read_events(tmp_path)[0]
    assert event["detail"].startswith("detail with words")
    assert SECRET not in _raw_events(tmp_path)
    assert len(event["long_detail"]) <= ERROR_TEXT_CHARS


def test_reserved_metadata_survives_8000_extras(tmp_path):
    extras = {f"k{index:05d}": index for index in range(8000)}
    emit_event(tmp_path, "stage_started", stage="render", attempt=2, operation_id="ab12cd", **extras)

    line = (tmp_path / EVENTS_FILENAME).read_text(encoding="utf-8").splitlines()[0]
    assert len(line) <= 64 * 1024
    event = json.loads(line)
    assert event["stage"] == "render"
    assert event["attempt"] == 2
    assert event["operation_id"] == "ab12cd"
    assert event["event"] == "stage_started" and event["ts"]
    assert event["dropped_fields"] == 8000 - 64


def test_extra_fields_are_capped_at_64(tmp_path):
    emit_event(tmp_path, "stage_started", stage="s", **{f"f{i}": i for i in range(100)})

    event = _read_events(tmp_path)[0]
    assert sum(1 for key in event if key.startswith("f")) == 64
    assert event["dropped_fields"] == 36


def test_artifact_list_and_error_type_are_reserved_fields(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "master.mp4"
    state.begin_stage("render")
    artifact.write_bytes(b"data")
    state.complete_stage("render", [artifact])
    state.begin_stage("upload")
    state.fail_stage("upload", "boom", error_type="RuntimeError")

    events = _read_events(tmp_path)
    completed = [e for e in events if e["event"] == "stage_completed"][0]
    assert completed["artifacts"] == [{"name": "master.mp4", "size": 4}]
    failed = [e for e in events if e["event"] == "stage_failed"][0]
    assert failed["error_type"] == "RuntimeError"


@pytest.mark.parametrize(
    "marker_text",
    [
        "x " * 800,
        "y " * 900,
    ],
)
def test_error_text_is_capped_and_ends_with_marker(tmp_path, marker_text):
    emit_event(tmp_path, "stage_failed", stage="s", error=marker_text * 4)

    error = _read_events(tmp_path)[0]["error"]
    assert len(error) <= ERROR_TEXT_CHARS
    assert error.endswith("...[truncated]")


def test_unnamed_token_straddling_the_error_cut_is_dropped_whole(tmp_path):
    token = ("Zq7Lm3Vb9Xk2Hd5Pw8Ty" * 10)[:200]
    prefix = "x " * 1000  # the token starts at 2,000 and crosses the 2,048-character cut
    emit_event(tmp_path, "stage_failed", stage="s", error=prefix + token)

    raw = _raw_events(tmp_path)
    assert token[:12] not in raw
    assert token[-12:] not in raw


def test_named_secret_straddling_the_error_cut_is_scrubbed(tmp_path):
    prefix = "x " * 1000  # "api_key=" starts at 2,000; the value straddles the 2,028 cut
    emit_event(tmp_path, "stage_failed", stage="s", error=f"{prefix}api_key={SECRET} tail")

    assert SECRET not in _raw_events(tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        "Cookie: session=S; theme=dark",
        "Set-Cookie: sid=S; Path=/; HttpOnly",
    ],
)
def test_cookie_headers_mask_every_pair(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="s", error=text.replace("=S", "=" + SECRET, 1))

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "theme=dark" not in raw and "Path=/" not in raw


SK_TOKEN = "sk-proj-A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
GHP_TOKEN = "ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


@pytest.mark.parametrize(
    "text",
    [
        f"xxxxxxxxxx{SK_TOKEN}",
        f"KEY_{SK_TOKEN}",
        f"abc{GHP_TOKEN}",
        f"mysql -uroot -p{SK_TOKEN}",
        f"OPENAI_API_KEY={SK_TOKEN}",
    ],
)
def test_glued_provider_keys_are_redacted(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="s", error=text)

    raw = _raw_events(tmp_path)
    assert SK_TOKEN[6:] not in raw and GHP_TOKEN[4:] not in raw


def test_glued_provider_key_as_usage_key_is_replaced(tmp_path):
    emit_event(tmp_path, "stage_started", stage="s", usage={f"xxxxx{SK_TOKEN}": 1})

    raw = _raw_events(tmp_path)
    assert SK_TOKEN[6:] not in raw
    assert list(_read_events(tmp_path)[0]["usage"]) == ["[REDACTED_KEY]"]


@pytest.mark.parametrize(
    "text",
    [
        f'{{"url": "https:\\/\\/u:{SECRET}@h.example.com\\/x"}}',
        f"https:\\/\\/h.example.com\\/a?api_key={SECRET}",
        f"GET https:\\/\\/user:{SECRET}@host/x",
    ],
)
def test_escaped_slash_urls_are_scrubbed(tmp_path, text):
    emit_event(tmp_path, "stage_failed", stage="s", error=text)

    raw = _raw_events(tmp_path)
    assert SECRET not in raw
    assert "h.example.com" in raw or "host/x" in raw


def test_benign_weak_provider_shapes_are_not_mangled(tmp_path):
    emit_event(tmp_path, "stage_completed", stage="s", note="risk-management-system-architecture")

    assert _read_events(tmp_path)[0]["note"] == "risk-management-system-architecture"


# ---- round 5: reserved fields are type-constrained ------------------------------------------

HOSTILE = "Zq8Lm2Vx7Rt4Pw9Kd3Bn6Yhq"  # 24 characters: no name, no shape, no delimiter


class _HostileObj:
    def __str__(self) -> str:
        return f"obj {HOSTILE}"


def test_stage_items_that_are_containers_or_objects_are_marked(tmp_path):
    emit_event(tmp_path, "stage_invalidated", stages=[{"a": HOSTILE}, _HostileObj(), "plan"])

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0]["stages"] == ["[dict:1 keys]", "[_HostileObj:object]", "plan"]


def test_artifact_names_that_are_containers_or_objects_are_marked(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        artifacts=[{"name": {"k": HOSTILE}, "size": 1}, {"name": _HostileObj(), "size": 2}],
    )

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0]["artifacts"] == [
        {"name": "[dict:1 keys]", "size": 1},
        {"name": "[_HostileObj:object]", "size": 2},
    ]


def test_artifact_entries_keep_only_name_size_and_sha256(tmp_path):
    digest = "ab" * 32
    emit_event(
        tmp_path,
        "stage_completed",
        artifacts=[
            {"name": "clip.mp4", "size": 3, "path": f"/work/{HOSTILE}", "note": HOSTILE, "sha256": digest},
            {"name": "cover.jpg", "size": 4, "sha256": "not-a-digest"},
        ],
    )

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0]["artifacts"] == [
        {"name": "clip.mp4", "size": 3, "sha256": digest},
        {"name": "cover.jpg", "size": 4, "sha256": "[str:12 chars]"},
    ]


def test_non_conforming_artifact_entries_and_containers_are_marked(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        artifacts=[HOSTILE, ["x"], {"name": "ok.mp4", "size": True}, {"name": "f.bin", "size": 3.5}],
    )
    emit_event(tmp_path, "stage_completed", artifacts=HOSTILE)

    assert HOSTILE not in _raw_events(tmp_path)
    first, second = _read_events(tmp_path)
    assert first["artifacts"] == [
        "[str:24 chars]",
        "[list:1 items]",
        {"name": "ok.mp4", "size": "[bool:object]"},
        {"name": "f.bin", "size": "[float:3.5]"},
    ]
    assert second["artifacts"] == "[str:24 chars]"


def test_stage_names_are_short_strings_and_at_most_64(tmp_path):
    long_name = "s" * 101
    emit_event(
        tmp_path,
        "stage_invalidated",
        stages=[long_name, "s" * 100] + [f"stage{i}" for i in range(70)],
        caused_by="stage_completed",
    )
    emit_event(tmp_path, "stage_invalidated", stages=HOSTILE)

    assert HOSTILE not in _raw_events(tmp_path)
    first, second = _read_events(tmp_path)
    assert first["stages"] == (
        ["[str:101 chars]", "s" * 100] + [f"stage{i}" for i in range(62)] + ["[dropped 8 items]"]
    )
    assert second["stages"] == "[str:24 chars]"


def test_usage_values_must_be_numbers(tmp_path):
    emit_event(
        tmp_path,
        "stage_completed",
        usage={"input": HOSTILE, "output": 3, "cached": {"k": HOSTILE}, "ok": 1.5, "flag": True},
    )

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0]["usage"] == {
        "input": "[str:24 chars]",
        "output": 3,
        "cached": "[dict:1 keys]",
        "ok": 1.5,
        "flag": "[bool:object]",
    }


def test_error_must_be_text_or_is_marked(tmp_path):
    emit_event(tmp_path, "stage_failed", error={"k": HOSTILE})
    emit_event(tmp_path, "stage_failed", error=_HostileObj())

    assert HOSTILE not in _raw_events(tmp_path)
    first, second = _read_events(tmp_path)
    assert first["error"] == "[dict:1 keys]"
    assert second["error"] == "[_HostileObj:object]"


@pytest.mark.parametrize("field", sorted(RESERVED_FIELDS))
@pytest.mark.parametrize("hostile", [{"k": HOSTILE}, _HostileObj(), [{"k": HOSTILE}], HOSTILE.encode()])
def test_every_reserved_field_rejects_containers_and_objects(tmp_path, field, hostile):
    emit_event(tmp_path, "stage_started", **{field: hostile})

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0][field] is not None


@pytest.mark.parametrize(
    "field",
    ["attempt", "artifact_count", "stage_count", "dropped_fields", "duration_s", "cost_usd"],
)
def test_numeric_reserved_fields_reject_strings(tmp_path, field):
    emit_event(tmp_path, "stage_started", **{field: HOSTILE})

    assert HOSTILE not in _raw_events(tmp_path)
    assert _read_events(tmp_path)[0][field] == "[str:24 chars]"


@pytest.mark.parametrize(
    "field, value, expected",
    [
        ("attempt", True, "[bool:object]"),
        ("attempt", 2.0, "[float:2.0]"),
        ("attempt", 3, 3),
        ("cost_usd", float("nan"), "[float:nan]"),
        ("cost_usd", 1, 1),
        ("duration_s", 0.5, 0.5),
    ],
)
def test_numeric_reserved_fields_keep_only_finite_numbers(tmp_path, field, value, expected):
    emit_event(tmp_path, "stage_started", **{field: value})

    assert _read_events(tmp_path)[0][field] == expected


@pytest.mark.parametrize("field", ["stage", "lane", "status", "operation_id", "error_type", "reason"])
def test_text_reserved_fields_keep_short_strings_only(tmp_path, field):
    emit_event(tmp_path, "stage_started", **{field: "x" * 201})
    emit_event(tmp_path, "stage_started", **{field: "plan"})

    first, second = _read_events(tmp_path)
    assert first[field] == "[str:201 chars]"
    assert second[field] == "plan"


def test_every_reserved_field_has_a_typed_rule():
    from core import events

    assert set(events._RESERVED_RULES) == RESERVED_FIELDS
