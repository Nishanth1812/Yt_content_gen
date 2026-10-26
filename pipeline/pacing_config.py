# ═══════════════════════════════════════════════════════════════
# CATEGORY-AWARE PACING PRESETS
# Optimized clip durations and pattern interrupts per story category
# ═══════════════════════════════════════════════════════════════

PACING_PRESETS = {
    # ═══════════════════════════════════════════════════════════════
    # SHOCK - Fast, aggressive cuts for immediate impact
    # ═══════════════════════════════════════════════════════════════
    'shock': {
        'min_clip_duration': 0.3,    # Minimum clip length
        'max_clip_duration': 0.8,    # Maximum clip length
        'first_half_pace': 0.4,      # Faster cuts in first half
        'second_half_pace': 0.9,     # Slightly longer in second half
        'pattern_interrupt_base_times': [1.0, 2.5, 4.0, 6.0],  # Earlier interrupts
        'micro_zoom_interval': 0.6,  # More frequent micro-zooms
        'micro_zoom_amount': 0.05,   # 5% pulse
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.05,
    },

    # ══════════════════════════════════════════════════════════════
    # UNSETTLING MYSTERY - Slower build, longer clips
    # ══════════════════════════════════════════════════════════════
    'mystery': {
        'min_clip_duration': 0.5,
        'max_clip_duration': 1.5,
        'first_half_pace': 0.7,
        'second_half_pace': 1.2,
        'pattern_interrupt_base_times': [2.5, 6.5, 10.0],
        'micro_zoom_interval': 1.2,
        'micro_zoom_amount': 0.02,
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.02,
    },

    # ══════════════════════════════════════════════════════════════
    # REDDIT CONFESSION - Moderate pacing, conversational
    # ══════════════════════════════════════════════════════════════
    'reddit_story': {
        'min_clip_duration': 0.8,
        'max_clip_duration': 2.0,
        'first_half_pace': 1.0,
        'second_half_pace': 1.5,
        'pattern_interrupt_base_times': [3.0, 5.5, 8.0, 10.5],
        'micro_zoom_interval': 1.0,
        'micro_zoom_amount': 0.02,
        'tension_pulse_enabled': False,
    },

    # ══════════════════════════════════════════════════════════════
    # MOTIVATIONAL SWITCH - Inspirational, longer breaths
    # ══════════════════════════════════════════════════════════════
    'motivation': {
        'min_clip_duration': 1.0,
        'max_clip_duration': 3.0,
        'first_half_pace': 1.2,
        'second_half_pace': 1.8,
        'pattern_interrupt_base_times': [4.0, 7.0, 10.0, 13.0],
        'micro_zoom_interval': 1.5,
        'micro_zoom_amount': 0.01,
        'tension_pulse_enabled': False,
    },

    # ══════════════════════════════════════════════════════════════
    # DARK PSYCHOLOGY - Building suspense
    # ══════════════════════════════════════════════════════════════
    'psychology': {
        'min_clip_duration': 0.6,
        'max_clip_duration': 1.8,
        'first_half_pace': 0.8,
        'second_half_pace': 1.3,
        'pattern_interrupt_base_times': [3.0, 7.0, 11.0],
        'micro_zoom_interval': 1.1,
        'micro_zoom_amount': 0.025,
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.025,
    },

    # ══════════════════════════════════════════════════════════════
    # GENERIC STORY LANE - Narrative shorts without a tuned category
    # Conservative: quick first half, breathing room for the payoff.
    # ══════════════════════════════════════════════════════════════
    'story': {
        'min_clip_duration': 0.6,
        'max_clip_duration': 1.6,
        'first_half_pace': 0.8,
        'second_half_pace': 1.2,
        'pattern_interrupt_base_times': [2.5, 6.0],
        'micro_zoom_interval': 1.0,
        'micro_zoom_amount': 0.02,
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.02,
    },

    # ══════════════════════════════════════════════════════════════
    # ANIMATED FRUIT LANE - Absurd comedy beats read fast
    # (content_category emitted by the fruit archetypes)
    # ══════════════════════════════════════════════════════════════
    'fruit_animated': {
        'min_clip_duration': 0.6,
        'max_clip_duration': 1.6,
        'first_half_pace': 0.9,
        'second_half_pace': 1.3,
        'pattern_interrupt_base_times': [2.0, 5.0],
        'micro_zoom_interval': 0.9,
        'micro_zoom_amount': 0.02,
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.02,
    },

    # Default fallback
    'default': {
        'min_clip_duration': 0.5,
        'max_clip_duration': 1.2,
        'first_half_pace': 0.6,
        'second_half_pace': 1.0,
        'pattern_interrupt_base_times': [2.5, 6.5],
        'micro_zoom_interval': 1.2,
        'micro_zoom_amount': 0.02,
        'tension_pulse_enabled': True,
        'tension_pulse_amount': 1.02,
    },
}


def get_pacing_preset(category: str) -> dict:
    """Get a complete, independent pacing preset for a content category."""
    config = dict(PACING_PRESETS['default'])
    config.update(PACING_PRESETS.get(category, {}))
    return config
