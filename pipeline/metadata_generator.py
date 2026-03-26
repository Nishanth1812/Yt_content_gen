"""
Metadata generator for hook-first vertical videos.
Builds broader viral titles and tags across story, psychology, controversy,
motivation, mystery, and commentary categories.
"""
from dataclasses import dataclass
from typing import List
import random
import re
from pipeline.story_generator import StoryOutput


@dataclass
class Metadata:
    """Video metadata for YouTube upload."""
    title: str
    description: str
    tags: List[str]
    category: str = "Entertainment"


TITLE_PATTERNS = {
    "mystery": [
        "The part people miss",
        "Watch the last line",
        "This is where it gets weird",
        "The clue changes everything",
    ],
    "reddit_story": [
        "I should not have replied",
        "This text ruined everything",
        "I knew that was a mistake",
        "The comments would be brutal",
    ],
    "psychology": [
        "Nobody warns you about this",
        "This is how they trap you",
        "The trick works because of this",
        "Most people miss the pattern",
    ],
    "shock": [
        "This should not be possible",
        "Wait for the reveal",
        "The last detail is insane",
        "It gets worse fast",
    ],
    "controversy": [
        "People hate hearing this",
        "This opinion ruins rooms",
        "Say it out loud",
        "Nobody wants to admit this",
    ],
    "social_commentary": [
        "This says too much about us",
        "Modern life in one clip",
        "This is why people feel empty",
        "Everyone acts like this is normal",
    ],
    "motivation": [
        "The part nobody tells you",
        "This changes when you do",
        "Read this again",
        "This is where people quit",
    ],
    "unbelievable": [
        "You will think this is fake",
        "This detail makes it real",
        "I wish this was made up",
        "This escalates way too fast",
    ],
    "conspiracy": [
        "Tell me this is random",
        "The pattern is the scary part",
        "This coincidence is not normal",
        "I noticed it too late",
    ],
    "creepy_story": [
        "I still hate this memory",
        "This should not have happened",
        "I knew something was wrong",
        "I should have left sooner",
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

COMMENT_CTA_LINES = {
    "mystery": "Comment the frame or line that changed it for you.",
    "reddit_story": "Comment whether you would have replied.",
    "psychology": "Comment the pattern you recognized first.",
    "shock": "Comment the detail that made you rewind.",
    "controversy": "Comment if you agree or disagree.",
    "social_commentary": "Comment the line that felt too real.",
    "motivation": "Comment the line you needed to hear.",
    "unbelievable": "Comment the moment you stopped doubting it.",
    "conspiracy": "Comment if this feels random to you.",
    "creepy_story": "Comment the part that bothered you most.",
}


def _clean_phrase(text: str) -> str:
    """Normalize a phrase for title/description use."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    return cleaned.strip(' "\'')


def _extract_best_script_phrase(script: str) -> str:
    """Pull a strong short phrase from the generated script."""
    sentences = [
        _clean_phrase(sentence)
        for sentence in re.split(r"(?<=[.!?])\s+", script or "")
        if _clean_phrase(sentence)
    ]
    if not sentences:
        return "Watch this twice"

    ranked = sorted(
        sentences[:4],
        key=lambda s: (
            any(token in s.lower() for token in ["never", "worst", "nobody", "wrong", "text", "saw", "realized"]),
            min(len(s.split()), 10),
            -abs(len(s) - 32),
        ),
        reverse=True,
    )
    phrase = ranked[0]
    words = phrase.split()
    if len(words) > 7:
        phrase = " ".join(words[:7])
    return phrase.rstrip(".!?")


def _build_title_candidates(story_output: StoryOutput, archetype_name: str) -> List[str]:
    """Build contextual title candidates from hook, script, and category."""
    category = getattr(story_output, "content_category", "mystery")
    hook = _clean_phrase(getattr(story_output, "hook_line", ""))
    phrase = _extract_best_script_phrase(getattr(story_output, "voice_script", ""))
    patterns = TITLE_PATTERNS.get(category, TITLE_PATTERNS["mystery"])

    candidates = [
        hook.rstrip(".!?"),
        phrase,
        random.choice(patterns),
        f"{random.choice(patterns)}...",
        f"{phrase}...",
    ]

    if category in {"mystery", "shock", "unbelievable", "conspiracy", "creepy_story"}:
        candidates.extend([
            f"Watch the end twice",
            f"The last line changes it",
        ])
    elif category in {"controversy", "social_commentary", "psychology"}:
        candidates.extend([
            "Nobody wants to admit this",
            "This is why people argue",
        ])
    elif category == "motivation":
        candidates.extend([
            "This is where people quit",
            "The part nobody tells you",
        ])

    unique = []
    seen = set()
    for candidate in candidates:
        cleaned = _clean_phrase(candidate)[:55]
        if cleaned and cleaned.lower() not in seen:
            unique.append(cleaned)
            seen.add(cleaned.lower())
    return unique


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

    # 1. Generate contextual title from script/hook/category
    title_candidates = _build_title_candidates(story_output, archetype_name)
    title = title_candidates[0] if title_candidates else "Watch this twice"
    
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
    hook_line = _clean_phrase(getattr(story_output, "hook_line", "")) or title
    cta_line = COMMENT_CTA_LINES.get(category, "Comment the part that hit hardest.")
    description = f"""{hook_line}
{description_line}
{cta_line}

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
        
        category = getattr(story_output, "content_category", "mystery")

        # Craft prompt for viral title generation
        prompt = f'''Generate viral YouTube Shorts metadata for this hook-first vertical video.

STORY CONTENT:
Hook: {story_output.hook_line}
Script: {story_output.voice_script[:300]}...
Archetype: {archetype_name}
Category: {category}

REQUIREMENTS:
1. TITLE (max 50 chars): Use ONE of these proven viral patterns:
   - Question: "What happens at 0:08?" / "Did you catch it?"
   - POV: "POV: You're not alone" / "POV: The door opens itself"
   - Statement: "I can't unsee this" / "My stomach dropped"
   - Timestamp hook: "Wait for 0:09..." / "0:12 changed everything"
   - Incomplete: "Right before I realized—" / "When the lights—"

2. DESCRIPTION (3-4 lines):
   - First line: Expand on the strongest hook or tension point
   - Keep the tone cinematic, modern, and category-appropriate
   - End with engagement CTA
   - Include @PlotFlicks mention

3. HASHTAGS: 10 relevant viral hashtags for the category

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

