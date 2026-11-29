"""adb / fastboot access for allowlisted lab devices. Uses the real binaries (not the guard wrappers)."""
from __future__ import annotations

import re
import time

from .common import EXIT_REFUSED, RLError, lab_device, need_tool, run

INSTALL_HINT = "Install platform tools (CachyOS/Arch: `sudo pacman -S android-tools`)."


def adb_bin() -> str:
    return need_tool("adb", INSTALL_HINT)


def fastboot_bin() -> str:
    return need_tool("fastboot", INSTALL_HINT)


def adb(serial: str, *args: str, timeout: float = 120, check: bool = False):
    return run([adb_bin(), "-s", serial, *args], timeout=timeout, check=check)


def shell(serial: str, cmd: str, timeout: float = 120) -> tuple[int, str]:
    cp = adb(serial, "shell", cmd, timeout=timeout)
    return cp.returncode, (cp.stdout or "") + (cp.stderr or "")


def fastboot(serial: str, *args: str, timeout: float = 600, check: bool = False):
    return run([fastboot_bin(), "-s", serial, *args], timeout=timeout, check=check)


def parse_getprop(text: str) -> dict[str, str]:
    props = {}
    for m in re.finditer(r"^\[([^\]]+)\]: \[(.*)\]$", text, re.M):
        props[m.group(1)] = m.group(2)
    return props


def adb_state(serial: str) -> str:
    """'device', 'recovery', 'sideload', 'unauthorized', 'offline' or 'absent'."""
    cp = run([adb_bin(), "devices"], timeout=30)
    for line in (cp.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[0] == serial:
            return parts[1]
    return "absent"


def fastboot_present(serial: str) -> bool:
    cp = run([fastboot_bin(), "devices"], timeout=30)
    return any(line.split()[:1] == [serial] for line in (cp.stdout or "").splitlines())


def getvar(serial: str, var: str) -> str | None:
    cp = fastboot(serial, "getvar", var, timeout=60)
    out = (cp.stdout or "") + (cp.stderr or "")
    m = re.search(rf"^{re.escape(var)}:\s*(.*)$", out, re.M)
    return m.group(1).strip() if m else None


def where(device_id: str) -> dict:
    """Locate an allowlisted device: which mode is it in right now?"""
    d = lab_device(device_id)
    serial = d["serial"]
    st = {"device": device_id, "adb": "absent", "fastboot": False}
    if _has("adb"):
        st["adb"] = adb_state(serial)
    if _has("fastboot"):
        st["fastboot"] = fastboot_present(serial)
        if st["fastboot"]:
            st["fastbootd"] = getvar(serial, "is-userspace") == "yes"
    return st


def _has(tool: str) -> bool:
    try:
        need_tool(tool)
        return True
    except RLError:
        return False


def require_fastbootd(device_id: str) -> str:
    d = lab_device(device_id)
    serial = d["serial"]
    if not fastboot_present(serial):
        raise RLError(f"{device_id} is not in fastboot mode. Run `./rl reboot {device_id} fastboot`.")
    if getvar(serial, "is-userspace") != "yes":
        raise RLError(f"{device_id} is in bootloader fastboot, not fastbootd; refusing.", EXIT_REFUSED)
    want = d.get("fastboot_product")
    if not want:
        raise RLError("lab/devices.json has no fastboot_product for this device; a human must add it.",
                      EXIT_REFUSED)
    got = getvar(serial, "product")
    if got != want:
        raise RLError(f"fastboot product mismatch: device says {got!r}, allowlist says {want!r}",
                      EXIT_REFUSED)
    return serial


def wait_adb(serial: str, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if adb_state(serial) == "device":
            return True
        time.sleep(3)
    return False
