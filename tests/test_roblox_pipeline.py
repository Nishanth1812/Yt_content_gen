"""Script-in, Roblox-animated pipeline wiring."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from pipeline.roblox.scene import render_scene
from pipeline.roblox.script import load_script, story_from_script
from pipeline.sideplot import main

SCRIPT = """In this town, your crush hears every secret.
Your crush is standing right behind you.
Two friends already know what you said.
The whole lunch table goes quiet at once.
You try to laugh it off and fail.
Then your crush asks you to say it again.
The hallway goes silent while you freeze.
You finally tell the truth and wait.
Your best friend whispers that the whole school already heard
Now every secret you keep is already
"""


def test_script_becomes_a_lintable_roblox_story(tmp_path):
    story = story_from_script(SCRIPT, slug="secret", topic="secrets")
    assert story["lines"][0][0] == "hook"
    assert story["lines"][-1][0] == "loop"
    assert story["lines"][0][1].startswith("In this town,")
    assert 75 <= sum(len(line[1].split()) for line in story["lines"]) <= 90
    scene = render_scene(story)
    for line_id, *_ in story["lines"]:
        assert f"shot({json.dumps(line_id)}" in scene or f"shot('{line_id}'" in scene
    assert "shot('loop', (c) => opening(c));" in scene
    assert "opening(" in scene
    work = tmp_path / "work"
    work.mkdir()
    (work / "stories.json").write_text(json.dumps({"secret": story}), encoding="utf-8")
    (work / "secret.js").write_text(scene, encoding="utf-8")
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "roblox" / "videos"))
    import make
    make.HERE = work
    make.lint("secret")


def test_json_story_file_keeps_its_own_lines(tmp_path):
    story = story_from_script(SCRIPT, slug="secret")
    path = tmp_path / "secret.json"
    path.write_text(json.dumps(story), encoding="utf-8")
    slug, loaded = load_script(path)
    assert slug == "secret"
    assert loaded["lines"] == story["lines"]


def test_sideplot_script_cli_uses_the_roblox_builder(tmp_path):
    script = tmp_path / "secret.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    with patch("pipeline.roblox.build.build_from_script", return_value=tmp_path / "Video_1") as build:
        code = main(["--script", str(script), "--dry-run", "--topic", "secrets"])
    assert code == 0
    build.assert_called_once()
    assert build.call_args.args[0] == script
    assert build.call_args.kwargs["dry_run"] is True
    assert build.call_args.kwargs["topic"] == "secrets"
