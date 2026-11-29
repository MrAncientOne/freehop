"""Shared helpers: paths, subprocess, JSON, exit codes, lab device registry."""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"          # large, untracked artifacts (images, raw dumps, logs)
JOBS = ROOT / "jobs"          # tracked: job state, decision records, reports
DEVICES = ROOT / "devices"    # tracked: per-device dossier, baseline facts, package
RULES = ROOT / "rules"        # tracked: quirk rules
REFS = ROOT / "refs"          # untracked: shallow clones of reference sources
LAB = ROOT / "lab"            # lab/devices.json is human-owned and untracked
GUARD_BIN = ROOT / "guard" / "bin"

# Exit codes shared by every command. Agents branch on these.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_REFUSED = 2      # a guardrail refused the action
EXIT_HUMAN = 3        # a human step is required; stop and tell the human
EXIT_VERDICT_FAIL = 4 # the command ran, and the verdict is FAIL


class RLError(Exception):
    """A failure the caller can act on (after REA's recovery rules, docs/development/tool-design.md):
    kind says what failed, repair says the next safe step, retryable is True only when the same
    call can simply be repeated, may_have_taken_effect warns that a write may have happened."""
    KINDS = {EXIT_ERROR: "error", EXIT_REFUSED: "refused", EXIT_HUMAN: "human", EXIT_VERDICT_FAIL: "verdict"}

    def __init__(self, msg: str, code: int = EXIT_ERROR, *, kind: str | None = None,
                 repair: str | None = None, retryable: bool | None = None,
                 may_have_taken_effect: bool = False):
        super().__init__(msg)
        self.code = code
        self.kind = kind or self.KINDS.get(code, "error")
        self.repair = repair
        self.retryable = retryable
        self.may_have_taken_effect = may_have_taken_effect


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def jload(path: Path | str, default=None):
    p = Path(path)
    if not p.exists():
        if default is not None:
            return default
        raise RLError(f"missing file: {p}")
    with p.open() as f:
        return json.load(f)


def jdump(obj, path: Path | str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w") as f:
        json.dump(obj, f, indent=2, sort_keys=True, default=_json_default)
        f.write("\n")
    tmp.replace(p)
    return p


def _json_default(o):
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if isinstance(o, Path):
        return str(o)
    raise TypeError(f"not JSON serialisable: {type(o)}")


def emit(obj) -> None:
    """Print a machine-readable result on stdout."""
    print(json.dumps(obj, indent=2, sort_keys=True, default=_json_default))


def real_tool(name: str) -> str | None:
    """Find a binary on PATH, skipping the guard wrappers."""
    guard = str(GUARD_BIN.resolve())
    # Debian/Ubuntu keep e2fsprogs in /usr/sbin, which is not on a normal user's PATH.
    # tools/vendor/bin (from `./rl tools fetch`) wins over older distro copies.
    vendor = os.environ.get("FREEHOP_VENDOR_BIN", str(ROOT / "tools" / "vendor" / "bin"))
    dirs = ([vendor] if vendor else []) + \
        os.environ.get("PATH", "").split(os.pathsep) + ["/usr/sbin", "/sbin"]
    for d in dirs:
        if not d or str(Path(d).resolve()) == guard:
            continue
        cand = Path(d) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def need_tool(name: str, hint: str = "") -> str:
    path = real_tool(name)
    if not path:
        raise RLError(f"required tool not found: {name}", kind="prerequisite",
                      repair=(hint or f"install {name} (docs/install.md)") +
                      " A running MCP server keeps its environment: restart it after installing.",
                      retryable=False)
    return path


def run(cmd: list[str], *, check: bool = False, timeout: float | None = None,
        input: bytes | None = None, text: bool = True,
        log: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, capturing output. Every command is appended to work/cmdlog.txt."""
    WORK.mkdir(parents=True, exist_ok=True)
    with (WORK / "cmdlog.txt").open("a") as f:
        f.write(f"{now()} {' '.join(map(str, cmd))}\n")
    try:
        cp = subprocess.run(cmd, capture_output=True, timeout=timeout,
                            input=input if not text or input is None else input.decode(),
                            text=text)
    except subprocess.TimeoutExpired as e:
        raise RLError(f"timeout after {timeout}s: {' '.join(map(str, cmd))}", kind="timeout",
                      repair="check the device or file state before repeating: the command may "
                             "have done part of its work", retryable=None,
                      may_have_taken_effect=True) from e
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text((cp.stdout or "") + (cp.stderr or "") if text else "")
    if check and cp.returncode != 0:
        err = (cp.stderr or "").strip() if text else ""
        raise RLError(f"command failed ({cp.returncode}): {' '.join(map(str, cmd))}\n{err}")
    return cp


# ---- lab device registry (human-owned) -------------------------------------

def lab_devices() -> list[dict]:
    p = LAB / "devices.json"
    if not p.exists():
        raise RLError(
            "lab/devices.json is missing. A human must create it from "
            "lab/devices.example.json (serial from `adb devices`, fastboot_product "
            "from `fastboot getvar product` while in fastbootd).", EXIT_HUMAN)
    data = jload(p)
    return data.get("devices", [])


def lab_device(device_id: str) -> dict:
    for d in lab_devices():
        if d.get("id") == device_id:
            if not d.get("serial"):
                raise RLError(f"lab device {device_id} has no serial", EXIT_HUMAN)
            return d
    raise RLError(f"device '{device_id}' is not in lab/devices.json (human-owned allowlist)",
                  EXIT_REFUSED)


def device_dir(device_id: str) -> Path:
    if not device_id or "/" in device_id or device_id.startswith("."):
        raise RLError(f"bad device id: {device_id!r}")
    return DEVICES / device_id


def copy(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def die(e: RLError) -> None:
    print(f"rl: {e}", file=sys.stderr)
    if getattr(e, "repair", None):
        print(f"rl: repair: {e.repair}", file=sys.stderr)
    if getattr(e, "may_have_taken_effect", False):
        print("rl: the command may have taken effect; check state before retrying", file=sys.stderr)
    sys.exit(e.code)
