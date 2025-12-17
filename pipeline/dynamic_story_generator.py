import random
from dataclasses import dataclass
from typing import List, Dict, Tuple
from core.constraints import ContentConstraints
from core.archetypes import StoryArchetype
from pipeline.story_generator import StoryOutput

@dataclass
class StoryComponent:
    text: str
    duration: float

class AssetLibrary:
    """Holds the vocabulary and sentence fragments for story generation."""
    
    COMMON_SENSORY = {
        "sight": ["a flickering light", "a shadow moving", "the door slightly ajar", "dust motes dancing", "a stain on the wall"],
        "sound": ["a floorboard creaking", "a distant hum", "breathing", "scratching inside the wall", "a whisper"],
        "touch": ["cold air", "dampness", "static electricity", "a sudden chill", "sticky residue"],
        "smell": ["ozone", "old paper", "rot", "metallic tang", "burnt hair"],
    }

    ARCHETYPE_SPECIFIC = {
        "The Watcher": {
            "subjects": ["It", "The figure", "Someone", "A face", "Eyes"],
            "actions": ["watched", "stared", "smiled", "waited", "stood"],
            "locations": ["behind the tree", "in the window", "at the foot of my bed", "across the street"],
            "feelings": ["paranoia", "being seen", "exposed", "hunted"],
        },
        "The Loop": {
            "subjects": ["The hallway", "The day", "My routine", "The clock", "The exit"],
            "actions": ["repeated", "reset", "started over", "didn't change", "looped"],
            "locations": ["corridor", "stairwell", "room", "elevator"],
            "feelings": ["deja vu", "exhaustion", "trapped", "confusion"],
        },
        "The Glitch": {
            "subjects": ["The sky", "My reflection", "The texture", "The world", "People"],
            "actions": ["flickered", "lagged", "pixelated", "froze", "clipped"],
            "locations": ["reality", "the simulation", "the render", "the horizon"],
            "feelings": ["unreal", "artificial", "wrong", "disconnected"],
        },
        # Fallback for others
        "default": {
            "subjects": ["The shadow", "The noise", "Something", "It"],
            "actions": ["moved", "changed", "appeared", "vanished"],
            "locations": ["in the corner", "behind me", "under the door"],
            "feelings": ["fear", "dread", "uncertainty"],
        }
    }

    HOOKS = [
        "I didn't notice it at first.",
        "It started with a sound.",
        "I thought I was alone.",
        "Nobody believes me.",
        "I found this footage.",
        "Don't look behind you.",
        "I made a mistake.",
    ]

    TWISTS = [
        "Then I realized it was me.",
        "But I live alone.",
        "It had no face.",
        "I never woke up.",
        "It was already inside.",
        "The door was locked from the outside.",
    ]

class GrammarEngine:
    """Assembles sentences from components."""
    
    @staticmethod
    def generate_sentence(archetype: str, structure_type: str) -> str:
        assets = AssetLibrary.ARCHETYPE_SPECIFIC.get(archetype, AssetLibrary.ARCHETYPE_SPECIFIC["default"])
        
        if structure_type == "sensory":
            sense = random.choice(list(AssetLibrary.COMMON_SENSORY.keys()))
            detail = random.choice(AssetLibrary.COMMON_SENSORY[sense])
            return f"I {GrammarEngine._get_sense_verb(sense)} {detail}."
            
        elif structure_type == "action":
            subj = random.choice(assets["subjects"])
            act = random.choice(assets["actions"])
            loc = random.choice(assets["locations"])
            return f"{subj} {act} {loc}."
            
        elif structure_type == "reaction":
            feeling = random.choice(assets["feelings"])
            return f"I felt a sudden {feeling}."
            
        return "Something was wrong."

    @staticmethod
    def _get_sense_verb(sense: str) -> str:
        return {
            "sight": "saw",
            "sound": "heard",
            "touch": "felt",
            "smell": "smelled"
        }.get(sense, "sensed")

def generate_dynamic_story(archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    """
    Generates a unique story dynamically.
    Structure: Hook -> Sensory Setup -> Rising Action -> Climax -> Twist
    """
    
    # 1. Hook
    hook = random.choice(AssetLibrary.HOOKS)
    script_components = [(hook, 2.5)]
    
    # 2. Sensory Setup (Atmosphere)
    setup = GrammarEngine.generate_sentence(archetype.name, "sensory")
    script_components.append((setup, 3.0))
    
    # 3. Rising Action (Specific to Archetype)
    action1 = GrammarEngine.generate_sentence(archetype.name, "action")
    script_components.append((action1, 3.0))
    
    # 4. Climax (Intensification)
    action2 = GrammarEngine.generate_sentence(archetype.name, "action")
    # Make it more immediate
    action2 = "Then " + action2.lower()
    script_components.append((action2, 3.0))
    
    # 5. Twist
    twist = random.choice(AssetLibrary.TWISTS)
    script_components.append((twist, 3.5))
    
    # Assemble final output
    voice_script = " ".join([c[0] for c in script_components])
    
    # Create subtitle script with timing
    subtitle_script = []
    current_time = 0.0
    for text, duration in script_components:
        subtitle_script.append((text, current_time, current_time + duration))
        current_time += duration
        
    total_duration = current_time
    
    return StoryOutput(
        voice_script=voice_script,
        subtitle_script=subtitle_script,
        hook_line=hook,
        duration_seconds=total_duration
    )
