import unittest

from pipeline.qa.gates import GateResult, QaReport, Status
from pipeline.roblox.qa import apply_waivers


def report(*results: GateResult) -> QaReport:
    return QaReport("run", "sideplot", list(results), "2026-12-24T00:00:00+00:00")


def production(*gates: tuple[str, str, str]) -> GateResult:
    rows = [{"name": n, "status": s, "severity": sev, "passed": s == "pass"} for n, s, sev in gates]
    return GateResult("production", Status.ERROR, "x", {"measurements": {"gates": rows}}, True)


def content(*failed: str) -> GateResult:
    return GateResult("content", Status.FAIL, "x", {"checks": [{"name": n, "passed": False} for n in failed]}, True)


class ApplyWaiversTest(unittest.TestCase):
    def test_named_failures_become_warnings_and_are_listed(self):
        judged, waived = apply_waivers(
            report(production(("captions.hook_present", "fail", "error")), content("caption_fit")),
            {"captions.hook_present", "content.caption_fit"},
        )
        self.assertFalse(judged.blocks_publish)
        self.assertEqual(waived, ["captions.hook_present", "content.caption_fit"])
        self.assertIn("captions.hook_present", judged.results[0].message)

    def test_unnamed_failure_still_blocks(self):
        with self.assertRaisesRegex(ValueError, "video.black_frames"):
            apply_waivers(report(production(("video.black_frames", "fail", "error"))), {"captions.hook_present"})

    def test_unmeasured_critical_check_still_blocks(self):
        with self.assertRaisesRegex(ValueError, "policy.rights"):
            apply_waivers(report(production(("policy.rights", "not_measured", "error"))), set())

    def test_claims_cannot_be_waived(self):
        claims = GateResult("claims", Status.FAIL, "no ledger", {}, True)
        with self.assertRaisesRegex(ValueError, "claims"):
            apply_waivers(report(claims), {"claims"})

    def test_rights_cannot_be_waived(self):
        with self.assertRaisesRegex(ValueError, "policy.rights"):
            apply_waivers(report(production(("policy.rights", "fail", "error"))), {"policy.rights"})

    def test_warning_only_failures_need_no_waiver(self):
        judged, waived = apply_waivers(report(production(("captions.ui_overlap", "fail", "warning"))), set())
        self.assertFalse(judged.blocks_publish)
        self.assertEqual(waived, [])


if __name__ == "__main__":
    unittest.main()
