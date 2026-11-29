"""Generic detectors and fixes born from the A04e session:
- display misconfiguration must show up in the diff without anyone pointing at it
  (stock-overlaid resource values compared stock vs GSI), and the fix is generated, not hand-written;
- stock F2FS partitions extract with upstream dump.f2fs."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, dossier, overlay
from freehop.diff import compare
from freehop.snapshot import facts_from_raw, parse_resources, resource_script

ROOT = Path(__file__).resolve().parent.parent
VBIN = ROOT / "tools" / "vendor" / "bin"
HAVE_F2FS = all((VBIN / t).exists() for t in ("dump.f2fs", "mkfs.f2fs", "sload.f2fs"))

KEYS = {"android": ["dimen/status_bar_height_portrait", "string/config_mainBuiltInDisplayCutout",
                    "bool/config_samsungOnly"],
        "_missing": "ignored"}

STOCK_OUT = ("@@android:dimen/status_bar_height_portrait\n32.0dip\n"
             "@@android:string/config_mainBuiltInDisplayCutout\nM 0,0 H 80 V 80 Z\n"
             "@@android:bool/config_samsungOnly\ntrue\n")
GSI_OUT = ("@@android:dimen/status_bar_height_portrait\n@android:dimen/x -> 24.0dip\n"
           "@@android:string/config_mainBuiltInDisplayCutout\n\n"
           "@@android:bool/config_samsungOnly\nError: failed to get the resource\n")


class ResourceFacts(unittest.TestCase):
    def test_script_only_uses_safe_keys(self):
        s = resource_script({**KEYS, "bad pkg;rm": ["dimen/x"], "android2": ["dimen/x; reboot"]})
        self.assertIn("cmd overlay lookup android android:dimen/status_bar_height_portrait", s)
        self.assertNotIn("reboot", s)
        self.assertNotIn("_missing", s)

    def test_parse_resolved_and_absent(self):
        g = parse_resources(GSI_OUT)
        self.assertEqual(g["android:dimen/status_bar_height_portrait"], "24.0dip")
        self.assertNotIn("android:bool/config_samsungOnly", g)   # absent on GSI: unknown
        self.assertEqual(g["android:string/config_mainBuiltInDisplayCutout"], "")  # empty is a value

    def test_display_misconfiguration_is_a_regression(self):
        b = facts_from_raw({"resources": STOCK_OUT})
        c = facts_from_raw({"resources": GSI_OUT})
        r = compare(b, c)
        regs = [f for f in r["findings"] if f["fact"] == "resource_values" and f["severity"] == "regression"]
        items = sorted(f["item"] for f in regs)
        self.assertEqual(len(items), 2, items)
        self.assertIn("android:dimen/status_bar_height_portrait: 32.0dip -> 24.0dip", items)
        self.assertIn("android:string/config_mainBuiltInDisplayCutout: M 0,0 H 80 V 80 Z -> ", items)

    def test_generated_fix_restores_stock_values(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            with mock.patch.object(common, "DEVICES", t / "devices"):
                b = facts_from_raw({"resources": STOCK_OUT})
                c = facts_from_raw({"resources": GSI_OUT})
                d = compare(b, c)
                dp = t / "diff.json"
                dp.write_text(json.dumps(d))
                out = overlay.stock_value_overlays("dev1", dp)
                self.assertEqual(out["overlays"][0]["target"], "android")
                base = t / "devices" / "dev1" / "package" / out["overlays"][0]["overlay"]
                xml = (base / "res" / "values" / "stock.xml").read_text()
                self.assertIn('<dimen name="status_bar_height_portrait">32.0dip</dimen>', xml)
                self.assertIn('<string name="config_mainBuiltInDisplayCutout">M 0,0 H 80 V 80 Z</string>', xml)
                man = (base / "AndroidManifest.xml").read_text()
                self.assertIn('android:targetPackage="android"', man)
                self.assertIn('android:isStatic="true"', man)


@unittest.skipUnless(HAVE_F2FS, "run ./rl tools fetch f2fs-tools")
class F2fsIntake(unittest.TestCase):
    def test_extract_f2fs_vendor(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            root = t / "vroot"
            (root / "etc" / "vintf").mkdir(parents=True)
            (root / "build.prop").write_text("ro.board.platform=mt6765\n")
            (root / "etc" / "vintf" / "manifest.xml").write_text(
                '<manifest version="2.0" type="device"><hal format="aidl">'
                '<name>android.hardware.light</name><fqname>ILights/default</fqname></hal></manifest>')
            fw = t / "fw"
            fw.mkdir()
            img = fw / "vendor.img"
            subprocess.run(["truncate", "-s", "64M", str(img)], check=True)
            subprocess.run([str(VBIN / "mkfs.f2fs"), "-q", str(img)], check=True)
            subprocess.run([str(VBIN / "sload.f2fs"), "-f", str(root), str(img)], check=True,
                           capture_output=True)
            env = {"PATH": f"{VBIN}:{os.environ['PATH']}"}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(common, "DEVICES", t / "devices"), \
                    mock.patch.object(dossier, "WORK", t / "work"):
                r = dossier.extract("dev1", fw)
                self.assertIn("vendor", r["trees"])
                d = json.loads(Path(dossier.build("dev1")["dossier"]).read_text())
            self.assertEqual(d["platform"], "mt6765")
            self.assertIn("android.hardware.light.ILights/default", d["hals"])


if __name__ == "__main__":
    unittest.main()
