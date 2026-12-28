from types import SimpleNamespace

from pipeline.metadata_generator import _build_title_candidates
from pipeline.sideplot_planner import (
    _DESCRIPTION_TAG_COUNT,
    _description_hashtags,
    _instagram_hashtags,
)
from pipeline.social_metadata import (
    BRAND_TAGS,
    CHANNEL_VOICE_CTAS,
    TITLE_LIMIT,
    _channel_cta,
    _hashtags,
    _summary,
    _title,
    _title_candidates,
)


def _brief():
    return SimpleNamespace(
        topic="mystery",
        script="A quiet clue changes the story.",
        cta="",
        brand=SimpleNamespace(handle="@sideplot"),
    )


def test_contract_hook_leads_title_candidates_and_stays_within_limit():
    hook = "Why did nobody notice the hidden key?"
    contract = SimpleNamespace(
        hook=hook,
        on_screen_hook="The key was already there",
        concept="A hidden key changes everything",
    )
    brief = _brief()

    assert _title(brief, contract) == hook
    assert all(
        len(title) <= TITLE_LIMIT
        for title, _complete in _title_candidates(brief, contract)
    )


def test_metadata_generator_contract_candidates_precede_templates_and_are_capped():
    contract = SimpleNamespace(
        hook="Nobody noticed the hidden key",
        on_screen_hook="The key was already there",
        concept="A hidden key changes everything",
    )
    story = SimpleNamespace(
        contract=contract,
        hook_line="A separate spoken hook.",
        voice_script="The key had been under the mat all along.",
        content_category="mystery",
    )
    titles = _build_title_candidates(story, "mystery")

    assert titles[:3] == [contract.hook, contract.on_screen_hook, contract.concept]
    assert all(len(title) <= 60 for title in titles)


def test_brand_tags_lead_both_tracks_and_respect_count_limits():
    brief_tags = _hashtags("mystery", "A hidden clue changes the story.")
    sideplot_tags = _instagram_hashtags(("clue", "letter"), {})
    description_tags = _description_hashtags(sideplot_tags)

    assert brief_tags[: 1 + len(BRAND_TAGS)] == ["#shorts", *BRAND_TAGS]
    assert len(brief_tags) <= 8
    assert sideplot_tags[: 1 + len(BRAND_TAGS)] == ["#shorts", *BRAND_TAGS]
    assert len(sideplot_tags) <= 8
    assert description_tags[: 1 + len(BRAND_TAGS)] == ["#shorts", *BRAND_TAGS]
    assert "#sideplot" not in [*brief_tags, *sideplot_tags]
    assert len(description_tags) == _DESCRIPTION_TAG_COUNT == 3


def test_contract_description_uses_story_context():
    contract = SimpleNamespace(
        audience_promise="See why the witness changed her story.",
        send_trigger="Share this with someone who spots small details.",
        concept="A missing receipt reveals the truth.",
    )

    summary = _summary("mystery", contract)

    assert summary != "Mystery \u2014 explained in under a minute"
    assert "witness changed her story" in summary
    assert "Share this" in summary


def test_channel_cta_is_stable_and_varies_by_video_text():
    first = _channel_cta("A story about a hidden key", "documentary")
    assert _channel_cta("A story about a hidden key", "documentary") == first
    choices = {
        _channel_cta(f"Different video {index}", "documentary")
        for index in range(20)
    }

    assert len(CHANNEL_VOICE_CTAS["documentary"]) >= 2
    assert len(choices) > 1
