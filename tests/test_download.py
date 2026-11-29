"""Samsung download-mode flashing (recovery, vbmeta) over fake adb + Heimdall."""
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, download, job
from freehop.common import RLError

FAKE_BIN = Path(__file__).parent / "fake_bin"


def twrp_tar(payload=b"TWRP" * 1000, name="recovery.img"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        t.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name)
        (t / "lab").mkdir()
        (t / "lab" / "devices.json").write_text(json.dumps(
            {"devices": [{"id": "a04e", "serial": "SER1", "fastboot_product": "a04e"}]}))
        self.state = t / "state.json"
        self._write({"serial": "SER1", "mode": "android", "product": "a04e",
                     "shell": {"getprop ro.twrp.version": "3.7.1_12-0\n"}})
        self.env = mock.patch.dict(os.environ, {"FAKE_STATE": str(self.state),
                                                "PATH": f"{FAKE_BIN}:{os.environ['PATH']}"})
        self.env.start()
        self.patches = [mock.patch.object(common, "LAB", t / "lab"),
                        mock.patch.object(common, "WORK", t / "work"),
                        mock.patch.object(download, "WORK", t / "work"),
                        mock.patch.object(common, "JOBS", t / "jobs"),
                        mock.patch.object(job, "JOBS", t / "jobs"),
                        mock.patch.object(download.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()
        job.new("poc", "a04e", "gsi.img", "")
        stock = t / "work" / "firmware" / "a04e" / "images"
        stock.mkdir(parents=True)
        (stock / "recovery.img").write_bytes(b"STOCKRECOVERY")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _write(self, st):
        self.state.write_text(json.dumps(st))

    def _st(self):
        return json.loads(self.state.read_text())

    def _decide(self):
        return job.decide("poc", question="flash official TWRP?", options=["yes", "no"],
                          choice="yes", reason="fastbootd needs a recovery with userspace fastboot",
                          action="download-flash", inputs=["twrp.me"], feature="recovery")["id"]

    def _published(self, data):
        digest = hashlib.sha256(data).hexdigest()
        url = "https://dl.twrp.me/a04e/twrp-3.7.1_12-0-a04e.img.tar"
        files = {url: data, url + ".sha256": f"{digest}  twrp.img.tar\n".encode()}
        return {"kind": "published", "url": url, "sha256": digest}, \
            mock.patch.object(download, "_fetch", lambda u: files[u])

    def test_check_then_flash_twrp_then_verify(self):
        r = download.check("poc")
        self.assertEqual(r["flashable_here"]["recovery"], ["RECOVERY"])
        src, fetch = self._published(twrp_tar())
        with fetch:
            out = download.flash("poc", "recovery", src, self._decide(), reboot=False)
        self.assertEqual(out["flashed"], "RECOVERY")
        st = self._st()
        args = st["heimdall_flashes"][0]
        self.assertEqual(args[0], "--RECOVERY")
        self.assertEqual(Path(args[1]).read_bytes(), b"TWRP" * 1000)
        self.assertIn("--no-reboot", args)
        self.assertTrue((self.t / "jobs" / "poc" / "HUMAN.md").exists())
        st["mode"] = "recovery"
        self._write(st)
        with mock.patch.object(download, "require_fastbootd", lambda d: "SER1"):
            v = download.verify("poc")
        self.assertEqual(v["twrp_version"], "3.7.1_12-0")
        self.assertTrue(v["fastbootd"])

    def test_refusals(self):
        download.check("poc")
        dec = self._decide()
        for part in ("boot", "vendor", "efs", "param", "bootloader"):
            with self.assertRaises(RLError) as cm:
                download.flash("poc", part, {"kind": "stock"}, dec)
            self.assertEqual(cm.exception.code, common.EXIT_REFUSED, part)
        bad_host = {"kind": "published", "url": "https://example.com/twrp.img", "sha256": "0" * 64}
        with self.assertRaises(RLError):
            download.flash("poc", "recovery", bad_host, dec)
        src, fetch = self._published(twrp_tar())
        src["sha256"] = "1" * 64
        with fetch, self.assertRaises(RLError):
            download.flash("poc", "recovery", src, dec)
        src, fetch = self._published(twrp_tar(name="../../boot.img"))
        with fetch, self.assertRaises(RLError):
            download.flash("poc", "recovery", src, dec)
        self.assertFalse(self._st().get("heimdall_flashes"))   # nothing reached the phone

    def test_decision_used_once_and_needs_rollback(self):
        download.check("poc")
        dec = self._decide()
        download.flash("poc", "recovery", {"kind": "stock"}, dec, reboot=True)
        with self.assertRaises(RLError):
            download.flash("poc", "recovery", {"kind": "stock"}, dec, reboot=True)
        (self.t / "work" / "firmware" / "a04e" / "images" / "recovery.img").unlink()
        with self.assertRaises(RLError) as cm:
            download.flash("poc", "recovery", {"kind": "stock"}, self._decide())
        self.assertIn("rollback", str(cm.exception))

    def test_refuses_when_a_phone_is_already_in_download_mode(self):
        st = self._st()
        st["mode"] = "download"
        self._write(st)
        with self.assertRaises(RLError) as cm:
            download.check("poc")
        self.assertEqual(cm.exception.code, common.EXIT_REFUSED)

    def test_parse_pit(self):
        txt = ("--- Entry #0 ---\nIdentifier: 70\nPartition Block Count: 8\n"
               "Partition Name: RECOVERY\nFlash Filename: recovery.img\n"
               "--- Entry #1 ---\nIdentifier: 71\nPartition Name: VBMETA\nFlash Filename: vbmeta.img\n")
        self.assertEqual([e["name"] for e in download.parse_pit(txt)], ["RECOVERY", "VBMETA"])


if __name__ == "__main__":
    unittest.main()
