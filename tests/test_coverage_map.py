"""The coverage map: file format, proof semantics (the guarantee), compression, and the path
for growing it (proposals with scrubbed fixtures)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, coverage, guided
from freehop.common import RLError

ROOT = Path(__file__).resolve().parent.parent


def ctx(**kw):
    base = {"findings": [], "stock": {}, "cand": {}, "plan": set(), "gstock": {}, "gcand": {}, "pre": {}}
    base.update(kw)
    return base


REQ = {"x": {"id": "x", "requirement": "Wi-Fi", "level": "MUST", "sources": ["LOS"],
             "proofs": [["validated_transports", "wifi_scan_count"], ["NET-01"]],
             "indicators": ["wifi_enabled"], "on_fail": "look at restricted_networking_mode", "status": "accepted"}}


class Files(unittest.TestCase):
    def test_every_file_valid_and_named_by_id(self):
        files = sorted((ROOT / "coverage" / "requirements").glob("*.json"))
        self.assertGreater(len(files), 50)          # a loop over nothing proves nothing
        for p in files:
            d = json.loads(p.read_text())
            self.assertEqual(p.stem, d["id"])
            coverage.validate(d)

    def test_map_did_not_shrink(self):
        """Compression may not lose a requirement: these ids must stay (extend, never delete)."""
        for rid in ("audio-call", "ril-incoming", "ril-sms", "keystore-spl", "display-insets", "ui-smooth",
                    "selinux", "crypto", "wifi", "bt", "camera", "deep-sleep", "stability", "boot"):
            self.assertIn(rid, coverage.REQS)


class Semantics(unittest.TestCase):
    def test_automatic_proof_skips_the_human(self):
        c = ctx(stock={"validated_transports": ["WIFI"], "wifi_scan_count": 9},
                cand={"validated_transports": ["WIFI"], "wifi_scan_count": 7}, plan={"NET-01"})
        st = coverage.status(c, REQ)["x"]
        self.assertEqual(st["status"], "proven")
        self.assertEqual(st["proven_by"], ["validated_transports", "wifi_scan_count"])
        self.assertEqual(coverage.needed_guided({"x": st}), set())

    def test_unknown_automatic_proof_asks_cheapest_guided(self):
        c = ctx(stock={"validated_transports": ["WIFI"]}, cand={"validated_transports": ["WIFI"]}, plan={"NET-01"})
        st = coverage.status(c, REQ)
        self.assertEqual(st["x"]["status"], "unproven")
        self.assertEqual(st["x"]["needs"], ["NET-01"])        # cheaper than nothing measurable
        self.assertEqual(coverage.summary(st)["guarantee"], "not met")

    def test_regression_carries_the_lead(self):
        f = [{"fact": "validated_transports", "status": "missing", "severity": "regression", "item": "WIFI"}]
        c = ctx(findings=f, stock={"validated_transports": ["WIFI"], "wifi_scan_count": 9},
                cand={"validated_transports": [], "wifi_scan_count": 9})
        s = coverage.summary(coverage.status(c, REQ))
        self.assertEqual(s["regressed"][0]["failed"], ["validated_transports"])
        self.assertIn("restricted_networking_mode", s["regressed"][0]["lead"])

    def test_guided_pass_proves_and_stock_failure_is_na(self):
        c = ctx(plan={"NET-01"}, gcand={"NET-01": {"result": "pass"}})
        self.assertEqual(coverage.status(c, REQ)["x"]["status"], "proven")
        c = ctx(plan={"NET-01"}, gstock={"NET-01": {"result": "fail"}}, gcand={"NET-01": {"result": "fail"}})
        self.assertEqual(coverage.status(c, REQ)["x"]["status"], "na")
        c = ctx(plan=set())                                    # hardware absent on stock
        self.assertEqual(coverage.status(c, REQ)["x"]["status"], "na")

    def test_vacuous_sets_dont_prove(self):
        c = ctx(stock={}, cand={}, plan=set())
        st = coverage.status(c, {"y": dict(REQ["x"], proofs=[["validated_transports"]], indicators=[])})
        self.assertEqual(st["y"]["status"], "unproven")         # unknown is never a pass

    def test_real_map_on_a04e_shaped_run(self):
        """The first A04e run: the status bar and patch level fail, and the map says why."""
        stock = {"resource_values": {"android:dimen/status_bar_height_portrait": "32.0dip"},
                 "inset_frames": {"statusBars": "[0,0][720,80]"}}
        cand = {"resource_values": {"android:dimen/status_bar_height_portrait": "24.0dip"},
                "inset_frames": {"statusBars": "[0,0][720,45]"}}
        f = [{"fact": "resource_values", "severity": "regression", "status": "differs", "item": "x"},
             {"fact": "inset_frames", "severity": "regression", "status": "differs", "item": "y"}]
        st = coverage.status(ctx(findings=f, stock=stock, cand=cand, plan={"DSP-01"},
                                 pre={"spl": {"status": "older"}}))
        self.assertEqual(st["display-insets"]["status"], "regressed")
        self.assertIn("stock_value_overlays", st["display-insets"]["on_fail"])
        self.assertEqual(st["keystore-spl"]["status"], "regressed")


class Compression(unittest.TestCase):
    def test_report(self):
        r = coverage.report()
        self.assertEqual(r["requirements"], len(coverage.REQS))
        self.assertLessEqual(r["guided_sessions_if_automatic_proofs_pass"], r["guided_sessions_worst_case"])
        self.assertLessEqual(r["guided_sessions_worst_case"], len(guided.SESSIONS))
        self.assertGreater(r["provable_without_a_human"], 10)
        self.assertEqual(r["unused_checks"], [], "every check must serve a requirement")


class Proposals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "coverage" / "requirements").mkdir(parents=True)
        (t / "coverage" / "sources.json").write_text(json.dumps(coverage.SOURCES))
        from freehop import governance
        self.p = [mock.patch.object(coverage, "ROOT", t), mock.patch.object(coverage, "COV", t / "coverage"),
                  mock.patch.object(common, "WORK", t / "work"),
                  mock.patch.object(governance, "issue_approval",
                                    lambda n, paths=(): {"issue": n, "approved_by": "mrancientone"})]
        for x in self.p:
            x.start()
        self.t = t

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def doc(self, **kw):
        d = {"id": "mtk-incoming-sms", "requirement": "Incoming SMS with the screen off on MediaTek",
             "level": "MUST", "sources": ["TD-200", "ISSUE-1"], "proofs": [["TEL-05"]],
             "indicators": ["sig:ims"], "on_fail": "IMS APN profile_id; EAIC rewrite (TrebleDroid #200)",
             "found": {"symptom": "SMS arrive only after unlocking", "platform": {"soc": "mt6765",
                                                                                  "hal": "mtkradioex@3.0"}}}
        d.update(kw)
        return d

    def test_propose_scrubs_and_writes_pr(self):
        raw = ("12-01 10:00 RILJ: [UNSOL]< NEW_SMS from +919876543210 imei 356938035643809\n"
               "[ro.serialno]: [R9ZX10BLLET] wlan aa:bb:cc:dd:ee:ff owner me@example.com lat=12.9716\n")
        r = coverage.propose(self.doc(), {"radio.txt": raw}, {"ISSUE-1": "https://example.org/issue/1"},
                             serials=["R9ZX10BLLET"], issue=12)
        fx = (self.t / r["fixtures"][0]).read_text()
        for secret in ("9876543210", "356938035643809", "R9ZX10BLLET", "aa:bb:cc", "me@example.com", "12.9716"):
            self.assertNotIn(secret, fx)
        self.assertIn("NEW_SMS", fx)                       # the evidence stays
        d = json.loads((self.t / r["requirement"]).read_text())
        self.assertEqual(d["status"], "proposed")
        body = Path(r["pr_body"]).read_text()
        self.assertEqual(d["issue"], 12)
        for part in ("Closes #12", "Incoming SMS", "TEL-05", "https://example.org/issue/1", "mt6765", "Checklist"):
            self.assertIn(part, body)

    def test_refusals_leave_nothing_behind(self):
        cases = [self.doc(proofs=[["no_such_check"]]),
                 self.doc(proofs=[["sig:ims"]]),
                 self.doc(found={"symptom": "x", "platform": {"model": "SM-A042F"}}),
                 self.doc(found={"platform": {"soc": "mt6765"}}),
                 self.doc(sources=["NOT-A-SOURCE"]),
                 self.doc(on_fail="?"),
                 self.doc(id="Bad Id")]
        for d in cases:
            with self.assertRaises(RLError):
                coverage.propose(d, {"radio.txt": "x"}, {"ISSUE-1": "https://example.org/1"}, issue=12)
        self.assertEqual(list((self.t / "coverage" / "requirements").glob("*.json")), [])
        fxd = self.t / "tests" / "fixtures" / "coverage"
        self.assertEqual([p for p in fxd.rglob("*.txt")] if fxd.exists() else [], [])

    def test_existing_requirement_is_extended_not_duplicated(self):
        with self.assertRaises(RLError):
            coverage.propose(self.doc(id="wifi"), {"a.txt": "x"}, issue=12)

    def test_unapproved_issue_refused_before_anything_is_written(self):
        from freehop import governance

        def refuse(n, paths=()):
            raise RLError("issue #12 is not approved yet", 2)
        with mock.patch.object(governance, "issue_approval", refuse), self.assertRaises(RLError):
            coverage.propose(self.doc(), {"radio.txt": "x"}, {"ISSUE-1": "https://example.org/1"}, issue=12)
        self.assertEqual(list((self.t / "coverage" / "requirements").glob("*.json")), [])


class Scrub(unittest.TestCase):
    def test_keeps_android_numbers(self):
        """Timestamps, pids, resource ids and patch levels are evidence, not identifiers."""
        t = ("[   59.322107]  (5)[246:tz_iwlog_thread] key_os_patchlevel(202504) > os_patchlevel(202503)\n"
             "11-29 16:31:13.100  1234  1234 E AndroidRuntime: Process: com.android.systemui, PID: 1234\n"
             "resource 0x7f0a0123 dimen/status_bar_height 2025-04-01 1567\n")
        self.assertEqual(coverage.scrub(t), t)


if __name__ == "__main__":
    unittest.main()
