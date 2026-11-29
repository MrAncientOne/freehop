"""A coverage change reaches a pull request only after a person verified it on real hardware
with real builds; the AI can't attest, and nothing may change after verification."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, coverage, governance, job, stages, verify
from freehop.common import RLError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "guard"))
import policy  # noqa: E402

REQ = {"id": "x-wifi", "requirement": "Wi-Fi has internet", "level": "MUST", "sources": ["LOS"],
       "proofs": [["validated_transports"]], "indicators": [], "on_fail": "restricted_networking_mode",
       "status": "proposed", "issue": 7}


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name)
        for d in ("freehop", "tests", "coverage/requirements", "coverage/verified"):
            (t / d).mkdir(parents=True)
        (t / "freehop" / "a.py").write_text("x = 1\n")
        (t / "tests" / "t.py").write_text("y = 1\n")
        (t / "coverage" / "sources.json").write_text(json.dumps({"LOS": "u"}))
        (t / "coverage" / "requirements" / "x-wifi.json").write_text(json.dumps(REQ))
        g = lambda *a: subprocess.run(["git", "-C", str(t), *a], check=True, capture_output=True)
        g("init", "-q", "-b", "main")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        g("checkout", "-qb", "coverage/x-wifi")
        self.git = g
        self.p = [mock.patch.object(verify, "ROOT", t), mock.patch.object(verify, "VERIFIED", t / "coverage" / "verified"),
                  mock.patch.object(coverage, "COV", t / "coverage"), mock.patch.object(coverage, "ROOT", t),
                  mock.patch.object(common, "DEVICES", t / "devices"), mock.patch.object(common, "JOBS", t / "jobs"),
                  mock.patch.object(job, "JOBS", t / "jobs"), mock.patch.object(stages, "JOBS", t / "jobs"),
                  mock.patch.object(common, "WORK", t / "work"),
                  mock.patch.dict(coverage.REQS, {"x-wifi": REQ}),
                  mock.patch.object(governance, "issue_approval",
                                    lambda n, paths=(): {"issue": n, "approved_by": "mrancientone"}),
                  mock.patch.dict(os.environ, {}, clear=False)]
        for x in self.p:
            x.start()
        for k in [k for k in os.environ if k == "CLAUDECODE" or k.startswith("CODEX_")]:
            os.environ.pop(k)
        # a job with stock + broken + fixed builds, captured from a phone over adb
        common.jdump({"device": "d", "baseline": "stock", "candidate": "cand-2", "history": [],
                      "builds": {"cand-1": {"sha256": "a" * 64, "fingerprint": "td/1"},
                                 "cand-2": {"sha256": "b" * 64, "fingerprint": "td/2"}}},
                     t / "jobs" / "j" / "state.json")
        snaps = common.device_dir("d") / "snapshots"
        for label, v in (("stock", ["WIFI"]), ("cand-1", []), ("cand-2", ["WIFI"])):
            common.jdump({"via": "adb", "serial_hash": "h", "taken": "2026-11-30T10:00:00Z",
                          "facts": {"validated_transports": v, "identity": {"x": 1}}}, snaps / f"{label}.json")
        miss = [{"fact": "validated_transports", "severity": "regression", "status": "missing", "item": "WIFI"}]
        common.jdump({"findings": miss}, common.device_dir("d") / "diffs" / "stock--cand-1.json")
        common.jdump({"findings": []}, common.device_dir("d") / "diffs" / "stock--cand-2.json")
        self.answers = iter(["x-wifi", "Real Person", "saw no internet on cand-1, fixed on cand-2"])

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def _verify(self, **kw):
        with mock.patch.object(verify, "_tty_ask", lambda prompt: next(self.answers)):
            return verify.verify("x-wifi", "j", kw.get("broken", "cand-1"), kw.get("fixed", "cand-2"),
                                 kw.get("no_fix", False))

    def test_full_flow(self):
        r = self._verify()
        rec = json.loads((self.t / r["record"]).read_text())
        self.assertEqual(rec["verified_by"], "Real Person")
        self.assertEqual(rec["builds"]["broken"]["status"], "regressed")
        self.assertEqual(rec["builds"]["fixed"]["status"], "proven")
        with self.assertRaises(RLError):               # record not committed yet
            verify.pr("x-wifi", dry_run=True)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "verified")
        out = verify.pr("x-wifi", dry_run=True)
        self.assertIn("Verified on real hardware", out["body"])
        self.assertIn("approved by @mrancientone", out["body"])
        self.assertIn("(#7)", out["title"])
        self.assertEqual(rec["issue"], 7)
        self.assertIn("Real Person", out["body"])
        self.assertIn("b" * 16, out["body"])
        # any change after verification invalidates it
        (self.t / "freehop" / "a.py").write_text("x = 2\n")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "later change")
        with self.assertRaises(RLError) as cm:
            verify.pr("x-wifi", dry_run=True)
        self.assertIn("verify again", str(cm.exception))

    def test_refuses_without_catch_or_fix(self):
        with self.assertRaises(RLError) as cm:         # "broken" build is fine: check catches nothing
            self._verify(broken="cand-2", fixed="cand-2")
        self.assertIn("doesn't catch", str(cm.exception))
        with self.assertRaises(RLError) as cm:         # "fixed" build still broken
            self._verify(broken="cand-1", fixed="cand-1")
        self.assertIn("not proven", str(cm.exception))
        with self.assertRaises(RLError):               # neither --fixed nor --no-fix
            self._verify(fixed=None)

    def test_needs_real_capture_and_build(self):
        snap = common.device_dir("d") / "snapshots" / "cand-1.json"
        d = json.loads(snap.read_text())
        d.pop("via")
        snap.write_text(json.dumps(d))
        with self.assertRaises(RLError) as cm:
            self._verify()
        self.assertIn("over adb", str(cm.exception))

    def test_wrong_confirmation_or_agent_refused(self):
        self.answers = iter(["something-else"])
        with self.assertRaises(RLError):
            self._verify()
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), self.assertRaises(RLError) as cm:
            self._verify()
        self.assertIn("human step", str(cm.exception))
        self.assertFalse((self.t / "coverage" / "verified" / "x-wifi.json").exists())

    def test_uncommitted_change_cant_be_verified(self):
        (self.t / "tests" / "t.py").write_text("y = 2\n")
        with self.assertRaises(RLError) as cm:
            self._verify()
        self.assertIn("commit", str(cm.exception))

    def test_no_tty_no_verification(self):
        with mock.patch("builtins.open", side_effect=OSError("no tty")):
            with self.assertRaises(RLError):
                verify._tty_ask("x")

    def test_pr_and_accept_refused_unverified(self):
        with self.assertRaises(RLError) as cm:
            verify.pr("x-wifi", dry_run=True)
        self.assertIn("not verified", str(cm.exception))
        with self.assertRaises(RLError):
            coverage.accept("x-wifi")


class Guard(unittest.TestCase):
    def test_agent_cannot_verify_or_open_prs_directly(self):
        for c in ["./rl coverage verify x --job j --broken a --fixed b", "cd freehop && ./rl coverage verify x",
                  "bash -c './rl coverage  verify x'", "gh pr create --title t --body b",
                  "gh api repos/o/r/pulls -f title=x", "gh pr merge 3"]:
            self.assertFalse(policy.command_verdict(c)[0], c)
        for c in ["./rl coverage pr x", "./rl coverage propose s.json", "gh pr view 3", "./rl coverage status j"]:
            self.assertTrue(policy.command_verdict(c)[0], c)
        self.assertFalse(policy.path_verdict("/home/u/freehop/coverage/verified/x.json")[0])
        self.assertTrue(policy.path_verdict("coverage/requirements/x.json")[0])


if __name__ == "__main__":
    unittest.main()
