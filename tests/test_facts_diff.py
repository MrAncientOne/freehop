import unittest

from freehop.diff import compare
from freehop.snapshot import facts_from_raw

STOCK = {
    "getprop": "[ro.product.model]: [SM-A042F]\n[ro.serialno]: [SECRET123]\n[ro.board.platform]: [mt6765]\n",
    "features": "feature:android.hardware.camera\nfeature:android.hardware.fingerprint\nfeature:android.hardware.telephony.ims\n",
    "services": "Found 3 services:\n0\tmedia.camera: [android.hardware.ICameraService]\n"
                "1\tandroid.hardware.biometrics.fingerprint.IFingerprint/default: []\n"
                "2\tknox_service: []\n",
    "lshal": "All binderized services\n  vendor.mediatek.hardware.mtkradioex@1.0::IMtkRadioEx/imsSlot1 Y\n",
    "camera": "Number of camera devices: 3\n== Camera device 0 dynamic info:\n== Camera device 1 dynamic info:\n== Camera device 2 dynamic info:\n",
    "sensors": "0x0001) ACCEL | MTK | ver: 1 | type: android.sensor.accelerometer(1)\n"
               "0x0002) PROX | MTK | ver: 1 | type: android.sensor.proximity(8)\n",
    "display": "DisplayModeRecord{mMode={id=1, width=720, height=1600, fps=60.0}}",
    "audio_policy": "AUDIO_DEVICE_OUT_SPEAKER AUDIO_DEVICE_OUT_EARPIECE AUDIO_DEVICE_IN_BUILTIN_MIC",
    "telephony": "mServiceState=... mVoiceRegState=0(IN_SERVICE) mDataRegState=0(IN_SERVICE)",
    "ims": "isImsRegistered: true",
    "fingerprint": "Fingerprint Manager\n sensorType=REAR",
    "face": "Can't find service: face",
    "vibrator": "VibratorManagerService: ...",
    "wifi": "Wifi is enabled",
    "bluetooth": "enabled: true",
    "nfc": "Service nfc: not found",
    "battery": "present: true\nlevel: 80",
    "selinux": "Enforcing\n",
}


def gsi_variant(**changes):
    raw = dict(STOCK)
    raw.update(changes)
    return raw


class Facts(unittest.TestCase):
    def test_extracts_generic_facts(self):
        f = facts_from_raw(STOCK)
        self.assertEqual(f["camera_count"], 3)
        self.assertEqual(f["camera_ids"], ["0", "1", "2"])
        self.assertIn("android.sensor.proximity", f["sensor_types"])
        self.assertEqual(f["display_modes"], ["720x1600@60"])
        self.assertTrue(f["ims_registered"])
        self.assertEqual(f["voice_reg"], "IN_SERVICE")
        self.assertFalse(f["face_service"])
        self.assertFalse(f["nfc_service"])
        self.assertIn("android.hardware.biometrics.fingerprint.IFingerprint/default", f["hals"])
        self.assertIn("vendor.mediatek.hardware.mtkradioex@1.0::IMtkRadioEx/imsSlot1", f["hals"])

    def test_never_records_serials(self):
        f = facts_from_raw(STOCK)
        self.assertNotIn("SECRET123", str(f))

    def test_unparseable_is_unknown_not_false(self):
        f = facts_from_raw(gsi_variant(ims="something unexpected"))
        self.assertIsNone(f["ims_registered"])


class Diff(unittest.TestCase):
    def test_stock_vs_stock_passes(self):
        f = facts_from_raw(STOCK)
        r = compare(f, f)
        self.assertEqual(r["verdict"], "PASS")

    def test_lost_ims_and_camera_are_regressions(self):
        base = facts_from_raw(STOCK)
        cand = facts_from_raw(gsi_variant(
            ims="isImsRegistered: false",
            camera="Number of camera devices: 1\n== Camera device 0 dynamic info:\n"))
        r = compare(base, cand)
        self.assertEqual(r["verdict"], "FAIL")
        facts = {f["fact"] for f in r["findings"] if f["severity"] == "regression"}
        self.assertTrue({"ims_registered", "camera_count", "camera_ids"} <= facts)

    def test_missing_oem_service_is_info(self):
        base = facts_from_raw(STOCK)
        cand = facts_from_raw(gsi_variant(services=STOCK["services"].replace("2\tknox_service: []\n", "")))
        self.assertEqual(compare(base, cand)["verdict"], "PASS")

    def test_exceptions_need_reason_and_apply(self):
        base = facts_from_raw(STOCK)
        cand = facts_from_raw(gsi_variant(features="feature:android.hardware.camera\nfeature:android.hardware.fingerprint\n"))
        exc = [{"fact": "features", "item": "android.hardware.telephony.ims", "reason": "known wall"}]
        r = compare(base, cand, exc)
        self.assertEqual(r["verdict"], "PASS")
        self.assertEqual(r["excepted"], 1)

    def test_unknown_is_not_a_regression(self):
        base = facts_from_raw(STOCK)
        cand = facts_from_raw(gsi_variant(ims=""))
        r = compare(base, cand)
        self.assertIn("ims_registered", r["unknown"])
        self.assertEqual(r["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
