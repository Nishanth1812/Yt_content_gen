"""
Metadata generator for hook-first vertical videos.
Builds broader viral titles and tags across story, psychology, controversy,
motivation, mystery, and commentary categories.
"""
from dataclasses import dataclass
from typing import List
import random
import re
from core.constraints import FRUIT_ARCHETYPE_FRUITS, fruits_mentioned
from pipeline.story_generator import StoryOutput


@dataclass
class Metadata:
    """Video metadata for YouTube upload."""
    title: str
    description: str
    tags: List[str]
    category: str = "Entertainment"


TITLE_PATTERNS = {
    "surreal": [
        "The Door Opened at 12:01",
        "The Rule Was Never Real",
        "Watch the Shadow Twice",
        "The World Forgot One Thing",
        "Would You Step Through?",
        "The Last Frame Was Me",
        "This Hallway Should Not Exist",
    ],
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
    "Surreal Mini-Story": [
        "surrealanimation", "originalanimation", "animatedstory",
        "microfiction", "dreamlogic", "visualstory", "rewatch",
    ],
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
    "surreal": "An original animated micro-story with one impossible rule and a payoff worth replaying.",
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
    "surreal": "Comment the rule you noticed first — and whether you would break it.",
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


# ── Animated-fruit lane: title coherence ────────────────────────────────────
# Content QA (text_fruit_match) rejects any fruit-lane video whose metadata
# title never names the archetype's fruit. These helpers keep every candidate
# punchy while guaranteeing the fruit noun survives in all of them.

# Punchy plug-a-fruit templates used as guaranteed-compliant candidates. The
# placeholder takes the bare fruit noun ("pineapple"), never a job label.
FRUIT_TITLE_TEMPLATES = [
    "This {fruit} breaks the rules",
    "The {fruit} saw everything",
    "Nobody believes this {fruit}",
    "The {fruit} did it on purpose",
    "Trust a {fruit}? Never.",
    "The {fruit} is the problem",
    "One {fruit}. One rule. One lie.",
    "The {fruit} never blinks",
]

# Candidate cap; matches the disjoint zone the existing pipeline truncates at.
FRUIT_TITLE_MAX_LEN = 55


def _fruit_for_archetype(archetype_name: str) -> str:
    """Return the lane fruit noun for a fruit archetype, else empty string."""
    return str(FRUIT_ARCHETYPE_FRUITS.get(archetype_name or "", "")).strip().lower()


def _title_has_fruit(title: str, fruit: str) -> bool:
    """True when the title names ``fruit`` under content-QA's word rules."""
    if not fruit:
        return True
    try:
        return fruit in fruits_mentioned(title)
    except Exception:
        return re.search(rf"\b{re.escape(fruit)}s?\b", (title or "").lower()) is not None


def _title_fruits(title: str) -> set:
    """Return the lane fruits ``title`` names, using content QA's own rules.

    An exceptional matcher failure is reported as "no fruit" so the caller
    repairs (the safe direction) rather than trusting an unknown string.
    """
    try:
        return fruits_mentioned(title)
    except Exception:
        return set()


def _truncate_phrase_for_fruit(text: str, budget: int) -> str:
    """Shorten ``text`` to fit ``budget`` without splitting a word.

    Returns empty string when the text cannot be shortened further.
    """
    trimmed = _clean_phrase(text)
    if len(trimmed) <= budget:
        return trimmed
    clipped = trimmed[:budget]
    if " " not in clipped.strip():
        return ""
    # Drop the partial trailing word instead of slicing mid-word.
    clipped = clipped.rsplit(" ", 1)[0].rstrip(" ,.!?:;-")
    return clipped if clipped.strip() else ""


def _fruit_title_forms(text: str, fruit: str) -> List[str]:
    """Tagged prepend/append forms carrying ``fruit`` for a title missing it."""
    fruit_word = fruit.capitalize()
    return [
        f"{fruit_word}: {text}",
        f"{text} | {fruit_word}",
    ]


def _repair_title_with_fruit(title: str, fruit: str, max_len: int = FRUIT_TITLE_MAX_LEN) -> str:
    """Repair a title that never names ``fruit``, or fall back to a punchy
    fruit-lane template.

    Never emits a fruit-lane title still missing the fruit: every return value
    is verified with the same word-boundary rules content QA applies.
    """
    if _title_has_fruit(title, fruit):
        return _clean_phrase(title).rstrip(" .,!?")
    text = _clean_phrase(title).rstrip(" .,!?:;-")
    if not text:
        return random.choice(FRUIT_TITLE_TEMPLATES).format(fruit=fruit)

    for form in _fruit_title_forms(text, fruit):
        if len(form) <= max_len and _title_has_fruit(form, fruit):
            return form

    # Too long to just tag: keep the strongest front part of the phrase.
    reserve = max_len - len(fruit) - 3
    trimmed = _truncate_phrase_for_fruit(text, reserve)
    if trimmed:
        for form in _fruit_title_forms(trimmed, fruit):
            if len(form) <= max_len and _title_has_fruit(form, fruit):
                return form

    # Last resort: a bare leading fruit word over the untrimmed text.
    bare = f"{fruit.capitalize()} {text}"
    if len(bare) <= max_len and _title_has_fruit(bare, fruit):
        return bare
    return random.choice(FRUIT_TITLE_TEMPLATES).format(fruit=fruit)


def _enforce_fruit_titles(candidates: List[str], archetype_name: str, max_len: int = FRUIT_TITLE_MAX_LEN) -> List[str]:
    """Guarantee every fruit-lane candidate is coherent for its archetype.

    Non-fruit archetypes pass through untouched. A fruit candidate is kept only
    when it names its own fruit and no other lane fruit, which is exactly what
    content QA's ``text_fruit_match`` demands; everything else is repaired or
    replaced by a punchy template that already carries the fruit.
    """
    fruit = _fruit_for_archetype(archetype_name)
    if not fruit:
        return candidates

    compliant: List[str] = []
    seen: set = set()
    for candidate in candidates:
        if not _clean_phrase(candidate):
            continue
        fruits = _title_fruits(candidate)
        if fruits != {fruit}:
            if fruit in fruits:
                # Names its fruit *and* another: QA would flag "other fruit",
                # so drop it rather than emit a title the gate rejects.
                continue
            candidate = _repair_title_with_fruit(candidate, fruit, max_len=max_len)
        candidate = _clean_phrase(candidate)[:max_len]
        if _title_fruits(candidate) != {fruit}:  # truncation ate the fruit
            candidate = _repair_title_with_fruit(candidate, fruit, max_len=max_len)
        if _title_fruits(candidate) != {fruit} or candidate.lower() in seen:
            continue
        compliant.append(candidate)
        seen.add(candidate.lower())

    # Guarantee variety: templates already carry the fruit and need no repair.
    for template in FRUIT_TITLE_TEMPLATES:
        built = _clean_phrase(template.format(fruit=fruit))
        if built.lower() not in seen:
            seen.add(built.lower())
            compliant.append(built)
    return compliant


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

    # Fruit lane: every candidate must name its archetype's fruit or the
    # content QA gate (text_fruit_match) rejects the finished video.
    return _enforce_fruit_titles(unique, archetype_name)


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
    if category == "surreal":
        selected_archetype_tags = [
            "surrealanimation",
            "originalanimation",
            "animatedstory",
        ]
    else:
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
    try:
        from core.gemini_client import generate_gemini_text
        from core.model_config import GEMINI_MODEL

        category = getattr(story_output, "content_category", "mystery")

        prompt = f'''Write YouTube Shorts metadata for this video.

Hook: {story_output.hook_line}
Script: {story_output.voice_script[:200]}...
Archetype: {archetype_name}
Category: {category}
'''
        # Fruit lane: the title must name the star fruit or content QA rejects
        # the video, so make that a hard instruction for the model.
        fruit_word = _fruit_for_archetype(archetype_name)
        if fruit_word:
            prompt += f'''Hard rule: the TITLE must contain the word "{fruit_word}" exactly.
'''
        prompt += '''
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
        
        text = generate_gemini_text(
            None,
            prompt,
            model=GEMINI_MODEL,
            max_output_tokens=512,
        )
        if not text:
            raise RuntimeError("AI provider returned an empty metadata response")
        
        # Parse the response
        title_match = text.split("TITLE:")
        if len(title_match) > 1:
            title_section = title_match[1].split("DESCRIPTION:")[0].strip()
            title = title_section[:50] if len(title_section) > 50 else title_section
        else:
            title = _build_title_candidates(story_output, archetype_name)[0]

        # Fruit lane: an LLM title that drops the fruit noun gets the fruit
        # repaired onto it, or is discarded in favour of a compliant candidate.
        # "Compliant" mirrors content QA: the archetype's fruit and no other.
        if fruit_word:
            if _title_fruits(title) != {fruit_word}:
                title = _repair_title_with_fruit(title, fruit_word, max_len=50)
            if _title_fruits(title) != {fruit_word}:
                fallback_candidates = _build_title_candidates(story_output, archetype_name)
                if fallback_candidates:
                    try:
                        from pipeline.title_ctr import select_best_title
                        title, _ = select_best_title(fallback_candidates, category)
                    except Exception:
                        title = fallback_candidates[0]
        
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

        if category == "surreal":
            # Preserve the lane identity even when a provider returns generic
            # Shorts tags. Metadata should tell the audience this is original
            # animation, not a recycled animal/food trend.
            lane_tags = [
                "surrealanimation",
                "originalanimation",
                "animatedstory",
                "dreamlogic",
            ]
            tags = list(dict.fromkeys(
                [str(tag).lower().replace(" ", "") for tag in tags] + lane_tags
            ))[:8]
            desc_section = (
                f"{desc_section}\n"
                "Original animated micro-story: one impossible rule, one strange world, and a payoff worth replaying."
            )
        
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

