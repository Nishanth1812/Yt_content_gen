"""Tests for the animated-fruit procedural renderer (src/pipeline/surreal_visuals.py).

Covers three regressions seen in real render output:
1. Every archetype must draw its own, correctly-coloured fruit.
2. The scene must visibly change over time (background, position, expression).
3. Captions must always fit inside the 1080x1920 safe area.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from pipeline import surreal_visuals as sv
from pipeline.story_generator import StoryBlueprint, StoryOutput


# Archetype -> (fruit, setting) contract from src/core/archetypes.py.
ARCHETYPE_FRUIT = {
    "Banana HR": "banana",
    "Orange DMV": "orange",
    "Apple Gym": "apple",
    "Grapes Union": "grape",
    "Lemon Weather": "lemon",
    "Pineapple Bouncer": "pineapple",
}
ARCHETYPE_SETTING = {
    "Banana HR": "office",
    "Orange DMV": "dmv",
    "Apple Gym": "gym",
    "Grapes Union": "union",
    "Lemon Weather": "weather",
    "Pineapple Bouncer": "club",
}


def _is_red(color) -> bool:
    return color[0] > 170 and color[1] < 110 and color[2] < 110


def _is_yellow(color) -> bool:
    return color[0] > 190 and color[1] > 170 and color[2] < 150


def _is_orange(color) -> bool:
    return color[0] > 200 and 90 < color[1] < 190 and color[2] < 100


def _is_purple(color) -> bool:
    return color[2] > 150 and 90 < color[0] < 200 and color[1] < 120


COLOUR_CHECKS = {
    "banana": _is_yellow,
    "orange": _is_orange,
    "apple": _is_red,
    "grape": _is_purple,
    "lemon": _is_yellow,
    "pineapple": _is_yellow,
}


def _story(archetype_name: str, *, duration: float = 6.0, subtitles=None) -> StoryOutput:
    blueprint = StoryBlueprint(
        declare="There is a fruit on the treadmill.",
        assess="Rule one: no questions before coffee.",
        isolate="The clerk nodded like this happens daily.",
        process="The paperwork grew legs and walked off.",
        build="Then came the promotion nobody expected.",
        reveal="Best decision ever. What would you do?",
        archetype_name=archetype_name,
        content_category="fruit_animated",
    )
    subs = subtitles or [
        ("banana: anyway. shade. expected", 0.0, 2.0),
        ("Then came the promotion nobody expected.", 2.0, duration),
    ]
    return StoryOutput(
        voice_script=f"{archetype_name} story about fruit",
        subtitle_script=subs,
        hook_line="There is a fruit on the treadmill.",
        duration_seconds=duration,
        content_category="fruit_animated",
        visual_mode="animated_fruit",
        blueprint=blueprint,
    )


# --------------------------------------------------------------------------
# Fruit identity and colour
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name,fruit", sorted(ARCHETYPE_FRUIT.items()))
def test_each_archetype_resolves_to_its_own_fruit_and_setting(name, fruit):
    story = _story(name)

    resolved_fruit, resolved_setting = sv._archetype_identity(story, [])

    assert resolved_fruit == fruit, f"{name} drew a {resolved_fruit}"
    assert resolved_setting == ARCHETYPE_SETTING[name]


@pytest.mark.parametrize("name,fruit", sorted(ARCHETYPE_FRUIT.items()))
def test_each_archetype_fruit_body_colour_matches(name, fruit):
    story = _story(name)
    resolved_fruit, _setting = sv._archetype_identity(story, [])

    body = sv._fruit_colors(resolved_fruit)[0]

    assert COLOUR_CHECKS[fruit](body), f"{name} body colour {body} is wrong"


def _silhouette(fruit: str) -> np.ndarray:
    image = Image.new("RGBA", (320, 320), (0, 0, 0, 255))
    draw = ImageDraw.Draw(image, "RGBA")
    sv._draw_fruit(draw, fruit, 160, 160, 1.0, 1.0, 1.0, sv._fruit_colors(fruit), "smile", 0.0)
    pixels = np.asarray(image.convert("RGB")).astype(int)
    return pixels.sum(axis=2) > 45


def test_archetype_characters_are_distinct_in_colour_or_shape():
    fruits = list(dict.fromkeys(ARCHETYPE_FRUIT.values()))
    bodies = {fruit: sv._fruit_colors(fruit)[0] for fruit in fruits}
    masks = {fruit: _silhouette(fruit) for fruit in fruits}

    assert len(set(bodies.values())) == len(fruits)

    for index, first in enumerate(fruits):
        for second in fruits[index + 1 :]:
            colour_distance = sum((a - b) ** 2 for a, b in zip(bodies[first], bodies[second])) ** 0.5
            intersection = int((masks[first] & masks[second]).sum())
            union = int((masks[first] | masks[second]).sum())
            shape_iou = intersection / union if union else 1.0
            assert colour_distance > 45 or shape_iou < 0.65, (
                f"{first} and {second} look too similar "
                f"(colour distance {colour_distance:.1f}, shape IoU {shape_iou:.2f})"
            )


@pytest.mark.parametrize("name,fruit", sorted(ARCHETYPE_FRUIT.items()))
def test_drawn_fruit_uses_the_archetype_body_colour(name, fruit):
    colors = sv._fruit_colors(fruit)
    image = Image.new("RGBA", (320, 320), (0, 0, 0, 255))
    draw = ImageDraw.Draw(image, "RGBA")

    sv._draw_fruit(draw, fruit, 160, 160, 1.0, 1.0, 1.0, colors, "smile", 0.0)

    pixels = np.asarray(image.convert("RGB")).astype(int)
    body = np.array(colors[0])
    matches = int((np.abs(pixels - body).sum(axis=2) < 45).sum())

    assert matches > 400, f"{name} did not draw a solid {fruit}-coloured body"


# --------------------------------------------------------------------------
# Motion and per-beat variation
# --------------------------------------------------------------------------


def test_scene_changes_between_frames_and_beats():
    story = _story("Apple Gym", duration=8.0)

    early = sv.render_surreal_frame(story, 0.3, size=(540, 960)).astype(int)
    mid = sv.render_surreal_frame(story, 3.5, size=(540, 960)).astype(int)
    late = sv.render_surreal_frame(story, 7.5, size=(540, 960)).astype(int)

    assert np.abs(early - mid).mean() > 3.0
    assert np.abs(mid - late).mean() > 3.0
    assert np.abs(early - late).mean() > 3.0


def test_background_colour_changes_between_beats():
    story = _story("Lemon Weather", duration=8.0)

    first = sv.render_surreal_frame(story, 0.5, size=(540, 960))
    fourth = sv.render_surreal_frame(story, 6.5, size=(540, 960))

    # Top strip is mostly background; it must shift over the story.
    top_first = first[:60, :, :].mean(axis=(0, 1))
    top_fourth = fourth[:60, :, :].mean(axis=(0, 1))
    top_delta = float(np.abs(top_first - top_fourth).mean())

    # Lower half contains the setting props, which also change.
    bottom_first = first[700:, :, :].mean(axis=(0, 1))
    bottom_fourth = fourth[700:, :, :].mean(axis=(0, 1))
    bottom_delta = float(np.abs(bottom_first - bottom_fourth).mean())

    assert max(top_delta, bottom_delta) > 2.5


# --------------------------------------------------------------------------
# Caption fit
# --------------------------------------------------------------------------


LONG_CAPTIONS = [
    "banana: anyway. shade. expected",
    "The clerk nodded like this happens daily.",
    "Then came the promotion nobody expected.",
    "Tomorrow brings a 90 percent chance of juice with a side of paperwork",
    "When you realize the meeting could have been a single email but it was a whole agenda with slides and snacks and a follow up",
]


@pytest.mark.parametrize("size", [(1080, 1920), (720, 1280), (540, 960)])
@pytest.mark.parametrize("text", LONG_CAPTIONS)
def test_caption_bbox_always_stays_inside_the_frame(text, size):
    width, height = size
    layout = sv.layout_caption(text, size)
    left, top, right, bottom = layout.bbox

    assert left >= sv.CAPTION_SIDE_MARGIN_MIN
    assert right <= width - sv.CAPTION_SIDE_MARGIN_MIN
    assert top >= 0
    assert bottom <= height - sv.CAPTION_BOTTOM_UI_ZONE
    assert len(layout.lines) <= sv.CAPTION_MAX_LINES


@pytest.mark.parametrize("text", LONG_CAPTIONS)
def test_caption_wraps_to_at_most_three_lines(text):
    layout = sv.layout_caption(text, (1080, 1920))

    assert 1 <= len(layout.lines) <= sv.CAPTION_MAX_LINES


def test_caption_auto_shrinks_longer_text():
    short = sv.layout_caption("Best decision ever.", (1080, 1920))
    long = sv.layout_caption(LONG_CAPTIONS[-1], (1080, 1920))

    assert long.font_size < short.font_size or len(long.lines) > len(short.lines)
    assert len(long.lines) <= sv.CAPTION_MAX_LINES


@pytest.mark.parametrize("text", LONG_CAPTIONS)
def test_drawn_caption_pixels_stay_inside_the_safe_area(text):
    width, height = (1080, 1920)
    background = (20, 20, 30)
    image = Image.new("RGB", (width, height), background)

    layout = sv.draw_caption(image, text)

    pixels = np.asarray(image.convert("RGB")).astype(int)
    changed = np.abs(pixels - np.array(background)).sum(axis=2) > 30
    ys, xs = np.nonzero(changed)

    assert xs.size > 0, "caption drew nothing"
    assert xs.min() >= sv.CAPTION_SIDE_MARGIN_MIN - 6
    assert xs.max() <= width - sv.CAPTION_SIDE_MARGIN_MIN + 6
    assert ys.max() <= height - sv.CAPTION_BOTTOM_UI_ZONE + 6
    assert ys.min() >= 0
    assert layout.bbox[0] >= sv.CAPTION_SIDE_MARGIN_MIN
    assert layout.bbox[2] <= width - sv.CAPTION_SIDE_MARGIN_MIN
    assert layout.bbox[3] <= height - sv.CAPTION_BOTTOM_UI_ZONE


def test_rendered_frame_caption_is_inside_the_frame():
    story = _story("Banana HR", duration=6.0)
    frame = sv.render_surreal_frame(story, 1.0, size=(1080, 1920))

    # The caption text is near-white; the background is a dark gradient.
    bright = (frame > 225).all(axis=2)
    ys, xs = np.nonzero(bright)

    assert xs.size > 0
    assert xs.min() >= sv.CAPTION_SIDE_MARGIN_MIN - 6
    assert xs.max() <= 1080 - sv.CAPTION_SIDE_MARGIN_MIN + 6
    assert ys.max() <= 1920 - sv.CAPTION_BOTTOM_UI_ZONE + 6
