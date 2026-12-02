"""
PlotFlicks Pipeline - Professional YouTube Shorts Generator
Generates high-quality horror micro-content with cinematic production values.
Enhanced with Fish Audio narration, AI-powered scripts, and multi-asset editing.
"""
import sys
import re
import random
import os
import argparse
import json
import time
import uuid
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path

from core.constraints import CONSTRAINTS
from core.archetypes import ARCHETYPES
from core.config import PipelineConfig
from pipeline.artifacts import (
    ContentLayout,
    RunManifest,
    atomic_write_json,
    atomic_write_text,
    slugify,
)
from pipeline.quality_validator import validate_output, validate_story_content
from pipeline.run_state import (
    deserialize_story,
    deserialize_visual_result,
    serialize_story,
    serialize_visual_result,
)
from pipeline.viral_strategy import format_audit, select_best_story


class _TrackValueAction(argparse.Action):
    """Argparse action that records whether an option was explicitly supplied."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, f"_{self.dest}_explicit", True)


def _generate_visual_queries(
    story,
    archetype_name: str,
    trend_topic: str | None = None,
) -> list[str]:
    """Generate topic-relevant Pexels search queries from story content."""
    category = getattr(story, 'content_category', 'mystery')
    script = getattr(story, 'voice_script', '') or ''
    mood = getattr(story, 'mood', getattr(story, 'music_mood', ''))

    # Category → base search queries for relevant visuals
    category_queries = {
        "mystery":                 ["dark alley", "mysterious figure", "foggy night", "abandoned building"],
        "reddit_story":            ["person typing", "bedroom night", "city street night", "dark apartment"],
        "psychology":              ["mirror reflection", "person silhouette", "dark street", "crowd walking"],
        "shock":                   ["dark basement", "abandoned house", "lightning storm", "eerie hallway"],
        "controversy":             ["university campus", "city crowd", "office building", "lecture hall"],
        "social_commentary":       ["city street", "modern building", "crowd walking", "empty sidewalk"],
        "motivation":              ["person running", "sunrise mountain", "office worker", "gym workout"],
        "unbelievable":            ["abandoned building", "empty highway", "night sky", "storm clouds"],
        "conspiracy":              ["surveillance camera", "dark hallway", "government building", "newspaper"],
        "creepy_story":            ["empty house", "dark bedroom", "creepy stairs", "basement door"],
    }

    category_queries_list = list(
        category_queries.get(category, ["dark atmosphere", "moody landscape"])
    )
    clean_trend = " ".join(
        str(trend_topic or getattr(story, "trend_topic", "") or "").split()
    ).strip()
    performance_plan = getattr(story, "performance_plan", None)
    performance_queries: list[str] = []
    for beat in getattr(performance_plan, "visual_beats", ()) or ():
        if not isinstance(beat, dict):
            continue
        query = " ".join(str(beat.get("query", "")).split()).strip()
        if query and query.lower() not in {item.lower() for item in performance_queries}:
            performance_queries.append(query)
    if performance_queries:
        queries = performance_queries + ([clean_trend] if clean_trend else []) + category_queries_list
    else:
        queries = category_queries_list

    if clean_trend and not performance_queries:
        # The exact selected trend leads visual search so assets match the
        # subject rather than only matching a broad category mood.
        queries.insert(0, clean_trend)

    # Extract meaningful capitalized nouns from script as topic keywords
    topic_words = re.findall(r'\b[A-Z][a-z]{3,}\b', script)
    stop_words = {'There', 'Their', 'About', 'Would', 'Could', 'Should',
                  'After', 'Before', 'Where', 'What', 'When', 'That',
                  'They', 'This', 'With', 'Your', 'Have', 'Been', 'Were'}
    topic_words = [w for w in topic_words if w not in stop_words]
    if topic_words:
        main_topic = max(set(topic_words), key=topic_words.count)
        # Keep the selected viral topic as the first query. Script-derived
        # nouns are useful refinements, but must never displace the trend lock.
        if performance_queries:
            queries.append(main_topic.lower())
        else:
            queries.insert(1 if clean_trend else 0, main_topic.lower())

    # Mood-based refinement
    mood_cues = {
        "tense":      "dark atmosphere",
        "brooding":   "somber moody",
        "high_energy":"action dramatic",
        "uplifting":  "hopeful inspiring",
    }
    if mood in mood_cues:
        queries.append(mood_cues[mood])

    deduped: list[str] = []
    seen: set[str] = set()
    for query in queries:
        normalized = query.strip().lower()
        if normalized and normalized not in seen:
            deduped.append(query)
            seen.add(normalized)
    return deduped[:5]


def _story_trend_topic(story, fallback: str | None = None) -> str:
    """Return the candidate-selected trend, falling back for legacy stories."""
    return " ".join(
        str(getattr(story, "trend_topic", "") or fallback or "").split()
    ).strip()


def clamp_thumbnail_timestamp(duration: float, timestamp: float) -> float:
    """Return a safe frame timestamp, leaving a small margin before EOF."""
    duration = max(0.0, float(duration or 0.0))
    if duration <= 0.0:
        return 0.0
    return max(0.0, min(float(timestamp or 0.0), max(0.0, duration - 0.05)))


def _surreal_visual_bed_path(
    run_id: str | None,
    output_dir: str | Path | None,
) -> Path:
    """Per-run intermediate path for the procedural surreal visual bed.

    The bed is a per-run intermediate, never a permanent shared cache entry.
    When a run's own asset directory is available the bed lives inside it,
    keyed by the run id so parallel renders can never collide. Otherwise it
    falls back to the shared cache dir with a per-call unique name.
    """
    target_dir = Path(output_dir or PipelineConfig.cache_dir)
    if run_id:
        bed_name = f"surreal_visual_bed_{run_id}.mp4"
    else:
        bed_name = f"surreal_visual_bed_{uuid.uuid4().hex}.mp4"
    return target_dir / bed_name


def get_visual_clips(
    archetype_name: str,
    script: str,
    duration: float,
    use_multi_asset: bool = True,
    story=None,
    trend_topic: str | None = None,
    output_dir: str | Path | None = None,
    audio_timeline=None,
    run_id: str | None = None,
    bake_captions: bool = True,
):
    """Select visual assets for the story, downloading topic-relevant ones first."""
    if story and getattr(story, "visual_mode", "stock") in {"surreal_dreamscape", "animated_fruit"}:
        from pipeline.surreal_visuals import render_surreal_video

        target_path = _surreal_visual_bed_path(run_id, output_dir)
        print("      Using original procedural surreal visual world")
        return (
            render_surreal_video(
                story,
                target_path,
                size=tuple(getattr(PipelineConfig, "target_resolution", (1080, 1920))),
                fps=int(getattr(PipelineConfig, "target_fps", 30)),
                audio_timeline=audio_timeline,
                bake_captions=bake_captions,
            ),
            False,
        )

    from pipeline.asset_manager import AssetManager
    asset_manager = AssetManager()
    asset_manager.scan_and_index()

    # ── Download topic-relevant visuals into the shared pool ──────────────
    if story:
        visual_queries = _generate_visual_queries(story, archetype_name, trend_topic)
        if visual_queries:
            try:
                from dotenv import load_dotenv
                load_dotenv()
                pexels_key = os.getenv("PEXELS_API_KEY")
                if pexels_key and "your_pexels_api_key" not in pexels_key:
                    dl_count = asset_manager.download_topic_visuals(
                        pexels_key, visual_queries, max_total=6,
                    )
                    if dl_count > 0:
                        print(f"      ✓ Downloaded {dl_count} topic-relevant visuals")
            except Exception as e:
                print(f"      Warning: Topic visual download skipped: {e}")

    # ── Multi-asset selection ─────────────────────────────────────────────
    if use_multi_asset:
        from pipeline.advanced_visual_assembler import AdvancedAssetSelector
        selector = AdvancedAssetSelector(asset_manager)
        clips = selector.select_clips_for_script(
            script, archetype_name, duration,
            num_segments=PipelineConfig.num_clip_segments
        )
        if clips:
            return clips, True

    # ── Single-asset fallback ────────────────────────────────────────────
    visual_path = asset_manager.select_visual_for_script(script, archetype_name)
    return visual_path, False


# ---------------------------------------------------------------------------
# Production lane helpers
#
# These live at module level (not inside ``main``) so the integration tests can
# drive the measured alignment → caption → shot-plan path without rendering a
# whole video.
# ---------------------------------------------------------------------------

USED_CONCEPTS_FILE = "used_concepts.json"


def _mapping_items(payload):
    """Return the concept list from a list or ``{"concepts": [...]}`` payload."""
    if isinstance(payload, dict):
        payload = payload.get("concepts", [])
    if not isinstance(payload, (list, tuple)):
        return []
    return [str(item).strip() for item in payload if str(item or "").strip()]


def used_concept_paths(scripts_dir, layout) -> list[Path]:
    """The run-local and global concept stores, in write order."""
    paths = [Path(scripts_dir) / USED_CONCEPTS_FILE]
    global_path = Path(getattr(layout, "scripts_root", "")) / USED_CONCEPTS_FILE
    if str(global_path) not in {str(path) for path in paths}:
        paths.append(global_path)
    return paths


def load_used_concepts(paths) -> list[str]:
    """Read concept strings from every store, preserving first-seen order."""
    concepts: list[str] = []
    seen: set[str] = set()
    for path in paths:
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError):
            continue
        for concept in _mapping_items(payload):
            key = concept.casefold()
            if key not in seen:
                seen.add(key)
                concepts.append(concept)
    return concepts


def remember_used_concepts(concepts, paths) -> list[str]:
    """Append concepts to each store and return the merged, deduped list."""
    additions = [str(item).strip() for item in concepts if str(item or "").strip()]
    merged = load_used_concepts(paths)
    seen = {item.casefold() for item in merged}
    for concept in additions:
        if concept.casefold() not in seen:
            seen.add(concept.casefold())
            merged.append(concept)
    for path in paths:
        try:
            atomic_write_json(Path(path), {"concepts": merged})
        except OSError as error:
            print(f"      Warning: could not persist used concepts: {error}")
    return merged


def on_screen_hook(story) -> str:
    """The burned-in hook, falling back to the spoken hook for legacy stories."""
    hook = " ".join(str(getattr(story, "on_screen_hook", "") or "").split())
    return hook or " ".join(str(getattr(story, "hook_line", "") or "").split())


#: How many research-engine slots to try for each candidate the caller asked
#: for. The engine makes one LLM call per slot and the free models are
#: stochastic, so a single draw often fails a hard gate for a reason another
#: draw would not.
RESEARCH_ENGINE_SLOT_MULTIPLIER = 3


def generate_story_engine_candidates(
    archetype,
    constraints,
    trends,
    count: int,
    provider: str,
    used_concepts=(),
):
    """Research-engine candidates converted to ``StoryOutput`` + pre-validated.

    Returns ``(stories, rejected)``. A contract that fails the engine's own hard
    gates, or the pipeline's content gates after conversion, is reported in
    ``rejected`` instead of being handed to the scorer.
    """
    from pipeline.story_engine import contract_to_story_output, generate_candidates

    stories = []
    rejected: list[dict] = []
    # The engine makes one LLM call per candidate and the free models are
    # stochastic: a single candidate often fails a hard gate for a reason
    # that a different draw would not. Ask for more slots than the caller
    # needs so a run has a real chance of landing one that passes.
    slots = max(int(count), 1) * RESEARCH_ENGINE_SLOT_MULTIPLIER
    candidates = generate_candidates(
        archetype,
        list(trends or ()),
        count=slots,
        provider=provider,
        constraints=constraints,
        used_concepts=list(used_concepts or ()),
    )
    for candidate in candidates:
        contract = candidate.contract
        rank = len(stories) + len(rejected) + 1
        if not candidate.quality.passed:
            rejected.append(
                {
                    "rank": rank,
                    "hook": contract.hook,
                    "reason": "; ".join(candidate.quality.errors[:3])
                    or "contract failed its hard gates",
                    "source": "research-engine",
                }
            )
            continue
        try:
            story = contract_to_story_output(
                contract,
                archetype,
                constraints,
                # The plan's assigned topic rides on the candidate; without it
                # the story would claim no trend and every later gate would
                # fall back to the run's primary trend for all candidates.
                # Pass None (not "") for a legacy candidate: contract_to_story_output
                # treats None as "no topic supplied" and falls back to the
                # documented constraints.trend_topic, whereas "" is an explicit
                # empty topic that silently bypasses that fallback. StoryCandidate
                # defaults .trend to "", so the empty value must be normalised.
                trend_topic=(getattr(candidate, "trend", None) or None),
                contract_score=candidate.score,
            )
        except (TypeError, ValueError) as error:
            rejected.append(
                {
                    "rank": rank,
                    "hook": contract.hook,
                    "reason": f"contract conversion failed: {error}",
                    "source": "research-engine",
                }
            )
            continue
        result = validate_story_content(story, constraints)
        if result.passed:
            # The craft score is attached by the conversion bridge above. It
            # is a last tie-breaker only (see _reselect_with_craft_tiebreak);
            # stories from other lanes simply have no such attribute.
            stories.append(story)
        else:
            rejected.append(
                {
                    "rank": rank,
                    "hook": contract.hook,
                    "reason": result.reason,
                    "source": "research-engine",
                }
            )
    return stories, rejected


def _reselect_with_craft_tiebreak(scored_candidates):
    """Re-order already-scored candidates with the contract craft score last.

    ``select_best_story`` owns the established ranking: trend alignment first,
    then the viral score. Both stay in front here, so a better craft score can
    only separate candidates the existing ranking already considers tied.
    Stories without a research-engine score fall back to 0.0, which leaves
    template and legacy lanes exactly where they were.

    Returns ``(best_story, best_audit, ordered_candidates)``.
    """
    if not scored_candidates:
        raise ValueError("No scored candidates to re-select")

    def rank(item):
        story, audit = item
        return (
            float(audit.metrics.get("trend_alignment", 1.0)),
            float(audit.score),
            float(getattr(story, "contract_score", 0.0) or 0.0),
        )

    ordered = sorted(scored_candidates, key=rank, reverse=True)
    return ordered[0][0], ordered[0][1], ordered


def _alignment_tokens(alignment) -> list:
    """Word dicts from a ``WordAlignment``, its ``to_dict()`` form, or ``None``."""
    raw = getattr(alignment, "words", None)
    if raw is None and isinstance(alignment, dict):
        raw = alignment.get("words")
    return list(raw or ())


def _word_values(item) -> tuple[str, float, float]:
    if isinstance(item, dict):
        text, start, end = item.get("text", ""), item.get("start", 0.0), item.get("end", 0.0)
    else:
        text = getattr(item, "text", "")
        start, end = getattr(item, "start", 0.0), getattr(item, "end", 0.0)
    text = " ".join(str(text or "").split())
    try:
        start, end = max(0.0, float(start)), float(end)
    except (TypeError, ValueError):
        return "", 0.0, 0.0
    return text, start, end


def _estimated_word_timings(subtitles) -> list:
    """Evenly spaced timings from legacy ``subtitle_script`` entries."""
    from pipeline.design_system import WordTiming

    timings = []
    for item in subtitles or ():
        try:
            text, start, end = item
            start, end = max(0.0, float(start)), float(end)
        except (TypeError, ValueError):
            continue
        words = str(text or "").split()
        if not words or end <= start:
            continue
        step = (end - start) / len(words)
        for index, word in enumerate(words):
            word_start = start + index * step
            timings.append(WordTiming(word, word_start, word_start + step))
    return timings


def _hook_audio_end(story, timings) -> float:
    """When the spoken hook line finishes, measured from the aligned words."""
    if not timings:
        return 0.0
    tokens = [
        re.sub(r"[^\w'-]+", "", word).casefold()
        for word in str(getattr(story, "hook_line", "") or "").split()
    ]
    tokens = [token for token in tokens if token]
    if not tokens:
        return 0.0
    spoken = [re.sub(r"[^\w'-]+", "", timing.text).casefold() for timing in timings]
    matched = 0
    for index, token in enumerate(spoken):
        if matched < len(tokens) and token == tokens[matched]:
            matched += 1
            if matched == len(tokens):
                return float(timings[index].end)
        elif matched:
            break
    return float(timings[min(len(tokens), len(timings)) - 1].end)


def build_caption_artifact(story, alignment, theme, ass_path) -> dict:
    """Alignment → caption cards → ASS track, plus the facts QA needs.

    The measured word stream is the source of truth for caption timing. Only
    when it is missing (e.g. resumed legacy audio) does the script fall back to
    evenly spaced timings derived from ``story.subtitle_script``; the artifact
    records which path was used.
    """
    from pipeline.design_system import (
        WordTiming,
        card_block_height,
        chunk_words,
        write_ass,
    )

    style = theme.caption
    timings = []
    for item in _alignment_tokens(alignment):
        text, start, end = _word_values(item)
        if text and end > start:
            timings.append((start, text, end))
    timings.sort(key=lambda entry: entry[0])

    measured = bool(timings)
    word_timings = [WordTiming(text, start, end) for start, text, end in timings]
    if not word_timings:
        word_timings = _estimated_word_timings(getattr(story, "subtitle_script", ()))

    cards = chunk_words(word_timings, style)
    hook_text = on_screen_hook(story)
    write_ass(cards, ass_path, theme=theme, hook_text=hook_text)
    return {
        "ass_path": str(ass_path),
        "cards": cards,
        "captions": [
            (card.text, round(float(card.start), 3), round(float(card.end), 3))
            for card in cards
        ],
        "measured": measured,
        "caption_count": len(cards),
        "hook_text": hook_text,
        "hook_end": _hook_audio_end(story, word_timings),
        "caption_style": {
            "block_centre_y": int(style.block_center_y),
            "block_height": int(card_block_height(style, 2)),
            "max_height": int(style.max_height),
            "left_x": int(theme.safe_area.left),
            "right_x": int(theme.safe_area.left + 840),
        },
    }


def asset_paths_from_visual_result(visual_result, is_multi_asset: bool) -> list[str]:
    """Asset paths (strings) from the selector's clips or single path."""
    items = visual_result if isinstance(visual_result, (list, tuple)) else [visual_result]
    paths: list[str] = []
    for item in items:
        path = getattr(item, "path", item)
        text = str(path or "").strip()
        if text and text != "None":
            paths.append(text)
    return paths


def build_production_shot_plan(
    story,
    alignment,
    assets,
    duration: float,
    *,
    width: int,
    height: int,
    fps: int,
    theme,
    sequential_asset: bool = False,
):
    """Measured shot plan that must be contiguous before it reaches the renderer."""
    from pipeline.shot_planner import build_shot_plan

    plan = build_shot_plan(
        alignment,
        story,
        asset_paths_from_visual_result(assets, False),
        float(duration),
        fps=int(fps),
        width=int(width),
        height=int(height),
        theme=theme,
        sequential_asset=sequential_asset,
    )
    problems = plan.validate()
    if problems:
        raise RuntimeError("shot plan is invalid: " + "; ".join(problems))
    return plan


def run_delivery_qa(
    *,
    video_path,
    audio_path,
    shot_plan,
    caption_artifact,
    audio_stages,
    story,
    constraints,
    audio_duration,
    width,
    height,
    fps,
):
    """Run production QA against the delivered file and the exact artifacts.

    The context is built only from measured values: the plan the renderer used,
    the cards that produced the ASS track, the word alignment, loudness and
    drift from the audio stage. Nothing is estimated for the gates.
    """
    from pipeline.qa.production_qa import QaContext, run_production_qa

    caption_entries = (
        caption_artifact["captions"]
        if caption_artifact is not None
        else list(getattr(story, "subtitle_script", ()) or ())
    )
    context = QaContext(
        video_path=str(video_path),
        audio_path=str(audio_path),
        shot_plan=shot_plan.to_dict() if shot_plan is not None else None,
        captions=caption_entries,
        alignment=audio_stages.get("alignment"),
        loudness=audio_stages.get("loudness"),
        drift=audio_stages.get("drift"),
        script=story.voice_script,
        on_screen_hook=(
            (caption_artifact or {}).get("hook_text") or on_screen_hook(story)
        ),
        hook_audio_end=float((caption_artifact or {}).get("hook_end") or 0.0),
        target_duration=float(audio_duration),
        min_duration=float(getattr(constraints, "min_duration", 15)),
        max_duration=float(getattr(constraints, "max_duration", 60)),
        frame_rate=int(fps),
        width=int(width),
        height=int(height),
        caption_style=(caption_artifact or {}).get("caption_style"),
    )
    return run_production_qa(context)


def extract_thumbnail(
    video_path: str,
    output_path: str,
    timestamp: float = 0.0,
) -> str:
    """Extract the first video frame as the thumbnail.

    The first frame already has the viral text overlay rendered into the video
    (see create_hook_text_overlay in the visual assembler), so this just
    enhances contrast/saturation and saves — no re-text needed.

    Args:
        video_path: Path to the rendered video.
        output_path: Where to save the JPEG thumbnail.

    Returns:
        Path to the saved thumbnail, or None on failure.
    """
    try:
        try:
            from moviepy.editor import VideoFileClip
        except ImportError:
            # MoviePy 2 exposes this at the package root. The renderer itself
            # remains pinned to MoviePy 1.x until its method API is migrated.
            from moviepy import VideoFileClip
        from PIL import Image, ImageEnhance, ImageFilter

        clip = VideoFileClip(video_path)
        frame = clip.get_frame(clamp_thumbnail_timestamp(clip.duration, timestamp))
        clip.close()

        img = Image.fromarray(frame).convert("RGB")

        img = ImageEnhance.Contrast(img).enhance(1.20)
        img = ImageEnhance.Color(img).enhance(1.10)
        img = img.filter(ImageFilter.SHARPEN)

        img.save(output_path, "JPEG", quality=95, optimize=True)
        return output_path

    except Exception as e:
        print(f"      Warning: Could not extract thumbnail: {e}")
        return None


def print_banner():
    """Print stylish pipeline banner."""
    print()
    print("╔" + "═" * 50 + "╗")
    print("║" + " PlotFlicks Pipeline v7.0 ".center(50) + "║")
    print("║" + " YouTube Shorts Generator (15-60s) ".center(50) + "║")
    print("╚" + "═" * 50 + "╝")
    print()


def run_clipnova(
    clip_list_path: Path | None,
    content_root: str | Path | None = None,
    resume_run_id: str | None = None,
) -> int:
    """Run the complete ClipNova pipeline: discover/download → stage → generate.

    Generates viral vertical clips only; it never uploads anything. When
    ``clip_list_path`` is None, trending gaming clips are auto-discovered.
    Pass ``resume_run_id`` to resume a prior run's completed stages.
    """
    from pipeline.clipnova.runner import run_clipnova_complete

    result = run_clipnova_complete(
        clip_list_path=clip_list_path,
        content_root=content_root or PipelineConfig.content_root,
        resume_run_id=resume_run_id,
    )
    if result.success:
        print(f"      Output: {result.final_videos_dir}")
        return 0
    print("      [ERROR] No clips were rendered.")
    return 1


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PlotFlicks content generator")
    parser.add_argument(
        "--mode",
        choices=("shorts", "clipnova"),
        default="shorts",
        help="Pipeline mode (default: shorts)",
    )
    parser.add_argument(
        "--urls",
        type=Path,
        default=None,
        help="Optional ClipNova clip URL list file, one URL per line. "
        "When omitted, trending gaming clips are auto-discovered.",
    )
    parser.add_argument(
        "--candidates",
        type=int,
        default=None,
        help="Story candidates to generate and score",
    )
    parser.add_argument(
        "--archetype",
        type=str,
        default=None,
        action=_TrackValueAction,
        help="Exact archetype name to generate",
    )
    parser.add_argument(
        "--content-lane",
        choices=("surreal", "legacy"),
        default="surreal",
        action=_TrackValueAction,
        help=(
            "Content identity for the Shorts generator (default: surreal). "
            "Use legacy to keep trend-driven stock-footage categories."
        ),
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Resume a prior run by RUN_ID",
    )
    parser.add_argument(
        "--legacy-render",
        action="store_true",
        help=(
            "Render with the legacy assemblers (captions baked by the visual "
            "assembler) instead of the measured shot-plan FFmpeg renderer"
        ),
    )
    parser.add_argument(
        "--qa-warn",
        action="store_true",
        help=(
            "Record production QA failures as warnings instead of failing the "
            "run (overrides PipelineConfig.qa_strict)"
        ),
    )
    parser.add_argument(
        "--brief",
        type=Path,
        default=None,
        help="Generate one branded social video from a JSON brief",
    )
    return parser


def print_output_locations(config):
    from core.paths import output_root
    print(f"Workspace root: {config.content_root}")
    print(f"Final videos directory: {config.final_videos_dir}")
    print(f"Export root: {output_root()}")


def _verdict(gate_id: str, passed: bool, message: str, evidence: dict | None = None):
    """A QA verdict the caller has already measured, recorded as a gate result."""
    from pipeline.qa.gates import GateResult, Status

    return GateResult(gate_id, Status.PASS if passed else Status.FAIL, message,
                      dict(evidence or {}), not passed)


def _replay_gate(result):
    """A gate that returns a verdict measured earlier, so run_gates records it with the others."""
    def replay(ctx):
        return result
    return replay


def invalidate_shorts_qa_report(short_dir) -> None:
    """Remove the QA verdict of an earlier attempt before this run's gates start.

    If the file cannot be removed it is replaced with a blocking report. If that
    also fails, RuntimeError: the caller must stop and must not queue.
    """
    from pipeline.qa.gates import GateResult, QaReport, Status

    path = Path(short_dir) / "qa_report.json"
    try:
        path.unlink(missing_ok=True)
        return
    except OSError as unlink_error:
        blocking = QaReport("qa_invalidated", "shorts", [GateResult(
            "invalidated", Status.ERROR,
            f"stale QA report could not be removed: {unlink_error}", {}, True)],
            datetime.utcnow().isoformat())
    try:
        blocking.write(path)
    except OSError as write_error:
        raise RuntimeError(f"cannot invalidate stale QA report: {write_error}") from write_error


def _shorts_deliverables_gate(deliverables):
    """Gate factory: records every file shipped with the video (size and SHA-256).

    A missing, empty or non-JPEG ``.jpg`` raises, so run_gates records a blocking ERROR.
    """
    from pipeline.qa.admission import record_deliverables
    from pipeline.qa.gates import GateResult, Status

    def gate(ctx):
        records = record_deliverables(deliverables)
        return GateResult("deliverables", Status.PASS, "deliverables recorded", {"deliverables": records}, False)

    return gate


def finalize_shorts_qa(short_id, short_dir, output_path, archetype_name, gates, deliverables=None):
    """Run every Shorts gate, then write qa_report.json exactly once.

    ``gates`` is a sequence of (gate_id, gate) pairs. run_gates turns a raising
    checker into an ERROR result. Every result is stamped with the final output's
    path and SHA-256, so admission binds the verdict to these bytes. An output
    that cannot be hashed adds a blocking ERROR.
    """
    from dataclasses import replace

    from pipeline.artifacts import file_hash
    from pipeline.qa.gates import GateContext, GateResult, Status, finalize_qa_report, run_gates

    short_dir = Path(short_dir)
    output = Path(output_path)
    try:
        digest = file_hash(output)
    except OSError:
        digest = None
    gate_list = list(gates)
    if deliverables is not None:
        gate_list.append(("deliverables", _shorts_deliverables_gate(deliverables)))
    context = GateContext(short_id, "shorts", short_dir, output, {"archetype_name": archetype_name})
    report = run_gates(gate_list, context)
    if digest is None:
        report.results.append(GateResult("output", Status.ERROR,
                                         "final output cannot be read for hashing",
                                         {"video_path": str(output)}, True))
    else:
        report.results = [
            replace(result, evidence={**result.evidence, "video_path": str(output), "sha256": digest})
            for result in report.results
        ]
    finalize_qa_report(report, short_dir)
    return report


def admit_short_for_queue(short_dir, output_path, shipped_files) -> None:
    """Queue admission: the QA report must bind the video and every file the queue or upload ships.

    Raises PublishBlocked, and the caller must not queue. Each shipped file is re-hashed
    against its QA record immediately before the queue reads it.
    """
    from pipeline.qa.admission import require_admission, require_deliverables

    require_admission(short_dir, output_path)
    require_deliverables(short_dir, shipped_files)


def main():
    parser = build_argument_parser()
    args = parser.parse_args()
    print_output_locations(PipelineConfig)

    # Windows consoles still commonly expose cp1252. Keep the operator-facing
    # emoji/status output portable instead of failing before the first stage.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                # line_buffering: redirected logs (`> run.log`) otherwise stay empty until exit.
                reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except (OSError, ValueError):
                pass

    if args.brief:
        if args.mode != "shorts":
            parser.error("--brief cannot be combined with --mode clipnova")
        try:
            from pipeline.brief_runner import run_brief_pipeline

            raise SystemExit(run_brief_pipeline(args.brief, args.resume))
        except SystemExit:
            raise
        except Exception as error:
            print(f"Brief video failed: {error}", file=sys.stderr)
            raise SystemExit(1) from error

    if args.mode == "clipnova":
        raise SystemExit(
            run_clipnova(
                args.urls,
                content_root=PipelineConfig.content_root,
                resume_run_id=args.resume,
            )
        )

    constraints = CONSTRAINTS
    config = PipelineConfig
    story_candidate_count = max(1, args.candidates or getattr(config, "story_candidate_count", 1))
    legacy_render = bool(args.legacy_render)
    qa_strict = bool(getattr(config, "qa_strict", True)) and not bool(args.qa_warn)
    from pipeline.design_system import card_block_height, get_theme

    theme = get_theme(getattr(config, "caption_theme", "default"))

    # One manifest and one artifact boundary per run. The manifest is written
    # incrementally so a failed render can resume without repeating API calls.
    layout = ContentLayout.from_value(config.content_root)
    if args.resume:
        if not getattr(config, "enable_stage_resume", True):
            print("❌ ERROR: Stage resume is disabled in PipelineConfig")
            sys.exit(1)
        resume_manifest_path = layout.manifest_path(args.resume)
        if not resume_manifest_path.exists():
            print(f"❌ ERROR: Manifest not found for run '{args.resume}'")
            sys.exit(1)
        manifest = RunManifest.load(resume_manifest_path)
        run_id = manifest.run_id
        run_paths = layout.ensure_run(run_id)
        print(f"      Resuming run: {run_id}")
    else:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        run_paths = layout.ensure_run(run_id)
        manifest = RunManifest.create(
            run_id,
            layout,
            {
                "mode": "shorts",
                "provider": config.ai_provider,
                "candidate_count": story_candidate_count,
            },
        )
    persisted_inputs = manifest.data.get("inputs", {})
    if args.resume and args.candidates is None:
        try:
            story_candidate_count = max(
                1,
                int(persisted_inputs.get("candidate_count", story_candidate_count)),
            )
        except (TypeError, ValueError):
            pass
    persisted_lane = str(persisted_inputs.get("content_lane", "")).strip().lower()
    persisted_archetype = str(persisted_inputs.get("archetype_name", "")).strip()
    lane_was_explicit = bool(getattr(args, "_content_lane_explicit", False))
    archetype_was_explicit = bool(getattr(args, "_archetype_explicit", False))

    if args.resume and persisted_lane and lane_was_explicit and args.content_lane != persisted_lane:
        print(
            f"❌ ERROR: Resume lane '{persisted_lane}' conflicts with "
            f"explicit --content-lane '{args.content_lane}'"
        )
        raise SystemExit(2)
    if args.resume and persisted_archetype and archetype_was_explicit:
        if args.archetype.casefold() != persisted_archetype.casefold():
            print(
                f"❌ ERROR: Resume archetype '{persisted_archetype}' conflicts with "
                f"explicit --archetype '{args.archetype}'"
            )
            raise SystemExit(2)

    requested_archetype = persisted_archetype if args.resume and persisted_archetype else args.archetype
    content_lane = persisted_lane if args.resume and persisted_lane else args.content_lane
    if requested_archetype and not lane_was_explicit and not persisted_lane:
        matches = [item for item in ARCHETYPES if item.name.casefold() == requested_archetype.casefold()]
        if matches:
            content_lane = "surreal" if matches[0].content_category in {"surreal", "fruit_animated"} else "legacy"
    if content_lane not in {"surreal", "legacy"}:
        print(f"❌ ERROR: Unsupported content lane '{content_lane}'")
        raise SystemExit(2)
    stage_started: dict[str, float] = {}

    run_label = requested_archetype or content_lane
    run_started = time.perf_counter()

    def status(message: str) -> None:
        # One greppable line per event so parallel runs can be told apart.
        elapsed = int(time.perf_counter() - run_started)
        print(f"[{datetime.now():%H:%M:%S}] [{run_label}] +{elapsed // 60}m{elapsed % 60:02d}s {message}")

    def begin_stage(name: str) -> None:
        # The artifact layout predates the measured captions stage. Register it
        # on demand so resumed manifests from older runs keep working.
        stages = manifest.data.setdefault("stages", {})
        if name not in stages:
            stages[name] = {
                "status": "pending",
                "artifact": None,
                "cache_hit": False,
                "duration_seconds": None,
                "error": None,
            }
        stage_started[name] = time.perf_counter()
        manifest.start_stage(name)
        status(f"▶ {name} started")

    def finish_stage(name: str, artifact=None, cache_hit: bool = False) -> None:
        duration = time.perf_counter() - stage_started.get(name, time.perf_counter())
        status(f"✔ {name} done in {duration:.1f}s" + (" (cached)" if cache_hit else ""))
        manifest.finish_stage(name, artifact, cache_hit=cache_hit, duration_seconds=duration)
        try:
            manifest.write()
        except OSError as error:
            print(f"      Warning: Could not persist run manifest: {error}")

    def fail_stage(name: str, error: Exception) -> None:
        duration = time.perf_counter() - stage_started.get(name, time.perf_counter())
        status(f"✘ {name} FAILED after {duration:.1f}s: {error}")
        manifest.fail_stage(name, str(error), duration_seconds=duration)
        try:
            manifest.write()
        except OSError:
            pass

    print_banner()
    
    # Step 1: Load configuration
    print("[1/8] 📋 Loading configuration...")
    print("      Mode: SHORTS")
    print(f"      Content lane: {content_lane}")
    print(f"      Max words: {constraints.max_word_count}")
    print(f"      AI Provider: {config.ai_provider}")
    print(f"      Story candidates: {story_candidate_count}")
    configured_tts_provider = str(
        getattr(config, "tts_provider", "openrouter") or "openrouter"
    ).strip().lower()
    configured_tts_label = {
        "openrouter": "Fish Audio via OpenRouter",
        "chatterbox": "Chatterbox (explicit)",
        "edge-tts": "Edge-TTS",
    }.get(configured_tts_provider, configured_tts_provider)
    print(f"      TTS Provider: {configured_tts_label}")
    print(f"      Multi-asset editing: {'Enabled' if config.use_multi_asset_editing else 'Disabled'}")
    print(
        "      Video encoding: "
        + ("Hardware auto-detect" if config.use_hardware_encoder else "CPU libx264")
    )
    try:
        from core.api_keys import provider_key_status
        from core.model_config import (
            GEMINI_FALLBACK_MODEL,
            OPENROUTER_FALLBACK_MODEL,
            OPENROUTER_FALLBACK_MODEL_2,
            OPENROUTER_MODEL,
        )

        key_status = provider_key_status()
        print(
            "      Text route: "
            f"OpenRouter/{OPENROUTER_MODEL} → "
            f"OpenRouter/{OPENROUTER_FALLBACK_MODEL} → "
            f"OpenRouter/{OPENROUTER_FALLBACK_MODEL_2} → "
            f"Google/{GEMINI_FALLBACK_MODEL}"
        )
        print(
            "      AI keys: "
            f"OpenRouter={'yes' if key_status['openrouter']['configured'] else 'no'} "
            f"({key_status['openrouter']['count']}), "
            f"Gemini fallback={'yes' if key_status['gemini']['configured'] else 'no'} "
            f"({key_status['gemini']['count']}), "
            f"Groq={'yes' if key_status['groq']['configured'] else 'no'} "
            f"({key_status['groq']['count']})"
        )
        if not key_status['openrouter']['configured'] and key_status['gemini']['configured']:
            print("      OpenRouter key missing — direct Gemini fallback will be used")
        elif not key_status['openrouter']['configured'] and not key_status['gemini']['configured']:
            print("      Warning: Neither OpenRouter nor Gemini key is configured")
    except Exception as error:
        print(f"      Warning: Could not inspect AI key configuration: {error}")
    print(f"      Run ID: {run_id}")
    
    # Step 2: Search trending topics across ALL YouTube Shorts — this drives content direction.
    print("\n[2/8] 🔥 Scanning trending topics across YouTube Shorts...")
    selected_trend = None
    trending_topics = []
    resume_trends = bool(
        args.resume
        and manifest.is_resumable("trends")
        and isinstance(manifest.data["stages"]["trends"].get("artifact"), dict)
    )
    if content_lane == "surreal" and not args.resume:
        print("      Surreal lane: skipping mandatory trend lock; using original fictional concepts")
        begin_stage("trends")
        finish_stage("trends", {"topic_count": 0, "topics": [], "mode": "optional_spark_only"})
    elif resume_trends:
        from pipeline.trending_searcher import TrendingTopic

        trend_artifact = manifest.data["stages"]["trends"]["artifact"]
        trending_topics = [
            TrendingTopic(**item) for item in trend_artifact.get("topics", [])
        ]
        if trending_topics:
            selected_trend = trending_topics[0]
        print(f"      Reused {len(trending_topics)} persisted trend topics")
    else:
        begin_stage("trends")
        try:
            from pipeline.trending_searcher import search_trending_topics
            trending_topics = search_trending_topics(provider="gemini")
            if trending_topics:
                print(f"      Top trending topics right now:")
                for i, t in enumerate(trending_topics, 1):
                    print(f"        #{i} [{t.suggested_category}] {t.topic}")
                    if t.reason:
                        print(f"           ↳ {t.reason}")
                selected_trend = trending_topics[0]
                print(f"      → Selected: \"{selected_trend.topic}\" ({selected_trend.suggested_category})")
            else:
                print("      No trending data available — using random selection.")
        except Exception as e:
            print(f"      Trending search unavailable: {e}")
        finish_stage(
            "trends",
            {
                "topic_count": len(trending_topics),
                "topics": [
                    {
                        "topic": item.topic,
                        "reason": item.reason,
                        "suggested_category": item.suggested_category,
                    }
                    for item in trending_topics
                ],
            },
        )

    primary_trend = selected_trend.topic if selected_trend else None
    # The new surreal lane uses trends only as optional research context. A
    # mandatory trend lock would pull the generator back toward generic
    # commentary and make the fictional animated world inconsistent.
    if content_lane == "surreal":
        primary_trend = None
    if primary_trend:
        print(f"      Trend lock: every candidate must center on \"{primary_trend}\"")
    
    # Step 3: Select archetype — driven by trending topic's suggested category
    print("\n[3/8] 🎭 Selecting story archetype...")
    if requested_archetype:
        matches = [item for item in ARCHETYPES if item.name.lower() == requested_archetype.lower()]
        if not matches:
            print(f"      ❌ ERROR: Unknown archetype '{requested_archetype}'")
            print(f"      Available: {', '.join(item.name for item in ARCHETYPES)}")
            sys.exit(1)
        archetype = matches[0]
    elif args.resume and manifest.data["inputs"].get("archetype_name"):
        matches = [
            item
            for item in ARCHETYPES
            if item.name.lower() == manifest.data["inputs"]["archetype_name"].lower()
        ]
        archetype = matches[0] if matches else random.choice(ARCHETYPES)
        print(f"      Reused archetype: {archetype.name}")
    elif content_lane == "surreal":
        surreal_matches = [a for a in ARCHETYPES if a.content_category in {"surreal", "fruit_animated"}]
        if not surreal_matches:
            print("      ❌ ERROR: Surreal content lane is not configured")
            sys.exit(1)
        archetype = surreal_matches[0]
        print(f"      Content lane \"surreal\" → archetype: {archetype.name}")
    elif selected_trend:
        category = selected_trend.suggested_category
        matches = [a for a in ARCHETYPES if a.content_category == category]
        if matches:
            archetype = matches[0]
            print(f"      Trending category \"{category}\" → archetype: {archetype.name}")
        else:
            archetype = random.choice(ARCHETYPES)
            print(f"      No archetype for \"{category}\", random: {archetype.name}")
    else:
        archetype = random.choice(ARCHETYPES)
        print(f"      Random: {archetype.name}")
    print(f"      Theme: {archetype.description}")
    if archetype.content_category in {"surreal", "fruit_animated"}:
        primary_trend = None
        trending_topics = []
    manifest.data["inputs"]["archetype_name"] = archetype.name
    manifest.data["inputs"]["content_lane"] = content_lane
    try:
        manifest.write()
    except OSError:
        pass
    
    # Step 4: Generate story candidates, score them, and keep the strongest.
    print("\n[4/8] 📝 Generating and scoring story candidates...")
    selected_script_path = run_paths["scripts"] / "selected_script.json"
    resume_scripts = bool(
        args.resume
        and manifest.is_resumable("scripts")
        and selected_script_path.exists()
    )
    if resume_scripts:
        try:
            resume_script_data = json.loads(
                selected_script_path.read_text(encoding="utf-8")
            )
            story_candidates = [
                deserialize_story(resume_script_data["selected"])
            ]
            print("      Reused validated script artifact; skipping story API calls")
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            print(f"      Script artifact invalid; regenerating: {error}")
            resume_scripts = False
            story_candidates = []
    else:
        story_candidates = []
    if not resume_scripts:
        begin_stage("scripts")

    concept_store_paths = used_concept_paths(run_paths["scripts"], layout)
    used_concepts = load_used_concepts(concept_store_paths)
    story_engine_mode = "legacy-contract"
    if resume_scripts:
        story_engine_mode = str(
            resume_script_data.get("story_engine", story_engine_mode)
            or story_engine_mode
        )
    rejected_candidates: list[dict] = []

    formatted_topics = [
        f"{t.topic} — {t.reason}" for t in trending_topics
    ] if trending_topics else None
    if content_lane == "surreal":
        # Preserve the research artifact, but do not pass live trend topics as
        # mandatory candidate assignments to the fictional story lane.
        formatted_topics = None
    from pipeline.ai_story_generator import build_candidate_trend_plan

    candidate_trends = build_candidate_trend_plan(
        formatted_topics,
        primary_trend,
        story_candidate_count,
    )
    if candidate_trends:
        print(
            "      Trend idea assignments: "
            + "; ".join(
                f"#{index + 1} {trend}"
                for index, trend in enumerate(candidate_trends)
            )
        )

    if config.use_ai_stories and not resume_scripts:
        print(f"      Using AI generation ({config.ai_provider.upper()})...")
        # The research engine is the primary writer: one LLM call per candidate,
        # hard-gated, then converted to the pipeline's StoryOutput contract.
        try:
            engine_stories, engine_rejected = generate_story_engine_candidates(
                archetype,
                constraints,
                candidate_trends or ([primary_trend] if primary_trend else []),
                story_candidate_count,
                config.ai_provider,
                used_concepts=used_concepts,
            )
        except Exception as engine_error:  # noqa: BLE001 - fallback must stay reachable
            engine_stories, engine_rejected = [], []
            print(f"      Warning: Story engine unavailable: {engine_error}")

        rejected_candidates.extend(engine_rejected)
        if engine_stories:
            story_candidates = engine_stories
            story_engine_mode = "research-engine"
            print(
                f"      Research engine: {len(engine_stories)} contract candidate(s) "
                f"passed the hard gates"
            )
            if engine_rejected:
                print(f"      Research engine rejected {len(engine_rejected)} candidate(s)")
        else:
            reason = (
                engine_rejected[0]["reason"]
                if engine_rejected
                else "no parseable contract returned"
            )
            print(f"      Research engine produced no usable story ({reason}); using legacy writer")
            from pipeline.ai_story_generator import batch_generate_stories

            story_candidates = batch_generate_stories(
                archetype, constraints,
                provider=config.ai_provider,
                trending_topics=formatted_topics,
                count=story_candidate_count,
                primary_trend=primary_trend,
                candidate_trends=candidate_trends,
            )

            if not story_candidates and not config.ai_fallback_to_templates:
                print("      ❌ ERROR: Story generation failed")
                sys.exit(1)

    if not story_candidates:
        print("      Falling back to template candidates...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        for index in range(story_candidate_count):
            story_candidates.append(
                generate_dynamic_story(
                    archetype,
                    constraints,
                    trend_topic=(
                        candidate_trends[index % len(candidate_trends)]
                        if candidate_trends
                        else primary_trend
                    ),
                )
            )

    generated_candidates = list(story_candidates)
    candidate_quality: list[tuple[object, object]] = [
        (
            candidate,
            validate_story_content(
                candidate,
                constraints,
                required_trend=_story_trend_topic(candidate, primary_trend),
            ),
        )
        for candidate in generated_candidates
    ]
    quality_by_id = {id(candidate): result for candidate, result in candidate_quality}
    valid_candidates = [candidate for candidate, result in candidate_quality if result.passed]
    rejected_candidates.extend(
        {
            "rank": len(rejected_candidates) + index,
            "hook": candidate.hook_line,
            "reason": result.reason,
        }
        for index, (candidate, result) in enumerate(candidate_quality, start=1)
        if not result.passed
    )

    if valid_candidates:
        story_candidates = valid_candidates
    elif getattr(config, "strict_content_validation", True):
        # A provider can return a polished-looking but unsafe contract. Try
        # deterministic templates once before stopping the run, so a transient
        # model failure does not waste the whole production cycle.
        from pipeline.dynamic_story_generator import generate_dynamic_story
        fallback_candidates = [
            generate_dynamic_story(
                archetype,
                constraints,
                trend_topic=(
                    candidate_trends[index % len(candidate_trends)]
                    if candidate_trends
                    else primary_trend
                ),
            )
            for index in range(story_candidate_count)
        ]
        fallback_quality = [
            (
                candidate,
                validate_story_content(
                    candidate,
                    constraints,
                    required_trend=_story_trend_topic(candidate, primary_trend),
                ),
            )
            for candidate in fallback_candidates
        ]
        quality_by_id.update({id(candidate): result for candidate, result in fallback_quality})
        valid_candidates = [candidate for candidate, result in fallback_quality if result.passed]
        rejected_candidates.extend(
            {
                "rank": len(generated_candidates) + index,
                "hook": candidate.hook_line,
                "reason": result.reason,
            }
            for index, (candidate, result) in enumerate(fallback_quality, start=1)
            if not result.passed
        )
        if not valid_candidates:
            reason = rejected_candidates[0]["reason"] if rejected_candidates else "no valid candidates"
            error = RuntimeError(f"No candidate passed content quality gates: {reason}")
            fail_stage("scripts", error)
            print(f"      ❌ ERROR: {error}")
            sys.exit(1)
        story_candidates = valid_candidates
        print("      AI candidates failed content gates; using validated templates.")
    else:
        print("      Warning: No candidate passed content gates; continuing because strict validation is disabled.")

    if rejected_candidates:
        print(f"      Rejected {len(rejected_candidates)} candidate(s) before scoring.")

    story, viral_audit, scored_candidates = select_best_story(
        story_candidates,
        constraints,
        required_trend=primary_trend,
    )
    story, viral_audit, scored_candidates = _reselect_with_craft_tiebreak(
        scored_candidates
    )
    from pipeline.performance_plan import ensure_performance_plan
    ensure_performance_plan(story)
    selected_story_trend = _story_trend_topic(story, primary_trend)
    print("      Candidate scores:")
    for index, (_, audit) in enumerate(scored_candidates, start=1):
        print(f"        #{index}: {audit.score:.1f}/100 ({audit.grade})")

    minimum_score = max(
        float(getattr(config, "minimum_viral_score", 0.0)),
        float(getattr(constraints, "minimum_viral_score", 0.0)),
    )
    if viral_audit.score < minimum_score:
        print(
            f"      Warning: Best candidate scored {viral_audit.score:.1f}, "
            f"below target {minimum_score:.1f}. Continuing with best available."
        )
    else:
        print(f"      ✓ Selected best candidate ({viral_audit.score:.1f}/100, grade {viral_audit.grade})")

    print(f"      Hook: \"{story.hook_line}\"")
    print(f"      Category: {story.content_category}")
    print(f"      Mood: {story.mood}")
    print(f"      Duration: {story.duration_seconds:.1f}s")
    print(f"      Word count: {len(story.voice_script.split())}")
    print(f"      Subtitle segments: {len(story.subtitle_script)}")
    if viral_audit.risks:
        print(f"      Top risk: {viral_audit.risks[0]}")

    content_quality = validate_story_content(
        story,
        constraints,
        required_trend=selected_story_trend,
    )
    if content_quality.passed:
        print(f"      Content quality: PASSED ✓")
    elif getattr(config, "strict_content_validation", True):
        error = RuntimeError(f"Content quality gate failed: {content_quality.reason}")
        fail_stage("scripts", error)
        print(f"      ❌ ERROR: {error}")
        sys.exit(1)
    else:
        print(f"      Content quality: WARNING - {content_quality.reason}")
    
    # Display six-stage blueprint
    blueprint = getattr(story, "blueprint", None)
    if blueprint and blueprint.is_complete():
        print(f"\n      📋 Six-Stage Blueprint:")
        stage_icons = {"declare": "🎯", "assess": "🔍", "isolate": "❗", "process": "⚙️", "build": "🔥", "reveal": "💡"}
        for stage_name, text in blueprint.to_stage_list():
            icon = stage_icons.get(stage_name, "•")
            display = text[:70] + "..." if len(text) > 70 else text
            print(f"        {icon} {stage_name.upper()}: {display}")
        if blueprint.comment_bait:
            print(f"        💬 Comment bait: {blueprint.comment_bait[:70]}")
        if blueprint.loop_trigger:
            print(f"        🔄 Loop trigger: {blueprint.loop_trigger[:70]}")

    # Persist the content contract before any expensive media work starts.
    if not resume_scripts:
        remember_used_concepts(
            [getattr(story, "concept", "")], concept_store_paths
        )
    script_payload = {
        "run_id": run_id,
        "selected": serialize_story(story),
        "viral_audit": viral_audit.to_dict(),
        "content_quality": {
            "passed": content_quality.passed,
            "reason": content_quality.reason,
        },
        "rejected_candidates": rejected_candidates,
        "candidate_count": len(story_candidates),
        "trend_topic": selected_story_trend,
        "trend_idea_bank": candidate_trends,
        "story_engine": story_engine_mode,
    }
    performance_plan = getattr(story, "performance_plan", None)
    if not resume_scripts:
        atomic_write_json(run_paths["scripts"] / "selected_script.json", script_payload)
        if performance_plan is not None:
            atomic_write_json(
                run_paths["scripts"] / "performance_plan.json",
                performance_plan.to_dict(),
            )
        atomic_write_json(
            run_paths["scripts"] / "candidates.json",
            {
                "candidates": [
                    {
                        "rank": index,
                        "trend_topic": _story_trend_topic(candidate, primary_trend),
                        "hook": candidate.hook_line,
                        "script": candidate.voice_script,
                        "audit": audit.to_dict(),
                        "content_quality": {
                            "passed": quality_by_id[id(candidate)].passed,
                            "reason": quality_by_id[id(candidate)].reason,
                        },
                    }
                    for index, (candidate, audit) in enumerate(scored_candidates, start=1)
                ],
                "trend_idea_bank": candidate_trends,
            },
        )
        try:
            from pipeline.ai_story_generator import (
                BATCH_PROMPT_SUFFIX,
                VIRAL_SHORTS_SYSTEM_PROMPT,
                _build_generation_prompt,
            )
            prompt_snapshot = (
                "SYSTEM PROMPT\n===============\n"
                f"{VIRAL_SHORTS_SYSTEM_PROMPT}\n\n"
                "USER PROMPT\n============\n"
                f"{_build_generation_prompt(archetype, constraints, formatted_topics, primary_trend=primary_trend, candidate_trends=candidate_trends)}\n\n"
                "BATCH INSTRUCTIONS\n===================\n"
                f"{BATCH_PROMPT_SUFFIX}\n"
            )
        except Exception as prompt_error:
            prompt_snapshot = f"Prompt snapshot unavailable: {prompt_error}\n"
        atomic_write_text(run_paths["scripts"] / "prompt_snapshot.txt", prompt_snapshot)
    if blueprint.emotional_hook_type:
        print(f"        🧠 Emotional hook: {blueprint.emotional_hook_type}")
    if not resume_scripts:
        finish_stage(
            "scripts",
            {
                "directory": str(run_paths["scripts"]),
                "performance_plan": (
                    str(run_paths["scripts"] / "performance_plan.json")
                    if performance_plan is not None
                    else None
                ),
                "content_quality": content_quality.passed,
                "story_engine": story_engine_mode,
            },
        )
    # Kick off visual asset download in the background while metadata and
    # audio render — both steps are independent of the (network-bound) fetch.
    assets_artifact = manifest.data["stages"]["assets"].get("artifact")
    is_surreal_lane = getattr(story, "visual_mode", "stock") in {"surreal_dreamscape", "animated_fruit"}
    resume_assets = bool(
        args.resume
        and not is_surreal_lane
        and manifest.is_resumable("assets")
        and isinstance(assets_artifact, dict)
        and (
            bool(assets_artifact.get("path"))
            or isinstance(assets_artifact.get("clips"), list)
        )
    )
    render_artifact = manifest.data["stages"]["render"].get("artifact")
    resume_render = bool(
        args.resume
        and manifest.is_resumable("render")
        and isinstance(render_artifact, dict)
        and render_artifact.get("path")
    )
    visual_future: Future = None
    if config.use_multi_asset_editing and not is_surreal_lane and not resume_assets and not resume_render:
        from concurrent.futures import ThreadPoolExecutor
        visual_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="visual-fetch")
        visual_future = visual_pool.submit(
            get_visual_clips,
            archetype.name,
            story.voice_script,
            story.duration_seconds,
            config.use_multi_asset_editing,
            story,
            selected_story_trend,
            run_paths["assets"],
            run_id=run_id,
            bake_captions=legacy_render,
        )
        print("      Visual asset download started in background...")
    elif resume_assets:
        print("      Reusing persisted visual asset selection")

    # Step 5: Generate metadata (with AI enhancement)
    print("\n[5/8] 🏷️ Generating viral metadata...")
    from pipeline.metadata_generator import Metadata, get_metadata
    metadata_cache_path = run_paths["scripts"] / "metadata.json"
    metadata = None
    if args.resume and metadata_cache_path.exists():
        try:
            metadata = Metadata(
                **json.loads(metadata_cache_path.read_text(encoding="utf-8"))
            )
            print("      Reused persisted metadata")
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
            print(f"      Metadata artifact invalid; regenerating: {error}")
    if metadata is None:
        metadata = get_metadata(story, archetype.name, use_llm=config.use_ai_stories)

    # Optional title-only retry if template metadata won and AI is available.
    if config.use_ai_stories and not metadata.title:
        try:
            from pipeline.ai_story_generator import AIMetadataGenerator, AIConfig
            ai_meta = AIMetadataGenerator(AIConfig(provider=config.ai_provider))
            ai_title = ai_meta.generate_title(story.voice_script, archetype.name)
            if ai_title:
                metadata.title = ai_title
                print(f"      ✓ AI-enhanced title")
        except Exception:
            pass

    atomic_write_json(
        metadata_cache_path,
        {
            "title": metadata.title,
            "description": metadata.description,
            "tags": metadata.tags,
            "category": metadata.category,
        },
    )
    
    print(f"      Title: \"{metadata.title}\"")
    print(f"      Tags: {len(metadata.tags)} tags generated")
    
    # Step 6: Generate audio (premium TTS + mastering + music + SFX)
    print("\n[6/8] 🎙️ Generating premium audio...")
    audio_artifact = manifest.data["stages"]["audio"].get("artifact")
    resume_audio = bool(
        args.resume
        and manifest.is_audio_resumable()
        and isinstance(audio_artifact, dict)
        and audio_artifact.get("path")
    )
    audio_timeline = None
    if not resume_audio:
        begin_stage("audio")
    try:
        if resume_audio:
            audio_path_str = audio_artifact["path"]
            audio_duration = float(audio_artifact.get("duration_seconds", story.duration_seconds))
            audio_stages = dict(audio_artifact)
            audio_stages.update({"cache_hit": True, "resumed": True})
            from pipeline.audio.timeline import AudioTimeline
            audio_timeline = AudioTimeline.from_dict(audio_artifact.get("audio_timeline"))
            print(f"      Reused rendered audio: {Path(audio_path_str).name}")
        else:
            from pipeline.audio.processor import process_audio
            print(f"      Using unified audio pipeline ({configured_tts_label})...")
            audio_path_str, audio_duration, audio_stages = process_audio(
                story.voice_script,
                archetype.name,
                story.duration_seconds,
                config=config,
                music_mood=getattr(story, "music_mood", getattr(archetype, "music_mood", "tense")),
                output_dir=str(run_paths["assets"]),
                performance_plan=getattr(story, "performance_plan", None),
            )
            from pipeline.audio.timeline import AudioTimeline
            audio_timeline = AudioTimeline.from_dict(audio_stages.get("audio_timeline"))
        if not audio_path_str:
            raise RuntimeError("Audio generation produced no output file")

        audio_path = Path(audio_path_str)
        tts_provider_used = str(
            audio_stages.get("tts_provider") or configured_tts_provider
        ).strip().lower()
        print(f"      Audio: {audio_path.name} ({audio_duration:.1f}s)")
        print(
            "      Stages: " + ", ".join(
                f"{k}={'on' if v else 'off'}" for k, v in audio_stages.items()
            )
        )
        
        # ═══════════════════════════════════════════════════════════════════════
        # CRITICAL FIX: Rescale subtitle timings to match actual audio duration
        # Subtitles were generated with estimated duration, causing sync issues
        # ═══════════════════════════════════════════════════════════════════════
        if story.subtitle_script and story.duration_seconds > 0 and audio_duration > 0:
            old_duration = story.duration_seconds
            from pipeline.audio.timing import align_subtitle_script
            story.subtitle_script = align_subtitle_script(
                story.subtitle_script,
                old_duration,
                audio_duration,
                timeline=audio_timeline,
            )
            if abs(old_duration - audio_duration) > 0.1:
                scale_factor = audio_duration / old_duration
                print(f"      Rescaled subtitles: {old_duration:.1f}s → {audio_duration:.1f}s (factor: {scale_factor:.2f})")
        
        story.duration_seconds = audio_duration
        if not resume_audio:
            finish_stage(
                "audio",
                {
                    "path": str(audio_path),
                    "duration_seconds": audio_duration,
                    **audio_stages,
                },
            )

    except Exception as e:
        fail_stage("audio", e)
        print(f"      ❌ ERROR: Failed to generate audio: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # Step 6b: measured captions. The legacy renderers bake their own captions,
    # so this stage only runs for the shot-plan lane.
    caption_artifact = None
    if not legacy_render:
        ass_path = run_paths["assets"] / "captions.ass"
        begin_stage("captions")
        try:
            caption_artifact = build_caption_artifact(
                story,
                audio_stages.get("alignment"),
                theme,
                ass_path,
            )
            if not caption_artifact["measured"]:
                print(
                    "      Warning: no measured word alignment; caption timings "
                    "estimated from the subtitle script"
                )
            print(
                f"      Captions: {caption_artifact['caption_count']} card(s) "
                f"→ {ass_path.name} (hook ends {caption_artifact['hook_end']:.2f}s)"
            )
            finish_stage(
                "captions",
                {
                    "ass_path": str(ass_path),
                    "count": caption_artifact["caption_count"],
                    "measured": caption_artifact["measured"],
                    "hook_end": round(float(caption_artifact["hook_end"]), 3),
                },
            )
        except Exception as caption_error:
            fail_stage("captions", caption_error)
            print(f"      ❌ ERROR: Caption build failed: {caption_error}")
            sys.exit(1)

    if audio_duration > constraints.max_duration:
        print(f"      ❌ ERROR: Narration is {audio_duration:.1f}s; maximum is {constraints.max_duration}s")
        sys.exit(1)

    # Step 7: Assemble video (with advanced multi-asset editing)
    print("\n[7/8] 🎬 Assembling cinematic video...")
    shot_plan = None
    width, height = tuple(getattr(config, "target_resolution", (1080, 1920)))
    fps = int(getattr(config, "target_fps", 30))
    try:
        if resume_render and not resume_assets:
            visual_result = None
            is_multi_asset = bool(
                isinstance(assets_artifact, dict)
                and assets_artifact.get("multi_asset", False)
            )
        elif resume_assets:
            visual_result, is_multi_asset = deserialize_visual_result(assets_artifact)
        else:
            begin_stage("assets")
            # Get visual assets (join the background fetch if it was started)
            if visual_future is not None:
                visual_result, is_multi_asset = visual_future.result()
                visual_pool.shutdown(wait=True)
            else:
                visual_result, is_multi_asset = get_visual_clips(
                    archetype.name,
                    story.voice_script,
                    story.duration_seconds,
                    use_multi_asset=config.use_multi_asset_editing,
                    story=story,
                    trend_topic=selected_story_trend,
                    output_dir=run_paths["assets"],
                    audio_timeline=audio_timeline,
                    run_id=run_id,
                    bake_captions=legacy_render,
                )
            finish_stage(
                "assets",
                serialize_visual_result(visual_result, is_multi_asset),
            )

        edit_timeline = None
        if is_multi_asset and audio_timeline is not None:
            try:
                from pipeline.edit_timeline import build_edit_timeline

                asset_paths = [
                    getattr(asset, "path", asset)
                    for asset in (visual_result or [])
                ]
                edit_timeline = build_edit_timeline(
                    story,
                    audio_timeline,
                    asset_paths,
                )
                print(f"      Edit timeline: {len(edit_timeline.beats)} measured beats")
            except (TypeError, ValueError) as timeline_error:
                print(f"      Warning: Beat edit timeline skipped: {timeline_error}")

        # Create output paths
        safe_title = "".join(c for c in metadata.title if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_title = slugify(safe_title, 50)
        short_dir = run_paths["final"]
        output_path = short_dir / f"{safe_title}.mp4"
        short_id = run_id
        render_artifact = manifest.data["stages"]["render"].get("artifact")
        resume_render = bool(
            args.resume
            and manifest.is_resumable("render")
            and isinstance(render_artifact, dict)
            and render_artifact.get("path")
        )
        if resume_render:
            output_path = Path(render_artifact["path"])
            print(f"      Reused rendered video: {output_path.name}")
            persisted_plan = short_dir / "shot_plan.json"
            if persisted_plan.exists():
                try:
                    from pipeline.render.shot_plan import ShotPlan

                    shot_plan = ShotPlan.from_dict(
                        json.loads(persisted_plan.read_text(encoding="utf-8"))
                    )
                except (OSError, TypeError, ValueError, json.JSONDecodeError):
                    shot_plan = None
        else:
            begin_stage("render")
            ass_path = (caption_artifact or {}).get("ass_path")
            if legacy_render:
                if is_surreal_lane:
                    print("      Using legacy surreal assembly (captions baked into the bed)...")
                    from pipeline.surreal_visuals import assemble_surreal_video

                    assemble_surreal_video(
                        story,
                        visual_result,
                        audio_path,
                        output_path,
                        target_resolution=(width, height),
                        target_fps=fps,
                    )
                elif is_multi_asset:
                    # Use advanced assembler for shorts
                    print(f"      Using multi-asset editing ({len(visual_result)} clips)...")
                    from pipeline.advanced_visual_assembler import assemble_advanced_video
                    assemble_advanced_video(
                        story, visual_result, str(output_path),
                        str(audio_path), archetype.name,
                        edit_timeline=edit_timeline,
                    )
                else:
                    # Use standard assembler
                    print(f"      Visual: {Path(visual_result).name}...")
                    from pipeline.visual_assembler import assemble_video
                    assemble_video(
                        story,
                        visual_result,
                        str(output_path),
                        str(audio_path),
                        target_resolution=(width, height),
                        target_fps=fps,
                    )
            elif is_surreal_lane:
                print("      Using direct FFmpeg surreal assembly (visual + measured audio + captions)...")
                from pipeline.surreal_visuals import assemble_surreal_video

                assemble_surreal_video(
                    story,
                    visual_result,
                    audio_path,
                    output_path,
                    target_resolution=(width, height),
                    target_fps=fps,
                    ass_path=ass_path,
                )
                shot_plan = build_production_shot_plan(
                    story,
                    audio_stages.get("alignment"),
                    [visual_result],
                    story.duration_seconds,
                    width=width,
                    height=height,
                    fps=fps,
                    theme=theme,
                    sequential_asset=True,
                )
            else:
                # Default stock lane: one measured plan drives every cut, and
                # FFmpeg burns the same ASS track the QA gates inspect.
                print(
                    f"      Using measured shot plan over "
                    f"{len(asset_paths_from_visual_result(visual_result, is_multi_asset))} asset(s)..."
                )
                from pipeline.render.ffmpeg_renderer import RenderOptions, render_short

                shot_plan = build_production_shot_plan(
                    story,
                    audio_stages.get("alignment"),
                    visual_result if is_multi_asset else [visual_result],
                    story.duration_seconds,
                    width=width,
                    height=height,
                    fps=fps,
                    theme=theme,
                )
                render_result = render_short(
                    shot_plan,
                    audio_path,
                    output_path,
                    ass_path=ass_path,
                    options=RenderOptions(
                        width=width,
                        height=height,
                        fps=fps,
                        workdir=str(run_paths["assets"] / "render_work"),
                    ),
                    progress=lambda message: print(f"      {message}"),
                )
                for warning in render_result.warnings:
                    print(f"      Warning: {warning}")

            if shot_plan is not None:
                atomic_write_json(short_dir / "shot_plan.json", shot_plan.to_dict())

            print(f"      Output: {output_path.name}")
            finish_stage(
                "render",
                {
                    "path": str(output_path),
                    "shot_count": len(shot_plan.shots) if shot_plan else 0,
                    "shot_plan": (
                        str(short_dir / "shot_plan.json") if shot_plan else None
                    ),
                },
            )
        
        # Extract thumbnail from first frame with hook text overlay
        begin_stage("package")
        thumbnail_path = short_dir / f"{safe_title}_thumbnail.jpg"
        if legacy_render:
            thumb_result = extract_thumbnail(
                str(output_path),
                str(thumbnail_path),
                timestamp=getattr(config, "thumbnail_timestamp", 0.0),
            )
        else:
            from pipeline.render.ffmpeg_renderer import extract_cover

            try:
                thumb_result = extract_cover(
                    str(output_path),
                    str(thumbnail_path),
                    timestamp=getattr(config, "thumbnail_timestamp", 0.0),
                    width=width,
                    height=height,
                )
            except Exception as cover_error:
                print(f"      Warning: FFmpeg cover failed ({cover_error}); using MoviePy")
                thumb_result = extract_thumbnail(
                    str(output_path),
                    str(thumbnail_path),
                    timestamp=getattr(config, "thumbnail_timestamp", 0.0),
                )
        if thumb_result:
            print(f"      Thumbnail: {thumbnail_path.name}")
        
        # Generate A/B thumbnail variants for testing (red vs orange accent)
        if thumb_result:
            try:
                from pipeline.advanced_visual_assembler import generate_thumbnail_variants
                variants = generate_thumbnail_variants(
                    story,
                    archetype.name,
                    getattr(config, "target_resolution", (1080, 1920)),
                )
                from PIL import Image
                for variant_name, overlay in variants.items():
                    if overlay is None:
                        continue
                    variant_path = short_dir / f"{safe_title}_thumbnail_{variant_name}.jpg"
                    base_img = Image.open(thumbnail_path).convert("RGBA")
                    overlay_img = Image.fromarray(overlay).resize(base_img.size)
                    combined = Image.alpha_composite(base_img, overlay_img)
                    combined.convert("RGB").save(variant_path, "JPEG", quality=95)
                    print(f"      Thumbnail variant {variant_name}: {variant_path.name}")
            except Exception as ab_error:
                print(f"      Warning: Thumbnail A/B variants skipped: {ab_error}")
        
        # Save metadata text file
        metadata_path = short_dir / "metadata.txt"
        with open(metadata_path, "w", encoding="utf-8") as f:
            f.write(f"═══════════════════════════════════════════════════\n")
            f.write(f"PLOTFLICKS VIDEO METADATA\n")
            f.write(f"═══════════════════════════════════════════════════\n\n")
            f.write(f"📌 TITLE:\n{metadata.title}\n\n")
            f.write(f"📝 DESCRIPTION:\n{metadata.description}\n\n")
            f.write(f"🏷️ TAGS:\n{', '.join(metadata.tags)}\n\n")
            f.write(f"═══════════════════════════════════════════════════\n")
            f.write(f"PRODUCTION DETAILS\n")
            f.write(f"═══════════════════════════════════════════════════\n\n")
            f.write(f"🎭 Archetype: {archetype.name}\n")
            f.write(f"📂 Category: {getattr(story, 'content_category', getattr(archetype, 'content_category', 'mystery'))}\n")
            f.write(f"🖼️ Visual mode: {getattr(story, 'visual_mode', getattr(archetype, 'visual_mode', 'stock'))}\n")
            f.write(f"🎵 Music Mood: {getattr(story, 'music_mood', getattr(archetype, 'music_mood', 'tense'))}\n")
            f.write(f"📈 Trend Topic: {selected_story_trend or 'none'}\n")
            f.write(f"⏱️ Duration: {story.duration_seconds:.1f}s\n")
            f.write(f"🤖 AI Provider: {config.ai_provider if config.use_ai_stories else 'Template'}\n")
            f.write(f"🎙️ TTS: {tts_provider_used}\n")
            f.write(f"🎬 Multi-asset: {'Yes' if is_multi_asset else 'No'}\n")
            f.write(f"📈 Viral Score: {viral_audit.score:.1f}/100 ({viral_audit.grade})\n")
            f.write(f"✅ Content Quality: {content_quality.passed} — {content_quality.reason}\n")
            if blueprint and blueprint.is_complete():
                f.write(f"📋 Blueprint: 6-stage narrative\n")
                for stage_name, text in blueprint.to_stage_list():
                    f.write(f"   [{stage_name.upper()}] {text}\n")
                if blueprint.emotional_hook_type:
                    f.write(f"   Emotional hook: {blueprint.emotional_hook_type}\n")
                if blueprint.comment_bait:
                    f.write(f"   Comment bait: {blueprint.comment_bait}\n")
            f.write(f"📅 Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(f"═══════════════════════════════════════════════════\n")
            f.write(f"VIRAL STRATEGY AUDIT\n")
            f.write(f"═══════════════════════════════════════════════════\n\n")
            f.write(format_audit(viral_audit))
            f.write(f"\n\n")
            f.write(f"📜 FULL SCRIPT:\n{story.voice_script}\n")
        print(f"      Metadata: {metadata_path.name}")

        # Save structured post_metadata.json for upload automation
        post_meta_path = short_dir / "post_metadata.json"
        atomic_write_json(
            post_meta_path,
            {
                    "title": metadata.title,
                    "description": metadata.description,
                    "tags": metadata.tags,
                    "category": metadata.category,
                    "video_file": output_path.name,
                    "thumbnail_file": f"{safe_title}_thumbnail.jpg" if thumb_result else None,
                    "archetype": archetype.name,
                    "content_category": getattr(story, "content_category", getattr(archetype, "content_category", "mystery")),
                    "visual_mode": getattr(story, "visual_mode", getattr(archetype, "visual_mode", "stock")),
                    "mood": getattr(story, "mood", getattr(archetype, "mood", "dark_cinematic")),
                    "music_mood": getattr(story, "music_mood", getattr(archetype, "music_mood", "tense")),
                    "duration_seconds": story.duration_seconds,
                    "trend_topic": selected_story_trend,
                    "hook_line": story.hook_line,
                    "viral_score": viral_audit.score,
                    "viral_grade": viral_audit.grade,
                    "tts_engine": tts_provider_used,
                    "ai_provider": config.ai_provider if config.use_ai_stories else "template",
                    "multi_asset": is_multi_asset,
                    "content_quality": {
                        "passed": content_quality.passed,
                        "reason": content_quality.reason,
                    },
                    "generated_at": datetime.now().isoformat(),
                    "script": story.voice_script,
                },
        )
        print(f"      Post metadata: {post_meta_path.name}")

        if getattr(config, "save_viral_audit", True):
            audit_path = short_dir / "viral_audit.json"
            atomic_write_json(
                audit_path,
                {
                        "selected": viral_audit.to_dict(),
                        "trend_topic": selected_story_trend,
                        "trend_idea_bank": candidate_trends,
                        "blueprint": blueprint.to_dict() if blueprint else None,
                        "emotional_hook_type": getattr(story, "emotional_hook_type", ""),
                        "comment_bait": getattr(story, "comment_bait", ""),
                        "loop_trigger": getattr(story, "loop_trigger", ""),
                        "candidates": [
                            {
                                "rank": index,
                                "trend_topic": _story_trend_topic(candidate, primary_trend),
                                "score": audit.score,
                                "grade": audit.grade,
                                "hook": candidate.hook_line,
                                "script": candidate.voice_script,
                                "audit": audit.to_dict(),
                                "blueprint": getattr(candidate, "blueprint", None).to_dict() if getattr(candidate, "blueprint", None) else None,
                                "emotional_hook_type": getattr(candidate, "emotional_hook_type", ""),
                            }
                            for index, (candidate, audit) in enumerate(scored_candidates, start=1)
                        ],
                },
            )
            print(f"      Viral audit: {audit_path.name}")

        manifest.data["outputs"] = {
            "video": str(output_path),
            "thumbnail": str(thumbnail_path) if thumb_result else None,
            "metadata": str(post_meta_path),
        }
        finish_stage("package", manifest.data["outputs"])
        
        # Keep the final audio artifact beside the run manifest by default.
        if audio_path.exists() and not getattr(config, "retain_run_assets", True):
            try:
                os.remove(audio_path)
                print(f"      Cleaned up: {audio_path.name}")
            except Exception as e:
                print(f"      Warning: Could not delete temp audio: {e}")

    except FileNotFoundError as e:
        fail_stage("render", e)
        print(f"      ❌ ERROR: {e}")
        sys.exit(1)
    except Exception as e:
        fail_stage("render", e)
        print(f"      ❌ ERROR: Failed to assemble video: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    
    # Step 8: Validate and queue
    print("\n[8/8] ✅ Validating output...")
    begin_stage("qa")
    try:
        invalidate_shorts_qa_report(short_dir)
    except RuntimeError as invalidation_error:
        fail_stage("qa", invalidation_error)
        print(f"      ❌ ERROR: {invalidation_error}")
        sys.exit(1)
    overall_passed = False
    production_report = None
    verdicts = []
    qa_details = {"passed": False, "error": "QA did not complete"}
    try:
        result = validate_output(story, str(output_path), constraints, config)
        from pipeline.audio.qa import validate_audio_artifact, validate_timeline_bounds
        from pipeline.audio.timeline import AudioTimeline
        from pipeline.visual_quality import evaluate_video_file

        audio_qa = validate_audio_artifact(audio_path, audio_duration)
        timeline_for_qa = audio_timeline or AudioTimeline(
            duration_seconds=audio_duration,
            segments=(),
        )
        timeline_qa = validate_timeline_bounds(
            timeline_for_qa,
            story.subtitle_script,
        )
        visual_qa = evaluate_video_file(str(output_path))
        overall_passed = (
            result.passed
            and content_quality.passed
            and audio_qa.passed
            and timeline_qa.passed
            and visual_qa.passed
        )
        if overall_passed:
            print(f"      Validation: PASSED ✓")
        else:
            if not result.passed:
                print(f"      Technical validation: WARNING - {result.reason}")
            if not content_quality.passed:
                print(f"      Content validation: WARNING - {content_quality.reason}")
            if not audio_qa.passed:
                print(f"      Audio validation: WARNING - {audio_qa.reason}")
            if not timeline_qa.passed:
                print(f"      Timeline validation: WARNING - {timeline_qa.reason}")
            if not visual_qa.passed:
                print("      Visual validation: WARNING - sampled frames failed quality gates")

        # Production QA: every gate measures the delivered file and the exact
        # artifacts the renderer consumed (plan, captions, alignment, loudness).
        # The legacy renderers have no measured plan or ASS track, so they keep
        # the legacy validation only instead of reporting bogus gate failures.
        if legacy_render:
            production_report = None
        else:
            production_report = run_delivery_qa(
                video_path=output_path,
                audio_path=audio_path,
                shot_plan=shot_plan,
                caption_artifact=caption_artifact,
                audio_stages=audio_stages,
                story=story,
                constraints=constraints,
                audio_duration=audio_duration,
                width=width,
                height=height,
                fps=fps,
            )
        if production_report is not None:
            for gate in production_report.gates:
                if gate.passed:
                    continue
                label = "FAILED" if gate.severity == "error" else "WARNING"
                print(
                    f"      Production QA {label}: {gate.name} "
                    f"— {gate.measured} (expected {gate.expected})"
                )
            if production_report.passed:
                print(
                    f"      Production QA: PASSED ✓ "
                    f"({len(production_report.gates)} gates)"
                )

        build_passed = overall_passed and (
            production_report is None or production_report.passed
        )
        verdicts.extend([
            _verdict("technical", result.passed, result.reason),
            _verdict("story_content", content_quality.passed, content_quality.reason),
            _verdict("audio", audio_qa.passed, audio_qa.reason),
            _verdict("timeline", timeline_qa.passed, timeline_qa.reason),
            _verdict("visual", visual_qa.passed,
                     "visual quality passed" if visual_qa.passed
                     else "sampled frames failed visual quality gates"),
        ])
        if production_report is not None:
            production_failures = [gate.name for gate in production_report.failures()]
            verdicts.append(_verdict(
                "production", production_report.passed,
                "production QA passed" if production_report.passed
                else "production QA failed: " + ", ".join(production_failures),
                {"failures": production_failures,
                 "warnings": [gate.name for gate in production_report.warnings()]},
            ))
        # Diagnostics only: written after the final verdict, never before it.
        qa_details = {
                "passed": build_passed,
                "production": (
                    production_report.to_dict() if production_report else None
                ),
                "technical": {"passed": result.passed, "reason": result.reason},
                "content": {
                    "passed": content_quality.passed,
                    "reason": content_quality.reason,
                },
                "audio": {
                    "passed": audio_qa.passed,
                    "reason": audio_qa.reason,
                    "measured_duration": audio_qa.measured_duration,
                    "loudness_measured": audio_qa.loudness_measured,
                },
                "timeline": {
                    "passed": timeline_qa.passed,
                    "reason": timeline_qa.reason,
                },
                "visual": visual_qa.to_dict(),
                "tts": {
                    "provider": audio_stages.get("tts_provider", ""),
                    "model": audio_stages.get("tts_model", ""),
                    "fallback_used": bool(audio_stages.get("fallback_used", False)),
                    "cache_hit": bool(audio_stages.get("cache_hit", False)),
                },
        }
        qa_artifact = {
            "passed": build_passed,
            "production": (
                {
                    "passed": production_report.passed,
                    "failures": [gate.name for gate in production_report.failures()],
                    "warnings": [gate.name for gate in production_report.warnings()],
                    "gate_count": len(production_report.gates),
                }
                if production_report is not None
                else None
            ),
            "technical": result.reason,
            "content": content_quality.reason,
            "audio": audio_qa.reason,
            "timeline": timeline_qa.reason,
            "visual": "passed" if visual_qa.passed else "sampled frames failed visual quality gates",
        }
        if build_passed:
            finish_stage("qa", qa_artifact)
        else:
            fail_stage("qa", RuntimeError("; ".join(
                reason for reason, passed in (
                    (result.reason, result.passed),
                    (content_quality.reason, content_quality.passed),
                    (audio_qa.reason, audio_qa.passed),
                    (timeline_qa.reason, timeline_qa.passed),
                    ("sampled frames failed visual quality gates", visual_qa.passed),
                    (
                        "production QA: "
                        + (
                            ", ".join(gate.name for gate in production_report.failures())
                            if production_report is not None
                            else ""
                        ),
                        production_report is None or production_report.passed,
                    ),
                ) if not passed
            )))
    except Exception as e:
        fail_stage("qa", e)
        print(f"      ❌ ERROR: Validation failed: {e}")
        from pipeline.qa.gates import GateResult, Status

        verdicts.append(GateResult("validation", Status.ERROR, f"checker error: {e}",
                                   {"exception": f"{type(e).__name__}: {e}"}, True))
        qa_details = {"passed": False, "error": str(e)}

    # Record the production facts next to the outputs: these are the numbers a
    # reviewer otherwise has to dig out of four separate artifacts.
    drift_facts = audio_stages.get("drift") or {}
    loudness_facts = audio_stages.get("loudness") or {}
    manifest.data["production"] = {
        "story_engine": story_engine_mode,
        "tts_mode": str(audio_stages.get("tts_mode", "") or ""),
        "tts_calls": int(audio_stages.get("tts_calls", 0) or 0),
        "alignment_method": str(audio_stages.get("alignment_method", "") or ""),
        "script_ratio": float(audio_stages.get("script_ratio", 0.0) or 0.0),
        "drift_score": (
            float(drift_facts.get("max_distance", 0.0))
            if isinstance(drift_facts, dict)
            else None
        ),
        "drift_passed": (
            bool(drift_facts.get("passed"))
            if isinstance(drift_facts, dict) and drift_facts
            else None
        ),
        "loudness_lufs": (
            float(loudness_facts.get("integrated_lufs", 0.0))
            if isinstance(loudness_facts, dict)
            else None
        ),
        "true_peak_db": (
            float(loudness_facts.get("true_peak_db", 0.0))
            if isinstance(loudness_facts, dict)
            else None
        ),
        "caption_count": len(caption_artifact["captions"]) if caption_artifact else 0,
        "caption_source": (
            "measured" if caption_artifact and caption_artifact["measured"] else "estimated"
        ),
        "shot_count": len(shot_plan.shots) if shot_plan is not None else 0,
        "renderer": "legacy" if legacy_render else "shot-plan",
        "qa_passed": bool(production_report.passed) if production_report else None,
        "qa_failures": (
            [gate.name for gate in production_report.failures()]
            if production_report
            else []
        ),
        "qa_warnings": (
            [gate.name for gate in production_report.warnings()]
            if production_report
            else []
        ),
    }
    try:
        manifest.write()
    except OSError as error:
        print(f"      Warning: Could not persist production summary: {error}")

    # Content QA: the render gates only measure the render. They happily passed
    # videos whose story was about the wrong fruit, whose character was the
    # wrong colour, and whose captions were clipped by the frame edge. Every gate
    # runs before the one write of qa_report.json. A checker that raises becomes
    # an ERROR result (run_gates), and any ERROR or blocking FAIL keeps the
    # artifact out of the queue.
    from pipeline.content_qa import content_gate
    from pipeline.qa.gates import Status

    # Every file the queue or upload ships is bound by this verdict and re-checked at admission.
    shipped_files = {"metadata.txt": metadata_path, "post_metadata.json": post_meta_path}
    if thumb_result:
        shipped_files["thumbnail.jpg"] = thumbnail_path
    qa_report = finalize_shorts_qa(
        short_id, short_dir, output_path, archetype.name,
        [*((verdict.gate_id, _replay_gate(verdict)) for verdict in verdicts), ("content", content_gate)],
        deliverables=shipped_files,
    )
    atomic_write_json(short_dir / "qa_details.json", qa_details)
    content_result = next(result for result in qa_report.results if result.gate_id == "content")
    for _check in content_result.evidence.get("checks", []):
        if not _check.get("passed"):
            print(f"      Content QA: FAILED — {_check['name']}: {_check.get('detail', '')}")
    if content_result.status == Status.PASS:
        print("      Content QA: PASSED ✓")
    elif content_result.status == Status.ERROR:
        print(f"      Content QA: FAILED — checker error: {content_result.message}")
    else:
        print(f"      Content QA: FAILED — {content_result.message}")

    qa_passed = not qa_report.blocks_publish
    if not qa_passed:
        blocking = [result.gate_id for result in qa_report.results if result.blocks_publish]
        if content_result.blocks_publish:
            print("      CONTENT QA FAILED")
        print("      ❌ QA gate failed; upload queueing is disabled for this artifact: "
              + ", ".join(blocking))
        if qa_strict:
            raise SystemExit(1)
        print(
            "      QA is warn-only (--qa-warn / qa_strict=False); "
            "keeping the artifact for review."
        )

    # Queueing/uploading is intentionally opt-in; this system defaults to
    # generate-only as requested.
    if getattr(config, "enable_queue", False) and qa_passed:
        # Admission is independent of strict mode: a missing, unreadable,
        # blocking or changed-artifact report never reaches the queue.
        from pipeline.qa.gates import PublishBlocked

        try:
            admit_short_for_queue(short_dir, output_path, shipped_files)
        except PublishBlocked as blocked:
            print(f"      ❌ Queue admission blocked: {blocked}")
            raise SystemExit(1)
        try:
            from backend.queue_manager import QueueManager
            qm = QueueManager()
            short_data = {
                'id': short_id,
                'video_path': str(output_path),
                'thumbnail_path': str(thumbnail_path) if thumb_result else None,
                'script': story.voice_script,
                'titles': [metadata.title],
                'archetype': archetype.name,
                 'content_category': getattr(story, 'content_category', getattr(archetype, 'content_category', 'mystery')),
                 'visual_mode': getattr(story, 'visual_mode', getattr(archetype, 'visual_mode', 'stock')),
                 'mood': getattr(story, 'mood', getattr(archetype, 'mood', 'dark_cinematic')),
                'duration': story.duration_seconds,
                'hook': story.hook_line,
                'description': metadata.description,
                'tags': metadata.tags,
                'viral_score': viral_audit.score,
                'viral_grade': viral_audit.grade,
                'viral_audit': viral_audit.to_dict(),
                'trend_topic': selected_story_trend,
                'trend_idea_bank': candidate_trends,
                'ai_provider': config.ai_provider if config.use_ai_stories else 'template',
                'tts_engine': tts_provider_used,
                'music_mood': getattr(story, 'music_mood', getattr(archetype, 'music_mood', 'tense')),
            }
            qm.add_short(short_data)
            print(f"      Queue: Added as 'pending_approval'")
        except Exception as e:
            print(f"      Warning: Queue add failed: {e}")
    else:
        print("      Queue: Disabled (generate-only mode)")
    
    # Final summary
    print()
    print("╔" + "═" * 50 + "╗")
    print("║" + " ✨ PIPELINE COMPLETE ✨ ".center(50) + "║")
    print("╚" + "═" * 50 + "╝")
    print()
    print(f"📁 Output Location: {short_dir}")
    print(f"🎬 Video: {output_path.name}")
    print(f"📸 Thumbnail: {thumbnail_path.name if thumb_result else 'N/A'}")
    print(f"📋 Metadata: metadata.txt")
    print()
    print("🚀 Features Used:")
    print(f"   • AI Story: {config.ai_provider.upper() if config.use_ai_stories else 'Templates'}")
    print(f"   • TTS: {tts_provider_used}")
    print(f"   • Music: {'Mood-matched bed' if getattr(config, 'use_background_music', False) else 'Voice only'}")
    print(f"   • Editing: {'Multi-asset' if is_multi_asset else 'Single asset'}")
    print()
    print("Ready for review and upload! 🚀")
    print()


if __name__ == "__main__":
    main()
