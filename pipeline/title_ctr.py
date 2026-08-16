"""
Title CTR Scoring and Selection for YouTube Shorts.

Provides data-driven title selection based on proven viral patterns:
- Strong hook word presence
- Optimal word count (4-8 words for Shorts)
- Question format detection
- Number inclusion
- Curiosity gap measurement
- Emotional trigger scoring

Returns: (best_title, title_scores, all_titles)
"""
import re
from typing import List, Tuple, Dict


# Strong hook words that boost CTR (based on YouTube Shorts analytics)
STRONG_HOOK_WORDS = {
    "worst", "nobody", "never", "wrong", "dangerous", "hate", "weird",
    "missing", "fake", "real", "secret", "pattern", "text", "reply",
    "proof", "lied", "trap", "behind", "watch", "wait", "part",
    "shock", "truth", "exposed", "secret", "trick"
}

CURIOUSITY_WORDS = {
    "what", "why", "how", "when", "who", "which",
    "discover", "reveal", "unlock", "decode"
}

EMOTIONAL_TRIGGERS = {
    "fear", "anger", "disgust", "surprise", "joy", "sadness"
}


def score_title(title: str, category: str = "mystery") -> Dict[str, any]:
    """
    Score a YouTube Shorts title based on CTR-prediction factors.
    
    Scoring factors:
    - Word count (ideal: 4-8 words for Shorts)
    - Strong hook word presence
    - Question format (CTR boost)
    - Number inclusion (CTR boost)
    - Curiosity gap
    - Emotional trigger presence
    - Category-specific patterns
    
    Returns dict with scores and recommendations.
    """
    if not title or not title.strip():
        return {
            "score": 0,
            "strong_hook_words": 0,
            "word_count": 0,
            "is_question": False,
            "has_number": False,
            "curiosity_gap": 0,
            "emotional_triggers": 0,
            "category": category,
            "recommendations": ["Title is empty or missing"]
        }
    
    title_clean = title.strip()
    words = re.findall(r"\b[\w'-]+\b", title_clean.lower())
    word_count = len(words)
    
    # Factor 1: Strong hook word presence
    strong_hook_matches = [w for w in words if w in STRONG_HOOK_WORDS]
    strong_hook_score = min(len(strong_hook_matches) * 15, 45)  # Max 45 points
    
    # Factor 2: Question format
    is_question = title_clean.rstrip().endswith("?")
    question_bonus = 20 if is_question else 0
    
    # Factor 3: Number inclusion
    has_number = bool(re.search(r'\d', title_clean))
    number_bonus = 15 if has_number else 0
    
    # Factor 4: Curiosity gap words
    curiosity_matches = [w for w in words if w in CURIOUSITY_WORDS]
    curiosity_score = min(len(curiosity_matches) * 10, 20)
    
    # Factor 5: Emotional triggers
    emotional_matches = [w for w in words if w in EMOTIONAL_TRIGGERS]
    emotional_score = min(len(emotional_matches) * 5, 15)
    
    # Factor 6: Category-specific optimization
    category_bonus = _get_category_bonus(category, words)
    
    # Total score out of 100
    total_score = strong_hook_score + question_bonus + number_bonus + curiosity_score + emotional_score + category_bonus
    total_score = min(total_score, 100)
    
    # Generate recommendations
    recommendations = []
    if word_count < 4:
        recommendations.append("Title too short - aim for 4-8 words for YouTube Shorts")
    elif word_count > 8:
        recommendations.append("Title too long - Shorts perform better with 4-8 words")
    
    if not is_question:
        recommendations.append("Consider adding '?' at end for CTR boost")
    
    if not has_number:
        recommendations.append("Consider adding a number or timestamp")
    
    if not strong_hook_matches:
        recommendations.append("Add a strong hook word (worst, nobody, never, secret, pattern)")
    
    if strong_hook_matches and len(strong_hook_matches) == 1:
        recommendations.append(f"Good: '{strong_hook_matches[0]}' creates curiosity")
    
    if is_question and strong_hook_matches:
        recommendations.append("Excellent: Question + strong hook word = high CTR")
    
    return {
        "score": round(total_score, 1),
        "strong_hook_words": len(strong_hook_matches),
        "word_count": word_count,
        "is_question": is_question,
        "has_number": has_number,
        "curiosity_gap": curiosity_score,
        "emotional_triggers": emotional_score,
        "category": category,
        "recommendations": recommendations
    }


def _get_category_bonus(category: str, words: list[str]) -> int:
    """Get category-specific bonus points."""
    bonuses = {
        "mystery": 10 if any(w in STRONG_HOOK_WORDS for w in words) else 0,
        "shock": 15 if any(w in {"worst", "never", "wrong", "shock"} for w in words) else 0,
        "controversy": 10 if any(w in {"hate", "unpopular", "nobody"} for w in words) else 0,
        "motivation": 5 if any(w in {"win", "success", "achieve"} for w in words) else 0,
        "default": 0,
    }
    return bonuses.get(category, bonuses["default"])


def select_best_title(titles: list[str], category: str = "mystery") -> Tuple[str, dict]:
    """
    Select the best title from a list based on CTR scoring.
    
    Args:
        titles: List of title candidates
        category: Story category for optimization
        
    Returns:
        (best_title, full_score_dict_for_best_title)
    """
    if not titles:
        return "Watch this twice", score_title("Watch this twice", category)
    
    if len(titles) == 1:
        return titles[0], score_title(titles[0], category)
    
    # Score all titles
    scores: list[tuple[str, dict]] = []
    for title in titles:
        score_data = score_title(title, category)
        scores.append((title, score_data))
    
    # Sort by score (descending)
    scores.sort(key=lambda x: x[1]["score"], reverse=True)
    
    best_title = scores[0][0]
    best_score_data = scores[0][1]  # Full dict
    
    return best_title, best_score_data


def generate_ctr_optimized_titles(
    hook_line: str,
    category: str,
    existing_titles: list[str] = None
) -> dict[str, any]:
    """
    Generate CTR-optimized title candidates from a hook line.
    
    Creates multiple title variations and scores them.
    
    Returns dict with:
    - best_title: The highest-scoring title
    - all_titles: List of (title, score) tuples
    - score_distribution: Score breakdown
    - recommendations: Optimization tips
    """
    # Build title candidates from hook line
    candidates = []
    
    # Original hook line
    if hook_line:
        candidates.append(hook_line.rstrip(".!?"))
    
    # Question format
    if hook_line:
        candidates.append(hook_line.rstrip(".!?") + "?" if not hook_line.rstrip(".!?").endswith("?") else hook_line.rstrip(".?"))
    
    # Number-prefix format
    if hook_line:
        numbers = re.findall(r'\d+', hook_line)
        if numbers:
            candidates.append(f"At {numbers[0]}: {hook_line}")
    
    # Curiosity-gap format
    if hook_line:
        candidates.append(f"The part you missed: {hook_line}")
        candidates.append(f"Wait for the reveal: {hook_line}")
    
    # Category-specific patterns
    category_patterns = {
        "mystery": ["The clue changes everything", "Wait for the last 5 seconds"],
        "shock": ["This should not be possible", "Wait for the reveal"],
        "controversy": ["People hate hearing this", "This opinion costs followers"],
        "motivation": ["This is where people quit", "The hard part comes first"],
    }
    
    patterns = category_patterns.get(category, ["Watch this twice"])
    for pattern in patterns:
        if hook_line:
            candidates.append(f"{pattern} - {hook_line}")
        else:
            candidates.append(pattern)
    
    # Deduplicate while preserving order
    seen = set()
    unique_candidates = []
    for c in candidates:
        key = c.lower().strip()
        if key not in seen and len(key) > 3:
            seen.add(key)
            unique_candidates.append(c)
    
    # Select best
    if unique_candidates:
        best_title, score_data = select_best_title(unique_candidates, category)
    else:
        best_title = "Watch this twice"
        score_data = score_title(best_title, category)
    
    # Build response
    all_titled = [(t, score_title(t, category)["score"]) for t in unique_candidates[:5]]
    all_titled.sort(key=lambda x: x[1], reverse=True)
    
    return {
        "best_title": best_title,
        "all_titles": all_titled,
        "score_distribution": score_data,
        "recommendations": score_data.get("recommendations", []),
        "category": category
    }


# Convenience function
def get_ctr_score(title: str, category: str = "mystery") -> int:
    """Quick CTR score extraction."""
    return score_title(title, category)["score"]