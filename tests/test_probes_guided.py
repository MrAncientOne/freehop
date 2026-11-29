"""Active probes restore what they change; guided tests plan, auto-decide and compare; the
coverage map and the checks can't drift apart."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehop import common, coverage, guided, logs, probes, stages
from freehop.diff import FACT_RULES

FIX = Path(__file__).parent / "fixtures" / "a04e"


class FakePhone:
    """Scripted adb shell. Records every command; state changes only through the commands."""

    def __init__(self, **state):
        self.s = {"wifi": False, "bt": False, "nfc": None, "timeout": "30000", "secure": False,
                  "camera_open": {"0"}, **state}
        self.log = []

    def __call__(self, cmd, timeout=120):
        self.log.append(cmd)
        s = self.s
        out = ""
        if cmd.startswith("dumpsys trust"):
            out = "isSecure=true" if s["secure"] else "isSecure=false"
        elif cmd == "wm size":
            out = "Physical size: 720x1600"
        elif cmd == "settings get system screen_off_timeout":
            out = s["timeout"]
        elif cmd.startswith("settings put system screen_off_timeout"):
            s["timeout"] = cmd.split()[-1]
        elif cmd == "settings delete system screen_off_timeout":
            s["timeout"] = "null"
        elif cmd == "dumpsys SurfaceFlinger":
            s["sf"] = s.get("sf", 1000) + 300
            out = (FIX / "sf-settings-client.txt").read_text().replace("1567", str(s["sf"]))
        elif cmd.startswith("dumpsys gfxinfo") and "reset" not in cmd:
            out = (FIX / "gfxinfo-systemui.txt").read_text()
        elif cmd == "cmd wifi status":
            out = "Wifi is enabled" if s["wifi"] else "Wifi is disabled"
        elif cmd == "svc wifi enable":
            s["wifi"] = True
        elif cmd == "svc wifi disable":
            s["wifi"] = False
        elif cmd == "cmd wifi list-scan-results":
            out = ("    BSSID              Frequency   RSSI   Age(sec)   SSID   Flags\n"
                   "  aa:bb:cc:00:00:01   2437        -50    1.2        home   [WPA2]\n"
                   "  aa:bb:cc:00:00:02   5180        -60    1.2        home5  [WPA2]\n") if s["wifi"] else ""
        elif cmd.startswith("dumpsys bluetooth_manager"):
            out = f"Bluetooth Status\n  enabled: {'true' if s['bt'] else 'false'}\n"
        elif cmd == "svc bluetooth enable":
            s["bt"] = True
        elif cmd == "svc bluetooth disable":
            s["bt"] = False
        elif cmd.startswith("dumpsys nfc"):
            out = "" if s["nfc"] is None else f"mState={'on' if s['nfc'] else 'off'}"
        elif cmd.startswith("am start -W -a android.media.action.STILL_IMAGE_CAMERA"):
            out = "Status: ok\nActivity: org.lineageos.aperture/.CameraLauncher\n"
            s["cam_running"] = True
        elif cmd == "dumpsys media.camera":
            out = "".join(f"Device {i} is open\n" for i in s["camera_open"]) if s.get("cam_running") else ""
        elif cmd.startswith("am force-stop org.lineageos.aperture"):
            s["cam_running"] = False
        elif cmd.startswith("screenrecord"):
            out = "184320" if s.get("encoder", True) else "Encoder failed (err=-38)"
        elif cmd.startswith("cmd vibrator_manager"):
            out = ""
        return 0, out


class Probes(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.patch.object(probes.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def test_all_probes_restore_state(self):
        ph = FakePhone()
        facts, notes = probes.run_all(ph)
        self.assertEqual(notes, {})
        self.assertEqual(ph.s["timeout"], "30000")          # screen timeout restored
        self.assertFalse(ph.s["wifi"])                       # radios back off
        self.assertFalse(ph.s["bt"])
        self.assertFalse(ph.s["cam_running"])
        self.assertEqual(facts["ui_janky_pct_settings"], 47.43)
        self.assertEqual(facts["sf_gpu_missed_delta"], 300)
        self.assertTrue(facts["client_composition_active"])
        self.assertEqual(facts["wifi_bands_seen"], ["2.4", "5"])
        self.assertEqual(facts["wifi_scan_count"], 2)
        self.assertTrue(facts["bt_enable_ok"])
        self.assertIsNone(facts["nfc_enable_ok"])            # no NFC: unknown, not False
        self.assertEqual(facts["camera_opened_ids"], ["0"])
        self.assertTrue(facts["hw_encoder_ok"])
        self.assertTrue(facts["vibrator_cmd_ok"])

    def test_safe_commands_only(self):
        ph = FakePhone()
        probes.run_all(ph)
        self.assertGreater(len(ph.log), 30)          # the probes really ran
        bad = re.compile(r"\b(rm -rf /(?!data/local/tmp)|reboot|wipe|format|service call phone|"
                         r"am start .*CALL|sms send|cmd phone|dd |setprop persist)\b")
        for c in ph.log:
            self.assertIsNone(bad.search(c), c)
            if " rm " in f" {c} ":
                self.assertIn("/data/local/tmp/freehop-", c)

    def test_secure_keyguard_skips_ui_and_restores_nothing(self):
        ph = FakePhone(secure=True)
        facts, notes = probes.run_all(ph, ("ui_jank",))
        self.assertIsNone(facts["ui_janky_pct_settings"])
        self.assertIn("ui_jank_note", notes)
        self.assertNotIn("settings put system screen_off_timeout 120000", ph.log)

    def test_restores_even_when_a_probe_raises(self):
        ph = FakePhone()
        orig = ph.__call__

        def boom(cmd, timeout=120):
            if cmd.startswith("am start -W -a android.settings.SETTINGS"):
                raise RuntimeError("adb dropped")
            return orig(cmd, timeout)
        facts, notes = probes.run_all(boom, ("ui_jank",))
        self.assertIn("ui_jank", notes)
        self.assertEqual(ph.s["timeout"], "30000")

    def test_broken_hardware_reported(self):
        ph = FakePhone(encoder=False, camera_open=set())
        facts, _ = probes.run_all(ph, ("hw_encoder", "camera_open"))
        self.assertFalse(facts["hw_encoder_ok"])
        self.assertEqual(facts["camera_opened_ids"], [])

    def test_cleanup_owned_when_a_restore_is_lost(self):
        """adb drops the restore: the runner sees the mismatch, retries, and reports what's left."""
        ph = FakePhone()
        orig = ph.__call__
        state = {"drop": True}

        def lossy(cmd, timeout=120):
            if state["drop"] and cmd.startswith("settings put system screen_off_timeout 30000"):
                return 1, "error: device offline"      # the probe's own restore is lost
            return orig(cmd, timeout)
        facts, notes = probes.run_all(lossy, ("ui_jank",))
        self.assertEqual(ph.s["timeout"], "120000")     # still changed after the probe
        self.assertIn("cleanup_pending", notes)
        self.assertEqual(notes["cleanup_pending"]["screen_off_timeout"],
                         "settings put system screen_off_timeout 30000")
        state["drop"] = False
        left = probes.restore(ph, {"screen_off_timeout": "30000", "wifi": None, "bluetooth": None, "nfc": None})
        self.assertEqual(left, {})
        self.assertEqual(ph.s["timeout"], "30000")

    def test_unreadable_state_is_unknown_not_unchanged(self):
        def dead(cmd, timeout=120):
            raise RuntimeError("adb gone")
        self.assertEqual(set(probes.read_state(dead).values()), {None})
        self.assertEqual(probes.restore(dead, {"wifi": None, "screen_off_timeout": None,
                                               "bluetooth": None, "nfc": None}), {})

    def test_radio_already_on_is_left_on(self):
        ph = FakePhone(bt=True)
        probes.run_all(ph, ("radios",))
        self.assertTrue(ph.s["bt"])
        self.assertNotIn("svc bluetooth disable", ph.log)


STOCK = {"features": ["android.hardware.telephony", "android.hardware.microphone", "android.hardware.camera",
                      "android.hardware.camera.front", "android.hardware.wifi", "android.hardware.bluetooth",
                      "android.hardware.location.gps", "android.hardware.camera.flash"],
         "audio_devices": ["AUDIO_DEVICE_OUT_WIRED_HEADSET", "AUDIO_DEVICE_OUT_SPEAKER"],
         "sensor_types": ["android.sensor.accelerometer", "android.sensor.proximity", "android.sensor.light"],
         "sim_states": ["READY", "ABSENT"], "emergency_numbers": ["112", "911"], "camera_count": 3,
         "tetherable": ["usb", "wifi"], "validated_transports": ["WIFI"], "crypto_state": "encrypted",
         "ims_registered": False, "nfc_service": False, "fingerprint_service": False,
         "battery_present": True, "volumes": ["emulated"], "vibrator_service": True,
         "inset_frames": {"statusBars": "[0,0][720,80]"}}


class Guided(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(common, "DEVICES", Path(self.tmp.name) / "devices")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_plan_follows_stock_hardware(self):
        ids = {t["id"] for t in guided.plan(STOCK)}
        self.assertIn("AUD-06", ids)        # headset jack on stock
        self.assertIn("TEL-03", ids)        # incoming calls (TrebleDroid #200)
        self.assertIn("TEL-05", ids)        # SMS with screen off (TrebleDroid #240)
        self.assertNotIn("TEL-07", ids)     # no VoLTE on stock: not asked
        self.assertNotIn("NET-08", ids)     # no NFC
        self.assertNotIn("SEC-02", ids)     # no fingerprint
        self.assertNotIn("TEL-09", ids)     # one SIM
        self.assertNotIn("STO-01", ids)     # no SD card
        self.assertNotIn("AUD-07", ids)

    def test_auto_decides_and_human_gets_one_test(self):
        cand = dict(STOCK, inset_frames={"statusBars": "[0,0][720,45]"}, sim_states=["READY", "ABSENT"],
                    validated_transports=[])
        r = guided.next_test("dev", "cand-1", STOCK, cand, "stock")
        done = guided.results("dev", "cand-1")
        self.assertEqual(done["DSP-01"]["result"], "fail")      # the A04e status bar, caught by facts
        self.assertEqual(done["TEL-01"]["result"], "pass")
        self.assertEqual(done["TEL-10"]["result"], "pass")
        self.assertEqual(done["NET-01"]["result"], "fail")      # WIFI validated on stock, not here
        nxt = r["next"]
        self.assertEqual(nxt["session"], "call")              # first applicable session
        self.assertEqual([t["id"] for t in nxt["tests"]], ["TEL-02", "AUD-02", "AUD-03", "SNS-01"])
        self.assertEqual(set(nxt["tests"][0]), {"id", "title", "steps", "passes"})

    def test_fail_needs_a_note_and_compare(self):
        with self.assertRaises(common.RLError):
            guided.record("dev", "cand-1", "AUD-02", "fail")
        guided.record("dev", "stock", "AUD-02", "pass")
        guided.record("dev", "stock", "AUD-04", "fail", "stock recorder app crashed too")
        guided.record("dev", "cand-1", "AUD-02", "fail", "other side heard nothing")
        guided.record("dev", "cand-1", "AUD-04", "fail", "silent recording")
        c = guided.compare("dev", "stock", "cand-1", STOCK)
        self.assertEqual(c["verdict"], "FAIL")
        self.assertEqual([x["test"] for x in c["regressions"]], ["AUD-02"])   # AUD-04 failed on stock
        self.assertIn("AUD-01", c["untested"])

    def test_batterystats(self):   # synthetic, AOSP batterystats format
        t = ("  Time on battery: 1h 5m 0s 0ms (100.0%) realtime, 6m 30s 0ms (10.0%) uptime\n"
             "  Time on battery screen off: 1h 0m 0s 0ms (92.3%) realtime, 3m 0s 0ms (4.6%) uptime\n"
             "  Discharge while screen off: 42 mAh\n")
        self.assertEqual(guided.parse_batterystats(t),
                         {"screen_off_s": 3600, "awake_share": 0.05, "discharge_screen_off_mah": 42})
        self.assertIsNone(guided.parse_batterystats("")["awake_share"])


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(common, "DEVICES", Path(self.tmp.name) / "devices")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_every_test_in_exactly_one_session(self):
        seen = [i for _, ids in guided.SESSIONS.values() for i in ids]
        self.assertEqual(sorted(seen), sorted(guided.BY_ID))
        for tid, pre in guided.REQUIRES.items():
            self.assertIn(tid, guided.BY_ID)
            for x in pre:
                self.assertIn(x, guided.BY_ID)
                self.assertNotIn(tid, guided.REQUIRES.get(x, []), "cycle")

    def test_failed_prerequisite_blocks_dependents(self):
        guided.record("dev", "c", "TEL-02", "fail", "call never connected")
        guided.next_test("dev", "c", STOCK, dict(STOCK), "stock")
        r = guided.results("dev", "c")
        for dep in ("AUD-02", "AUD-03", "SNS-01"):
            self.assertEqual(r[dep]["result"], "blocked")
            self.assertIn("TEL-02", r[dep]["note"])

    def test_needed_filters_to_unproven(self):
        r = guided.next_test("dev", "c", STOCK, dict(STOCK), "stock", needed={"NET-09"})
        self.assertEqual([t["id"] for t in r["next"]["tests"]], ["NET-09"])
        self.assertEqual(r["pending"], 1)


class Coverage(unittest.TestCase):
    """The requirement map and the checks must match exactly."""

    def known_checks(self):
        sigs = {f"sig:{n}" for n, _ in logs.SIGNATURES}
        return set(FACT_RULES) | set(guided.BY_ID) | sigs | coverage.PRE_CHECKS | {"identity"}

    def test_every_requirement_is_checked_and_sourced(self):
        known = self.known_checks()
        self.assertGreater(len(coverage.REQUIREMENTS), 50)
        for rid, (text, level, sources, checks) in coverage.REQUIREMENTS.items():
            self.assertTrue(checks, rid)
            self.assertTrue(sources, rid)
            for s in sources:
                self.assertIn(s, coverage.SOURCES, f"{rid}: unknown source {s}")
            for c in checks:
                self.assertIn(c, known, f"{rid}: check {c} does not exist")

    def test_every_check_serves_a_requirement(self):
        used = {c for v in coverage.REQUIREMENTS.values() for c in v[3]}
        for tid in guided.BY_ID:
            self.assertIn(tid, used, f"guided test {tid} is tied to no requirement")
        for fact in FACT_RULES:
            self.assertIn(fact, used, f"diff fact {fact} is tied to no requirement")

    def test_los_musts_present(self):
        """Every MUST area from the LineageOS device support requirements has an entry."""
        los = {r for r, v in coverage.REQUIREMENTS.items() if "LOS" in v[2]}
        for area in ("audio-media", "audio-call", "ril-calls", "ril-emergency", "crypto", "wifi",
                     "wifi-mac", "hotspot", "usb-mtp", "gps", "bt", "bt-mac", "camera", "video",
                     "codecs", "display-res", "nfc", "fingerprint", "sensors", "sdcard", "selinux",
                     "deep-sleep", "stability"):
            self.assertIn(area, los)

    def test_guided_tests_never_dial_emergency(self):
        self.assertGreater(len(guided.TESTS), 40)
        for t in guided.TESTS:
            text = (t["steps"] + t["passes"]).lower()
            if "emergency" in text:
                self.assertIn("not", text, t["id"])
            self.assertNotRegex(text, r"\b(call|dial) (112|911|999|100)\b", t["id"])


if __name__ == "__main__":
    unittest.main()
