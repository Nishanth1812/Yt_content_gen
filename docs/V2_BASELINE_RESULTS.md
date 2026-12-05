# V2 baseline results

## Windows owner baseline: PENDING

Pending until the owner runs the checklist and records evidence. No Windows baseline has been established.

## Linux sandbox historical observations

Task 2 used `/tmp/yt-task2-venv/bin/python -m pytest -q -m 'not ffmpeg and not windows and not network' -rs` (with timeout and cache options in its report). Before optional dependencies: 1,137 passed, 12 failed, 70 skipped, 41 deselected. With librosa, soundfile and ffmpeg: 1,206 passed, 12 failed, 1 skipped, 41 deselected. Full selection excluding Windows and network, with ffmpeg: 1,230 passed, 13 failed, 16 errors. These runs predate subsequent marker changes; they are not current CI results. Full details and causes are in `ci/known_failures.txt` and the Task 2 report.

## Deferred test results and causes

- `tests/test_audio_pipeline.py::TestAudioStageResult::test_failed_drift_is_reported_not_hidden`: Drift gate assertion mismatch; dependency interaction remains unresolved. (CI known failure)
- `tests/test_audio_pipeline.py::TestAudioStageResult::test_stage_result_exposes_alignment_drift_and_loudness`: Mocked alignment drift differs from reported value; ffmpeg also affected earlier runs. (CI known failure)
- `tests/test_audio_provider_integration.py::TestAudioProviderIntegration::test_openrouter_is_preferred_when_a_key_is_configured`: Voice-anchor synthesis adds a provider call and consumes mocked side effects. (CI known failure)
- `tests/test_design_system.py::TestFonts::test_caption_family_is_montserrat`: Montserrat font assets absent in baseline; fetch_fonts.py can resolve this. (CI known failure)
- `tests/test_design_system.py::TestFonts::test_project_fonts_are_present`: Montserrat font assets absent in baseline; fetch_fonts.py can resolve this. (CI known failure)
- `tests/test_model_config.py::TestModelConfig::test_story_generator_uses_current_provider_defaults`: Configured provider model differs from expected default, potentially environment dependent. (CI known failure)
- `tests/test_segmented_audio_processor.py::TestSegmentedAudioProcessor::test_processor_synthesizes_each_performance_segment`: Voice-anchor synthesis adds a provider call and consumes mocked side effects. (CI known failure)
- `tests/test_segmented_audio_processor.py::TestSegmentedAudioProcessor::test_segmented_fallback_produces_timeline_and_alignment`: Voice-anchor synthesis adds a provider call and consumes mocked side effects. (CI known failure)
- `tests/test_segmented_audio_processor.py::TestSegmentedAudioProcessor::test_single_call_wins_when_the_provider_succeeds`: Voice-anchor synthesis adds a provider call and consumes mocked side effects. (CI known failure)
- `tests/test_sideplot_production_qa.py::ProductionQaWiringTests::test_clean_captions_pass_the_overlap_gate`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_voice_lock.py::MeasureDriftTests::test_matching_anchor_passes`: Expected speaker embedding falls back to MFCC without resemblyzer, torch and encoder; librosa is supplied by test extra. (CI known failure)
- `tests/test_voice_lock.py::EnforceConsistentVoiceTests::test_never_raises_on_missing_files`: Expected speaker embedding falls back to MFCC without resemblyzer, torch and encoder; librosa is supplied by test extra. (CI known failure)
- `tests/test_sideplot_integration.py::SideplotIntegrationTests::test_eight_scene_local_render_reaches_review_package`: Sideplot integration failed in historical full run; cause unresolved. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestVideoGates::test_audio_video_length_mismatch_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestVideoGates::test_long_static_shot_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestVideoGates::test_short_video_fails_duration`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestVideoGates::test_shot_gap_fails_coverage`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestVideoGates::test_wrong_resolution_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_banned_phrase_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_hook_inside_the_three_second_cliff_passes`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_hook_that_eats_the_video_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_late_hook_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_missing_hook_text_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_overlapping_captions_fail`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_stale_caption_fails`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestCaptionGates::test_uncovered_words_fail_coverage`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestGracefulDegradation::test_every_gate_records_a_measurement`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestGracefulDegradation::test_missing_alignment_is_a_warning_not_a_failure`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
- `tests/test_production_qa.py::TestGracefulDegradation::test_missing_measurements_do_not_raise`: FFmpeg fixture exceeded timeout under concurrent load; not proven product defect. (excluded by ffmpeg marker)
