"""
Six-stage narrative engine for high-engagement vertical shorts.
Maps every category to the DECLARE->ASSESS->ISOLATE->PROCESS->BUILD->REVEAL formula.

Generates StoryOutput with a StoryBlueprint attached for structural scoring.
"""
import operator
import random
from dataclasses import dataclass
from typing import List, Tuple

from core.archetypes import StoryArchetype
from core.constraints import ContentConstraints
from pipeline.story_generator import StoryOutput, StoryBlueprint
from pipeline.variant_history import choose_variant

#: Exactly the seed values ``random.Random`` accepts: integer-like values,
#: float, str, bytes and bytearray. ``None`` means "unseeded, vary per run".
#: Integer seeds keep their canonical one-to-one mapping onto the authored
#: variants; every other accepted type still selects a stable variant.
StorySeed = int | float | str | bytes | bytearray | None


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
    "surreal": {
        "declare": [
            "The wrong door opened at 12:01.",
            "Every shadow in the city pointed upward.",
            "The little moon in my pocket started ticking.",
            "At midnight, the hallway forgot my name.",
        ],
        "assess": [
            "I thought it was a glitch until the lights blinked back.",
            "At first, everyone treated it like a normal Tuesday.",
            "The impossible rule seemed harmless for one minute.",
            "Nobody noticed because the strange part looked beautiful.",
        ],
        "isolate": [
            "Then the floor opened a door into yesterday.",
            "Then the smallest shadow started moving first.",
            "Then the ticking began answering my questions.",
            "Then the hallway grew one extra door behind me.",
        ],
        "process": [
            "Every attempt to fix it made the world more specific.",
            "After that, the rule stopped applying to everyone else.",
            "The safer choice kept making the impossible worse.",
            "That is when the beautiful part started feeling dangerous.",
        ],
        "build": [
            "The whole room changed when I broke the rule.",
            "That is when the tiny moon finally went dark.",
            "The answer was hiding in the first impossible detail.",
            "By then, the world was waiting for me to choose.",
        ],
        "reveal": [
            "The door was the way back in. Would you step through?",
            "The shadow was leading me home. Did you notice when?",
            "I was the missing first frame. Would you rewind?",
            "Watch the corner again. Would you open it twice?",
        ],
    },
}


STAGE_ORDER = ["declare", "assess", "isolate", "process", "build", "reveal"]
BEAT_DURATIONS = [2.0, 2.2, 2.4, 2.6, 3.0, 3.2]


# The animated-fruit lane is a coherent mini-sitcom, not a random-line bank.
# Each entry below is one complete six-beat story (declare -> reveal) starring a
# single fruit in a single setting, with a concrete visual opening, an escalating
# middle and a question that lands the payoff. Beats never reference a different
# fruit, so mixing stages from different entries is impossible by construction.
# Six distinct stories per archetype give each canonical seed its own narrative.
FRUIT_STORY_TEMPLATES: dict[str, list[list[str]]] = {
    "Banana HR": [
        [
            "Your new manager is a banana.",
            "The banana scheduled a meeting about peel breaks.",
            "Nobody laughed, so the banana tightened its tie.",
            "By lunch, the banana banned desk snacking.",
            "Then the banana promoted the stapler to vice president.",
            "Would you quit or work for a banana boss?",
        ],
        [
            "The banana runs this office now.",
            "Every banana memo ends with one single rule.",
            "No one questioned the banana's new coffee tax.",
            "Then the banana fired the printer for smirking.",
            "By five, the banana owned the entire floor.",
            "Which fruit should replace this banana?",
        ],
        [
            "The banana hired itself as your boss.",
            "The banana's first rule was no questions before coffee.",
            "Then the banana demanded a bigger office chair.",
            "Nobody told the banana chairs are not for fruit.",
            "By five, the banana controlled every meeting.",
            "Would you take orders from a banana?",
        ],
        [
            "The banana runs your morning meeting.",
            "The banana's first rule bans all desk snacks.",
            "Nobody mentioned the banana's missing peel.",
            "Then the banana promoted a stapler again.",
            "By five the banana owned the snack drawer.",
            "Would you survive one week with this banana?",
        ],
        [
            "The banana scheduled a review with itself.",
            "The banana gave itself a glowing written evaluation.",
            "The banana filed the review under company secrets.",
            "Then the banana demanded a raise from the printer.",
            "By four the banana managed the whole building.",
            "Would you sign this banana's performance review?",
        ],
        [
            "A banana installed a clock for peels.",
            "The banana clocked everyone in at the peel counter.",
            "Nobody knew the banana kept the only key.",
            "Then the banana rewrote the timesheet for itself.",
            "By Friday the banana owned every lunch break.",
            "Would you clock in for this banana?",
        ],
    ],
    "Orange DMV": [
        [
            "An orange is stuck at the DMV.",
            "The orange waited since doors opened at 8.",
            "The clerk asked the orange to peel for its photo.",
            "The orange blinked, and the camera caught its stem.",
            "Then the orange failed the eye test for having none.",
            "Would you approve this orange licence?",
        ],
        [
            "The orange grabbed a DMV number.",
            "Number 42 finally called the orange after twenty minutes.",
            "The clerk demanded the orange remove its peel.",
            "The orange refused and kept its tiny stem.",
            "Then the photo showed an orange with no face.",
            "Should the DMV approve this orange?",
        ],
        [
            "The orange queued all morning.",
            "The orange brought every form except the right one.",
            "The clerk squinted at the orange's blank face.",
            "Then the orange signed the form with a stem.",
            "The photo machine gave up on the orange.",
            "Would you hire this orange as your driver?",
        ],
        [
            "An orange joined the DMV queue.",
            "The orange brought a peel and no forms.",
            "The clerk asked the orange to smile.",
            "The orange blinked with its whole stem.",
            "Then the orange failed the eye test again.",
            "Would you renew this orange's licence?",
        ],
        [
            "The orange took number forty-two today.",
            "The orange carried a DMV licence with no photo.",
            "The clerk asked the orange to show a face.",
            "Then the orange offered a pebble as ID.",
            "The desk stamped the orange approved anyway.",
            "Would you trust this orange on the road?",
        ],
        [
            "The DMV failed this orange's vision test.",
            "The orange read the DMV chart backwards and grinned.",
            "The clerk asked the orange to remove its stem.",
            "Then the orange insisted the stem was its signature.",
            "By closing the orange had its own parking space.",
            "Should the DMV licence this orange?",
        ],
    ],
    "Apple Gym": [
        [
            "There is an apple on the treadmill.",
            "The apple signed up for the hardest class.",
            "The trainer said no apple on the machines.",
            "The apple ran at 10 miles per hour anyway.",
            "The apple's juice trail reached the smoothie bar.",
            "What is your apple doing at the gym?",
        ],
        [
            "An apple just joined your gym.",
            "The apple skipped stretching and went straight to the weights.",
            "The apple bench-pressed a whole fruit bowl.",
            "Every apple rep squeezed out a little more juice.",
            "Then the apple flexed and bruised itself.",
            "Would you spot this apple?",
        ],
        [
            "The apple broke the gym rules.",
            "Rule one forbids apples on treadmills.",
            "The apple jogged straight past the sign.",
            "The treadmill wobbled under the apple's crunch.",
            "Then the apple claimed the squat rack forever.",
            "Could you outrun this apple?",
        ],
        [
            "The apple signed up for cardio today.",
            "The apple ignored every warning sign.",
            "The trainer told the apple to slow down.",
            "The apple ran faster out of pure spite.",
            "Then the apple bruised both its knees.",
            "Would you spot this stubborn apple?",
        ],
        [
            "An apple booked the gym's squat rack.",
            "The apple left a juice ring on every machine.",
            "The trainer asked the apple to wipe it down.",
            "Then the apple bench-pressed the cleaning bucket.",
            "By six the apple had joined every class.",
            "Would you share a gym with this apple?",
        ],
        [
            "An apple signed the waiver in juice.",
            "The apple listed one previous injury: gravity.",
            "The trainer warned the apple about the treadmill.",
            "Then the apple set the speed to maximum.",
            "The apple's juice trail led straight to the exit.",
            "Would you spot this apple on the bench?",
        ],
    ],
    "Grapes Union": [
        [
            "The grapes formed a union this morning.",
            "The grapes' demands were simple: dental and shade.",
            "Then the grapes rolled into the juicer anyway.",
            "The juicer paused to negotiate with the grapes.",
            "Every grape held a tiny picket sign.",
            "Would your fruit join this grape union?",
        ],
        [
            "The grapes are officially on strike.",
            "No grape will be pressed until demands are met.",
            "The manager offered the grapes a bigger bowl.",
            "The grapes rejected it and rolled to the door.",
            "Then the blender backed down from the grapes.",
            "Would you cross a grape picket line?",
        ],
        [
            "A bunch of grapes declared a strike.",
            "The grapes' list started with shorter stems.",
            "Then the vineyard ignored the grapes' tiny signs.",
            "The grapes rolled slowly toward the exit.",
            "By noon the whole aisle had joined the grapes.",
            "Would you lead the next grape strike?",
        ],
        [
            "The grapes held a vote this morning.",
            "Every grape wanted a longer lunch.",
            "The manager ignored the grapes completely.",
            "Then the grapes stopped the whole conveyor.",
            "By noon the grapes ran the packing line.",
            "Would you join the grapes on strike?",
        ],
        [
            "The grapes elected a shop steward today.",
            "The grapes demanded a voice in every blend.",
            "The foreman offered the grapes a smaller crate.",
            "Then the grapes rolled onto the conveyor together.",
            "By noon the whole line followed the grapes.",
            "Would you join this grape union?",
        ],
        [
            "A grape refused to enter the press.",
            "The grapes held a vote by rolling in silence.",
            "The manager offered the grapes better lighting.",
            "Then the grapes wrote their demands in juice.",
            "By dusk the press stood empty for the grapes.",
            "Would you stand with these grapes?",
        ],
    ],
    "Lemon Weather": [
        [
            "The lemon forecasts impossible weather today.",
            "Expect a light drizzle of pure lemon juice.",
            "Then the lemon forecast called for indoor thunderstorms.",
            "The lemon wore a tiny raincoat on air.",
            "By noon the lemon predicted a rainbow of zest.",
            "Would you trust a lemon forecast?",
        ],
        [
            "Your weather lemon is back on air.",
            "Today the lemon brings sour winds and sticky clouds.",
            "The lemon promised sunshine in every peel.",
            "Then the lemon sneezed and changed the forecast.",
            "The whole studio smelled like lemon rain.",
            "What weather would your lemon predict?",
        ],
        [
            "The lemon just broke the weather report.",
            "The lemon announced snow made entirely of zest.",
            "The lemon's tiny raincoat was purely decorative.",
            "Then the lemon forecast a week of fog.",
            "Nobody questioned the cheerful little lemon.",
            "Would you trust this lemon forecast?",
        ],
        [
            "The lemon is live on air.",
            "The lemon promised hail made of zest.",
            "Then the lemon changed the forecast twice.",
            "The lemon's umbrella was purely decorative.",
            "By noon the lemon predicted sour sunshine.",
            "What weather would this lemon promise?",
        ],
        [
            "The lemon forecast sour rain for noon.",
            "The lemon drew a cyclone on the studio glass.",
            "The producer asked the lemon to stop.",
            "Then the lemon promised hail the size of seeds.",
            "By noon the lemon had changed it twice.",
            "Would you pack an umbrella for this lemon?",
        ],
        [
            "The lemon forecast sunshine made of zest.",
            "The lemon wore sunglasses indoors for the forecast.",
            "The lemon ignored the producer's numbers.",
            "Then the lemon reported freezing rain in July.",
            "The studio windows fogged at the lemon's words.",
            "Would you trust a lemon with the weather?",
        ],
    ],
    "Pineapple Bouncer": [
        [
            "A pineapple guards the club door.",
            "The pineapple's only rule is no shoes, no entry.",
            "Then the pineapple let in a barefoot guest.",
            "The pineapple broke its own rule twice.",
            "By midnight the pineapple was dancing inside.",
            "Would you get past this pineapple?",
        ],
        [
            "The pineapple is working the door.",
            "No one enters the pineapple's club without a suit.",
            "Then the pineapple let in anyone with a nice hat.",
            "The pineapple checked no IDs and broke every rule.",
            "The pineapple waved itself straight inside.",
            "Should this pineapple be fired?",
        ],
        [
            "The pineapple owns this club door.",
            "The pineapple's rulebook is exactly one page long.",
            "Then the pineapple ignored its own list.",
            "The pineapple let in everyone and charged nobody.",
            "By two, the pineapple was the party.",
            "Would you dance with this pineapple?",
        ],
        [
            "The pineapple checks every guest tonight.",
            "The pineapple's rule list is one page.",
            "Then the pineapple waved in a barefoot guest.",
            "The pineapple broke its own rule immediately.",
            "By two the pineapple danced on the door.",
            "Would you trust this pineapple with the club?",
        ],
        [
            "The pineapple stamped every guest's wrist.",
            "The pineapple kept a list of forbidden haircuts.",
            "A guest asked the pineapple to explain the rules.",
            "Then the pineapple changed the list mid-sentence.",
            "By midnight the pineapple was stamping its own wrist.",
            "Would you get past this pineapple tonight?",
        ],
        [
            "The pineapple checked IDs at the door.",
            "The pineapple turned away a guest for smiling.",
            "The manager asked the pineapple to lighten up.",
            "Then the pineapple invented a new rule on the spot.",
            "By two the pineapple was guarding the empty bar.",
            "Would you argue with this pineapple?",
        ],
    ],
}


# Per-archetype beat banks for the animated-fruit lane.  Each of the six fruit
# archetypes gets its own six-stage bank and every line in a bank names ONLY
# that archetype's fruit, so `_build_beats` can never pull a foreign fruit into
# a story (the old shared CATEGORY_BANKS["fruit_animated"] mixed all six).  A
# bank is the transpose of the coherent stories above: line ``i`` of every
# stage is exactly the complete six-beat story at index ``i``.
FRUIT_ARCHETYPE_BANKS: dict[str, dict[str, list[str]]] = {
    name: {
        stage: [variant[index] for variant in variants]
        for index, stage in enumerate(STAGE_ORDER)
    }
    for name, variants in FRUIT_STORY_TEMPLATES.items()
}


def fruit_bank_for(archetype_name: str | None) -> dict[str, list[str]] | None:
    """Return the per-stage beat bank for a fruit archetype name, or None."""
    if not archetype_name:
        return None
    return FRUIT_ARCHETYPE_BANKS.get(archetype_name)


def _select_fruit_beats(
    archetype_name: str | None, seed: StorySeed = None
) -> List[Tuple[str, str]] | None:
    """Pick one coherent six-beat story from the archetype's own bank.

    Falls back to ``None`` for archetypes outside the animated-fruit lane so
    the caller can use the shared category bank instead.
    """
    bank = fruit_bank_for(archetype_name)
    if not bank:
        return None
    variant_count = min(len(bank[stage]) for stage in STAGE_ORDER)
    if seed is None:
        index = random.randrange(variant_count)
    else:
        # Canonical INTEGER seeds map one-to-one onto the authored stories, so
        # a seeded sweep exercises every distinct narrative instead of
        # colliding on a few indices. Other seed types are the ones
        # random.Random has always accepted (str, bytes, bytearray, float):
        # derive their index with Random instead of int(), which rejects them
        # and crashed callers that used string seeds. Either way, the same seed
        # always selects the same complete story.
        try:
            index = operator.index(seed) % variant_count
        except TypeError:
            index = random.Random(seed).randrange(variant_count)
    return [(bank[stage][index], stage) for stage in STAGE_ORDER]



def select_fruit_template(
    archetype_name: str, seed: StorySeed = None
) -> List[str] | None:
    """Pick one complete six-beat fruit story for an archetype.

    ``seed`` makes the choice deterministic (useful for tests); without a seed
    the shared ``random`` module is used so repeat runs vary between the
    internally-coherent variants. Accepted seed types match ``random.Random``.
    """
    beats = _select_fruit_beats(archetype_name, seed=seed)
    if beats is None:
        return None
    return [text for text, _stage in beats]


def _build_beats(
    category: str,
    archetype: StoryArchetype | None = None,
    seed: StorySeed = None,
    archetype_name: str | None = None,
) -> List[NarrativeBeat]:
    """Build a 6-beat narrative progression for a category.

    Fruit stories select the bank by ARCHETYPE NAME (not the shared category)
    so every beat comes from a single-fruit bank and the script always names
    its own fruit.  ``archetype_name`` is optional and defaults to the passed
    ``archetype``, so existing callers keep working unchanged.
    """
    name = archetype_name or (archetype.name if archetype is not None else None)
    if category == "fruit_animated":
        fruit_beats = _select_fruit_beats(name, seed=seed)
        if fruit_beats:
            return [
                NarrativeBeat(
                    text=text,
                    duration=BEAT_DURATIONS[i],
                    intensity=min(5, 2 + i),
                    stage=stage,
                )
                for i, (text, stage) in enumerate(fruit_beats)
            ]

    bank = CATEGORY_BANKS.get(category, CATEGORY_BANKS["mystery"])
    local_rng = random.Random(seed)

    lines = []
    ledger_hooks = _ledger_recent_hooks(name or category)
    for stage in STAGE_ORDER:
        # Only the opening beat is recorded in the ledger, so only it has history to avoid.
        recent = ledger_hooks if stage == STAGE_ORDER[0] else ()
        batch = [text for text, _stage in lines]
        try:
            text = choose_variant(name or category, bank[stage], recent, batch, local_rng)
        except ValueError:  # every variant is spent: repeat rather than fail the run
            text = choose_variant(name or category, bank[stage], (), (), local_rng)
        lines.append((text, stage))

    return [
        NarrativeBeat(text=text, duration=BEAT_DURATIONS[i], intensity=min(5, 2 + i), stage=stage)
        for i, (text, stage) in enumerate(lines)
    ]


def _ledger_recent_hooks(name: str) -> list[str]:
    """Hooks the topic ledger already holds for this archetype/category, newest 40 (empty if unreadable)."""
    try:
        from pipeline.topic_ledger import TopicLedger

        return [str(e["hook"]) for e in TopicLedger().entries()
                if e.get("hook") and e.get("archetype") in (None, name)][-40:]
    except Exception:  # noqa: BLE001 - the ledger must never block story generation
        return []


def remember_story(story: "StoryOutput", *, lane: str = "fruit", archetype: str = "", **extra) -> dict:
    """Record a generated story's hook/premise in the topic ledger; callers invoke it once a story is accepted."""
    from pipeline.topic_ledger import record

    return record({"lane": lane, "archetype": archetype or None, "hook": story.hook_line,
                   "premise": story.trend_topic or story.hook_line, "status": "generated", **extra})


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
    reveal_text = beats[-1].text if beats else ""

    if category == "fruit_animated":
        # The reveal beat is already the story's comment-bait question and the
        # isolate beat carries the concrete visual prop, so keep them grounded
        # in this specific fruit story instead of the generic category copy.
        concrete_detail = stage_map.get("isolate", reveal_text)
        comment_bait = reveal_text or f"Which fruit is next on the {archetype.name.lower()} shift?"
        loop_trigger = f"Watch the {archetype.name.split()[0].lower()} in the background on the second play."
    else:
        concrete_detail = reveal_text
        comment_bait = f"Would you have noticed the {category.replace('_', ' ')} detail?"
        loop_trigger = f"The opening hits different after the {stage_map.get('reveal', 'reveal')[:40].lower()}"

    return StoryBlueprint(
        topic=category.replace("_", " ").title(),
        emotional_hook_type="curiosity" if category in ("mystery", "shock", "unbelievable", "conspiracy")
        else "recognition" if category in ("psychology", "social_commentary", "fruit_animated")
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
        concrete_detail=concrete_detail,
        comment_bait=comment_bait,
        loop_trigger=loop_trigger,
        archetype_name=archetype.name,
        content_category=category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
    )


def generate_dynamic_story(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    trend_topic: str | None = None,
    seed: StorySeed = None,
) -> StoryOutput:
    category = getattr(archetype, "content_category", "mystery")
    beats = _build_beats(
        category, archetype=archetype, seed=seed, archetype_name=archetype.name
    )
    clean_trend = " ".join(str(trend_topic or "").split()).strip()
    if clean_trend and len(beats) >= 2:
        hook_topic = " ".join(clean_trend.split()[:6])
        beats[0].text = f"{hook_topic} changed everything."
        beats[1].text = f"At first, {clean_trend} looked completely normal."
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
    if clean_trend:
        blueprint.topic = clean_trend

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
        visual_mode=archetype.visual_mode,
        blueprint=blueprint,
        trend_topic=clean_trend,
        emotional_hook_type=blueprint.emotional_hook_type,
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
    )

