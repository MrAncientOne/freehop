"""Active probes: short, reversible actions that exercise hardware the passive snapshot only
sees as "present". Run identically on stock and on the candidate, so the diff compares behaviour.

Rules: every probe restores what it changed (settings, radios, apps), touches nothing in
/data except /data/local/tmp/freehop-*, never places calls or sends messages, and returns
None for anything it could not measure. Facts here are behaviour, not configuration.
"""
from __future__ import annotations

import re
import time

from . import detectors

SCROLL = "input swipe {x} {y1} {x} {y2} 300"


def _wm_size(sh) -> tuple[int, int]:
    m = re.search(r"(\d+)x(\d+)", sh("wm size")[1])
    return (int(m.group(1)), int(m.group(2))) if m else (720, 1600)


def _secure_keyguard(sh) -> bool:
    out = sh("dumpsys trust 2>/dev/null | grep -i 'secure'; locksettings get-disabled 2>/dev/null")[1]
    return bool(re.search(r"isSecure\W+true|secure=true|deviceSecure=1", out, re.I))


def ui_jank(sh) -> dict:
    """The A04e session's own workload: notification shade cycles + Settings scrolls, measured
    with gfxinfo (janky %, p90) and SurfaceFlinger missed-frame deltas and composition type."""
    keys = ("ui_janky_pct_settings", "ui_p90_ms_settings", "ui_janky_pct_shade", "ui_p90_ms_shade",
            "sf_gpu_missed_delta", "sf_hwc_missed_delta", "client_composition_active")
    if _secure_keyguard(sh):
        return {k: None for k in keys} | {"_note": "secure lock screen: UI workload needs it unlocked"}
    w, h = _wm_size(sh)
    old = sh("settings get system screen_off_timeout")[1].strip()
    out: dict = {}
    try:
        sh("settings put system screen_off_timeout 120000")
        sh("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; input keyevent KEYCODE_HOME; "
           "cmd statusbar collapse")
        time.sleep(1)
        sf0 = detectors.surfaceflinger(sh("dumpsys SurfaceFlinger")[1])
        sh("dumpsys gfxinfo com.android.systemui reset")
        for _ in range(6):
            sh("cmd statusbar expand-notifications; sleep 0.6; cmd statusbar collapse; sleep 0.6")
        shade = detectors.gfxinfo(sh("dumpsys gfxinfo com.android.systemui")[1])
        sh("am start -W -a android.settings.SETTINGS")
        time.sleep(1.5)
        sh("dumpsys gfxinfo com.android.settings reset")
        x, y1, y2 = w // 2, int(h * 0.78), int(h * 0.28)
        for _ in range(4):
            sh(SCROLL.format(x=x, y1=y1, y2=y2) + "; sleep 0.5; " + SCROLL.format(x=x, y1=y2, y2=y1)
               + "; sleep 0.5")
        settings = detectors.gfxinfo(sh("dumpsys gfxinfo com.android.settings")[1])
        sf1 = detectors.surfaceflinger(sh("dumpsys SurfaceFlinger")[1])
        out = {"ui_janky_pct_settings": settings["janky_pct"], "ui_p90_ms_settings": settings["p90_ms"],
               "ui_janky_pct_shade": shade["janky_pct"], "ui_p90_ms_shade": shade["p90_ms"],
               "client_composition_active": sf1["client_composition"]}
        for k in ("gpu", "hwc"):
            a, b = sf0.get(f"sf_{k}_missed"), sf1.get(f"sf_{k}_missed")
            out[f"sf_{k}_missed_delta"] = (b - a) if a is not None and b is not None else None
    finally:
        sh("am force-stop com.android.settings; input keyevent KEYCODE_HOME")
        sh("settings delete system screen_off_timeout" if old in ("", "null")
           else f"settings put system screen_off_timeout {old}")
    return out


def wifi_scan(sh) -> dict:
    was = "enabled" in sh("cmd wifi status")[1].split("\n")[0]
    try:
        if not was:
            sh("svc wifi enable")
            time.sleep(4)
        sh("cmd wifi start-scan")
        time.sleep(6)
        res = sh("cmd wifi list-scan-results")[1]
    finally:
        if not was:
            sh("svc wifi disable")
    freqs = [int(f) for f in re.findall(r"\s(2\d{3}|5\d{3}|6\d{3}|7\d{3})\s", res)]
    bands = sorted({"2.4" if f < 3000 else "5" if f < 5925 else "6" for f in freqs})
    lines = [l for l in res.splitlines()[1:] if l.strip()]
    return {"wifi_scan_count": len(lines) if res.strip() else None,
            "wifi_bands_seen": bands or None, "wifi_enable_ok": None if was else
            ("enabled" in sh("cmd wifi status")[1] or bool(lines))}


def radio_toggle(sh, name: str, on: str, off: str, state_cmd: str, on_re: str, wait: float = 6) -> bool | None:
    """Turn a radio on if it is off, check it reports on, put it back. True/False/None."""
    st = sh(state_cmd)[1]
    if not st.strip():
        return None
    if re.search(on_re, st):
        return True
    try:
        sh(on)
        end = time.time() + wait
        while time.time() < end:
            if re.search(on_re, sh(state_cmd)[1]):
                return True
            time.sleep(1)
        return False
    finally:
        sh(off)


def camera_open(sh) -> dict:
    """Launch the default still-camera intent and see which camera devices actually open."""
    opened: set[str] = set()
    pkg = None
    for extra in ("", " --ei android.intent.extras.CAMERA_FACING 1 --ez android.intent.extra.USE_FRONT_CAMERA true"):
        out = sh(f"am start -W -a android.media.action.STILL_IMAGE_CAMERA{extra}")[1]
        m = re.search(r"Activity:\s*([\w.]+)/", out)
        pkg = pkg or (m.group(1) if m else None)
        time.sleep(4)
        cams = sh("dumpsys media.camera")[1]
        opened |= set(re.findall(r"Device (\S+?) is open", cams))
        opened |= set(re.findall(r"Camera ID:\s*(\S+)[^\n]*\n[^\n]*(?:Client|PID)", cams))
        if pkg:
            sh(f"am force-stop {pkg}")
        sh("input keyevent KEYCODE_HOME")
    return {"camera_opened_ids": sorted(opened) if pkg else None, "camera_app": pkg}


def hw_encoder(sh) -> dict:
    """screenrecord drives the hardware AVC encoder through MediaCodec."""
    f = "/data/local/tmp/freehop-enc.mp4"
    rc, out = sh(f"screenrecord --time-limit 2 {f} 2>&1; stat -c %s {f} 2>/dev/null; rm -f {f}")
    sizes = [int(x) for x in re.findall(r"^(\d+)$", out, re.M)]
    return {"hw_encoder_ok": (bool(sizes) and sizes[-1] > 1000) if out is not None else None}


def vibrate(sh) -> dict:
    rc, out = sh("cmd vibrator_manager synced oneshot 120 2>&1")
    if re.search(r"Unknown command|not found|Can't find service", out, re.I):
        rc, out = sh("cmd vibrator vibrate 120 2>&1")
    return {"vibrator_cmd_ok": rc == 0 and not re.search(r"error|exception|fail", out, re.I)}


PROBES = ("ui_jank", "wifi_scan", "radios", "camera_open", "hw_encoder", "vibrate")


def run_all(shell_fn, only: tuple[str, ...] = PROBES) -> tuple[dict, dict]:
    """shell_fn(cmd) -> (rc, output). Returns (facts, raw notes). A failing probe is unknown."""
    facts: dict = {}
    notes: dict = {}

    def sh(cmd, timeout=120):
        return shell_fn(cmd, timeout)

    steps = {
        "ui_jank": lambda: ui_jank(sh),
        "wifi_scan": lambda: wifi_scan(sh),
        "radios": lambda: {
            "bt_enable_ok": radio_toggle(sh, "bt", "svc bluetooth enable", "svc bluetooth disable",
                                         "dumpsys bluetooth_manager | head -20", r"enabled:\s*true", 10),
            "nfc_enable_ok": radio_toggle(sh, "nfc", "svc nfc enable", "svc nfc disable",
                                          "dumpsys nfc 2>/dev/null | grep -i 'mState'", r"mState=(on|3)\b", 8)},
        "camera_open": lambda: camera_open(sh),
        "hw_encoder": lambda: hw_encoder(sh),
        "vibrate": lambda: vibrate(sh),
    }
    for name in only:
        try:
            r = steps[name]()
            notes.update({f"{name}{k}": v for k, v in r.items() if k.startswith("_")})
            facts.update({k: v for k, v in r.items() if not k.startswith("_")})
        except Exception as e:   # a probe must never break the snapshot
            notes[name] = f"probe failed: {e}"[:300]
    return facts, notes
