import sys
import random
import os
from datetime import datetime
from pathlib import Path

from core.constraints import CONSTRAINTS
from core.archetypes import ARCHETYPES
from pipeline.visual_assembler import assemble_video
from pipeline.quality_validator import validate_output


def get_visual_path(archetype_name: str, script: str) -> str:
    from pipeline.asset_manager import AssetManager
    asset_manager = AssetManager()
    asset_manager.scan_and_index()
    return asset_manager.select_visual_for_script(script, archetype_name)


def main():
    print("=" * 50)
    print("PlotFlicks Pipeline")
    print("=" * 50)
    
    print("\n[1/7] Loading constraints...")
    constraints = CONSTRAINTS
    print(f"      Max words: {constraints.max_word_count}")
    print(f"      Style: {constraints.language_style}")
    print("\n[2/7] Selecting archetype...")
    archetype = random.choice(ARCHETYPES)
    print(f"      Selected: {archetype.name}")
    print(f"      Description: {archetype.description}")
    
    print("\n[3/7] Generating story...")
    from pipeline.dynamic_story_generator import generate_dynamic_story
    try:
        story = generate_dynamic_story(archetype, constraints)
        print(f"      Hook: \"{story.hook_line}\"")
        print(f"      Duration: {story.duration_seconds:.1f}s")
        print(f"      Word count: {len(story.voice_script.split())}")
    except ValueError as e:
        print(f"      ERROR: {e}")
        sys.exit(1)
    
    from pipeline.metadata_generator import generate_metadata
    metadata = generate_metadata(story, archetype.name)
    print(f"      Title: \"{metadata.title}\"")
    
    print("\n[4/5] Generating audio...")
    from pipeline.audio_generator import generate_audio
    audio_path = Path(__file__).parent / "output" / "temp" / f"audio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
    audio_path.parent.mkdir(parents=True, exist_ok=True)  # Ensure temp folder exists
    try:
        audio_duration = generate_audio(story.voice_script, archetype.name, str(audio_path))
        print(f"      Audio generated: {audio_path.name} ({audio_duration:.1f}s)")
        # Update story duration to match actual audio
        story.duration_seconds = audio_duration
    except Exception as e:
        print(f"      ERROR: Failed to generate audio: {e}")
        sys.exit(1)
    
    print("\n[5/5] Assembling video...")
    try:
        visual_path = get_visual_path(archetype.name, story.voice_script)
        print(f"      Using visual: {Path(visual_path).name}")
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        short_id = f"plotflick_{timestamp}"
        
        # Create structured output directory
        short_dir = Path(__file__).parent / "output" / "shorts" / short_id
        short_dir.mkdir(parents=True, exist_ok=True)
        
        output_path = short_dir / f"{short_id}.mp4"
        
        assemble_video(story, visual_path, str(output_path), str(audio_path))
        print(f"      Output: {output_path.name}")
        
        # Save metadata text file
        metadata_path = short_dir / "metadata.txt"
        with open(metadata_path, "w", encoding="utf-8") as f:
            f.write(f"Title: {metadata.title}\n")
            f.write(f"Description:\n{metadata.description}\n\n")
            f.write(f"Tags: {', '.join(metadata.tags)}\n")
            f.write(f"Archetype: {archetype.name}\n")
            f.write(f"Duration: {story.duration_seconds:.1f}s\n")
            f.write(f"Script:\n{story.voice_script}\n")
        print(f"      Metadata saved to: {metadata_path.name}")
        
        # Cleanup audio
        if audio_path.exists():
            try:
                os.remove(audio_path)
                print(f"      Cleaned up temporary audio: {audio_path.name}")
            except Exception as e:
                print(f"      Warning: Failed to delete audio: {e}")

    except FileNotFoundError as e:
        print(f"      ERROR: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"      ERROR: Failed to assemble video: {e}")
        sys.exit(1)
    
    print("\n[6/6] Validating output...")
    # Note: validate_output might need updates if it expects specific paths, 
    # but for now we pass the new output path.
    try:
        result = validate_output(story, str(output_path), constraints)
    except Exception as e:
        print(f"      Warning: Validation skipped due to error: {e}")

    # Add to queue
    try:
        from backend.queue_manager import QueueManager
        qm = QueueManager()
        short_data = {
            'id': short_id,
            'video_path': str(output_path),
            'script': story.voice_script,
            'titles': [metadata.title],
            'archetype': archetype.name,
            'duration': story.duration_seconds,
            'hook': story.hook_line,
            'description': metadata.description,
            'tags': metadata.tags
        }
        qm.add_short(short_data)
        print(f"      Added to queue as 'pending_approval'")
    except Exception as e:
        print(f"      Warning: Failed to add to queue: {e}")
    
    print("\n" + "=" * 50)
    print("Pipeline complete!")
    print(f"Short Location: {short_dir}")
    print("=" * 50)


if __name__ == "__main__":
    main()
