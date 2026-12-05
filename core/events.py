"""Append-only structured event log written next to a run's state manifest.

``emit_event`` never raises: a failed write is logged as a warning and the caller continues.

Guarantee, in two layers:

1. Structured fields (strong). An event carries only reserved fields (``RESERVED_FIELDS``) plus
   caller extras. Reserved fields have fixed types, enforced per field: short strings (stage, lane,
   status, operation_id, error_type, reason, caused_by; 200 characters at most); integers
   (attempt, artifact_count, stage_count, dropped_fields); finite numbers (duration_s,
   cost_usd); a usage map of numbers; up to 32 artifacts, each reduced to name, size and an
   optional sha256; up to 64 stage names of 100 characters; and error text. A value of any
   other type becomes a type and length marker. Each extra
   is one of:
   - a number, bool or None, kept as is;
   - a short string (up to 200 characters), scrubbed;
   - anything else (dict, list, tuple, set, bytes, object, long string), replaced by a type and
     length marker such as ``[dict:12 keys]`` or ``[str:5000 chars]``. Its contents are never
     emitted.
   Extras beyond 64 are dropped and counted in ``dropped_fields``. The reserved fields
   ``ts``, ``event``, ``operation_id``, ``stage`` and ``attempt`` are always kept.
   To send longer text as-is, the caller wraps it in ``safe_text(...)``, which is scrubbed as free
   text (below).

2. Free text (best effort, defence in depth; not a guarantee). ``error`` and ``safe_text``
   values are scrubbed with pattern rules over up to 64 KiB of text, then truncated to 2 KiB at a
   delimiter, which drops any token cut in half. A secret with no recognised name, shape or
   delimiter can still appear in free text.

Format and failure contract:
- Each event is one complete JSON line. A failed write is rolled back to the pre-write size. If
  that rollback also fails, a torn line can remain; the next append starts on a fresh line. Readers
  must therefore skip any line that is not valid JSON.
- Writers are serialised by a process-wide lock. The log assumes a single writer process per run
  directory; two processes appending to one file could let one process's rollback truncate the
  other's line.

Performance: the scrubbing patterns are bounded or consume their match in one step, so a scan of
n characters costs O(n). Free text is scanned over at most 64 KiB and short strings over at most
200 characters, so the work per event is bounded.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

EVENTS_FILENAME = "events.jsonl"
REDACTED = "[REDACTED]"
REDACTED_KEY = "[REDACTED_KEY]"
ERROR_TEXT_CHARS = 2048  # cap for free text (error, safe_text), including the marker
SHORT_TEXT_CHARS = 200  # longest caller string emitted as a value
MAX_EXTRA_FIELDS = 64
MAX_LIST_ITEMS = 32
MAX_MAP_ENTRIES = 64
MAX_STAGE_NAMES = 64
STAGE_NAME_CHARS = 100
MAX_KEY_CHARS = 128
MAX_EVENT_BYTES = 64 * 1024
_TEXT_WINDOW_CHARS = 64 * 1024  # free text is scrubbed over at most this much input
_TRUNCATED_MARKER = "...[truncated]"
_DELIMITERS = frozenset(" \t\r\n,;&\"'()[]{}<>|")
RESERVED_FIELDS = frozenset({
    "stage", "lane", "status", "attempt", "operation_id", "duration_s", "error", "error_type",
    "artifact_count", "artifacts", "usage", "cost_usd", "reason", "caused_by", "stages",
    "stage_count", "dropped_fields",
})
_ALWAYS_KEPT = ("ts", "event", "operation_id", "stage", "attempt")
_SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")

logger = logging.getLogger(__name__)

# One lock for the process: each event is a single append under it, so lines from
# concurrent threads never interleave.
_WRITE_LOCK = threading.Lock()


class SafeText(str):
    """Free text the caller passes on purpose. It is still scrubbed, and capped at ERROR_TEXT_CHARS."""


def safe_text(value: Any) -> SafeText:
    return SafeText(str(value))


# ---- name classification -----------------------------------------------------------------

_SENSITIVE_TOKENS = frozenset({
    "apikey", "accesskey", "secretkey", "privatekey", "sessionid", "session",
    "secret", "secrets", "password", "passwd", "pwd", "passphrase", "token",
    "authorization", "auth", "bearer", "cookie", "cookies", "credential", "credentials",
    "signature",
})
# Names that are sensitive only as a whole: "sig" (Azure SAS) and "pass" (query/key).
_EXACT_SENSITIVE_NAMES = frozenset({"sig", "pass"})
# A bare "key" token is sensitive only after one of these (api_key, access_key_id, ...).
_KEY_PREFIXES = frozenset({
    "api", "access", "secret", "private", "signing", "client", "master", "encryption",
    "auth", "session", "license",
})
# "token_budget", "input_tokens" and "cookie_jar_size" are figures or metadata, not credentials.
_BENIGN_LAST_TOKENS = frozenset({
    "count", "counts", "budget", "limit", "usage", "length", "tokens", "size",
})
# Only meaningful as URL query/fragment parameter names.
_QUERY_ONLY_NAMES = frozenset({"code"})
# Headers whose value is a credential in full: the whole rest of the value is masked.
_HEADER_NAME_TOKENS = frozenset({"authorization", "cookie", "cookies"})
# Schemes that may precede a credential in an assignment value ("Token abc123").
_AUTH_SCHEMES = frozenset({
    "token", "bearer", "basic", "digest", "apikey", "key", "negotiate", "oauth", "hmac",
    "ntlm", "jwt", "sharedkey", "bot",
})


def _name_tokens(name: Any) -> list[str]:
    """Split on separators and camelCase boundaries, then lowercase: 'sessionToken' -> session, token."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", str(name))
    return [token for token in re.split(r"[^a-z0-9]+", spaced.lower()) if token]


def _is_sensitive_name(name: Any, *, query: bool = False) -> bool:
    tokens = _name_tokens(name)
    if not tokens:
        return False
    joined = "".join(tokens)
    if joined in _EXACT_SENSITIVE_NAMES:
        return True
    if query and joined in _QUERY_ONLY_NAMES:
        return True
    if len(tokens) > 1 and tokens[-1] in _BENIGN_LAST_TOKENS:
        return False
    if any(token in _SENSITIVE_TOKENS for token in tokens):
        return True
    return any(
        token == "key" and (len(tokens) == 1 or (index > 0 and tokens[index - 1] in _KEY_PREFIXES))
        for index, token in enumerate(tokens)
    )


# ---- patterns (bounded or single-pass; see module docstring) ---------------------------------

_NAME = r"(?<![A-Za-z0-9_-])(?P<name>[A-Za-z][A-Za-z0-9_-]{0,63})"
# NAME, optional (escaped) quote, ':' or '=', then a quoted or bare value. Covers plain,
# JSON, escaped JSON (any backslash depth), Python repr and single-quoted forms. A quoted body
# may hold escaped quotes; a bare value stops at ':' and '=' so it cannot run into the next pair.
_ASSIGNMENT = re.compile(
    _NAME
    + r"(?:\\{0,8}[\"'])?\s{0,8}[:=]\s{0,8}"
    + r"(?:(?P<open>\\{0,8}[\"'])(?P<qbody>(?:[^\"'\\]|\\[^\"'])*)"
    + r"|(?P<ubody>[^\s,;&\"'\\}\])=:]+))"
)
_TUPLE_PAIR = re.compile(
    r"\(\s{0,8}(['\"])(?P<name>[A-Za-z][A-Za-z0-9_-]{0,63})\1\s{0,8},\s{0,8}"
    r"(['\"])(?P<value>[^'\"\\]{1,512})\3"
)
# Everything after a credential header's colon, any scheme, including quoted parameters.
_HEADER_TAIL = re.compile(r"(?:\"[^\"\r\n]*\"|[^\r\n\"\\}\])])+")
# A bare scheme word followed by its credential: "Token abc", "Bearer abc".
_SCHEME_TAIL = re.compile(r"\s{1,8}[^\s,;&\"'\\}\])]+")
_FLAG_VALUE = (
    r"(?:=|\s{1,8})(?:\\{0,8}[\"'](?P<qvalue>(?:[^\"'\\]|\\[^\"'])*)"
    r"|(?P<value>[^\s\"'\\]+))"
)
_CLI_FLAG = re.compile(
    r"(?<![A-Za-z0-9_-])--(?P<name>[A-Za-z][A-Za-z0-9_-]{0,63})" + _FLAG_VALUE
)
# "-p" is the one short flag treated as a password (ambiguous; accepted over-redaction).
_SHORT_FLAG = re.compile(r"(?<![A-Za-z0-9_-])-(?P<name>p)" + _FLAG_VALUE)
_PROSE_SECRET = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|token)\s{1,8}"
    r"(?:(?:is|was|are)\s{1,8}|[=:]\s{0,8})?(?P<value>[A-Za-z0-9][A-Za-z0-9._~+/=-]{11,256})"
)
# A URL may use JSON-escaped slashes (https:\/\/). Userinfo ends at the last '@' before the path.
_URL_USERINFO = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]{0,31}:\\?/\\?/)[^/\\?#\s\"'<>]+@")
_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{0,31}:\\?/\\?/[^\s\"'<>\\]+")
_URL_PARAM = re.compile(r"[?&;#]([^=&;#\s]{1,256})=")
# Value shapes, a second layer. Strong shapes always match; weak ones need a digit, so a word
# such as 'risk-management' is left alone. No left boundary: a key glued to letters still counts.
_PROVIDER_KEY = re.compile(
    r"(?P<strong>AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{5,512}\.[A-Za-z0-9_-]{5,512}\.[A-Za-z0-9_-]{1,512})"
    r"|(?P<weak>sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,})"
)
_BEARER = re.compile(r"(?i)\b(bearer)\s{1,8}[A-Za-z0-9._~+/=-]+")
_CREDENTIAL_CONTEXT = re.compile(
    r"(?i)\b(?:bearer|token|key|secret|auth|signature|password|credential)\w{0,32}"
    r"[\s:=\"']{1,4}([A-Za-z0-9+/=_.-]{32,})"
)
_HEX_KEY = re.compile(r"[0-9a-fA-F]{32,}")
_BASE64_KEY = re.compile(r"[A-Za-z0-9+/]{32,}={0,2}")


# ---- scrubbing -----------------------------------------------------------------------------

def _assignment_span(match: re.Match[str], text: str) -> tuple[int, int] | None:
    name = match.group("name")
    if not _is_sensitive_name(name):
        return None
    if match.group("open") is not None:
        start, end = match.span("qbody")
        return (start, end) if end > start else None
    start, end = match.span("ubody")
    if text[start:start + 9] == "[REDACTED":
        return None  # already masked
    if _HEADER_NAME_TOKENS.intersection(_name_tokens(name)):
        tail = _HEADER_TAIL.match(text, start)
        end = tail.end() if tail else end
    elif text[start:end].lower() in _AUTH_SCHEMES:
        tail = _SCHEME_TAIL.match(text, end)
        end = tail.end() if tail else end
    return start, end


def _tuple_pair_span(match: re.Match[str], text: str) -> tuple[int, int] | None:
    if not _is_sensitive_name(match.group("name")):
        return None
    return match.span("value")


def _flag_value_span(match: re.Match[str]) -> tuple[int, int] | None:
    start, end = match.span("qvalue") if match.group("qvalue") is not None else match.span("value")
    return (start, end) if end > start else None


def _cli_span(match: re.Match[str], text: str) -> tuple[int, int] | None:
    if not _is_sensitive_name(match.group("name")):
        return None
    return _flag_value_span(match)


def _short_span(match: re.Match[str], text: str) -> tuple[int, int] | None:
    return _flag_value_span(match)


def _prose_span(match: re.Match[str], text: str) -> tuple[int, int] | None:
    value = match.group("value")
    if not (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
        return None
    return match.span("value")


def _scrub_spans(
    text: str,
    pattern: re.Pattern[str],
    span_for: Any,
) -> str:
    """Replace each sensitive span with REDACTED. A non-sensitive match does not hide a
    sensitive name inside its own text, so the search resumes one character later."""
    pieces: list[str] = []
    position = 0
    search_from = 0
    while True:
        match = pattern.search(text, search_from)
        if match is None:
            break
        span = span_for(match, text)
        if span is None or span[1] <= span[0]:
            search_from = match.start() + 1
            continue
        start, end = span
        pieces.append(text[position:start])
        pieces.append(REDACTED)
        position = end
        search_from = end
    pieces.append(text[position:])
    return "".join(pieces)


def _scrub_url(match: re.Match[str]) -> str:
    url = match.group(0)
    if any(_is_sensitive_name(name, query=True) for name in _URL_PARAM.findall(url)):
        # A signed or credentialed URL is masked as a whole query: signature and scope go together.
        return re.split(r"[?#]", url, maxsplit=1)[0] + "?" + REDACTED
    return url


def _provider_sub(match: re.Match[str]) -> str:
    if match.group("strong") is not None:
        return REDACTED
    text = match.group(0)
    return REDACTED if any(c.isdigit() for c in text) else text


def _redact_text(text: str) -> str:
    text = _URL_USERINFO.sub(lambda m: m.group(1) + REDACTED + "@", text)
    text = _URL.sub(_scrub_url, text)
    text = _scrub_spans(text, _ASSIGNMENT, _assignment_span)
    text = _scrub_spans(text, _TUPLE_PAIR, _tuple_pair_span)
    text = _scrub_spans(text, _CLI_FLAG, _cli_span)
    text = _scrub_spans(text, _SHORT_FLAG, _short_span)
    text = _scrub_spans(text, _PROSE_SECRET, _prose_span)
    text = _BEARER.sub(lambda m: m.group(1) + " " + REDACTED, text)
    text = _CREDENTIAL_CONTEXT.sub(
        lambda m: m.group(0)[: m.start(1) - m.start(0)] + REDACTED, text
    )
    return _PROVIDER_KEY.sub(_provider_sub, text)


def _cut_point(head: str) -> int:
    """Index just after the last delimiter in ``head``, or 0 when there is none."""
    for index in range(len(head) - 1, -1, -1):
        if head[index] in _DELIMITERS:
            return index + 1
    return 0


def scrub_text(text: Any, *, limit: int = ERROR_TEXT_CHARS) -> str:
    """Best-effort free-text scrub: scrub up to 64 KiB, then truncate to ``limit`` characters.

    A truncated text is cut at a delimiter, so a token cut in half is dropped rather than kept.
    """
    raw = str(text)
    scrubbed = _redact_text(raw[:_TEXT_WINDOW_CHARS])
    windowed = len(raw) > _TEXT_WINDOW_CHARS
    if len(scrubbed) <= limit and not windowed:
        return scrubbed
    keep = limit - len(_TRUNCATED_MARKER)
    head = scrubbed[:keep]
    return head[: _cut_point(head)] + _TRUNCATED_MARKER


def _short(text: str) -> str:
    if len(text) > SHORT_TEXT_CHARS:
        return f"[str:{len(text)} chars]"
    return _redact_text(text)


def _is_secret_shaped_key(text: str) -> bool:
    if _HEX_KEY.fullmatch(text):
        return True
    return (
        bool(_BASE64_KEY.fullmatch(text))
        and any(c.isdigit() for c in text)
        and any(c.isalpha() for c in text)
    )


def _key_text(key: Any) -> str:
    text = str(key)
    if len(text) > MAX_KEY_CHARS:
        return f"[key:{len(text)} chars]"
    if _is_secret_shaped_key(text) or _redact_text(text) != text:
        return REDACTED_KEY
    return text


def _place(container: dict[str, Any], base: str, value: Any) -> None:
    """Store ``value`` under ``base``, or ``base_2``, ``base_3``... when the key is taken."""
    key, index = base, 2
    while key in container:
        key = f"{base}_{index}"
        index += 1
    container[key] = value


# ---- typed values --------------------------------------------------------------------------

def _marker(value: Any) -> str:
    """Type and length of a value whose contents are never emitted."""
    if isinstance(value, str):
        return f"[str:{len(value)} chars]"
    if isinstance(value, Mapping):
        return f"[dict:{len(value)} keys]"
    if isinstance(value, (set, frozenset)):
        return f"[set:{len(value)} items]"
    if isinstance(value, (list, tuple)):
        return f"[{type(value).__name__}:{len(value)} items]"
    if isinstance(value, (bytes, bytearray)):
        return f"[bytes:{len(value)}]"
    if isinstance(value, float):
        return f"[float:{value}]"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"[int:{value.bit_length()} bits]"
    return f"[{type(value).__name__}:object]"


def _is_small_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value.bit_length() <= 64


def _value(value: Any) -> Any:
    """The structured rule for one extra value: keep scalars, scrub short strings, mark the rest."""
    if isinstance(value, SafeText):
        return scrub_text(value, limit=ERROR_TEXT_CHARS)
    if isinstance(value, str):
        return _short(value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if _is_small_int(value) else _marker(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else _marker(value)
    if isinstance(value, os.PathLike):
        return _short(str(value))
    return _marker(value)


# Reserved-field rules. None means "not set" and is kept as None for every field.

def _text_field(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        return _short(str.__str__(value))
    return _marker(value)


def _int_field(value: Any) -> Any:
    if value is None:
        return None
    return value if _is_small_int(value) else _marker(value)


def _number_field(value: Any) -> Any:
    if value is None:
        return None
    if _is_small_int(value):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return _marker(value)


def _error_field(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        return scrub_text(value, limit=ERROR_TEXT_CHARS)
    return _marker(value)


def _sha256_field(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and _SHA256_HEX.fullmatch(str.__str__(value)):
        return str.__str__(value)
    return _marker(value)


def _artifact_entry(item: Any) -> Any:
    if not isinstance(item, Mapping):
        return _marker(item)
    entry: dict[str, Any] = {
        "name": _text_field(item.get("name")),
        "size": _int_field(item.get("size")),
    }
    if "sha256" in item:
        entry["sha256"] = _sha256_field(item["sha256"])
    return entry


def _artifact_list(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        return _marker(value)
    items = list(value)
    entries: list[Any] = [_artifact_entry(item) for item in items[:MAX_LIST_ITEMS]]
    if len(items) > MAX_LIST_ITEMS:
        entries.append(f"[dropped {len(items) - MAX_LIST_ITEMS} items]")
    return entries


def _stage_name(item: Any) -> Any:
    if isinstance(item, str) and len(item) <= STAGE_NAME_CHARS:
        return _redact_text(str.__str__(item))
    return _marker(item)


def _name_list(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        return _marker(value)
    items = list(value)
    names: list[Any] = [_stage_name(item) for item in items[:MAX_STAGE_NAMES]]
    if len(items) > MAX_STAGE_NAMES:
        names.append(f"[dropped {len(items) - MAX_STAGE_NAMES} items]")
    return names


def _usage_map(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        return _marker(value)
    items = list(value.items())
    out: dict[str, Any] = {}
    for key, item in items[:MAX_MAP_ENTRIES]:
        text = _key_text(key)
        stored = REDACTED if _is_sensitive_name(str(key)) else _number_field(item)
        _place(out, text, stored)
    if len(items) > MAX_MAP_ENTRIES:
        out["dropped_entries"] = len(items) - MAX_MAP_ENTRIES
    return out


_RESERVED_RULES: dict[str, Any] = {
    **{name: _text_field for name in (
        "stage", "lane", "status", "operation_id", "error_type", "reason", "caused_by",
    )},
    **{name: _int_field for name in (
        "attempt", "artifact_count", "stage_count", "dropped_fields",
    )},
    **{name: _number_field for name in ("duration_s", "cost_usd")},
    "error": _error_field,
    "usage": _usage_map,
    "artifacts": _artifact_list,
    "stages": _name_list,
}


def _reserved_value(name: str, value: Any) -> Any:
    rule = _RESERVED_RULES.get(name)
    return _marker(value) if rule is None else rule(value)


# ---- records -------------------------------------------------------------------------------

def _build_record(event: str, fields: Mapping[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": _short(str(event)),
    }
    extras: list[tuple[str, Any]] = []
    for key, value in fields.items():
        name = str(key)
        if name in ("ts", "event"):
            name = f"field_{name}"
        if name in RESERVED_FIELDS:
            record[name] = _reserved_value(name, value)
        else:
            extras.append((name, value))
    for name, value in extras[:MAX_EXTRA_FIELDS]:
        stored = REDACTED if _is_sensitive_name(name) else _value(value)
        _place(record, _key_text(name), stored)
    if len(extras) > MAX_EXTRA_FIELDS:
        record["dropped_fields"] = len(extras) - MAX_EXTRA_FIELDS
    return record


def _fit_event(record: dict[str, Any]) -> str:
    """Serialise ``record``. Extras are removed first if it is too large; reserved fields stay."""
    line = json.dumps(record, ensure_ascii=True)
    if len(line) <= MAX_EVENT_BYTES:
        return line
    for key in [k for k in reversed(list(record)) if k not in RESERVED_FIELDS]:
        del record[key]
        line = json.dumps(record, ensure_ascii=True)
        if len(line) <= MAX_EVENT_BYTES:
            return line
    for key in ("usage", "artifacts", "stages", "error"):
        if key in record:
            record[key] = "[dropped]"
            line = json.dumps(record, ensure_ascii=True)
            if len(line) <= MAX_EVENT_BYTES:
                return line
    kept = {key: record[key] for key in _ALWAYS_KEPT if key in record}
    kept["dropped"] = "event too large"
    return json.dumps(kept, ensure_ascii=True)


# ---- writing -------------------------------------------------------------------------------

def emit_event(run_dir: Path, event: str, /, **fields: Any) -> None:
    """Append one structured, redacted JSON line to ``<run_dir>/events.jsonl``.

    Caller fields named ``ts`` or ``event`` are kept under ``field_ts`` / ``field_event``.
    """
    try:
        record = _build_record(event, fields)
        line = _fit_event(record) + "\n"
        path = Path(run_dir) / EVENTS_FILENAME
        with _WRITE_LOCK:
            _append_line(path, line)
    except Exception as exc:  # event output must never change behaviour
        logger.warning("could not write event %r to %s: %s", event, run_dir, exc)


def _append_line(path: Path, line: str) -> None:
    """Append one complete line. A torn earlier line is terminated first; a failed write is
    truncated back to the pre-write size so the file does not keep a partial event."""
    data = line.encode("utf-8")
    with open(path, "a+b", buffering=0) as handle:
        size = handle.seek(0, os.SEEK_END)
        if size and not _ends_with_newline(handle, size):
            data = b"\n" + data  # a previous write died mid-line: start a fresh line
        try:
            _write_bytes(handle, data)
        except BaseException:
            _rollback(handle, size)
            raise


def _ends_with_newline(handle: Any, size: int) -> bool:
    handle.seek(size - 1)
    return handle.read(1) == b"\n"


def _write_bytes(handle: Any, data: bytes) -> None:
    view = memoryview(data)
    while view:  # raw writes may be short; keep going until every byte is out
        view = view[handle.write(view):]


def _rollback(handle: Any, size: int) -> None:
    try:
        handle.truncate(size)
    except OSError as exc:
        # The newline guard on the next append repairs a line that could not be removed.
        logger.warning("could not roll back partial event line: %s", exc)
