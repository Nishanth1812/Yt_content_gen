"""
Compact fallback generator for hook-first vertical shorts.
Used when AI providers are unavailable.
"""
import random
from dataclasses import dataclass
from typing import List, Tuple

from core.archetypes import StoryArchetype
from core.constraints import ContentConstraints
from pipeline.story_generator import StoryOutput


@dataclass
class NarrativeBeat:
    text: str
    duration: float
    intensity: int


CATEGORY_BANKS = {
    "mystery": {
        "hook": ["This detail should not exist.", "The missing part is this.", "One frame changes everything."],
        "setup": ["At first it looked completely normal.", "Nobody noticed it the first time.", "I almost scrolled past it too."],
        "turn": ["Then the pattern repeated in the worst way.", "Then I saw the same mark again.", "Then the timestamp stopped making sense."],
        "escalation": ["That is when the whole clip turned sinister.", "That is when I realized it was deliberate.", "That is when the silence felt loud."],
        "payoff": ["Go back and count what changed.", "Watch the corner, not the center.", "The second look is the dangerous one."],
    },
    "reddit_story": {
        "hook": ["I should have stayed quiet.", "This ruined my whole week.", "I never meant to post this."],
        "setup": ["It started like a normal confession thread.", "I thought people were joking at first.", "It was supposed to be anonymous."],
        "turn": ["Then someone replied with my real name.", "Then a stranger described my apartment exactly.", "Then the comments knew something private."],
        "escalation": ["Every refresh made it worse somehow.", "The thread felt less fake every minute.", "After that, nobody sounded human anymore."],
        "payoff": ["I still have not opened the last message.", "You would log out too after that.", "That was the moment I stopped laughing."],
    },
    "psychology": {
        "hook": ["The dangerous people look calm.", "Confidence can be a warning.", "Most manipulation sounds gentle."],
        "setup": ["They do not rush because they do not need to.", "They study what you want first.", "They make you feel seen before they move."],
        "turn": ["Then they start rewriting what you remember.", "Then your own instincts start sounding wrong.", "Then you defend the person hurting you."],
        "escalation": ["That is how control starts looking like comfort.", "That is why the smartest people still fall for it.", "That is when the trap feels safest."],
        "payoff": ["The red flag is how peaceful it feels.", "If it feels too perfect, look closer.", "People rarely notice until it costs them."],
    },
    "shock": {
        "hook": ["This part sounds fake.", "Nobody believes the ending.", "The last detail is insane."],
        "setup": ["Everything was ordinary for about ten seconds.", "Nothing looked viral until the reveal.", "It starts boring on purpose."],
        "turn": ["Then the impossible detail finally appears.", "Then the whole story flips upside down.", "Then the thing everyone missed shows up."],
        "escalation": ["After that, every earlier second feels different.", "After that, the normal version disappears.", "After that, the first half gets darker."],
        "payoff": ["That is why people keep replaying it.", "Rewatch it and you will hate the setup.", "The twist starts long before the twist."],
    },
    "controversy": {
        "hook": ["People hate hearing this.", "This opinion costs followers.", "Nobody says the real part."],
        "setup": ["Most advice is designed to sound safe.", "Popular does not mean honest.", "People clap for ideas that keep them stuck."],
        "turn": ["Then the truth shows up in behavior.", "Then you notice who benefits from the lie.", "Then the polite version falls apart."],
        "escalation": ["That is why the loudest voices sound rehearsed.", "That is why the algorithm loves soft lies.", "That is why comfort keeps winning."],
        "payoff": ["Argue with it if you want. It still lands.", "The comments will prove the point for free.", "If this made you defensive, ask why."],
    },
    "social_commentary": {
        "hook": ["Modern life trains this.", "We all pretend otherwise.", "This is the lonely part."],
        "setup": ["Everyone is performing even when nobody asks.", "Most people are exhausted from being watched.", "Image replaced intimacy a long time ago."],
        "turn": ["Then attention becomes more valuable than honesty.", "Then real connection starts feeling inefficient.", "Then silence feels suspicious instead of peaceful."],
        "escalation": ["That is how people become brands by accident.", "That is why everything feels louder and emptier.", "That is why being perceived feels like work."],
        "payoff": ["The scary part is how normal it feels.", "That is not connection. It only looks like it.", "We built the machine, then fed it ourselves."],
    },
    "motivation": {
        "hook": ["Nobody posts this phase.", "The ugly part matters.", "This is where winners break."],
        "setup": ["Before momentum, everything feels embarrassing.", "You look average right before you level up.", "Most people quit during the silent stretch."],
        "turn": ["Then discipline starts carrying what motivation cannot.", "Then repetition becomes a personality.", "Then pain turns into proof."],
        "escalation": ["That is when the excuses stop sounding intelligent.", "That is when doubt loses its authority.", "That is when the work finally hardens you."],
        "payoff": ["Keep going long enough and they call it talent.", "The comeback starts where the applause disappears.", "You do not need hype. You need another day."],
    },
    "unbelievable": {
        "hook": ["This sounds completely made up.", "The weirdest part is real.", "You will think I lied."],
        "setup": ["It starts small enough to ignore.", "At first it feels almost boring.", "Nothing about the setup warns you."],
        "turn": ["Then one detail destroys the normal version.", "Then the timeline stops adding up.", "Then the proof gets embarrassingly obvious."],
        "escalation": ["After that, disbelief becomes the whole hook.", "After that, it gets harder to explain away.", "After that, every normal excuse collapses."],
        "payoff": ["That is why nobody agrees on what happened.", "The part people argue about is the point.", "Tell me this does not feel impossible."],
    },
    "conspiracy": {
        "hook": ["The pattern keeps repeating.", "This coincidence feels staged.", "I hate how neat this is."],
        "setup": ["One example is easy to ignore.", "Two examples still feel random.", "At first I called it paranoia."],
        "turn": ["Then the same detail appeared again.", "Then a stranger used the exact phrase.", "Then the numbers lined up too well."],
        "escalation": ["After that, coincidence stops feeling innocent.", "After that, every clue starts leaning the same way.", "After that, the pattern begins watching back."],
        "payoff": ["Maybe it is nothing. That is the scary answer.", "Ignore it if you want. It still keeps happening.", "Paranoia gets interesting when it starts being right."],
    },
    "creepy_story": {
        "hook": ["I still hate remembering this.", "This happened way too fast.", "I knew something was off."],
        "setup": ["At first the room felt completely ordinary.", "It started with one detail I could not place.", "Nothing looked dangerous from the outside."],
        "turn": ["Then I heard the wrong voice behind me.", "Then my phone showed a photo I never took.", "Then the silence started feeling occupied."],
        "escalation": ["After that, every second felt borrowed.", "After that, the air changed instantly.", "After that, I stopped trusting what was normal."],
        "payoff": ["I still check that corner first.", "That is the part I cannot explain.", "You would remember it too."],
    },
}


def _build_beats(category: str) -> List[NarrativeBeat]:
    bank = CATEGORY_BANKS.get(category, CATEGORY_BANKS["mystery"])
    durations = [2.1, 2.3, 2.5, 2.7, 3.0, 3.2]
    lines = [
        random.choice(bank["hook"]),
        random.choice(bank["setup"]),
        random.choice(bank["turn"]),
        random.choice(bank["escalation"]),
        random.choice(bank["turn"]),
        random.choice(bank["payoff"]),
    ]
    return [NarrativeBeat(text=text, duration=durations[i], intensity=min(5, 2 + i)) for i, text in enumerate(lines)]


def _beats_to_subtitles(beats: List[NarrativeBeat], target_duration: float | None = None) -> Tuple[List[Tuple[str, float, float]], float]:
    subtitles: List[Tuple[str, float, float]] = []
    cursor = 0.0
    for beat in beats:
        subtitles.append((beat.text, cursor, cursor + beat.duration))
        cursor += beat.duration

    total_duration = cursor
    if target_duration and total_duration > 0 and abs(target_duration - total_duration) > 0.01:
        scale = target_duration / total_duration
        subtitles = [(text, start * scale, end * scale) for text, start, end in subtitles]
        total_duration = target_duration

    return subtitles, total_duration


def generate_dynamic_story(archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    category = getattr(archetype, "content_category", "mystery")
    beats = _build_beats(category)
    voice_script = " ".join(beat.text for beat in beats)

    while len(voice_script.split()) > constraints.max_word_count and len(beats) > 4:
        beats.pop(-2)
        voice_script = " ".join(beat.text for beat in beats)

    target_duration = max(float(constraints.min_duration), min(float(constraints.max_duration), sum(beat.duration for beat in beats)))
    subtitle_script, total_duration = _beats_to_subtitles(beats, target_duration=target_duration)

    return StoryOutput(
        voice_script=voice_script,
        subtitle_script=subtitle_script,
        hook_line=beats[0].text if beats else "Watch this closely.",
        duration_seconds=total_duration,
        content_category=category,
        mood=getattr(archetype, "mood", "dark_cinematic"),
        music_mood=getattr(archetype, "music_mood", "tense"),
        visual_style=archetype.preferred_visual,
    )


def generate_story(archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    return generate_dynamic_story(archetype, constraints)
