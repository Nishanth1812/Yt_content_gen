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
        "Wait for the last 5 seconds",
        "I can't believe this detail",
        "Watch this twice",
    ],
    "reddit_story": [
        "I should not have replied",
        "This text ruined everything",
        "I knew that was a mistake",
        "The comments would be brutal",
        "Wait for what happens next",
        "This did not end well",
        "The reply I should not have sent",
    ],
    "psychology": [
        "Nobody warns you about this",
        "This is how they trap you",
        "The trick works because of this",
        "Most people miss the pattern",
        "This will make you uncomfortable",
        "The part nobody admits",
        "Why this works every time",
    ],
    "shock": [
        "This should not be possible",
        "Wait for the reveal",
        "The last detail is insane",
        "It gets worse fast",
        "Wait for 0:12",
        "This changes everything",
        "I still can't believe this",
    ],
    "controversy": [
        "People hate hearing this",
        "This opinion ruins rooms",
        "Say it out loud",
        "Nobody wants to admit this",
        "This is not what you think",
        "Unpopular opinion incoming",
        "You will disagree with this",
    ],
    "social_commentary": [
        "This says too much about us",
        "Modern life in one clip",
        "This is why people feel empty",
        "Everyone acts like this is normal",
        "Look closer at this",
        "This is painfully accurate",
    ],
    "motivation": [
        "The part nobody tells you",
        "This changes when you do",
        "Read this again",
        "This is where people quit",
        "The hardest part comes first",
        "Nobody posts this phase",
    ],
    "unbelievable": [
        "You will think this is fake",
        "This detail makes it real",
        "I wish this was made up",
        "This escalates way too fast",
        "Wait for the detail that proves it",
        "This is 100% real",
    ],
    "conspiracy": [
        "Tell me this is random",
        "The pattern is the scary part",
        "This coincidence is not normal",
        "I noticed it too late",
        "The pattern keeps repeating",
        "This feels staged",
    ],
    "creepy_story": [
        "I still hate this memory",
        "This should not have happened",
        "I knew something was wrong",
        "I should have left sooner",
        "The part that still haunts me",
        "This was not a dream",
        "I should have run",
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

# Core tags - fewer, cleaner, and YouTube-relevant.
CORE_TAGS = [
    "shorts", "storytime", "plotflicks"
]

# Discovery tags - use sparingly; the first three description hashtags matter most.
VIRAL_TAGS = [
    "watchthis", "dontscroll", "mindblown", "darkaesthetic", "hooked",
    "waitforit", "plottwist"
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
    v7.0: Cleaner packaging with a strong first line, a single comment prompt,
    and a small set of relevant hashtags.
    
    Args:
        story_output: Generated story content
        archetype_name: Story archetype for tag selection
        
    Returns:
        Metadata object with title, description, and tags
    """
    category = getattr(story_output, "content_category", "mystery")

    # 1. Generate contextual title from script/hook/category, then pick the
    #    highest-CTR candidate using the title CTR scoring module.
    title_candidates = _build_title_candidates(story_output, archetype_name)
    try:
        from pipeline.title_ctr import select_best_title
        title, title_score = select_best_title(title_candidates, category)
        if title_score.get("score", 0) < 20 and title_candidates:
            title = title_candidates[0]
    except Exception:
        title = title_candidates[0] if title_candidates else "Watch this twice"
    
    # 2. Build tags - relevant beats broad spam.
    archetype_tags = TAGS_BY_ARCHETYPE.get(archetype_name, [category, "storytime"])
    
    # Select best archetype tags (max 3)
    selected_archetype_tags = random.sample(archetype_tags, min(3, len(archetype_tags)))
    
    # Combine: core + archetype + 2 discovery tags = 7-8 total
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
    
    tags = unique_tags[:8]
    
    # 3. Generate description. YouTube displays up to three description hashtags
    # near the title, so keep the visible set focused.
    visible_hashtags = " ".join(f"#{tag}" for tag in tags[:3])
    
    # Clean tag-focused description
    description_line = CATEGORY_DESCRIPTION_LINES.get(category, "Dark, cinematic, and built for the replay.")
    hook_line = _clean_phrase(getattr(story_output, "hook_line", "")) or title
    cta_line = COMMENT_CTA_LINES.get(category, "Comment the part that hit hardest.")
    description = f"""{hook_line}
{description_line}
{cta_line}

{visible_hashtags}

@PlotFlicks"""

    return Metadata(
        title=title,
        description=description,
        tags=tags,
        category="Entertainment"
    )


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
        from core.api_keys import gemini_keys
        import google.generativeai as genai

        kr = gemini_keys()
        key = kr.current()
        if not key:
            print("      Warning: No GEMINI_API_KEY found, using template metadata")
            return generate_metadata(story_output, archetype_name)

        genai.configure(api_key=key)
        model = genai.GenerativeModel('gemini-2.0-flash')
        
        category = getattr(story_output, "content_category", "mystery")

        prompt = f'''Write YouTube Shorts metadata for this video.

Hook: {story_output.hook_line}
Script: {story_output.voice_script[:200]}...
Archetype: {archetype_name}
Category: {category}

Title: max 45 chars, create a curiosity gap (timestamp hook, controversy, POV, rewatch CTA).
Description: 3 lines — expand hook, engagement CTA, @PlotFlicks.
Hashtags: 8 relevant YouTube tags.

Format:
TITLE: [title]
DESCRIPTION:
[line 1]
[line 2]
[line 3]
HASHTAGS: #tag1 #tag2 #tag3...'''
        
        response = model.generate_content(prompt)
        text = response.text.strip()
        
        # Parse the response
        title_match = text.split("TITLE:")
        if len(title_match) > 1:
            title_section = title_match[1].split("DESCRIPTION:")[0].strip()
            title = title_section[:50] if len(title_section) > 50 else title_section
        else:
            title = _build_title_candidates(story_output, archetype_name)[0]
        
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
        if len(tags) < 5:
            tags.extend(CORE_TAGS)
            tags = list(dict.fromkeys(tag.lower().replace(" ", "") for tag in tags))[:8]
        
        visible_hashtags = " ".join(f"#{t}" for t in tags[:3])
        cta_line = COMMENT_CTA_LINES.get(category, "Comment the part that hit hardest.")
        description = f'''{desc_section}
{cta_line}

{visible_hashtags}

@PlotFlicks'''
        
        print(f"      LLM generated title: {title}")
        
        return Metadata(
            title=title,
            description=description,
            tags=tags[:8],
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

