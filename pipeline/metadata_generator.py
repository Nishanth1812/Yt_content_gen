"""
Metadata generator for hook-first vertical videos.
Builds broader viral titles and tags across story, psychology, controversy,
motivation, mystery, and commentary categories.
"""
from dataclasses import dataclass
from typing import List
import hashlib
import random
import re
from core.constraints import FRUIT_ARCHETYPE_FRUITS, fruits_mentioned
from pipeline.story_generator import StoryOutput
from pipeline.social_metadata import CHANNEL_VOICE_CTAS
from pipeline.run_state import inputs_fingerprint as inputs_fingerprint_from_run_state


@dataclass
class Metadata:
    """Video metadata for YouTube upload."""
    title: str
    description: str
    tags: List[str]
    category: str = "Entertainment"
    inputs_fingerprint: str = ""


def metadata_inputs_fingerprint(inputs):
    """Return a stable fingerprint for the inputs used to build metadata."""
    return inputs_fingerprint_from_run_state(inputs)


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

# Niche tag pools for the animated-fruit lane, derived from each archetype's
# story topic, so fruit videos are not left with only generic mystery tags.
_FRUIT_ARCHETYPE_TAGS = {
    "Apple Gym": ["appleanimation", "fruitstory", "workplacecomedy"],
    "Banana HR": ["bananastory", "fruitstory", "workplacecomedy"],
    "Grapes Union": ["grapesstory", "fruitstory", "workplacecomedy"],
    "Lemon Weather": ["lemonstory", "fruitstory", "weathercomedy"],
    "Orange DMV": ["orangestory", "fruitstory", "dmvlogic"],
    "Pineapple Bouncer": ["pineapplestory", "fruitstory", "nightclubbouncer"],
}
TAGS_BY_ARCHETYPE.update(_FRUIT_ARCHETYPE_TAGS)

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
    category: CHANNEL_VOICE_CTAS["documentary"][index % len(CHANNEL_VOICE_CTAS["documentary"])]
    for index, category in enumerate(TITLE_PATTERNS)
}

# Hard cap for Shorts titles outside the fruit lane (the fruit lane keeps its
# tighter FRUIT_TITLE_MAX_LEN). Both caps honour word boundaries.
TITLE_MAX_LEN = 60

# Words that make a bad leftover when a title is cut short mid-phrase.
DANGLING_TITLE_WORDS = {
    "a", "an", "and", "as", "at", "but", "by", "for", "if", "in", "is", "it",
    "its", "it's", "of", "on", "or", "the", "then", "this", "that", "to",
    "was", "with", "—", "-",
}

# Emoji/symbol spam: titles and hashtags must stay clean text.
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2049\u203C\u2122\u2764\u2757]"
)

# Spam tags: at most one of these may appear in a video's tag set.
SPAMMY_TAGS = {"fyp", "viral", "foryou", "foryoupage"}

# Last-resort tags when archetype + discovery pools cannot fill the set.
GENERIC_FALLBACK_TAGS = [
    "storytime", "plotflicks", "animatedshorts", "shortsfeed",
    "microfiction", "story", "animation",
]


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


def _fruit_template(fruit: str, seed_text: str = "") -> str:
    """Reproducible punchy fruit-lane template title for ``fruit``."""
    rng = random.Random(_stable_seed(f"{fruit}|{seed_text}"))
    return rng.choice(FRUIT_TITLE_TEMPLATES).format(fruit=fruit)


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
        return _fruit_template(fruit, title)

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
    return _fruit_template(fruit, title)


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
        candidate = _truncate_title(candidate, max_len)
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


def _stable_seed(text: str) -> int:
    """Process-stable integer seed so pseudo-random picks are reproducible."""
    digest = hashlib.md5((text or "seed").encode("utf-8")).hexdigest()
    return int(digest, 16)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


_TOPIC_STOPWORDS = {
    "this", "that", "these", "those", "with", "about", "after", "before",
    "would", "could", "should", "there", "their", "watch", "again", "today",
    "when", "where", "which", "while", "them", "then", "from", "into", "your",
    "have", "been", "were", "still", "over", "under", "because", "people",
    "everyone", "somebody", "nobody", "never", "pretending", "done",
}


def _topic_word(text: str) -> str:
    """Pick a plausible concrete topical noun from a phrase, else ''."""
    for word in re.findall(r"[a-zA-Z]{4,}", (text or "").lower()):
        if word not in _TOPIC_STOPWORDS:
            return word
    return ""


def _truncate_title(text: str, max_len: int = TITLE_MAX_LEN) -> str:
    """Cut ``text`` to ``max_len`` without splitting a word or leaving junk.

    Cuts at a word boundary, drops dangling connector words, and strips
    trailing punctuation; guaranteed never to exceed ``max_len``.
    """
    cleaned = _clean_phrase(text)
    if len(cleaned) <= max_len:
        return cleaned
    clipped = cleaned[:max_len]
    if " " in clipped.strip():
        clipped = clipped.rsplit(" ", 1)[0]
    words = clipped.split()
    while len(words) > 1 and words[-1].lower().strip(".!?…'\"") in DANGLING_TITLE_WORDS:
        words.pop()
    clipped = " ".join(words).rstrip(" \t.,!?;:-…").strip()
    if not clipped:
        # Single over-long token: a hard cut is the only option, but keep the
        # result free of trailing punctuation junk.
        clipped = re.sub(r"[^\w')\]]+$", "", cleaned[:max_len])
    return clipped


def _sanitize_title(text: str, max_len: int = TITLE_MAX_LEN) -> str:
    """Normalize a candidate title: strip emoji, de-shout ALL-CAPS, cap length."""
    cleaned = EMOJI_RE.sub("", _clean_phrase(text))
    caps_seen = 0
    tokens = []
    for word in cleaned.split():
        core = re.sub(r"[^A-Za-z]", "", word)
        if len(core) >= 3 and word.isupper() and core.isupper():
            caps_seen += 1
            if caps_seen > 1:  # one shouted word is allowed, not two
                word = word.capitalize()
        tokens.append(word)
    return _truncate_title(" ".join(tokens), max_len)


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
    """Build contextual title candidates from hook, script, and category.

    Deterministic for the same story: pseudo-random pattern picks are seeded
    from the story content, so identical stories yield identical candidate
    lists. Returns at least 8 distinct candidates, each <=60 chars, cut at
    word boundaries, with no emoji and at most one ALL-CAPS word.
    """
    category = getattr(story_output, "content_category", "mystery")
    hook = _clean_phrase(getattr(story_output, "hook_line", ""))
    script = getattr(story_output, "voice_script", "") or ""
    phrase = _extract_best_script_phrase(script)
    patterns = TITLE_PATTERNS.get(category, TITLE_PATTERNS["mystery"])
    rng = random.Random(_stable_seed(f"{hook}|{script[:120]}|{archetype_name}"))

    hook_core = hook.rstrip(".!?").strip()
    topic = _fruit_for_archetype(archetype_name) or _topic_word(hook_core) or _topic_word(phrase)

    candidates: List[str] = []
    add = candidates.append
    contract = getattr(story_output, "contract", None)
    for value in (
        getattr(contract, "hook", ""),
        getattr(contract, "on_screen_hook", ""),
        getattr(contract, "concept", ""),
    ):
        if isinstance(value, str) and value.strip():
            add(value.strip())
    add(hook_core or phrase or "Watch this twice")
    if phrase and phrase.lower() != hook_core.lower():
        add(phrase)
    if hook_core:
        add(f"POV: {_lower_first(hook_core)}")
        if not hook.endswith("?"):
            add(f"{hook_core}?")
    if topic:
        add(f"Why is nobody talking about this {topic}")
        add(f"Nobody noticed this {topic}")
        add(f"The {topic} saw everything")

    chosen = rng.sample(patterns, min(2, len(patterns)))
    candidates.extend(chosen)
    candidates.append(f"{phrase}..." if phrase else f"{chosen[0]}...")

    unique: List[str] = []
    seen: set = set()

    def _add_cleaned(raw: str) -> None:
        cleaned = _sanitize_title(raw, TITLE_MAX_LEN)
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            unique.append(cleaned)

    for raw in candidates:
        _add_cleaned(raw)

    # Top up to at least 8 distinct candidates from the category pattern bank.
    for raw in list(patterns) + [f"{p}?" for p in patterns[:3]]:
        if len(unique) >= 8:
            break
        _add_cleaned(raw)

    # Fruit lane: every candidate must name its archetype's fruit or the
    # content QA gate (text_fruit_match) rejects the finished video.
    return _enforce_fruit_titles(unique, archetype_name)


def _enforce_fruit_options(options: List[str], archetype_name: str, max_len: int = FRUIT_TITLE_MAX_LEN) -> List[str]:
    """Enforce the fruit rule on already-generated title options.

    Unlike :func:`_enforce_fruit_titles`, this never *adds* template
    candidates: each option is kept only when it names its own fruit and no
    other lane fruit (repaired where possible), otherwise dropped. Used for
    LLM-provided titles so a compliant option can win selection on merit.
    """
    fruit = _fruit_for_archetype(archetype_name)
    if not fruit:
        return [o for o in options if _clean_phrase(o)]

    kept: List[str] = []
    seen: set = set()
    for option in options:
        option = _truncate_title(option, max_len)
        if not _clean_phrase(option):
            continue
        fruits = _title_fruits(option)
        if fruits != {fruit}:
            if fruit in fruits:
                continue  # names its fruit *and* another: QA would flag it
            option = _repair_title_with_fruit(option, fruit, max_len=max_len)
        option = _truncate_title(option, max_len)
        if _title_fruits(option) != {fruit} or option.lower() in seen:
            continue
        seen.add(option.lower())
        kept.append(option)
    return kept


def _build_hashtags(
    archetype_name: str,
    category: str,
    seed_text: str,
    extra_tags: tuple = (),
) -> List[str]:
    """Build exactly 8 clean, reproducible hashtags for a video.

    Layout: #shorts first, 2-3 niche tags from the story topic/archetype,
    2-3 broad discovery tags, no duplicates, all lowercase, no spaces or
    punctuation, and at most one spam tag (#fyp/#viral/#foryou). Seeded from
    the title so the same video always gets the same tags.
    """
    rng = random.Random(_stable_seed(seed_text or f"{archetype_name}|{category}"))
    niche_pool = [re.sub(r"[^a-z0-9]", "", str(t).lower()) for t in TAGS_BY_ARCHETYPE.get(archetype_name, [])]
    if not niche_pool:
        niche_pool = [category.replace("_", "") or "storytime", "storytime", "microfiction"]
    niche_pool = [t for t in dict.fromkeys(niche_pool) if t]

    if category == "surreal":
        # Preserve the lane identity: original animation tags first.
        priority = ["surrealanimation", "originalanimation", "animatedstory"]
        niche = priority[:3]
        rest_pool = [t for t in niche_pool if t not in priority]
    else:
        niche = rng.sample(niche_pool, min(3, len(niche_pool)))
        rest_pool = niche_pool
        if category == "fruit_animated":
            # Lane identity must survive tag sampling (content QA checks it).
            niche = ["fruit_animated"] + [t for t in niche if t != "fruit_animated"][:2]
            rest_pool = [t for t in niche_pool if t != "fruit_animated"]
    broad = rng.sample(VIRAL_TAGS, min(3, len(VIRAL_TAGS)))

    tags = ["shorts"]
    seen = {"shorts"}
    spam_left = 1
    for raw in extra_tags:
        if len(tags) >= 8:
            break
        tag = re.sub(r"[^a-z0-9]", "", str(raw).lower().lstrip("#"))
        if not tag or tag in seen:
            continue
        if tag in SPAMMY_TAGS:
            if spam_left <= 0:
                continue
            spam_left -= 1
        seen.add(tag)
        tags.append(tag)
    for tag in niche + broad:
        if len(tags) >= 8:
            break
        if tag not in seen:
            seen.add(tag)
            tags.append(tag)
    core_fill = [t for t in CORE_TAGS if t != "shorts"]
    for tag in tuple(core_fill) + tuple(rest_pool) + tuple(GENERIC_FALLBACK_TAGS):
        if len(tags) >= 8:
            break
        if tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tags[:8]


def _build_summary_line(story_output: StoryOutput, category: str, archetype_name: str) -> str:
    """One keyword-rich summary line that leads the video description."""
    hook = _clean_phrase(getattr(story_output, "hook_line", ""))
    base = CATEGORY_DESCRIPTION_LINES.get(category, "Dark, cinematic, and built for the replay.")
    parts = []
    if hook:
        parts.append(hook.rstrip(".!?"))
    parts.append(base)
    summary = " — ".join(parts)
    topic = _fruit_for_archetype(archetype_name)
    if topic and topic not in summary.lower():
        summary = f"{summary} (animated {topic} mini-story)"
    return summary


def _build_description(summary_line: str, category: str, tags: List[str]) -> str:
    """Description: keyword summary, one comment-bait question CTA, then the
    exactly-3 hashtags YouTube displays above the Shorts title."""
    cta_line = COMMENT_CTA_LINES.get(category, CHANNEL_VOICE_CTAS["documentary"][0])
    visible_hashtags = " ".join(f"#{t}" for t in tags[:3])
    return f"{summary_line}\n{cta_line}\n\n{visible_hashtags}\n\n@PlotFlicks"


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
    hook = _clean_phrase(getattr(story_output, "hook_line", ""))

    # 1. Generate contextual title from script/hook/category, then pick the
    #    highest-CTR candidate using the title CTR scoring module. The hook is
    #    passed so a candidate repeating the hook verbatim gets penalized.
    title_candidates = _build_title_candidates(story_output, archetype_name)
    try:
        from pipeline.title_ctr import select_best_title
        title, title_score = select_best_title(title_candidates, category, hook_line=hook)
        if title_score.get("score", 0) < 20 and title_candidates:
            title = title_candidates[0]
    except Exception:
        title = title_candidates[0] if title_candidates else "Watch this twice"

    # 2. Build tags - relevant beats broad spam, and reproducible beats random.
    #    Seeded from the title so the same video always packages the same way.
    tags = _build_hashtags(archetype_name, category, seed_text=title)

    # 3. Generate description: one keyword-rich summary line, one comment-bait
    #    question CTA, and exactly the three hashtags YouTube shows up top.
    summary_line = _build_summary_line(story_output, category, archetype_name)
    description = _build_description(summary_line, category, tags)

    packaging_inputs = {
        "script": story_output.voice_script,
        "subtitle_script": story_output.subtitle_script,
        "hook_line": story_output.hook_line,
        "duration_seconds": story_output.duration_seconds,
        "content_category": category,
        "archetype_name": archetype_name,
    }
    return Metadata(
        title=title,
        description=description,
        tags=tags,
        category="Entertainment",
        inputs_fingerprint=metadata_inputs_fingerprint(packaging_inputs),
    )


def _llm_prompt(story_output: StoryOutput, archetype_name: str, category: str) -> str:
    """Tighter prompt: 5 title options, keyword summary + question, niche/broad hashtags."""
    hook = _clean_phrase(getattr(story_output, "hook_line", ""))
    script = (getattr(story_output, "voice_script", "") or "")[:200]

    prompt = f'''Write YouTube Shorts metadata for this video.

Hook: {hook}
Script: {script}...
Archetype: {archetype_name}
Category: {category}
'''
    # Fruit lane: the title must name the star fruit or content QA rejects
    # the video, so make that a hard instruction for the model.
    fruit_word = _fruit_for_archetype(archetype_name)
    if fruit_word:
        prompt += f'''Hard rule: the TITLE must contain the word "{fruit_word}" exactly, and no other fruit name.
'''
    prompt += '''Give 5 different TITLE options as a numbered list. Each title: max 60 characters, one clear curiosity gap (open loop, a specific time or number, POV:, "nobody noticed", or a rewatch hook). No ALL-CAPS shouting beyond one word and no emoji.
DESCRIPTION: first line = a one-sentence keyword-rich summary of the video; second line = one comment-bait question.
HASHTAGS: 6-8 lowercase tags with no spaces or punctuation — 3-4 niche tags about the story topic/archetype plus 2-3 broader discovery tags. At most one of #fyp #viral #foryou.

Format:
TITLE:
1. [title]
2. [title]
...
DESCRIPTION:
[summary line]
[question line]
HASHTAGS: #tag1 #tag2 ...'''
    return prompt


_LLM_SECTION_LABELS = ("TITLE", "DESCRIPTION", "DESC", "HASHTAGS", "TAGS")


def _llm_section(text: str, label: str) -> str:
    """Return the raw text of a ``LABEL:`` section, robust to markdown scaffolding."""
    match = re.search(
        rf"(?im)^[\ \t]*(?:[-*•][\ \t]*)?(?:\*\*)?{label}s?(?:\*\*)?[\ \t]*:?",
        text,
    )
    if not match:
        return ""
    rest = text[match.end():]
    nxt = re.search(
        rf"(?im)^[\ \t]*(?:[-*•][\ \t]*)?(?:\*\*)?(?:{'|'.join(_LLM_SECTION_LABELS)})s?(?:\*\*)?[\ \t]*:?",
        rest,
    )
    return rest[:nxt.start()] if nxt else rest


def _clean_llm_option_line(line: str) -> str:
    """Strip markdown bullets, numbering, bold markers and quotes from a line."""
    line = line.strip()
    line = re.sub(r"^(?:[-*•]+|\d+[.)]|\(\d+\))[\ \t]*", "", line)
    line = line.strip("*_").strip()
    line = line.strip(' "\'\u201c\u201d\u2018\u2019')
    return line.strip()


def _parse_llm_metadata(text: str):
    """Parse an LLM metadata reply into (titles, description_line, raw_tags).

    Handles numbered lists, markdown bullets, bold markers, and quotes around
    titles. Never raises: malformed input just yields empty parts.
    """
    titles: List[str] = []
    description_line = ""
    raw_tags: List[str] = []
    if not text:
        return titles, description_line, raw_tags

    title_block = _llm_section(text, "TITLE")
    for line in title_block.splitlines():
        cleaned = _clean_llm_option_line(line)
        if (
            cleaned
            and not cleaned.endswith(":")
            and cleaned.lower() not in {"n/a", "na", "none", "title", "titles"}
            and len(titles) < 5
        ):
            titles.append(cleaned)

    for line in _llm_section(text, "DESCRIPTION").splitlines():
        cleaned = _clean_llm_option_line(line)
        if cleaned and not cleaned.startswith("@"):
            description_line = cleaned
            break

    hashtag_block = _llm_section(text, "HASHTAGS") or _llm_section(text, "TAGS")
    raw_tags = [t.lstrip("#") for t in re.findall(r"#[\w\-']+", hashtag_block)]
    if len(raw_tags) < 4:
        raw_tags.extend(
            re.findall(r"(?m)^[\ \t]*(?:[-*•][\ \t]*)?(?:\d+[.)][\ \t]*)?#?([\w\-']{2,24})[\ \t]*$", hashtag_block)
        )
    return titles, description_line, raw_tags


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
        fruit_word = _fruit_for_archetype(archetype_name)
        hook = _clean_phrase(getattr(story_output, "hook_line", ""))

        prompt = _llm_prompt(story_output, archetype_name, category)
        text = generate_gemini_text(
            None,
            prompt,
            model=GEMINI_MODEL,
            max_output_tokens=768,
        )
        if not text:
            raise RuntimeError("AI provider returned an empty metadata response")

        # Parse robustly, then pick the strongest title option via CTR scoring.
        raw_titles, desc_line, raw_tags = _parse_llm_metadata(text)
        title_options: List[str] = []
        seen_titles: set = set()
        for raw_title in raw_titles[:5]:
            cleaned = _sanitize_title(raw_title, TITLE_MAX_LEN)
            if cleaned and cleaned.lower() not in seen_titles:
                seen_titles.add(cleaned.lower())
                title_options.append(cleaned)

        # Fruit lane: an LLM title that drops the fruit noun gets the fruit
        # repaired onto it, or is discarded in favour of compliant candidates.
        # "Compliant" mirrors content QA: the archetype's fruit and no other.
        if fruit_word:
            title_options = _enforce_fruit_options(title_options, archetype_name)

        if title_options:
            try:
                from pipeline.title_ctr import select_best_title
                title, _ = select_best_title(title_options, category, hook_line=hook)
            except Exception:
                title = title_options[0]
        else:
            fallback_candidates = _build_title_candidates(story_output, archetype_name)
            if fallback_candidates:
                try:
                    from pipeline.title_ctr import select_best_title
                    title, _ = select_best_title(fallback_candidates, category, hook_line=hook)
                except Exception:
                    title = fallback_candidates[0]
            else:
                title = "Watch this twice"

        # Tags: normalized to the exact 8-tag layout, seeded from the title so
        # the same video packages the same way on every run.
        tags = _build_hashtags(archetype_name, category, seed_text=title, extra_tags=tuple(raw_tags[:8]))

        # Description: keyword-rich summary first, one comment-bait question,
        # then exactly the three hashtags YouTube displays above the title.
        summary_line = desc_line or _build_summary_line(story_output, category, archetype_name)
        if category == "surreal":
            summary_line = (
                f"{summary_line}\n"
                "Original animated micro-story: one impossible rule, one strange world, and a payoff worth replaying."
            )
        description = _build_description(summary_line, category, tags)

        print(f"      LLM generated title: {title}")

        return Metadata(
            title=title,
            description=description,
            tags=tags,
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

