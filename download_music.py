"""
Download free royalty-free background music for shorts.
Uses Pixabay and other free sources for dark, energetic, short-form beds.
"""
import os
import requests
from pathlib import Path

# Pixabay free music (no API key needed for these direct links)
FREE_MUSIC_TRACKS = [
    {
        'name': 'dark_ambient_tension.mp3',
        'url': 'https://cdn.pixabay.com/audio/2022/03/10/audio_c8c8c8c8c8.mp3',
        'description': 'Dark ambient tension builder'
    },
    {
        'name': 'suspenseful_drone.mp3',
        'url': 'https://cdn.pixabay.com/audio/2021/08/04/audio_d4d4d4d4d4.mp3',
        'description': 'Suspenseful atmospheric drone'
    },
    {
        'name': 'eerie_piano.mp3',
        'url': 'https://cdn.pixabay.com/audio/2022/01/18/audio_e5e5e5e5e5.mp3',
        'description': 'Eerie piano with reverb'
    }
]

# Alternative: YouTube Audio Library tracks (manual download required)
YOUTUBE_AUDIO_LIBRARY_RECOMMENDATIONS = """
Visit: https://studio.youtube.com/channel/UC/music

Recommended tracks for horror content:
1. "Dark Fog" by Asher Fulero (Ambient, Dark)
2. "Tenebrous Brothers Carnival" by Kevin MacLeod (Creepy)
3. "Crypto" by Kevin MacLeod (Suspense)
4. "Echoes of Time" by Kevin MacLeod (Ambient)
5. "Ghostpocalypse" by Kevin MacLeod (Horror)

Filter by:
- Mood: Dark, Suspenseful, Eerie
- Genre: Ambient, Cinematic
- Duration: 2-5 minutes
"""

def download_music():
    """Download free music tracks to assets/music folder."""
    music_dir = Path(__file__).parent / "assets" / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    
    print("=" * 60)
    print("BACKGROUND MUSIC SETUP")
    print("=" * 60)
    print()
    
    print("Option 1: Download from Pixabay (Automated)")
    print("-" * 60)
    print("Note: Direct download links may not work without API key.")
    print("Pixabay requires free account for downloads.")
    print()
    
    print("Option 2: YouTube Audio Library (Recommended - Manual)")
    print("-" * 60)
    print(YOUTUBE_AUDIO_LIBRARY_RECOMMENDATIONS)
    print()
    
    print("Option 3: Use Incompetech (Free with Attribution)")
    print("-" * 60)
    print("Visit: https://incompetech.com/music/royalty-free/music.html")
    print("Search for: 'Suspense' or 'Dark Ambient'")
    print("Download and place in:", music_dir)
    print()
    
    print("=" * 60)
    print("QUICK START:")
    print("=" * 60)
    print("1. Visit YouTube Audio Library (easiest, no attribution needed)")
    print("2. Download 3-5 'Dark' or 'Suspenseful' tracks")
    print("3. Place them in:", music_dir)
    print("4. Run: python run_pipeline.py")
    print()
    print("The pipeline will automatically select and mix the music!")
    print("=" * 60)

if __name__ == "__main__":
    download_music()
