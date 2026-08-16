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
from datetime import datetime
from pathlib import Path

from core.constraints import CONSTRAINTS
from core.archetypes import ARCHETYPES
from core.config import PipelineConfig
from pipeline.quality_validator import validate_output
from pipeline.viral_strategy import format_audit, select_best_story


def _generate_visual_queries(story, archetype_name: str) -> list[str]:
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

    queries: list[str] = list(category_queries.get(category, ["dark atmosphere", "moody landscape"]))

    # Extract meaningful capitalized nouns from script as topic keywords
    topic_words = re.findall(r'\b[A-Z][a-z]{3,}\b', script)
    stop_words = {'There', 'Their', 'About', 'Would', 'Could', 'Should',
                  'After', 'Before', 'Where', 'What', 'When', 'That',
                  'They', 'This', 'With', 'Your', 'Have', 'Been', 'Were'}
    topic_words = [w for w in topic_words if w not in stop_words]
    if topic_words:
        main_topic = max(set(topic_words), key=topic_words.count)
        queries.insert(0, main_topic.lower())

    # Mood-based refinement
    mood_cues = {
        "tense":      "dark atmosphere",
        "brooding":   "somber moody",
        "high_energy":"action dramatic",
        "uplifting":  "hopeful inspiring",
    }
    if mood in mood_cues:
        queries.append(mood_cues[mood])

    return queries[:5]


def get_visual_clips(archetype_name: str, script: str, duration: float,
                     use_multi_asset: bool = True, story=None):
    """Select visual assets for the story, downloading topic-relevant ones first."""
    from pipeline.asset_manager import AssetManager
    asset_manager = AssetManager()
    asset_manager.scan_and_index()

    # ── Download topic-relevant visuals into the shared pool ──────────────
    if story:
        visual_queries = _generate_visual_queries(story, archetype_name)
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
    timestamp_ratio: float = 0.0,
    hook_line: str = "",
) -> str:
    """Extract the first video frame as the thumbnail.

    The first frame already has the viral text overlay rendered into the video
    (see create_hook_text_overlay in the visual assembler), so this just
    enhances contrast/saturation and saves — no re-text needed.

    Args:
        video_path: Path to the rendered video.
        output_path: Where to save the JPEG thumbnail.
        timestamp_ratio: Ignored (always 0.0).
        hook_line: Ignored (text is already in the video frame).

    Returns:
        Path to the saved thumbnail, or None on failure.
    """
    try:
        from moviepy.editor import VideoFileClip
        from PIL import Image, ImageEnhance, ImageFilter

        clip = VideoFileClip(video_path)
        frame = clip.get_frame(0.0)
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


def main():
    # Parse command-line arguments
    parser = argparse.ArgumentParser(description="PlotFlicks Shorts Generator")
    parser.add_argument("--candidates", type=int, default=None, help="Story candidates to generate and score")
    parser.add_argument("--archetype", type=str, default=None, help="Exact archetype name to generate")
    args = parser.parse_args()

    constraints = CONSTRAINTS
    config = PipelineConfig
    story_candidate_count = max(1, args.candidates or getattr(config, "story_candidate_count", 1))
    
    print_banner()
    
    # Step 1: Load configuration
    print("[1/8] 📋 Loading configuration...")
    print("      Mode: SHORTS")
    print(f"      Max words: {constraints.max_word_count}")
    print(f"      AI Provider: {config.ai_provider}")
    print(f"      Story candidates: {story_candidate_count}")
    print(f"      Chatterbox TTS: {'Enabled (CPU)' if config.use_chatterbox else 'Disabled'}")
    print(f"      Multi-asset editing: {'Enabled' if config.use_multi_asset_editing else 'Disabled'}")
    
    # Step 2: Search trending topics across ALL YouTube Shorts — this drives content direction.
    print("\n[2/8] 🔥 Scanning trending topics across YouTube Shorts...")
    selected_trend = None
    trending_topics = []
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
    
    # Step 3: Select archetype — driven by trending topic's suggested category
    print("\n[3/8] 🎭 Selecting story archetype...")
    if args.archetype:
        matches = [item for item in ARCHETYPES if item.name.lower() == args.archetype.lower()]
        if not matches:
            print(f"      ❌ ERROR: Unknown archetype '{args.archetype}'")
            print(f"      Available: {', '.join(item.name for item in ARCHETYPES)}")
            sys.exit(1)
        archetype = matches[0]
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
    
    # Step 4: Generate story candidates, score them, and keep the strongest.
    print("\n[4/8] 📝 Generating and scoring story candidates...")
    story_candidates = []

    if config.use_ai_stories:
        print(f"      Using AI generation ({config.ai_provider.upper()})...")
        from pipeline.ai_story_generator import batch_generate_stories

        formatted_topics = [f"{t.topic} — {t.reason}" for t in trending_topics] if trending_topics else None
        story_candidates = batch_generate_stories(
            archetype, constraints,
            provider=config.ai_provider,
            trending_topics=formatted_topics,
            count=story_candidate_count,
        )

        if not story_candidates and not config.ai_fallback_to_templates:
            print("      ❌ ERROR: Story generation failed")
            sys.exit(1)

    if not story_candidates:
        print("      Falling back to template candidates...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        for _ in range(story_candidate_count):
            story_candidates.append(generate_dynamic_story(archetype, constraints))

    story, viral_audit, scored_candidates = select_best_story(story_candidates, constraints)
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
        if blueprint.emotional_hook_type:
            print(f"        🧠 Emotional hook: {blueprint.emotional_hook_type}")
    
    # Step 5: Generate metadata (with AI enhancement)
    print("\n[5/8] 🏷️ Generating viral metadata...")
    from pipeline.metadata_generator import get_metadata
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
    
    print(f"      Title: \"{metadata.title}\"")
    print(f"      Tags: {len(metadata.tags)} tags generated")
    
    # Step 6: Generate audio (premium TTS + mastering + music + SFX)
    print("\n[6/8] 🎙️ Generating premium audio...")
    audio_path = Path(__file__).parent / "output" / "temp" / f"audio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
    audio_path.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        if config.use_chatterbox:
            print("      Using Chatterbox TTS (CPU mode)...")
            from pipeline.chatterbox_audio_generator import generate_enhanced_chatterbox_audio
            audio_duration = generate_enhanced_chatterbox_audio(
                story.voice_script, 
                archetype.name, 
                str(audio_path),
                apply_processing=True,
            )
        else:
            from pipeline.audio_generator import generate_enhanced_audio
            audio_duration = generate_enhanced_audio(
                story.voice_script,
                archetype.name,
                str(audio_path),
                apply_processing=True,
            )
        
        print(f"      Audio: {audio_path.name} ({audio_duration:.1f}s)")
        
        # ═══════════════════════════════════════════════════════════════════════
        # CRITICAL FIX: Rescale subtitle timings to match actual audio duration
        # Subtitles were generated with estimated duration, causing sync issues
        # ═══════════════════════════════════════════════════════════════════════
        if story.subtitle_script and story.duration_seconds > 0:
            old_duration = story.duration_seconds
            if abs(old_duration - audio_duration) > 0.1:  # Only rescale if significant difference
                scale_factor = audio_duration / old_duration
                story.subtitle_script = [
                    (text, start * scale_factor, end * scale_factor)
                    for text, start, end in story.subtitle_script
                ]
                print(f"      Rescaled subtitles: {old_duration:.1f}s → {audio_duration:.1f}s (factor: {scale_factor:.2f})")
        
        story.duration_seconds = audio_duration

        # Mood-matched background music for both shorts and long-form videos.
        if getattr(config, "use_background_music", False):
            try:
                from pipeline.background_music_mixer import add_background_music

                music_audio_path = audio_path.with_suffix(".music.wav")
                mixed_path = add_background_music(
                    str(audio_path),
                    str(music_audio_path),
                    archetype.name,
                    music_volume=getattr(config, "background_music_volume", 0.18),
                    fade_in=getattr(config, "music_fade_in", 0.5),
                    fade_out=getattr(config, "music_fade_out", 1.2),
                    music_mood=getattr(story, "music_mood", getattr(archetype, "music_mood", "tense")),
                )
                if mixed_path and mixed_path != str(audio_path):
                    audio_path = Path(mixed_path)
            except Exception as music_error:
                print(f"      Warning: Background music skipped: {music_error}")
        
        # ═══════════════════════════════════════════════════════════════════════
        # AUDIO SFX MIXING (impact at start, tension riser before reveal)
        # ═══════════════════════════════════════════════════════════════════════
        try:
            from pipeline.audio_sfx_mixer import mix_audio_for_video
            mixed_audio_path = audio_path.with_suffix('.mixed.wav')
            result_path = mix_audio_for_video(
                str(audio_path),
                str(mixed_audio_path),
                audio_duration,
                archetype.name
            )
            if result_path != str(audio_path):
                audio_path = Path(result_path)
                print(f"      Final mix: {audio_path.name}")
        except Exception as sfx_error:
            print(f"      Warning: SFX mixing skipped: {sfx_error}")
        
    except Exception as e:
        print(f"      ❌ ERROR: Failed to generate audio: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    
    # Step 7: Assemble video (with advanced multi-asset editing)
    print("\n[7/8] 🎬 Assembling cinematic video...")
    try:
        # Get visual assets
        visual_result, is_multi_asset = get_visual_clips(
            archetype.name, 
            story.voice_script,
            story.duration_seconds,
            use_multi_asset=config.use_multi_asset_editing,
            story=story,
        )
        
        # Create output paths
        safe_title = "".join(c for c in metadata.title if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_title = safe_title.replace(' ', '_')[:50]
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        folder_name = f"{safe_title}_{timestamp}"
        
        content_base = Path(PipelineConfig.content_dir)
        short_dir = content_base / folder_name
        short_dir.mkdir(parents=True, exist_ok=True)
        
        output_path = short_dir / f"{safe_title}.mp4"
        short_id = folder_name
        
        
        if is_multi_asset:
            # Use advanced assembler for shorts
            print(f"      Using multi-asset editing ({len(visual_result)} clips)...")
            from pipeline.advanced_visual_assembler import assemble_advanced_video
            assemble_advanced_video(
                story, visual_result, str(output_path), 
                str(audio_path), archetype.name
            )
        else:
            # Use standard assembler
            print(f"      Visual: {Path(visual_result).name}...")
            from pipeline.visual_assembler import assemble_video
            assemble_video(story, visual_result, str(output_path), str(audio_path))
        
        print(f"      Output: {output_path.name}")
        
        # Extract thumbnail from first frame with hook text overlay
        thumbnail_path = short_dir / f"{safe_title}_thumbnail.jpg"
        thumb_result = extract_thumbnail(
            str(output_path),
            str(thumbnail_path),
            timestamp_ratio=0.0,
            hook_line=getattr(story, "hook_line", ""),
        )
        if thumb_result:
            print(f"      Thumbnail: {thumbnail_path.name}")
        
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
        with open(post_meta_path, "w", encoding="utf-8") as f:
            json.dump(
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
                    "generated_at": datetime.now().isoformat(),
                    "script": story.voice_script,
                },
                f,
                indent=2,
            )
        print(f"      Post metadata: {post_meta_path.name}")

        if getattr(config, "save_viral_audit", True):
            audit_path = short_dir / "viral_audit.json"
            with open(audit_path, "w", encoding="utf-8") as f:
                json.dump(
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
                    f,
                    indent=2,
                )
            print(f"      Viral audit: {audit_path.name}")
        
        # Cleanup temp audio
        if audio_path.exists():
            try:
                os.remove(audio_path)
                print(f"      Cleaned up: {audio_path.name}")
            except Exception as e:
                print(f"      Warning: Could not delete temp audio: {e}")

    except FileNotFoundError as e:
        print(f"      ❌ ERROR: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"      ❌ ERROR: Failed to assemble video: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    
    # Step 8: Validate and queue
    print("\n[8/8] ✅ Validating output...")
    try:
        result = validate_output(story, str(output_path), constraints)
        if result.passed:
            print(f"      Validation: PASSED ✓")
        else:
            print(f"      Validation: WARNING - {result.reason}")
    except Exception as e:
        print(f"      Warning: Validation skipped: {e}")

    # Add to queue for upload management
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
