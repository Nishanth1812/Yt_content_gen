"""Load versioned, agent-specific instructions from a confined directory."""

from __future__ import annotations

import re
from pathlib import Path

INSTRUCTION_ROOT = Path(__file__).resolve().parent
INSTRUCTION_VERSION = "v1"

_AGENT_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_VERSION = re.compile(r"^v\d+$")


def load_versioned_instructions(
    agent_id: str, version: str = INSTRUCTION_VERSION
) -> str:
    if not _AGENT_ID.fullmatch(agent_id):
        raise ValueError(f"invalid agent id: {agent_id!r}")
    if not _VERSION.fullmatch(version):
        raise ValueError(f"invalid instruction version: {version!r}")
    path = INSTRUCTION_ROOT / agent_id / f"{version}.md"
    if not path.is_file():
        raise ValueError(f"instructions not found: {agent_id}/{version}")
    return path.read_text(encoding="utf-8")
