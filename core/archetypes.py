from dataclasses import dataclass


@dataclass(frozen=True)
class StoryArchetype:
    name: str
    description: str
    preferred_visual: str
    content_category: str = "mystery"
    mood: str = "cinematic"
    music_mood: str = "tense"


ARCHETYPES = [
    StoryArchetype(
        name="Unsettling Mystery",
        description="A dark, curiosity-driven reveal built around a missing clue or impossible detail",
        preferred_visual="atmospheric",
        content_category="mystery",
        mood="dark_cinematic",
        music_mood="tense",
    ),
    StoryArchetype(
        name="Reddit Confession",
        description="A first-person confession that escalates fast and ends with a chilling or jaw-dropping twist",
        preferred_visual="room",
        content_category="reddit_story",
        mood="confessional",
        music_mood="brooding",
    ),
    StoryArchetype(
        name="Dark Psychology",
        description="A psychologically sticky insight about human behavior, obsession, manipulation, or self-sabotage",
        preferred_visual="figure",
        content_category="psychology",
        mood="brooding",
        music_mood="brooding",
    ),
    StoryArchetype(
        name="Shocking Reveal",
        description="A hook-first short built around a twist, hidden pattern, or outrageous escalation",
        preferred_visual="figure",
        content_category="shock",
        mood="urgent",
        music_mood="high_energy",
    ),
    StoryArchetype(
        name="Controversial Take",
        description="A bold opinion or taboo observation framed to trigger discussion, disagreement, and comments",
        preferred_visual="hallway",
        content_category="controversy",
        mood="provocative",
        music_mood="high_energy",
    ),
    StoryArchetype(
        name="Social Commentary",
        description="A sharp observation about modern culture, status, loneliness, or attention that feels uncomfortably true",
        preferred_visual="outdoor",
        content_category="social_commentary",
        mood="dark_cinematic",
        music_mood="brooding",
    ),
    StoryArchetype(
        name="Motivational Switch",
        description="An emotionally charged comeback or mindset flip that starts hard and ends empowering",
        preferred_visual="outdoor",
        content_category="motivation",
        mood="uplifting",
        music_mood="uplifting",
    ),
    StoryArchetype(
        name="You Won't Believe This",
        description="A story engineered around disbelief, escalation, and a final detail viewers will want to rewatch",
        preferred_visual="room",
        content_category="unbelievable",
        mood="urgent",
        music_mood="high_energy",
    ),
    StoryArchetype(
        name="Conspiracy Spiral",
        description="A paranoia-heavy narrative about patterns, surveillance, hidden systems, or unsettling coincidences",
        preferred_visual="hallway",
        content_category="conspiracy",
        mood="paranoid",
        music_mood="tense",
    ),
    StoryArchetype(
        name="Creepy Personal Story",
        description="An intimate, unsettling personal anecdote with strong sensory detail and a dark final beat",
        preferred_visual="mirror",
        content_category="creepy_story",
        mood="dark_cinematic",
        music_mood="tense",
    ),
]
