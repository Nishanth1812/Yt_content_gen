import pytest
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pipeline.audio.elevenlabs_tts import (
    DEFAULT_MODEL as GENERIC_MODEL,
    DEFAULT_VOICE_ID as GENERIC_VOICE_ID,
    SIDEPLOT_NARRATOR_MODEL,
    SIDEPLOT_NARRATOR_VOICE_ID,
)
from pipeline.sideplot_assets import AssetCandidate
from pipeline.sideplot_build import build_from_script
from pipeline.sideplot_feedback import unavailable
from pipeline.sideplot_package import validate_package
from pipeline.sideplot_runner import _metadata_payload
from pipeline.sideplot_story_workflow import StoryRequest, create_story
from pipeline.sideplot_upload import build_metadata_txt

SCRIPT = """This sound has been broadcasting from Russia for decades.

The same strange signal repeats on 4625 kilohertz.

But every once in a while...

...someone starts talking.

The signal is still active today. You can literally tune in and hear it.
"""

# An opening line long enough to run past the hook window, so a first-segment
# retention cue has something measurable to bite on.
LONG_HOOK_SCRIPT = """In nineteen eighty two a technician in Moscow noticed a faint repeating tone on a shortwave band and wrote the time down in a logbook.

The signal still repeats today.
"""


class _FixtureProvider:
    """A provider that serves a generated still for every query."""

    name = "wikimedia"

    def __init__(self, folder: Path):
        self.folder = folder
        self.queries: list[str] = []
        self.counter = 0

    def search(self, query, *, media_type="image", limit=6):
        self.queries.append(query)
        self.counter += 1
        return [
            AssetCandidate(
                provider=self.name,
                media_type="image",
                url=f"https://upload.wikimedia.org/fixture-{self.counter}.jpg",
                title=f"{query} photograph",
                page_url=f"https://commons.wikimedia.org/wiki/File:{self.counter}",
                license="public_domain",
                author="Fixture",
                width=1600,
                height=1200,
                query=query,
                provenance="fixture",
            )
        ]


def _materialise(candidate, *, destination, cache_dir, force):
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"fixture_{candidate.url.rsplit('-', 1)[-1].split('.')[0]}.jpg"
    Image.new("RGB", (1600, 1200), (40, 50, 70)).save(path, "JPEG")
    return path


class ScriptBuildTests(unittest.TestCase):
    def _build(self, folder: Path, script_text: str = SCRIPT, **kwargs):
        script = folder / "script.txt"
        script.write_text(script_text, encoding="utf-8")
        provider = _FixtureProvider(folder)
        # Analytics are opt-in per build so a test run never depends on the
        # operator's private report.
        kwargs.setdefault("cues", unavailable("analytics disabled for this build", status="disabled"))
        with patch("pipeline.sideplot_assets._materialise", side_effect=_materialise), patch(
            "pipeline.sideplot_build.search_authentic_audio", return_value=[]
        ):
            return build_from_script(
                script,
                output_root=folder / "runs",
                topic="UVB-76 / The Buzzer",
                providers=[provider],
                dry_run=True,
                **kwargs,
            ), provider

    @pytest.mark.ffmpeg
    def test_the_plan_carries_its_analytics_evidence_into_the_report(self):
        import json as json_module
        from datetime import date as date_type

        from pipeline.sideplot_feedback import planning_cues

        report = {
            "asOfDate": "2026-11-13",
            "retentionRefresh": {"refreshedAt": "2026-11-13", "selection": "28-365 days, >=500 views"},
            "videos": [
                {
                    "views": 1500 + index,
                    "ageDaysAtAsOf": 40 + index,
                    "publishedAt": "2026-10-01",
                    "retentionRefreshedAt": "2026-11-13",
                    "retentionCurve": [
                        {"elapsedVideoTimeRatio": target, "relativeRetentionPerformance": value,
                         "audienceWatchRatio": 1.0}
                        for target, value in zip((0.10, 0.50, 0.90), (0.28, 0.65, 0.72))
                    ],
                }
                for index in range(6)
            ],
        }
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            analytics = folder / "analytics.json"
            analytics.write_text(json_module.dumps(report), encoding="utf-8")
            cues = planning_cues(analytics, today=date_type(2026, 11, 13))
            result, _ = self._build(folder, LONG_HOOK_SCRIPT, cues=cues)
            plan = json_module.loads((result.workspace / "plan.json").read_text(encoding="utf-8"))
            research = json_module.loads(
                (result.workspace / "research_report.json").read_text(encoding="utf-8")
            )

        self.assertTrue(cues.usable)
        self.assertEqual(plan["retention"]["analytics"]["sample_size"], 6)
        self.assertEqual(plan["retention"]["analytics"]["weakest"], "10%")
        self.assertTrue(plan["retention"]["analytics"]["caveats"])
        self.assertEqual(research["retention"]["analytics"]["status"], "ready")
        # The opening shot of this script runs long, so the 10% cue is the one
        # that applies; the narration itself is never edited.
        self.assertGreater(plan["retention"]["hook"]["seconds"], 3.0)
        self.assertTrue(any("hook window" in warning for warning in plan["warnings"]))
        self.assertTrue(plan["scenes"][0]["narration"].startswith("In nineteen eighty two"))

    @pytest.mark.ffmpeg
    def test_a_plain_script_produces_a_valid_package_and_report(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            result, provider = self._build(folder)
            self.assertTrue(result.package_path.is_file())
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            errors = validate_package(package, result.package_path)
            self.assertEqual(errors, [], f"emitted package must satisfy the contract: {errors}")
            self.assertTrue((result.workspace / "plan.json").is_file())
            self.assertTrue((result.workspace / "script.txt").is_file())
            # Resolved stock keeps its source URL in the package, so the
            # renderer's asset manifest and the upload credits can repeat it.
            sourced = [asset for asset in package["assets"] if asset.get("role") == "illustrative"]
            self.assertTrue(any(asset.get("source_url") for asset in sourced))
            self.assertTrue(any(asset.get("page_url") for asset in sourced))
            report = json.loads((result.workspace / "research_report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "planned")
            # One visual per shot, plus the music bed and any planned effects.
            self.assertGreaterEqual(len(report["assets"]), len(package["scenes"]) + 1)
            self.assertTrue(any(asset["role"] == "music" for asset in report["assets"]))
            self.assertTrue(provider.queries)

    @pytest.mark.ffmpeg
    def test_narration_reaches_the_package_unchanged(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            spoken = " ".join(scene["narration"] for scene in package["scenes"])
            self.assertIn("You can literally tune in and hear it.", spoken)
            self.assertEqual(package["scenes"][0]["narration"], SCRIPT.split("\n")[0].strip())

    @pytest.mark.ffmpeg
    def test_new_packages_get_the_selected_lily_v3_narrator(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            voice = package["voice"]
            self.assertEqual(voice["provider"], "elevenlabs")
            self.assertEqual(voice["voice_id"], SIDEPLOT_NARRATOR_VOICE_ID)
            self.assertEqual(voice["model"], SIDEPLOT_NARRATOR_MODEL)
            # Directives are derived at render time from the story beats; the
            # stored narration stays clean for captions and script.txt.
            self.assertNotIn("tags", voice)
            spoken = " ".join(scene["narration"] for scene in package["scenes"])
            self.assertNotIn("[", spoken)
            # Delivery settings are NOT baked here: the TTS layer selects the
            # Lily profile from the resolved v3 model, so legacy packages with
            # George/Flash keep their own settings and cache keys.
            for key in ("stability", "similarity_boost", "use_speaker_boost", "seed"):
                self.assertNotIn(key, voice)

    @pytest.mark.ffmpeg
    def test_explicit_voice_override_in_overrides_json_is_honoured(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(
                Path(raw),
                overrides={
                    "voice": {
                        "voice_id": GENERIC_VOICE_ID,
                        "model": GENERIC_MODEL,
                        "tags": ["emphasis"],
                        "use_speaker_boost": False,
                    }
                },
            )
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            voice = package["voice"]
            self.assertEqual(voice["voice_id"], GENERIC_VOICE_ID)
            self.assertEqual(voice["model"], GENERIC_MODEL)
            self.assertEqual(voice["tags"], ["emphasis"])
            self.assertIs(voice["use_speaker_boost"], False)

    @pytest.mark.ffmpeg
    def test_sound_design_stays_under_the_narration(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            sound = package["sound_design"]
            self.assertIn("music_asset_id", sound)
            self.assertLess(sound["duck_db"], 0)
            for event in sound.get("source_events", []):
                self.assertGreater(event["offset_end"], event["offset_start"])
                self.assertLessEqual(event["offset_end"], 3.0)

    @pytest.mark.ffmpeg
    def test_captions_default_to_measured_word_timing(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(package["captions"]["timing"], "scribe")
            self.assertLessEqual(len(package["captions"]["emphasis_words"]), 8)

    @pytest.mark.ffmpeg
    def test_caption_timing_override_is_honoured(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw), overrides={"caption_timing": "narration"})
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(package["captions"]["timing"], "narration")

    def test_an_unsupported_caption_timing_fails_before_any_media_work(self):
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(ValueError, "caption_timing"):
                self._build(Path(raw), overrides={"caption_timing": "scribe_v2"})

    @pytest.mark.ffmpeg
    def test_cover_keeps_the_story_line_unless_the_operator_sets_one(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            result, _ = self._build(folder)
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            # The renderer sets the cover line from the story; the package stays
            # free of a duplicated decision the operator can still override.
            self.assertNotIn("text", package["cover"])
            self.assertTrue(0.3 <= package["cover"]["frame_time"] <= 1.0)

            result, _ = self._build(folder, overrides={"cover_text": "THE BUZZER"})
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(package["cover"]["text"], "THE BUZZER")

    @pytest.mark.ffmpeg
    def test_overrides_replace_one_scene_and_the_music_bed(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            replacement = folder / "supplied.jpg"
            Image.new("RGB", (1080, 1920), (10, 10, 10)).save(replacement, "JPEG")
            music = folder / "bed.mp3"
            music.write_bytes(b"ID3fixture")
            result, _ = self._build(
                folder,
                overrides={"scenes": {"2": {"use_asset": str(replacement), "text": "4625 kHz"}}, "music": str(music)},
            )
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(validate_package(package, result.package_path), [])
            supplied = next(asset for asset in package["assets"] if asset["id"] == "visual_02")
            self.assertEqual(supplied["license"], "supplied_by_operator")
            self.assertTrue((result.package_path.parent / supplied["path"]).is_file())
            scene_two = package["scenes"][1]
            self.assertEqual([overlay["text"] for overlay in scene_two["overlays"]], ["4625 kHz"])
            bed = next(asset for asset in package["assets"] if asset["id"] == "music_bed")
            self.assertEqual(bed["license"], "supplied_by_operator")

    def test_an_unknown_override_scene_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(ValueError, "unknown scene"):
                self._build(Path(raw), overrides={"scenes": {"99": {"text": "nope"}}})

    def test_generated_cards_can_be_disabled(self):
        class _EmptyProvider:
            name = "wikimedia"

            def search(self, query, *, media_type="image", limit=6):
                return []

        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            script = folder / "script.txt"
            script.write_text(SCRIPT, encoding="utf-8")
            with self.assertRaises(LookupError):
                build_from_script(
                    script,
                    output_root=folder / "runs",
                    topic="UVB-76",
                    providers=[_EmptyProvider()],
                    allow_generated_cards=False,
                    dry_run=True,
                )


    # Keyword inference alone drops disclosure from this fictional premise
    # (crime vocabulary outvotes it); explicit intent must restore it.
    CRIME_SCRIPT = (
        "The detective found the victim in the car.\n\n"
        "A murder, a homicide, a crime scene, a criminal.\n\n"
        "The forensic team, the autopsy, the alibi, the suspect.\n\n"
        "The interrogation pointed to the killer next door."
    )
    # Keyword inference labels this factual report as horror fiction; an
    # explicit factual declaration must override that guess.
    SPOOKY_FACT_SCRIPT = (
        "The haunted house was sold last year.\n\n"
        "Locals still report a ghost and eerie footsteps.\n\n"
        "The nightmare began with a shadow at midnight."
    )

    def _build_in(self, base: Path, name: str, script_text: str, **kwargs):
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        return self._build(folder, script_text, **kwargs)

    def test_declared_fiction_reaches_metadata_and_package(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            inferred, _ = self._build_in(base, "inferred", self.CRIME_SCRIPT)
            declared, _ = self._build_in(base, "declared", self.CRIME_SCRIPT, fiction=True)
            inferred_pkg = json.loads(inferred.package_path.read_text(encoding="utf-8"))
            declared_pkg = json.loads(declared.package_path.read_text(encoding="utf-8"))

            self.assertNotIn("A work of fiction.", inferred_pkg["metadata"]["youtube_description"])
            self.assertNotIn("A work of fiction.", inferred_pkg["metadata"]["instagram_caption"])
            for key in ("youtube_description", "instagram_caption"):
                self.assertIn("A work of fiction.", declared_pkg["metadata"][key])
            plan = json.loads((declared.workspace / "plan.json").read_text(encoding="utf-8"))
            self.assertIn("A work of fiction.", plan["metadata"]["youtube_description"])
            report = json.loads((declared.workspace / "research_report.json").read_text(encoding="utf-8"))
            self.assertIs(report["fiction"], True)
            # Delivery cues follow declared intent instead of a fresh guess.
            self.assertEqual(inferred_pkg["format"]["look"], "cinematic")
            self.assertEqual(declared_pkg["format"]["look"], "noir")
            self.assertEqual(declared_pkg["scenes"][0]["emotion"], "hushed, curious")

    def test_declared_factual_is_never_labelled_fiction(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            factual, _ = self._build_in(base, "factual", self.SPOOKY_FACT_SCRIPT, fiction=False)
            declared, _ = self._build_in(base, "fiction", self.SPOOKY_FACT_SCRIPT, fiction=True)
            fact_pkg = json.loads(factual.package_path.read_text(encoding="utf-8"))
            fiction_pkg = json.loads(declared.package_path.read_text(encoding="utf-8"))

            for key in ("youtube_description", "instagram_caption"):
                self.assertNotIn("A work of fiction.", fact_pkg["metadata"][key])
                self.assertIn("A work of fiction.", fiction_pkg["metadata"][key])
            report = json.loads((factual.workspace / "research_report.json").read_text(encoding="utf-8"))
            self.assertIs(report["fiction"], False)
            self.assertEqual(fact_pkg["format"]["look"], "cinematic")
            self.assertEqual(fiction_pkg["format"]["look"], "noir")

    def test_undeclared_intent_keeps_existing_genre_inference(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build_in(Path(raw), "default", self.SPOOKY_FACT_SCRIPT)
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertIn("A work of fiction.", package["metadata"]["youtube_description"])
            self.assertEqual(package["format"]["look"], "noir")
            report = json.loads((result.workspace / "research_report.json").read_text(encoding="utf-8"))
            self.assertIsNone(report["fiction"])

    def test_declared_intent_survives_metadata_txt_packaging(self):
        from pipeline.sideplot_upload import build_metadata_txt

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            cases = (
                (self._build_in(base, "fiction", self.CRIME_SCRIPT, fiction=True)[0], True),
                (self._build_in(base, "fact", self.SPOOKY_FACT_SCRIPT, fiction=False)[0], False),
            )
            for result, expected in cases:
                package = json.loads(result.package_path.read_text(encoding="utf-8"))
                # The shape the renderer writes to metadata.json: the package
                # copy is stored under each requested platform.
                payload = {
                    "content_id": package["content_id"],
                    "topic": package["topic"],
                    "platforms": {name: package["metadata"] for name in package["platforms"]},
                }
                text = build_metadata_txt(payload)
                self.assertEqual("A work of fiction." in text, expected)

    def test_declared_intent_separates_cache_fingerprints(self):
        from core.config import SIDELPLOT_PROFILE
        from pipeline.sideplot_build import _apply_overrides
        from pipeline.sideplot_planner import plan_script

        fiction = _apply_overrides(plan_script(self.CRIME_SCRIPT, fiction=True), {}, profile=SIDELPLOT_PROFILE)
        factual = _apply_overrides(plan_script(self.CRIME_SCRIPT, fiction=False), {}, profile=SIDELPLOT_PROFILE)
        again = _apply_overrides(plan_script(self.CRIME_SCRIPT, fiction=True), {}, profile=SIDELPLOT_PROFILE)
        self.assertNotEqual(fiction["fingerprint"], factual["fingerprint"])
        self.assertEqual(fiction["fingerprint"], again["fingerprint"])


class BriefIntentTests(unittest.TestCase):
    """The default --script path must not lose a generated brief's fiction intent."""

    CRIME_SCRIPT = (
        "The detective found the victim in the car.\n\n"
        "A murder, a homicide, a crime scene, a criminal.\n\n"
        "The forensic team, the autopsy, the alibi, the suspect.\n\n"
        "The interrogation pointed to the killer next door."
    )

    def _build_existing(self, script: Path, folder: Path, **kwargs):
        provider = _FixtureProvider(folder)
        kwargs.setdefault("cues", unavailable("offline brief test", status="disabled"))
        with patch("pipeline.sideplot_assets._materialise", side_effect=_materialise), patch(
            "pipeline.sideplot_build.search_authentic_audio", return_value=[]
        ):
            return build_from_script(
                script,
                output_root=folder / "runs",
                topic="brief story",
                providers=[provider],
                dry_run=True,
                **kwargs,
            )

    def _write_brief(self, script: Path, *, next_step: str, fiction: bool = True, words: int | None = None,
                     schema: str = "sideplot_story_workflow/v1", with_digest: bool = False, verbatim: bool = False):
        brief = {
            "schema": schema,
            "intent": {"fiction": fiction},
            "next_step": next_step,
            "narration_stats": {"words": len(script.read_text(encoding="utf-8").split()) if words is None else words},
        }
        if with_digest:
            brief["script_sha256"] = hashlib.sha256(script.read_bytes()).hexdigest()
        if verbatim:
            # Decode the exact bytes so newline translation cannot weaken proof.
            brief["narration"] = script.read_bytes().decode("utf-8")
        script.with_name("story_brief.json").write_text(json.dumps(brief), encoding="utf-8")

    def _ints(self, result):
        package = json.loads(result.package_path.read_text(encoding="utf-8"))
        report = json.loads((result.workspace / "research_report.json").read_text(encoding="utf-8"))
        return package, report

    def test_real_generated_brief_with_spaces_declares_fiction_without_a_flag(self):
        with tempfile.TemporaryDirectory(prefix="yt path with spaces ") as raw:
            out = Path(raw) / "out dir with spaces"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=out)
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
            self.assertEqual(
                brief["script_sha256"],
                hashlib.sha256(result.script_path.read_bytes()).hexdigest(),
            )
            built = self._build_existing(result.script_path, out)
            package, report = self._ints(built)

        self.assertIs(report["fiction"], True)
        self.assertIs(package["intent"]["fiction"], True)
        for key in ("youtube_description", "instagram_caption"):
            self.assertIn("A work of fiction.", package["metadata"][key])

    def test_explicit_factual_wins_over_a_matching_brief(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            script = folder / "script.txt"
            script.write_text(self.CRIME_SCRIPT, encoding="utf-8")
            self._write_brief(script, next_step=f'python -m pipeline.sideplot --script "{script}"')
            built = self._build_existing(script, folder, fiction=False)
            package, report = self._ints(built)

        self.assertIs(report["fiction"], False)
        self.assertIs(package["intent"]["fiction"], False)
        for key in ("youtube_description", "instagram_caption"):
            self.assertNotIn("A work of fiction.", package["metadata"][key])

    def test_unrelated_or_wrong_schema_brief_is_never_used(self):
        with tempfile.TemporaryDirectory() as raw:
            for name, overrides in (
                ("other_path", {"next_step": 'python -m pipeline.sideplot --script "somewhere else.txt"'}),
                ("factual", {"next_step": None, "fiction": False}),
                ("schema", {"next_step": None, "schema": "unrelated/v9"}),
                ("no_proof", {"next_step": None}),
            ):
                folder = Path(raw) / name
                folder.mkdir()
                script = folder / "script.txt"
                script.write_text(self.CRIME_SCRIPT, encoding="utf-8")
                step = overrides.pop("next_step")
                if step is None:
                    step = f'python -m pipeline.sideplot --script "{script}"'
                self._write_brief(script, next_step=step, **overrides)
                built = self._build_existing(script, folder)
                _pkg, report = self._ints(built)
                # A crime script with no usable brief falls back to keyword
                # inference, exactly as an older CLI call would.
                self.assertIsNone(report["fiction"], name)

    def test_rewritten_script_with_the_same_word_count_is_not_labelled_fiction(self):
        """A word count is not identity proof: same length, new words, no intent."""
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            generated = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=folder)
            )
            script = generated.script_path
            original_pkg, original_report = self._ints(self._build_existing(script, folder))

            pattern = r"[A-Za-z0-9][A-Za-z0-9'\-]*"
            count = len(re.findall(pattern, script.read_text(encoding="utf-8")))
            rewrite = " ".join(f"object{index}" for index in range(count)) + "\n"
            self.assertEqual(len(re.findall(pattern, rewrite)), count)
            self.assertNotEqual(rewrite.encode("utf-8"), script.read_bytes())
            script.write_bytes(rewrite.encode("utf-8"))

            changed_pkg, changed_report = self._ints(self._build_existing(script, folder))

        self.assertIs(original_report["fiction"], True)
        self.assertIs(original_pkg["intent"]["fiction"], True)
        self.assertIsNone(changed_report["fiction"])
        for key in ("youtube_description", "instagram_caption"):
            self.assertNotIn("A work of fiction.", changed_pkg["metadata"][key])

    def test_newline_and_encoding_changes_break_the_brief_proof(self):
        """The digest is over exact bytes, so CRLF or a BOM is a real mismatch."""
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            outcomes = {}
            for name, transform in (
                ("crlf", lambda data: data.replace(b"\n", b"\r\n")),
                ("bom", lambda data: b"\xef\xbb\xbf" + data),
            ):
                folder = base / name
                generated = create_story(
                    StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=folder)
                )
                script = generated.script_path
                script.write_bytes(transform(script.read_bytes()))
                outcomes[name] = self._ints(self._build_existing(script, folder))

        for name, (_pkg, report) in outcomes.items():
            with self.subTest(name=name):
                self.assertIsNone(report["fiction"])

    def test_malformed_wrong_schema_and_wrong_path_briefs_are_never_used(self):
        """Even a brief that looks generated needs intact proof and identity."""
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            outcomes = {}
            for name, patch in (
                ("wrong_digest", lambda brief: brief.update({"script_sha256": "0" * 64})),
                ("bad_digest", lambda brief: brief.update({"script_sha256": "not-a-digest"})),
                ("wrong_schema", lambda brief: brief.update({"schema": "unrelated/v9"})),
                ("factual_intent", lambda brief: brief["intent"].update({"fiction": False})),
                ("other_path", lambda brief: brief.update(
                    {"next_step": 'python -m pipeline.sideplot --script "somewhere else.txt"'}
                )),
            ):
                folder = base / name
                generated = create_story(
                    StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=folder)
                )
                brief_path = folder / "story_brief.json"
                brief = json.loads(brief_path.read_text(encoding="utf-8"))
                patch(brief)
                brief_path.write_text(json.dumps(brief), encoding="utf-8")
                outcomes[name] = self._ints(self._build_existing(generated.script_path, folder))

        for name, (_pkg, report) in outcomes.items():
            with self.subTest(name=name):
                self.assertIsNone(report["fiction"])

    def test_explicit_flags_win_over_a_matching_or_broken_generated_brief(self):
        """--fiction stays usable; explicit factual still wins over real proof."""
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            factual_folder = base / "factual"
            factual_story = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=factual_folder)
            )
            factual_pkg, factual_report = self._ints(
                self._build_existing(factual_story.script_path, factual_folder, fiction=False)
            )

            forced_folder = base / "forced"
            forced_story = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=forced_folder)
            )
            forced_script = forced_story.script_path
            forced_script.write_bytes(b"the reviewed narration was replaced by other words\n")
            forced_brief = json.loads((forced_folder / "story_brief.json").read_text(encoding="utf-8"))
            self.assertNotEqual(
                forced_brief["script_sha256"],
                hashlib.sha256(forced_script.read_bytes()).hexdigest(),
            )
            forced_pkg, forced_report = self._ints(
                self._build_existing(forced_script, forced_folder, fiction=True)
            )

        self.assertIs(factual_report["fiction"], False)
        self.assertIs(factual_pkg["intent"]["fiction"], False)
        for key in ("youtube_description", "instagram_caption"):
            self.assertNotIn("A work of fiction.", factual_pkg["metadata"][key])
        self.assertIs(forced_report["fiction"], True)
        self.assertIs(forced_pkg["intent"]["fiction"], True)
        for key in ("youtube_description", "instagram_caption"):
            self.assertIn("A work of fiction.", forced_pkg["metadata"][key])

    def test_legacy_brief_infers_only_from_proven_content_and_keeps_explicit_flag(self):
        """Old briefs have no digest: guess from nothing, but accept verbatim proof."""
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            no_proof = base / "no_proof"
            no_proof.mkdir()
            script = no_proof / "script.txt"
            script.write_bytes(self.CRIME_SCRIPT.encode("utf-8"))
            self._write_brief(script, next_step=f'python -m pipeline.sideplot --script "{script}"')
            _pkg, guessed = self._ints(self._build_existing(script, no_proof))
            _explicit_pkg, explicit = self._ints(self._build_existing(script, no_proof, fiction=True))

            proved_folder = base / "proved"
            proved_folder.mkdir()
            proved_script = proved_folder / "script.txt"
            proved_script.write_bytes(self.CRIME_SCRIPT.encode("utf-8"))
            self._write_brief(
                proved_script,
                next_step=f'python -m pipeline.sideplot --script "{proved_script}"',
                verbatim=True,
            )
            proved_pkg, proved = self._ints(self._build_existing(proved_script, proved_folder))

        self.assertIsNone(guessed["fiction"])
        self.assertIs(explicit["fiction"], True)
        self.assertIs(proved["fiction"], True)
        self.assertIs(proved_pkg["intent"]["fiction"], True)

    def test_brief_inference_changes_the_cache_fingerprint(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            with_brief, without = base / "with", base / "without"
            with_brief.mkdir()
            without.mkdir()
            script = with_brief / "script.txt"
            script.write_text(self.CRIME_SCRIPT, encoding="utf-8")
            (without / "script.txt").write_text(self.CRIME_SCRIPT, encoding="utf-8")
            self._write_brief(script, next_step=f'python -m pipeline.sideplot --script "{script}"', with_digest=True)
            marked = self._build_existing(script, with_brief)
            plain = self._build_existing(without / "script.txt", without)

            marked_pkg = json.loads(marked.package_path.read_text(encoding="utf-8"))
            plain_pkg = json.loads(plain.package_path.read_text(encoding="utf-8"))
        self.assertIs(marked_pkg["intent"]["fiction"], True)
        self.assertIs(plain_pkg["intent"]["fiction"], False)
        # Intent is part of the planned copy that feeds _apply_overrides'
        # fingerprint, so inferred and undeclared builds cannot share a cache.
        self.assertNotEqual(marked_pkg["metadata"], plain_pkg["metadata"])

    def test_intent_survives_metadata_overrides_into_metadata_txt(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            script = folder / "script.txt"
            script.write_text(self.CRIME_SCRIPT, encoding="utf-8")
            replacement = {
                "youtube_description": "A rewritten description with no label.",
                "instagram_caption": "A rewritten caption with no label.",
            }
            built = self._build_existing(script, folder, fiction=True, overrides={"metadata": replacement})
            package, report = self._ints(built)

        self.assertIs(report["fiction"], True)
        self.assertIs(package["intent"]["fiction"], True)
        for key in replacement:
            self.assertNotIn("A work of fiction.", package["metadata"][key])

        payload = _metadata_payload(package)
        self.assertIs(payload["fiction"], True)
        text = build_metadata_txt(payload)
        for title, next_title in (("DESCRIPTION", "TAGS"), ("CAPTION", "HASHTAGS")):
            block = text[text.index(title + "\n"): text.index(next_title + "\n")]
            self.assertEqual(block.count("A work of fiction."), 1, title)

    def test_runner_metadata_to_upload_keeps_disclosure_and_manifest_credits(self):
        from pipeline.sideplot_upload import publish_upload

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            folder = base / "build"
            folder.mkdir()
            script = folder / "script.txt"
            script.write_text(self.CRIME_SCRIPT, encoding="utf-8")
            built = self._build_existing(script, folder, fiction=True)
            package = json.loads(built.package_path.read_text(encoding="utf-8"))

            run = base / "run"
            run.mkdir()
            (run / "master.mp4").write_bytes(b"fake-mp4")
            (run / "cover.jpg").write_bytes(b"fake-jpg")
            (run / "metadata.json").write_text(
                json.dumps(_metadata_payload(package)), encoding="utf-8"
            )
            from tests.test_sideplot_upload import _write_passing_qa_report

            long_url = "https://example.com/" + ("b" * 240) + ".jpg"
            (run / "asset_manifest.json").write_text(
                json.dumps(
                    {
                        "assets": [
                            {
                                "id": "visual_01",
                                "type": "image",
                                "role": "illustrative",
                                "license": "CC BY 4.0",
                                "author": "Jane Doe",
                                "source_url": long_url,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            _write_passing_qa_report(run)  # evidence must cover every shipped file, manifest included
            upload = publish_upload(run, base / "Videos")
            text = (upload / "metadata.txt").read_text(encoding="utf-8")

            self.assertIn("A work of fiction.", text)
            self.assertIn("Jane Doe", text)
            self.assertIn(long_url, text)
            self.assertIn("Visuals are illustrative.", text)
            self.assertEqual(sorted(p.name for p in upload.iterdir()), ["cover.jpg", "master.mp4", "metadata.txt"])

    def test_legacy_factual_package_keeps_its_copy_untouched(self):
        package = {
            "content_id": "legacy",
            "topic": "A strange signal",
            "platforms": ["youtube_shorts", "instagram_reels"],
            "metadata": {
                "youtube_description": "A factual signal report.",
                "instagram_caption": "A factual signal.",
            },
            "sources": [{"title": "Reference", "url": "https://example.com/reference"}],
        }
        payload = _metadata_payload(package)
        self.assertNotIn("fiction", payload)
        for value in payload["platforms"].values():
            self.assertEqual(value["youtube_description"], "A factual signal report.")
            self.assertEqual(value["instagram_caption"], "A factual signal.")


class RendererCueForwardingTests(unittest.TestCase):
    """The analytics snapshot must be one object from plan through renderer.

    ``build_from_script`` annotates the plan with ``cues`` and records that
    evidence in the report, but the renderer consumes its own snapshot. Passing
    a different (or freshly reloaded) snapshot to ``run_sideplot`` lets the plan
    and the finished video describe different analytics, which is the bug these
    tests pin down.
    """

    def _render(self, folder: Path, **build_kwargs):
        script = folder / "script.txt"
        script.write_text(SCRIPT, encoding="utf-8")
        provider = _FixtureProvider(folder)
        output = folder / "rendered"

        def fake_run_sideplot(package_path, **kwargs):
            output.mkdir(parents=True, exist_ok=True)
            return output

        with patch("pipeline.sideplot_assets._materialise", side_effect=_materialise), patch(
            "pipeline.sideplot_build.search_authentic_audio", return_value=[]
        ), patch("pipeline.sideplot_build.run_sideplot", side_effect=fake_run_sideplot) as runner:
            result = build_from_script(
                script,
                output_root=folder / "runs",
                topic="UVB-76 / The Buzzer",
                providers=[provider],
                dry_run=False,
                **build_kwargs,
            )
        return result, runner

    @pytest.mark.ffmpeg
    def test_exact_cues_object_is_forwarded_to_run_sideplot(self):
        from pipeline.sideplot_feedback import unavailable

        cues = unavailable("regression fixture", status="disabled")
        with tempfile.TemporaryDirectory() as raw:
            _result, runner = self._render(Path(raw), cues=cues)

        runner.assert_called_once()
        self.assertIs(
            runner.call_args.kwargs["cues"],
            cues,
            "run_sideplot must receive the very same cues object, not a reloaded snapshot",
        )

    @pytest.mark.ffmpeg
    def test_build_without_cues_still_reaches_the_renderer(self):
        """Callers that predate the cues argument keep working unchanged."""
        with tempfile.TemporaryDirectory() as raw:
            _result, runner = self._render(Path(raw))

        runner.assert_called_once()
        self.assertIsNone(runner.call_args.kwargs["cues"])


if __name__ == "__main__":
    unittest.main()
