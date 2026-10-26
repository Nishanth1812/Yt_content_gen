"""ClipNova AI commentary — spoken reaction/breakdown scripts for gaming clips.

Generates a short spoken script per highlight, choosing a hype "reaction"
tone for high-energy moments and an "informative" breakdown otherwise.
Uses the shared OpenRouter → Gemini chain when a key is present and falls
back to deterministic templates so the pipeline still runs offline.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from pipeline.artifacts import atomic_write_json
from pipeline.clipnova.highlights import HighlightWindow
from pipeline.clipnova.models import ClipSource


@dataclass(frozen=True)
class CommentaryScript:
    """A spoken commentary script for a single highlight."""

    clip_id: str
    text: str
    tone: str
    provider: str = "template"

    @property
    def estimated_duration(self) -> float:
        """Rough spoken duration in seconds (~3 words per second)."""
        return max(2.0, len(self.text.split()) / 3.0)


_REACTION_TEMPLATES = [
    "OH MY GOD! Did you see that?! That was absolutely insane! {title} just pulled off the most clutch play of the year and I can't even breathe right now!",
    "No way. NO WAY. That actually just happened in {game}! {title} is on another level right now and this is the craziest thing I've ever seen!",
    "That was UNREAL! {title} just made the play of a lifetime in {game}! My heart is literally pounding watching this!",
]

_INFORMATIVE_TEMPLATES = [
    "So here's what just happened in {game}: {title}. The timing, the precision — this is why these moments are so impressive. Watch the setup, then the payoff. Absolutely textbook.",
    "Let's break down this {game} moment from {title}. The positioning, the decision-making, the execution — every piece had to be perfect, and it all came together right here.",
]


def _fallback_script(
    source: ClipSource,
    highlight: HighlightWindow,
    tone: str,
) -> str:
    """Deterministic offline script when no AI provider is configured."""
    title = source.title or f"{source.clip_id} clip"
    game = source.game or "the game"
    templates = _REACTION_TEMPLATES if tone == "reaction" else _INFORMATIVE_TEMPLATES
    template = templates[hash(source.clip_id) % len(templates)]
    return template.format(title=title, game=game)


def _choose_tone(highlight: HighlightWindow, energy_threshold: float) -> str:
    """Pick a hype 'reaction' tone for high-energy moments, 'informative' else."""
    return "reaction" if highlight.energy_score >= energy_threshold else "informative"


def _build_prompt(
    source: ClipSource,
    highlight: HighlightWindow,
    tone: str,
) -> str:
    title = source.title or source.clip_id
    game = source.game or "unknown"

    tone_guide = (
        "EXCITED, hype reaction-commentary with energy — short punchy sentences, "
        "exclamation-heavy, like a streamer reacting to an insane play."
        if tone == "reaction"
        else "calm, informative breakdown — explain what happened, why it was "
        "impressive, and the key details."
    )

    return (
        f"Write a short spoken YouTube Shorts commentary script (~15-25 seconds, "
        f"40-80 words) for a gaming clip titled '{title}' from {game}.\n"
        f"Tone: {tone_guide}\n"
        f"Return ONLY the spoken script text with no quotes, labels, or emojis."
    )


def generate_commentary_script(
    source: ClipSource,
    highlight: HighlightWindow,
    energy_threshold: float = 1.5,
    provider: str = "openrouter",
) -> CommentaryScript:
    """Generate a spoken commentary script for one highlight.

    Tries the shared AI text chain when the relevant API key is present,
    otherwise returns a deterministic template-based script.
    """
    tone = _choose_tone(highlight, energy_threshold)

    if provider == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("GEMINI_API_KEY")
    else:
        api_key = os.getenv("GROQ_API_KEY")

    if api_key:
        try:
            from core.gemini_client import generate_gemini_text

            text = generate_gemini_text(
                api_key,
                _build_prompt(source, highlight, tone),
                max_output_tokens=200,
            ).strip()
            text = text.strip("\"'` ")
            if text:
                return CommentaryScript(
                    clip_id=source.clip_id,
                    text=text,
                    tone=tone,
                    provider="ai",
                )
        except Exception as exc:
            print(f"      Warning: Commentary AI failed ({exc}); using template")

    return CommentaryScript(
        clip_id=source.clip_id,
        text=_fallback_script(source, highlight, tone),
        tone=tone,
        provider="template",
    )


def save_commentary(script: CommentaryScript, output_path: Path) -> None:
    """Save a commentary script to a JSON file atomically."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        output_path,
        {
            "clip_id": script.clip_id,
            "text": script.text,
            "tone": script.tone,
            "provider": script.provider,
            "estimated_duration": script.estimated_duration,
        },
    )
