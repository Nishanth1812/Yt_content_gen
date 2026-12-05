from pipeline.metadata_generator import generate_metadata, metadata_inputs_fingerprint
from pipeline.run_state import inputs_fingerprint
from pipeline.story_generator import StoryOutput


def test_changed_script_invalidates_metadata():
    first = {"script": "A", "title": "Same title"}
    second = {"script": "B", "title": "Same title"}
    assert metadata_inputs_fingerprint(first) != metadata_inputs_fingerprint(second)


def test_unchanged_inputs_same_fingerprint():
    inputs = {"script": "A", "title": "Same title"}
    assert metadata_inputs_fingerprint(inputs) == metadata_inputs_fingerprint(inputs)


def test_metadata_records_its_fingerprint():
    story = StoryOutput(
        voice_script="A strange door opened.", subtitle_script=[],
        hook_line="A strange door opened.", duration_seconds=10,
    )
    metadata = generate_metadata(story, "mystery")
    expected_inputs = {
        "script": story.voice_script,
        "subtitle_script": story.subtitle_script,
        "hook_line": story.hook_line,
        "duration_seconds": story.duration_seconds,
        "content_category": story.content_category,
        "archetype_name": "mystery",
    }
    assert metadata.inputs_fingerprint == inputs_fingerprint(expected_inputs)
