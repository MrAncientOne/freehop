"""Log collection and deterministic failure-signature filtering.

The filter turns megabytes of logcat into a short list of unique signatures, so whoever
triages (agent now, cheap classifier later) reads ~100 lines, not the whole log.
"""
from __future__ import annotations

import re
import time
from collections import OrderedDict
from pathlib import Path

from .common import WORK, jdump, lab_device, stamp
from .device import adb_bin, adb_state, shell

SIGNATURES: list[tuple[str, re.Pattern]] = [
    # specific root causes first: a line counts only toward its first matching signature
    # the candidate reports an older patch level than the keys on userdata were bound to
    ("patchlevel_rollback", re.compile(r"(os_)?patch_?level\S*\s*\(\d+\)\s*>\s*\S*patch_?level|"
                                       r"check_key_os_version_patchlevels failed|KEY_REQUIRES_UPGRADE|"
                                       r"ROLLBACK_RESISTANCE|ErrorCode::INVALID_KEY_BLOB", re.I)),
    ("data_unlock_failed", re.compile(r"init_user0_failed|read_key failed in mountFstab|"
                                      r"decryptWithKeystoreKey failed|fscrypt.*(fail|error)|"
                                      r"Failed to (unlock|prepare) user", re.I)),
    ("boot_failure", re.compile(r"Rebooting into recovery|HASH_MISMATCH|"
                                r"reboot,(?:bootloader|recovery)|watchdog.*soft-?reboot|"
                                r"system_server.*(watchdog|died)", re.I)),
    ("java_crash", re.compile(r"FATAL EXCEPTION|AndroidRuntime.*(Exception|Error)")),
    ("native_crash", re.compile(r"Fatal signal \d+|\*\*\* \*\*\* \*\*\*|Abort message:|backtrace:")),
    ("missing_class_or_method", re.compile(r"ClassNotFoundException|NoClassDefFoundError|"
                                           r"NoSuchMethodError|NoSuchFieldError|UnsatisfiedLinkError")),
    ("linker", re.compile(r"CANNOT LINK EXECUTABLE|dlopen failed|cannot locate symbol|"
                          r"library \".*\" not found")),
    ("service_missing", re.compile(r"Waiting for service|Could not find service|"
                                   r"service .* (not found|does not exist)|getService.*(null|failed)|"
                                   r"Failed to get .*(HAL|service)", re.I)),
    ("hal_died", re.compile(r"has died|binderDied|HAL .* died|service died", re.I)),
    ("init_service", re.compile(r"init\s*:.*(exited with status|killed by signal|crashed|"
                                r"restarting|Service .* is being killed)", re.I)),
    ("vintf", re.compile(r"vintf.*(incompatib|mismatch|fail)|checkVintf|"
                         r"No (?:HIDL|AIDL)? ?manifest", re.I)),
    ("selinux_denial", re.compile(r"avc:\s+denied")),
    ("permission", re.compile(r"SecurityException|Permission Denial|not granted permission")),
    ("keystore", re.compile(r"keystore.*(error|fail)|KeyMint.*(error|fail)", re.I)),
    ("ims", re.compile(r"\bIms\w*.*(fail|error|not (registered|available))", re.I)),
    ("camera", re.compile(r"Camera\w*.*(fail|error|not (found|available))", re.I)),
]

_NORMALISE = [
    (re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+"), ""),       # threadtime timestamp
    (re.compile(r"\b\d{2,}\b"), "N"),                                # pids, tids, counters
    (re.compile(r"0x[0-9a-fA-F]+"), "0xH"),
    (re.compile(r"\s+"), " "),
]

_AVC = re.compile(r"avc:\s+denied\s+\{([^}]*)\}.*?scontext=(\S+)\s+tcontext=(\S+)\s+tclass=(\S+)")


def normalise(line: str) -> str:
    m = _AVC.search(line)
    if m:
        return f"avc denied {{{m.group(1).strip()}}} {m.group(2)} -> {m.group(3)} : {m.group(4)}"
    for pat, rep in _NORMALISE:
        line = pat.sub(rep, line)
    return line.strip()


def filter_text(text: str, max_per_class: int = 15) -> dict:
    lines = text.splitlines()
    out: dict[str, OrderedDict] = {}
    for i, line in enumerate(lines):
        for name, pat in SIGNATURES:
            if pat.search(line):
                key = normalise(line)
                bucket = out.setdefault(name, OrderedDict())
                if key in bucket:
                    bucket[key]["count"] += 1
                elif len(bucket) < max_per_class:
                    ctx = lines[i + 1: i + 4] if name in ("java_crash", "native_crash") else []
                    bucket[key] = {"count": 1, "first_line": i + 1, "example": line.strip()[:400],
                                   "context": [c.strip()[:300] for c in ctx]}
                break
    return {name: [{"signature": k, **v} for k, v in b.items()] for name, b in out.items()}


def summary_md(result: dict, source: str) -> str:
    md = [f"# Log signatures: {source}", ""]
    if not result:
        md.append("No known failure signatures found. Read the raw log around the failure time.")
    for name, items in result.items():
        md.append(f"## {name} ({len(items)} unique)")
        for it in items:
            md.append(f"- x{it['count']} (line {it['first_line']}) `{it['signature'][:200]}`")
            for c in it["context"]:
                md.append(f"    {c}")
        md.append("")
    return "\n".join(md)


def collect(device_id: str, label: str) -> dict:
    serial = lab_device(device_id)["serial"]
    out = WORK / "logs" / device_id / f"{label}-{stamp()}"
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, cmd in {"logcat": "logcat -b all -d -v threadtime", "dmesg": "dmesg",
                      "dropbox": "dumpsys dropbox --print", "getprop": "getprop",
                      "bootreason": "getprop sys.boot.reason; getprop ro.boot.bootreason"}.items():
        rc, text = shell(serial, cmd, timeout=300)
        (out / f"{name}.txt").write_text(text)
        files[name] = {"path": str(out / f"{name}.txt"), "rc": rc}
    return _finish(out, files)


def capture_boot(device_id: str, seconds: int) -> dict:
    """Stream logcat across reboots/reconnects for `seconds` (for boot loops)."""
    serial = lab_device(device_id)["serial"]
    out = WORK / "logs" / device_id / f"boot-{stamp()}"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "logcat.txt"
    end = time.time() + seconds
    reconnects = 0
    with log.open("a") as f:
        while time.time() < end:
            if adb_state(serial) != "device":
                time.sleep(2)
                continue
            reconnects += 1
            f.write(f"\n--- freehop: adb connected (session {reconnects}) ---\n")
            f.flush()
            import subprocess
            p = subprocess.Popen([adb_bin(), "-s", serial, "logcat", "-b", "all", "-v", "threadtime"],
                                 stdout=f, stderr=subprocess.STDOUT)
            while p.poll() is None and time.time() < end:
                time.sleep(1)
            if p.poll() is None:
                p.terminate()
    files = {"logcat": {"path": str(log), "rc": 0}, "adb_sessions": reconnects}
    return _finish(out, files)


def _finish(out: Path, files: dict) -> dict:
    text = (out / "logcat.txt").read_text(errors="replace") if (out / "logcat.txt").exists() else ""
    for extra in ("dmesg.txt", "dropbox.txt"):
        if (out / extra).exists():
            text += "\n" + (out / extra).read_text(errors="replace")
    sig = filter_text(text)
    jdump(sig, out / "signatures.json")
    (out / "SIGNATURES.md").write_text(summary_md(sig, str(out)))
    return {"dir": str(out), "files": files, "signature_counts": {k: len(v) for k, v in sig.items()},
            "summary": str(out / "SIGNATURES.md")}
