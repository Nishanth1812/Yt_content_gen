"""Fixed-component Remotion preview launcher.

This runs only the checked-in JSON-driven composition and never accepts a source
file, shell command, or final-render operation. It is not an OS/network sandbox;
do not expose it to the video-editor agent until a restricted worker is available.

Scope note: production rendering stays on FFmpeg. Remotion is not expanded until it
supports clips, transitions and the brand typography the FFmpeg lanes already ship.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

RENDER_TIMEOUT_SECONDS = 300
MAX_PROPS_BYTES = 1024 * 1024
MAX_CAPTURE_BYTES = 16 * 1024
_CAPTURE_CHUNK_BYTES = 8192


class RemotionRenderError(RuntimeError):
    """The fixed local Remotion preview operation did not complete."""


@dataclass(frozen=True)
class RemotionResult:
    status: Literal["complete"]
    operation: Literal["still", "preview"]
    output_path: Path
    stdout: str
    stderr: str


def _inside_workspace(path: str | Path, root: Path, *, allow_missing: bool) -> Path:
    candidate = Path(path).expanduser()
    resolved = candidate.resolve(strict=False)
    try:
        relative = resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"renderer path is outside the production workspace: {candidate}") from exc

    cursor = root
    for component in relative.parts:
        cursor = cursor / component
        try:
            info = cursor.lstat()
        except FileNotFoundError:
            if allow_missing:
                continue
            raise
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise ValueError(f"renderer paths cannot use symlinks or reparse points: {cursor}")
    return resolved


def _read_tail(pipe, output: bytearray) -> None:
    while chunk := pipe.read(_CAPTURE_CHUNK_BYTES):
        output.extend(chunk)
        if len(output) > MAX_CAPTURE_BYTES:
            del output[:len(output) - MAX_CAPTURE_BYTES]


def _child_environment() -> dict[str, str]:
    # The worker receives only runtime path variables. API keys, tokens, NODE_OPTIONS,
    # proxy configuration and arbitrary host application variables are omitted.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env["REMOTION_TELEMETRY_DISABLED"] = "1"
    return env


def _remotion_root() -> Path:
    """The checked-in Remotion project whose locally installed CLI may run."""
    return Path(__file__).resolve().parents[2] / "remotion"


def _local_cli(remotion_root: Path) -> Path:
    """The locally installed Remotion CLI, or a fail-closed error when absent."""
    cli = remotion_root / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    if not cli.is_file():
        raise RemotionRenderError("local Remotion CLI is not installed; run npm ci in remotion/")
    return cli


def render_remotion(
    operation: Literal["still", "preview"],
    *,
    workspace: str | Path,
    props_path: str | Path,
    output_path: str | Path,
) -> RemotionResult:
    """Run a still or half-scale preview of SideplotVertical from bounded JSON props."""
    if operation not in {"still", "preview"}:
        raise ValueError("Remotion operation must be 'still' or 'preview'")

    root = Path(workspace).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("production workspace must be a directory")
    props = _inside_workspace(props_path, root, allow_missing=False)
    if not props.is_file() or props.stat().st_size > MAX_PROPS_BYTES:
        raise ValueError("Remotion props must be a bounded JSON file")
    try:
        parsed_props = json.loads(props.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Remotion props are not readable JSON") from exc
    if not isinstance(parsed_props, dict):
        raise ValueError("Remotion props must be a JSON object")

    output = _inside_workspace(output_path, root, allow_missing=True)
    expected_suffix = ".png" if operation == "still" else ".mp4"
    if output.suffix.lower() != expected_suffix:
        raise ValueError(f"{operation} output must use the {expected_suffix} extension")
    if output.exists():
        raise FileExistsError(f"refusing to overwrite renderer output: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output = _inside_workspace(output, root, allow_missing=True)

    remotion_root = _remotion_root()
    cli = _local_cli(remotion_root)
    node = shutil.which("node")
    if not node:
        raise RemotionRenderError("Node.js is not available on PATH")

    if operation == "still":
        command = [
            node, str(cli), "still", "SideplotVertical", str(output),
            f"--props={props}", "--frame=0", "--is-production=false",
        ]
    else:
        command = [
            node, str(cli), "render", "SideplotVertical", str(output),
            f"--props={props}", "--scale=0.5", "--is-production=false",
        ]

    try:
        process = subprocess.Popen(
            command,
            cwd=remotion_root,
            env=_child_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except OSError as exc:
        raise RemotionRenderError(f"could not start the local Remotion process: {exc}") from exc

    stdout_tail = bytearray()
    stderr_tail = bytearray()
    readers = [
        threading.Thread(target=_read_tail, args=(process.stdout, stdout_tail), daemon=True),
        threading.Thread(target=_read_tail, args=(process.stderr, stderr_tail), daemon=True),
    ]
    for reader in readers:
        reader.start()
    try:
        return_code = process.wait(timeout=RENDER_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        process.wait()
        for reader in readers:
            reader.join()
        raise RemotionRenderError("Remotion preview timed out after 300 seconds") from exc
    for reader in readers:
        reader.join()

    stdout = stdout_tail.decode("utf-8", errors="replace")
    stderr = stderr_tail.decode("utf-8", errors="replace")
    if return_code != 0:
        raise RemotionRenderError(f"Remotion {operation} failed (exit {return_code}): {stderr[-4000:]}")
    if not output.is_file() or output.is_symlink():
        raise RemotionRenderError("Remotion reported success without creating the requested output")
    return RemotionResult("complete", operation, output, stdout, stderr)
