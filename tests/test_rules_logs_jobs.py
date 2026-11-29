import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, job, rules
from freehop.common import RLError
from freehop.logs import filter_text, normalise

DOSSIER = {"props": {"ro.board.platform": "mt6765"},
           "hals": ["vendor.mediatek.hardware.mtkradioex@1.0::IMtkRadioEx/imsSlot1"],
           "apps": [{"path": "system/priv-app/ImsService/ImsService.apk"}]}


def rule(**kw):
    r = {"id": "t", "status": "proposed", "source": "refs/device_phh_treble/rw-system.sh:10",
         "when": {"all": [{"fact": "prop:ro.board.platform", "matches": "^mt67"}]},
         "then": {"props": {"persist.sys.phh.x": "1"}}}
    r.update(kw)
    return r


class Rules(unittest.TestCase):
    def test_validate_requires_citation(self):
        with self.assertRaises(RLError):
            rules.validate(rule(source="I remember this"))
        with self.assertRaises(RLError):
            rules.validate(rule(status="confirmed"))  # confirmed needs evidence
        rules.validate(rule())

    def test_identity_keyed_rule_is_device_scope(self):
        fp = rule(when={"all": [{"fact": "prop:ro.vendor.build.fingerprint", "matches": "samsung/a04e"}]})
        with self.assertRaises(RLError):
            rules.validate(fp)
        fp.update(scope="device", why_not_general="x" * 60)
        rules.validate(fp)
        model = rule(when={"all": [{"fact": "prop:ro.product.vendor.model", "equals": "SM-A042F"}]})
        with self.assertRaises(RLError):
            rules.validate(model)

    def test_match_ops(self):
        self.assertTrue(rules.matches(rule(), DOSSIER))
        r = rule(when={"all": [{"fact": "hal", "prefix": "vendor.mediatek.hardware.mtkradioex"},
                               {"fact": "app_path", "contains": "system/priv-app/ImsService/ImsService.apk"}]})
        self.assertTrue(rules.matches(r, DOSSIER))
        r = rule(when={"all": [{"fact": "prop:ro.board.platform", "equals": "sm8450"}]})
        self.assertFalse(rules.matches(r, DOSSIER))


class Logs(unittest.TestCase):
    def test_signatures_dedup(self):
        log = "\n".join([
            "11-28 10:00:00.123  1234  1250 E AndroidRuntime: FATAL EXCEPTION: main",
            "11-28 10:00:00.124  1234  1250 E AndroidRuntime: java.lang.NoSuchMethodError: foo",
            "11-28 10:00:01.000   999   999 W init    : avc:  denied  { read } for pid=999 comm=\"x\" scontext=u:r:hal_a:s0 tcontext=u:object_r:b:s0 tclass=file",
            "11-28 10:00:02.000   998   998 W init    : avc:  denied  { read } for pid=998 comm=\"y\" scontext=u:r:hal_a:s0 tcontext=u:object_r:b:s0 tclass=file",
        ])
        r = filter_text(log)
        self.assertEqual(len(r["selinux_denial"]), 1)
        self.assertEqual(r["selinux_denial"][0]["count"], 2)
        self.assertIn("java_crash", r)

    def test_normalise_strips_pids(self):
        self.assertEqual(normalise("x pid=1234 0xdeadbeef"), "x pid=N 0xH")


class Jobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name)
        self.patches = [mock.patch.object(common, "JOBS", p / "jobs"),
                        mock.patch.object(job, "JOBS", p / "jobs"),
                        mock.patch.object(common, "DEVICES", p / "devices")]
        for x in self.patches:
            x.start()

    def tearDown(self):
        for x in self.patches:
            x.stop()
        self.tmp.cleanup()

    def _decide(self, **kw):
        args = dict(question="flash?", options=["yes", "no"], choice="yes",
                    reason="baseline captured and image classified", action="flash",
                    inputs=["devices/a04e/snapshots/stock.json"], feature=None)
        args.update(kw)
        return job.decide("j1", **args)

    def test_decision_flow_and_single_use(self):
        job.new("j1", "a04e", None, "")
        d = self._decide()
        job.consume("j1", d["id"], "flash")
        with self.assertRaises(RLError):
            job.consume("j1", d["id"], "flash")

    def test_decision_needs_inputs_and_reason(self):
        job.new("j1", "a04e", None, "")
        with self.assertRaises(RLError):
            self._decide(inputs=[])
        with self.assertRaises(RLError):
            self._decide(reason="because")

    def test_retry_budget(self):
        job.new("j1", "a04e", None, "")
        for _ in range(3):
            self._decide(action="package-change", feature="ims", scope="generic")
        with self.assertRaises(RLError) as cm:
            self._decide(action="package-change", feature="ims", scope="generic")
        self.assertEqual(cm.exception.code, common.EXIT_HUMAN)


if __name__ == "__main__":
    unittest.main()
