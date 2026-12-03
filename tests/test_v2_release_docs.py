from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = ROOT / "docs" / "V2_RELEASE_CHECKLIST.md"
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"


def test_checklist_marks_each_owner_only_gate():
    checklist = CHECKLIST.read_text(encoding="utf-8")
    owner_items = (
        "Windows baseline run",
        "first GitHub CI observation",
        "reconciling uncertain publish-queue uploads",
        "approving factual claims",
        "creating the v2.0.0 tag",
    )
    for item in owner_items:
        lines = [line for line in checklist.splitlines() if item.lower() in line.lower()]
        assert lines, f"missing OWNER ONLY checklist item: {item}"
        assert any("owner only" in line.lower() for line in lines), (
            f"item is not marked OWNER ONLY: {item}"
        )


def test_changelog_records_incomplete_integrations():
    changelog = CHANGELOG.read_text(encoding="utf-8").lower()
    assert "story gates are not yet wired into sideplot qa" in changelog
    assert "lane cut-over to render_timeline is not done" in changelog


def test_changelog_does_not_claim_tag_exists():
    changelog = CHANGELOG.read_text(encoding="utf-8").lower()
    for line in changelog.splitlines():
        if "v2.0.0" in line and "tag" in line and "not yet tagged" not in line:
            assert not any(word in line for word in ("created", "exists", "tagged"))
