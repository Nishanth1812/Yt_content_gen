"""
Metadata generator for hook-first vertical videos.
Builds broader viral titles and tags across story, psychology, controversy,
motivation, mystery, and commentary categories.
"""
from dataclasses import dataclass
from typing import List
import random
from pipeline.story_generator import StoryOutput


@dataclass
class Metadata:
    """Video metadata for YouTube upload."""
    title: str
    description: str
    tags: List[str]
    category: str = "Entertainment"


# Title templates organized by style for variety
# DOPAMINE-OPTIMIZED v4.0 - 1-word titles at 40% priority!
TITLE_TEMPLATES = {
    # NEW: 1-WORD TITLES - MAXIMUM MYSTERY (40% priority)
    "one_word": [
        "No.",
        "Wait.",
        "Run.",
        "Gone.",
        "Three.",
        "Behind.",
        "Look.",
        "Listen.",
        "Wrong.",
        "Again.",
        "Count.",
        "Mirror.",
        "Door.",
        "Shadow.",
    ],
    # 2-WORD MYSTERY (30% priority)
    "two_word": [
        "It moved.",
        "Behind you.",
        "Count them.",
        "Don't blink.",
        "Look closer.",
        "Watch again.",
        "Wrong number.",
        "Three shadows.",
        "Still smiling.",
        "It's you.",
    ],
    # Timestamp (15% priority)
    "timestamp": [
        "0:05.",
        "0:08.",
        "0:10.",
        "0:12.",
    ],
    # Commands that create curiosity (15% priority)
    "command": [
        "Rewatch this.",
        "Pause here.",
        "Check 0:07.",
        "Watch twice.",
        "Don't scroll.",
    ],
    # NEW: Clickbait engagement (for increased likes/subs)
    "clickbait_engagement": [
        "99% miss this 👀",
        "LIKE if you see it",
        "Comment what you saw",
        "Don't scroll yet...",
        "Wait for 0:09 😱",
        "Subscribe or else 🔔",
        "Follow for more 👁️",
    ],
}

# Tags organized by category for better discoverability
TAGS_BY_ARCHETYPE = {
    "Unsettling Mystery": ["mystery", "hiddenclue", "watchclosely", "rewatch", "unsettling", "darkstory"],
    "Reddit Confession": ["redditstory", "confession", "storytime", "anonymouspost", "commentbait", "darkstory"],
    "Dark Psychology": ["psychology", "mindgames", "manipulation", "humanbehavior", "darktruth", "selfawareness"],
    "Shocking Reveal": ["plottwist", "shocking", "waitforit", "rewatch", "hiddenpattern", "jawdrop"],
    "Controversial Take": ["controversial", "hottake", "unpopularopinion", "debate", "truthbomb", "commentary"],
    "Social Commentary": ["socialcommentary", "modernlife", "society", "loneliness", "attentioneconomy", "darktruth"],
    "Motivational Switch": ["motivation", "mindset", "discipline", "comeback", "selfgrowth", "motivationdaily"],
    "You Won't Believe This": ["youwontbelievethis", "insane", "unreal", "storytime", "waitforit", "viralstory"],
    "Conspiracy Spiral": ["conspiracy", "paranoia", "pattern", "coincidence", "rabbithole", "theory"],
    "Creepy Personal Story": ["creepystory", "storytime", "unsettling", "personalstory", "darkvibes", "whatwouldyoudo"],
}

# Core tags - FEWER BUT POWERFUL for maximum reach
CORE_TAGS = [
    "shorts", "viral", "storytime", "fyp", "reels"
]

# VIRAL TAGS - HIGH IMPACT only
VIRAL_TAGS = [
    "trending", "watchthis", "commentbelow", "dontscroll", "foryou",
    "mindblown", "darkaesthetic", "hooked"
]

CATEGORY_DESCRIPTION_LINES = {
    "mystery": "Watch twice. The clue is not where you expect it.",
    "reddit_story": "This escalates fast, and the comments would be chaos.",
    "psychology": "The uncomfortable part is how true this sounds.",
    "shock": "The ending recontextualizes the whole clip.",
    "controversy": "Agree or argue, but you will have an opinion.",
    "social_commentary": "This feels personal because it probably is.",
    "motivation": "The hard part comes before the glow-up montage.",
    "unbelievable": "It sounds fake right up until the key detail lands.",
    "conspiracy": "The pattern is what makes it impossible to ignore.",
    "creepy_story": "It gets darker the longer you sit with it.",
}


def _select_title_style(archetype_name: str, script: str) -> str:
    """
    Select title style with weighted probability.
    v5.0: Added clickbait engagement for subscriber/like growth.
    """
    roll = random.random()
    
    # 30% one-word titles - mystery
    if roll < 0.30:
        return "one_word"
    
    # 25% two-word titles
    elif roll < 0.55:
        return "two_word"
    
    # 15% timestamp
    elif roll < 0.70:
        return "timestamp"
    
    # 15% command titles
    elif roll < 0.85:
        return "command"
    
    # 15% NEW: clickbait engagement (for likes/subs)
    else:
        return "clickbait_engagement"


def generate_metadata(story_output: StoryOutput, archetype_name: str) -> Metadata:
    """
    Generate optimized metadata for YouTube Shorts.
    v6.0: Tag-focused description with fewer powerful tags for max reach.
    
    Args:
        story_output: Generated story content
        archetype_name: Story archetype for tag selection
        
    Returns:
        Metadata object with title, description, and tags
    """
    category = getattr(story_output, "content_category", "mystery")

    # 1. Generate Title (with safeguard for missing keys)
    style = _select_title_style(archetype_name, story_output.voice_script)
    if style not in TITLE_TEMPLATES:
        style = "one_word"  # Fallback to safe default
    title = random.choice(TITLE_TEMPLATES[style])
    
    # 2. Build Tags - FEWER BUT POWERFUL (max 12)
    archetype_tags = TAGS_BY_ARCHETYPE.get(archetype_name, [category, "storytime"])
    
    # Select best archetype tags (max 3)
    selected_archetype_tags = random.sample(archetype_tags, min(3, len(archetype_tags)))
    
    # Combine: core + archetype + 2 viral = 10-12 total
    all_tags = CORE_TAGS.copy()
    all_tags.extend(selected_archetype_tags)
    all_tags.extend(random.sample(VIRAL_TAGS, 2))
    
    # Remove duplicates while preserving order
    seen = set()
    unique_tags = []
    for tag in all_tags:
        tag_clean = tag.lower().replace(" ", "")
        if tag_clean not in seen:
            seen.add(tag_clean)
            unique_tags.append(tag_clean)
    
    tags = unique_tags[:12]  # Max 12 powerful tags
    
    # 3. Generate Description - TAGS ONLY for reach
    hashtags = " ".join(f"#{tag}" for tag in tags)
    
    # Clean tag-focused description
    description_line = CATEGORY_DESCRIPTION_LINES.get(category, "Dark, cinematic, and built for the replay.")
    description = f"""{description_line}
Comment the part that hit hardest.

{hashtags}

@PlotFlicks"""

    return Metadata(
        title=title,
        description=description,
        tags=tags,
        category="Entertainment"
    )


def generate_thumbnail_text(story_output: StoryOutput, archetype_name: str) -> str:
    """Generate text overlay for thumbnail (if needed)."""
    thumbnail_texts = {
        "The Watcher": ["👁️", "WATCHING", "IT SAW ME"],
        "The Loop": ["∞", "STUCK", "AGAIN"],
        "The Mirror": ["🪞", "WRONG", "REFLECTION"],
        "The Door": ["🚪", "DON'T OPEN", "BEHIND THE DOOR"],
        "The Glitch": ["⚠️", "ERROR", "GLITCH"],
        "The Sound": ["🔊", "LISTEN", "DO YOU HEAR IT"],
        "The Empty Room": ["👤", "EMPTY?", "NOT ALONE"],
        "The Following": ["👣", "BEHIND YOU", "RUN"],
    }
    
    texts = thumbnail_texts.get(archetype_name, ["😱", "SCARY", "WATCH THIS"])
    return random.choice(texts)


def generate_metadata_with_llm(story_output: StoryOutput, archetype_name: str) -> Metadata:
    """
    Generate VIRAL metadata using LLM for context-aware titles and descriptions.
    
    Uses Gemini API to analyze story content and create highly engaging,
    personalized titles that match trending YouTube Shorts patterns.
    
    Args:
        story_output: Generated story content
        archetype_name: Story archetype
        
    Returns:
        Metadata object with LLM-generated viral content
    """
    import os
    
    try:
        import google.generativeai as genai
        
        api_key = os.environ.get('GEMINI_API_KEY')
        if not api_key:
            print("      Warning: No GEMINI_API_KEY found, using template metadata")
            return generate_metadata(story_output, archetype_name)
        
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel('gemini-2.0-flash')
        
        # Craft prompt for viral title generation
        prompt = f'''Generate viral YouTube Shorts metadata for this hook-first vertical video.

STORY CONTENT:
Hook: {story_output.hook_line}
Script: {story_output.voice_script[:300]}...
Archetype: {archetype_name}

REQUIREMENTS:
1. TITLE (max 50 chars): Use ONE of these proven viral patterns:
   - Question: "What happens at 0:08?" / "Did you catch it?"
   - POV: "POV: You're not alone" / "POV: The door opens itself"
   - Statement: "I can't unsee this" / "My stomach dropped"
   - Timestamp hook: "Wait for 0:09..." / "0:12 changed everything"
   - Incomplete: "Right before I realized—" / "When the lights—"

2. DESCRIPTION (3-4 lines):
   - First line: Expand on hook with mystery
   - Keep the tone cinematic and modern
   - End with engagement CTA
   - Include @PlotFlicks mention

3. HASHTAGS: 10 relevant horror/viral hashtags

Respond in this EXACT format:
TITLE: [your title]
DESCRIPTION:
[line 1]
[line 2]
[line 3]
HASHTAGS: #tag1 #tag2 #tag3...
'''
        
        response = model.generate_content(prompt)
        text = response.text.strip()
        
        # Parse the response
        title_match = text.split("TITLE:")
        if len(title_match) > 1:
            title_section = title_match[1].split("DESCRIPTION:")[0].strip()
            title = title_section[:50] if len(title_section) > 50 else title_section
        else:
            title = random.choice(TITLE_TEMPLATES["two_word"])
        
        desc_match = text.split("DESCRIPTION:")
        if len(desc_match) > 1:
            desc_section = desc_match[1].split("HASHTAGS:")[0].strip()
        else:
            desc_section = story_output.hook_line
        
        hashtag_match = text.split("HASHTAGS:")
        if len(hashtag_match) > 1:
            hashtag_section = hashtag_match[1].strip()
            tags = [t.strip('#').strip() for t in hashtag_section.split() if t.startswith('#')]
        else:
            tags = CORE_TAGS.copy()
        
        # Ensure minimum tags
        if len(tags) < 10:
            tags.extend(CORE_TAGS)
            tags = list(set(tags))[:30]
        
        # Build final description - TAGS ONLY
        description = f'''{' '.join(f'#{t}' for t in tags[:12])}

@PlotFlicks'''
        
        print(f"      LLM generated title: {title}")
        
        return Metadata(
            title=title,
            description=description,
            tags=tags[:12],
            category="Entertainment"
        )
        
    except Exception as e:
        print(f"      Warning: LLM metadata generation failed ({e}), using templates")
        return generate_metadata(story_output, archetype_name)


def get_metadata(story_output: StoryOutput, archetype_name: str, use_llm: bool = True) -> Metadata:
    """
    Get metadata using LLM or templates based on preference.
    
    Args:
        story_output: Story content
        archetype_name: Story archetype
        use_llm: Whether to attempt LLM generation
        
    Returns:
        Metadata object
    """
    if use_llm:
        return generate_metadata_with_llm(story_output, archetype_name)
    return generate_metadata(story_output, archetype_name)

