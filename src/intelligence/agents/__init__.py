"""Exactly six specialized agent factories; no supervisor and no free chat."""

from .creative_director import build_creative_director
from .factory import build_agent
from .qa import build_qa
from .registry import AGENT_IDS, AGENT_SPECS, AgentSpec, get_spec
from .research import build_research
from .script import build_script
from .strategy import build_strategy
from .video_editor import build_video_editor

__all__ = [
    "AGENT_IDS",
    "AGENT_SPECS",
    "AgentSpec",
    "build_agent",
    "build_creative_director",
    "build_qa",
    "build_research",
    "build_script",
    "build_strategy",
    "build_video_editor",
    "get_spec",
]
