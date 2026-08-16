"""
Shared visual effects for the PlotFlicks pipeline.
Contains effects used by both visual_assembler.py and advanced_visual_assembler.py
to avoid code duplication.
"""
import numpy as np


def create_film_grain(size: tuple, intensity: int = 12) -> np.ndarray:
    """Create realistic film grain pattern (not random noise).

    Args:
        size: Tuple of (width, height) for the grain pattern.
        intensity: Intensity of the grain (default: 12).

    Returns:
        NumPy array of int16 representing the grain pattern.
    """
    # Use Gaussian noise for more natural film grain
    noise = np.random.normal(0, intensity, (*size[::-1], 3))
    return noise.astype(np.int16)


def apply_vignette(frame: np.ndarray, strength: float = 0.35) -> np.ndarray:
    """Apply smooth Gaussian vignette with soft edges.

    Args:
        frame: Video frame as numpy array (H, W, 3).
        strength: Vignette strength (0.0 = none, 1.0 = strong).

    Returns:
        Frame with vignette applied as uint8 array.
    """
    rows, cols = frame.shape[:2]
    X = np.arange(0, cols)
    Y = np.arange(0, rows)
    X, Y = np.meshgrid(X, Y)
    center_x, center_y = cols / 2, rows / 2
    # Use Gaussian falloff for smoother vignette
    sigma = max(rows, cols) * 0.5
    mask = np.exp(-((X - center_x)**2 + (Y - center_y)**2) / (2 * sigma**2))
    mask = 1 - (1 - mask) * strength
    mask = np.dstack([mask] * 3)
    result = frame * mask
    return result.astype(np.uint8)


def apply_cinematic_grade(frame: np.ndarray) -> np.ndarray:
    """Apply professional cinematic color grading (teal shadows, orange highlights).

    Args:
        frame: Video frame as numpy array.

    Returns:
        Frame with cinematic color grading applied as uint8 array.
    """
    result = frame.astype(np.float32)

    # Lift blacks slightly (avoid crushed blacks) - add 8 to shadows
    result = np.clip(result + 8, 0, 255)

    # Increase contrast slightly
    mid = 128
    result = np.clip((result - mid) * 1.08 + mid, 0, 255)

    # Teal-orange color grade (subtle)
    # Add teal to shadows (boost blue, reduce red in dark areas)
    luminance = np.mean(result, axis=2, keepdims=True)
    shadow_mask = np.clip(1 - (luminance / 128), 0, 1)
    highlight_mask = np.clip((luminance - 128) / 127, 0, 1)

    # Shadows: add teal (reduce red, boost blue slightly)
    result[:, :, 0] = np.clip(result[:, :, 0] - shadow_mask[:, :, 0] * 6, 0, 255)  # Red
    result[:, :, 2] = np.clip(result[:, :, 2] + shadow_mask[:, :, 0] * 8, 0, 255)  # Blue

    # Highlights: add warmth (boost red slightly)
    result[:, :, 0] = np.clip(result[:, :, 0] + highlight_mask[:, :, 0] * 6, 0, 255)  # Red

    return result.astype(np.uint8)