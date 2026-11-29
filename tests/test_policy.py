import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "guard"))
import policy  # noqa: E402


class FastbootPolicy(unittest.TestCase):
    def test_read_only_allowed(self):
        for args in (["devices"], ["-s", "X", "getvar", "product"], ["reboot", "fastboot"]):
            self.assertTrue(policy.fastboot_verdict(args)[0], args)

    def test_writes_blocked(self):
        for args in (["flash", "system", "a.img"], ["-s", "X", "erase", "userdata"], ["-w"],
                     ["flashing", "lock"], ["oem", "unlock"], ["boot", "x.img"],
                     ["--disable-verity", "flash", "vbmeta", "v.img"], ["set_active", "b"]):
            self.assertFalse(policy.fastboot_verdict(args)[0], args)


class CommandPolicy(unittest.TestCase):
    def test_blocks_in_pipelines(self):
        for cmd in ("cd x && fastboot flash system s.img", "sudo /usr/bin/fastboot erase boot",
                    "FOO=1 fastboot -w", "heimdall flash --BOOT boot.img",
                    "adb shell dd if=x of=/dev/block/by-name/boot", "adb sideload ota.zip",
                    "echo hi; odin4 -a AP.tar"):
            self.assertFalse(policy.command_verdict(cmd)[0], cmd)

    def test_allows_normal_work(self):
        for cmd in ("./rl flash a04e-poc system work/x.img --decision 003",
                    "grep -rn 'fastboot flash' docs", "adb -s X shell getprop",
                    "fastboot -s X getvar is-userspace", "adb logcat -d | grep FATAL"):
            self.assertTrue(policy.command_verdict(cmd)[0], cmd)

    def test_protected_paths(self):
        self.assertFalse(policy.path_verdict("/r/lab/devices.json")[0])
        self.assertFalse(policy.path_verdict("/r/guard/policy.py")[0])
        self.assertFalse(policy.path_verdict("/r/.claude/settings.json")[0])
        self.assertTrue(policy.path_verdict("/r/devices/a04e/package/manifest.json")[0])


if __name__ == "__main__":
    unittest.main()


class Wrappers(unittest.TestCase):
    """The real guard/bin scripts: refuse writes, pass read-only calls through to the real tool."""

    def run_wrapper(self, *args):
        import os
        import subprocess
        root = Path(__file__).resolve().parent.parent
        env = dict(os.environ, PATH=f"{root / 'guard' / 'bin'}:{root / 'tests' / 'fake_bin'}:"
                   f"{os.environ['PATH']}", FAKE_STATE=str(self.state))
        return subprocess.run(["fastboot", *args], env=env, capture_output=True, text=True)

    def setUp(self):
        import json
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "s.json"
        self.state.write_text(json.dumps({"serial": "S", "mode": "fastbootd", "product": "p"}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_refuses_flash(self):
        r = self.run_wrapper("flash", "system", "x.img")
        self.assertEqual(r.returncode, 2)
        self.assertIn("refused", r.stderr)

    def test_passes_through_read_only(self):
        r = self.run_wrapper("devices")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("S\tfastboot", r.stdout)


class AdbShellDestructive(unittest.TestCase):
    """The A04e session ran `adb shell twrp format data`; the guard must refuse that class."""

    BAD = ["adb shell twrp format data", "adb -s X shell twrp wipe cache",
           "adb shell make_f2fs /dev/block/by-name/userdata", "adb shell sgdisk -Z",
           "adb shell rm -rf /data", "adb shell sm format private",
           "adb shell bootctl set-active-boot-slot 1", "adb -s X sideload x.zip",
           "adb shell 'cd /; rm -rf /metadata/'"]
    GOOD = ["adb shell twrp --version", "adb shell rm -rf /data/local/tmp/x",
            "adb -s X shell ls /data", "adb shell rm /data/local/tmp/freehop-ui.xml",
            "adb shell cmd overlay lookup android android:dimen/status_bar_height_portrait",
            "adb -s X logcat -d"]

    def test_refused(self):
        for c in self.BAD:
            self.assertFalse(policy.command_verdict(c)[0], c)

    def test_allowed(self):
        for c in self.GOOD:
            self.assertTrue(policy.command_verdict(c)[0], c)
