"""ClipNova metadata generation — viral title/description/tags for gaming clips.

Generates engagement-optimized metadata using AI and template patterns.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Dict
import random

from pipeline.artifacts import atomic_write_json
from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.highlights import HighlightWindow


@dataclass(frozen=True)
class ClipMetadata:
    """Generated metadata for a viral gaming clip."""
    clip_id: str
    title: str
    description: str
    tags: tuple[str, ...]
    category: str
    keywords: tuple[str, ...]
    hook_text: str
    estimated_engagement_score: float

    @property
    def youtube_compatible_title(self) -> str:
        """Title optimized for YouTube Shorts."""
        if len(self.title) > 100:
            return self.title[:97] + "..."
        return self.title

    @property
    def youtube_compatible_description(self) -> str:
        """Description optimized for SEO and watch time."""
        lines = [self.description]
        if self.hook_text:
            lines.append(f"\n🎮 {self.hook_text}")
        lines.append("\n#Shorts #Gaming #Viral")
        return "\n".join(lines)


class ViralMetadataGenerator:
    """Generates viral-optimized metadata for gaming clips."""

    def __init__(self, game_database: Optional[Dict[str, List[str]]] = None):
        """Initialize with optional game database for game-specific terms.
        
        Args:
            game_database: Mapping of game names to relevant hashtags/tags
        """
        self.game_database = game_database or {}
        self._viral_patterns = [
            "🔥 {title} 🔥",
            "{title} - INSANE moment!",
            "{title} | Gaming fails to believe",
            "VIRAL {title} | You won't believe this",
            "{title} ⚡ How did they pull that off?"
        ]
        self._hashtag_templates = [
            ["#Shorts", "#Gaming", "#Viral", "#Clutch"],
            ["#Gaming", "#Twitch", "#ESports", "#Viral"],
            ["#ClutchPlay", "#GamingMemes", "#EpicGaming", "#Shorts"],
            ["#Reaction", "#GamePlay", "#Entertainment", "#Viral"]
        ]

    def generate_metadata(
        self,
        clip_id: str,
        clip_source: ClipSource,
        highlights: Optional[List[HighlightWindow]] = None,
        provider: str = "groq"
    ) -> ClipMetadata:
        """
        Generate viral-optimized metadata for a clip.
        
        Args:
            clip_id: Clip identifier
            clip_source: Original clip source data
            highlights: Detected highlight segments
            provider: AI provider to use
        
        Returns:
            ClipMetadata with viral-optimized fields
        """
        # Generate title
        title = self._generate_title(clip_source, provider)
        
        # Generate description
        description = self._generate_description(
            clip_source, highlights, provider
        )
        
        # Generate tags
        tags = self._generate_tags(clip_source, highlights)
        
        # Generate category
        category = self._generate_category(clip_source)
        
        # Generate keywords
        keywords = self._generate_keywords(clip_source, highlights)
        
        # Generate hook text for overlay
        hook_text = self._generate_hook_text(clip_source, highlights)
        
        # Estimate engagement score
        engagement_score = self._estimate_engagement_score(
            title, tags, clip_source
        )
        
        return ClipMetadata(
            clip_id=clip_id,
            title=title,
            description=description,
            tags=tuple(tags),
            category=category,
            keywords=tuple(keywords),
            hook_text=hook_text,
            estimated_engagement_score=engagement_score
        )

    def _generate_title(self, source: ClipSource, provider: str) -> str:
        """Generate a viral-optimized title."""
        # Base terms from source
        base_terms = [source.title]
        
        # Add game
        base_terms.append(f"in {source.game}")
        
        # Use template
        title_template = random.choice(self._viral_patterns)
        title = title_template.format(title=source.title)
        
        # Clean and validate
        title = self._clean_text(title)
        
        # Ensure it's not too long
        if len(title) > 100:
            title = title[:97] + "..."
        
        return title

    def _generate_description(self, source: ClipSource,
                            highlights: Optional[List[HighlightWindow]], provider: str) -> str:
        """Generate a description that maximizes watch time."""
        lines = []
        
        # Opening hook
        lines.append(f"🔥 {source.title} 🔥\n")
        
        # Game context
        lines.append(f"Game: {source.game}\n")
        
        # Brief description
        action_words = ["Clutch", "Insane", "Epic", "Legendary", "Unbelievable", "Crazy"]
        action = random.choice(action_words)
        lines.append(f"What just happened? {action} moments you need to see!\n")
        
        # Key moments if available
        if highlights:
            lines.append("🎯 Key Highlights:")
            for i, h in enumerate(highlights[:3], 1):
                seconds = h.duration
                minutes = int(seconds // 60)
                secs = int(seconds % 60)
                time_str = f"{minutes:02d}:{secs:02d}" if minutes > 0 else f"{secs:02d}s"
                lines.append(f"  {i}. 📍 {time_str} - Viral moment detected")
            lines.append("")
        
        # Call to action
        lines.append("👆 Press follow for more viral gaming content!")
        lines.append("❤️ Hit like if this freaked you out!")
        lines.append("🔔 Hit subscribe for daily gaming highlights!")
        
        return "\n".join(lines)

    def _generate_tags(self, source: ClipSource,
                      highlights: Optional[List[HighlightWindow]]) -> List[str]:
        """Generate optimized tags for discovery."""
        tags = []
        
        # Core viral tags
        tags.extend(["#Shorts", "#Gaming", "#Viral", "#ClutchPlay"])
        
        # Game-specific tags
        game_tags = self.game_database.get(source.game, [])
        tags.extend(game_tags[:3])  # Limit game tags
        
        # Event-specific tags
        event_tags = []
        if "clutch" in source.title.lower():
            event_tags.extend(["#ClutchPlay", "#GameChanging"])
        if "reaction" in source.title.lower():
            event_tags.extend(["#Reaction"])
        if "kill" in source.title.lower() or "elimination" in source.title.lower():
            event_tags.extend(["#Elimination", "#Victory"])
        if "final" in source.title.lower() or "ending" in source.title.lower():
            event_tags.extend(["#Finale", "#Conclusion"])
        
        tags.extend(event_tags)
        
        # Randomize order
        random.shuffle(tags)
        
        # Remove duplicates while preserving order
        seen = set()
        unique_tags = []
        for tag in tags:
            if tag not in seen:
                seen.add(tag)
                unique_tags.append(tag)
        
        # Limit to 15 tags (YouTube limit is 500 characters, keep it efficient)
        return unique_tags[:15]

    def _generate_category(self, source: ClipSource) -> str:
        """Determine YouTube category for the clip."""
        categories = ["Gaming", "Entertainment", "Sports", "Action & Adventure"]
        
        # Select based on game type
        if "esports" in source.title.lower() or "competitive" in source.title.lower():
            return "Gaming"
        elif "reaction" in source.title.lower():
            return "Entertainment"
        else:
            return random.choice(categories)

    def _generate_keywords(self, source: ClipSource,
                          highlights: Optional[List[HighlightWindow]]) -> List[str]:
        """Generate SEO-friendly keywords."""
        keywords = []
        
        # Core keywords
        keywords.extend([
            "viral gaming",
            "Shorts highlight",
            "gaming moment",
            f"{source.game} clip"
        ])
        
        # Source-specific keywords
        keywords.extend(["viral gaming", "gaming highlights"])
        
        # Highlight-based keywords
        if highlights:
            for h in highlights:
                duration = h.duration
                if duration < 10:
                    keywords.append("quick highlight")
                elif duration < 30:
                    keywords.append("medium highlight")
                else:
                    keywords.append("full gameplay highlight")
        
        # Deduplicate
        return list(dict.fromkeys(keywords))[:10]

    def _generate_hook_text(self, source: ClipSource,
                           highlights: Optional[List[HighlightWindow]]) -> str:
        """Generate hook text for on-screen overlay."""
        hook_options = [
            f"🔥 {source.title} 🔥",
            f"⚡ INSANE {source.game} moment!",
            f"🎯 CLUTCH PLAY in {source.game}!",
            f"👀 You won't believe this {source.game} clip!",
            f"😱 GAME OVER?! This {source.game} moment will blow your mind!"
        ]
        
        return random.choice(hook_options)

    def _estimate_engagement_score(self, title: str, tags: List[str], 
                                  source: ClipSource) -> float:
        """Estimate viral engagement score (0-100)."""
        score = 50.0  # Base score
        
        # Title factors
        if len(title) < 50 and len(title) > 10:
            score += 15.0
        if any(word in title.lower() for word in ["🔥", "⚡", "👀", "😱"]):
            score += 10.0
        
        # Tag factors
        if len(tags) >= 10:
            score += 10.0
        
        # Content factors
        if "clutch" in title.lower() or "clutch" in source.title.lower():
            score += 20.0
        elif "insane" in title.lower() or "epic" in title.lower():
            score += 15.0
        
        # Game factors
        if source.game in self.game_database:
            score += 5.0
        
        return min(100.0, max(0.0, score))

    def _clean_text(self, text: str) -> str:
        """Clean text by removing problematic characters."""
        # Remove extra whitespace
        text = re.sub(r'\s+', ' ', text)
        
        # Remove special characters except basic punctuation
        text = re.sub(r'[^\w\s.,!?-]', '', text)
        
        # Capitalize first letter
        text = text[0].upper() + text[1:] if text else text
        
        return text.strip()


def save_metadata(metadata: ClipMetadata, output_path: Path) -> None:
    """Save generated metadata to JSON file atomically."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    data = {
        "clip_id": metadata.clip_id,
        "title": metadata.title,
        "description": metadata.description,
        "tags": list(metadata.tags),
        "category": metadata.category,
        "keywords": list(metadata.keywords),
        "hook_text": metadata.hook_text,
        "estimated_engagement_score": metadata.estimated_engagement_score,
        "generated_at": str(random.randint(1000000000, 9999999999))
    }
    
    atomic_write_json(output_path, data)


def save_metadata_text(metadata: ClipMetadata, output_path: Path) -> None:
    """Save metadata as a copy-paste friendly text file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    tags = " ".join(metadata.tags)
    keywords = ", ".join(metadata.keywords)
    text = (
        f"TITLE\n{metadata.title}\n\n"
        f"DESCRIPTION\n{metadata.description}\n\n"
        f"TAGS\n{tags}\n\n"
        f"KEYWORDS\n{keywords}\n\n"
        f"CATEGORY\n{metadata.category}\n\n"
        f"HOOK\n{metadata.hook_text}\n"
    )

    with output_path.open("w", encoding="utf-8") as handle:
        handle.write(text)


def load_metadata(input_path: Path) -> Optional[ClipMetadata]:
    """Load metadata from JSON file."""
    if not input_path.exists():
        return None
    
    import json
    
    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    return ClipMetadata(
        clip_id=data["clip_id"],
        title=data["title"],
        description=data["description"],
        tags=tuple(data["tags"]),
        category=data["category"],
        keywords=tuple(data["keywords"]),
        hook_text=data["hook_text"],
        estimated_engagement_score=data["estimated_engagement_score"]
    )
