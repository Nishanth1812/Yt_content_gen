from pathlib import Path

import pytest

from pipeline.clipnova import render


def test_long_unbroken_hook_fits_safe_rect():
    layout = render.layout_hook("A" * 200, 900, 200)
    assert layout.font_path == render.BUNDLED_HOOK_FONT
    assert layout.boxes
    for x1, y1, x2, y2 in layout.boxes:
        assert 0 <= x1 <= x2 <= 900
        assert 0 <= y1 <= y2 <= 200


def test_multilingual_glyphs_use_bundled_font():
    layout = render.layout_hook("Café — naïve", 900, 200)
    assert layout.font_path == render.BUNDLED_HOOK_FONT


def test_unsupported_glyph_fails_explicitly():
    with pytest.raises(render.RenderError, match="unsupported glyph"):
        render.layout_hook("A\U0001f9ff", 900, 200)


def test_full_cover_foreground_does_not_blur_background():
    source = Path(render.__file__).read_text(encoding="utf-8")
    assert "full_cover" in source
    assert "GaussianBlur" not in source[source.index("def _vertical_composite"):source.index("def _make_clip")]
