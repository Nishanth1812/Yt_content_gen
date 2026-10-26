from dataclasses import dataclass


@dataclass(frozen=True)
class StoryArchetype:
    name: str
    description: str
    preferred_visual: str
    content_category: str = "fruit_animated"
    mood: str = "playful"
    music_mood: str = "upbeat"
    visual_mode: str = "animated_fruit"


ARCHETYPES = [
    StoryArchetype(
        name="Banana HR",
        description="A talking banana with office authority, deadpan rules, and absurd promotions.",
        preferred_visual="office_still",
        content_category="fruit_animated",
        mood="absurd_deadpan",
        music_mood="upbeat",
    ),
    StoryArchetype(
        name="Orange DMV",
        description="An orange navigating bureaucracy with wrong-place humor; photo IDs with stems.",
        preferred_visual="dmv_still",
        content_category="fruit_animated",
        mood="absurd_deadpan",
        music_mood="upbeat",
    ),
    StoryArchetype(
        name="Apple Gym",
        description="An apple on exercise equipment breaking the rules, leaving a juice trail.",
        preferred_visual="gym_still",
        content_category="fruit_animated",
        mood="absurd_energy",
        music_mood="upbeat",
    ),
    StoryArchetype(
        name="Grapes Union",
        description="Grapes rolling with labor demands, picket signs, and juicer rebellion.",
        preferred_visual="union_still",
        content_category="fruit_animated",
        mood="absurd_rebellion",
        music_mood="upbeat",
    ),
    StoryArchetype(
        name="Lemon Weather",
        description="A cheerful lemon forecasting impossible weather, wearing tiny raincoats.",
        preferred_visual="weather_still",
        content_category="fruit_animated",
        mood="absurd_cheerful",
        music_mood="upbeat",
    ),
    StoryArchetype(
        name="Pineapple Bouncer",
        description="A pineapple in a suit enforcing absurd door rules while breaking them too.",
        preferred_visual="club_still",
        content_category="fruit_animated",
        mood="absurd_authority",
        music_mood="upbeat",
    ),
]
