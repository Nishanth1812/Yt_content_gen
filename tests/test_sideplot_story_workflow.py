"""Mocked tests for the Sideplot story-workflow planning link.

No network, no credentials, no quota: every test injects a fake generator
and synthetic evidence files. The rules under test are the safety rules —
private analytics never reach a model prompt, stale/thin/missing data fails
safe with labelled caveats, at most one bounded revision through the same
injected generator (no paid fallback), and outputs the existing
``python -m pipeline.sideplot --fiction --script`` build accepts.
"""

import hashlib
import io
import json
import re
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.sideplot_story_workflow import (
    BRIEF_FILENAME,
    SCRIPT_FILENAME,
    SCRIPT_SHA256_FIELD,
    SCHEMA,
    NicheSummary,
    StoryRequest,
    build_prompt,
    create_story,
    estimate_seconds,
    fallback_draft,
    _is_full_prompt_topic,
    _narration_sentences,
    load_analytics_cues,
    load_niche_research,
    main,
    parse_model_draft,
    public_research_insights,
    review_notes,
    safe_editorial_cues,
    validate_draft,
)

NOW = datetime(2026, 11, 14, 12, 0, 0, tzinfo=timezone.utc)
TODAY = date(2026, 11, 14)


def _research_report(*, videos=None, status="ready", schema="sideplot_niche_research/v1"):
    videos = videos if videos is not None else [
        {
            "video_id": "PRIVATE-ID-XYZ123",
            "url": "https://www.youtube.com/watch?v=PRIVATE-ID-XYZ123",
            "title": "COPY THIS STORY WHOLESALE",
            "channel_id": "UCprivate",
            "channel_title": "Private Channel",
            "published_at": "2026-10-30T00:00:00Z",
            "duration_seconds": 47,
            "view_count": 91000,
            "like_count": 900,
            "comment_count": 120,
            "hidden_statistics": False,
            "query": "lighthouse keeper",
            "search_rank": 1,
            "source": "youtube_data_api_v3",
            "fetched_at": "2026-11-14T00:00:00Z",
        }
    ]
    return {
        "schema": schema,
        "generated_at": "2026-11-14T00:00:00Z",
        "status": status,
        "input": {"queries": ["lighthouse keeper"], "window_days": 90},
        "sample_window": {
            "published_after": "2026-08-16T00:00:00Z",
            "published_before": "2026-11-14T00:00:00Z",
            "window_days": 90,
        },
        "videos": videos,
        "evidence": [
            {
                "query": "lighthouse keeper",
                "videos_sampled": len(videos),
                "sample_window": {
                    "published_after": "2026-08-16T00:00:00Z",
                    "published_before": "2026-11-14T00:00:00Z",
                    "window_days": 90,
                },
                "duration_seconds": {"min": 40, "median": 47.0, "max": 59},
                "view_count": {"min": 1000, "median": 91000.0, "max": 250000},
                "like_count": {"min": 10, "median": 900.0, "max": 5000},
                "comment_count": {"min": 1, "median": 120.0, "max": 800},
                "videos_with_hidden_statistics": 0,
                "published_range": {"oldest": "2026-08-20T00:00:00Z", "newest": "2026-10-30T00:00:00Z"},
                "notes": "Descriptive statistics only.",
            }
        ],
        "caveats": ["search.list returns a ranked subset, not a random sample."],
        "sources": [{"name": "YouTube Data API v3 search.list", "accessed_at": "2026-11-14T00:00:00Z", "public_only": True}],
        "errors": [],
    }


def _analytics_report(*, count=6, refreshed="2026-11-13", relative=(0.72, 0.65, 0.28)):
    targets = (0.10, 0.50, 0.90)
    videos = []
    for index in range(count):
        videos.append({
            "title": f"PRIVATE TITLE {index}",
            "videoId": f"PRIVATE-ID-{index}",
            "views": 1500 + index,
            "ageDaysAtAsOf": 40 + index,
            "retentionRefreshedAt": refreshed,
            "retentionCurve": [
                {"elapsedVideoTimeRatio": target,
                 "relativeRetentionPerformance": value,
                 "audienceWatchRatio": ratio}
                for target, value, ratio in zip(targets, relative, (1.2, 0.8, 0.4))
            ],
        })
    return {
        "asOfDate": "2026-11-13",
        "retentionRefresh": {"refreshedAt": refreshed},
        "videos": videos,
    }


def _write(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


MODEL_JSON = json.dumps({
    "title": "The Keeper Who Never Left",
    "hook": "The lighthouse keeper never left the light on.",
    "turn": "Twenty-three years of logs, and every entry ends mid-sentence.",
    "payoff": "The last page is written in his hand — dated tomorrow.",
    "emotional_core": "grief that refuses to let go of its post",
    "narration": (
        "The lighthouse keeper never left the light on.\n"
        "Twenty-three years of logs, every entry ending mid-sentence.\n"
        "The relief boat found his kettle still warm, his chair facing the water.\n"
        "Every logbook ends the same way. And the last page is dated tomorrow."
    ),
    "visual_plan": [
        {"beat": "hook", "direction": "A lighthouse lamp room, beam sweeping an empty black sea.", "kind": "realistic"},
        {"beat": "turn", "direction": "Close-up on a stack of water-swollen logbooks, open to truncated lines.", "kind": "illustrative"},
        {"beat": "payoff", "direction": "A page turning in a draught; the final line comes into focus.", "kind": "illustrative"},
    ],
    "captions_tracks": 1,
})


class NicheResearchLoadingTests(unittest.TestCase):
    def test_fresh_report_yields_aggregate_insights(self):
        with TemporaryDirectory() as folder:
            path = _write(Path(folder) / "research.json", _research_report())
            summary = load_niche_research(path, today=TODAY)
            insights = public_research_insights(summary)

        self.assertEqual(summary.status, "ready")
        self.assertEqual(summary.videos_sampled, 1)
        self.assertIn("lighthouse keeper", summary.queries)
        self.assertTrue(any("median duration 47s" in item for item in insights))
        self.assertTrue(any("not a random draw" in item for item in insights))
        # The sampled videos' private-to-the-report fields are never carried.
        self.assertNotIn("PRIVATE-ID-XYZ123", json.dumps(summary.__dict__, default=str))

    def test_missing_malformed_and_wrong_schema_fail_safe(self):
        with TemporaryDirectory() as folder:
            missing = load_niche_research(Path(folder) / "nope.json")
            bad = Path(folder) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            malformed = load_niche_research(bad)
            wrong = _write(Path(folder) / "wrong.json", _research_report(schema="other/v9"))
            unsupported = load_niche_research(wrong)
            not_object = Path(folder) / "list.json"
            not_object.write_text("[1, 2]", encoding="utf-8")
            list_report = load_niche_research(not_object)

        for summary, status in ((missing, "missing"), (malformed, "malformed"),
                                (unsupported, "unsupported_schema"), (list_report, "malformed")):
            self.assertEqual(summary.status, status)
            self.assertTrue(summary.caveats, status)
            self.assertEqual(public_research_insights(summary), ("No usable public niche evidence; treat the topic as unresearched.",))

    def test_partial_report_keeps_caveats_and_flags_partial(self):
        with TemporaryDirectory() as folder:
            path = _write(Path(folder) / "research.json", _research_report(status="partial"))
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             research_path=path, output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
        self.assertEqual(brief["research"]["status"], "partial")
        self.assertTrue(any("partial" in c.lower() for c in brief["caveats"]))

    def test_no_supplied_research_labels_draft_as_unresearched(self):
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
        self.assertEqual(brief["research"]["status"], "not_supplied")
        self.assertTrue(any("unresearched" in c for c in brief["caveats"]))


class AnalyticsSafetyTests(unittest.TestCase):
    def _cues(self, folder, report=None):
        path = Path(folder) / "report.json"
        if report is not None:
            _write(path, report)
        return load_analytics_cues(path, today=TODAY)

    def test_fresh_usable_sample_yields_generic_number_free_cue(self):
        with TemporaryDirectory() as folder:
            cues = self._cues(folder, _analytics_report())
        cues_used, note = safe_editorial_cues(cues.evidence)
        self.assertTrue(cues.evidence.usable)
        self.assertEqual(len(cues_used), 1)
        joined = " ".join(cues_used) + " " + note
        for private_token in ("1506", "private title", "PRIVATE TITLE", "PRIVATE-ID", "relativeRetentionPerformance", "0.28", "10%", "50%"):
            self.assertNotIn(private_token, joined)

    def test_usable_sample_weakest_10pct_suggests_hook_cue(self):
        with TemporaryDirectory() as folder:
            report = _analytics_report(relative=(0.28, 0.65, 0.72))
            cues = self._cues(folder, report)
        cues_used, _ = safe_editorial_cues(cues.evidence)
        self.assertTrue(cues.evidence.usable)
        self.assertEqual(cues.evidence.weakest, "10%")
        self.assertTrue(any("opening" in c.lower() or "hook" in c.lower() for c in cues_used))

    def test_usable_sample_weakest_50pct_suggests_earlier_turn_cue(self):
        with TemporaryDirectory() as folder:
            report = _analytics_report(relative=(0.9, 0.3, 0.8))
            cues = self._cues(folder, report)
        cues_used, _ = safe_editorial_cues(cues.evidence)
        self.assertTrue(cues.evidence.usable)
        self.assertEqual(cues.evidence.weakest, "50%")
        self.assertTrue(any("turn" in c.lower() for c in cues_used))

    def test_prompt_never_contains_private_analytics_or_researched_titles(self):
        with TemporaryDirectory() as folder:
            research = _write(Path(folder) / "research.json", _research_report())
            analytics = _write(Path(folder) / "report.json", _analytics_report())
            cues = load_analytics_cues(analytics, today=TODAY)
            cues_used, note = safe_editorial_cues(cues.evidence)
            niche = load_niche_research(research, today=TODAY)
            request = StoryRequest(topic="the lighthouse keeper", genre="mystery",
                                   research_path=research, analytics_path=analytics).normalized()
            prompt = build_prompt(request, niche, cues_used, note)

        for forbidden in (
            "PRIVATE TITLE", "PRIVATE-ID", "relativeRetentionPerformance",
            "1506", "watchRatio", "COPY THIS STORY", "UCprivate",
            "0.72", "0.65", "0.28", "1.2",
        ):
            self.assertNotIn(forbidden, prompt, forbidden)
        self.assertIn("lighthouse keeper", prompt)
        self.assertIn("Original", prompt)

    def test_stale_thin_missing_and_malformed_analytics_fail_safe(self):
        with TemporaryDirectory() as folder:
            small = self._cues(folder, _analytics_report(count=4))
            stale = self._cues(folder, _analytics_report(refreshed="2026-10-01"))
            old_snapshot = _analytics_report()
            old_snapshot["asOfDate"] = "2026-09-01"
            stale_snapshot = self._cues(folder, old_snapshot)
            report_path = Path(folder) / "report.json"
            report_path.write_text("not json", encoding="utf-8")
            malformed = load_analytics_cues(report_path, today=TODAY)
            missing = load_analytics_cues(Path(folder) / "missing.json", today=TODAY)

        for cues in (small, stale, stale_snapshot, malformed, missing):
            cues_used, note = safe_editorial_cues(cues.evidence)
            self.assertEqual(cues_used, ())
            self.assertIn("No usable analytics cue", note)

    def test_analytics_note_does_not_leak_identifiers_when_unusable(self):
        with TemporaryDirectory() as folder:
            cues = self._cues(folder, _analytics_report(count=4))
        _, note = safe_editorial_cues(cues.evidence)
        for forbidden in ("PRIVATE-ID", "PRIVATE TITLE", "1500"):
            self.assertNotIn(forbidden, note)


class DeterministicFallbackTests(unittest.TestCase):
    def test_fallback_is_deterministic_and_validates(self):
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        draft_a = fallback_draft(request)
        draft_b = fallback_draft(request)
        self.assertEqual(draft_a, draft_b)
        self.assertEqual(validate_draft(draft_a, request), ())

    def test_no_provider_by_default_makes_zero_model_calls(self):
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
        self.assertEqual(result.generation_calls, 0)
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.draft_source, "deterministic_template")

    def test_fallback_narration_is_within_twenty_to_twenty_five_seconds(self):
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        seconds = estimate_seconds(fallback_draft(request)["narration"])
        self.assertGreaterEqual(seconds, 15.0)
        self.assertLessEqual(seconds, 27.0)

    def test_require_model_without_generator_fails_explicitly(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=out, require_model=True),
                today=TODAY, now=NOW,
            )
            self.assertFalse((out / SCRIPT_FILENAME).exists())
        self.assertEqual(result.status, "model_failed")
        self.assertEqual(result.generation_calls, 0)


class GeneratedDraftTests(unittest.TestCase):
    def test_generator_called_exactly_once_and_output_written(self):
        calls = []

        def fake_generator(prompt):
            calls.append(prompt)
            return MODEL_JSON

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=Path(folder) / "out"),
                generator=fake_generator, today=TODAY, now=NOW,
            )
            script = result.script_path.read_text(encoding="utf-8")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.generation_calls, 1)
        self.assertEqual(result.status, "ready")
        self.assertIn("lighthouse keeper never left", script)
        self.assertEqual(calls[0].count("PRIVATE"), 0)

    def test_generator_failure_falls_back_to_template_and_labels_it(self):
        def broken(prompt):
            return "not json at all"

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=Path(folder) / "out"),
                generator=broken, today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
        self.assertEqual(result.generation_calls, 1)
        self.assertTrue(result.draft_source.startswith("deterministic_fallback_after_model_error"))
        self.assertTrue(any("generator failed" in c for c in result.caveats))

    def test_generator_failure_with_require_model_fails_without_fallback(self):
        def broken(prompt):
            raise RuntimeError("provider exploded with key=SECRET")

        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=out, require_model=True),
                generator=broken, today=TODAY, now=NOW,
            )
            self.assertFalse((out / SCRIPT_FILENAME).exists())
        self.assertEqual(result.status, "model_failed")
        self.assertEqual(result.generation_calls, 1)
        self.assertNotIn("SECRET", " ".join(result.caveats))

    def test_unparseable_model_output_with_require_model_fails(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=out, require_model=True),
                generator=lambda prompt: "sure! here is your story", today=TODAY, now=NOW,
            )
            self.assertFalse((out / SCRIPT_FILENAME).exists())
        self.assertEqual(result.status, "model_failed")

    def test_model_output_with_fences_is_accepted(self):
        fenced = "```json\n" + MODEL_JSON + "\n```"
        draft = parse_model_draft(fenced)
        self.assertEqual(draft["captions_tracks"], 1)
        self.assertEqual(len(draft["visual_plan"]), 3)


class ValidationTests(unittest.TestCase):
    def _request(self):
        return StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()

    def test_short_narration_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["narration"] = "Too short."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("words" in p or "estimated" in p for p in problems))

    def test_overlong_narration_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["narration"] = "word " * 200
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("estimated" in p for p in problems))

    def test_missing_arc_fields_are_flagged(self):
        draft = fallback_draft(self._request())
        draft["payoff"] = ""
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("payoff" in p for p in problems))

    def test_sensational_claim_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["narration"] = draft["narration"] + " Scientists are baffled by the lighthouse keeper."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("baffled" in p for p in problems))

    def test_fake_footage_claim_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["visual_plan"][0]["direction"] = "Actual footage of the lighthouse at night."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("footage" in p for p in problems))

    def test_invalid_draft_is_written_but_marked_and_exits_nonzero(self):
        def weak(prompt):
            return json.dumps({
                "title": "Weak", "hook": "A door creaked.", "turn": "It opened.",
                "payoff": "It opened inwards.", "emotional_core": "dread",
                "narration": "Short.",
                "visual_plan": [
                    {"beat": "hook", "direction": "A doorway.", "kind": "realistic"},
                    {"beat": "turn", "direction": "A hallway.", "kind": "realistic"},
                    {"beat": "payoff", "direction": "A figure.", "kind": "illustrative"},
                ],
                "captions_tracks": 1,
            })

        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=out),
                generator=weak, today=TODAY, now=NOW,
            )
            brief = json.loads((out / BRIEF_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(result.status, "invalid")
        self.assertFalse(brief["validation"]["ok"])
        self.assertTrue(brief["validation"]["problems"])


class OutputContractTests(unittest.TestCase):
    def test_script_file_is_narration_only_and_brief_carries_provenance(self):
        with TemporaryDirectory() as folder:
            research = _write(Path(folder) / "research.json", _research_report())
            analytics = _write(Path(folder) / "report.json", _analytics_report())
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             research_path=research, analytics_path=analytics,
                             output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            script = result.script_path.read_text(encoding="utf-8")
            brief = json.loads((result.brief_path).read_text(encoding="utf-8"))

        self.assertEqual(result.script_path.name, SCRIPT_FILENAME)
        self.assertNotIn("hook:", script.lower())
        self.assertNotIn("visual_plan", script)
        self.assertEqual(brief["schema"], SCHEMA)
        self.assertEqual(brief["constraints"]["captions_tracks"], 1)
        self.assertEqual(brief["constraints"]["duration_seconds"], [20, 25])
        self.assertTrue(brief["research"]["local_provenance"])
        self.assertEqual(brief["research"]["path"], str(research))
        self.assertTrue(brief["analytics"]["private"])
        self.assertIn("python -m pipeline.sideplot --fiction --script", brief["next_step"])
        # Provenance files stay local; the brief never ships to a model.
        self.assertNotIn("PRIVATE TITLE", json.dumps(brief))

    def test_brief_binds_fiction_intent_to_exact_script_bytes(self):
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery",
                             output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            script_bytes = result.script_path.read_bytes()
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))

        self.assertIs(brief["intent"]["fiction"], True)
        self.assertEqual(brief[SCRIPT_SHA256_FIELD], hashlib.sha256(script_bytes).hexdigest())
        # Exact bytes: LF only (no Windows text-mode translation), trailing
        # newline, and a digest that changes if even one byte changes.
        self.assertTrue(script_bytes.endswith(b"\n"))
        self.assertNotIn(b"\r", script_bytes)
        self.assertNotEqual(
            brief[SCRIPT_SHA256_FIELD],
            hashlib.sha256(script_bytes + b" ").hexdigest(),
        )

    def test_existing_script_is_not_overwritten_and_no_work_happens(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            (out / SCRIPT_FILENAME).write_text("keep me\n", encoding="utf-8")
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=out),
                generator=lambda p: self.fail("generator must not run"),
                today=TODAY, now=NOW,
            )
            self.assertEqual((out / SCRIPT_FILENAME).read_text(encoding="utf-8"), "keep me\n")
        self.assertEqual(result.status, "exists")
        self.assertEqual(result.generation_calls, 0)

    def test_topic_is_required(self):
        with self.assertRaises(ValueError):
            StoryRequest(topic="   ").normalized()

    def test_target_seconds_is_clamped_to_twenty_to_twenty_five(self):
        self.assertEqual(StoryRequest(topic="x", target_seconds=10).normalized().target_seconds, 20)
        self.assertEqual(StoryRequest(topic="x", target_seconds=99).normalized().target_seconds, 25)


class FutureOutputImprovementTests(unittest.TestCase):
    """The brief must teach better openings and variety without leaking data."""

    def test_prompt_opens_on_a_concrete_visualizable_anomaly_and_keeps_the_arc(self):
        request = StoryRequest(topic="the lighthouse keeper", genre="surreal").normalized()
        prompt = build_prompt(request, NicheSummary(status="not_supplied", path=None), (), "No analytics cue.")
        self.assertIn("visualizable anomaly", prompt)
        self.assertIn("hook", prompt.lower())
        self.assertIn("turn", prompt.lower())
        self.assertIn("payoff", prompt.lower())
        self.assertIn("surreal", prompt)  # the editor's genre, not a forced genre
        self.assertNotIn("noir lighthouse", prompt)

    def test_fallback_hook_opens_on_a_visualizable_detail(self):
        request = StoryRequest(topic="the lighthouse keeper").normalized()
        draft = fallback_draft(request)
        self.assertIn("the lighthouse keeper", draft["hook"].lower())
        # A showable detail: a number or a concrete object, never just a mood.
        self.assertTrue(
            re.search(r"\d|door|photograph|key|call", draft["hook"], re.IGNORECASE),
            draft["hook"],
        )
        self.assertEqual(draft["narration"].splitlines()[0], draft["hook"])
        self.assertEqual(validate_draft(draft, request), ())

    def test_stale_niche_research_is_downgraded_and_not_used_as_evidence(self):
        with TemporaryDirectory() as folder:
            report = _research_report()
            report["generated_at"] = f"{(TODAY - timedelta(days=60)).isoformat()}T00:00:00Z"
            path = _write(Path(folder) / "research.json", report)
            summary = load_niche_research(path, today=TODAY)
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", research_path=path,
                             output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))

        self.assertEqual(summary.status, "stale")
        self.assertTrue(any("stale" in item.lower() for item in summary.caveats))
        self.assertIn("No usable public niche evidence", public_research_insights(summary)[0])
        self.assertEqual(brief["research"]["status"], "stale")


class StyleValidationTests(unittest.TestCase):
    """Style-guide rules the prompt states but the validator must also enforce."""

    def _request(self):
        return StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()

    def test_clean_fallback_has_no_style_problems(self):
        # Guards against the new rules becoming false positives.
        self.assertEqual(validate_draft(fallback_draft(self._request()), self._request()), ())

    def test_narrated_call_to_action_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["narration"] = draft["narration"] + "\nSubscribe for more."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("call to action" in p.lower() for p in problems), problems)

    def test_call_to_action_in_the_spoken_payoff_is_flagged(self):
        draft = fallback_draft(self._request())
        draft["payoff"] = "Follow me for more stories."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("call to action" in p.lower() for p in problems), problems)

    def test_hook_must_actually_open_the_narration(self):
        draft = fallback_draft(self._request())
        draft["hook"] = "A clock stopped at midnight."
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("open on the hook" in p for p in problems), problems)

    def test_rhetorical_question_hook_is_flagged(self):
        draft = fallback_draft(self._request())
        question = "Who left the door open?"
        draft["hook"] = question
        draft["narration"] = question + "\n" + "\n".join(
            draft["narration"].splitlines()[1:]
        )
        problems = validate_draft(draft, self._request())
        self.assertTrue(any("rhetorical" in p.lower() for p in problems), problems)

    def test_equivalent_hook_paraphrase_is_not_rejected(self):
        # The literal substring/prefix check used to reject this: same concrete
        # detail, different function words and verbs ("each"/"every",
        # "starts"/"begins"). Content-word overlap accepts the paraphrase.
        draft = fallback_draft(self._request())
        draft["hook"] = "Every account of the lighthouse keeper begins with the same open door."
        draft["narration"] = "\n".join([
            "Each account of the lighthouse keeper starts with the same open door.",
            *draft["narration"].splitlines()[1:],
        ])
        self.assertEqual(validate_draft(draft, self._request()), ())

    def test_hook_mismatch_message_does_not_claim_semantic_certainty(self):
        draft = fallback_draft(self._request())
        draft["hook"] = "A clock stopped at midnight."
        problems = validate_draft(draft, self._request())
        hook_problem = next(p for p in problems if "open on the hook" in p)
        self.assertIn("lexical", hook_problem)
        self.assertIn("confirm on review", hook_problem)

    def test_noir_dont_forget_to_dialogue_is_not_a_call_to_action(self):
        # "Don't forget to lock the door" is story dialogue, not a promo.
        draft = fallback_draft(self._request())
        draft["narration"] = draft["narration"].replace(
            "They change the subject. They lock the door.",
            "They change the subject. Don't forget to lock the door. She said it twice.",
        )
        problems = validate_draft(draft, self._request())
        self.assertFalse(any("call to action" in p.lower() for p in problems), problems)

    def test_common_promotional_phrases_are_flagged(self):
        for phrase in (
            "Follow the channel for more stories.",
            "The link in the description has the full story.",
            "Thanks for watching.",
        ):
            with self.subTest(phrase=phrase):
                draft = fallback_draft(self._request())
                draft["narration"] = draft["narration"] + "\n" + phrase
                problems = validate_draft(draft, self._request())
                self.assertTrue(
                    any("call to action" in p.lower() for p in problems), problems
                )


class NextStepHandoffTests(unittest.TestCase):
    """The brief and the CLI must hand off the same copy-ready build command."""

    def test_next_step_declares_fiction_and_quotes_a_spaced_path(self):
        with TemporaryDirectory(prefix="yt path with spaces ") as folder:
            out = Path(folder) / "out dir with spaces"
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", genre="mystery", output_dir=out),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))

        expected = f'python -m pipeline.sideplot --fiction --script "{out / SCRIPT_FILENAME}"'
        self.assertEqual(brief["next_step"], expected)
        self.assertIs(brief["intent"]["fiction"], True)

    def test_cli_normal_flow_prints_the_same_quoted_fiction_command(self):
        with TemporaryDirectory(prefix="yt path with spaces ") as folder:
            out = Path(folder) / "out dir with spaces"
            captured = io.StringIO()
            with redirect_stdout(captured):
                code = main(["--topic", "the lighthouse keeper", "--output-dir", str(out)])
            printed = captured.getvalue()
            brief = json.loads((out / BRIEF_FILENAME).read_text(encoding="utf-8"))

        expected = f'python -m pipeline.sideplot --fiction --script "{out / SCRIPT_FILENAME}"'
        self.assertEqual(code, 0, printed)
        self.assertIn("Script: ", printed)
        self.assertIn("Brief:  ", printed)
        self.assertIn(f"Next step (not run): {expected}", printed)
        self.assertEqual(brief["next_step"], expected)


class FallbackCraftTests(unittest.TestCase):
    """The local scaffold is a real story, not one repeated template."""

    TOPICS = (
        "the lighthouse keeper", "a motel room", "the ninth step",
        "the lost sock", "the archive door", "the old photograph",
        "the cut phone line", "a quiet street", "the night desk",
        "the brass key", "the empty chair", "a second footprint",
    )

    def test_every_template_validates_and_is_repeatable(self):
        for topic in self.TOPICS:
            with self.subTest(topic=topic):
                request = StoryRequest(topic=topic).normalized()
                draft = fallback_draft(request)
                self.assertEqual(draft, fallback_draft(request))
                self.assertEqual(validate_draft(draft, request), ())
                self.assertEqual(review_notes(draft, request), ())
                self.assertIn(topic, draft["hook"])
                seconds = estimate_seconds(draft["narration"])
                self.assertGreaterEqual(seconds, 19.0)
                self.assertLessEqual(seconds, 25.0)

    def test_unrelated_topics_do_not_share_one_beat_shape(self):
        shapes = {
            fallback_draft(StoryRequest(topic=topic).normalized())["hook"]
            .replace(topic, "{topic}")
            for topic in self.TOPICS
        }
        self.assertGreater(len(shapes), 1, shapes)

    def test_fallback_lands_a_declarative_earned_ending(self):
        for topic in self.TOPICS:
            with self.subTest(topic=topic):
                draft = fallback_draft(StoryRequest(topic=topic).normalized())
                self.assertFalse(str(draft["payoff"]).rstrip().endswith("?"))
                last_line = draft["narration"].splitlines()[-1]
                self.assertFalse(last_line.rstrip().endswith("?"))

    def test_fallback_dialogue_is_tagged_for_one_narrator(self):
        draft = fallback_draft(StoryRequest(topic="a motel room").normalized())
        self.assertIn("She said,", draft["narration"])
        self.assertEqual(review_notes(draft, StoryRequest(topic="a motel room").normalized()), ())

    def test_topic_is_cleaned_and_carried_into_a_later_beat(self):
        for topic in (
            "the lighthouse keeper",
            "a motel room",
            "vanishing lighthouse keepers",
            "old radio tower.",
            "  a   quiet   street  ",
        ):
            with self.subTest(topic=topic):
                request = StoryRequest(topic=topic).normalized()
                draft = fallback_draft(request)
                clean = re.sub(r"\s+", " ", topic).strip().rstrip(".,;:!?")
                label = re.sub(r"^(?:the|a|an)\s+", "", clean, flags=re.IGNORECASE)
                lines = draft["narration"].splitlines()
                self.assertIn(clean, draft["hook"])
                self.assertIn(clean, lines[0])
                self.assertTrue(
                    any(clean in line or label in line for line in lines[1:]),
                    f"topic absent from later beats: {draft['narration']}",
                )
                # Grammar artefacts from raw token substitution must not appear.
                self.assertNotIn("  ", draft["narration"])
                self.assertNotIn("the the", draft["narration"].lower())
                self.assertNotIn("a the", draft["narration"].lower())
                self.assertNotIn(" .", draft["narration"])
                self.assertEqual(validate_draft(draft, request), ())
                self.assertEqual(review_notes(draft, request), ())


class CraftReviewTests(unittest.TestCase):
    """Advisories flag bad habits without hard-failing valid creative choices."""

    def _request(self):
        return StoryRequest(topic="a motel room").normalized()

    def test_worn_phrase_is_an_advisory_not_a_hard_failure(self):
        draft = fallback_draft(self._request())
        draft["title"] = "The story nobody tells about a motel room"
        self.assertEqual(validate_draft(draft, self._request()), ())
        notes = review_notes(draft, self._request())
        self.assertTrue(any("Worn phrase" in note for note in notes), notes)

    def test_question_payoff_is_an_advisory_not_a_hard_failure(self):
        draft = fallback_draft(self._request())
        draft["payoff"] = "But who opened it?"
        self.assertEqual(validate_draft(draft, self._request()), ())
        notes = review_notes(draft, self._request())
        self.assertTrue(any("Payoff is a question" in note for note in notes), notes)

    def test_unattributed_dialogue_is_an_advisory(self):
        draft = fallback_draft(self._request())
        lines = draft["narration"].splitlines()
        lines[2] = "'That picture was added last week.'"
        draft["narration"] = "\n".join(lines)
        self.assertEqual(validate_draft(draft, self._request()), ())
        notes = review_notes(draft, self._request())
        self.assertTrue(any("speaker tags" in note for note in notes), notes)

    def test_scene_cue_in_the_script_is_a_hard_failure(self):
        for cue in ("[door slams]", "(whispering)", "*beat*"):
            with self.subTest(cue=cue):
                draft = fallback_draft(self._request())
                draft["narration"] = draft["narration"].replace(
                    "The date stamp reads 1987.", f"{cue} The date stamp reads 1987."
                )
                problems = validate_draft(draft, self._request())
                self.assertTrue(any("stage direction" in p or "asterisk" in p for p in problems), problems)

    def test_repeated_sentence_is_an_advisory_not_a_hard_failure(self):
        draft = fallback_draft(self._request())
        lines = draft["narration"].splitlines()
        lines[3] = lines[4]
        draft["narration"] = "\n".join(lines)
        self.assertEqual(validate_draft(draft, self._request()), ())
        notes = review_notes(draft, self._request())
        self.assertTrue(any("repeats a sentence" in note for note in notes), notes)

    def test_prompt_teaches_craft_and_names_worn_phrases(self):
        request = StoryRequest(topic="a motel room", genre="surreal").normalized()
        prompt = build_prompt(request, NicheSummary(status="not_supplied", path=None), (), "No analytics cue.")
        for expected in (
            "STORY CRAFT", "EARNED", "single narrator", "Name a person",
            "scene cues", "every account of", "you start to understand why",
        ):
            self.assertIn(expected, prompt)

    def test_brief_carries_advisories_without_failing(self):
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="a motel room", output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
        self.assertEqual(result.status, "ready")
        self.assertTrue(brief["validation"]["ok"])
        self.assertEqual(brief["validation"]["advisories"], list(result.review_advisories))


class FullPromptTopicTests(unittest.TestCase):
    """Real, full-sentence topics must fit the budget or be flagged, never silently gutted."""

    HOTEL = "a hotel night clerk and a guest who asks for a room that burned down years ago"
    BOOKSTORE = "a bookstore owner who finds a return slip for a book published next year"

    def test_full_prompt_fallback_fits_budget_and_does_not_repeat_the_topic(self):
        for topic in (self.HOTEL, self.BOOKSTORE):
            with self.subTest(topic=topic):
                request = StoryRequest(topic=topic).normalized()
                self.assertTrue(_is_full_prompt_topic(topic))
                draft = fallback_draft(request)
                seconds = estimate_seconds(draft["narration"])
                self.assertGreaterEqual(seconds, 19.0)
                self.assertLessEqual(seconds, 25.0)
                self.assertNotIn(topic, draft["narration"])
                self.assertIn(topic, draft["title"])
                self.assertTrue(draft["_full_prompt_topic"])
                problems = validate_draft(draft, request)
                self.assertTrue(any("full prompt" in p.lower() for p in problems), problems)

    def test_full_prompt_details_are_flagged_not_silently_replaced(self):
        for topic, details in ((self.HOTEL, ("burned", "guest")),
                               (self.BOOKSTORE, ("return slip", "next year"))):
            with self.subTest(topic=topic):
                request = StoryRequest(topic=topic).normalized()
                draft = fallback_draft(request)
                for detail in details:
                    self.assertNotIn(detail, draft["narration"].lower(), detail)
                problems = validate_draft(draft, request)
                self.assertTrue(any("does NOT retell" in p for p in problems), problems)

    def test_create_story_full_prompt_is_invalid_not_ready_and_makes_no_model_call(self):
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic=self.HOTEL, output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
            script = result.script_path.read_text(encoding="utf-8")
        self.assertEqual(result.generation_calls, 0)
        self.assertEqual(result.status, "invalid")
        self.assertFalse(brief["validation"]["ok"])
        self.assertTrue(any("full prompt" in p.lower() for p in brief["validation"]["problems"]))
        self.assertTrue(any("full prompt" in c.lower() for c in brief["caveats"]))
        self.assertEqual(brief["topic"], self.HOTEL)
        self.assertIn(self.HOTEL, brief["intent"]["title"])
        self.assertNotIn(self.HOTEL, script)

    def test_broken_full_prompt_draft_is_flagged_for_dropped_premise_and_buried_payoff(self):
        draft = {
            "title": "Room 412",
            "hook": "The brass room number 412 hangs upside down on the door.",
            "turn": "The night clerk hands over a key, its tag stamped with a date from seven years ago.",
            "payoff": "He smiles, whispering, 'Check-out was never an option for her.'",
            "emotional_core": "dread",
            "narration": (
                "The brass room number 412 hangs upside down on the door. "
                "The night clerk hands over a key, its tag stamped with a date from seven years ago. "
                "He smiles, whispering, 'Check-out was never an option for her.' "
                "The lobby lights flicker, casting long shadows that reach toward the elevator."
            ),
            "visual_plan": [
                {"beat": "hook", "direction": "A brass door number.", "kind": "realistic"},
                {"beat": "turn", "direction": "A key on the counter.", "kind": "realistic"},
                {"beat": "payoff", "direction": "A smiling clerk.", "kind": "illustrative"},
            ],
            "captions_tracks": 1,
        }
        problems = validate_draft(draft, StoryRequest(topic=self.HOTEL).normalized())
        self.assertTrue(any("premise details" in p for p in problems), problems)
        self.assertTrue(any("final beat" in p for p in problems), problems)
        # The quoted dialogue is four real sentences, not three: no false gate.
        self.assertFalse(any("fewer than" in p for p in problems), problems)

    def test_faithful_full_prompt_rewrite_validates(self):
        draft = {
            "title": "Room 114",
            "hook": "The hotel night clerk keeps the key to room 412 behind the desk.",
            "turn": "A guest asks for it, though the room burned down years ago.",
            "payoff": "It reads 114, a room that was never built.",
            "emotional_core": "dread",
            "narration": (
                "The hotel night clerk keeps the key to room 412 behind the desk.\n"
                "A guest asks for it, though the room burned down years ago.\n"
                "The clerk says she checked in before the fire and never left.\n"
                "He turns the number upside down. It reads 114, a room that was never built."
            ),
            "visual_plan": [
                {"beat": "hook", "direction": "A key on a hook behind a desk.", "kind": "realistic"},
                {"beat": "turn", "direction": "A scorched doorway in an old hotel.", "kind": "illustrative"},
                {"beat": "payoff", "direction": "A brass number turned upside down.", "kind": "realistic"},
            ],
            "captions_tracks": 1,
        }
        request = StoryRequest(topic=self.HOTEL).normalized()
        self.assertEqual(validate_draft(draft, request), ())
        self.assertEqual(review_notes(draft, request), ())

    def test_paraphrased_role_is_not_flagged_when_premise_survives(self):
        draft = {
            "title": "The Return Slip",
            "hook": "A return slip dated next year lies on the counter.",
            "turn": "He checks the shelves, then the catalog, finding only blank spines.",
            "payoff": "He realizes he is the author, and the story is returning to him.",
            "emotional_core": "dread",
            "narration": (
                "A return slip dated next year lies on the counter. "
                "The book it references has not been written yet. "
                "He checks the shelves, then the catalog, finding only blank spines. "
                "The ink on the slip begins to smear, forming his own signature. "
                "He realizes he is the author, and the story is returning to him."
            ),
            "visual_plan": [
                {"beat": "hook", "direction": "A dated slip on a counter.", "kind": "realistic"},
                {"beat": "turn", "direction": "Blank spines on a shelf.", "kind": "illustrative"},
                {"beat": "payoff", "direction": "Ink forming a signature.", "kind": "illustrative"},
            ],
            "captions_tracks": 1,
        }
        self.assertEqual(validate_draft(draft, StoryRequest(topic=self.BOOKSTORE).normalized()), ())

    def test_short_topics_keep_the_original_noun_phrase_behaviour(self):
        for topic in ("the lighthouse keeper", "a motel room", "the brass key"):
            with self.subTest(topic=topic):
                request = StoryRequest(topic=topic).normalized()
                self.assertFalse(_is_full_prompt_topic(topic))
                draft = fallback_draft(request)
                self.assertFalse(draft["_full_prompt_topic"])
                self.assertIn(topic, draft["narration"])
                self.assertEqual(validate_draft(draft, request), ())
        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", output_dir=Path(folder) / "out"),
                today=TODAY, now=NOW,
            )
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.generation_calls, 0)


class QuotedSentenceCountTests(unittest.TestCase):
    """A closing quote after a full stop must not glue two sentences together."""

    REAL_T1_NARRATION = (
        "The brass room number 412 hangs upside down on the door. "
        "The night clerk hands over a key, its tag stamped with a date from seven years ago. "
        "He smiles, whispering, 'Check-out was never an option for her.' "
        "The lobby lights flicker, casting long shadows that reach toward the elevator."
    )

    def test_quoted_dialogue_sentence_is_counted(self):
        self.assertEqual(len(_narration_sentences(self.REAL_T1_NARRATION)), 4)

    def test_four_sentence_quote_draft_has_no_sentence_count_failure(self):
        request = StoryRequest(topic="the lighthouse keeper").normalized()
        draft = fallback_draft(request)
        draft["hook"] = "The lighthouse keeper never left the light on."
        draft["narration"] = (
            "The lighthouse keeper never left the light on.\n"
            "Twenty-three years of logs, every entry ending mid-sentence.\n"
            "The relief boat found his kettle still warm, his chair facing the water.\n"
            "Every logbook ends the same way, and the last page is dated tomorrow in his hand."
        )
        problems = validate_draft(draft, request)
        self.assertFalse(any("fewer than" in p for p in problems), problems)


class PromptContractTests(unittest.TestCase):
    def test_prompt_requires_topic_details_payoff_last_and_no_invented_causes(self):
        topic = FullPromptTopicTests.HOTEL
        request = StoryRequest(topic=topic).normalized()
        prompt = build_prompt(request, NicheSummary(status="not_supplied", path=None), (), "No analytics cue.")
        for expected in (
            topic,
            "REQUIRED fact",
            "burned down years ago",
            "published next year",
            "PAYOFF MUST BE THE FINAL NARRATION LINE",
            "Do not invent new factual or causal claims",
        ):
            self.assertIn(expected, prompt, expected)


class BoundedRevisionTests(unittest.TestCase):
    @staticmethod
    def _invalid_model_json() -> str:
        return json.dumps({
            "title": "Weak", "hook": "A door creaked.", "turn": "It opened.",
            "payoff": "It opened inwards.", "emotional_core": "dread",
            "narration": "Short. Another line. A third line. And a fourth line.",
            "visual_plan": [
                {"beat": "hook", "direction": "A doorway.", "kind": "realistic"},
                {"beat": "turn", "direction": "A hallway.", "kind": "realistic"},
                {"beat": "payoff", "direction": "A figure.", "kind": "illustrative"},
            ],
            "captions_tracks": 1,
        })

    def test_invalid_draft_gets_one_bounded_revision_with_honest_provenance(self):
        seen: list[str] = []

        def generator(prompt):
            seen.append(prompt)
            return self._invalid_model_json() if len(seen) == 1 else MODEL_JSON

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", output_dir=Path(folder) / "out"),
                generator=generator, today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
            script = result.script_path.read_text(encoding="utf-8")
        self.assertEqual(len(seen), 2)
        self.assertEqual(result.generation_calls, 2)
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.draft_source, "model_revised")
        self.assertIn("one bounded revision", " ".join(result.caveats).lower())
        self.assertEqual(brief["generation_calls"], 2)
        self.assertTrue(any("revision" in c.lower() for c in brief["caveats"]))
        self.assertIn("lighthouse keeper never left", script)
        self.assertIn("REVISION -", seen[1])

    def test_valid_draft_is_not_revised(self):
        seen: list[str] = []

        def generator(prompt):
            seen.append(prompt)
            return MODEL_JSON

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", output_dir=Path(folder) / "out"),
                generator=generator, today=TODAY, now=NOW,
            )
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.generation_calls, 1)
        self.assertEqual(result.draft_source, "model")

    def test_parse_error_is_not_retried(self):
        seen: list[str] = []

        def generator(prompt):
            seen.append(prompt)
            return "not json at all"

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", output_dir=Path(folder) / "out"),
                generator=generator, today=TODAY, now=NOW,
            )
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.generation_calls, 1)
        self.assertTrue(result.draft_source.startswith("deterministic_fallback_after_model_error"))

    def test_revision_call_failure_keeps_original_invalid_draft_without_leaking(self):
        seen: list[str] = []

        def generator(prompt):
            seen.append(prompt)
            if len(seen) == 1:
                return self._invalid_model_json()
            raise RuntimeError("provider exploded with key=SECRET")

        with TemporaryDirectory() as folder:
            result = create_story(
                StoryRequest(topic="the lighthouse keeper", output_dir=Path(folder) / "out"),
                generator=generator, today=TODAY, now=NOW,
            )
            brief = json.loads(result.brief_path.read_text(encoding="utf-8"))
        self.assertEqual(len(seen), 2)
        self.assertEqual(result.generation_calls, 2)
        self.assertEqual(result.status, "invalid")
        self.assertEqual(result.draft_source, "model")
        self.assertTrue(any("revision call failed" in c.lower() for c in result.caveats))
        self.assertNotIn("SECRET", " ".join(result.caveats))
        self.assertNotIn("SECRET", json.dumps(brief))

    def test_revision_prompt_carries_no_private_analytics_or_research_titles(self):
        with TemporaryDirectory() as folder:
            research = _write(Path(folder) / "research.json", _research_report())
            analytics = _write(Path(folder) / "report.json", _analytics_report())
            seen: list[str] = []

            def generator(prompt):
                seen.append(prompt)
                return self._invalid_model_json() if len(seen) == 1 else MODEL_JSON

            create_story(
                StoryRequest(topic="the lighthouse keeper", research_path=research,
                             analytics_path=analytics, output_dir=Path(folder) / "out"),
                generator=generator, today=TODAY, now=NOW,
            )
        self.assertEqual(len(seen), 2)
        for forbidden in (
            "PRIVATE TITLE", "PRIVATE-ID", "relativeRetentionPerformance",
            "1506", "watchRatio", "COPY THIS STORY", "UCprivate",
            "0.72", "0.65", "0.28", "1.2",
        ):
            self.assertNotIn(forbidden, seen[1], forbidden)


if __name__ == "__main__":
    unittest.main()
