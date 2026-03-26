"""
Check video assets for corruption and optionally remove problematic files.
"""
import os
from pathlib import Path
from moviepy.editor import VideoFileClip

def check_video_integrity(video_path):
    """Check if a video file can be read completely."""
    try:
        clip = VideoFileClip(str(video_path))
        duration = clip.duration
        
        # Try to read frames at different points
        test_points = [0, duration * 0.25, duration * 0.5, duration * 0.75, duration - 0.1]
        
        for t in test_points:
            if t >= 0 and t < duration:
                try:
                    frame = clip.get_frame(t)
                except Exception as e:
                    clip.close()
                    return False, f"Error at {t:.2f}s: {str(e)}"
        
        clip.close()
        return True, "OK"
    except Exception as e:
        return False, f"Failed to load: {str(e)}"

def scan_video_assets():
    """Scan all video assets and report issues."""
    assets_dir = Path(__file__).parent / "assets" / "visuals"
    
    if not assets_dir.exists():
        print("Assets directory not found!")
        return
    
    video_files = list(assets_dir.glob("*.mp4"))
    
    print("=" * 70)
    print(f"SCANNING {len(video_files)} VIDEO ASSETS")
    print("=" * 70)
    print()
    
    corrupted = []
    clean = []
    
    for i, video_path in enumerate(video_files, 1):
        print(f"[{i}/{len(video_files)}] Checking {video_path.name}...", end=" ")
        
        is_ok, message = check_video_integrity(video_path)
        
        if is_ok:
            print("OK")
            clean.append(video_path)
        else:
            print(f"CORRUPTED - {message}")
            corrupted.append((video_path, message))
    
    print()
    print("=" * 70)
    print("RESULTS")
    print("=" * 70)
    print(f"Clean videos: {len(clean)}")
    print(f"Corrupted videos: {len(corrupted)}")
    print()
    
    if corrupted:
        print("CORRUPTED FILES:")
        print("-" * 70)
        for video_path, message in corrupted:
            print(f"  - {video_path.name}")
            print(f"    Issue: {message}")
        print()
        
        # Ask if user wants to remove them
        response = input("Remove corrupted files? (y/n): ").strip().lower()
        
        if response == 'y':
            for video_path, _ in corrupted:
                try:
                    video_path.unlink()
                    print(f"  Removed: {video_path.name}")
                except Exception as e:
                    print(f"  Failed to remove {video_path.name}: {e}")
            print()
            print(f"Removed {len(corrupted)} corrupted files.")
        else:
            print("Keeping all files. Warnings will continue to appear.")
    else:
        print("All video files are clean!")
    
    print()
    print(f"Remaining videos: {len(clean) if corrupted else len(video_files)}")
    print("=" * 70)

if __name__ == "__main__":
    scan_video_assets()
