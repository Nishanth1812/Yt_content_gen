from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"


def test_changelog_records_incomplete_integrations():
    changelog = CHANGELOG.read_text(encoding="utf-8").lower()
    assert "story gates are not yet wired into sideplot qa" in changelog
    assert "lane cut-over to render_timeline is not done" in changelog


def test_changelog_does_not_claim_tag_exists():
    changelog = CHANGELOG.read_text(encoding="utf-8").lower()
    for line in changelog.splitlines():
        if "v2.0.0" in line and "tag" in line and "not yet tagged" not in line:
            assert not any(word in line for word in ("created", "exists", "tagged"))
