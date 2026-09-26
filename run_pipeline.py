"""
PlotFlicks Pipeline - Professional YouTube Shorts Generator
Generates high-quality horror micro-content with cinematic production values.
Enhanced with Chatterbox TTS, AI-powered scripts, and multi-asset editing.
"""
import sys
import re
import random
import os
import argparse
import json
import threading
import time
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
    clean_trend = " ".join(str(trend_topic or "").split()).strip()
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


def clamp_thumbnail_timestamp(duration: float, timestamp: float) -> float:
    """Return a safe frame timestamp, leaving a small margin before EOF."""
    duration = max(0.0, float(duration or 0.0))
    if duration <= 0.0:
        return 0.0
    return max(0.0, min(float(timestamp or 0.0), max(0.0, duration - 0.05)))


def get_visual_clips(
    archetype_name: str,
    script: str,
    duration: float,
    use_multi_asset: bool = True,
    story=None,
    trend_topic: str | None = None,
):
    """Select visual assets for the story, downloading topic-relevant ones first."""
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
        help="Exact archetype name to generate",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Resume a prior run by RUN_ID",
    )
    parser.add_argument(
        "--brief",
        type=Path,
        default=None,
        help="Generate one branded social video from a JSON brief",
    )
    return parser


def main():
    parser = build_argument_parser()
    args = parser.parse_args()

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
    stage_started: dict[str, float] = {}

    def begin_stage(name: str) -> None:
        stage_started[name] = time.perf_counter()
        manifest.start_stage(name)

    def finish_stage(name: str, artifact=None, cache_hit: bool = False) -> None:
        duration = time.perf_counter() - stage_started.get(name, time.perf_counter())
        manifest.finish_stage(name, artifact, cache_hit=cache_hit, duration_seconds=duration)
        try:
            manifest.write()
        except OSError as error:
            print(f"      Warning: Could not persist run manifest: {error}")

    def fail_stage(name: str, error: Exception) -> None:
        duration = time.perf_counter() - stage_started.get(name, time.perf_counter())
        manifest.fail_stage(name, str(error), duration_seconds=duration)
        try:
            manifest.write()
        except OSError:
            pass
    
    print_banner()
    
    # Step 1: Load configuration
    print("[1/8] 📋 Loading configuration...")
    print("      Mode: SHORTS")
    print(f"      Max words: {constraints.max_word_count}")
    print(f"      AI Provider: {config.ai_provider}")
    print(f"      Story candidates: {story_candidate_count}")
    print(f"      Chatterbox TTS: {'Enabled (CPU)' if config.use_chatterbox else 'Disabled'}")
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
    if resume_trends:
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
    if primary_trend:
        print(f"      Trend lock: every candidate must center on \"{primary_trend}\"")
    
    # Step 3: Select archetype — driven by trending topic's suggested category
    print("\n[3/8] 🎭 Selecting story archetype...")
    if args.archetype:
        matches = [item for item in ARCHETYPES if item.name.lower() == args.archetype.lower()]
        if not matches:
            print(f"      ❌ ERROR: Unknown archetype '{args.archetype}'")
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
    manifest.data["inputs"]["archetype_name"] = archetype.name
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

    formatted_topics = [
        f"{t.topic} — {t.reason}" for t in trending_topics
    ] if trending_topics else None

    if config.use_ai_stories and not resume_scripts:
        print(f"      Using AI generation ({config.ai_provider.upper()})...")
        from pipeline.ai_story_generator import batch_generate_stories

        story_candidates = batch_generate_stories(
            archetype, constraints,
            provider=config.ai_provider,
            trending_topics=formatted_topics,
            count=story_candidate_count,
            primary_trend=primary_trend,
        )

        if not story_candidates and not config.ai_fallback_to_templates:
            print("      ❌ ERROR: Story generation failed")
            sys.exit(1)

    if not story_candidates:
        print("      Falling back to template candidates...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        for _ in range(story_candidate_count):
            story_candidates.append(
                generate_dynamic_story(
                    archetype,
                    constraints,
                    trend_topic=primary_trend,
                )
            )

    generated_candidates = list(story_candidates)
    candidate_quality: list[tuple[object, object]] = [
        (
            candidate,
            validate_story_content(
                candidate,
                constraints,
                required_trend=primary_trend,
            ),
        )
        for candidate in generated_candidates
    ]
    quality_by_id = {id(candidate): result for candidate, result in candidate_quality}
    valid_candidates = [candidate for candidate, result in candidate_quality if result.passed]
    rejected_candidates = [
        {
            "rank": index,
            "hook": candidate.hook_line,
            "reason": result.reason,
        }
        for index, (candidate, result) in enumerate(candidate_quality, start=1)
        if not result.passed
    ]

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
                trend_topic=primary_trend,
            )
            for _ in range(story_candidate_count)
        ]
        fallback_quality = [
            (
                candidate,
                validate_story_content(
                    candidate,
                    constraints,
                    required_trend=primary_trend,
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
    from pipeline.performance_plan import ensure_performance_plan
    ensure_performance_plan(story)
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
        required_trend=primary_trend,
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
    }
    atomic_write_json(run_paths["scripts"] / "selected_script.json", script_payload)
    performance_plan = getattr(story, "performance_plan", None)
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
                    "hook": candidate.hook_line,
                    "script": candidate.voice_script,
                    "audit": audit.to_dict(),
                    "content_quality": {
                        "passed": quality_by_id[id(candidate)].passed,
                        "reason": quality_by_id[id(candidate)].reason,
                    },
                }
                for index, (candidate, audit) in enumerate(scored_candidates, start=1)
            ]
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
            f"{_build_generation_prompt(archetype, constraints, formatted_topics, primary_trend=primary_trend)}\n\n"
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
            },
        )
    # Kick off visual asset download in the background while metadata and
    # audio render — both steps are independent of the (network-bound) fetch.
    assets_artifact = manifest.data["stages"]["assets"].get("artifact")
    resume_assets = bool(
        args.resume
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
    if config.use_multi_asset_editing and not resume_assets and not resume_render:
        from concurrent.futures import ThreadPoolExecutor
        visual_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="visual-fetch")
        visual_future = visual_pool.submit(
            get_visual_clips,
            archetype.name,
            story.voice_script,
            story.duration_seconds,
            config.use_multi_asset_editing,
            story,
            primary_trend,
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
            tts_engine = "chatterbox" if config.use_chatterbox else "edge-tts"
            print(f"      Using unified audio pipeline ({tts_engine})...")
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
    
    # Step 7: Assemble video (with advanced multi-asset editing)
    print("\n[7/8] 🎬 Assembling cinematic video...")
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
                    trend_topic=primary_trend,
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
        else:
            begin_stage("render")
            if is_multi_asset:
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
                assemble_video(story, visual_result, str(output_path), str(audio_path))

            print(f"      Output: {output_path.name}")
            finish_stage("render", {"path": str(output_path)})
        
        # Extract thumbnail from first frame with hook text overlay
        begin_stage("package")
        thumbnail_path = short_dir / f"{safe_title}_thumbnail.jpg"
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
            f.write(f"🎵 Music Mood: {getattr(story, 'music_mood', getattr(archetype, 'music_mood', 'tense'))}\n")
            f.write(f"⏱️ Duration: {story.duration_seconds:.1f}s\n")
            f.write(f"🤖 AI Provider: {config.ai_provider if config.use_ai_stories else 'Template'}\n")
            f.write(f"🎙️ TTS: {'Chatterbox' if config.use_chatterbox else 'Edge-TTS'}\n")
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
                    "mood": getattr(story, "mood", getattr(archetype, "mood", "dark_cinematic")),
                    "music_mood": getattr(story, "music_mood", getattr(archetype, "music_mood", "tense")),
                    "duration_seconds": story.duration_seconds,
                    "hook_line": story.hook_line,
                    "viral_score": viral_audit.score,
                    "viral_grade": viral_audit.grade,
                    "tts_engine": "chatterbox" if config.use_chatterbox else "edge-tts",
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
                        "blueprint": blueprint.to_dict() if blueprint else None,
                        "emotional_hook_type": getattr(story, "emotional_hook_type", ""),
                        "comment_bait": getattr(story, "comment_bait", ""),
                        "loop_trigger": getattr(story, "loop_trigger", ""),
                        "candidates": [
                            {
                                "rank": index,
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
        result = validate_output(story, str(output_path), constraints, config)
        from pipeline.audio.qa import validate_audio_artifact, validate_timeline_bounds
        from pipeline.audio.timeline import AudioTimeline

        audio_qa = validate_audio_artifact(audio_path, audio_duration)
        timeline_for_qa = audio_timeline or AudioTimeline(
            duration_seconds=audio_duration,
            segments=(),
        )
        timeline_qa = validate_timeline_bounds(
            timeline_for_qa,
            story.subtitle_script,
        )
        overall_passed = (
            result.passed
            and content_quality.passed
            and audio_qa.passed
            and timeline_qa.passed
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
        atomic_write_json(
            short_dir / "qa_report.json",
            {
                "passed": overall_passed,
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
                "tts": {
                    "provider": audio_stages.get("tts_provider", ""),
                    "model": audio_stages.get("tts_model", ""),
                    "fallback_used": bool(audio_stages.get("fallback_used", False)),
                    "cache_hit": bool(audio_stages.get("cache_hit", False)),
                },
            },
        )
        finish_stage(
            "qa",
            {
                "passed": overall_passed,
                "technical": result.reason,
                "content": content_quality.reason,
                "audio": audio_qa.reason,
                "timeline": timeline_qa.reason,
            },
        )
    except Exception as e:
        fail_stage("qa", e)
        print(f"      Warning: Validation skipped: {e}")

    # Queueing/uploading is intentionally opt-in; this system defaults to
    # generate-only as requested.
    if getattr(config, "enable_queue", False):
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
                'mood': getattr(story, 'mood', getattr(archetype, 'mood', 'dark_cinematic')),
                'duration': story.duration_seconds,
                'hook': story.hook_line,
                'description': metadata.description,
                'tags': metadata.tags,
                'viral_score': viral_audit.score,
                'viral_grade': viral_audit.grade,
                'viral_audit': viral_audit.to_dict(),
                'ai_provider': config.ai_provider if config.use_ai_stories else 'template',
                'tts_engine': 'chatterbox' if config.use_chatterbox else 'edge-tts',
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
    print(f"   • TTS: {'Chatterbox (CPU)' if config.use_chatterbox else 'Edge-TTS'}")
    print(f"   • Music: {'Mood-matched bed' if getattr(config, 'use_background_music', False) else 'Voice only'}")
    print(f"   • Editing: {'Multi-asset' if is_multi_asset else 'Single asset'}")
    print()
    print("Ready for review and upload! 🚀")
    print()


if __name__ == "__main__":
    main()
