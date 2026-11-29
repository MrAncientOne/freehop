"""Passive detectors: read-only adb commands and pure parsers, run identically on stock and GSI.

Each detector exists because a real GSI regression went unnoticed by presence checks alone. The
source of each is in coverage.py. Parsers return None when the output is absent or unparseable
("unknown", never a guessed value). Identifiers (MAC addresses) are stored only as a salted
sha256 prefix (salt in untracked work/), enough to compare stock vs candidate, never the address itself.
"""
from __future__ import annotations

import hashlib
import re

# key -> read-only shell command (adb shell user, no root)
COMMANDS: dict[str, str] = {
    "wm": "wm size; wm density",
    "surfaceflinger": "dumpsys SurfaceFlinger",
    "window": "dumpsys window",
    "crash_log": "logcat -b crash -d",
    "avc": "logcat -b all -d | grep 'avc: *denied'",
    "boot_events": "logcat -b events -d | grep -E 'boot_progress_(start|enable_screen)'",
    "dropbox": "dumpsys dropbox",
    "connectivity": "dumpsys connectivity",
    "tethering": "dumpsys tethering",
    "emergency": "getprop ril.ecclist; getprop ril.ecclist1; dumpsys phone 2>/dev/null | grep -i 'EmergencyNumber'",
    "location": "dumpsys location",
    "input": "getevent -pl 2>/dev/null | grep -E '^add device|name:'",
    "storage": "sm list-volumes all",
    "suspend": "cat /sys/power/suspend_stats/success 2>/dev/null; echo @@; cat /sys/power/suspend_stats/fail 2>/dev/null",
    "macs": "cat /sys/class/net/wlan0/address 2>/dev/null; echo @@; settings get secure bluetooth_address 2>/dev/null",
    "bt_profiles": "dumpsys bluetooth_manager | grep -E '^ *Profile: |^[A-Za-z]+Service:?$'",
    "keyguard": "dumpsys trust 2>/dev/null | grep -iE 'deviceLocked|isSecure|secure=' ; locksettings get-disabled 2>/dev/null",
}

CRASH_TAGS = ("system_server_crash", "system_server_anr", "system_server_watchdog",
              "system_app_crash", "system_app_anr", "system_app_native_crash", "SYSTEM_TOMBSTONE",
              "SYSTEM_RESTART", "data_app_crash", "data_app_native_crash", "SYSTEM_BOOT",
              "system_server_native_crash", "SYSTEM_LAST_KMSG")


def _int(m):
    return int(m.group(1)) if m else None


def _salt() -> bytes:
    """Per-machine random salt in untracked work/: snapshots are committed, so an unsalted
    MAC hash could be brute-forced back to the address."""
    import os
    from .common import WORK
    p = WORK / ".id-salt"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(os.urandom(16))
    return p.read_bytes()


def _hash_id(value: str) -> str:
    """Salted hash of any identifier (a serial): ties records to one phone without naming it."""
    return hashlib.sha256(_salt() + value.encode()).hexdigest()[:16]


def _hash(value: str) -> str | None:
    v = value.strip().lower()
    if not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", v) or v in ("00:00:00:00:00:00", "02:00:00:00:00:00"):
        return None   # unreadable, placeholder or randomised-default: unknown, not a value
    return hashlib.sha256(_salt() + v.encode()).hexdigest()[:16]


def init_services(props: dict[str, str]) -> dict[str, str] | None:
    svc = {k[len("init.svc."):]: v for k, v in props.items() if k.startswith("init.svc.")}
    return svc or None


def surfaceflinger(text: str) -> dict:
    out: dict = {}
    if not text.strip():
        return {"client_composition": None, "sf_gpu_missed": None, "sf_hwc_missed": None,
                "gles_renderer": None}
    m = re.search(r"usesClientComposition=(true|false)", text)
    comp = re.findall(r"^\s*\d+\s*\|\s*\d+\s*\|\s*([A-Z_]+)\s*\|", text, re.M)
    if comp:   # per-layer composition types: client if any visible layer is CLIENT
        out["client_composition"] = "CLIENT" in comp
        out["composition_types"] = sorted(set(comp))
    else:
        out["client_composition"] = (m.group(1) == "true") if m else None
        out["composition_types"] = None
    out["sf_gpu_missed"] = _int(re.search(r"GPU missed frame count:\s*(\d+)", text))
    out["sf_hwc_missed"] = _int(re.search(r"HWC missed frame count:\s*(\d+)", text))
    g = re.search(r"^GLES:\s*(.+)$", text, re.M)
    out["gles_renderer"] = g.group(1).split(" build ")[0].strip() if g else None
    return out


def gfxinfo(text: str) -> dict:
    """`dumpsys gfxinfo <pkg>` after a workload: janky %, p90, deadline misses."""
    j = re.search(r"^Janky frames:\s*(\d+)\s*\(([\d.]+)%\)", text, re.M)
    tot = _int(re.search(r"^Total frames rendered:\s*(\d+)", text, re.M))
    return {"frames": tot,
            "janky_pct": float(j.group(2)) if j and tot else None,
            "p90_ms": _int(re.search(r"^90th percentile:\s*(\d+)ms", text, re.M)) if tot else None,
            "deadline_missed": _int(re.search(r"^Number Frame deadline missed:\s*(\d+)", text, re.M))
            if tot else None}


def wm(text: str) -> dict:
    size = re.search(r"Physical size:\s*(\d+x\d+)", text)
    dens = re.search(r"Physical density:\s*(\d+)", text)
    return {"display_size": size.group(1) if size else None,
            "display_density": dens.group(1) if dens else None}


def statusbar(text: str) -> dict:
    """Runtime inset frames (catches a misaligned status bar even when no resource differs)."""
    frames = {}
    for t, frame in re.findall(r"InsetsSource[^\n]*?type=(statusBars|navigationBars|displayCutout|"
                               r"ITYPE_STATUS_BAR|ITYPE_NAVIGATION_BAR)[^\n]*?frame=(\[\d+,\d+\]\[\d+,\d+\])",
                               text):
        t = {"ITYPE_STATUS_BAR": "statusBars", "ITYPE_NAVIGATION_BAR": "navigationBars"}.get(t, t)
        frames.setdefault(t, frame)
    cut = re.search(r"cutout=DisplayCutout\{insets=(Rect\([^)]*\))", text)
    if cut:
        frames["cutout_insets"] = cut.group(1)
    return {"inset_frames": frames or None}


def crashing_processes(crash_log: str) -> list[str]:
    """Process names from the crash buffer (Java FATAL EXCEPTION and native tombstone headers)."""
    names = set(re.findall(r"^.*Process:\s*([\w.:/-]+),\s*PID", crash_log, re.M))
    names |= set(re.findall(r"pid:\s*\d+,\s*tid:\s*\d+,\s*name:\s*\S+\s+>>>\s*(\S+)\s*<<<", crash_log))
    return sorted(names)


def avc_signatures(text: str) -> list[str]:
    """Normalised denials: {perm} scontext-type -> tcontext-type : tclass (no pids, no paths)."""
    sigs = set()
    for perms, s, t, c in re.findall(r"avc:\s+denied\s+\{([^}]*)\}.*?scontext=(\S+)\s+tcontext=(\S+)\s+"
                                     r"tclass=(\S+)", text):
        typ = lambda ctx: ctx.split(":")[2] if ctx.count(":") >= 2 else ctx
        sigs.add(f"{{{' '.join(sorted(perms.split()))}}} {typ(s)} -> {typ(t)} : {c}")
    return sorted(sigs)


def boot_ms(text: str) -> int | None:
    vals = [int(v) for v in re.findall(r"boot_progress_enable_screen\D+(\d+)", text)]
    return vals[-1] if vals else None


def dropbox_tags(text: str) -> dict[str, int] | None:
    if not text.strip():
        return None
    counts: dict[str, int] = {}
    for tag in re.findall(r"^\S+ \S+ (\w+) \(", text, re.M):
        if tag in CRASH_TAGS:
            counts[tag] = counts.get(tag, 0) + 1
    return counts


def validated_transports(text: str) -> list[str] | None:
    if not text.strip():
        return None
    found = set()
    for line in text.splitlines():
        if "NetworkAgentInfo" in line and "VALIDATED" in line:
            m = re.search(r"Transports:\s*([A-Z_|]+)", line)
            if m:
                found |= set(m.group(1).split("|"))
    return sorted(found)


def tetherable(text: str) -> list[str] | None:
    if not text.strip():
        return None
    kinds = set()
    for kind, body in re.findall(r"tetherable(Usb|Wifi|Bluetooth|Ncm|Ethernet|WifiP2p|Wigig)Regexs?\s*[:=]?\s*\[([^\]]*)\]",
                                 text, re.I):
        if body.strip():
            kinds.add(kind.lower())
    m = re.search(r"Tethering supported:\s*(true|false)", text, re.I)
    if m and m.group(1).lower() == "false":
        return []
    return sorted(kinds)


def emergency_numbers(text: str) -> list[str] | None:
    nums = set()
    for line in text.splitlines():
        line = line.strip()
        if re.fullmatch(r"[\d,*#+ ]+", line):
            nums |= {n.strip() for n in line.split(",") if n.strip().isdigit()}
    nums |= set(re.findall(r"EmergencyNumber:\s*(\d+)\|", text))
    return sorted(nums) or None


def location(text: str) -> dict:
    if not text.strip():
        return {"location_providers": None, "gnss_hardware": None}
    prov = set(re.findall(r"^\s*(gps|network|fused|passive)\s+provider", text, re.M | re.I))
    prov |= {p for p in ("gps", "fused", "network", "passive")
             if re.search(rf"^\s*{p} provider:|LocationProvider\[{p}", text, re.M | re.I)}
    hw = re.search(r"(?:Hardware Model Name|GNSS Hardware Model Name)\s*[:=]\s*(.+)", text, re.I)
    return {"location_providers": sorted(p.lower() for p in prov) or None,
            "gnss_hardware": bool(hw and hw.group(1).strip() not in ("", "null", "unknown"))
            if "Gnss" in text or "GNSS" in text else None}


def input_devices(text: str) -> list[str] | None:
    names = {n.strip() for n in re.findall(r'name:\s*"([^"]*)"', text) if n.strip()}
    return sorted(names) or None


def volumes(text: str) -> list[str] | None:
    kinds = set()
    for line in text.splitlines():
        m = re.match(r"^(public|private|emulated|stub)(?:[:;][\d,]+)?\s+(\w+)", line.strip())
        if m and m.group(2) == "mounted":
            kinds.add(m.group(1))
    return sorted(kinds) or None


def suspend_stats(text: str) -> dict:
    parts = text.split("@@")
    ok = parts[0].strip() if parts else ""
    return {"suspend_success": int(ok) if ok.isdigit() else None}


def macs(text: str) -> dict:
    parts = (text.split("@@") + ["", ""])[:2]
    return {"wifi_mac_hash": _hash(parts[0]), "bt_mac_hash": _hash(parts[1])}


def bt_profiles(text: str) -> list[str] | None:
    prof = set(re.findall(r"Profile:\s*(\w+)", text))
    prof |= {l.strip().rstrip(":") for l in text.splitlines() if re.fullmatch(r"\s*[A-Z]\w+Service:?", l)}
    return sorted(prof) or None


def from_props(props: dict[str, str]) -> dict:
    sims = [s for s in props.get("gsm.sim.state", "").split(",") if s]
    return {
        "init_services": init_services(props),
        "crypto_state": props.get("ro.crypto.state"),
        "crypto_type": props.get("ro.crypto.type"),
        "metadata_encryption": props.get("ro.crypto.metadata.enabled"),
        "sim_states": sims or None,
        "network_types": [t for t in props.get("gsm.network.type", "").split(",") if t] or None,
        "usb_config": props.get("persist.sys.usb.config") or props.get("sys.usb.config"),
        "system_spl": props.get("ro.build.version.security_patch"),
        "vendor_spl": props.get("ro.vendor.build.security_patch"),
        "a2dp_offload_disabled": props.get("persist.bluetooth.a2dp_offload.disabled"),
    }


def facts(raw: dict[str, str], props: dict[str, str]) -> dict:
    f = from_props(props)
    if "wm" in raw:
        f.update(wm(raw["wm"]))
    if "surfaceflinger" in raw:
        f.update(surfaceflinger(raw["surfaceflinger"]))
    if "window" in raw:
        f.update(statusbar(raw["window"]))
    if "crash_log" in raw:
        f["crashing_processes"] = crashing_processes(raw["crash_log"])
    if "avc" in raw:
        f["avc_denials"] = avc_signatures(raw["avc"])
    if "boot_events" in raw:
        f["boot_ms"] = boot_ms(raw["boot_events"])
    if "dropbox" in raw:
        f["dropbox_crashes"] = dropbox_tags(raw["dropbox"])
    if "connectivity" in raw:
        f["validated_transports"] = validated_transports(raw["connectivity"])
    if "tethering" in raw:
        f["tetherable"] = tetherable(raw["tethering"])
    if "emergency" in raw:
        f["emergency_numbers"] = emergency_numbers(raw["emergency"])
    if "location" in raw:
        f.update(location(raw["location"]))
    if "input" in raw:
        f["input_devices"] = input_devices(raw["input"])
    if "storage" in raw:
        f["volumes"] = volumes(raw["storage"])
    if "suspend" in raw:
        f.update(suspend_stats(raw["suspend"]))
    if "macs" in raw:
        f.update(macs(raw["macs"]))
    if "bt_profiles" in raw:
        f["bt_profiles"] = bt_profiles(raw["bt_profiles"])
    return f
