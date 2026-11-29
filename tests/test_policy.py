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
