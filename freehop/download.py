"""Samsung download-mode (Odin protocol) flashing through Heimdall, guarded.

What this allows the agent to do, with a decision: put the phone in download mode from adb,
read its partition table, and flash RECOVERY or VBMETA from a verified source. Everything
else in download mode (bootloader, modem, EFS, PARAM, re-partition, PIT writes) stays refused.

Image provenance (exactly one, checked by the tool, never by the agent):
  stock      - an image extracted from this phone's stock firmware (work/firmware/<id>/images)
  published  - downloaded by the tool from an allowlisted publisher host, sha256 verified
               against the publisher's own .sha256 file (and the agent's expected digest)
  vbmeta-off - a vbmeta with verification disabled, generated here with avbtool
A stock image of the same partition must exist before anything is flashed: that is the rollback.
"""
from __future__ import annotations

import hashlib
import io
import re
import tarfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import job as jobs
from .common import EXIT_REFUSED, WORK, RLError, jdump, lab_device, need_tool, now, run
from .device import adb, adb_state, fastboot_present, require_fastbootd, shell

HEIMDALL_HINT = "Install Heimdall 2.x (distro package `heimdall`/`heimdall-flash`, or upstream source)."

# lowercase partition -> PIT partition names Samsung uses for it
ALLOWED = {"recovery": ("RECOVERY",), "vbmeta": ("VBMETA",)}
PUBLISHER_HOSTS = {"dl.twrp.me", "eu.dl.twrp.me", "us.dl.twrp.me"}
SAMSUNG_VID = "04e8"


def _heimdall() -> str:
    return need_tool("heimdall", HEIMDALL_HINT)


def parse_pit(text: str) -> list[dict]:
    """`heimdall print-pit` output -> [{name, flash_filename, ...}]."""
    entries, cur = [], {}
    for line in text.splitlines():
        m = re.match(r"^\s*(Partition Name|Flash Filename|Identifier|Partition Block Count):\s*(.*)$", line)
        if not m:
            continue
        key = {"Partition Name": "name", "Flash Filename": "flash_filename", "Identifier": "id",
               "Partition Block Count": "blocks"}[m.group(1)]
        if key == "id" and cur:
            entries.append(cur)
            cur = {}
        cur[key] = m.group(2).strip()
    if cur:
        entries.append(cur)
    return [e for e in entries if e.get("name")]


def _detected(exe: str) -> bool:
    cp = run([exe, "detect"], timeout=30)
    return cp.returncode == 0 and "Device detected" in (cp.stdout or "") + (cp.stderr or "")


def _to_download_mode(device_id: str, timeout: int = 90) -> None:
    """From Android or recovery (adb, serial-checked), reboot into download mode.

    Heimdall cannot read a serial, so identity comes from the order of events: no phone is in
    download mode before, the allowlisted serial is told to reboot into it, one appears after."""
    serial = lab_device(device_id)["serial"]
    exe = _heimdall()
    if _detected(exe):
        raise RLError("a phone is already in download mode; the tool cannot tell which one it "
                      "is. Unplug other phones, or reboot it to Android first.", EXIT_REFUSED)
    if adb_state(serial) not in ("device", "recovery"):
        raise RLError(f"{device_id} must be reachable over adb (Android or recovery) to enter "
                      "download mode under the tool's control; it is not.", EXIT_REFUSED)
    adb(serial, "reboot", "download", timeout=60)
    end = time.time() + timeout
    while time.time() < end:
        if _detected(exe):
            return
        time.sleep(3)
    raise RLError("no device in download mode after `adb reboot download`. Some phones show a "
                  "warning screen that needs Volume Up: write a human step for that press.", 3)


def check(job: str) -> dict:
    """Enter download mode, read the PIT (Heimdall reboots the phone afterwards), report."""
    st = jobs.load(job)
    dev = st["device"]
    _to_download_mode(dev)
    cp = run([_heimdall(), "print-pit"], timeout=180)
    text = (cp.stdout or "") + (cp.stderr or "")
    out_dir = WORK / "download" / dev
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pit.txt").write_text(text)
    pit = parse_pit(text)
    if cp.returncode != 0 or not pit:
        raise RLError(f"heimdall print-pit failed or returned no partitions (protocol support for "
                      f"this bootloader is the usual cause):\n{text[-1200:]}")
    jdump(pit, out_dir / "pit.json")
    names = {e["name"] for e in pit}
    return {"partitions": len(pit), "pit": str(out_dir / "pit.json"),
            "flashable_here": {p: [n for n in pit_names if n in names] for p, pit_names in ALLOWED.items()},
            "note": "the phone reboots after print-pit; wait for adb before the next step"}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stock_image(device_id: str, partition: str) -> Path | None:
    imgs = WORK / "firmware" / device_id / "images"
    for p in sorted(imgs.rglob(f"{partition}.img")) if imgs.exists() else []:
        return p
    return None


def _resolve_source(device_id: str, partition: str, source: dict) -> tuple[Path, dict]:
    kind = source.get("kind")
    dest_dir = WORK / "download" / device_id / "images"
    dest_dir.mkdir(parents=True, exist_ok=True)
    if kind == "stock":
        img = _stock_image(device_id, partition)
        if not img:
            raise RLError(f"no stock {partition}.img extracted for {device_id}")
        return img, {"kind": "stock", "path": str(img), "sha256": _sha256(img)}
    if kind == "published":
        url, expected = source.get("url", ""), (source.get("sha256") or "").lower()
        host = urllib.parse.urlparse(url).hostname or ""
        if urllib.parse.urlparse(url).scheme != "https" or host not in PUBLISHER_HOSTS:
            raise RLError(f"published images come only from {sorted(PUBLISHER_HOSTS)} over https",
                          EXIT_REFUSED)
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise RLError("published source needs the publisher's sha256 as evidence")
        name = Path(urllib.parse.urlparse(url).path).name
        data = _fetch(url)
        published = _fetch(url + ".sha256").decode(errors="replace").split()[0].lower()
        got = hashlib.sha256(data).hexdigest()
        if not (got == published == expected):
            raise RLError(f"sha256 mismatch: file {got}, publisher {published}, expected {expected}",
                          EXIT_REFUSED)
        raw = _single_image(name, data, partition)
        img = dest_dir / f"{partition}-{got[:12]}.img"
        img.write_bytes(raw)
        return img, {"kind": "published", "url": url, "sha256": got, "image_sha256": _sha256(img)}
    if kind == "vbmeta-off":
        if partition != "vbmeta":
            raise RLError("vbmeta-off applies only to the vbmeta partition")
        avbtool = need_tool("avbtool", "Run `./rl tools fetch avbtool`.")
        img = dest_dir / "vbmeta-disabled.img"
        run([avbtool, "make_vbmeta_image", "--flags", "2", "--padding_size", "4096",
             "--output", str(img)], check=True)
        return img, {"kind": "vbmeta-off", "path": str(img), "sha256": _sha256(img),
                     "how": "avbtool make_vbmeta_image --flags 2 --padding_size 4096"}
    raise RLError("source.kind must be stock, published or vbmeta-off")


def _single_image(name: str, data: bytes, partition: str) -> bytes:
    """A raw .img, or an Odin-style .img.tar holding exactly one <partition>.img."""
    if name.endswith(".img"):
        return data
    if not name.endswith(".tar"):
        raise RLError("published images must be .img or .img.tar")
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        members = [m for m in t.getmembers() if m.isfile()]
        if len(members) != 1 or members[0].name != f"{partition}.img":
            raise RLError(f"tar must hold exactly {partition}.img, found "
                          f"{[m.name for m in t.getmembers()]}", EXIT_REFUSED)
        return t.extractfile(members[0]).read()


def _fetch(url: str) -> bytes:
    # dl.twrp.me serves files only with its own download page as the Referer
    page = url[:-len(".sha256")] if url.endswith(".sha256") else url
    req = urllib.request.Request(url, headers={"User-Agent": "freehop",
                                               "Referer": page + ".html"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        return r.read()


def flash(job: str, partition: str, source: dict, decision: str, reboot: bool = True) -> dict:
    if partition not in ALLOWED:
        raise RLError(f"download-mode flashing is limited to {sorted(ALLOWED)}; {partition!r} is a "
                      "human step", EXIT_REFUSED)
    st = jobs.load(job)
    dev = st["device"]
    rollback = _stock_image(dev, partition)
    if not rollback:
        raise RLError(f"no stock {partition}.img for rollback: extract the matching stock firmware "
                      "first (intake with firmware)", EXIT_REFUSED)
    pit_p = WORK / "download" / dev / "pit.json"
    if not pit_p.exists():
        raise RLError("read the partition table first (download_check)", EXIT_REFUSED)
    import json
    names = {e["name"] for e in json.loads(pit_p.read_text())}
    pit_name = next((n for n in ALLOWED[partition] if n in names), None)
    if not pit_name:
        raise RLError(f"this phone's PIT has no {ALLOWED[partition]} partition", EXIT_REFUSED)
    img, prov = _resolve_source(dev, partition, source)
    jobs.consume(job, decision, "download-flash")
    _to_download_mode(dev)
    args = [_heimdall(), "flash", f"--{pit_name}", str(img)]
    if not reboot:
        args.append("--no-reboot")
    cp = run(args, timeout=900)
    out = (cp.stdout or "") + (cp.stderr or "")
    ok = cp.returncode == 0
    rec = {"at": now(), "partition": partition, "pit_name": pit_name, "provenance": prov,
           "rollback": str(rollback), "ok": ok, "decision": decision}
    jdump(rec, WORK / "download" / dev / f"flash-{partition}-{int(time.time())}.json")
    st = jobs.load(job)
    st["history"].append({"at": now(), "step": st["step"], "note":
                          f"download-mode flash {pit_name} ({prov['kind']}, sha256 {prov['sha256'][:12]}) "
                          f"{'ok' if ok else 'FAILED'}; rollback {rollback.name}; decision {decision}"})
    jobs.save(st)
    if not ok:
        raise RLError(f"heimdall flash failed:\n{out[-1500:]}")
    result = {"flashed": pit_name, "provenance": prov, "rollback": str(rollback)}
    if partition == "recovery" and not reboot:
        try:
            jobs.human(job, RECOVERY_KEYS)
        except RLError:
            pass
        result["human"] = ("one button press, written to HUMAN.md: show it to the human, stop; "
                           "after human-done, call download_verify")
    return result


RECOVERY_KEYS = """The new recovery is flashed and the phone is waiting in download mode. Boot it
straight into recovery now: stock Android would put the stock recovery back on its first boot.

1. Hold Volume Down + Power until the screen goes black (about 7 seconds).
2. The moment it goes black, switch to Volume Up + Power and hold until the recovery appears.
   (Phones with a Home or Bixby key: see that phone's page on twrp.me for the combination.)
3. Leave it in recovery. Nothing else to do on the phone.
"""


def verify(job: str, timeout: int = 300) -> dict:
    """After a recovery flash: is the phone in the new recovery, and does fastbootd work?"""
    st = jobs.load(job)
    dev = st["device"]
    serial = lab_device(dev)["serial"]
    end = time.time() + timeout
    while (state := adb_state(serial)) not in ("device", "recovery") and time.time() < end:
        time.sleep(3)
    if state not in ("device", "recovery"):
        raise RLError(f"the phone did not come up over adb within {timeout}s (state {state})", 3)
    _, twrp = shell(serial, "getprop ro.twrp.version")
    twrp = twrp.strip()
    out = {"adb_state": state, "twrp_version": twrp or None}
    if state != "recovery":
        out["note"] = ("booted to Android, not recovery: stock may have restored its recovery. "
                       "Check with `adb reboot recovery` before deciding to reflash")
        return out
    adb(serial, "reboot", "fastboot", timeout=60)
    end = time.time() + 120
    while not fastboot_present(serial) and time.time() < end:
        time.sleep(3)
    try:
        require_fastbootd(dev)
        out["fastbootd"] = True
    except RLError as e:
        out["fastbootd"] = False
        out["fastbootd_error"] = str(e)[:300]
    return out
