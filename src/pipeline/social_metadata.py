"""Copy-ready posting metadata derived from a supplied topic and script.

The output is consumed verbatim by ``pipeline.brief_runner._package_metadata``
and by the uploaders, so the returned shape must stay stable::

    {
        "youtube": {title, description, tags, pinned_comment,
                    video_file, thumbnail_file},
        "instagram": {caption, hashtags, cover_note, alt_text,
                      video_file, thumbnail_file},
        "stock_credits": [...],
    }

Copy strategy:

* title       - best of a few candidate hooks, capped at 60 chars on a word
                boundary and scored with ``pipeline.title_ctr`` when available.
* hashtags    - ``#shorts`` first, then niche tags from the topic's noun
                phrases, then broad discovery tags from a keyword map.
* description - keyword summary, CTA, exactly three hashtags, handle, credits.
* caption     - hook, CTA, handle, credits, hashtags last.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

TITLE_LIMIT = 60
COVER_LIMIT = 40
MAX_TAGS = 8
DESCRIPTION_TAGS = 3
# The channel name is never a tag or hashtag.
BRAND_TAGS = ("#internetstories",)
CHANNEL_VOICE_CTAS: dict[str, tuple[str, ...]] = {
    "documentary": (
        "What detail stayed with you?",
        "Which part changed how you saw it?",
        "What do you think happened next?",
    ),
    "hype": (
        "Which detail caught you off guard?",
        "Would you have seen that coming?",
        "What would you do next?",
    ),
}

_TOKEN = re.compile(r"[A-Za-z][A-Za-z'\u2019]*")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE = re.compile(r"\s+")
_TRAILING_JUNK = re.compile(r"[\s.,;:!?\u2014\u2013\-\u2026'\"\u201d\u2019)\]]+$")
_WRAPPING_QUOTES = "\"'\u201c\u201d\u2018\u2019"

# Words that never make a useful hashtag.
_STOPWORDS = frozenset(
    """a about above across actually after again against all almost along already also
    although always am among an and another any anyone anything are around as at away
    back be became because become been before being below best better between beyond both
    but by can cannot could did do does doing done down during each either else enough
    even ever every everyone everything few first for from further get gets getting go
    goes going gone got had has have having he her here hers herself him himself his how
    however i if in into is it its itself just keep kept know last least less let like
    little long made make makes making many may maybe me might mine more most much must my
    myself near need never new next no nobody none nor not nothing now of off often on
    once one only or other others our ours out over own past perhaps put quite rather
    really said same say says see seems she should since so some someone something still
    such sure take than that the their theirs them themselves then there these they thing
    things think this those though through thus time to together too toward two under
    until up upon us use used using very via want was way we well went were what whatever
    when where whether which while who whom why will with within without would yet you
    your yours yourself""".split()
)

# Weak/structural words that read as spam in a tag.
_FILLER = frozenset(
    """video videos short shorts watch like follow subscribe today daily quick new full
    part stuff really actually basically literally anymore enough almost nearly hardly
    mostly usually sometimes probably definitely everyone somebody anybody""".split()
)

# Short but meaningful nouns worth a tag despite the 4-letter rule.
_SHORT_CONTENT = frozenset({"ai", "art", "war", "tax", "gym", "dna", "oil", "law", "math"})

# Words that must not end a truncated title.
_DANGLING = frozenset(
    """a an and the of to in on for with about that this these those your my our is are
    was were be been you it its at by or but from as how why what who when them their
    got get""".split()
)

_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)

# Broad discovery tags: keyword set -> tags. Order breaks ties between categories.
_DISCOVERY_TAGS: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (
        frozenset(
            """money finance financial savings saving debt budget invest investing
            investment salary income tax taxes credit wealth rich broke spending spend
            frugal retirement compound interest stocks""".split()
        ),
        ("#money", "#personalfinance"),
    ),
    (
        frozenset(
            """health fitness workout gym muscle weight diet protein sleep run running
            exercise calories strength cardio yoga stretch""".split()
        ),
        ("#fitness", "#health"),
    ),
    (
        frozenset(
            """ai tech technology software coding code programming computer robot robots
            chatgpt algorithm startup app apps phone data internet cyber""".split()
        ),
        ("#tech", "#ai"),
    ),
    (
        frozenset(
            """science space physics biology chemistry universe planet quantum experiment
            scientist brain evolution atom energy""".split()
        ),
        ("#science", "#didyouknow"),
    ),
    (
        frozenset(
            """history ancient century empire war rome roman egypt egyptian medieval
            revolution historical civilization""".split()
        ),
        ("#history", "#historyfacts"),
    ),
    (
        frozenset(
            """motivation mindset discipline habit habits success goal goals productivity
            focus confidence procrastination grit""".split()
        ),
        ("#motivation", "#mindset"),
    ),
    (
        frozenset(
            """psychology anxiety stress emotion emotions memory relationship
            relationships lonely loneliness therapy behavior""".split()
        ),
        ("#psychology", "#mentalhealth"),
    ),
    (
        frozenset(
            """food recipe cooking cook kitchen meal coffee bread sugar eat eating snack
            dinner breakfast""".split()
        ),
        ("#food", "#recipe"),
    ),
    (
        frozenset(
            """travel trip city cities country island beach hiking flight abroad tourism
            backpacking hotel""".split()
        ),
        ("#travel", "#wanderlust"),
    ),
    (
        frozenset(
            """game games gaming gamer console playstation xbox nintendo esports
            minecraft fortnite""".split()
        ),
        ("#gaming", "#gamedev"),
    ),
)

_DEFAULT_DISCOVERY = ("#storytime", "#didyouknow")


# --------------------------------------------------------------------------- #
# text helpers
# --------------------------------------------------------------------------- #
def _tokens(text: str) -> list[str]:
    """Lowercase alphabetic words, apostrophes removed."""
    words = []
    for raw in _TOKEN.findall(text or ""):
        word = raw.casefold().replace("'", "").replace("\u2019", "")
        if word:
            words.append(word)
    return words


def _singular(word: str) -> str:
    """Cheap singular form so 'sleeps' and 'sleep' share a tag/keyword."""
    if (
        len(word) >= 5
        and word.endswith("s")
        and not word.endswith(("ss", "us", "is", "ous"))
    ):
        return word[:-1]
    return word


def _is_content(word: str) -> bool:
    return (
        word not in _STOPWORDS
        and word not in _FILLER
        and (len(word) >= 4 or word in _SHORT_CONTENT)
    )


def _is_tag_word(word: str) -> bool:
    """Content word that also reads as a noun-ish tag, not an adverb or verb form."""
    if not _is_content(word):
        return False
    if word.endswith("ly"):
        return False
    if len(word) >= 6 and word.endswith(("ing", "ed")):
        return False
    return True


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(" ", (text or "")).strip()


def _clean(text: str) -> str:
    """Collapse whitespace, strip wrapping quotes and trailing punctuation junk."""
    text = _collapse(text).strip(_WRAPPING_QUOTES).strip()
    text = _TRAILING_JUNK.sub("", text).strip()
    letters = [char for char in text if char.isalpha()]
    if len(letters) > 3 and all(char.isupper() for char in letters):
        text = text.capitalize()
    return text


def _trim(text: str, limit: int) -> str:
    """Cut ``text`` to ``limit`` chars on a word boundary, never mid-word."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = _clean(cut)
    words = cut.split()
    while len(words) > 1 and words[-1].casefold() in _DANGLING:
        words.pop()
    return _clean(" ".join(words))


def _fit(text: str, limit: int) -> str:
    """Clean then trim, preserving a genuine trailing question mark."""
    question = _collapse(text).endswith("?")
    body = _trim(_clean(text), limit - 1 if question else limit)
    if not body:
        return ""
    if question and len(body) + 1 <= limit:
        return f"{body}?"
    return body


def _display(text: str) -> str:
    """Capitalise a leading lowercase word without mangling ``iPhone``-style names."""
    text = _clean(text)
    if not text:
        return ""
    if text[0].islower() and (len(text) == 1 or text[1].islower()):
        return text[0].upper() + text[1:]
    return text


def _topic_phrase(topic: str) -> str:
    """Topic without a leading article, so templates read naturally."""
    text = _clean(topic)
    stripped = _LEADING_ARTICLE.sub("", text).strip()
    return stripped or text


_CLAUSE_STARTS = frozenset(
    """how why what when where who whom whose whether if can could should do does did
    is are was were will would""".split()
)

_CASE_FIXES = {"ai": "AI", "dna": "DNA", "api": "API"}


def _fix_case(text: str) -> str:
    """Restore casing for initialisms that read as typos in lowercase."""
    def replace(match: re.Match[str]) -> str:
        return _CASE_FIXES.get(match.group(0).casefold(), match.group(0))

    return re.sub(r"\b[A-Za-z]{2,3}\b", replace, text)


def _is_clause(topic: str) -> bool:
    """True when the topic is a sentence fragment ('how AI changes hiring'), not a noun."""
    words = _tokens(topic)
    return bool(words) and words[0] in _CLAUSE_STARTS


def _lower_first(text: str) -> str:
    """Lowercase the first letter for mid-sentence use, keeping ``iPhone`` intact."""
    if not text:
        return text
    if text[0].isupper() and (len(text) == 1 or text[1].islower()):
        return text[0].lower() + text[1:]
    return text


# --------------------------------------------------------------------------- #
# title
# --------------------------------------------------------------------------- #
def _first_sentence(script: str) -> str:
    text = (script or "").strip()
    if not text:
        return ""
    line = text.splitlines()[0].strip()
    return _SENTENCE_SPLIT.split(line, maxsplit=1)[0].strip()


def _title_candidates(brief, contract=None) -> list[tuple[str, bool]]:
    """Candidate titles as ``(text, fits_without_truncation)`` pairs."""
    topic = _clean(getattr(brief, "topic", "") or "")
    phrase = _topic_phrase(topic)
    first = _first_sentence(getattr(brief, "script", "") or "")
    premise = getattr(brief, "premise", "")
    raw = []
    for value in (
        getattr(contract, "hook", ""),
        getattr(contract, "on_screen_hook", ""),
        f"{getattr(contract, 'concept', '').rstrip('?.!')}?"
        if isinstance(getattr(contract, "concept", ""), str)
        and getattr(contract, "concept", "").strip()
        else "",
    ):
        if isinstance(value, str) and value.strip():
            raw.append(value.strip())
    if first:
        raw.append(first)
    if isinstance(premise, str) and premise.strip():
        raw.append(premise.strip())
    if phrase:
        # Grounded fallback only: the topic itself. Templated claims ("3 things you got
        # wrong about X") can contradict the script, so none are generated.
        raw.append(f"{_display(phrase)}?" if _is_clause(phrase) else _display(phrase))
    candidates: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for text in raw:
        fitted = _fix_case(_fit(text, TITLE_LIMIT))
        if not fitted or fitted.casefold() in seen:
            continue
        seen.add(fitted.casefold())
        candidates.append((fitted, len(_collapse(text)) <= TITLE_LIMIT))
    if not candidates:
        return [("Your next 60 seconds", True)]
    return candidates


def _title(brief, contract=None) -> str:
    candidates = _title_candidates(brief, contract)
    # A complete hook always beats one that had to be cut off mid-thought.
    pool = [text for text, complete in candidates if complete] or [
        text for text, _complete in candidates
    ]
    best = pool[0]
    try:  # title_ctr is optional; the brief pipeline must not depend on it.
        from pipeline.title_ctr import select_best_title

        selected, _score = select_best_title(
            pool,
            topic=getattr(brief, "topic", "") or "",
            opening=_first_sentence(getattr(brief, "script", "") or ""),
        )
        if isinstance(selected, str) and selected.strip():
            best = selected
    except Exception:  # noqa: BLE001 - fall back to the plain first candidate
        best = pool[0]
    best = _fix_case(_fit(best, TITLE_LIMIT))
    return best or candidates[0][0]


def _cover_note(brief, title: str, contract=None) -> str:
    """Short Reels cover text: the title if it fits, else the shortest hook that does."""
    for candidate in (title, *(text for text, _complete in _title_candidates(brief, contract))):
        if len(candidate) <= COVER_LIMIT:
            return candidate
    return _fit(title, COVER_LIMIT)


# --------------------------------------------------------------------------- #
# hashtags
# --------------------------------------------------------------------------- #
def _niche_tags(topic: str, limit: int = 3) -> list[str]:
    """Tags from the topic's noun phrases, e.g. 'personal finance' -> #personalfinance."""
    words = [_singular(word) for word in _tokens(topic)]
    content = {word for word in words if _is_tag_word(word)}
    phrases = []
    for left, right in zip(words, words[1:]):
        if left == right or left not in content or right not in content:
            continue
        phrase = f"{left}{right}"
        if 6 <= len(phrase) <= 22 and phrase not in phrases:
            phrases.append(phrase)
    ordered: list[str] = []
    for phrase in phrases[:2]:
        ordered.append(phrase)
    for word in words:
        if len(ordered) >= limit:
            break
        if word not in content or len(word) < 4:
            continue
        if any(word in phrase for phrase in ordered):
            continue
        ordered.append(word)
    tags = []
    for tag in ordered[:limit]:
        candidate = f"#{tag}"
        if candidate not in tags:
            tags.append(candidate)
    return tags


def _discovery_tags(topic: str, script: str, limit: int = 3) -> list[str]:
    """Broad discovery tags, preferring categories the topic itself names."""
    topic_words = {_singular(word) for word in _tokens(topic)}
    script_words = {_singular(word) for word in _tokens(script)}
    scored: list[tuple[int, int, tuple[str, ...]]] = []
    for index, (keywords, mapped) in enumerate(_DISCOVERY_TAGS):
        singular_keywords = {_singular(word) for word in keywords}
        hits = len(topic_words & singular_keywords) * 3 + len(
            script_words & singular_keywords
        )
        if hits:
            scored.append((hits, index, mapped))
    scored.sort(key=lambda item: (-item[0], item[1]))
    strong = [item for item in scored if item[0] >= 3] or scored[:1]
    tags: list[str] = []
    for _hits, _index, mapped in strong:
        for tag in mapped:
            if tag not in tags:
                tags.append(tag)
        if len(tags) >= limit:
            break
    if not tags:
        tags = list(_DEFAULT_DISCOVERY)
    elif len(tags) == 1:
        for tag in _DEFAULT_DISCOVERY:
            if tag not in tags:
                tags.append(tag)
    return tags[:limit]


def _hashtags(topic: str, script: str) -> list[str]:
    """Up to eight lowercase tags: #shorts, brand tags, discovery tags."""
    tags = ["#shorts", *BRAND_TAGS]
    for tag in _niche_tags(topic) + _discovery_tags(topic, script):
        if tag not in tags:
            tags.append(tag)
    for tag in _DEFAULT_DISCOVERY:
        if len(tags) >= 5:
            break
        if tag not in tags:
            tags.append(tag)
    return tags[:MAX_TAGS]


# --------------------------------------------------------------------------- #
# copy blocks
# --------------------------------------------------------------------------- #
def _summary(topic: str, contract=None) -> str:
    promise = getattr(contract, "audience_promise", "")
    trigger = getattr(contract, "send_trigger", "")
    concept = getattr(contract, "concept", "")
    specifics = [
        value.strip()
        for value in (promise, trigger, concept)
        if isinstance(value, str) and value.strip()
    ]
    if specifics:
        return " ".join(specifics[:2])
    display = _fix_case(_display(topic)) or "This story"
    return f"{display} \u2014 explained in under a minute"


def _channel_cta(text: str, channel_voice: str, topic: str = "") -> str:
    bank = CHANNEL_VOICE_CTAS.get(channel_voice, CHANNEL_VOICE_CTAS["documentary"])
    seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
    cta = bank[seed % len(bank)]
    phrase = _fix_case(_topic_phrase(topic))
    return f"On {phrase}: {cta[0].lower()}{cta[1:]}" if phrase else cta


def _credits(pexels_sources: list[dict]) -> list[str]:
    return [
        f"Stock footage: {item.get('creator', 'Pexels creator')} on Pexels \u2014 "
        f"{item.get('video_url', '')}"
        for item in pexels_sources or []
        if item.get("provider") == "pexels" and item.get("video_url")
    ]


def build_social_metadata(
    brief,
    pexels_sources: list[dict],
    contract=None,
    channel_voice: str = "documentary",
) -> dict[str, Any]:
    topic = getattr(brief, "topic", "") or ""
    script = getattr(brief, "script", "") or ""
    cta = (getattr(brief, "cta", "") or "").strip()
    brand = getattr(brief, "brand", None)
    handle = (getattr(brand, "handle", "") or "").strip()

    title = _title(brief, contract)
    hashtags = _hashtags(topic, script)
    pinned_comment = _channel_cta(f"{topic}\n{script}", channel_voice, topic)
    credits = _credits(pexels_sources)
    credit_text = "\n".join(credits)

    description = "\n\n".join(
        part
        for part in (
            _summary(topic, contract),
            cta,
            " ".join(hashtags[:DESCRIPTION_TAGS]),
            handle,
            credit_text,
        )
        if part
    )
    caption = "\n\n".join(
        part
        for part in (title, cta, handle, credit_text, " ".join(hashtags))
        if part
    )
    youtube = {
        "title": title,
        "description": description,
        "tags": [tag[1:] for tag in hashtags],
        "pinned_comment": pinned_comment,
        "video_file": "final.mp4",
        "thumbnail_file": "thumbnail.jpg",
    }
    instagram = {
        "caption": caption,
        "hashtags": hashtags,
        "cover_note": _cover_note(brief, title, contract),
        "alt_text": f"Vertical captioned video about {_clean(topic) or 'this topic'}.",
        "video_file": "final.mp4",
        "thumbnail_file": "thumbnail.jpg",
    }
    return {
        "youtube": youtube,
        "instagram": instagram,
        "stock_credits": credits,
    }
