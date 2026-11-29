"""Tier-0 structural snapshot: run read-only adb commands, keep raw output, extract facts.

Facts are deliberately generic (sets of names, counts, booleans) so the same extractor works
on stock and on any GSI. A fact that cannot be parsed is recorded as None ("unknown"), never
guessed; the diff treats unknown as "not comparable", not as a regression.
"""
from __future__ import annotations

import re

from .common import WORK, device_dir, jdump, lab_device, now, stamp
from . import detectors
from .device import parse_getprop, shell

# key -> shell command. All read-only; all work as the adb shell user (no root).
COMMANDS: dict[str, str] = {
    "getprop": "getprop",
    "features": "pm list features",
    "services": "service list",
    "lshal": "lshal 2>/dev/null",
    "camera": "dumpsys media.camera",
    "sensors": "dumpsys sensorservice",
    "display": "dumpsys display",
    "audio_policy": "dumpsys media.audio_policy",
    "telephony": "dumpsys telephony.registry",
    "ims": "dumpsys telephony.ims 2>/dev/null; dumpsys ims 2>/dev/null",
    "fingerprint": "dumpsys fingerprint",
    "face": "dumpsys face",
    "vibrator": "dumpsys vibrator_manager",
    "wifi": "cmd wifi status",
    "bluetooth": "dumpsys bluetooth_manager",
    "nfc": "service check nfc",
    "battery": "dumpsys battery",
    "packages": "pm list packages",
    "selinux": "getenforce",
}

# Props worth recording for identity. Never record serial numbers or IMEIs.
IDENTITY_PROPS = [
    "ro.build.fingerprint", "ro.system.build.fingerprint", "ro.vendor.build.fingerprint",
    "ro.product.model", "ro.product.vendor.model", "ro.product.vendor.device",
    "ro.board.platform", "ro.hardware", "ro.build.version.release", "ro.build.version.sdk",
    "ro.build.version.security_patch", "ro.vendor.build.security_patch",
    "ro.vendor.api_level", "ro.board.api_level", "ro.product.first_api_level",
    "ro.boot.verifiedbootstate", "ro.build.flavor", "ro.product.cpu.abi",
]

_NOT_FOUND = re.compile(r"Can't find service|service not found|No such service", re.I)


def _absent(text: str) -> bool:
    return not text.strip() or bool(_NOT_FOUND.search(text))


def _set(pattern: str, text: str, flags=re.M) -> list[str] | None:
    found = sorted({m.group(1).strip() for m in re.finditer(pattern, text, flags)})
    return found or None


def facts_from_raw(raw: dict[str, str]) -> dict:
    """Pure function: raw command outputs -> facts. Unit-tested with fixtures."""
    f: dict = {}
    props = parse_getprop(raw.get("getprop", ""))
    f["identity"] = {k: props[k] for k in IDENTITY_PROPS if k in props}

    f["features"] = _set(r"^feature:(\S+)", raw.get("features", ""))

    svc_names = _set(r"^\d+\s+([^:\s]+):", raw.get("services", "")) or []
    f["services"] = svc_names or None
    hals = {n for n in svc_names if "/" in n}  # AIDL HAL instances: pkg.IFoo/instance
    hals |= set(_set(r"(\S+@\d+\.\d+::\S+/\S+)", raw.get("lshal", "")) or [])
    f["hals"] = sorted(hals) or None

    cam = raw.get("camera", "")
    ids = set()
    for pat in (r"== Camera device (\S+?):? ", r"Camera ID:\s*(\S+)", r"^\s*Camera (\d+) information",
                r"Device (\S+) is (?:open|closed)", r"== Camera device (\S+)"):
        ids |= set(_set(pat, cam) or [])
    ids = {i.rstrip(":") for i in ids}
    m = re.search(r"Number of camera devices:\s*(\d+)", cam)
    f["camera_ids"] = sorted(ids) or None
    counts = [int(m.group(1))] if m else []
    if ids:
        counts.append(len(ids))
    f["camera_count"] = max(counts) if counts else None

    f["sensor_types"] = _set(r"type:\s*([\w.]+)\(\d+\)", raw.get("sensors", "")) or \
        _set(r"\|\s*(android\.sensor\.[\w.]+)", raw.get("sensors", ""))

    disp = raw.get("display", "")
    modes = {f"{w}x{h}@{round(float(fps))}" for w, h, fps in
             re.findall(r"width=(\d+), height=(\d+), fps=([\d.]+)", disp)}
    f["display_modes"] = sorted(modes) or None
    hdr = re.search(r"mSupportedHdrTypes=\[([^\]]*)\]", disp)
    f["hdr_types"] = sorted(t.strip() for t in hdr.group(1).split(",") if t.strip()) if hdr else None

    f["audio_devices"] = _set(r"(AUDIO_DEVICE_(?:OUT|IN)_[A-Z0-9_]+)", raw.get("audio_policy", ""))

    tel = raw.get("telephony", "")
    v = re.search(r"mVoiceRegState\s*=\s*\d*\(?(\w+)\)?", tel)
    d = re.search(r"mDataRegState\s*=\s*\d*\(?(\w+)\)?", tel)
    f["voice_reg"] = v.group(1) if v else None
    f["data_reg"] = d.group(1) if d else None

    ims = raw.get("ims", "")
    reg = None
    for pat in (r"isImsRegistered\s*[:=]\s*(true|false)", r"mImsRegistered\s*[:=]\s*(true|false)",
                r"(?i)ims registration state\s*[:=]\s*(\w+)"):
        m = re.search(pat, ims)
        if m:
            val = m.group(1).lower()
            reg = val in ("true", "registered")
            break
    f["ims_registered"] = reg

    fp = raw.get("fingerprint", "")
    f["fingerprint_service"] = None if "fingerprint" not in raw else not _absent(fp)
    f["fingerprint_sensor_types"] = _set(r"sensorType[=:]\s*(\w+)", fp)
    f["face_service"] = None if "face" not in raw else not _absent(raw.get("face", ""))
    vib = raw.get("vibrator", "")
    f["vibrator_service"] = None if "vibrator" not in raw else not _absent(vib)

    w = re.search(r"Wifi is (enabled|disabled)", raw.get("wifi", ""))
    f["wifi_enabled"] = (w.group(1) == "enabled") if w else None
    bt = re.search(r"enabled:\s*(true|false)", raw.get("bluetooth", ""))
    f["bluetooth_enabled"] = (bt.group(1) == "true") if bt else None
    n = re.search(r"Service nfc:\s*(found|not found)", raw.get("nfc", ""))
    f["nfc_service"] = (n.group(1) == "found") if n else None
    b = re.search(r"present:\s*(true|false)", raw.get("battery", ""))
    f["battery_present"] = (b.group(1) == "true") if b else None
    f["resource_values"] = parse_resources(raw["resources"]) if "resources" in raw else None
    f.update(detectors.facts(raw, props))
    se = raw.get("selinux", "").strip()
    f["selinux"] = se or None
    return f


def resource_script(overlay_keys: dict) -> str:
    """One shell script resolving every stock-overlaid resource (cmd overlay lookup)."""
    lines = []
    for pkg, keys in overlay_keys.items():
        if pkg.startswith("_") or not re.fullmatch(r"[\w.]+", pkg):
            continue
        for k in keys:
            if re.fullmatch(r"\w+/[\w.]+", k):
                lines.append(f'echo "@@{pkg}:{k}"; cmd overlay lookup {pkg} {pkg}:{k} 2>&1')
    return "; ".join(lines)


_UNIT = {"dip": "dp", "dp": "dp", "sp": "sp", "px": "px", "pt": "pt", "in": "in", "mm": "mm"}


def norm_value(v: str) -> str:
    """One spelling per value, whether it came from `cmd overlay lookup` (32.0dip) or from
    aapt2 on the stock APK (32.000000dp, "quoted"), so static and runtime values compare."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)(dip|dp|sp|px|pt|in|mm)", v)
    if m:
        num = float(m.group(1))
        return f"{num:g}{_UNIT[m.group(2)]}"
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)%", v)
    if m:
        return f"{float(m.group(1)):g}%"
    if re.fullmatch(r"-?\d+\.\d+|-?\d+", v):
        return f"{float(v):g}"
    if re.fullmatch(r"0x[0-9a-fA-F]+", v):
        return str(int(v, 16))
    if re.fullmatch(r"#[0-9a-fA-F]{6,8}", v):
        return v.lower() if len(v) == 9 else "#ff" + v[1:].lower()
    return v


def parse_resources(text: str) -> dict | None:
    """Each lookup prints exactly one line after its @@marker. An empty line is a real value
    (an empty string, e.g. "no display cutout"); an error line means the resource is absent."""
    vals: dict[str, str] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("@@"):
            cur = line[2:].strip()
            continue
        if cur is None:
            continue
        v = line.strip()
        if not (v.startswith("Error") or "Exception" in v or "Unknown command" in v):
            vals[cur] = norm_value(v.split(" -> ")[-1])   # "ref -> resolved": the resolved value
        cur = None
    return vals or None


def capture(device_id: str, label: str, active: bool = True) -> dict:
    d = lab_device(device_id)
    serial = d["serial"]
    from .common import jload
    dossier = jload(device_dir(device_id) / "dossier.json", default={})
    res_script = resource_script(dossier.get("overlay_keys") or {})
    raw_dir = WORK / "snapshots" / device_id / f"{label}-{stamp()}"
    raw: dict[str, str] = {}
    exit_codes = {}
    for key, cmd in {**COMMANDS, **detectors.COMMANDS}.items():
        rc, out = shell(serial, cmd, timeout=120)
        raw[key] = out
        exit_codes[key] = rc
        (raw_dir / f"{key}.txt").parent.mkdir(parents=True, exist_ok=True)
        (raw_dir / f"{key}.txt").write_text(out)
    if res_script:
        rc, out = shell(serial, res_script, timeout=900)
        raw["resources"] = out
        exit_codes["resources"] = rc
        (raw_dir / "resources.txt").write_text(out)
    facts = facts_from_raw(raw)
    notes = {}
    if active:
        from . import probes
        pending_f = WORK / "pending-restore" / f"{device_id}.json"
        from .common import jload as _jl
        for cmd in (_jl(pending_f, default={}) or {}).values():   # finish an earlier cleanup first
            if not str(cmd).startswith("could not"):
                shell(serial, cmd, timeout=60)
        pending_f.unlink(missing_ok=True)
        pf, notes = probes.run_all(lambda c, t=120: shell(serial, c, timeout=t))
        if notes.get("cleanup_pending"):
            jdump(notes["cleanup_pending"], pending_f)
        facts.update(pf)
        import json
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / "probes.txt").write_text(json.dumps({"facts": pf, "notes": notes}, indent=1))
    doc = {"device": device_id, "label": label, "taken": now(), "raw_dir": str(raw_dir),
           "via": "adb", "serial_hash": detectors._hash_id(serial),
           "exit_codes": exit_codes, "active": active, "probe_notes": notes, "facts": facts}
    out = device_dir(device_id) / "snapshots" / f"{label}.json"
    jdump(doc, out)
    return {"snapshot": str(out), "raw_dir": str(raw_dir),
            "unknown_facts": sorted(k for k, v in facts.items() if v is None)}
