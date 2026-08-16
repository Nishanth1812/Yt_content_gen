# ═══════════════════════════════════════════════════════════════
# ARCHETYPE-SPECIFIC HOOK CONFIGURATIONS
# ═══════════════════════════════════════════════════════════════

HOOK_CONFIGS = {
    # ═══════════════════════════════════════════════════════════════
    # SHOCKING REVEAL - Punchy, fast hook for immediate impact
    # ═══════════════════════════════════════════════════════════════
    'Shocking Reveal': {
        'hook_duration': 0.3,
        'hook_zoom_start': 1.35,
        'hook_zoom_end': 1.01,
        'hook_brightness_flash': 1.40,
        'hook_flash_duration': 0.08,
        'hook_shake_enabled': True,
        'hook_shake_duration': 0.25,
        'hook_shake_intensity': 10,
    },

    # ══════════════════════════════════════════════════════════════
    # UNSETTLING MYSTERY - Extended curiosity hook
    # ══════════════════════════════════════════════════════════════
    'Unsettling Mystery': {
        'hook_duration': 0.8,
        'hook_zoom_start': 1.25,
        'hook_zoom_end': 1.02,
        'hook_brightness_flash': 1.35,
        'hook_flash_duration': 0.12,
        'hook_shake_enabled': True,
        'hook_shake_duration': 0.35,
        'hook_shake_intensity': 12,
    },

    # ══════════════════════════════════════════════════════════════
    # REDDIT CONFESSION - Confessional pace
    # ══════════════════════════════════════════════════════════════
    'Reddit Confession': {
        'hook_duration': 0.6,
        'hook_zoom_start': 1.28,
        'hook_zoom_end': 1.02,
        'hook_brightness_flash': 1.30,
        'hook_flash_duration': 0.10,
        'hook_shake_enabled': False,
        'hook_shake_duration': 0.0,
        'hook_shake_intensity': 0,
    },

    # ══════════════════════════════════════════════════════════════
    # MOTIVATIONAL SWITCH - Quick inspiration
    # ══════════════════════════════════════════════════════════════
    'Motivational Switch': {
        'hook_duration': 0.4,
        'hook_zoom_start': 1.15,
        'hook_zoom_end': 1.02,
        'hook_brightness_flash': 1.25,
        'hook_flash_duration': 0.08,
        'hook_shake_enabled': False,
        'hook_shake_duration': 0.0,
        'hook_shake_intensity': 0,
    },

    # ══════════════════════════════════════════════════════════════
    # DARK PSYCHOLOGY - Measured, suspenseful
    # ═══════════════════════════════════════════════════════════════
    'Dark Psychology': {
        'hook_duration': 0.7,
        'hook_zoom_start': 1.22,
        'hook_zoom_end': 1.03,
        'hook_brightness_flash': 1.32,
        'hook_flash_duration': 0.10,
        'hook_shake_enabled': True,
        'hook_shake_duration': 0.30,
        'hook_shake_intensity': 8,
    },

    # Default fallback
    'default': {
        'hook_duration': 0.5,
        'hook_zoom_start': 1.25,
        'hook_zoom_end': 1.02,
        'hook_brightness_flash': 1.35,
        'hook_flash_duration': 0.12,
        'hook_shake_enabled': True,
        'hook_shake_duration': 0.35,
        'hook_shake_intensity': 12,
    },
}


def get_hook_config(archetype_name: str) -> dict:
    """Get hook configuration for a given archetype."""
    return HOOK_CONFIGS.get(archetype_name, HOOK_CONFIGS['default'])