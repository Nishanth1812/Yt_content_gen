"""
PlotFlicks Pipeline - Professional YouTube Shorts Generator
Generates high-quality horror micro-content with cinematic production values.
Enhanced with Chatterbox TTS, AI-powered scripts, and multi-asset editing.
"""
import sys
import random
import os
import argparse
from datetime import datetime
from pathlib import Path

from core.constraints import CONSTRAINTS
from core.archetypes import ARCHETYPES
from core.config import PipelineConfig
from pipeline.quality_validator import validate_output


def get_visual_clips(archetype_name: str, script: str, duration: float, use_multi_asset: bool = True):
    """Select visual assets for the story."""
    from pipeline.asset_manager import AssetManager
    asset_manager = AssetManager()
    asset_manager.scan_and_index()
    
    if use_multi_asset:
        # Use advanced multi-asset selection
        from pipeline.advanced_visual_assembler import AdvancedAssetSelector
        selector = AdvancedAssetSelector(asset_manager)
        clips = selector.select_clips_for_script(
            script, archetype_name, duration,
            num_segments=PipelineConfig.num_clip_segments
        )
        if clips:
            return clips, True
    
    # Fallback to single asset
    visual_path = asset_manager.select_visual_for_script(script, archetype_name)
    return visual_path, False


def extract_thumbnail(video_path: str, output_path: str, timestamp_ratio: float = 0.5) -> str:
    """Extract a thumbnail frame from the video."""
    try:
        from moviepy.editor import VideoFileClip
        from PIL import Image
        
        clip = VideoFileClip(video_path)
        timestamp = clip.duration * timestamp_ratio
        frame = clip.get_frame(timestamp)
        
        img = Image.fromarray(frame)
        img.save(output_path, "JPEG", quality=95)
        
        clip.close()
        return output_path
        
    except Exception as e:
        print(f"      Warning: Could not extract thumbnail: {e}")
        return None


def print_banner():
    """Print stylish pipeline banner."""
    print()
    print("╔" + "═" * 50 + "╗")
    print("║" + " PlotFlicks Pipeline v3.0 ".center(50) + "║")
    print("║" + " YouTube Shorts Generator (15-60s) ".center(50) + "║")
    print("╚" + "═" * 50 + "╝")
    print()


def main():
    # Parse command-line arguments
    parser = argparse.ArgumentParser(description="PlotFlicks Shorts Generator")
    parser.parse_args()

    constraints = CONSTRAINTS
    config = PipelineConfig
    
    print_banner()
    
    # Step 1: Load configuration
    print("[1/7] 📋 Loading configuration...")
    print("      Mode: SHORTS")
    print(f"      Max words: {constraints.max_word_count}")
    print(f"      AI Provider: {config.ai_provider}")
    print(f"      Chatterbox TTS: {'Enabled (CPU)' if config.use_chatterbox else 'Disabled'}")
    print(f"      Multi-asset editing: {'Enabled' if config.use_multi_asset_editing else 'Disabled'}")
    
    # Step 2: Select archetype
    print("\n[2/7] 🎭 Selecting story archetype...")
    archetype = random.choice(ARCHETYPES)
    print(f"      Selected: {archetype.name}")
    print(f"      Theme: {archetype.description}")
    
    # Step 3: Generate story (AI-powered with fallback)
    print("\n[3/7] 📝 Generating story...")
    
    if config.use_ai_stories:
        print(f"      Using AI generation ({config.ai_provider.upper()})...")
        try:
            from pipeline.ai_story_generator import generate_ai_story
            story = generate_ai_story(archetype, constraints, provider=config.ai_provider)
            print(f"      ✓ AI-generated story")
        except Exception as e:
            print(f"      Warning: AI generation failed: {e}")
            if config.ai_fallback_to_templates:
                print("      Falling back to template generation...")
                from pipeline.dynamic_story_generator import generate_dynamic_story
                story = generate_dynamic_story(archetype, constraints)
            else:
                print(f"      ❌ ERROR: Story generation failed")
                sys.exit(1)
    else:
        from pipeline.dynamic_story_generator import generate_dynamic_story
        story = generate_dynamic_story(archetype, constraints)
    
    print(f"      Hook: \"{story.hook_line}\"")
    print(f"      Category: {story.content_category}")
    print(f"      Mood: {story.mood}")
    print(f"      Duration: {story.duration_seconds:.1f}s")
    print(f"      Word count: {len(story.voice_script.split())}")
    print(f"      Subtitle segments: {len(story.subtitle_script)}")
    
    # Step 4: Generate metadata (with AI enhancement)
    print("\n[4/7] 🏷️ Generating viral metadata...")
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
    
    # Step 5: Generate audio (premium TTS + mastering + music + SFX)
    print("\n[5/7] 🎙️ Generating premium audio...")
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
    
    # Step 6: Assemble video (with advanced multi-asset editing)
    print("\n[6/7] 🎬 Assembling cinematic video...")
    try:
        # Get visual assets
        visual_result, is_multi_asset = get_visual_clips(
            archetype.name, 
            story.voice_script,
            story.duration_seconds,
            use_multi_asset=config.use_multi_asset_editing
        )
        
        # Create output paths
        safe_title = "".join(c for c in metadata.title if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_title = safe_title.replace(' ', '_')[:50]
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        folder_name = f"{safe_title}_{timestamp}"
        
        content_base = Path(r"H:\Personal\Yt videos\PlotFlicks\content")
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
        
        # Extract thumbnail
        thumbnail_path = short_dir / f"{safe_title}_thumbnail.jpg"
        thumb_result = extract_thumbnail(str(output_path), str(thumbnail_path), 0.4)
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
            f.write(f"📅 Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(f"📜 FULL SCRIPT:\n{story.voice_script}\n")
        print(f"      Metadata: {metadata_path.name}")
        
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
    
    # Step 7: Validate and queue
    print("\n[7/7] ✅ Validating output...")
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
