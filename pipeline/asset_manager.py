import json
import random
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass
from typing import Optional

from core.config import PipelineConfig


@dataclass
class VisualAsset:
    filename: str
    theme: str
    duration: float
    loopable: bool
    usage_count: int = 0
    last_used: Optional[str] = None


class AssetManager:
    # Minimum videos before an asset can be reused (reduced for small pools)
    COOLDOWN_VIDEOS = 5
    
    def __init__(self, assets_dir: str | None = None):
        self.assets_dir = Path(assets_dir or PipelineConfig.visuals_dir)
        self.index_path = self.assets_dir / "index.json"
        self.index = self._load_index()
    
    def _load_index(self) -> dict:
        if self.index_path.exists():
            with open(self.index_path, 'r') as f:
                data = json.load(f)
                # Ensure usage_history exists
                if 'usage_history' not in data:
                    data['usage_history'] = []
                return data
        return {"videos": [], "usage_history": []}
    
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
        """Enhanced categorization with comprehensive horror-themed keyword detection."""
        filename_lower = filename.lower().replace('-', ' ').replace('_', ' ')
        
        # Priority-ordered theme detection (most specific first)
        theme_keywords = {
            'horror_creature': {
                'keywords': ['zombie', 'clown', 'ghost', 'monster', 'creature', 'demon', 'witch'],
                'theme': 'horror'
            },
            'hallway': {
                'keywords': ['hallway', 'corridor', 'hall', 'passage', 'tunnel'],
                'theme': 'hallway'
            },
            'mirror': {
                'keywords': ['mirror', 'reflection', 'glass'],
                'theme': 'mirror'
            },
            'room_interior': {
                'keywords': ['room', 'bedroom', 'living', 'dark room', 'empty room', 'abandoned', 'building'],
                'theme': 'room'
            },
            'doorway': {
                'keywords': ['door', 'doorway', 'entrance', 'exit', 'threshold'],
                'theme': 'doorway'
            },
            'forest_outdoor': {
                'keywords': ['forest', 'woods', 'tree', 'path', 'walking', 'street', 'outdoor', 'outside'],
                'theme': 'outdoor'
            },
            'atmospheric': {
                'keywords': ['rain', 'night', 'moon', 'sky', 'cloud', 'fog', 'mist', 'dark', 'shadow'],
                'theme': 'atmospheric'
            },
            'fire_light': {
                'keywords': ['fire', 'flame', 'candle', 'light', 'burning', 'glow'],
                'theme': 'atmospheric'
            },
            'human_subject': {
                'keywords': ['person', 'woman', 'man', 'girl', 'boy', 'silhouette', 'figure', 'hand'],
                'theme': 'figure'
            },
            'creepy_vibe': {
                'keywords': ['creepy', 'scary', 'horror', 'eerie', 'spooky', 'weird', 'strange'],
                'theme': 'horror'
            },
        }
        
        # Score each theme based on keyword matches
        scores = {}
        for category, data in theme_keywords.items():
            score = sum(1 for kw in data['keywords'] if kw in filename_lower)
            if score > 0:
                theme = data['theme']
                scores[theme] = scores.get(theme, 0) + score
        
        # Return highest scoring theme, or 'atmospheric' as fallback (better than 'abstract')
        if scores:
            return max(scores, key=scores.get)
        
        # Fallback based on any remaining patterns
        if any(word in filename_lower for word in ['cave', 'water', 'river', 'mountain']):
            return 'outdoor'
        
        return 'atmospheric'  # Better default than 'abstract'
    
    def _archetype_to_theme(self, archetype_name: str) -> list:
        """Map archetypes to primary visual themes (returns list for flexibility)."""
        mapping = {
            'Unsettling Mystery': ['atmospheric', 'hallway', 'room'],
            'Reddit Confession': ['room', 'figure', 'atmospheric'],
            'Dark Psychology': ['figure', 'mirror', 'room'],
            'Shocking Reveal': ['figure', 'horror', 'atmospheric'],
            'Controversial Take': ['hallway', 'figure', 'atmospheric'],
            'Social Commentary': ['outdoor', 'figure', 'atmospheric'],
            'Motivational Switch': ['outdoor', 'figure', 'atmospheric'],
            'You Won\'t Believe This': ['room', 'figure', 'atmospheric'],
            'Conspiracy Spiral': ['hallway', 'atmospheric', 'outdoor'],
            'Creepy Personal Story': ['mirror', 'room', 'figure'],
        }
        return mapping.get(archetype_name, ['atmospheric', 'room', 'outdoor'])
    
    def _analyze_script_mood(self, script_text: str) -> dict:
        """Analyze script for emotional mood to guide visual selection."""
        script_lower = script_text.lower()
        
        # Mood indicators with associated visual preferences
        mood_keywords = {
            'tension': {
                'keywords': ['watching', 'following', 'closer', 'behind', 'waiting', 'listening', 'stalking'],
                'themes': ['outdoor', 'figure', 'atmospheric'],
            },
            'dread': {
                'keywords': ['dark', 'shadow', 'empty', 'alone', 'silent', 'cold', 'wrong', 'fear'],
                'themes': ['atmospheric', 'room', 'hallway'],
            },
            'revelation': {
                'keywords': ['realized', 'saw', 'face', 'eyes', 'found', 'discovered', 'truth', 'revealed'],
                'themes': ['figure', 'mirror', 'horror'],
            },
            'disorientation': {
                'keywords': ['loop', 'repeat', 'again', 'same', 'glitch', 'wrong', 'different', 'stuck'],
                'themes': ['hallway', 'atmospheric', 'room'],
            },
            'supernatural': {
                'keywords': ['ghost', 'spirit', 'dead', 'haunted', 'paranormal', 'creature'],
                'themes': ['horror', 'atmospheric', 'figure'],
            },
        }
        
        mood_scores = {}
        for mood, data in mood_keywords.items():
            score = sum(1 for word in data['keywords'] if word in script_lower)
            if score > 0:
                mood_scores[mood] = {'score': score, 'themes': data['themes']}
        
        return mood_scores
    
    def _calculate_usage_decay(self, video: dict) -> float:
        """Calculate a decay penalty based on recent usage."""
        usage_count = video.get('usage_count', 0)
        last_used = video.get('last_used')
        filename = video.get('filename', '')
        
        # Check if video is in cooldown (used in last 10 videos)
        usage_history = self.index.get('usage_history', [])
        if filename in usage_history[-self.COOLDOWN_VIDEOS:]:
            return 1000.0  # Effectively block this video
        
        # Base penalty from usage count (exponential decay)
        usage_penalty = usage_count * 2.0
        
        # Additional penalty if used recently (time-based)
        if last_used:
            try:
                last_used_dt = datetime.fromisoformat(last_used)
                hours_since = (datetime.now() - last_used_dt).total_seconds() / 3600
                if hours_since < 24:
                    usage_penalty += (24 - hours_since) * 0.5
            except:
                pass
        
        return usage_penalty
    
    def _record_usage(self, filename: str):
        """Record video usage in history for cooldown tracking."""
        if 'usage_history' not in self.index:
            self.index['usage_history'] = []
        
        self.index['usage_history'].append(filename)
        
        # Keep only last 50 entries to prevent bloat
        if len(self.index['usage_history']) > 50:
            self.index['usage_history'] = self.index['usage_history'][-50:]
    
    def select_visual_for_script(self, script_text: str, archetype_name: str) -> str:
        """Selects the best visual based on script content, mood, archetype, with usage decay."""
        script_lower = script_text.lower()
        
        # Enhanced keyword mapping matching new theme categories
        keywords = {
            'hallway': {
                'terms': ['hall', 'corridor', 'door', 'walking', 'endless', 'passage', 'exit', 'entrance'],
                'weight': 1.5,
            },
            'room': {
                'terms': ['room', 'wall', 'corner', 'window', 'bed', 'sleep', 'ceiling', 'floor', 'furniture', 'inside'],
                'weight': 1.0,
            },
            'doorway': {
                'terms': ['door', 'doorway', 'threshold', 'entrance', 'knock', 'opened', 'closed'],
                'weight': 1.5,
            },
            'mirror': {
                'terms': ['mirror', 'reflection', 'face', 'glass', 'stare', 'myself', 'looking'],
                'weight': 2.0,
            },
            'outdoor': {
                'terms': ['tree', 'forest', 'sky', 'outside', 'road', 'street', 'path', 'woods', 'nature'],
                'weight': 1.0,
            },
            'atmospheric': {
                'terms': ['dark', 'shadow', 'night', 'fog', 'rain', 'cold', 'empty', 'silence', 'alone'],
                'weight': 1.0,
            },
            'figure': {
                'terms': ['person', 'figure', 'someone', 'standing', 'watching', 'shadow', 'silhouette', 'face', 'eyes'],
                'weight': 1.2,
            },
            'horror': {
                'terms': ['creature', 'monster', 'ghost', 'dead', 'blood', 'scream', 'fear', 'terror'],
                'weight': 1.5,
            },
        }
        
        # Score themes based on script content
        scores = {theme: 0.0 for theme in keywords}
        for theme, data in keywords.items():
            for term in data['terms']:
                if term in script_lower:
                    scores[theme] += data['weight']
        
        # Analyze mood and boost relevant themes
        mood_scores = self._analyze_script_mood(script_text)
        for mood, mood_data in mood_scores.items():
            for theme in mood_data.get('themes', []):
                if theme in scores:
                    scores[theme] += mood_data['score'] * 0.5
        
        # Boost the archetype's preferred themes (now a list)
        archetype_themes = self._archetype_to_theme(archetype_name)
        for i, theme in enumerate(archetype_themes):
            if theme in scores:
                scores[theme] += 3 - i  # Primary = +3, secondary = +2, tertiary = +1
        
        # Select best theme
        best_theme = max(scores, key=scores.get)
        if scores[best_theme] == 0:
            best_theme = archetype_themes[0] if archetype_themes else 'atmospheric'
        
        print(f"      Visual Selection: Theme='{best_theme}' (Score: {scores[best_theme]:.1f})")
        
        # Find matching videos with usage decay scoring
        video_scores = []
        for video in self.index['videos']:
            theme_match = 0
            if video['theme'] == best_theme:
                theme_match = 10  # Primary match
            elif video['theme'] in archetype_themes:
                theme_match = 5  # Secondary match
            elif video['theme'] in ['atmospheric', 'figure', 'horror']:
                theme_match = 2  # Fallback horror-appropriate
            
            if theme_match > 0:
                decay_penalty = self._calculate_usage_decay(video)
                final_score = theme_match - decay_penalty + random.uniform(0, 5)  # Higher randomness for variety
                video_scores.append((video, final_score))
        
        # Sort by score (higher is better)
        video_scores.sort(key=lambda x: x[1], reverse=True)
        
        # Fallback: if no matches, use all videos sorted by decay
        if not video_scores:
            print(f"      Fallback: No theme matches, using decay-sorted pool")
            for video in self.index['videos']:
                decay_penalty = self._calculate_usage_decay(video)
                final_score = -decay_penalty + random.uniform(0, 6)  # Strong randomness for fallback
                video_scores.append((video, final_score))
            video_scores.sort(key=lambda x: x[1], reverse=True)
        
        if not video_scores:
            if not self.index['videos']:
                raise FileNotFoundError("No visual assets found. Please run asset_manager.py to download assets.")
            # Ultimate fallback
            selected = random.choice(self.index['videos'])
        else:
            # Pick from top 3 candidates for variety
            top_candidates = video_scores[:3] if len(video_scores) >= 3 else video_scores
            selected = random.choice(top_candidates)[0]  # [0] = video dict
        
        selected['usage_count'] += 1
        selected['last_used'] = datetime.now().isoformat()
        self._record_usage(selected['filename'])  # Record for cooldown tracking
        self._save_index()
        
        # Show cooldown info
        cooldown_remaining = max(0, self.COOLDOWN_VIDEOS - 1)  # -1 because just added
        print(f"      Selected: {selected['filename']} (cooldown: {cooldown_remaining} videos)")
        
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
    
    def rebuild_index(self, reset_usage: bool = True):
        """Rebuild the index with updated categorization for all videos."""
        print("Rebuilding video index with enhanced categorization...")
        for video in self.index['videos']:
            old_theme = video['theme']
            new_theme = self._categorize_visual(video['filename'])
            video['theme'] = new_theme
            if reset_usage:
                video['usage_count'] = 0
                video['last_used'] = None
            if old_theme != new_theme:
                print(f"  {video['filename']}: '{old_theme}' -> '{new_theme}'")
        self._save_index()
        print(f"Index rebuilt. {len(self.index['videos'])} videos categorized.")
        return self.get_stats()
    
    def download_topic_visuals(self, api_key: str, queries: list[str], max_total: int = 8) -> int:
        """
        Download topic-relevant stock videos from Pexels into the shared pool.
        Skips files already on disk (by Pexels video ID) and re-indexes afterwards.
        
        Args:
            api_key: Pexels API key
            queries: List of search queries (e.g. ["university campus", "college student"])
            max_total: Maximum total videos to download
            
        Returns:
            Number of new videos downloaded
        """
        import requests
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        headers = {"Authorization": api_key}
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        
        # Collect Pexels IDs already on disk to avoid re-downloading
        existing_ids: set[int] = set()
        for f in self.assets_dir.glob("*.mp4"):
            stem = f.stem
            parts = stem.rsplit('_', 1)
            if len(parts) == 2 and parts[-1].isdigit():
                existing_ids.add(int(parts[-1]))
        
        # Phase 1: API search (sequential, cheap) — collect download candidates
        candidates: list[tuple[str, Path, dict]] = []
        matched_sources: dict[int, dict] = {}
        for query in queries:
            if len(candidates) >= max_total:
                break
            
            try:
                response = requests.get(
                    "https://api.pexels.com/v1/videos/search",
                    headers=headers,
                    params={
                        "query": query,
                        "per_page": 5,
                        "orientation": "portrait",
                        "size": "medium",
                    },
                    timeout=15,
                )
                response.raise_for_status()
                data = response.json()

                for video in data.get("videos", []):
                    if len(candidates) >= max_total:
                        break
                    video_id = int(video["id"])
                    user = video.get("user") or {}
                    source = {
                        "provider": "pexels",
                        "video_id": video_id,
                        "video_url": str(video.get("url", "")),
                        "creator": str(user.get("name", "")),
                        "creator_url": str(user.get("url", "")),
                        "query": query,
                        "license": "Pexels License",
                    }
                    if video_id in existing_ids:
                        matched_sources[video_id] = source
                        continue
                    
                    video_files = video.get('video_files', [])
                    if not video_files:
                        continue
                    
                    best_file = next(
                        (item for item in video_files if item.get("height", 0) >= 720),
                        video_files[0],
                    )
                    link = best_file["link"]
                    
                    slug = "stock_footage"
                    video_url = video.get("url", "")
                    if video_url:
                        try:
                            parts = video_url.strip('/').split('/')
                            last_part = parts[-1]
                            if '-' in last_part:
                                slug = '-'.join(last_part.split('-')[:-1])
                        except Exception:
                            pass
                    
                    slug = "".join(c for c in slug if c.isalnum() or c in ('-', '_'))
                    filename = f"{slug}_{video['id']}.mp4"
                    filepath = self.assets_dir / filename
                    
                    if not filepath.exists():
                        candidates.append((link, filepath, source))
            
            except Exception as e:
                print(f"      Warning: Pexels search failed for '{query}': {e}")
        
        # Phase 2: Concurrent file downloads (network-bound, parallelized)
        downloaded = 0
        
        def _download_one(item: tuple[str, Path, dict]) -> bool:
            link, filepath, _source = item
            try:
                with requests.get(link, stream=True, timeout=30) as r:
                    r.raise_for_status()
                    with open(filepath, 'wb') as f:
                        for chunk in r.iter_content(chunk_size=8192):
                            f.write(chunk)
                return True
            except Exception as e:
                print(f"      Warning: Pexels download failed for '{filepath.name}': {e}")
                if filepath.exists():
                    try:
                        filepath.unlink()
                    except Exception:
                        pass
                return False
        
        max_workers = max(1, int(getattr(PipelineConfig, "asset_download_workers", 4)))
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="pexels-dl") as pool:
            futures = {pool.submit(_download_one, c): c for c in candidates}
            for future in as_completed(futures):
                if future.result():
                    downloaded += 1
                    _, filepath, source = futures[future]
                    matched_sources[int(source["video_id"])] = source

        if downloaded > 0 or matched_sources:
            self.scan_and_index()
            for video in self.index.get("videos", []):
                try:
                    video_id = int(Path(video["filename"]).stem.rsplit("_", 1)[-1])
                except (KeyError, TypeError, ValueError):
                    continue
                if video_id in matched_sources:
                    video["source"] = matched_sources[video_id]
            self._save_index()
        
        return downloaded
    
    def download_stock_videos(self, api_key: str, count: int = 10):
        import requests
        
        # v6.0: Horror-aligned queries for PlotFlicks channel theme
        queries = [
            "dark corridor", "shadow figure", "creepy hallway", "abandoned room", 
            "liminal space", "foggy forest", "mysterious doorway", "empty building night",
            "dark silhouette", "eerie atmosphere", "haunted house", "scary shadow",
            "night window", "dark basement", "creepy stairs", "foggy path"
        ]
        headers = {"Authorization": api_key}
        
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        
        downloaded = 0
        for query in queries:
            if downloaded >= count:
                break
                
            print(f"Searching Pexels for '{query}'...")
            url = f"https://api.pexels.com/v1/videos/search?query={query}&per_page=5&orientation=portrait&size=medium"
            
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


