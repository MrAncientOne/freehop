"""Firmware intake (Odin-style dir, payload OTA zip, vbmeta via avbtool) and tool-fetch resolvers."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from freehop import common, dossier, tools

ROOT = Path(__file__).resolve().parent.parent
FAKE_BIN = Path(__file__).parent / "fake_bin"
_fetched = ROOT / "tools" / "vendor" / "bin" / "avbtool"
AVBTOOL = str(_fetched) if _fetched.exists() else shutil.which("avbtool")
HAVE_E2FS = all(shutil.which(t) for t in ("mke2fs", "debugfs"))


def vendor_ext4(dir_: Path, out: Path) -> Path:
    root = dir_ / "vroot"
    (root / "etc" / "vintf").mkdir(parents=True)
    (root / "build.prop").write_text("ro.board.platform=mt6765\nro.vendor.api_level=31\n")
    (root / "etc" / "vintf" / "manifest.xml").write_text(
        '<manifest version="2.0" type="device" target-level="6">'
        '<hal format="aidl"><name>android.hardware.light</name><fqname>ILights/default</fqname></hal>'
        '<hal format="hidl"><name>vendor.mediatek.hardware.mtkradioex</name><transport>hwbinder</transport>'
        '<version>1.0</version><interface><name>IMtkRadioEx</name><instance>imsSlot1</instance></interface></hal>'
        '</manifest>')
    subprocess.run(["mke2fs", "-q", "-t", "ext4", "-d", str(root), str(out), "4M"], check=True)
    return out


@unittest.skipUnless(HAVE_E2FS, "e2fsprogs not installed")
class Intake(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.p = [mock.patch.object(common, "DEVICES", t / "devices"),
                  mock.patch.object(dossier, "WORK", t / "work")]
        for x in self.p:
            x.start()
        self.t = t

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def check_dossier(self):
        d = dossier.build("dev1")
        dz = json.loads(Path(d["dossier"]).read_text())
        self.assertEqual(dz["platform"], "mt6765")
        self.assertIn("android.hardware.light.ILights/default", dz["hals"])
        self.assertIn("vendor.mediatek.hardware.mtkradioex@1.0::IMtkRadioEx/imsSlot1", dz["hals"])
        return dz

    def test_image_dir_with_vbmeta(self):
        fw = self.t / "fw"
        fw.mkdir()
        vendor_ext4(self.t, fw / "vendor.img")
        if AVBTOOL:
            subprocess.run([AVBTOOL, "make_vbmeta_image", "--output", str(fw / "vbmeta.img"),
                            "--flags", "2", "--padding_size", "4096"], check=True)
        env = {"PATH": f"{Path(AVBTOOL).parent}:{os.environ['PATH']}"} if AVBTOOL else {}
        with mock.patch.dict(os.environ, env):
            r = dossier.extract("dev1", fw)
        self.assertIn("vendor", r["trees"])
        dz = self.check_dossier()
        if AVBTOOL:
            self.assertTrue(any(l.startswith("Flags:") and "2" in l for l in dz["avb"]["vbmeta"]),
                            dz["avb"])

    def test_payload_ota_zip(self):
        imgs = self.t / "payload_imgs"
        imgs.mkdir()
        vendor_ext4(self.t, imgs / "vendor.img")
        ota = self.t / "ota.zip"
        with zipfile.ZipFile(ota, "w") as z:
            z.writestr("payload.bin", b"CrAU-fake")
            z.writestr("META-INF/com/android/metadata", "ota-type=AB\n")
        env = {"PATH": f"{FAKE_BIN}:{os.environ['PATH']}", "FAKE_PAYLOAD_IMAGES": str(imgs)}
        with mock.patch.dict(os.environ, env):
            r = dossier.extract("dev1", ota)
        self.assertIn("vendor", r["trees"])
        self.check_dossier()


class Resolvers(unittest.TestCase):
    XML = """<sdk:repository><remotePackage path="platform-tools"><revision><major>37</major><minor>0</minor>
<micro>3</micro></revision><archives><archive><complete><checksum type="sha1">abc</checksum>
<url>platform-tools_r37.0.3-linux.zip</url></complete><host-os>linux</host-os></archive>
<archive><complete><checksum type="sha1">def</checksum><url>platform-tools_r37.0.3-win.zip</url></complete>
<host-os>windows</host-os></archive></archives></remotePackage>
<remotePackage path="build-tools;9.0.0"></remotePackage><remotePackage path="build-tools;36.1.0"></remotePackage>
<remotePackage path="build-tools;36.0.0"></remotePackage></sdk:repository>"""

    def test_google(self):
        p = tools.google_package(self.XML, "platform-tools")
        self.assertEqual(p["sha1"], "abc")
        self.assertTrue(p["url"].endswith("platform-tools_r37.0.3-linux.zip"))
        self.assertEqual(p["version"], "37.0.3")
        self.assertEqual(tools.latest_build_tools(self.XML), "build-tools;36.1.0")

    def test_github_requires_digest(self):
        rel = {"tag_name": "2.1.0", "assets": [
            {"name": "payload-dumper-go_2.1.0_linux_amd64.tar.gz", "browser_download_url": "u",
             "digest": "sha256:ff"}]}
        self.assertEqual(tools.github_asset(rel, "payload-dumper-go", "amd64")["sha256"], "ff")
        rel["assets"][0]["digest"] = None
        with self.assertRaises(common.RLError):
            tools.github_asset(rel, "payload-dumper-go", "amd64")

    def test_node(self):
        idx = [{"version": "v25.1.0", "lts": False}, {"version": "v24.22.3", "lts": "Krypton"}]
        self.assertEqual(tools.node_release(idx)["version"], "v24.22.3")
        self.assertEqual(tools.node_sha("aa  node-v24.22.3-linux-x64.tar.xz\n",
                                        "node-v24.22.3-linux-x64.tar.xz"), "aa")

    def test_verify_mismatch_refuses(self):
        with self.assertRaises(common.RLError):
            tools._verify(b"x", "sha256", "00", "t")


if __name__ == "__main__":
    unittest.main()
