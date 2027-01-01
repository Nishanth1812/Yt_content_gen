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
    assert make.INSTAGRAM_LINE in parsed["description"]                     # Instagram is promoted on YouTube
    assert make.INSTAGRAM_LINE not in make.metadata(META).split("INSTAGRAM REELS")[1]
    assert "Fiction" not in parsed["description"]
    assert parsed["tags"] == make.YOUTUBE_TAGS


def test_instagram_caption_stays_short():
    text = make.metadata(META)
    instagram = text.split("INSTAGRAM REELS")[1]
    assert "One lie.\nWho? 👇\nFollow for more 🍿\n" in instagram and "Fiction" not in instagram
    assert f"\n\n{make.INSTAGRAM_KEYWORDS}\nHASHTAGS\n========\n{make.INSTAGRAM_TAGS}\n" in instagram
    assert len(make.INSTAGRAM_TAGS.split()) == 5
    assert "#fyp" not in text.split("INSTAGRAM REELS")[0]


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


def write_story(story, hook="In this town, lied.", filler=104, last="It was true when", **meta):
    titles = ["My LIE 😳", "T2", "T3", "T4", "T5"]
    meta = {**META, "title": titles[0], "titles": titles, "hook_type": "story", "trigger": "surprise", "payoff": "c",
            "stakes": "a", "head_fake": "b", "send_to": "a friend", **meta}
    lines = [["a", hook, 0, []], ["b", "word " * filler, 0, []], ["c", last, 0, []]]
    (story / "stories.json").write_text(json.dumps({"s": {"meta": meta, "lines": lines}}), encoding="utf-8")


@pytest.mark.parametrize("filler, short", [(97, False), (117, False), (67, True), (82, True)])
def test_lint_accepts_a_story_at_both_length_limits(story, filler, short):
    write_story(story, filler=filler, short=short)
    make.lint("s")


@pytest.mark.parametrize("filler", [42, 62])
def test_lint_accepts_a_remake_at_both_length_limits(story, filler):
    write_story(story, filler=filler, short=True, remake=True)
    make.lint("s")


@pytest.mark.parametrize("change, why", [
    ({"hook": "one two three four five six seven eight nine"}, "hook is 9 words"),
    ({"filler": 96}, "104 words"),
    ({"filler": 118}, "126 words"),
    ({"filler": 66, "short": True}, "74 words"),
    ({"filler": 83, "short": True}, "91 words"),
    ({"filler": 41, "remake": True}, "49 words"),
    ({"filler": 63, "remake": True}, "71 words"),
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


def write_voiced(story, lines, slug="s"):
    (story / "engine.js").write_text("// engine\n", encoding="utf-8")
    (story / f"{slug}.js").write_text("shot('a', c => 0);\n", encoding="utf-8")
    d = story / "out" / slug
    d.mkdir(parents=True, exist_ok=True)
    payload = {"fingerprint": make.timing_fingerprint(slug), "voice": make.VOICE, "rate": make.RATE, "lines": lines}
    (d / "timing.json").write_text(json.dumps(payload), encoding="utf-8")
    return d


def test_caption_timeline_pairs_words_and_holds_the_last_caption():
    timing = [
        {"id": "a", "start": 0, "dur": 3, "words": [[0, "I", 0.15], [0.2, "lied.", 0.8], [1.0, "at", 1.2], [1.3, "lunch.", 1.8]]},
        {"id": "b", "start": 3, "dur": 2, "words": [[0.1, "Twice.", 0.6]]},
    ]
    captions = make.caption_timeline(timing)
    assert [(c["text"], c["start"], c["end"]) for c in captions] == [
        ("I lied", 0, 1.0), ("at lunch", 1.0, 3), ("Twice", 3.1, 5)]
    assert captions[0]["start"] == 0 and captions[-1]["end"] == 5


def test_qa_run_times_every_word_and_copies_the_master(story, tmp_path, monkeypatch):
    from pipeline.qa import frame_checks
    seen = {}

    def boxes(*a, **k):
        seen["band"] = k.get("caption_band")
        return [{"box": (100, 1100, 900, 1230)}, {"box": None}]

    monkeypatch.setattr(frame_checks, "caption_boxes", boxes)
    folder = tmp_path / "Video_1"
    folder.mkdir()
    (folder / "master.mp4").write_bytes(b"video")
    (story / "stories.json").write_text(json.dumps({"s": {"meta": META, "lines": [
        ["a", "I lied.", 0, []], ["b", "Twice.", 0, []]]}}), encoding="utf-8")
    d = write_voiced(story, [
        {"id": "a", "start": 0, "dur": 3, "words": [[0, "I", 0.15], [0.2, "lied.", 0.8]]},
        {"id": "b", "start": 3, "dur": 2, "words": [[0.1, "Twice.", 0.6]]}])
    make.qa_run("s", folder)
    context = json.loads((d / "run" / "qa_context.json").read_text(encoding="utf-8"))
    extra = json.loads((d / "run" / "qa_extra.json").read_text(encoding="utf-8"))
    assert [(c["text"], c["start"], c["end"]) for c in context["captions"]] == [
        ("I lied", 0, 3), ("Twice", 3.1, 5)]
    assert context["hook_audio_end"] == 0.8 and context["target_duration"] == 5
    assert context["alignment"]["script_ratio"] == 1
    assert context["alignment"]["words"][0] == {"word": "I", "text": "I", "start": 0, "end": 0.15}
    assert extra["alignment"]["aligned"] is True
    assert seen["band"] == make.SPOKEN_CAPTION_BAND
    assert context["caption_style"]["caption_band"] == list(make.SPOKEN_CAPTION_BAND)
    assert (d / "run" / "master.mp4").read_bytes() == b"video"


def test_qa_run_refuses_stale_timing_and_missing_caption_boxes(story, tmp_path, monkeypatch):
    from pipeline.qa import frame_checks
    folder = tmp_path / "Video_1"
    folder.mkdir()
    (folder / "master.mp4").write_bytes(b"video")
    d = write_voiced(story, [{"id": "a", "start": 0, "dur": 3, "words": [[0, "I", 0.2], [0.2, "lied.", 0.8]]}])
    (d / "timing.json").write_text(json.dumps([
        {"id": "a", "start": 0, "dur": 3, "words": [[0, "I"], [0.2, "lied."]]}]), encoding="utf-8")
    with pytest.raises(AssertionError, match="timing.json"):
        make.qa_run("s", folder)
    write_voiced(story, [{"id": "a", "start": 0, "dur": 3, "words": [[0, "I", 0.2], [0.2, "lied.", 0.8]]}])
    monkeypatch.setattr(frame_checks, "caption_boxes", lambda *a, **k: [{"box": None}])
    with pytest.raises(AssertionError, match="no spoken caption box"):
        make.qa_run("s", folder)


def test_qa_run_needs_an_exported_master(story, tmp_path):
    with pytest.raises(FileNotFoundError):
        make.qa_run("s", tmp_path)


@pytest.mark.parametrize("hook", ["He has a bear.", "She knows.", "They left.", "Him again.", "Her name floats.",
                                  "He's back.", "I sat by Noah.", "Zara's desk moved."])
def test_lint_rejects_a_hook_a_stranger_cannot_follow(story, hook):
    write_story(story, hook=hook)
    with pytest.raises(AssertionError, match="hook must not"):
        make.lint("s")


def test_lint_checks_the_cover_hook_too(story):
    write_story(story, **{"hook": "I lied at lunch."})
    data = json.loads((story / "stories.json").read_text(encoding="utf-8"))
    data["s"]["meta"]["hook"] = "Max knows."
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(AssertionError, match="cast member"):
        make.lint("s")


@pytest.mark.parametrize("change, why", [
    ({"hook": "I lied at lunch."}, "town rule"),
    ({"title": "My Lie 😳", "titles": ["My Lie 😳", "b", "c", "d", "e"]}, "capitalized word"),
    ({"title": "My BIG LIE 😳", "titles": ["My BIG LIE 😳", "b", "c", "d", "e"]}, "capitalized word"),
    ({"title": "My LIE", "titles": ["My LIE", "b", "c", "d", "e"]}, "emoji"),
])
def test_lint_holds_new_stories_to_the_channel_rules(story, change, why):
    write_story(story, **change)
    with pytest.raises(AssertionError, match=why):
        make.lint("s")
    write_story(story, **change, posted=True)          # already online: left alone
    make.lint("s")


@pytest.mark.parametrize("hook", ["In this town, the bully has a bear.", "In this town, the maximum is one."])
def test_lint_accepts_a_hook_that_stands_alone(story, hook):
    write_story(story, hook=hook)
    make.lint("s")


@pytest.mark.parametrize("word, ok", [("Lied!", True), (None, True), ("", True), ("dinner", False)])
def test_lint_sound_cues_must_wait_for_a_word_in_their_line(story, word, ok):
    write_story(story)
    data = json.loads((story / "stories.json").read_text(encoding="utf-8"))
    data["s"]["lines"][0][3] = [["pop", word]]
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    if ok:
        make.lint("s")
    else:
        with pytest.raises(AssertionError, match="'dinner' in line a"):
            make.lint("s")


@pytest.mark.parametrize("loop, extra, why", [
    ("shot('loop', c => opening(c, 0));", "", None),
    ("shot('loop', c => pair(c));", "", "opening"),
    ("shot('loop', c => pair(c));", "function later() { opening(); }\n", "opening"),
    ("shot('loop', c => since('never') && opening(c));", "", "never says"),
])
def test_lint_keeps_the_visual_loop(story, loop, extra, why):
    write_story(story)
    data = json.loads((story / "stories.json").read_text(encoding="utf-8"))
    data["s"]["lines"][2][0] = "loop"
    data["s"]["meta"]["payoff"] = "loop"
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    # a later shot's opening() must not count for the loop
    later = "shot('b', c => opening(c));\n" if extra else "shot('b', c => 0);\n"
    (story / "s.js").write_text(f"shot('a', c => 0);\n{loop}\n{later}", encoding="utf-8")
    if why:
        with pytest.raises(AssertionError, match=why):
            make.lint("s")
    else:
        make.lint("s")


def carousel_group(*texts):
    return {"hook": "Pick one.", "question": "Which one?", "slides": [[f"x{i}", t] for i, t in enumerate(texts)]}


SEVEN = ["Pick one pet.", "Tiger.", "Horse.", "Bird.", "Cat.", "Comment yours.", "Which one?\nFollow for more"]


def test_lint_cards_accepts_a_carousel_a_single_post_and_stories():
    assert make.lint_cards({"pets": carousel_group(*SEVEN), "one": carousel_group("He knows."),
                            "stories": {"story": True, "slides": [["s1", "He?"], ["s2", "Follow for more"]]}}) == []
    assert make.lint_cards({}) == []


@pytest.mark.parametrize("texts, why", [
    (SEVEN[1:], "6 slides"),
    ([*SEVEN[:-1], "One more.", SEVEN[-1]], "8 slides"),
    (["She picked.", *SEVEN[1:]], "pronoun"),
    ([*SEVEN[:-1], "Which one?"], "last slide must say"),
    ([*SEVEN[:5], "Comment.\nFollow for more", SEVEN[-1]], "last slide only"),
])
def test_lint_cards_names_the_broken_rule(texts, why):
    problems = make.lint_cards({"pets": carousel_group(*texts)})
    assert len(problems) == 1 and problems[0].startswith("pets: ") and why in problems[0]


@pytest.mark.parametrize("question", ["Who?", "Who? 👇"])
def test_instagram_caption_is_ready_to_paste(question):
    assert make.instagram_caption("One lie.", question) == (
        f"One lie.\nWho? 👇\nFollow for more 🍿\n\n{make.INSTAGRAM_KEYWORDS}\n\n{make.INSTAGRAM_TAGS}")


def fake_render(tmp_path, monkeypatch, groups):
    """cards() without Chrome or fonts; returns the (name, story, number, total) of every slide lettered."""
    (tmp_path / "cards.json").write_text(json.dumps(groups), encoding="utf-8")
    monkeypatch.setattr(make, "HERE", tmp_path)
    monkeypatch.setattr(make, "prepare", lambda slug: (None, None, [], tmp_path / "out" / "cards"))
    monkeypatch.setattr(make, "shoot", lambda *a: None)
    monkeypatch.setenv("QUERY", "")
    calls = []

    def lettered(source, text, target, story, num, total):
        calls.append((source.name, story, num, total))
        target.write_bytes(b"slide")

    monkeypatch.setattr(make, "lettered", lettered)
    return calls


def test_cards_writes_captions_and_drops_orphan_slides(tmp_path, monkeypatch):
    calls = fake_render(tmp_path, monkeypatch, {
        "pets": carousel_group(*SEVEN),
        "stories": {"story": True, "slides": [["s1", "Reply!"]]}})
    out = tmp_path / "out" / "cards"
    (out / "pets").mkdir(parents=True)
    (out / "other").mkdir()
    for stale in (out / "pets" / "old.jpg", out / "pets" / "notes.txt", out / "other" / "keep.jpg"):
        stale.write_bytes(b"old")
    make.cards()
    assert sorted(p.name for p in (out / "pets").iterdir()) == ["caption.txt", "notes.txt",
                                                                *(f"x{i}.jpg" for i in range(7))]
    assert (out / "pets" / "caption.txt").read_text(encoding="utf-8") == make.instagram_caption("Pick one.", "Which one?")
    assert [p.name for p in (out / "stories").iterdir()] == ["s1.jpg"] and (out / "other" / "keep.jpg").exists()
    assert calls[0] == ("f00000.jpg", False, 1, 7) and calls[-1] == ("f00007.jpg", True, 1, 1)


def test_cards_renders_nothing_when_a_carousel_breaks_the_rules(tmp_path, monkeypatch):
    calls = fake_render(tmp_path, monkeypatch, {"pets": carousel_group(*SEVEN[1:])})
    with pytest.raises(AssertionError, match="6 slides"):
        make.cards()
    assert not calls and not (tmp_path / "out").exists()


@pytest.mark.windows
@pytest.mark.parametrize("story_, num, total, cue", [
    (False, 1, 7, True), (False, 7, 7, True), (False, 1, 1, False), (False, None, None, False), (True, 1, 7, False)])
def test_lettered_draws_a_cue_on_carousel_posts_only(tmp_path, story_, num, total, cue):
    from PIL import Image
    source, target = tmp_path / "in.png", tmp_path / "out.png"
    Image.new("RGB", (1080, 1920), "#336699").save(source)
    make.lettered(source, "Pick one.", target, story_, num, total)
    img = Image.open(target)
    assert img.size == (1080, 1920 if story_ else 1350)
    assert (len(img.crop((600, 140, 1080, 220)).getcolors(10000)) > 1) is cue


def test_lint_rejects_line_gaps_outside_the_playbook_budget(story):
    write_story(story)
    data = json.loads((story / "stories.json").read_text(encoding="utf-8"))
    data["s"]["lines"][1][2] = 0.15
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(AssertionError, match="line gaps"):
        make.lint("s")
    data["s"]["meta"]["posted"] = True
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    make.lint("s")


def test_carousel_requires_six_line_ids_plus_the_question(story):
    write_story(story)
    data = json.loads((story / "stories.json").read_text(encoding="utf-8"))
    data["s"]["lines"] = [[f"l{i}", f"Line {i}.", 0, []] for i in range(6)]
    (story / "stories.json").write_text(json.dumps(data), encoding="utf-8")
    ids = [f"l{i}" for i in range(6)]
    texts = make.slide_texts("s", ids)
    assert len(texts) == 7 and texts[-1].endswith("Follow for more")
    for bad in ([], ["l0"], ids[:5], ids + ["l0"], ["l0"] * 6):
        with pytest.raises(AssertionError, match="6 line ids"):
            make.slide_texts("s", bad)


def test_prepare_refuses_timing_that_does_not_match_the_fingerprint(story, monkeypatch):
    write_story(story)
    d = write_voiced(story, [{"id": "a", "start": 0, "dur": 1, "words": [[0, "In", 0.2]]}])
    (story / "engine.js").write_text("// changed\n", encoding="utf-8")
    monkeypatch.setattr(make, "CODE_DIR", story)
    with pytest.raises(AssertionError, match="timing.json"):
        make.read_timing("s")
    assert d.exists()
