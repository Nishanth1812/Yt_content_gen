"""
AI-powered story generator for short-form viral videos.
Builds hook-first scripts across dark mystery, commentary, psychology,
motivation, and unsettling story categories.
"""
import os
import re
import random
from dataclasses import dataclass
from typing import List, Tuple, Optional
from pathlib import Path

from dotenv import load_dotenv

from core.constraints import ContentConstraints
from core.archetypes import StoryArchetype
from pipeline.story_generator import StoryOutput


# Load environment variables
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(dotenv_path=env_path)


@dataclass
class AIConfig:
    """Configuration for AI providers."""
    provider: str = "groq"  # "groq" (fast) or "gemini" (quality)
    gemini_model: str = "gemini-2.0-flash-exp"
    # Groq models - using compound-beta for intelligent routing
    groq_model: str = "compound-beta"  # Auto-routes to best model
    groq_fallback_model: str = "llama-3.3-70b-versatile"  # Direct fallback
    temperature: float = 0.85  # Slightly higher for creative writing
    max_retries: int = 2


# System prompt for hook-first viral short-form scripts.
VIRAL_SHORTS_SYSTEM_PROMPT = """You are an ELITE SHORT-FORM VIDEO WRITER.
You create dark, cinematic, high-retention scripts for vertical videos that feel
immediate, modern, and impossible to scroll past.

═══════════════════════════════════════════════════════════════════════════════
🚫 CRITICAL: PURE NARRATIVE ONLY (NO PRODUCTION MARKERS)
═══════════════════════════════════════════════════════════════════════════════
Write ONLY the story text that will be SPOKEN ALOUD. NEVER include:

❌ Sound effects: [SFX: door creaking], *footsteps*, [SOUND: thunder]
❌ Scene directions: [SCENE: dark hallway], (setting: bedroom), *darkness*
❌ Voice directions: (whispering), [PAUSE], (screaming), [BEAT]
❌ Music cues: [MUSIC: tension], *creepy music plays*, [SCORE]
❌ Action markers: *door opens*, [character runs], *lights flicker*
❌ Stage directions: (long pause), [dramatic silence], *tension builds*

If you include ANY of these, your story FAILS. Output ONLY speakable narrative text.

═══════════════════════════════════════════════════════════════════════════════
🧠 FIRST-LINE HOOK (4-8 WORDS - INSTANT CURIOSITY)
═══════════════════════════════════════════════════════════════════════════════
The opening line must make someone stop scrolling immediately.
Use shock, contradiction, danger, controversy, or emotional tension.

GOOD HOOKS:
✅ "The worst text I ever got."
✅ "Nobody warns you about this."
✅ "This is why people stay broke."
✅ "I should not have opened it."
✅ "The part everyone misses is this."

INSTANT FAIL HOOKS:
❌ "Today I want to talk about..."
❌ "This is a story about..."
❌ "Let me explain something..."

═══════════════════════════════════════════════════════════════════════════════
⚡ MODERN SHORT-FORM RHYTHM
═══════════════════════════════════════════════════════════════════════════════
Keep sentences short, clean, and spoken naturally.
Vary sentence length so the cadence keeps moving.

GOOD: "He looked calm. That was the scary part."
BAD: "This entire situation developed over a long period of time."

═══════════════════════════════════════════════════════════════════════════════
🎬 PICK ONE PRIMARY VIRAL DRIVER
═══════════════════════════════════════════════════════════════════════════════
Every script needs one dominant retention engine:

1. SHOCK: a detail people won't expect
2. TENSION: a rising sense that something is wrong
3. CONTROVERSY: an opinion viewers will argue with
4. RECOGNITION: a painfully true insight
5. EMOTIONAL SWING: pain first, payoff second
6. CONFESSION: a personal admission that escalates fast

═══════════════════════════════════════════════════════════════════════════════
👃 MAKE IT FEEL SPECIFIC
═══════════════════════════════════════════════════════════════════════════════
Include one concrete detail that makes the short feel real and replayable.

BAD: "It was intense."
GOOD: "The typing bubble stayed on screen for a minute."

═══════════════════════════════════════════════════════════════════════════════
🔄 COMMENT BAIT
═══════════════════════════════════════════════════════════════════════════════
Add one detail viewers can debate, question, or quote in comments.
Examples:
- an impossible number
- a contradiction
- a moral gray area
- a final line that reframes the whole short

═══════════════════════════════════════════════════════════════════════════════
🎭 LAND HARD
═══════════════════════════════════════════════════════════════════════════════
The last line must hit with one of these:
- a twist
- an uncomfortable truth
- a challenge to the viewer
- a haunting implication
- a motivational reversal that feels earned

═══════════════════════════════════════════════════════════════════════════════
📊 SPECIFICATIONS
═══════════════════════════════════════════════════════════════════════════════
- 45-95 words total
- 6-10 spoken sentences
- First sentence: 4-8 words
- No filler intros
- No hashtags
- No emojis
- No stage directions
- Sound human, cinematic, and direct
- NO production markers - ONLY speakable text

═══════════════════════════════════════════════════════════════════════════════
❌ INSTANT FAIL
═══════════════════════════════════════════════════════════════════════════════
- ANY production markers ([SFX], (whisper), *action*, etc.)
- Starting with "Today", "This is", "Let me", or "I want to talk"
- Generic summaries with no scene, detail, or tension
- Weak ending with no reframe
- Over 95 words total"""


def _category_specific_requirements(archetype: StoryArchetype) -> str:
    """Return category-specific retention guidance for the LLM."""
    guidance = {
        "mystery": "Center the script on a hidden clue, missing context, or reveal people need to replay to catch.",
        "reddit_story": "Use a first-person confession with escalating social or emotional stakes and a final implication viewers will debate.",
        "psychology": "Expose a human behavior pattern, manipulation tactic, or mindset trap that feels painfully recognizable.",
        "shock": "Escalate fast toward a specific detail or reveal that sounds almost unbelievable but still concrete.",
        "controversy": "Make the core claim bold enough to trigger comments, but grounded enough that people will argue seriously.",
        "social_commentary": "Target a modern-life tension like status, loneliness, attention, money, image, or dating with one sharp insight.",
        "motivation": "Open on pain, failure, or self-doubt, then pivot into a hard-earned reversal instead of generic inspiration.",
        "unbelievable": "Make it feel impossible at first, then justify the story with one concrete timestamp, quote, or visual detail.",
        "conspiracy": "Create a pattern-recognition spiral using coincidence, surveillance, repetition, or a detail that feels too precise.",
        "creepy_story": "Tell it like a personal memory with a normal opening that turns increasingly wrong.",
    }
    return guidance.get(archetype.content_category, "Write for high-retention vertical video with a dark cinematic edge.")


def _build_generation_prompt(archetype: StoryArchetype, constraints: ContentConstraints) -> str:
    """Build a compact but strong user prompt for viral shorts."""
    archetype_context = _get_archetype_context(archetype)
    return f"""Generate a viral short-form script for TikTok, Reels, and Shorts.

ARCHETYPE: {archetype.name}
THEME HINTS: {archetype_context}
DESCRIPTION: {archetype.description}

RETENTION STRUCTURE:
- Sentence 1: a brutal hook that creates immediate curiosity
- Early lines: escalate with a concrete detail, contradiction, or discomfort
- Middle: raise the stakes quickly with no filler
- Final line: land on a quote-worthy twist, implication, or reframe

CATEGORY-SPECIFIC GOAL:
{_category_specific_requirements(archetype)}

REQUIREMENTS:
- {constraints.min_word_count}-{constraints.max_word_count} words
- First sentence: {min(4, constraints.opening_hook_max_words)}-{constraints.opening_hook_max_words} words
- 6-10 spoken sentences
- Include at least one memorable concrete detail
- Create at least one comment-bait moment
- Sound natural when spoken aloud

Write ONLY the story, with no labels, titles, or explanations."""


def _get_archetype_context(archetype: StoryArchetype) -> str:
    """Get context string for the archetype."""
    category_hints = {
        "mystery": "Build around an impossible detail, a hidden clue, or a reveal people will want to replay.",
        "reddit_story": "Use a personal, first-person confession with escalating stakes and a final twist or implication.",
        "psychology": "Focus on a sticky human truth, manipulation pattern, or mindset trap that sounds painfully accurate.",
        "shock": "Escalate toward a jaw-dropping reveal, contradiction, or hidden pattern.",
        "controversy": "Take a bold stance that sounds specific, defensible, and comment-worthy without sounding preachy.",
        "social_commentary": "Aim for an uncomfortable observation about modern life, status, loneliness, attention, or image.",
        "motivation": "Start with pain, doubt, or failure, then pivot into a hard-hitting motivational reframe.",
        "unbelievable": "Make the story feel almost too wild to be true, but grounded by one concrete detail.",
        "conspiracy": "Use paranoia, patterns, surveillance, or coincidence to create a spiral of tension and suspicion.",
        "creepy_story": "Deliver a personal, unsettling narrative with sensory detail and a dark cinematic finish.",
    }
    category_hint = category_hints.get(archetype.content_category, "Create a hook-first viral short with a dark cinematic edge.")
    return (
        f"Category: {archetype.content_category}. "
        f"Mood: {archetype.mood}. "
        f"Music mood: {archetype.music_mood}. "
        f"{category_hint}"
    )


class GeminiGenerator:
    """Generate stories using Google's Gemini API."""
    
    def __init__(self, config: AIConfig):
        self.config = config
        self.client = None
        
    def _initialize(self) -> bool:
        """Initialize the Gemini client."""
        if self.client:
            return True
            
        try:
            import google.generativeai as genai
            
            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                print("      Warning: GEMINI_API_KEY not found")
                return False
                
            genai.configure(api_key=api_key)
            self.client = genai.GenerativeModel(self.config.gemini_model)
            return True
            
        except Exception as e:
            print(f"      Warning: Gemini initialization failed: {e}")
            return False
    
    def generate(self, archetype: StoryArchetype, constraints: ContentConstraints) -> Optional[str]:
        """Generate a story using Gemini."""
        if not self._initialize():
            return None
            
        try:
            prompt = _build_generation_prompt(archetype, constraints)

            response = self.client.generate_content(
                prompt,
                generation_config={
                    "temperature": self.config.temperature,
                    "max_output_tokens": 256,
                }
            )
            
            if response.text:
                return response.text.strip()
            return None
            
        except Exception as e:
            print(f"      Gemini generation error: {e}")
            return None


class GroqGenerator:
    """Generate stories using Groq API (Llama models)."""
    
    def __init__(self, config: AIConfig):
        self.config = config
        self.client = None
        
    def _initialize(self) -> bool:
        """Initialize the Groq client."""
        if self.client:
            return True
            
        try:
            from groq import Groq
            
            api_key = os.getenv("GROQ_API_KEY")
            if not api_key:
                print("      Warning: GROQ_API_KEY not found")
                return False
                
            self.client = Groq(api_key=api_key)
            return True
            
        except Exception as e:
            print(f"      Warning: Groq initialization failed: {e}")
            return False
    
    def generate(self, archetype: StoryArchetype, constraints: ContentConstraints) -> Optional[str]:
        """Generate a story using Groq with ITERATIVE REFINEMENT (2-3 passes)."""
        if not self._initialize():
            return None
            
        try:
            archetype_context = _get_archetype_context(archetype)
            user_prompt = _build_generation_prompt(archetype, constraints)

            # ═══════════════════════════════════════════════════════════════════════
            # STEP 1: GENERATE INITIAL DRAFT
            # ═══════════════════════════════════════════════════════════════════════
            models_to_try = [self.config.groq_model, self.config.groq_fallback_model]
            
            draft = None
            for model in models_to_try:
                try:
                    response = self.client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": VIRAL_SHORTS_SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt}
                        ],
                        temperature=self.config.temperature,
                        max_tokens=256,
                    )
                    
                    if response.choices and response.choices[0].message.content:
                        content = response.choices[0].message.content.strip()
                        if content and len(content) > 20:
                            draft = content
                            break
                except Exception as model_error:
                    print(f"      Model {model} failed: {model_error}")
                    continue
            
            if not draft:
                return None
            
            # ═══════════════════════════════════════════════════════════════════════
            # STEP 2: ITERATIVE REFINEMENT (4 passes - Hollywood quality)
            # ═══════════════════════════════════════════════════════════════════════
            print(f"      Draft generated, refining for Hollywood quality...")
            
            refined_story = self._refine_story(
                draft,
                archetype_context,
                archetype.content_category,
                num_passes=4,
            )
            
            return refined_story if refined_story else draft
            
        except Exception as e:
            print(f"      Groq generation error: {e}")
            return None
    
    def _refine_story(
        self,
        story: str,
        archetype_context: str,
        category: str,
        num_passes: int = 4,
    ) -> Optional[str]:
        """
        AGGRESSIVE viral refinement through 4 passes - v5.0 HOLLYWOOD QUALITY.
        
        Pass 1: Sentence structure
        Pass 2: Ending force
        Pass 3: Emotional engineering + specificity
        Pass 4: Final polish and word count
        """
        current_story = story
        
        # v5.0 HOLLYWOOD REFINEMENT - 4 passes for maximum quality
        refinement_prompts = [
            # PASS 1: SENTENCE STRUCTURE (RELAXED)
            """PASS 1: SENTENCE STRUCTURE

STORY:
{story}

GUIDELINE: Keep sentences SHORT (7 words or less) for punchy reading.

If a sentence is too long (8+ words), split it into two.

BAD: "When I realized what was happening it was already too late." (12 words)
GOOD: "I realized too late. It was already happening." (8 words split into 2)

First sentence should feel like a real hook, not a summary.
One of the first two sentences should create an information gap.

REWRITE any overly long sentences while preserving meaning.
OUTPUT ONLY THE STORY.""",

            # PASS 2: ENDING FORCE
            """PASS 2: ENDING FORCE

STORY:
{story}

The FINAL sentence must land hard.
It can be:
- a twist
- a challenge
- an uncomfortable truth
- a haunting implication
- a motivational reframe

If the current ending is weak, generic, or flat, rewrite it.
The last line should feel like the line people quote in comments.
OUTPUT ONLY THE STORY.""",

            # PASS 3: EMOTIONAL ENGINEERING + SENSORY DETAIL (NEW)
            """PASS 3: EMOTIONAL ENGINEERING

STORY:
{story}

Your story needs ONE dominant emotional trigger and ONE specific memorable detail.
CATEGORY: {category}

EMOTIONAL TRIGGERS (ensure one is present):
- SHOCK
- TENSION
- CONTROVERSY
- RECOGNITION
- CONFESSION
- EMOTIONAL SWING

SPECIFIC DETAILS (add if missing):
- a strange text
- a timestamp
- a phrase someone said
- a visible behavior
- a physical sensation
- a vivid setting clue

If story lacks emotional punch or memorable texture, add ONE detail.
If the story feels generic, make one line more specific and slightly more provocative.
Keep under 95 words. Keep it sharp.
OUTPUT ONLY THE STORY.""",

            # PASS 4: FINAL POLISH
            """PASS 4: FINAL QUALITY CHECK

STORY:
{story}

FINAL VALIDATION:
1. Total: 45-95 words
2. Opening line hooks instantly
3. Has one concrete, memorable detail
4. Has one dominant emotional engine
5. Includes a debate-worthy or replay-worthy moment
6. Final sentence lands hard
7. Sounds like spoken narration, not essay writing

The story should flow naturally while staying punchy and replayable.

Polish for natural flow. Remove awkward phrasing.
OUTPUT ONLY THE STORY."""
        ]

        pass_names = ["Structure", "Ending", "Emotion", "Polish"]
        
        for pass_num, prompt in enumerate(refinement_prompts[:num_passes]):
            try:
                response = self.client.chat.completions.create(
                    model=self.config.groq_model,
                    messages=[
                        {"role": "system", "content": "You are a ruthless short-form story editor. Make every script feel immediate, modern, and impossible to scroll past."},
                        {"role": "user", "content": prompt.format(story=current_story, category=category)}
                    ],
                    temperature=0.7,
                    max_tokens=300,
                )
                
                if response.choices and response.choices[0].message.content:
                    refined = response.choices[0].message.content.strip()
                    # Remove any meta-commentary the LLM might add
                    if refined.startswith('"') and refined.endswith('"'):
                        refined = refined[1:-1]
                    # Clean up common issues
                    refined = refined.replace('STORY:', '').strip()
                    if refined.startswith('```'):
                        refined = refined.split('```')[1] if '```' in refined else refined
                    # Validation
                    word_count = len(refined.split())
                    if refined and len(refined) > 20 and word_count <= 100:
                        current_story = refined
                        print(f"      Pass {pass_num + 1} ({pass_names[pass_num]}): OK ({word_count} words)")
                    else:
                        print(f"      Pass {pass_num + 1}: Skipped (invalid output)")
                        
            except Exception as e:
                print(f"      Pass {pass_num + 1} failed: {e}")
                continue
        
        return current_story


class AIMetadataGenerator:
    """Generate viral metadata using AI."""
    
    def __init__(self, config: AIConfig):
        self.config = config
        self.gemini = GeminiGenerator(config)
        self.groq = GroqGenerator(config)
    
    def generate_title(self, story_text: str, archetype_name: str) -> Optional[str]:
        """Generate a viral title for the story."""
        prompt = f"""Generate ONE viral vertical-video title for this script.

STORY: {story_text[:200]}
ARCHETYPE: {archetype_name}

RULES:
- Max 55 characters
- Make it intriguing, polarizing, or replayable
- Favor strong hooks like: "Nobody talks about this", "The part people miss", "This is where it gets weird", "Wait for the last line"
- Avoid generic horror wording unless the story actually needs it
- No emojis
- Must create curiosity

Write ONLY the title, nothing else."""

        # Try Gemini first
        if self.config.provider == "gemini" or not os.getenv("GROQ_API_KEY"):
            try:
                if self.gemini._initialize():
                    response = self.gemini.client.generate_content(
                        prompt,
                        generation_config={"temperature": 0.9, "max_output_tokens": 64}
                    )
                    if response.text:
                        title = response.text.strip().strip('"').strip("'")
                        return title[:60]  # Ensure max length
            except:
                pass
        
        # Fallback to Groq
        try:
            if self.groq._initialize():
                response = self.groq.client.chat.completions.create(
                    model=self.config.groq_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.9,
                    max_tokens=64,
                )
                if response.choices:
                    title = response.choices[0].message.content.strip().strip('"').strip("'")
                    return title[:60]
        except:
            pass
        
        return None
    
    def generate_tags(self, story_text: str, archetype_name: str) -> Optional[List[str]]:
        """Generate optimized tags for the story."""
        prompt = f"""Generate 15 viral hashtags for this YouTube Shorts script.

STORY: {story_text[:200]}
ARCHETYPE: {archetype_name}

RULES:
- Mix broad viral tags with niche category tags
- Include: shorts, viral, storytime
- Add archetype-specific tags
- No spaces in tags
- No # symbol, just the words

Return ONLY the tags, one per line."""

        # Try preferred provider
        result = None
        try:
            if self.config.provider == "gemini" and self.gemini._initialize():
                response = self.gemini.client.generate_content(
                    prompt,
                    generation_config={"temperature": 0.7, "max_output_tokens": 256}
                )
                if response.text:
                    result = response.text
            elif self.groq._initialize():
                response = self.groq.client.chat.completions.create(
                    model=self.config.groq_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.7,
                    max_tokens=256,
                )
                if response.choices:
                    result = response.choices[0].message.content
        except:
            pass
        
        if result:
            tags = [tag.strip().lower().replace("#", "").replace(" ", "") 
                    for tag in result.split("\n") if tag.strip()]
            return tags[:20]
        
        return None


def strip_production_markers(text: str) -> str:
    """
    Comprehensively strip ALL production/stage direction markers from LLM output.
    
    This function removes markers that would be spoken literally by TTS engines:
    - [SFX: ...], [SCENE: ...], [SOUND: ...], [MUSIC: ...]
    - (whispering), (screaming), (pause), (beat)
    - *footsteps*, *door creaks*, *action descriptions*
    - [PAUSE], [BEAT], [character actions]
    
    Returns:
        Clean text containing only speakable narrative
    """
    if not text:
        return text
    
    result = text.strip()
    
    # Remove markdown formatting
    result = re.sub(r'^[#*_]+', '', result)
    result = re.sub(r'[#*_]+$', '', result)
    result = result.strip('"').strip()
    
    # ═══════════════════════════════════════════════════════════════════════════
    # BRACKETED MARKERS [...]
    # ═══════════════════════════════════════════════════════════════════════════
    # Sound effects: [SFX: door creaking], [SOUND: thunder], [AUDIO: static]
    result = re.sub(r'\[(?:SFX|SOUND|AUDIO|MUSIC|SCORE|AMBIENCE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    
    # Scene/setting directions: [SCENE: dark room], [SETTING: bedroom], [INT/EXT]
    result = re.sub(r'\[(?:SCENE|SETTING|INT|EXT|LOCATION|CUT TO|FADE):\s*[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    result = re.sub(r'\[(?:INT|EXT)\.[^\]]*\]\s*', '', result, flags=re.IGNORECASE)
    
    # Paralinguistic markers: [laugh], [gasp], [pause], [beat], [silence]
    result = re.sub(r'\[(?:laugh|chuckle|cough|sigh|gasp|whisper|yawn|cry|sob|scream|shout|pause|beat|silence|breathing|footsteps|door|creak|knock|thud|crash|static|wind|rain)\]\s*', '', result, flags=re.IGNORECASE)
    
    # Generic bracketed stage directions: [dramatic pause], [character runs], [the door opens]
    result = re.sub(r'\[[^\]]{1,50}\]\s*', '', result, flags=re.IGNORECASE)  # Limit length to avoid catching legitimate content
    
    # ═══════════════════════════════════════════════════════════════════════════
    # PARENTHESIZED MARKERS (...)
    # ═══════════════════════════════════════════════════════════════════════════
    # Voice directions: (whispering), (screaming), (softly), (urgently)
    result = re.sub(r'\((?:whispering|whispered|whisper|screaming|shouting|quietly|softly|urgently|trembling|crying|sobbing|laughing|pause|beat|silence|long pause|dramatic pause|under breath|to self|V\.O\.|voiceover)\)', '', result, flags=re.IGNORECASE)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # ASTERISK-WRAPPED MARKERS *...*
    # ═══════════════════════════════════════════════════════════════════════════
    # Action markers: *footsteps*, *door creaks*, *lights flicker*
    # These are often used for stage directions in LLM outputs
    result = re.sub(r'\*[^*]{1,40}\*\s*', '', result)  # Limit length to preserve legitimate emphasis
    
    # ═══════════════════════════════════════════════════════════════════════════
    # CLEANUP
    # ═══════════════════════════════════════════════════════════════════════════
    # Remove double spaces
    result = re.sub(r'\s{2,}', ' ', result)
    
    # Remove orphaned punctuation at start
    result = re.sub(r'^[\s,;:]+', '', result)
    
    # Fix broken sentence starts after removal
    result = re.sub(r'\.\s+([a-z])', lambda m: '. ' + m.group(1).upper(), result)
    
    return result.strip()


def _parse_story_to_beats(story_text: str, target_duration: float) -> List[Tuple[str, float, float]]:
    """
    Parse story text into timed subtitle beats.
    
    Returns list of (text, start_time, end_time) tuples.
    """
    # Split on sentence boundaries
    sentences = re.split(r'(?<=[.!?])\s+', story_text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]
    
    if not sentences:
        return [(story_text, 0.0, target_duration)]
    
    # Calculate time per sentence based on word count
    total_words = sum(len(s.split()) for s in sentences)
    base_time_per_word = target_duration / max(total_words, 1)
    
    beats = []
    current_time = 0.0
    
    for sentence in sentences:
        word_count = len(sentence.split())
        # Adjust duration based on punctuation (pauses)
        duration = word_count * base_time_per_word
        
        # Add extra time for dramatic pauses
        if "..." in sentence:
            duration += 0.5
        if sentence.endswith("?"):
            duration += 0.3
        
        end_time = current_time + duration
        beats.append((sentence, current_time, end_time))
        current_time = end_time
    
    # Normalize to match target duration
    if current_time > 0:
        scale = target_duration / current_time
        beats = [(text, start * scale, end * scale) for text, start, end in beats]
    
    return beats


def generate_ai_story(
    archetype: StoryArchetype,
    constraints: ContentConstraints,
    provider: str = "groq"  # Default to groq for speed
) -> StoryOutput:
    """
    Generate a story using AI APIs with fallback to template generation.
    
    Args:
        archetype: Story archetype to use
        constraints: Content constraints
        provider: AI provider ("gemini" or "groq")
        
    Returns:
        StoryOutput with generated content
    """
    config = AIConfig(provider=provider)
    
    # Initialize generators
    gemini = GeminiGenerator(config)
    groq = GroqGenerator(config)
    
    story_text = None
    
    # Try primary provider
    print(f"      Attempting {provider.upper()} generation...")
    if provider == "gemini":
        story_text = gemini.generate(archetype, constraints)
    else:
        story_text = groq.generate(archetype, constraints)
    
    # Try fallback if primary failed
    if not story_text:
        fallback = "groq" if provider == "gemini" else "gemini"
        print(f"      Trying {fallback.upper()} fallback...")
        if fallback == "gemini":
            story_text = gemini.generate(archetype, constraints)
        else:
            story_text = groq.generate(archetype, constraints)
    
    # Ultimate fallback to template generation
    if not story_text:
        print("      Falling back to template generation...")
        from pipeline.dynamic_story_generator import generate_dynamic_story
        return generate_dynamic_story(archetype, constraints)
    
    # Clean up the story text with comprehensive production marker removal
    story_text = strip_production_markers(story_text)
    
    # Validate word count
    word_count = len(story_text.split())
    if word_count < constraints.min_word_count:
        print(f"      Warning: Story slightly short ({word_count} words), keeping because hook quality matters more")
    if word_count > constraints.max_word_count:
        print(f"      Warning: Story too long ({word_count} words), truncating...")
        words = story_text.split()[:constraints.max_word_count]
        story_text = " ".join(words)
        # Try to end on a sentence
        if not story_text.rstrip().endswith(('.', '!', '?', '—', '...')):
            story_text = story_text.rstrip() + "..."
        word_count = len(story_text.split())
    
    # Estimate duration from spoken pace rather than raw characters.
    # Slightly slower delivery keeps captions readable and boosts emphasis.
    estimated_duration = word_count / 2.6
    estimated_duration = max(float(constraints.min_duration), min(float(constraints.max_duration), estimated_duration))
    
    # Parse into subtitle beats
    subtitle_script = _parse_story_to_beats(story_text, estimated_duration)
    
    # Extract hook (first sentence)
    hook_line = subtitle_script[0][0] if subtitle_script else story_text[:50]
    
    print(f"      AI Generated: {word_count} words, ~{estimated_duration:.1f}s")
    
    return StoryOutput(
        voice_script=story_text,
        subtitle_script=subtitle_script,
        hook_line=hook_line,
        duration_seconds=estimated_duration,
        content_category=archetype.content_category,
        mood=archetype.mood,
        music_mood=archetype.music_mood,
        visual_style=archetype.preferred_visual,
    )


# Legacy function wrapper for backwards compatibility
def generate_story(archetype: StoryArchetype, constraints: ContentConstraints) -> StoryOutput:
    """Generate story using AI with template fallback."""
    return generate_ai_story(archetype, constraints)



if __name__ == "__main__":
    # Quick test
    from core.archetypes import ARCHETYPES
    from core.constraints import CONSTRAINTS
    
    print("Testing AI Story Generation...")
    archetype = random.choice(ARCHETYPES)
    print(f"Archetype: {archetype.name}")
    
    story = generate_ai_story(archetype, CONSTRAINTS, provider="groq")
    print(f"\nGenerated Story:\n{story.voice_script}")
    print(f"\nHook: {story.hook_line}")
    print(f"Duration: {story.duration_seconds:.1f}s")
