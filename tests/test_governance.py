"""Issue first: the AI drafts, a person files; a maintainer approves; CI checks it all again."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import ci_gate, common, coverage, governance, stages
from freehop.common import RLError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "guard"))
import policy  # noqa: E402


class FakeGH:
    def __init__(self, state="OPEN", labels=("coverage", "approved"), labeled_by="MrAncientOne"):
        self.issue = {"number": 7, "state": state, "url": "https://github.com/o/r/issues/7", "title": "t",
                      "labels": [{"name": l} for l in labels], "author": {"login": "someone"}}
        self.events = [{"event": "labeled", "label": {"name": "needs-triage"}, "actor": {"login": "github-actions"}}]
        if "approved" in labels:
            self.events.append({"event": "labeled", "label": {"name": "approved"}, "actor": {"login": labeled_by}})

    def __call__(self, *args):
        return self.issue if args[0] == "issue" else self.events


class Approval(unittest.TestCase):
    def test_maintainers_from_codeowners(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(governance, "ROOT", Path(t)):
            (Path(t) / ".github").mkdir()
            (Path(t) / ".github" / "CODEOWNERS").write_text(
                "# comment\n*   @MrAncientOne\n/coverage/requirements/mtk-*  @mtk-dev @MrAncientOne\n"
                "/devices/a04e/  @a04e-dev\n")
            self.assertEqual(governance.maintainers(), {"mrancientone", "mtk-dev", "a04e-dev"})
            self.assertEqual(governance.maintainers("coverage/requirements/mtk-sms.json"), {"mtk-dev", "mrancientone"})
            self.assertEqual(governance.maintainers("devices/a04e/package/x"), {"a04e-dev"})
            self.assertEqual(governance.maintainers("freehop/x.py"), {"mrancientone"})

    def check(self, gh, paths=()):
        with mock.patch.object(governance, "_gh_json", gh), \
                mock.patch.object(governance, "maintainers", lambda p="": {"mrancientone"}):
            return governance.issue_approval(7, paths)

    def test_approved_by_maintainer(self):
        self.assertEqual(self.check(FakeGH())["approved_by"], "mrancientone")

    def test_refusals(self):
        for gh, why in ((FakeGH(state="CLOSED"), "not open"),
                        (FakeGH(labels=("coverage", "confirmed")), "not approved"),
                        (FakeGH(labeled_by="drive-by-user"), "not added by a maintainer")):
            with self.assertRaises(RLError) as cm:
                self.check(gh)
            self.assertIn(why, str(cm.exception))
        with self.assertRaises(RLError):
            governance.issue_approval(None)


class Draft(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name)
        self.p = [mock.patch.object(common, "DEVICES", t / "devices"), mock.patch.object(common, "WORK", t / "work"),
                  mock.patch.object(stages, "JOBS", t / "jobs"), mock.patch.object(common, "JOBS", t / "jobs"),
                  mock.patch.object(governance, "ROOT", t)]
        from freehop import job
        self.p.append(mock.patch.object(job, "JOBS", t / "jobs"))
        for x in self.p:
            x.start()
        common.jdump({"device": "d", "image": "system-td-arm64-ab-vanilla.img", "history": []},
                     t / "jobs" / "j" / "state.json")
        common.jdump({"platform": "mt6765", "vendor_api_level": "30"}, common.device_dir("d") / "dossier.json")
        (t / "lab").mkdir()
        (t / "lab" / "devices.json").write_text(json.dumps({"devices": [{"id": "d", "serial": "R9ZX10BLLET"}]}))
        (t / "work" / "logs").mkdir(parents=True)
        (t / "work" / "logs" / "radio.txt").write_text("NEW_SMS from +919876543210 on R9ZX10BLLET\n")

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_draft_has_every_form_field_and_is_scrubbed(self):
        r = governance.draft_issue("j", "Incoming SMS lost with screen off", "SMS arrive only after unlock",
                                   "arrive at once", {"requirement": "ril-sms", "new": False,
                                                      "checks": ["TEL-05"], "rung": "family"},
                                   ["work/logs/radio.txt"], "", ["TD-240"])
        body = Path(r["draft"]).read_text()
        for h in ("### Symptom", "### What stock does", "### Platform facts", "### GSI image",
                  "### Coverage status at the time", "### Proposal", "### Workaround found",
                  "### Sources", "### Evidence (scrubbed)"):
            self.assertIn(h, body)
        self.assertIn("mt6765", body)
        self.assertNotIn("9876543210", body)
        self.assertNotIn("R9ZX10BLLET", body)
        self.assertIn("gh issue create", r["human_files_it_with"])
        self.assertIn("needs-triage", r["human_files_it_with"])

    def test_draft_refusals(self):
        base = {"requirement": "ril-sms", "new": False, "checks": ["TEL-05"]}
        with self.assertRaises(RLError):   # no rung
            governance.draft_issue("j", "t", "s", "s", base)
        with self.assertRaises(RLError):   # device rung without why
            governance.draft_issue("j", "t", "s", "s", {**base, "rung": "device"})
        with self.assertRaises(RLError):   # unknown existing requirement
            governance.draft_issue("j", "t", "s", "s", {**base, "requirement": "nope", "rung": "generic"})
        with self.assertRaises(RLError):   # evidence outside work/
            governance.draft_issue("j", "t", "s", "s", {**base, "rung": "generic"}, ["/etc/passwd"])


READY = ("Closes #12\n\nHuman owner: @MrAncientOne\n\n"
         "- [x] I reviewed the final diff, understand the change and its edge cases, and take responsibility for all of it, including AI-assisted work.\n"
         "- [x] I checked the evidence above and recorded the gaps.\n"
         "- [x] I declare this PR ready for maintainer review.\n")


class Gate(unittest.TestCase):
    def test_readiness_is_the_human_owners(self):
        unticked = READY.replace("[x]", "[ ]")
        self.assertEqual(len(ci_gate.readiness_problems(unticked)), 3)
        self.assertIn("name the human owner", ci_gate.readiness_problems(READY.replace("@MrAncientOne", "@"))[0])
        self.assertEqual(ci_gate.readiness_problems(READY), [])
        from freehop import verify
        self.assertEqual(len(ci_gate.readiness_problems("Closes #12\n" + verify.READINESS)), 4)  # tool leaves it blank

    def test_linked_issue(self):
        self.assertEqual(ci_gate.linked_issue("Some text\n\nCloses #12\n"), 12)
        self.assertEqual(ci_gate.linked_issue("fixes #3"), 3)
        self.assertIsNone(ci_gate.linked_issue("see #12"))

    def test_docs_only_needs_nothing(self):
        self.assertEqual(ci_gate.check("", ["docs/coverage.md", "README.md", "research/x.md"]), [])

    def test_code_needs_approved_issue(self):
        self.assertIn("no linked issue", ci_gate.check("", ["freehop/detectors.py"])[0])

        def refuse(n, paths=()):
            raise RLError("issue #12 is not approved yet")
        with mock.patch.object(governance, "issue_approval", refuse):
            self.assertIn("not approved", ci_gate.check(READY, ["freehop/detectors.py"])[0])
        with mock.patch.object(governance, "issue_approval", lambda n, p=(): {"issue": n}):
            self.assertEqual(ci_gate.check(READY, ["freehop/detectors.py"]), [])
            self.assertTrue(ci_gate.check("Closes #12", ["freehop/detectors.py"]))   # no readiness

    def test_new_requirement_needs_verification(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(ci_gate, "ROOT", Path(t)), \
                mock.patch.object(governance, "issue_approval", lambda n, p=(): {"issue": n}):
            (Path(t) / "coverage" / "requirements").mkdir(parents=True)
            (Path(t) / "coverage" / "requirements" / "x.json").write_text(json.dumps({"id": "x", "issue": 12}))
            probs = ci_gate.check(READY, ["coverage/requirements/x.json"])
            self.assertIn("not verified on real hardware", probs[0])
            (Path(t) / "coverage" / "verified").mkdir()
            (Path(t) / "coverage" / "verified" / "x.json").write_text(json.dumps({"issue": 12, "content_hash": "old"}))
            from freehop import verify
            with mock.patch.object(verify, "content_hash", lambda rid: "new"):
                self.assertIn("changed after", ci_gate.check(READY, ["coverage/requirements/x.json"])[0])
            with mock.patch.object(verify, "content_hash", lambda rid: "old"):
                self.assertEqual(ci_gate.check(READY, ["coverage/requirements/x.json"]), [])
                self.assertIn("must name issue", ci_gate.check(READY.replace("#12", "#13"),
                                                               ["coverage/requirements/x.json"])[0])


class Guard(unittest.TestCase):
    def test_people_file_label_and_approve(self):
        for c in ("gh issue create --title x --body-file y", "gh issue edit 7 --add-label approved",
                  "gh label create approved", "gh api repos/o/r/issues/7/labels -f labels[]=approved",
                  "gh issue close 7", "gh pr edit 3 --body-file b.md", "gh pr review 3 --approve"):
            self.assertFalse(policy.command_verdict(c)[0], c)
        for c in ("gh issue view 7 --json labels", "gh api repos/o/r/issues/7/events --paginate",
                  "./rl coverage draft-issue j s.json", "./rl coverage propose s.json --issue 7"):
            self.assertTrue(policy.command_verdict(c)[0], c)


if __name__ == "__main__":
    unittest.main()


class Errors(unittest.TestCase):
    def test_errors_carry_kind_repair_and_retry_truth(self):
        r = stages._safe(common.need_tool, "definitely-not-a-tool", "Run ./rl tools fetch x.")
        self.assertEqual(r["kind"], "prerequisite")
        self.assertIn("restart", r["repair"])
        self.assertFalse(r["retryable"])
        r = stages._safe(common.run, ["sleep", "5"], timeout=0.2)
        self.assertEqual(r["kind"], "timeout")
        self.assertTrue(r["may_have_taken_effect"])
        self.assertNotIn("retryable", r)          # unknown: not promised either way
