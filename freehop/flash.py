"""The only path that writes to a device. Enforces the guardrails in code."""
from __future__ import annotations

import time
from pathlib import Path

from . import job as jobs
from .common import EXIT_REFUSED, RLError, lab_device, now, run
from .device import adb, adb_state, fastboot, fastboot_bin, fastboot_present, getvar, require_fastbootd

# Partitions an agent may write. Everything else (boot, vendor, vbmeta, bootloader, radio,
# recovery, super, ...) is a human step.
ALLOWED_PARTITIONS = {"system", "system_ext", "product", "vbmeta_system"}
REBOOT_TARGETS = {"system", "fastboot", "recovery", "bootloader", "download"}


def flash(job: str, partition: str, image: Path, decision: str) -> dict:
    st = jobs.load(job)
    device_id = st["device"]
    if partition not in ALLOWED_PARTITIONS:
        raise RLError(f"partition {partition!r} is not agent-writable. Allowed: "
                      f"{sorted(ALLOWED_PARTITIONS)}. Write a human step instead.", EXIT_REFUSED)
    if not image.is_file():
        raise RLError(f"image not found: {image}")
    serial = require_fastbootd(device_id)
    jobs.consume(job, decision, "flash")
    cp = fastboot(serial, "flash", partition, str(image), timeout=1800)
    out = (cp.stdout or "") + (cp.stderr or "")
    ok = cp.returncode == 0
    st = jobs.load(job)
    st["history"].append({"at": now(), "step": "flash", "note":
                          f"flash {partition} <- {image} ({'ok' if ok else 'FAILED'}) decision {decision}"})
    jobs.save(st)
    if not ok:
        raise RLError(f"fastboot flash failed:\n{out[-3000:]}")
    return {"flashed": partition, "image": str(image), "output": out[-1000:]}


def wipe(job: str, decision: str) -> dict:
    st = jobs.load(job)
    serial = require_fastbootd(st["device"])
    jobs.consume(job, decision, "wipe")
    cp = fastboot(serial, "-w", timeout=600)
    out = (cp.stdout or "") + (cp.stderr or "")
    if cp.returncode != 0:
        raise RLError(f"wipe failed:\n{out[-2000:]}")
    st = jobs.load(job)
    st["history"].append({"at": now(), "step": "flash", "note": f"wiped userdata, decision {decision}"})
    jobs.save(st)
    return {"wiped": True, "output": out[-1000:]}


def reboot(device_id: str, target: str) -> dict:
    if target not in REBOOT_TARGETS:
        raise RLError(f"target must be one of {sorted(REBOOT_TARGETS)}")
    serial = lab_device(device_id)["serial"]
    if fastboot_present(serial):
        args = ["reboot"] if target == "system" else ["reboot", target]
        if target == "download":
            raise RLError("download mode from fastboot: use the key combo (human step)", EXIT_REFUSED)
        cp = fastboot(serial, *args, timeout=120)
    elif adb_state(serial) in ("device", "recovery"):
        args = ["reboot"] if target == "system" else ["reboot", target]
        cp = adb(serial, *args, timeout=120)
    else:
        raise RLError(f"{device_id} is not reachable over adb or fastboot; human step needed", 3)
    return {"rebooted": target, "rc": cp.returncode, "output": ((cp.stdout or "") + (cp.stderr or ""))[-500:]}


def wait_boot(device_id: str, timeout: int) -> dict:
    """booted | bootloop | timeout. Bootloop = adb came up and dropped 3+ times without
    sys.boot_completed, or the device fell back to fastboot/recovery."""
    serial = lab_device(device_id)["serial"]
    start = time.time()
    seen_up, drops, last = False, 0, None
    while time.time() - start < timeout:
        state = adb_state(serial)
        if state == "device":
            seen_up = True
            cp = adb(serial, "shell", "getprop sys.boot_completed", timeout=30)
            if (cp.stdout or "").strip() == "1":
                return {"result": "booted", "seconds": int(time.time() - start), "adb_drops": drops}
        elif state == "recovery":
            return {"result": "bootloop", "detail": "fell back to recovery",
                    "seconds": int(time.time() - start)}
        elif last == "device":
            drops += 1
            if drops >= 3:
                return {"result": "bootloop", "detail": f"adb dropped {drops} times",
                        "seconds": int(time.time() - start)}
        if not seen_up and fastboot_bin() and fastboot_present(serial):
            if time.time() - start > 60:
                return {"result": "bootloop", "detail": "device is in fastboot",
                        "seconds": int(time.time() - start)}
        last = state
        time.sleep(5)
    return {"result": "timeout", "seconds": timeout, "adb_seen": seen_up, "adb_drops": drops}
