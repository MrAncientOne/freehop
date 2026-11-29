"""Passive detectors, diff kinds, log root causes and the SPL preflight.

Real fixtures (tests/fixtures/a04e) are what the first A04e session actually printed; inline
samples are marked synthetic and follow AOSP's printed formats."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, detectors, logs, stages
from freehop.diff import FACT_RULES, compare

FIX = Path(__file__).parent / "fixtures" / "a04e"


class RealA04e(unittest.TestCase):
    def test_surfaceflinger_client_composition(self):
        sf = detectors.surfaceflinger((FIX / "sf-settings-client.txt").read_text())
        self.assertTrue(sf["client_composition"])
        self.assertEqual(sf["composition_types"], ["CLIENT"])
        self.assertEqual(sf["sf_gpu_missed"], 1567)
        self.assertEqual(sf["sf_hwc_missed"], 47)
        self.assertEqual(sf["gles_renderer"], "Imagination Technologies, PowerVR Rogue GE8320, OpenGL ES 3.2")

    def test_gfxinfo(self):
        g = detectors.gfxinfo((FIX / "gfxinfo-systemui.txt").read_text())
        self.assertEqual(g, {"frames": 175, "janky_pct": 47.43, "p90_ms": 93, "deadline_missed": 83})

    def test_keymint_rollback_named_as_root_cause(self):
        sigs = logs.filter_text((FIX / "keymint-spl-boot.txt").read_text())
        self.assertIn("patchlevel_rollback", sigs)
        self.assertIn("data_unlock_failed", sigs)     # init_user0_failed: the specific cause wins
        self.assertNotIn("keystore", [n for n in sigs if any("patchlevel" in i["signature"] for i in sigs[n])
                                      and n != "patchlevel_rollback"])

    def test_boot_failure_lines(self):   # synthetic (AVB line from the same A04e last_kmsg)
        sigs = logs.filter_text("avb_slot_verify.c:753: ERROR: vbmeta: Error verifying vbmeta image: HASH_MISMATCH\n"
                                "init: Rebooting into recovery, reason: bootloader\n")
        self.assertEqual(sigs["boot_failure"][0]["count"] + len(sigs["boot_failure"]) - 1, 2)


class Synthetic(unittest.TestCase):
    def test_wm(self):   # synthetic
        self.assertEqual(detectors.wm("Physical size: 720x1600\nOverride size: 600x1333\nPhysical density: 300\n"),
                         {"display_size": "720x1600", "display_density": "300"})

    def test_inset_frames_both_formats(self):   # synthetic, A13+ and A11 styles
        new = ("InsetsSource id=3 type=statusBars frame=[0,0][720,80] visible=true\n"
               "InsetsSource id=4 type=navigationBars frame=[0,1510][720,1600] visible=true\n")
        old = "InsetsSource type=ITYPE_STATUS_BAR frame=[0,0][1080,63] visible=true\n"
        self.assertEqual(detectors.statusbar(new)["inset_frames"],
                         {"statusBars": "[0,0][720,80]", "navigationBars": "[0,1510][720,1600]"})
        self.assertEqual(detectors.statusbar(old)["inset_frames"], {"statusBars": "[0,0][1080,63]"})
        self.assertIsNone(detectors.statusbar("")["inset_frames"])

    def test_crash_processes(self):   # synthetic
        log = ("--------- beginning of crash\n"
               "11-29 16:31:13.100  1234  1234 E AndroidRuntime: Process: com.android.systemui, PID: 1234\n"
               "11-29 16:31:14.200   915   915 F DEBUG   : pid: 915, tid: 915, name: android.hardwa  "
               ">>> /vendor/bin/hw/android.hardware.audio.service.mediatek <<<\n")
        self.assertEqual(detectors.crashing_processes(log),
                         ["/vendor/bin/hw/android.hardware.audio.service.mediatek", "com.android.systemui"])
        self.assertEqual(detectors.crashing_processes(""), [])

    def test_avc_normalised(self):   # synthetic
        line = ('11-29 16:31:13.100 avc: denied { read write } for pid=915 comm="audio" name="x" dev="tmpfs" '
                'scontext=u:r:hal_audio_default:s0 tcontext=u:object_r:device:s0 tclass=chr_file permissive=0\n')
        self.assertEqual(detectors.avc_signatures(line * 3),
                         ["{read write} hal_audio_default -> device : chr_file"])

    def test_boot_dropbox_connectivity(self):   # synthetic
        self.assertEqual(detectors.boot_ms("I boot_progress_start: 9123\nI boot_progress_enable_screen: 23456\n"), 23456)
        db = ("Drop box contents: 3 entries\n"
              "2026-11-29 16:31:13 system_server_crash (text, 1200 bytes)\n"
              "2026-11-29 16:32:13 SYSTEM_RESTART (text, 90 bytes)\n"
              "2026-11-29 16:33:13 system_server_crash (text, 1100 bytes)\n"
              "2026-11-29 16:34:13 event_data (text, 10 bytes)\n")
        self.assertEqual(detectors.dropbox_tags(db), {"system_server_crash": 2, "SYSTEM_RESTART": 1})
        conn = ("  NetworkAgentInfo{network{100}  handle{1}  ni{WIFI CONNECTED extra: }  "
                "nc{[ Transports: WIFI Capabilities: INTERNET&NOT_RESTRICTED&VALIDATED ]}}\n"
                "  NetworkAgentInfo{network{101}  nc{[ Transports: CELLULAR Capabilities: INTERNET ]}}\n")
        self.assertEqual(detectors.validated_transports(conn), ["WIFI"])

    def test_tether_emergency_location_input_volumes(self):   # synthetic
        t = ("Tethering supported: true\n  tetherableUsbRegexs: [rndis\\d, ncm\\d]\n"
             "  tetherableWifiRegexs: [ap\\d]\n  tetherableBluetoothRegexs: []\n")
        self.assertEqual(detectors.tetherable(t), ["usb", "wifi"])
        self.assertEqual(detectors.emergency_numbers("112,911\n\nEmergencyNumber:100|DIAL|...\n"),
                         ["100", "112", "911"])
        loc = "gps provider:\n  ...\nfused provider:\nGNSS Hardware Model Name: MTK GNSS\n"
        self.assertEqual(detectors.location(loc), {"location_providers": ["fused", "gps"], "gnss_hardware": True})
        ev = 'add device 1: /dev/input/event3\n  name:     "sec_touchscreen"\nadd device 2: /dev/input/event0\n  name:     "mtk-kpd"\n'
        self.assertEqual(detectors.input_devices(ev), ["mtk-kpd", "sec_touchscreen"])
        self.assertEqual(detectors.volumes("emulated;0 mounted null\npublic:179,1 mounted 1A2B-3C4D\n"),
                         ["emulated", "public"])

    def test_macs_are_salted_hashes_never_addresses(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(common, "WORK", Path(t)):
            m = detectors.macs("aa:bb:cc:dd:ee:ff\n@@\nAA:BB:CC:11:22:33\n")
            self.assertEqual(len(m["wifi_mac_hash"]), 16)
            self.assertNotIn("aa:bb", json.dumps(m))
            self.assertEqual(m, detectors.macs("aa:bb:cc:dd:ee:ff\n@@\naa:bb:cc:11:22:33\n"))
            self.assertIsNone(detectors.macs("02:00:00:00:00:00\n@@\nnull\n")["wifi_mac_hash"])
        with tempfile.TemporaryDirectory() as t, mock.patch.object(common, "WORK", Path(t)):
            self.assertNotEqual(m["wifi_mac_hash"], detectors.macs("aa:bb:cc:dd:ee:ff\n@@\n")["wifi_mac_hash"])

    def test_props(self):   # synthetic
        p = {"init.svc.vendor.audio-hal": "running", "init.svc.vendor.ril-daemon-mtk": "restarting",
             "ro.crypto.state": "encrypted", "ro.crypto.type": "file", "gsm.sim.state": "READY,ABSENT",
             "ro.build.version.security_patch": "2025-03-05"}
        f = detectors.from_props(p)
        self.assertEqual(f["init_services"]["vendor.ril-daemon-mtk"], "restarting")
        self.assertEqual(f["sim_states"], ["READY", "ABSENT"])
        self.assertEqual(f["system_spl"], "2025-03-05")


class DiffKinds(unittest.TestCase):
    def regs(self, b, c):
        return sorted(f"{f['fact']}:{f['status']}" for f in compare(b, c)["findings"]
                      if f["severity"] == "regression")

    def test_each_kind(self):
        b = {"display_size": "720x1600", "crashing_processes": ["com.foo"], "boot_ms": 20000,
             "ui_janky_pct_settings": 10.0, "dropbox_crashes": {"system_app_crash": 1},
             "init_services": {"vendor.audio-hal": "running", "vendor.x": "stopped"},
             "sim_states": ["READY", "READY"], "client_composition_active": False,
             "wifi_scan_count": 12, "inset_frames": {"statusBars": "[0,0][720,80]"}}
        same = dict(b, crashing_processes=[], boot_ms=29000, ui_janky_pct_settings=19.0)
        self.assertEqual(self.regs(b, same), [])
        bad = {"display_size": "600x1333", "crashing_processes": ["com.foo", "com.android.phone"],
               "boot_ms": 41000, "ui_janky_pct_settings": 47.4,
               "dropbox_crashes": {"system_app_crash": 1, "system_server_crash": 3},
               "init_services": {"vendor.audio-hal": "restarting", "vendor.x": "stopped"},
               "sim_states": ["READY", "ABSENT"], "client_composition_active": True,
               "wifi_scan_count": 0, "inset_frames": {"statusBars": "[0,0][720,45]"}}
        self.assertEqual(self.regs(b, bad), sorted([
            "display_size:differs", "crashing_processes:new", "boot_ms:worse",
            "ui_janky_pct_settings:worse", "dropbox_crashes:new", "init_services:not_running",
            "sim_states:lost", "client_composition_active:appeared", "wifi_scan_count:lost",
            "inset_frames:differs"]))

    def test_every_rule_has_a_known_kind(self):
        kinds = {"set", "map", "count", "bool", "state", "set_new", "equal", "bool_bad", "nonzero",
                 "counts_new", "services_running", "ready_slots", "info_only"}
        for fact, (kind, sev) in FACT_RULES.items():
            k = kind[0] if isinstance(kind, tuple) else kind
            self.assertIn(k, kinds | {"numeric_high"}, fact)
            self.assertIn(sev, ("regression", "info"), fact)


class SplPreflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.p = [mock.patch.object(common, "DEVICES", t / "devices"),
                  mock.patch.object(stages, "JOBS", t / "jobs")]
        for x in self.p:
            x.start()
        self.dev = common.device_dir("a04e")
        common.jdump({"props": {"ro.build.version.security_patch": "2025-04-01"}}, self.dev / "dossier.json")

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_a04e_case_older_gsi_flagged(self):
        r = stages.spl_check("a04e", "2025-03-05")
        self.assertEqual(r["status"], "older")
        self.assertEqual(r["newest_booted"], "2025-04-01")
        self.assertEqual(stages.spl_check("a04e", "2025-04-05")["status"], "ok")
        self.assertEqual(stages.spl_check("a04e", "2025-11-01")["status"], "ok")

    def test_wipe_resets_binding(self):
        common.jdump({"device": "a04e", "history": [{"at": "2026-11-29T16:34:51Z", "step": "flash",
                                                     "note": "wiped userdata, decision 007"}]},
                     Path(stages.JOBS) / "j" / "state.json")
        common.jdump({"taken": "2026-11-29T17:00:00Z", "facts": {"system_spl": "2025-03-05"}},
                     self.dev / "snapshots" / "cand-1.json")
        self.assertEqual(stages.spl_check("a04e", "2025-03-05")["status"], "ok")
        self.assertEqual(stages.spl_check("a04e", "2025-02-01")["status"], "older")


if __name__ == "__main__":
    unittest.main()


class BaselineMerge(unittest.TestCase):
    def test_worse_of_two_stock_runs(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(common, "DEVICES", Path(t)):
            snaps = common.device_dir("d") / "snapshots"
            common.jdump({"facts": {"ui_janky_pct_settings": 8.0, "avc_denials": ["a"], "wifi_scan_count": 0,
                                    "dropbox_crashes": {"system_app_crash": 1}, "display_size": "720x1600"}},
                         snaps / "stock.json")
            common.jdump({"facts": {"ui_janky_pct_settings": 14.0, "avc_denials": ["b"], "wifi_scan_count": 9,
                                    "dropbox_crashes": {"system_app_crash": 2}, "display_size": "720x1600"}},
                         snaps / "stock-recheck.json")
            noisy = stages._merge_behaviour("d", "stock", "stock-recheck")
            f = common.jload(snaps / "stock.json")["facts"]
            self.assertEqual(f["ui_janky_pct_settings"], 14.0)
            self.assertEqual(f["avc_denials"], ["a", "b"])
            self.assertEqual(f["wifi_scan_count"], 9)
            self.assertEqual(f["dropbox_crashes"], {"system_app_crash": 2})
            self.assertNotIn("display_size", noisy)
            self.assertEqual(sorted(noisy), ["avc_denials", "dropbox_crashes", "ui_janky_pct_settings",
                                             "wifi_scan_count"])
