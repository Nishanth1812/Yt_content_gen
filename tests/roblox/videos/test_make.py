import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "roblox" / "videos"))
import make  # noqa: E402

from backend.sideplot_youtube_schedule import parse_metadata_txt  # noqa: E402

META = {"title": "A Title 😳", "hook": "One lie.", "question": "Who?",
        "hashtags": "#roblox #crush", "alt": "A boy lies."}


@pytest.fixture
def story(tmp_path, monkeypatch):
    monkeypatch.setattr(make, "HERE", tmp_path)
    (tmp_path / "stories.json").write_text(
        json.dumps({"s": {"meta": META, "lines": [["a", "I lied at lunch.", 0, []]]}}), encoding="utf-8")
    return tmp_path


def rendered(story):
    d = story / "out" / "s"
    d.mkdir(parents=True)
    (d / "s.mp4").write_bytes(b"video")
    (d / "cover.jpg").write_bytes(b"cover")


def test_metadata_is_readable_by_the_scheduler():
    parsed = parse_metadata_txt(make.metadata(META))
    assert parsed["title"] == META["title"]
    assert "Subscribe for more" in parsed["description"]
    assert "Fiction" not in parsed["description"]
    assert parsed["tags"] == "roblox, crush"


def test_instagram_caption_stays_short():
    text = make.metadata({**META, "hashtags": "#a #b #c #d #e #f"})
    instagram = text.split("INSTAGRAM REELS")[1]
    assert "One lie.\nWho? 👇\nFollow for more 🍿\n" in instagram and "Fiction" not in instagram
    assert "HASHTAGS\n========\n#a #b #c #d #e\n" in instagram and "#f" not in instagram
    assert "#roblox\n" in make.metadata({**META, "hashtags": "#roblox"})


def test_export_takes_the_next_number_and_keeps_older_videos(story, tmp_path):
    rendered(story)
    root = tmp_path / "Sideplot"
    (root / "Video_7").mkdir(parents=True)
    (root / "Banner and logo").mkdir()
    make.export("s", root)
    make.export("s", root)
    assert sorted(p.name for p in (root / "Video_8").iterdir()) == ["cover.jpg", "master.mp4", "metadata.txt"]
    assert (root / "Video_9").is_dir() and not any((root / "Video_7").iterdir())


def test_export_refuses_an_unrendered_video(story, tmp_path):
    with pytest.raises(AssertionError):
        make.export("s", tmp_path)


@pytest.mark.parametrize("word, ok", [("lied", True), ("lunch", True), ("dinner", False)])
def test_shots_may_only_wait_for_words_in_their_line(story, word, ok):
    (story / "s.js").write_text(f"shot('a', t => since('{word}'));\n", encoding="utf-8")
    if ok:
        make.check_words("s")
    else:
        with pytest.raises(AssertionError):
            make.check_words("s")


def write_story(story, hook="I lied at lunch.", filler=104, last="It was true when", **meta):
    titles = ["T1", "T2", "T3", "T4", "T5"]
    meta = {**META, "title": "T1", "titles": titles, "hook_type": "story", "trigger": "surprise", "payoff": "c",
            "stakes": "a", "head_fake": "b", "send_to": "a friend", **meta}
    lines = [["a", hook, 0, []], ["b", "word " * filler, 0, []], ["c", last, 0, []]]
    (story / "stories.json").write_text(json.dumps({"s": {"meta": meta, "lines": lines}}), encoding="utf-8")


@pytest.mark.parametrize("filler, short", [(97, False), (117, False), (67, True), (82, True)])
def test_lint_accepts_a_story_at_both_length_limits(story, filler, short):
    write_story(story, filler=filler, short=short)
    make.lint("s")


@pytest.mark.parametrize("change, why", [
    ({"hook": "one two three four five six seven eight nine"}, "hook is 9 words"),
    ({"filler": 96}, "104 words"),
    ({"filler": 118}, "126 words"),
    ({"filler": 66, "short": True}, "74 words"),
    ({"filler": 83, "short": True}, "91 words"),
    ({"last": "It was true."}, "mid-sentence"),
    ({"last": "Was it true? "}, "mid-sentence"),
    ({"send_to": " "}, "send_to"),
    ({"hook_type": "other"}, "hook_type"),
    ({"trigger": None}, "trigger"),
    ({"payoff": "a"}, "payoff"),
    ({"stakes": "c"}, "stakes must"),
    ({"stakes": None}, "stakes must"),
    ({"head_fake": "a"}, "head_fake"),
    ({"head_fake": "missing"}, "head_fake"),
    ({"titles": ["T1", "T1", "T2", "T3", "T4"]}, "titles"),
    ({"title": "Unlisted"}, "titles"),
    ({"question": "Tell me."}, "question"),
    ({"hashtags": "#roblox #FYP"}, "reach tags"),
])
def test_lint_names_the_broken_rule(story, change, why):
    write_story(story, **change)
    with pytest.raises(AssertionError, match=why):
        make.lint("s")


@pytest.mark.parametrize("seconds, ok", [(2.0, True), (3.2, False)])
def test_voice_refuses_a_hook_that_takes_too_long_to_say(story, monkeypatch, seconds, ok):
    async def speak(text, mp3):
        return [(0.0, seconds, "word")]

    write_story(story)
    monkeypatch.setattr(make, "speak", speak)
    monkeypatch.setattr(make.subprocess, "run", lambda *a, **k: None)
    if ok:
        asyncio.run(make.voice("s"))
        assert (story / "out" / "s" / "timing.json").exists()
    else:
        with pytest.raises(AssertionError, match="hook takes"):
            asyncio.run(make.voice("s"))


def test_music_fades_out_unless_the_video_loops():
    faded, looping = make.music(make.SR * 2), make.music(make.SR * 2, fade=False)
    assert faded[-1] == pytest.approx(0, abs=1e-4)
    assert abs(looping[-make.SR // 2:]).max() > abs(faded[-make.SR // 2:]).max()
    assert (looping[:make.SR] == faded[:make.SR]).all()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not on PATH")
@pytest.mark.parametrize("level", [-30, -6])
def test_loudness_filter_reaches_minus_14_lufs(tmp_path, level):
    src, out = tmp_path / "in.wav", tmp_path / "out.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=1000:d=4",
                    "-af", f"volume={level}dB", str(src)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-af", make.loudness_filter(src), str(out)], check=True)
    assert abs(make.integrated_lufs(out) + 14) <= 0.5


def test_qa_run_times_every_word_and_copies_the_master(story, tmp_path, monkeypatch):
    from pipeline.qa import frame_checks
    monkeypatch.setattr(frame_checks, "caption_boxes", lambda *a: [{"box": (100, 1100, 900, 1230)}, {"box": None}])
    folder = tmp_path / "Video_1"
    folder.mkdir()
    (folder / "master.mp4").write_bytes(b"video")
    d = story / "out" / "s"
    d.mkdir(parents=True)
    (d / "timing.json").write_text(json.dumps([
        {"id": "a", "start": 0, "dur": 3, "words": [[0, "I"], [0.2, "lied."]]},
        {"id": "b", "start": 3, "dur": 2, "words": [[0.1, "Twice."]]}]), encoding="utf-8")
    make.qa_run("s", folder)
    context = json.loads((d / "run" / "qa_context.json").read_text(encoding="utf-8"))
    assert [(c["start"], c["end"]) for c in context["captions"]] == [(0, 0.2), (0.2, 1.2), (3.1, 4.1)]
    assert context["hook_audio_end"] == 3 and context["target_duration"] == 5
    assert (d / "run" / "master.mp4").read_bytes() == b"video"


def test_qa_run_needs_an_exported_master(story, tmp_path):
    with pytest.raises(FileNotFoundError):
        make.qa_run("s", tmp_path)
