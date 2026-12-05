"""Tests for the clips render slice.

Pure-contract checks run without ffmpeg; the integration checks build tiny
synthetic sources (coloured frames plus a known tone) in temporary directories
so every assertion is offline and deterministic.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from pipeline.clips.render import (
    AUDIO_INCOMPLETE,
    AUDIO_SILENCE,
    AUDIO_SOURCE,
    AUDIO_SPEECH,
    CAPTION_MAX_CHARS_PER_LINE,
    CAPTION_MAX_LINES,
    OUTPUT_FPS,
    OUTPUT_HEIGHT,
    OUTPUT_WIDTH,
    RenderedClip,
    _audio_provenance,
    _build_caption_events,
    _cut_bounds,
    _framing_filter,
    _write_ass,
    escape_ass_text,
    format_metadata,
    render_clip,
    validate_clip,
)
from pipeline.render.ffmpeg_renderer import ffmpeg_bin, ffprobe_bin


VIDEO_ID = "vid12345678"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


def make_media(path: Path, **overrides) -> SimpleNamespace:
    facts = dict(
        video_id=VIDEO_ID,
        url=URL,
        creator="Example Creator",
        title="A source video",
        kind="non-gaming",
        path=path,
        duration_seconds=8.0,
        has_audio=True,
        sha256="0" * 64,
    )
    facts.update(overrides)
    return SimpleNamespace(**facts)


def make_window(start_ms: int = 1000, end_ms: int = 3000,
                mode: str = "visual", **overrides) -> SimpleNamespace:
    facts = dict(
        video_id=VIDEO_ID,
        mode=mode,
        start_ms=start_ms,
        end_ms=end_ms,
        rank=1,
        reason="measured highlight",
        evidence=("s0",),
    )
    facts.update(overrides)
    return SimpleNamespace(**facts)


def make_transcript(words, *, duration_ms: int = 8000) -> SimpleNamespace:
    timed = [
        SimpleNamespace(text=text, start_ms=start, end_ms=end, confidence=0.9)
        for text, start, end in words
    ]
    sentence = SimpleNamespace(sentence_id="s0", words=timed)
    return SimpleNamespace(
        video_id=VIDEO_ID, sha256="0" * 64, duration_ms=duration_ms,
        sentences=(sentence,),
    )


def make_video(path: Path, *, width: int = 320, height: int = 180,
               seconds: float = 8.0, audio: bool = True, rotation: int = 0,
               frame_rate: int = 30, hud: bool = False,
               marker: bool = False, black: bool = False,
               background: str = "") -> None:
    """Generate a short offline source with synthetic picture and tone."""
    rate = frame_rate
    if black or background:
        source = (
            f"color=c={background or 'black'}:size={width}x{height}:"
            f"rate={rate}:duration={seconds}"
        )
    else:
        source = f"testsrc2=size={width}x{height}:rate={rate}:duration={seconds}"
    command = [ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", source]
    filters = []
    if hud:
        filters.append(f"drawbox=x=0:y=0:w=16:h={height}:color=red@1:t=fill")
        filters.append(f"drawbox=x={width - 16}:y=0:w=16:h={height}:color=blue@1:t=fill")
    if marker:
        # A unique visual time marker: a green block exists only from 3s to 4s.
        filters.append(
            f"drawbox=x=40:y=40:w=40:h=40:color=magenta@1:t=fill:"
            "enable='between(t,3,4)'"
        )
    if audio:
        command += [
            "-f", "lavfi",
            "-i", f"sine=frequency=440:duration={seconds}",
        ]
    if filters:
        command += ["-vf", ",".join(filters)]
    command += [
        "-t", f"{seconds:.3f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
    ]
    if frame_rate <= 15:
        command += ["-fps_mode", "vfr"]
    if audio:
        command += ["-c:a", "aac", "-b:a", "96k", "-shortest"]
    if rotation:
        command += ["-metadata:s:v:0", f"rotate={rotation}"]
    command += [str(path)]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        raise AssertionError(f"synthetic source failed: {completed.stderr[-800:]}")


def probe(path: Path) -> dict:
    completed = subprocess.run(
        [ffprobe_bin(), "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, check=True,
    )
    import json
    return json.loads(completed.stdout)


def mean_volume(path: Path) -> float:
    completed = subprocess.run(
        [ffmpeg_bin(), "-nostdin", "-v", "info", "-i", str(path),
         "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    match = re.search(r"mean_volume:\s*(-?[0-9.]+|-inf) dB", completed.stderr or "")
    if not match:
        return float("-inf")
    return float(match.group(1))


def frame_at(video: Path, timestamp: float, target: Path) -> Image.Image:
    subprocess.run(
        [ffmpeg_bin(), "-y", "-nostdin", "-v", "error",
         "-ss", f"{timestamp:.3f}", "-i", str(video),
         "-frames:v", "1", str(target)],
        capture_output=True, text=True, check=True,
    )
    return Image.open(target).convert("RGB")


def section(text: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}:\n(.*?)(?=\n[A-Z][A-Z /]+\n|\Z)",
                      text, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


class ContractTests(unittest.TestCase):
    """Caption, framing, padding and provenance rules without ffmpeg."""

    def test_escape_ass_control_characters(self):
        self.assertEqual(escape_ass_text("a{b}\\c"), "a\\{b\\}\\\\c")
        self.assertEqual(escape_ass_text("two\nlines"), r"two\Nlines")
        self.assertEqual(escape_ass_text(" leading"), r"\ leading")
        self.assertEqual(escape_ass_text("trailing "), r"trailing\ ")

    def test_caption_events_verbatim_in_bounds_and_wrapped(self):
        words = [
            ("This", 900, 1100),
            ("is", 1100, 1250),
            ("the", 1250, 1400),
            ("payoff", 1400, 1700),
            ("moment", 1700, 2100),
            ("everyone", 2100, 2500),
            ("watched", 2500, 2900),
            ("today", 2900, 3200),
        ]
        transcript = make_transcript(words)
        events = _build_caption_events(transcript, 1000, 3000)
        self.assertTrue(events)
        for event in events:
            self.assertGreaterEqual(event.start_ms, 0)
            self.assertLess(event.start_ms, event.end_ms)
            self.assertLessEqual(event.end_ms, 2000)
            self.assertLessEqual(len(event.lines), CAPTION_MAX_LINES)
            for line in event.lines:
                self.assertLessEqual(len(line), CAPTION_MAX_CHARS_PER_LINE)
        self.assertEqual(
            " ".join(word for event in events for word in event.words),
            " ".join(word for word, _, _ in words),
        )
        self.assertEqual(events[0].start_ms, 0)
        self.assertEqual(events[-1].end_ms, 2000)

    def test_ass_document_uses_safe_area_and_escaped_text(self):
        transcript = make_transcript([("{brace}", 1000, 1800)])
        events = _build_caption_events(transcript, 1000, 3000)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = _write_ass(Path(temp_dir), events)
            document = path.read_text(encoding="utf-8")
        self.assertIn("PlayResX: 1080", document)
        self.assertIn("PlayResY: 1920", document)
        self.assertIn(r"\{brace\}", document)
        self.assertIn("120,120,320", document)
        self.assertIn("Dialogue:", document)

    def test_spoken_padding_and_visual_bounds(self):
        spoken = make_window(1000, 3000, mode="spoken")
        self.assertEqual(_cut_bounds(make_media(Path("x.mp4")), spoken, 8.0),
                         (850, 3250))
        clamped = make_window(0, 7900, mode="spoken")
        self.assertEqual(_cut_bounds(make_media(Path("x.mp4")), clamped, 8.0),
                         (0, 8000))
        visual = make_window(1000, 3000, mode="visual")
        self.assertEqual(_cut_bounds(make_media(Path("x.mp4")), visual, 8.0),
                         (1000, 3000))
        with self.assertRaises(Exception):
            _cut_bounds(make_media(Path("x.mp4")),
                        make_window(5000, 5000, mode="visual"), 8.0)

    def test_framing_keeps_whole_frames_and_crops_only_close_vertical(self):
        landscape = make_media(Path("x.mp4"))
        fit = _framing_filter(landscape, 1280, 720)
        self.assertIn("force_original_aspect_ratio=decrease", fit)
        self.assertIn("pad=1080:1920", fit)
        self.assertNotIn("crop=", fit)

        gaming = make_media(Path("x.mp4"), kind="gaming")
        gaming_fit = _framing_filter(gaming, 1080, 1920)
        self.assertIn("force_original_aspect_ratio=decrease", gaming_fit)

        close_vertical = _framing_filter(landscape, 540, 960)
        self.assertIn("force_original_aspect_ratio=increase", close_vertical)
        self.assertIn("crop=1080:1920", close_vertical)

        odd_vertical = _framing_filter(landscape, 480, 960)
        self.assertIn("force_original_aspect_ratio=decrease", odd_vertical)
        self.assertNotIn("crop=1080:1920", odd_vertical)

    def test_audio_provenance_distinguishes_four_states(self):
        media = make_media(Path("x.mp4"))
        window = make_window(mode="visual")
        self.assertEqual(_audio_provenance(media, None, window, 1000, 3000, ()),
                         AUDIO_INCOMPLETE)
        self.assertEqual(
            _audio_provenance(
                media, make_transcript([]), window, 1000, 3000, ()
            ),
            AUDIO_SOURCE,
        )
        self.assertEqual(
            _audio_provenance(
                make_media(Path("x.mp4"), has_audio=False),
                make_transcript([]), window, 1000, 3000, ()
            ),
            AUDIO_SILENCE,
        )
        transcript = make_transcript([("hello", 1200, 1600)])
        self.assertEqual(
            _audio_provenance(media, transcript, window, 1000, 3000, ()),
            AUDIO_INCOMPLETE,
        )
        events = _build_caption_events(transcript, 1000, 3000)
        self.assertEqual(
            _audio_provenance(media, transcript, window, 1000, 3000, events),
            AUDIO_SPEECH,
        )


class MetadataTests(unittest.TestCase):
    def test_emoji_heavy_copy_stays_within_limits_and_keeps_attribution(self):
        media = make_media(
            Path("x.mp4"),
            title="🎮" * 200,
            creator="Creator 😀 " * 80,
        )
        credit = "Credit 🎬 supplied footage " * 60
        text = format_metadata(media, make_window(6500, 8000), credit)
        title = section(text, "TITLE").strip()
        description = section(text, "DESCRIPTION")
        caption = section(text, "CAPTION")
        self.assertLessEqual(len(title), 100)
        self.assertLessEqual(len(description.encode("utf-8")), 5000)
        self.assertLessEqual(len(caption), 2200)
        self.assertIn("Credit 🎬", description)
        self.assertIn("Credit 🎬", caption)
        self.assertIn(VIDEO_ID, description)
        self.assertIn("from 0:06", description)

    def test_hook_uses_measured_speech_when_available(self):
        transcript = make_transcript([
            ("Unusual", 1000, 1200), ("trophy", 1200, 1600),
            ("appears", 1600, 2000),
        ])
        text = format_metadata(
            make_media(Path("x.mp4")), make_window(1000, 3000),
            "Thanks to the creator", transcript=transcript,
        )
        self.assertIn("Unusual trophy appears", text)
        self.assertIn("Credit: Thanks to the creator", text)

    def test_neutral_timestamp_label_without_transcript(self):
        text = format_metadata(make_media(Path("x.mp4")),
                               make_window(6500, 8000), "")
        self.assertIn("Moment at 0:06", text)


@unittest.skipUnless(shutil.which("ffmpeg") or ffmpeg_bin(), "ffmpeg unavailable")
class RenderIntegrationTests(unittest.TestCase):
    """Synthetic media checks: timing, geometry, audio, captions and QA."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def render(self, source: Path, window: SimpleNamespace, *,
               media: SimpleNamespace | None = None,
               transcript: SimpleNamespace | None = None,
               work_dir: Path | None = None) -> RenderedClip:
        return render_clip(
            media or make_media(source), transcript, window,
            work_dir or self.root / "work",
        )

    def test_landscape_hud_edges_and_original_audio_survive(self):
        source = self.root / "landscape.mp4"
        make_video(source, hud=True)
        rendered = self.render(source, make_window(1000, 3000),
                               transcript=make_transcript([]))
        info = probe(rendered.master)
        streams = info["streams"]
        video = next(s for s in streams if s["codec_type"] == "video")
        audio = next(s for s in streams if s["codec_type"] == "audio")
        self.assertEqual((video["width"], video["height"]), (OUTPUT_WIDTH, OUTPUT_HEIGHT))
        self.assertAlmostEqual(
            video["avg_frame_rate"].split("/")[0] and
            float(video["avg_frame_rate"].split("/")[0]) /
            float(video["avg_frame_rate"].split("/")[1]),
            OUTPUT_FPS, delta=0.5,
        )
        self.assertEqual(audio["codec_name"], "aac")
        self.assertGreater(mean_volume(rendered.master), -50.0)
        picture = frame_at(rendered.master, 0.2, self.root / "hud.png")
        self.assertGreater(picture.getpixel((4, 960))[0],
                           picture.getpixel((4, 960))[2])
        self.assertGreater(picture.getpixel((OUTPUT_WIDTH - 5, 960))[2],
                           picture.getpixel((OUTPUT_WIDTH - 5, 960))[0])
        qa = validate_clip(rendered, make_window(1000, 3000))
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_vertical_source_fills_frame_without_bars(self):
        source = self.root / "vertical.mp4"
        make_video(source, width=540, height=960)
        rendered = self.render(source, make_window(500, 2500),
                               transcript=make_transcript([]))
        picture = frame_at(rendered.master, 0.2, self.root / "vertical.png")
        for corner in ((2, 2), (OUTPUT_WIDTH - 3, OUTPUT_HEIGHT - 3)):
            self.assertGreater(sum(picture.getpixel(corner)), 30)
        qa = validate_clip(rendered, make_window(500, 2500))
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_rotated_variable_frame_rate_source_stays_synchronized(self):
        source = self.root / "rotated_vfr.mp4"
        make_video(source, width=320, height=180, rotation=90, frame_rate=12)
        window = make_window(1000, 3000)
        rendered = self.render(source, window, transcript=make_transcript([]))
        info = probe(rendered.master)
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((video["width"], video["height"]), (OUTPUT_WIDTH, OUTPUT_HEIGHT))
        self.assertAlmostEqual(
            float(video["avg_frame_rate"].split("/")[0]) /
            float(video["avg_frame_rate"].split("/")[1]),
            OUTPUT_FPS, delta=0.5,
        )
        self.assertLessEqual(abs(float(info["format"]["duration"]) - 2.0), 0.25)
        qa = validate_clip(rendered, window)
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_time_marker_proves_cut_timing_and_tone_is_present(self):
        source = self.root / "marked.mp4"
        make_video(source, marker=True, background="gray")
        window = make_window(3000, 5000)
        rendered = self.render(source, window)
        marker_frame = frame_at(rendered.master, 0.1, self.root / "marker_on.png")
        later_frame = frame_at(rendered.master, 1.8, self.root / "marker_off.png")
        # The 320x180 source is fitted 1080x607.5 and centred, so source
        # (60, 60) lands near output (200, 858). The magenta marker exists only
        # in source 3s-4s: visible early in the cut, gone later.
        marker_pixel = marker_frame.getpixel((200, 858))
        later_pixel = later_frame.getpixel((200, 858))
        self.assertGreater(marker_pixel[0], 180, marker_pixel)
        self.assertGreater(marker_pixel[2], 180, marker_pixel)
        self.assertLess(marker_pixel[1], 100, marker_pixel)
        self.assertTrue(all(100 <= channel <= 160 for channel in later_pixel),
                        later_pixel)
        self.assertGreater(mean_volume(rendered.master), -50.0)

    def test_speech_free_highlight_passes_with_empty_captions(self):
        source = self.root / "game.mp4"
        make_video(source)
        window = make_window(1000, 3000, mode="visual")
        rendered = self.render(source, window, transcript=make_transcript([]))
        self.assertEqual(rendered.caption_events, ())
        self.assertEqual(rendered.audio_provenance, AUDIO_SOURCE)
        qa = validate_clip(rendered, window)
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_silent_visual_source_receives_valid_silent_aac(self):
        source = self.root / "silent.mp4"
        make_video(source, audio=False)
        window = make_window(1000, 3000)
        rendered = self.render(
            source, window, media=make_media(source, has_audio=False),
            transcript=make_transcript([]),
        )
        self.assertEqual(rendered.audio_provenance, AUDIO_SILENCE)
        self.assertEqual(
            next(s for s in probe(rendered.master)["streams"]
                 if s["codec_type"] == "audio")["codec_name"],
            "aac",
        )
        self.assertLess(mean_volume(rendered.master), -60.0)
        qa = validate_clip(rendered, window)
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_captioned_spoken_cut_rebounds_timing(self):
        source = self.root / "speech.mp4"
        make_video(source)
        transcript = make_transcript([
            ("Hello", 1050, 1350),
            ("from", 1350, 1550),
            ("the", 1550, 1700),
            ("source", 1700, 2100),
        ])
        window = make_window(1000, 3000, mode="spoken")
        rendered = self.render(source, window, transcript=transcript)
        self.assertEqual(rendered.start_ms, 850)
        self.assertEqual(rendered.end_ms, 3250)
        self.assertEqual(rendered.audio_provenance, AUDIO_SPEECH)
        self.assertTrue(rendered.caption_events)
        self.assertGreaterEqual(rendered.caption_events[0].start_ms, 0)
        self.assertLessEqual(rendered.caption_events[-1].end_ms, rendered.duration_ms)
        qa = validate_clip(rendered, window)
        self.assertEqual(qa.errors, ())
        self.assertTrue(qa.passed, qa)

    def test_dialogue_without_measured_captions_is_held(self):
        source = self.root / "untranscribed.mp4"
        make_video(source)
        window = make_window(1000, 3000)
        rendered = self.render(source, window)
        qa = validate_clip(rendered, window)
        self.assertTrue(qa.holds)
        self.assertFalse(qa.passed)
        # Consumers that gate on errors alone must also refuse promotion.
        self.assertTrue(qa.errors)
        self.assertTrue(any("holding" in error for error in qa.errors), qa.errors)

    def test_black_cover_fails_qa(self):
        source = self.root / "cover_source.mp4"
        make_video(source)
        window = make_window(1000, 3000)
        rendered = self.render(source, window, transcript=make_transcript([]))
        Image.new("RGB", (1080, 1920), (0, 0, 0)).save(rendered.cover)
        qa = validate_clip(rendered, window)
        self.assertTrue(any("cover" in error for error in qa.errors), qa.errors)
        self.assertFalse(qa.passed)

    def test_output_with_missing_stream_is_rejected(self):
        source = self.root / "no_audio.mp4"
        make_video(source, audio=False)
        broken = self.root / "broken_master.mp4"
        subprocess.run(
            [ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=320x180:rate=30:duration=2",
             "-t", "2", "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", str(broken)],
            capture_output=True, text=True, check=True,
        )
        cover = self.root / "cover.jpg"
        Image.new("RGB", (1080, 1920), (120, 120, 120)).save(cover)
        rendered = RenderedClip(
            master=broken, cover=cover, caption_events=(),
            audio_provenance=AUDIO_SILENCE, start_ms=0, end_ms=2000,
            mode="visual", video_id=VIDEO_ID,
        )
        qa = validate_clip(rendered, make_window(0, 2000))
        self.assertTrue(any("AAC audio stream" in error for error in qa.errors),
                        qa.errors)
        self.assertFalse(qa.passed)


if __name__ == "__main__":
    unittest.main()
