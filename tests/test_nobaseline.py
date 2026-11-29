"""No stock baseline: the firmware's dossier is the reference, findings are suspects, the
verdict is never PASS. Plus the dossier fixes found on the way (HIDL fqname, values)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, dossier, nobaseline
from freehop.diff import compare
from freehop.snapshot import norm_value, parse_resources

FIX = Path(__file__).parent / "fixtures" / "a04e"


class DossierFixes(unittest.TestCase):
    def test_hidl_fqname_has_one_at(self):
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "etc" / "vintf"
            v.mkdir(parents=True)
            (v / "manifest.xml").write_text(
                '<manifest version="2.0" type="device" target-level="5">'
                '<hal format="hidl"><name>android.hardware.audio.effect</name><transport>hwbinder</transport>'
                '<fqname>@7.0::IEffectsFactory/default</fqname></hal>'
                '<hal format="hidl"><name>android.hardware.audio</name><version>7.0</version>'
                '<interface><name>IDevicesFactory</name><instance>default</instance></interface></hal>'
                '<hal format="aidl"><name>android.hardware.light</name><fqname>ILights/default</fqname></hal>'
                '</manifest>')
            hals, meta = dossier._vintf(Path(t))
        self.assertEqual(hals, ["android.hardware.audio.effect@7.0::IEffectsFactory/default",
                                "android.hardware.audio@7.0::IDevicesFactory/default",
                                "android.hardware.light.ILights/default"])
        self.assertFalse([h for h in hals if "@@" in h])

    def test_real_aapt2_values(self):
        names, values = dossier.parse_aapt2_resources((FIX / "aapt2-frameworkresoverlay.txt").read_text())
        self.assertIn("bool/config_showNavigationBar", names)
        self.assertEqual(values["bool/config_showNavigationBar"], "true")
        self.assertEqual(values["dimen/config_screenBrightnessSettingDefaultFloat"], "-2")
        self.assertFalse([n for n in names if n.startswith("array/")])   # lookup can't resolve arrays

    def test_declared_features(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "vendor" / "etc" / "permissions"
            p.mkdir(parents=True)
            (p / "a.xml").write_text('<permissions><feature name="android.hardware.nfc"/>'
                                     '<feature name="android.hardware.camera.flash"/></permissions>')
            (p / "broken.xml").write_text("<permissions><feature")
            self.assertEqual(dossier.declared_features([Path(t) / "vendor"]),
                             ["android.hardware.camera.flash", "android.hardware.nfc"])


class Normalise(unittest.TestCase):
    def test_static_and_runtime_spellings_agree(self):
        for a, b in (("32.0dip", "32.000000dp"), ('"M 0,0 H 80 Z"', "M 0,0 H 80 Z"), ("-2.0", "-2"),
                     ("50.000000%", "50%"), ("#112233", "#FF112233"), ("0x7b", "123"), ("true", "true")):
            self.assertEqual(norm_value(a), norm_value(b), (a, b))
        self.assertNotEqual(norm_value("32dp"), norm_value("24dp"))
        self.assertEqual(parse_resources("@@android:dimen/x\n@android:dimen/y -> 24.0dip\n"),
                         {"android:dimen/x": "24dp"})


class Mode(unittest.TestCase):
    DOSSIER = {"hals": ["android.hardware.light.ILights/default", "vendor.mediatek.hardware.mtkradioex@3.0::IMtkRadioEx/imsSlot1"],
               "declared_features": ["android.hardware.nfc", "android.hardware.camera.flash"],
               "overlay_values": {"android:dimen/status_bar_height_portrait": "32.000000dp"}}

    def test_static_snapshot_and_suspects(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(common, "DEVICES", Path(t)):
            common.jdump(self.DOSSIER, common.device_dir("d") / "dossier.json")
            self.assertEqual(nobaseline.ensure_static("d"), "stock-static")
            st = common.jload(common.device_dir("d") / "snapshots" / "stock-static.json")
        self.assertEqual(st["via"], "dossier")
        cand = {"hals": ["android.hardware.light.ILights/default"], "features": ["android.hardware.nfc"],
                "resource_values": {"android:dimen/status_bar_height_portrait": "24dp"},
                "selinux": "Permissive", "crashing_processes": ["/vendor/bin/hw/rild"],
                "init_services": {"vendor.ril-daemon-mtk": "restarting", "adbd": "stopped"},
                "validated_transports": [], "client_composition_active": True}
        s = nobaseline.summarise(compare(st["facts"], cand), cand)
        self.assertEqual(s["verdict"], "NO-BASELINE")
        items = {(f["fact"], str(f.get("item"))) for f in s["findings"]}
        for want in [("hals", "vendor.mediatek.hardware.mtkradioex@3.0::IMtkRadioEx/imsSlot1"),
                     ("features", "android.hardware.camera.flash"),
                     ("resource_values", "android:dimen/status_bar_height_portrait: 32dp -> 24dp"),
                     ("selinux", "Permissive"), ("crashing_processes", "/vendor/bin/hw/rild"),
                     ("init_services", "vendor.ril-daemon-mtk: restarting"),
                     ("validated_transports", "none")]:
            self.assertIn(want, items)
        self.assertNotIn(("init_services", "adbd: stopped"), items)      # not a vendor service
        self.assertTrue(all(f["severity"] == "suspect" for f in s["findings"]))
        self.assertTrue(all(f.get("why") for f in s["findings"]))

    def test_no_dossier_is_a_prerequisite_error(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(common, "DEVICES", Path(t)):
            with self.assertRaises(common.RLError) as cm:
                nobaseline.ensure_static("d")
            self.assertEqual(cm.exception.kind, "prerequisite")
            self.assertIn("intake", cm.exception.repair)


if __name__ == "__main__":
    unittest.main()
