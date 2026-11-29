"""Guided tests: what only a person (or a second phone, a SIM, a PC, the outdoors) can check.

Each test applies only when the stock baseline shows the hardware (`applies` reads stock facts),
is run on stock and again on every candidate, and passes on the candidate only if it passed on
stock. Where adb can observe the result, `auto` checks it so the human only does the physical
part. The agent asks for ONE test at a time (`next_test`), so the context holds one step, not
the whole matrix. Sources for every test are in coverage.py.
"""
from __future__ import annotations

import re

from .common import RLError, device_dir, jdump, jload, now

RESULTS = {"pass", "fail", "na", "skip", "blocked"}


def _has(facts: dict, key: str, item: str | None = None) -> bool:
    v = facts.get(key)
    if item is None:
        return bool(v)
    return bool(v) and any(item in x for x in v)


def _feature(f, name):
    return _has(f, "features", name)


def _audio(f, dev):
    return _has(f, "audio_devices", dev)


def _sensor(f, s):
    return _has(f, "sensor_types", s)


# id, area, title, applies(stock_facts), steps (human), pass condition, auto (adb check key)
TESTS: list[dict] = [
    # --- audio
    dict(id="AUD-01", area="audio", title="Media playback through the loudspeaker",
         applies=lambda f: True,
         steps="Play any song or video at 60% volume with nothing plugged in.",
         passes="Clear sound from the loudspeaker, no crackle, volume keys change the level."),
    dict(id="AUD-02", area="audio", title="Earpiece audio in a call, both directions",
         applies=lambda f: _feature(f, "android.hardware.telephony"),
         steps="Call a second phone. Hold this phone to your ear. Talk both ways for 20 s.",
         passes="You hear the other side in the earpiece, and they hear you clearly, no echo."),
    dict(id="AUD-03", area="audio", title="Speakerphone in a call",
         applies=lambda f: _feature(f, "android.hardware.telephony"),
         steps="In the same call, switch to speaker. Talk both ways.",
         passes="Loud and clear both ways; no echo heard on the other phone."),
    dict(id="AUD-04", area="audio", title="Microphone recording (voice recorder)",
         applies=lambda f: _feature(f, "android.hardware.microphone"),
         steps="Record 10 s of speech in a voice recorder app, then play it back.",
         passes="The recording has your voice at a normal level, no hiss or silence."),
    dict(id="AUD-05", area="audio", title="Microphone while recording video",
         applies=lambda f: _feature(f, "android.hardware.camera"),
         steps="Record a 10 s video with the rear camera while talking; play it back.",
         passes="The video has sound with your voice."),
    dict(id="AUD-06", area="audio", title="Wired headphones: detection, playback, headset mic",
         applies=lambda f: _audio(f, "WIRED_HEADSET") or _audio(f, "WIRED_HEADPHONE"),
         steps="Plug wired headphones in during playback; then make a short call using the headset mic.",
         passes="Audio switches to the headphones on plug-in and back on unplug; the headset mic is heard in the call.",
         auto="headset"),
    dict(id="AUD-07", area="audio", title="USB-C audio adapter or headset",
         applies=lambda f: _audio(f, "USB_HEADSET") or _audio(f, "USB_DEVICE"),
         steps="Plug a USB-C headset or adapter in during playback.",
         passes="Audio plays through it."),
    dict(id="AUD-08", area="audio", title="Ringtone, notification sound and vibration",
         applies=lambda f: True,
         steps="Have someone call or message this phone with the ringer on.",
         passes="It rings and vibrates as it did on stock."),
    # --- telephony
    dict(id="TEL-01", area="telephony", title="SIM detected in every slot used on stock",
         applies=lambda f: bool(f.get("sim_states")),
         steps="Nothing to do if the SIM is inserted.", passes="Each SIM slot that was READY on stock is READY.",
         auto="sim"),
    dict(id="TEL-02", area="telephony", title="Outgoing call",
         applies=lambda f: _feature(f, "android.hardware.telephony"),
         steps="Call a second phone (not an emergency number).", passes="It connects and rings the other phone."),
    dict(id="TEL-03", area="telephony", title="Incoming call rings and can be answered",
         applies=lambda f: _feature(f, "android.hardware.telephony"),
         steps="Lock this phone, screen off. Call it from a second phone. Answer from the lock screen.",
         passes="It rings, shows the caller, and answering connects audio both ways."),
    dict(id="TEL-04", area="telephony", title="Send an SMS",
         applies=lambda f: _feature(f, "android.hardware.telephony.messaging") or _feature(f, "android.hardware.telephony"),
         steps="Send an SMS to a second phone.", passes="It arrives."),
    dict(id="TEL-05", area="telephony", title="Receive an SMS with the screen off",
         applies=lambda f: _feature(f, "android.hardware.telephony.messaging") or _feature(f, "android.hardware.telephony"),
         steps="Screen off for 2 minutes. Send an SMS to this phone from a second phone. Wait 1 minute.",
         passes="It arrives within a minute and shows a notification."),
    dict(id="TEL-06", area="telephony", title="Mobile data",
         applies=lambda f: _feature(f, "android.hardware.telephony.data") or _feature(f, "android.hardware.telephony"),
         steps="Turn Wi-Fi off and open a web page.", passes="The page loads over mobile data.", auto="cell_data"),
    dict(id="TEL-07", area="telephony", title="VoLTE call",
         applies=lambda f: f.get("ims_registered") is True,
         steps="Make a call with 4G/LTE showing; check the status bar or call screen for VoLTE/HD.",
         passes="The call stays on LTE (VoLTE) as it did on stock.", auto="ims"),
    dict(id="TEL-08", area="telephony", title="Wi-Fi calling",
         applies=lambda f: f.get("ims_registered") is True,
         steps="Only if you used Wi-Fi calling on stock: enable it, mobile signal weak or airplane+Wi-Fi, call.",
         passes="The call goes over Wi-Fi."),
    dict(id="TEL-09", area="telephony", title="Second SIM: calls and data on the other slot",
         applies=lambda f: len([s for s in (f.get("sim_states") or []) if s == "READY"]) >= 2,
         steps="Switch the default for calls and data to the other SIM; repeat a call and a web page.",
         passes="Both work on the second SIM."),
    dict(id="TEL-10", area="telephony", title="Emergency numbers known (never dial them)",
         applies=lambda f: bool(f.get("emergency_numbers")),
         steps="Nothing. Do NOT call an emergency number to test.",
         passes="The stock emergency numbers are present.", auto="emergency"),
    # --- connectivity
    dict(id="NET-01", area="wifi", title="Wi-Fi connects and loads pages",
         applies=lambda f: _feature(f, "android.hardware.wifi"),
         steps="Connect to your Wi-Fi.", passes="Connected and validated (no 'no internet').", auto="wifi"),
    dict(id="NET-02", area="wifi", title="Wi-Fi hotspot",
         applies=lambda f: "wifi" in (f.get("tetherable") or []),
         steps="Turn on the hotspot; connect a laptop or second phone; load a page on it.",
         passes="The other device gets internet through this phone."),
    dict(id="NET-03", area="usb", title="USB file transfer (MTP)",
         applies=lambda f: True,
         steps="Unlock the phone, choose 'File transfer' in the USB notification, open it on the PC, copy a photo.",
         passes="The PC shows the phone's storage and the copy works."),
    dict(id="NET-04", area="usb", title="USB tethering",
         applies=lambda f: "usb" in (f.get("tetherable") or []),
         steps="Enable USB tethering with mobile data on; on the PC, open a page with Wi-Fi off.",
         passes="The PC has internet through the phone."),
    dict(id="NET-05", area="bluetooth", title="Bluetooth headphones or speaker",
         applies=lambda f: _feature(f, "android.hardware.bluetooth"),
         steps="Pair Bluetooth headphones or a speaker and play music for a minute.",
         passes="Pairs, plays without dropouts, stays connected; SystemUI does not crash."),
    dict(id="NET-06", area="bluetooth", title="Bluetooth audio in a call",
         applies=lambda f: _feature(f, "android.hardware.bluetooth") and _feature(f, "android.hardware.telephony"),
         steps="With Bluetooth headphones connected, make a short call.",
         passes="Both sides hear each other through the headset."),
    dict(id="NET-07", area="bluetooth", title="Bluetooth tethering",
         applies=lambda f: "bluetooth" in (f.get("tetherable") or []),
         steps="Enable Bluetooth tethering; connect a laptop; load a page.", passes="The laptop gets internet."),
    dict(id="NET-08", area="nfc", title="NFC reads a tag or card",
         applies=lambda f: f.get("nfc_service") is True,
         steps="Hold an NFC tag, transit card or bank card to the back of the phone with NFC on.",
         passes="The phone reacts (sound, tag dialog or app)."),
    dict(id="NET-09", area="gps", title="GPS fix outdoors",
         applies=lambda f: _feature(f, "android.hardware.location.gps"),
         steps="Outdoors with a clear sky, open a maps app with Wi-Fi and data off for 2 minutes.",
         passes="A location fix within about 2 minutes, accuracy under 20 m."),
    # --- camera
    dict(id="CAM-01", area="camera", title="Every rear lens takes a photo",
         applies=lambda f: (f.get("camera_count") or 0) >= 1,
         steps="In the camera app, take a photo with each rear lens stock had (main, wide, macro, depth, zoom).",
         passes="Each lens stock offered gives a sharp photo; none missing."),
    dict(id="CAM-02", area="camera", title="Front camera photo",
         applies=lambda f: _feature(f, "android.hardware.camera.front"),
         steps="Take a selfie.", passes="Sharp photo, correct orientation."),
    dict(id="CAM-03", area="camera", title="Rear and front video recording",
         applies=lambda f: _feature(f, "android.hardware.camera"),
         steps="Record 10 s with the rear camera and 10 s with the front; play both back.",
         passes="Both play smoothly with sound, at the resolution stock offered."),
    dict(id="CAM-04", area="camera", title="Flash and flashlight",
         applies=lambda f: _feature(f, "android.hardware.camera.flash"),
         steps="Toggle the flashlight from quick settings; take a photo with flash on.",
         passes="The torch lights; the flash fires."),
    dict(id="CAM-05", area="camera", title="Photo parity with stock (parity kit)",
         applies=lambda f: _feature(f, "android.hardware.camera"),
         steps="Run the parity-kit photo session (research §5b): same printed page, same lamp, same stand.",
         passes="Sharpness and colour within the kit's thresholds of the stock photos."),
    # --- display, touch, sensors
    dict(id="DSP-01", area="display", title="Status bar, notch and corners",
         applies=lambda f: True,
         steps="Look at the top edge in portrait and landscape.",
         passes="Clock and icons clear of the camera cutout and rounded corners, same as stock.", auto="insets"),
    dict(id="DSP-02", area="display", title="Brightness range",
         applies=lambda f: True,
         steps="Drag the brightness slider fully down, then fully up, indoors next to the stock-day photo or a second phone.",
         passes="Minimum is usable in the dark, maximum about as bright as stock, the whole slider changes brightness."),
    dict(id="DSP-03", area="display", title="Auto-brightness follows light",
         applies=lambda f: _sensor(f, "light"),
         steps="Enable adaptive brightness; cover the top of the phone, then shine a lamp on it.",
         passes="Brightness falls when covered and rises in light within a few seconds."),
    dict(id="DSP-04", area="display", title="Screen off/on 20 times, touch after wake",
         applies=lambda f: True,
         steps="Press power to sleep and wake 20 times; after each wake, swipe to unlock.",
         passes="Screen and touch respond every time, no freeze, SystemUI never restarts."),
    dict(id="DSP-05", area="display", title="Refresh rate",
         applies=lambda f: len(f.get("display_modes") or []) > 1,
         steps="Set the highest refresh rate stock offered; scroll a long list.",
         passes="The higher rate is selectable and scrolling is as smooth as stock."),
    dict(id="DSP-06", area="display", title="Double-tap to wake / always-on display (if stock had them)",
         applies=lambda f: True,
         steps="Only if stock had it: enable double-tap to wake or AOD; test with the screen off.",
         passes="Works like stock, or mark na."),
    dict(id="SNS-01", area="sensors", title="Proximity turns the screen off in a call",
         applies=lambda f: _sensor(f, "proximity"),
         steps="During a call, cover the top of the screen with your hand, then uncover.",
         passes="Screen goes black when covered and comes back when uncovered."),
    dict(id="SNS-02", area="sensors", title="Auto-rotate",
         applies=lambda f: _sensor(f, "accelerometer"),
         steps="Enable auto-rotate; turn the phone sideways in a gallery or browser.",
         passes="The screen rotates."),
    dict(id="SNS-03", area="sensors", title="Compass and gyroscope",
         applies=lambda f: _sensor(f, "magnetic_field") or _sensor(f, "gyroscope"),
         steps="Open a maps app; turn around; the direction arrow should follow.",
         passes="The heading follows you as on stock."),
    dict(id="SNS-04", area="sensors", title="Vibration",
         applies=lambda f: f.get("vibrator_service") is True,
         steps="Type on the keyboard with haptics on; receive a notification on vibrate.",
         passes="You feel the vibration."),
    dict(id="KEY-01", area="input", title="Hardware buttons",
         applies=lambda f: True,
         steps="Press volume up/down, power, long-press power; and any extra key stock had.",
         passes="Each does what it did on stock."),
    # --- security
    dict(id="SEC-01", area="security", title="Screen lock survives a reboot",
         applies=lambda f: True,
         steps="Set a PIN. Reboot. Unlock with the PIN. Open a file you created before the reboot.",
         passes="The PIN is accepted after reboot and your files are there."),
    dict(id="SEC-02", area="security", title="Fingerprint enrol and unlock",
         applies=lambda f: f.get("fingerprint_service") is True,
         steps="Enrol a finger in Settings > Security; lock; unlock with it 5 times.",
         passes="Enrolment completes; unlock works at least 4 of 5 times."),
    dict(id="SEC-03", area="security", title="Storage encrypted",
         applies=lambda f: f.get("crypto_state") == "encrypted",
         steps="Nothing.", passes="Encrypted like stock.", auto="crypto"),
    # --- power and stability
    dict(id="PWR-01", area="power", title="Deep sleep with the screen off",
         applies=lambda f: f.get("battery_present") is True,
         steps="Charge above 50%. Run `./rl guided start-soak <job>`. Unplug USB, screen off, leave it 1 hour. "
               "Plug back in and record.",
         passes="Awake less than 10% of the screen-off time (stock comparable), drain similar to stock.",
         auto="soak"),
    dict(id="PWR-02", area="power", title="Charging, and charging while powered off",
         applies=lambda f: f.get("battery_present") is True,
         steps="Plug the charger in while on; then power off and plug it in.",
         passes="Charges while on; shows the charging screen when off and boots normally afterwards."),
    dict(id="STB-01", area="stability", title="Three cold boots and three reboots",
         applies=lambda f: True,
         steps="Power off and on three times; reboot from the power menu three times.",
         passes="Every boot reaches the lock screen; no boot loop.", auto="boots"),
    dict(id="STB-02", area="stability", title="A day of normal use",
         applies=lambda f: True,
         steps="Use the phone normally for 24 hours.",
         passes="No spontaneous reboot and no repeated 'app keeps stopping'.", auto="dropbox"),
    dict(id="STO-01", area="storage", title="SD card",
         applies=lambda f: "public" in (f.get("volumes") or []),
         steps="With the SD card stock used inserted, open it in Files; copy a file to it.",
         passes="Mounted and writable.", auto="sdcard"),
    dict(id="MED-01", area="media", title="Video playback and streaming",
         applies=lambda f: True,
         steps="Play a local 1080p video and a streaming video (YouTube or similar) for a minute each.",
         passes="Smooth playback with sound; no green frames."),
]

# Sessions: tests that share one setup are asked together (one call covers earpiece, speaker,
# proximity and microphone), so a human does a dozen short sessions, not fifty separate steps.
SESSIONS = {
    "call": ("Make one call to a second phone (not an emergency number)",
             ["TEL-02", "AUD-02", "AUD-03", "SNS-01", "TEL-07"]),
    "incoming": ("Have a second phone call and message this one", ["TEL-03", "AUD-08", "TEL-04", "TEL-05"]),
    "local-audio": ("Sound, buttons and vibration on the phone itself",
                    ["AUD-01", "AUD-04", "AUD-06", "AUD-07", "KEY-01", "SNS-04"]),
    "camera": ("Camera app session", ["CAM-01", "CAM-02", "CAM-03", "CAM-04", "AUD-05", "CAM-05"]),
    "bluetooth": ("With Bluetooth headphones or a speaker", ["NET-05", "NET-06", "NET-07"]),
    "network": ("Wi-Fi, mobile data and SIMs", ["NET-01", "TEL-06", "NET-02", "TEL-08", "TEL-09", "TEL-01", "TEL-10"]),
    "pc": ("With the phone plugged into the PC", ["NET-03", "NET-04"]),
    "display": ("Screen, sensors and touch", ["DSP-01", "DSP-02", "DSP-03", "DSP-04", "DSP-05", "DSP-06",
                                              "SNS-02", "SNS-03"]),
    "security": ("Lock screen and fingerprint", ["SEC-01", "SEC-02", "SEC-03"]),
    "outdoors": ("Outdoors with a clear sky", ["NET-09"]),
    "power": ("Battery and charging", ["PWR-02", "PWR-01"]),
    "daily": ("Reboots, storage, NFC, video and a day of use", ["STB-01", "STO-01", "NET-08", "MED-01", "STB-02"]),
}
# A test that depends on another is not asked when that one failed: the root cause is reported.
REQUIRES = {"AUD-02": ["TEL-02"], "AUD-03": ["TEL-02"], "SNS-01": ["TEL-02"], "TEL-07": ["TEL-02"],
            "NET-06": ["NET-05", "TEL-02"], "CAM-03": ["CAM-01"], "AUD-05": ["CAM-01"],
            "CAM-05": ["CAM-01"], "NET-04": ["NET-03"], "TEL-08": ["NET-01"]}
for _name, (_title, _ids) in SESSIONS.items():
    for _i in _ids:
        next(t for t in TESTS if t["id"] == _i)["session"] = _name

BY_ID = {t["id"]: t for t in TESTS}


def plan(stock_facts: dict) -> list[dict]:
    """The tests that apply to this phone, judged from the stock baseline only."""
    out = []
    for t in TESTS:
        try:
            ok = t["applies"](stock_facts)
        except Exception:
            ok = True   # if the facts can't tell, ask rather than silently skip
        if ok:
            out.append({k: t[k] for k in ("id", "area", "title", "steps", "passes")} |
                       ({"auto": t["auto"]} if t.get("auto") else {}))
    return out


# ---- automatic verdicts from facts (the human does only the physical part) ----------------

def auto_verdict(key: str, stock: dict, cand: dict) -> tuple[str, str] | None:
    """(result, evidence) when facts alone decide the test, else None."""
    def same_or_better_set(k):
        b, c = set(stock.get(k) or []), set(cand.get(k) or [])
        return ("pass", f"{k}: {sorted(c)}") if b <= c else ("fail", f"{k} missing {sorted(b - c)}")
    if key == "sim":
        b, c = stock.get("sim_states") or [], cand.get("sim_states") or []
        lost = [i for i, s in enumerate(b) if s == "READY" and (i >= len(c) or c[i] != "READY")]
        return ("fail", f"slots not READY: {lost}") if lost else ("pass", f"sim_states {c}")
    if key == "emergency":
        return same_or_better_set("emergency_numbers")
    if key == "wifi":
        if "WIFI" in (stock.get("validated_transports") or []):
            return ("pass", "WIFI validated") if "WIFI" in (cand.get("validated_transports") or []) \
                else ("fail", "Wi-Fi not validated (no internet)")
    if key == "cell_data":
        if "CELLULAR" in (stock.get("validated_transports") or []):
            return ("pass", "CELLULAR validated") if "CELLULAR" in (cand.get("validated_transports") or []) \
                else None   # Wi-Fi may be preferred: ask the human
    if key == "ims" and stock.get("ims_registered") is True:
        return ("pass", "IMS registered") if cand.get("ims_registered") is True else ("fail", "IMS not registered")
    if key == "crypto":
        return ("pass", "encrypted") if cand.get("crypto_state") == "encrypted" else ("fail", f"crypto_state {cand.get('crypto_state')}")
    if key == "insets":
        b, c = stock.get("inset_frames"), cand.get("inset_frames")
        if b and c:
            diff = {k: (b[k], c.get(k)) for k in b if b[k] != c.get(k)}
            return ("fail", f"inset frames differ {diff}") if diff else None   # equal: human still looks
    if key == "sdcard":
        return ("pass", "public volume mounted") if "public" in (cand.get("volumes") or []) else None
    if key == "dropbox":
        bad = {k: v for k, v in (cand.get("dropbox_crashes") or {}).items()
               if k in ("system_server_crash", "system_server_watchdog", "SYSTEM_RESTART", "system_server_anr")}
        return ("fail", f"system-level crashes {bad}") if bad else None
    return None


def parse_batterystats(text: str) -> dict:
    """Screen-off awake share from `dumpsys batterystats`: uptime/realtime while screen off."""
    m = re.search(r"Time on battery screen off:\s*(.+?)\s+\(([\d.]+)%\)\s+realtime,\s*(.+?)\s+\(([\d.]+)%\)\s+uptime",
                  text)
    d = re.search(r"Discharge while screen off:\s*(\d+)", text)

    def secs(s):
        t = 0
        for v, u in re.findall(r"(\d+)(d|h|m|s|ms)\b", s):
            t += int(v) * {"d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}[u]
        return t
    if not m:
        return {"screen_off_s": None, "awake_share": None, "discharge_screen_off_mah": None}
    real, up = secs(m.group(1)), secs(m.group(3))
    return {"screen_off_s": real, "awake_share": round(up / real, 3) if real else None,
            "discharge_screen_off_mah": int(d.group(1)) if d else None}


# ---- result store --------------------------------------------------------------------------

def _path(device: str, label: str):
    return device_dir(device) / "guided" / f"{label}.json"


def results(device: str, label: str) -> dict:
    return jload(_path(device, label), default={})


def record(device: str, label: str, test_id: str, result: str, note: str = "",
           evidence: str = "") -> dict:
    if test_id not in BY_ID:
        raise RLError(f"unknown guided test {test_id}")
    if result not in RESULTS:
        raise RLError(f"result must be one of {sorted(RESULTS)}")
    if result == "fail" and len(note.strip()) < 10:
        raise RLError("a fail needs a note saying what happened (what you saw or heard)")
    r = results(device, label)
    r[test_id] = {"result": result, "note": note, "evidence": evidence, "at": now()}
    jdump(r, _path(device, label))
    return r[test_id]


def next_test(device: str, label: str, stock_facts: dict, cand_facts: dict | None = None,
              baseline_label: str | None = None, needed: set[str] | None = None) -> dict:
    """The next session for this label. Auto-decidable tests are recorded on the way, tests whose
    prerequisite failed are recorded as blocked, and when `needed` is given (from the coverage
    map) only tests that can still prove an unproven requirement are asked."""
    done = results(device, label)
    base = results(device, baseline_label) if baseline_label else {}
    plan_ = plan(stock_facts)
    pending = []
    for t in plan_:
        tid = t["id"]
        if tid in done:
            continue
        if baseline_label and base.get(tid, {}).get("result") in ("na", "skip", "fail"):
            continue   # not working on stock either: not a regression to chase
        if cand_facts is not None and t.get("auto"):
            v = auto_verdict(t["auto"], stock_facts, cand_facts)
            if v:
                record(device, label, tid, v[0], f"auto: {v[1]}", "facts")
                done = results(device, label)
                continue
        failed_pre = [r for r in REQUIRES.get(tid, []) if done.get(r, {}).get("result") == "fail"]
        if failed_pre:
            record(device, label, tid, "blocked", f"not run: {', '.join(failed_pre)} failed first")
            done = results(device, label)
            continue
        if needed is not None and tid not in needed:
            continue   # an automatic proof already covers every requirement this test serves
        pending.append(t)
    total = len(plan_)
    if not pending:
        return {"pending": 0, "total": total, "next": None}
    order = list(SESSIONS)
    sess = min((BY_ID[t["id"]].get("session") for t in pending),
               key=lambda x: order.index(x) if x in order else len(order))
    ids = SESSIONS[sess][1]
    group = sorted((t for t in pending if BY_ID[t["id"]].get("session") == sess),
                   key=lambda t: ids.index(t["id"]))   # prerequisites first, as listed
    return {"pending": len(pending), "total": total,
            "next": {"session": sess, "setup": SESSIONS[sess][0] if sess else None,
                     "tests": [{k: t[k] for k in ("id", "title", "steps", "passes")} for t in group]}}


def compare(device: str, baseline: str, candidate: str, stock_facts: dict) -> dict:
    """A candidate fail is a regression unless the same test failed (or was na) on stock.
    Running the guided tests on stock is optional: the plan already says the hardware exists,
    so an untested stock result counts as 'worked on stock' (noted, so a human can confirm)."""
    b, c = results(device, baseline), results(device, candidate)
    regs, untested = [], []
    for t in plan(stock_facts):
        tid = t["id"]
        br, cr = b.get(tid), c.get(tid)
        if br and br["result"] in ("fail", "na", "skip"):
            continue
        if not cr:
            untested.append(tid)
        elif cr["result"] == "fail":
            regs.append({"test": tid, "title": t["title"], "note": cr.get("note", ""),
                         "stock": br["result"] if br else "not tested (hardware present)"})
    return {"verdict": "FAIL" if regs else ("INCOMPLETE" if untested else "PASS"),
            "regressions": regs, "untested": untested}
