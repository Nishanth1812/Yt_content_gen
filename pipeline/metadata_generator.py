from dataclasses import dataclass
from typing import List
from pipeline.story_generator import StoryOutput

@dataclass
class Metadata:
    title: str
    description: str
    tags: List[str]

TITLE_TEMPLATES = {
    "ambiguous": [
        "This wasn't in the report.",
        "I didn't notice it at first.",
        "The footage ends here.",
        "Nobody mentioned this before.",
        "They never told me about this part.",
        "Something changed after I left.",
        "I thought I knew this place.",
        "The record stops here.",
    ],
    "incomplete": [
        "It followed me from—",
        "Just before the lights went—",
        "I found it where—",
        "The last thing I remember—",
        "Right before it disappeared—",
        "When I turned around—",
    ],
    "cryptic": [
        "Room 304 doesn't exist.",
        "The clock showed the wrong time.",
        "My reflection moved first.",
        "Someone else's footsteps.",
        "The door was already open.",
        "It knew my name.",
    ],
    "matter_of_fact": [
        "I counted the rooms twice.",
        "The note was in my handwriting.",
        "This happened three times.",
        "I checked the timestamp.",
        "The footage was 10 seconds short.",
        "I never turned the light on.",
    ]
}

TAGS_BY_ARCHETYPE = {
    "The Loop": ["loop", "timeloop", "stuck", "infinity", "psychological"],
    "The Mirror": ["mirror", "reflection", "doppelganger", "scary", "creepy"],
    "The Door": ["locked", "door", "basement", "secret", "hidden"],
    "The Message": ["textmessage", "glitch", "warning", "foundfootage", "mystery"],
    "The Empty Room": ["liminal", "backrooms", "empty", "alone", "isolation"],
    "The Shadow": ["shadow", "follower", "stalker", "darkness", "paranormal"],
    "The Glitch": ["simulation", "matrix", "error", "reality", "scifi"],
    "The Memory": ["mandelaeffect", "memory", "forgotten", "nostalgia", "weird"],
    "The Sound": ["audio", "voice", "whisper", "sound", "recording"],
    "The Object": ["cursed", "artifact", "haunted", "item", "strange"]
}

COMMON_TAGS = ["shorts", "mystery", "thriller", "suspense", "storytime", "creepy", "horror", "scarystories"]

def generate_metadata(story_output: StoryOutput, archetype_name: str) -> Metadata:
    # 1. Generate Title
    script_lower = story_output.voice_script.lower()
    category = _select_category(archetype_name, script_lower)
    import random
    title = random.choice(TITLE_TEMPLATES[category])
    
    # 2. Generate Tags
    specific_tags = TAGS_BY_ARCHETYPE.get(archetype_name, ["mystery"])
    tags = list(set(COMMON_TAGS + specific_tags))
    
    # 3. Generate Description
    description = f"""{title}

{story_output.hook_line}

Subscribe for more daily mystery shorts.

#shorts #mystery #thriller #{specific_tags[0]}"""

    return Metadata(
        title=title,
        description=description,
        tags=tags
    )

def _select_category(archetype_name: str, script: str) -> str:
    if archetype_name in ["The Loop", "The Memory"]:
        return "incomplete"
    elif archetype_name in ["The Mirror", "The Door", "The Empty Room"]:
        return "cryptic"
    elif "I" in script[:50]:
        return "ambiguous"
    else:
        return "matter_of_fact"
