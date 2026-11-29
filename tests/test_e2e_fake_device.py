"""End-to-end over fake adb/fastboot: snapshot -> job -> decision -> guarded flash."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, diff, flash, job, probes, snapshot
from freehop.common import RLError

FAKE_BIN = Path(__file__).parent / "fake_bin"


class E2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "lab").mkdir()
        (t / "lab" / "devices.json").write_text(json.dumps(
            {"devices": [{"id": "a04e", "serial": "SER1", "fastboot_product": "a04e"}]}))
        self.state = t / "state.json"
        self.state.write_text(json.dumps({
            "serial": "SER1", "mode": "android", "product": "a04e",
            "shell": {"getprop": "[ro.product.model]: [SM-A042F]\n",
                      "pm list features": "feature:android.hardware.camera\n",
                      "dumpsys media.camera": "Number of camera devices: 2\n"}}))
        self.env = mock.patch.dict(os.environ, {"FAKE_STATE": str(self.state),
                                                "PATH": f"{FAKE_BIN}:{os.environ['PATH']}"})
        self.env.start()
        self.patches = [mock.patch.object(common, "LAB", t / "lab"),
                        mock.patch.object(common, "DEVICES", t / "devices"),
                        mock.patch.object(common, "WORK", t / "work"),
                        mock.patch.object(snapshot, "WORK", t / "work"),
                        mock.patch.object(diff, "WORK", t / "work"),
                        mock.patch.object(common, "JOBS", t / "jobs"),
                        mock.patch.object(job, "JOBS", t / "jobs"),
                        mock.patch.object(probes.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()
        self.t = t

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _mode(self, mode):
        s = json.loads(self.state.read_text())
        s["mode"] = mode
        self.state.write_text(json.dumps(s))

    def test_flow(self):
        r = snapshot.capture("a04e", "stock")
        facts = json.loads(Path(r["snapshot"]).read_text())["facts"]
        self.assertEqual(facts["camera_count"], 2)
        job.new("poc", "a04e", "gsi.img", "")
        img = self.t / "system.img"
        img.write_bytes(b"x")
        d = job.decide("poc", question="flash candidate?", options=["flash", "wait"],
                       choice="flash", reason="injected image verified by e2fsck",
                       action="flash", inputs=[r["snapshot"]], feature=None)
        with self.assertRaises(RLError):          # not in fastbootd yet
            flash.flash("poc", "system", img, d["id"])
        self._mode("fastbootd")
        with self.assertRaises(RLError) as cm:     # partition not allowlisted
            flash.flash("poc", "boot", img, d["id"])
        self.assertEqual(cm.exception.code, common.EXIT_REFUSED)
        out = flash.flash("poc", "system", img, d["id"])
        self.assertEqual(out["flashed"], "system")
        with self.assertRaises(RLError):          # decision is single-use
            flash.flash("poc", "system", img, d["id"])
        self.assertEqual(json.loads(self.state.read_text())["flashed"], [["system", str(img)]])

    def test_product_mismatch_refused(self):
        self._mode("fastbootd")
        s = json.loads(self.state.read_text())
        s["product"] = "other"
        self.state.write_text(json.dumps(s))
        job.new("poc", "a04e", None, "")
        img = self.t / "system.img"
        img.write_bytes(b"x")
        d = job.decide("poc", question="q", options=["a"], choice="a",
                       reason="testing product mismatch path", action="flash",
                       inputs=["x"], feature=None)
        with self.assertRaises(RLError) as cm:
            flash.flash("poc", "system", img, d["id"])
        self.assertEqual(cm.exception.code, common.EXIT_REFUSED)


if __name__ == "__main__":
    unittest.main()
