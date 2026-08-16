"""
Six-stage narrative engine for high-engagement vertical shorts.
Maps every category to the DECLARE->ASSESS->ISOLATE->PROCESS->BUILD->REVEAL formula.

Generates StoryOutput with a StoryBlueprint attached for structural scoring.
"""
import random
from dataclasses import dataclass
from typing import List, Tuple

from core.archetypes import StoryArchetype
from core.constraints import ContentConstraints
from pipeline.story_generator import StoryOutput, StoryBlueprint


@dataclass
class NarrativeBeat:
    text: str
    duration: float
    intensity: int
    stage: str = ""


CATEGORY_BANKS = {
    "mystery": {
        "declare": [
            "This detail should not exist.",
            "The missing part is this.",
            "One frame changes everything.",
            "Nobody notices the first time.",
        ],
        "assess": [
            "At first it looked completely normal.",
            "Nobody noticed it the first time.",
            "I almost scrolled past it too.",
            "Everything seemed ordinary at first glance.",
        ],
        "isolate": [
            "Then the pattern repeated in the worst way.",
            "Then I saw the same mark again.",
            "Then the timestamp stopped making sense.",
            "Then the detail that broke the story appeared.",
        ],
        "process": [
            "That is when the whole clip turned sinister.",
            "That is when I realized it was deliberate.",
            "That is when the silence felt loud.",
            "That is when the normal explanation stopped working.",
        ],
        "build": [
            "That is when the detail became impossible to explain.",
            "The pattern was too clean to be random.",
            "That single frame changed how the whole clip read.",
            "After that, the obvious answer stopped working.",
        ],
        "reveal": [
            "Go back and count what changed.",
            "Watch the corner, not the center.",
            "The second look is the dangerous one.",
            "The clue was hiding in plain sight the whole time.",
        ],
    },
    "reddit_story": {
        "declare": [
            "I should have stayed quiet.",
            "This ruined my whole week.",
            "I never meant to post this.",
            "The reply I should not have opened.",
        ],
        "assess": [
            "It started like a normal confession thread.",
            "I thought people were joking at first.",
            "It was supposed to be anonymous.",
            "It felt harmless for the first few minutes.",
        ],
        "isolate": [
            "Then someone replied with my real name.",
            "Then a stranger described my apartment exactly.",
            "Then the comments knew something private.",
            "Then the post started sounding too specific.",
        ],
        "process": [
            "Every refresh made it worse somehow.",
            "The thread felt less fake every minute.",
            "After that, nobody sounded human anymore.",
            "The details kept lining up in the worst way.",
        ],
        "build": [
            "That is when the thread turned dark for real.",
            "Every new reply made the situation worse.",
            "That is when I wished I had not asked.",
            "The comments were reading me like a script.",
        ],
        "reveal": [
            "I still have not opened the last message.",
            "You would log out too after that.",
            "That was the moment I stopped laughing.",
            "The last comment made me delete the whole account.",
        ],
    },
    "psychology": {
        "declare": [
            "The dangerous people look calm.",
            "Confidence can be a warning.",
            "Most manipulation sounds gentle.",
            "The scariest control feels like care.",
        ],
        "assess": [
            "They do not rush because they do not need to.",
            "They study what you want first.",
            "They make you feel seen before they move.",
            "It starts with small compromises you barely notice.",
        ],
        "isolate": [
            "Then they start rewriting what you remember.",
            "Then your own instincts start sounding wrong.",
            "Then you defend the person hurting you.",
            "Then you start doubting your own reactions.",
        ],
        "process": [
            "That is how control starts looking like comfort.",
            "That is why the smartest people still fall for it.",
            "That is when the trap feels safest.",
            "That is how isolation becomes invisible.",
        ],
        "build": [
            "That is when the manipulation became invisible.",
            "The victim starts defending their abuser at this point.",
            "That is the moment the trap became comfortable.",
            "After that, leaving felt impossible.",
        ],
        "reveal": [
            "The red flag is how peaceful it feels.",
            "If it feels too perfect, look closer.",
            "People rarely notice until it costs them.",
            "That is the part nobody recognizes until it is too late.",
        ],
    },
    "shock": {
        "declare": [
            "This part sounds fake.",
            "Nobody believes the ending.",
            "The last detail is insane.",
            "Wait until you hear the rest.",
        ],
        "assess": [
            "Everything was ordinary for about ten seconds.",
            "Nothing looked viral until the reveal.",
            "It starts boring on purpose.",
            "The setup is designed to feel normal.",
        ],
        "isolate": [
            "Then the impossible detail finally appears.",
            "Then the whole story flips upside down.",
            "Then the thing everyone missed shows up.",
            "Then the one detail that breaks everything arrives.",
        ],
        "process": [
            "After that, every earlier second feels different.",
            "After that, the normal version disappears.",
            "After that, the first half gets darker.",
            "After that, you realize the clues were everywhere.",
        ],
        "build": [
            "That is when the impossible detail landed.",
            "The reveal was hiding in the first frame.",
            "That is the part nobody catches the first time.",
            "The truth was there the whole time.",
        ],
        "reveal": [
            "That is why people keep replaying it.",
            "Rewatch it and you will hate the setup.",
            "The twist starts long before the twist.",
            "The ending makes the beginning feel like a lie.",
        ],
    },
    "controversy": {
        "declare": [
            "People hate hearing this.",
            "This opinion costs followers.",
            "Nobody says the real part.",
            "The truth loses you friends.",
        ],
        "assess": [
            "Most advice is designed to sound safe.",
            "Popular does not mean honest.",
            "People clap for ideas that keep them stuck.",
            "Comfortable lies beat uncomfortable truth every time.",
        ],
        "isolate": [
            "Then the truth shows up in behavior.",
            "Then you notice who benefits from the lie.",
            "Then the polite version falls apart.",
            "Then the reactions prove the point for you.",
        ],
        "process": [
            "That is why the loudest voices sound rehearsed.",
            "That is why the algorithm loves soft lies.",
            "That is why comfort keeps winning.",
            "That is why people argue instead of listening.",
        ],
        "build": [
            "That is the reaction that proves the point.",
            "The pushback reveals exactly what people defend.",
            "That is why the conversation always stops here.",
            "The discomfort tells you it is working.",
        ],
        "reveal": [
            "Argue with it if you want. It still lands.",
            "The comments will prove the point for free.",
            "If this made you defensive, ask why.",
            "The resistance to this idea is the whole problem.",
        ],
    },
    "social_commentary": {
        "declare": [
            "Modern life trains this.",
            "We all pretend otherwise.",
            "This is the lonely part.",
            "Nobody admits this out loud.",
        ],
        "assess": [
            "Everyone is performing even when nobody asks.",
            "Most people are exhausted from being watched.",
            "Image replaced intimacy a long time ago.",
            "Connection became content without anyone noticing.",
        ],
        "isolate": [
            "Then attention becomes more valuable than honesty.",
            "Then real connection starts feeling inefficient.",
            "Then silence feels suspicious instead of peaceful.",
            "Then being alone starts feeling like failure.",
        ],
        "process": [
            "That is how people become brands by accident.",
            "That is why everything feels louder and emptier.",
            "That is why being perceived feels like work.",
            "That is how loneliness became a market.",
        ],
        "build": [
            "That is the loneliness people do not admit.",
            "Performance becomes identity at this stage.",
            "After that, being seen feels like the only option.",
            "The quietest people feel this the most.",
        ],
        "reveal": [
            "The scary part is how normal it feels.",
            "That is not connection. It only looks like it.",
            "We built the machine, then fed it ourselves.",
            "The loneliest generation has the most followers.",
        ],
    },
    "motivation": {
        "declare": [
            "Nobody posts this phase.",
            "The ugly part matters.",
            "This is where winners break.",
            "The before picture nobody wants to show.",
        ],
        "assess": [
            "Before momentum, everything feels embarrassing.",
            "You look average right before you level up.",
            "Most people quit during the silent stretch.",
            "The middle part looks nothing like the highlight reel.",
        ],
        "isolate": [
            "Then discipline starts carrying what motivation cannot.",
            "Then repetition becomes a personality.",
            "Then pain turns into proof.",
            "Then the work starts changing who you are.",
        ],
        "process": [
            "That is when the excuses stop sounding intelligent.",
            "That is when doubt loses its authority.",
            "That is when the work finally hardens you.",
            "That is when quitting feels like the smart option.",
        ],
        "build": [
            "That is the point where most people stop.",
            "The growth happens after the embarrassment phase.",
            "That is when discipline has to replace motivation.",
            "The breakthrough is hiding in this discomfort.",
        ],
        "reveal": [
            "Keep going long enough and they call it talent.",
            "The comeback starts where the applause disappears.",
            "You do not need hype. You need another day.",
            "The version you want is hiding in the work you avoid.",
        ],
    },
    "unbelievable": {
        "declare": [
            "This sounds completely made up.",
            "The weirdest part is real.",
            "You will think I lied.",
            "This should not be possible.",
        ],
        "assess": [
            "It starts small enough to ignore.",
            "At first it feels almost boring.",
            "Nothing about the setup warns you.",
            "The beginning gives no sign of what comes.",
        ],
        "isolate": [
            "Then one detail destroys the normal version.",
            "Then the timeline stops adding up.",
            "Then the proof gets embarrassingly obvious.",
            "Then the detail that changes everything surfaces.",
        ],
        "process": [
            "After that, disbelief becomes the whole hook.",
            "After that, it gets harder to explain away.",
            "After that, every normal excuse collapses.",
            "After that, coincidence stops being an explanation.",
        ],
        "build": [
            "That is when coincidence stopped being an option.",
            "The proof was inconveniently specific.",
            "Every explanation felt harder to defend.",
            "That is when the impossible became the only answer.",
        ],
        "reveal": [
            "That is why nobody agrees on what happened.",
            "The part people argue about is the point.",
            "Tell me this does not feel impossible.",
            "I still do not fully believe it and I was there.",
        ],
    },
    "conspiracy": {
        "declare": [
            "The pattern keeps repeating.",
            "This coincidence feels staged.",
            "I hate how neat this is.",
            "It keeps happening and nobody notices.",
        ],
        "assess": [
            "One example is easy to ignore.",
            "Two examples still feel random.",
            "At first I called it paranoia.",
            "Small details feel meaningless until they stack.",
        ],
        "isolate": [
            "Then the same detail appeared again.",
            "Then a stranger used the exact phrase.",
            "Then the numbers lined up too well.",
            "Then the same name kept surfacing.",
        ],
        "process": [
            "After that, coincidence stops feeling innocent.",
            "After that, every clue starts leaning the same way.",
            "After that, the pattern begins watching back.",
            "After that, questioning it feels like the trap.",
        ],
        "build": [
            "That is the coincidence that broke the pattern.",
            "The same number kept appearing everywhere.",
            "After that, paranoia started feeling rational.",
            "That is when the pattern started feeling personal.",
        ],
        "reveal": [
            "Maybe it is nothing. That is the scary answer.",
            "Ignore it if you want. It still keeps happening.",
            "Paranoia gets interesting when it starts being right.",
            "The scary part is how neatly everything connects.",
        ],
    },
    "creepy_story": {
        "declare": [
            "I still hate remembering this.",
            "This happened way too fast.",
            "I knew something was off.",
            "I should have listened to my gut.",
        ],
        "assess": [
            "At first the room felt completely ordinary.",
            "It started with one detail I could not place.",
            "Nothing looked dangerous from the outside.",
            "Everything seemed normal until it was not.",
        ],
        "isolate": [
            "Then I heard the wrong voice behind me.",
            "Then my phone showed a photo I never took.",
            "Then the silence started feeling occupied.",
            "Then the door moved when nobody was there.",
        ],
        "process": [
            "After that, every second felt borrowed.",
            "After that, the air changed instantly.",
            "After that, I stopped trusting what was normal.",
            "After that, the room felt smaller and darker.",
        ],
        "build": [
            "That is when the silence felt wrong.",
            "The air changed before anything happened.",
            "That is when I knew I was not alone.",
            "Every instinct told me to leave.",
        ],
        "reveal": [
            "I still check that corner first.",
            "That is the part I cannot explain.",
            "You would remember it too.",
            "I still do not know what I saw that night.",
        ],
    },
}


def _build_beats(category: str) -> List[NarrativeBeat]:
    """Build a 6-beat narrative progression from the category bank."""
    bank = CATEGORY_BANKS.get(category, CATEGORY_BANKS["mystery"])
    durations = [2.0, 2.2, 2.4, 2.6, 3.0, 3.2]
    stage_order = ["declare", "assess", "isolate", "process", "build", "reveal"]

    lines = []
    for i, stage in enumerate(stage_order):
        text = random.choice(bank[stage])
        lines.append((text, stage))

    return [
        NarrativeBeat(text=text, duration=durations[i], intensity=min(5, 2 + i), stage=stage)
        for i, (text, stage) in enumerate(lines)
    ]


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


def _build_blueprint(beats: List[NarrativeBeat], category: str, archetype: StoryArchetype) -> StoryBlueprint:
    """Construct a StoryBlueprint from the generated beats."""
    stage_map = {}
    for beat in beats:
        if beat.stage and beat.stage not in stage_map:
            stage_map[beat.stage] = beat.text

    # Extract engagement mechanics from the beats and category
    hook_text = beats[0].text if beats else ""
    reveal_text = beats[-1].text if beats else ""

    return StoryBlueprint(
        topic=category.replace("_", " ").title(),
        emotional_hook_type="curiosity" if category in ("mystery", "shock", "unbelievable", "conspiracy")
        else "recognition" if category in ("psychology", "social_commentary")
        else "fear" if category in ("creepy_story")
        else "injustice" if category in ("reddit_story", "controversy")
        else "recognition",
        target_audience="everyone",
        declare=stage_map.get("declare", ""),
        assess=stage_map.get("assess", ""),
        isolate=stage_map.get("isolate", ""),
        process=stage_map.get("process", ""),
        build=stage_map.get("build", ""),
        reveal=stage_map.get("reveal", ""),
        concrete_detail=reveal_text,
        comment_bait=f"Would you have noticed the {category.replace('_', ' ')} detail?",
        loop_trigger=f"The opening hits different after the {stage_map.get('reveal', 'reveal')[:40].lower()}",
        archetype_name=archetype.name,
        content_category=category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
    )


def generate_dynamic_story(archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    category = getattr(archetype, "content_category", "mystery")
    beats = _build_beats(category)
    voice_script = " ".join(beat.text for beat in beats)

    while len(voice_script.split()) > constraints.max_word_count and len(beats) > 4:
        beats.pop(-2)
        voice_script = " ".join(beat.text for beat in beats)

    target_duration = max(
        float(constraints.min_duration),
        min(float(constraints.max_duration), sum(beat.duration for beat in beats)),
    )
    subtitle_script, total_duration = _beats_to_subtitles(beats, target_duration=target_duration)

    blueprint = _build_blueprint(beats, category, archetype)

    hook_text = beats[0].text if beats else "Watch this closely."

    return StoryOutput(
        voice_script=voice_script,
        subtitle_script=subtitle_script,
        hook_line=hook_text,
        duration_seconds=total_duration,
        content_category=category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
        blueprint=blueprint,
        emotional_hook_type=blueprint.emotional_hook_type,
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
    )



