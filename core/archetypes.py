from dataclasses import dataclass


@dataclass(frozen=True)
class StoryArchetype:
    name: str
    description: str
    preferred_visual: str


ARCHETYPES = [
    StoryArchetype(
        name="The Watcher",
        description="Someone realizes they are being observed from the darkness",
        preferred_visual="forest",
    ),
    StoryArchetype(
        name="The Loop",
        description="Events repeat with subtle wrongness each time",
        preferred_visual="hallway",
    ),
    StoryArchetype(
        name="The Door",
        description="A door that should not exist appears where it never was",
        preferred_visual="interior",
    ),
    StoryArchetype(
        name="The Mirror",
        description="The reflection does something the person did not do",
        preferred_visual="mirror",
    ),
    StoryArchetype(
        name="The Message",
        description="A cryptic message appears with no sender",
        preferred_visual="desk",
    ),
    StoryArchetype(
        name="The Visitor",
        description="Something arrives that was not invited",
        preferred_visual="doorway",
    ),
    StoryArchetype(
        name="The Sound",
        description="An impossible sound comes from somewhere it should not",
        preferred_visual="room",
    ),
    StoryArchetype(
        name="The Memory",
        description="A memory reveals itself to be something else entirely",
        preferred_visual="window",
    ),
    StoryArchetype(
        name="The Empty Room",
        description="A room that feels occupied despite being empty",
        preferred_visual="empty_room",
    ),
    StoryArchetype(
        name="The Following",
        description="Footsteps match perfectly but no one is there",
        preferred_visual="path",
    ),
]
