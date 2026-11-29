"""Stage flow over fake adb/fastboot, plus the MCP server (skipped without the mcp SDK)."""
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, job, snapshot, stages

FAKE_BIN = Path(__file__).parent / "fake_bin"
try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False
HAVE_E2FS = all(shutil.which(t) for t in ("mke2fs", "debugfs", "e2fsck", "resize2fs", "dumpe2fs"))

SHELL = {  # order matters: first prefix match wins
    "getprop sys.boot_completed": "1\n",
    "getprop": "[ro.product.model]: [SM-A042F]\n",
    "pm list features": "feature:android.hardware.camera\n",
    "dumpsys media.camera": "Number of camera devices: 2\n",
    "logcat": "11-28 10:00:00.000 1 1 E AndroidRuntime: FATAL EXCEPTION: main\n",
}


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "lab").mkdir()
        (t / "lab" / "devices.json").write_text(json.dumps(
            {"devices": [{"id": "a04e", "serial": "SER1", "fastboot_product": "a04e"}]}))
        self.state = t / "fake.json"
        self.state.write_text(json.dumps({"serial": "SER1", "mode": "android", "product": "a04e",
                                          "shell": SHELL}))
        self.env = mock.patch.dict(os.environ, {"FAKE_STATE": str(self.state),
                                                "PATH": f"{FAKE_BIN}:{os.environ['PATH']}"})
        self.env.start()
        mods = [(common, "LAB", t / "lab"), (common, "DEVICES", t / "devices"),
                (common, "WORK", t / "work"), (snapshot, "WORK", t / "work"),
                (common, "JOBS", t / "jobs"), (job, "JOBS", t / "jobs"),
                (stages, "JOBS", t / "jobs"), (stages, "WORK", t / "work")]
        from freehop import diff, inject, logs, misc
        mods += [(misc, "JOBS", t / "jobs")]
        mods += [(inject, "WORK", t / "work"), (inject, "JOBS", t / "jobs"),
                 (logs, "WORK", t / "work"), (diff, "WORK", t / "work")]
        from freehop import probes
        mods += [(probes.time, "sleep", lambda s: None)]
        self.patches = [mock.patch.object(m, n, v) for m, n, v in mods]
        for p in self.patches:
            p.start()
        self.t = t

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def make_image(self) -> Path:
        root = self.t / "root"
        (root / "system" / "bin").mkdir(parents=True)
        (root / "system" / "build.prop").write_text("ro.build.flavor=td_arm64_bvN-userdebug\n")
        (root / "system" / "bin" / "rw-system.sh").write_text("#!/system/bin/sh\n")
        img = self.t / "gsi.img"
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-d", str(root), str(img), "8M"], check=True)
        return img


@unittest.skipUnless(HAVE_E2FS, "e2fsprogs not installed")
class StageFlow(Sandbox):
    def test_full_loop(self):
        img = self.make_image()
        r = stages.intake("poc", "a04e", image=str(img))
        self.assertEqual(r["image"]["type"], "trebledroid")
        self.assertIn("dossier first", stages._safe(stages.capture_baseline, "poc", "stock-x")["error"])
        common.jdump({"device": "a04e", "overlay_keys": {"android": ["dimen/status_bar_height_portrait"]}},
                     common.device_dir("a04e") / "dossier.json")
        b = stages.capture_baseline("poc", "stock-x")
        self.assertTrue(b["stable"], b)
        p = stages.prepare("poc")
        self.assertTrue(Path(stages._st("poc")["prepared_image"]).exists(), p)
        f = stages.decide("poc", "flash", "flash candidate?", ["flash", "wait"], "flash",
                          "prepared image verified by e2fsck", [p["prepared_image"]])
        w = stages.decide("poc", "wipe", "wipe data?", ["wipe", "keep"], "wipe",
                          "switching from stock to a GSI needs clean data", [b["snapshot"]])
        stages.deploy("poc", f["decision"], w["decision"], boot_timeout=60)
        res = stages.wait("poc", max_minutes=1)
        self.assertEqual(res["state"], "done", res)
        self.assertEqual(res["result"]["boot"]["result"], "booted")
        fake = json.loads(self.state.read_text())
        self.assertTrue(fake["wiped"])
        self.assertEqual(fake["flashed"][0][0], "system")
        e = stages.evaluate("poc")
        self.assertEqual(e["verdict"], "PASS", e)
        decs = job.decisions("poc")
        self.assertEqual(decs[0]["outcome"]["result"], "pass")  # attached automatically
        st = stages.status("poc")["job"]
        self.assertEqual(st["step"], "report")
        self.assertEqual(st["unused_flash_decisions"], [])

    def test_no_baseline_loop(self):
        """No stock snapshot: the dossier is the reference, everything still runs, nothing PASSes."""
        img = self.make_image()
        stages.intake("nb", "a04e", image=str(img))
        r = stages._safe(stages.evaluate, "nb")
        self.assertEqual(r["kind"], "prerequisite")            # no dossier either: says what to do
        common.jdump({"device": "a04e", "hals": ["android.hardware.light.ILights/default"],
                      "declared_features": ["android.hardware.camera", "android.hardware.telephony"],
                      "overlay_values": {"android:dimen/status_bar_height_portrait": "32.000000dp"},
                      "overlay_keys": {"android": ["dimen/status_bar_height_portrait"]}},
                     common.device_dir("a04e") / "dossier.json")
        e = stages.evaluate("nb")
        self.assertEqual(e["verdict"], "NO-BASELINE")
        self.assertIn("suspects_file", e)
        self.assertEqual(e["coverage"]["guarantee"], "not available")
        self.assertIn("static (dossier)", e["coverage"]["baseline"])
        self.assertTrue(job.decisions("nb") == [] or all(d.get("outcome", {}) is None or
                        d["outcome"]["result"] != "pass" for d in job.decisions("nb")))
        inv = stages.investigate("nb", "hals")
        self.assertIn("baseline_note", inv)
        g = stages.guided_next("nb")
        self.assertEqual(g["label"], e["candidate"])
        self.assertIsNotNone(g["next"])                        # hardware from the firmware
        fin = stages.finish("nb")
        self.assertEqual(fin["verdict"], "NO-BASELINE")
        rep = (self.t / "jobs" / "nb" / "REPORT.md").read_text()
        self.assertIn("NO-BASELINE", rep)
        self.assertNotIn("verdict **FAIL**", rep)

    def test_change_validates_before_recording(self):
        stages.intake("poc", "a04e")
        bad = stages._safe(stages.change, "poc", "ims", {"add_files": [{"src": "firmware:nope.apk",
                           "dest": "/system/priv-app/x.apk"}]}, "q", ["a"], "a",
                           "carry the stock IMS apk", ["devices/a04e/dossier.json"], "generic")
        self.assertIn("error", bad)
        self.assertEqual(job.decisions("poc"), [])     # nothing recorded on a bad edit
        ok = stages.change("poc", "ims", {"set_props": {"persist.sys.phh.example": "1"}}, "q",
                           ["a"], "a", "placeholder prop for the test", ["x"], "family")
        self.assertEqual(ok["attempts"], 1)

    def test_device_scope_needs_justification(self):
        stages.intake("poc", "a04e")
        edit = {"set_props": {"persist.sys.phh.example": "1"}}
        r = stages._safe(stages.change, "poc", "x", edit, "q", ["a"], "a",
                         "placeholder prop for the test", ["x"], "device", "it works")
        self.assertIn("why_not_general", r["error"])
        self.assertIn("scope", stages._safe(stages.change, "poc", "x", edit, "q", ["a"], "a",
                                            "placeholder prop for the test", ["x"], "")["error"])
        ok = stages.change("poc", "x", edit, "q", ["a"], "a", "placeholder prop for the test",
                           ["x"], "device", "stock_value_overlays does not cover props; no HAL or "
                           "platform fact separates this phone from its family (dossier diff)")
        self.assertEqual(job.decisions("poc")[-1]["scope"], "device")

    def test_read_artifact_is_confined(self):
        self.assertIn("error", stages._safe(stages.read_artifact, "../../etc/passwd"))
        self.assertIn("error", stages._safe(stages.read_artifact, "lab/devices.json"))


@unittest.skipUnless(HAVE_MCP, "mcp SDK not installed (use .venv/bin/python)")
class MCP(unittest.TestCase):
    def tools(self, profile):
        from mcp.client.client import Client
        from freehop.mcp_server import build

        async def go():
            async with Client(build(profile)) as c:
                return sorted(t.name for t in (await c.list_tools()).tools)
        return asyncio.run(go())

    def test_profiles(self):
        consumer, maintainer = self.tools("consumer"), self.tools("maintainer")
        self.assertIn("deploy", consumer)
        self.assertNotIn("change", consumer)
        self.assertTrue({"change", "investigate", "search_refs", "propose_rule"} <= set(maintainer))
        self.assertTrue(set(consumer) < set(maintainer))

    def test_stdio_status_call(self):
        from mcp.client.client import Client
        from mcp.client.stdio import StdioServerParameters
        root = Path(__file__).resolve().parent.parent
        params = StdioServerParameters(command=os.sys.executable,
                                       args=["-m", "freehop.mcp_server", "--profile", "consumer"],
                                       cwd=str(root))

        async def go():
            async with Client(params) as c:
                r = await c.call_tool("status", {})
                return r
        r = asyncio.run(go())
        text = json.dumps(r.structured_content if getattr(r, "structured_content", None)
                          else [getattr(x, "text", "") for x in r.content])
        self.assertIn("problems", text)


if __name__ == "__main__":
    unittest.main()
