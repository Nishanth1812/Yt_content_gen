import os
import json
import random
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass
from typing import Optional


@dataclass
class VisualAsset:
    filename: str
    theme: str
    duration: float
    loopable: bool
    usage_count: int = 0
    last_used: Optional[str] = None


class AssetManager:
    def __init__(self, assets_dir: str = "assets/visuals"):
        self.assets_dir = Path(assets_dir)
        self.index_path = self.assets_dir / "index.json"
        self.index = self._load_index()
    
    def _load_index(self) -> dict:
        if self.index_path.exists():
            with open(self.index_path, 'r') as f:
                return json.load(f)
        return {"videos": []}
    
    def _save_index(self):
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.index_path, 'w') as f:
            json.dump(self.index, f, indent=2)
    
    def scan_and_index(self):
        video_files = list(self.assets_dir.glob("*.mp4"))
        existing_files = {v['filename'] for v in self.index['videos']}
        
        for video_path in video_files:
            if video_path.name not in existing_files:
                theme = self._categorize_visual(video_path.name)
                self.index['videos'].append({
                    'filename': video_path.name,
                    'theme': theme,
                    'duration': 0.0,
                    'loopable': True,
                    'usage_count': 0,
                    'last_used': None
                })
        
        self._save_index()
    
    def _categorize_visual(self, filename: str) -> str:
        filename_lower = filename.lower()
        
        if any(word in filename_lower for word in ['hallway', 'corridor', 'hall']):
            return 'hallway'
        elif any(word in filename_lower for word in ['room', 'bedroom', 'living']):
            return 'room'
        elif any(word in filename_lower for word in ['office', 'desk', 'workspace']):
            return 'office'
        elif any(word in filename_lower for word in ['mirror', 'reflection']):
            return 'mirror'
        elif any(word in filename_lower for word in ['outdoor', 'forest', 'path', 'street']):
            return 'outdoor'
        else:
            return 'abstract'
    
    def _archetype_to_theme(self, archetype_name: str) -> str:
        mapping = {
            'The Watcher': 'outdoor',
            'The Loop': 'hallway',
            'The Door': 'hallway',
            'The Mirror': 'mirror',
            'The Message': 'office',
            'The Visitor': 'room',
            'The Sound': 'room',
            'The Memory': 'room',
            'The Empty Room': 'room',
            'The Following': 'outdoor',
        }
        return mapping.get(archetype_name, 'abstract')
    
    def select_visual_for_script(self, script_text: str, archetype_name: str) -> str:
        """Selects the best visual based on script keywords and archetype."""
        script_lower = script_text.lower()
        
        # Keyword mapping to themes
        keywords = {
            'hallway': ['hall', 'corridor', 'door', 'walking', 'endless'],
            'room': ['room', 'wall', 'corner', 'window', 'bed', 'sleep'],
            'office': ['desk', 'computer', 'screen', 'work', 'file'],
            'mirror': ['mirror', 'reflection', 'face', 'look', 'myself'],
            'outdoor': ['tree', 'forest', 'sky', 'outside', 'rain', 'darkness', 'road'],
        }
        
        # Score themes based on script content
        scores = {theme: 0 for theme in keywords}
        for theme, words in keywords.items():
            for word in words:
                if word in script_lower:
                    scores[theme] += 1
        
        # Boost the archetype's preferred theme
        archetype_theme = self._archetype_to_theme(archetype_name)
        if archetype_theme in scores:
            scores[archetype_theme] += 2
            
        # Select best theme
        best_theme = max(scores, key=scores.get)
        if scores[best_theme] == 0:
            best_theme = archetype_theme # Fallback
            
        print(f"      Visual Selection: Theme='{best_theme}' (Score: {scores[best_theme]})")
        
        # Find videos with this theme
        sorted_videos = sorted(
            self.index['videos'],
            key=lambda v: (v['usage_count'], v['last_used'] or '')
        )
        
        theme_matches = [v for v in sorted_videos if v['theme'] == best_theme]
        if not theme_matches:
            theme_matches = sorted_videos
        
        if theme_matches:
            selected = theme_matches[0]
        else:
            if not self.index['videos']:
                 raise FileNotFoundError("No visual assets found. Please run asset_manager.py to download assets.")
            selected = random.choice(self.index['videos'])
        
        selected['usage_count'] += 1
        selected['last_used'] = datetime.now().isoformat()
        self._save_index()
        
        return str(self.assets_dir / selected['filename'])
    
    def get_stats(self) -> dict:
        total = len(self.index['videos'])
        by_theme = {}
        for video in self.index['videos']:
            theme = video['theme']
            by_theme[theme] = by_theme.get(theme, 0) + 1
        
        return {
            'total_videos': total,
            'by_theme': by_theme,
            'most_used': max(self.index['videos'], key=lambda v: v['usage_count']) if total > 0 else None,
            'least_used': min(self.index['videos'], key=lambda v: v['usage_count']) if total > 0 else None
        }
    def download_stock_videos(self, api_key: str, count: int = 10):
        import requests
        
        queries = ["horror", "scary", "dark forest", "liminal space", "creepy hallway", "abandoned building"]
        headers = {"Authorization": api_key}
        
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        
        downloaded = 0
        for query in queries:
            if downloaded >= count:
                break
                
            print(f"Searching Pexels for '{query}'...")
            url = f"https://api.pexels.com/videos/search?query={query}&per_page=5&orientation=portrait&size=medium"
            
            try:
                response = requests.get(url, headers=headers)
                response.raise_for_status()
                data = response.json()
                
                for video in data.get('videos', []):
                    if downloaded >= count:
                        break
                        
                    # Get the best quality video file (usually the first one or specific width)
                    video_files = video.get('video_files', [])
                    if not video_files:
                        continue
                        
                    # Prefer HD quality
                    best_file = next((f for f in video_files if f['height'] >= 720), video_files[0])
                    link = best_file['link']
                    
                    # Extract descriptive slug from URL
                    # URL format: https://www.pexels.com/video/slug-id/
                    video_url = video.get('url', '')
                    slug = "stock_footage"
                    if video_url:
                        try:
                            # Remove trailing slash and get last segment
                            parts = video_url.strip('/').split('/')
                            last_part = parts[-1]
                            # Remove the numeric ID from the end of the slug
                            if '-' in last_part:
                                slug = '-'.join(last_part.split('-')[:-1])
                            else:
                                slug = last_part
                        except Exception:
                            pass
                    
                    # Clean slug
                    slug = "".join(c for c in slug if c.isalnum() or c in ('-', '_'))
                    
                    filename = f"{slug}_{video['id']}.mp4"
                    filepath = self.assets_dir / filename
                    
                    # Check for old filename format and rename if exists
                    old_filename = f"pexels_{video['id']}.mp4"
                    old_filepath = self.assets_dir / old_filename
                    if old_filepath.exists():
                        print(f"  Renaming {old_filename} to {filename}...")
                        old_filepath.rename(filepath)
                    
                    if not filepath.exists():
                        print(f"  Downloading {filename}...")
                        with requests.get(link, stream=True) as r:
                            r.raise_for_status()
                            with open(filepath, 'wb') as f:
                                for chunk in r.iter_content(chunk_size=8192):
                                    f.write(chunk)
                        downloaded += 1
                    else:
                        print(f"  Skipping {filename} (already exists)")
                        
            except Exception as e:
                print(f"  Error searching/downloading for '{query}': {e}")

if __name__ == "__main__":
    from dotenv import load_dotenv
    # Explicitly load from project root
    env_path = Path(__file__).parent.parent / '.env'
    load_dotenv(dotenv_path=env_path)
    
    api_key = os.getenv("PEXELS_API_KEY")
    if not api_key or "your_pexels_api_key" in api_key:
        print(f"ERROR: PEXELS_API_KEY not found or invalid in {env_path}")
        print(f"Current value: {api_key}")
    else:
        manager = AssetManager()
        print("Starting stock footage download...")
        manager.download_stock_videos(api_key, count=20)
        print("Indexing assets...")
        manager.scan_and_index()
        print("Done!")
        print(json.dumps(manager.get_stats(), indent=2))
