"""refs (reference source clones), doctor (environment check), report (parity report)."""
from __future__ import annotations

import os

from . import job as jobs
from .common import EXIT_REFUSED, GUARD_BIN, JOBS, LAB, REFS, ROOT, RLError, device_dir, jload, now, real_tool, run

# Reference sources an agent greps instead of recalling from memory. Default branches only;
# the clone records which branch and commit it got.
REF_REPOS = {
    "device_phh_treble": "https://github.com/TrebleDroid/device_phh_treble",
    "treble_app": "https://github.com/TrebleDroid/treble_app",
    "vendor_hardware_overlay": "https://github.com/TrebleDroid/vendor_hardware_overlay",
    "treble_presets": "https://github.com/TrebleDroid/treble_presets",
    "vendor_interfaces": "https://github.com/TrebleDroid/vendor_interfaces",
    "treble_experimentations.wiki": "https://github.com/phhusson/treble_experimentations.wiki",
    "extract-utils": "https://github.com/LineageOS/android_tools_extract-utils",
}


def refs_fetch(names: list[str] | None) -> dict:
    git = real_tool("git")
    if not git:
        raise RLError("git not found")
    REFS.mkdir(exist_ok=True)
    out = {}
    for name, url in REF_REPOS.items():
        if names and name not in names:
            continue
        dest = REFS / name
        if dest.exists():
            run([git, "-C", str(dest), "pull", "--ff-only", "--depth", "1"], timeout=600)
        else:
            cp = run([git, "clone", "--depth", "1", url, str(dest)], timeout=1800)
            if cp.returncode != 0:
                out[name] = f"FAILED: {(cp.stderr or '').strip()[-300:]}"
                continue
        head = run([git, "-C", str(dest), "rev-parse", "HEAD"]).stdout.strip()
        branch = run([git, "-C", str(dest), "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        out[name] = f"{branch}@{head[:12]}"
    (REFS / "VERSIONS.txt").write_text(
        f"fetched {now()}\n" + "\n".join(f"{k} {v}" for k, v in sorted(out.items())) + "\n")
    return out


TOOLS = {
    "adb": "required (android-tools, or ./rl tools fetch platform-tools)",
    "fastboot": "required (android-tools, or ./rl tools fetch platform-tools)",
    "debugfs": "required (e2fsprogs)", "e2fsck": "required (e2fsprogs)",
    "resize2fs": "required (e2fsprogs)", "dumpe2fs": "required (e2fsprogs)",
    "xz": "required", "openssl": "required", "git": "required",
    "lpunpack": "optional: super.img extraction (a built-in reader is used without it)",
    "lz4": "Samsung firmware (lz4)",
    "fsck.erofs": "EROFS images (erofs-utils)",
    "aapt2": "stock overlay keys for the resource diff + overlay builds (./rl tools fetch build-tools)", "zipalign": "overlay builds",
    "apksigner": "overlay builds",
    "java": "apksigner, jadx, apktool (distro JDK, e.g. openjdk 21)",
    "payload-dumper-go": "payload.bin OTA extraction (./rl tools fetch payload-dumper-go)",
    "avbtool": "vbmeta info in the dossier (./rl tools fetch avbtool)",
    "heimdall": "Samsung only: recovery/vbmeta in download mode (distro package)",
    "dump.f2fs": "F2FS stock partitions, needs -r (./rl tools fetch f2fs-tools)",
    "node": "REA (maintainer shim work): Node.js 22.23.4+ / 24.22.1+ / 26.12.1+",
    "jadx": "REA APK decompilation (./rl tools fetch jadx; needs java)",
    "apktool": "REA Android resource decoding (./rl tools fetch apktool; needs java)",
}


INSTALL = {
    "arch": "sudo pacman -S --needed android-tools e2fsprogs erofs-utils lz4 xz openssl git python",
    "debian": "sudo apt install adb fastboot e2fsprogs erofs-utils lz4 xz-utils openssl git python3 python3-venv",
    "fedora": "sudo dnf install android-tools e2fsprogs erofs-utils lz4 xz openssl git python3",
    "suse": "sudo zypper install android-tools android-tools-partition e2fsprogs erofs-utils lz4 xz openssl git python3",
}


def platform_info() -> dict:
    import os
    if os.name == "nt":
        raise RLError("native Windows is not supported: run freehop inside WSL2 (docs/install.md)",
                      EXIT_REFUSED)
    info = {"os": "unknown", "family": None, "wsl": False}
    try:
        osr = {}
        with open("/etc/os-release") as fh:
            os_lines = fh.read().splitlines()
        for line in os_lines:
            if "=" in line:
                k, v = line.split("=", 1)
                osr[k] = v.strip('"')
        info["os"] = osr.get("PRETTY_NAME", osr.get("ID", "unknown"))
        ids = f"{osr.get('ID', '')} {osr.get('ID_LIKE', '')}"
        for fam, keys in (("arch", ("arch",)), ("debian", ("debian", "ubuntu")),
                          ("fedora", ("fedora", "rhel")), ("suse", ("suse", "opensuse"))):
            if any(k in ids.split() or ids.startswith(k) for k in keys):
                info["family"] = fam
                break
    except OSError:
        pass
    try:
        with open("/proc/version") as fh:
            info["wsl"] = "microsoft" in fh.read().lower()
    except OSError:
        pass
    info["install"] = INSTALL.get(info["family"] or "", "see docs/install.md")
    return info


def doctor() -> dict:
    tools = {t: (real_tool(t) or f"MISSING - {why}") for t, why in TOOLS.items()}
    missing_required = [t for t, why in TOOLS.items() if why.startswith("required") and not real_tool(t)]
    guard_active = str(GUARD_BIN.resolve()) in [os.path.realpath(p) for p in
                                                os.environ.get("PATH", "").split(os.pathsep) if p]
    lab = LAB / "devices.json"
    devices = []
    if lab.exists():
        from .device import where
        for d in jload(lab).get("devices", []):
            try:
                devices.append(where(d["id"]))
            except RLError as e:
                devices.append({"device": d.get("id"), "error": str(e)})
    pending = [p.parent.name for p in JOBS.glob("*/HUMAN.md")]
    problems = []
    plat = platform_info()
    from .tools import listing
    tools_lock = {k: v["installed"] for k, v in listing().items() if v["installed"]}
    node = real_tool("node")
    if node:
        v = run([node, "--version"]).stdout.strip().lstrip("v")
        tools["node"] = f"{node} ({v})"
        try:
            major, minor, patch = (int(x) for x in v.split(".")[:3])
            ok_node = (major == 22 and (minor, patch) >= (23, 4)) or \
                (major == 24 and (minor, patch) >= (22, 1)) or (major, minor, patch) >= (26, 12, 1)
        except ValueError:
            ok_node = False
        if not ok_node:
            tools["node"] += " - too old for REA (./rl tools fetch node)"
    if missing_required:
        problems.append(f"missing required tools: {', '.join(missing_required)}. "
                        f"Install: {plat['install']}")
    if plat["wsl"] and lab.exists() and devices and all(
            d.get("adb") == "absent" and not d.get("fastboot") for d in devices):
        problems.append("WSL: no phone visible. Attach it from Windows with usbipd "
                        "(docs/install.md, WSL2), and re-attach after it changes mode.")
    if not guard_active:
        problems.append("guard wrappers not on PATH: run `source env.sh`")
    if not lab.exists():
        problems.append("lab/devices.json missing (human creates it from lab/devices.example.json)")
    if pending:
        problems.append(f"human steps pending in jobs: {', '.join(pending)}")
    return {"ok": not problems, "problems": problems, "tools": tools, "devices": devices,
            "platform": plat, "fetched_tools": tools_lock, "repo": str(ROOT)}


def report(job: str) -> dict:
    st = jobs.load(job)
    dev = st["device"]
    decs = jobs.decisions(job)
    diffs = sorted((p for p in (device_dir(dev) / "diffs").glob("*.json")
                    if not p.name.endswith(".suspects.json")), key=lambda p: p.stat().st_mtime)
    lines = [f"# Parity report: {job}", "", f"- device: {dev}", f"- image: {st.get('image')}",
             f"- step: {st['step']}", f"- generated: {now()}", ""]
    sus = sorted((device_dir(dev) / "diffs").glob("*.suspects.json"), key=lambda p: p.stat().st_mtime)
    if not st.get("baseline") and sus:
        s = jload(sus[-1])
        lines += [f"## No stock baseline: {sus[-1].name}", "",
                  f"verdict **NO-BASELINE**. {s['caveat']}", "",
                  f"{s['suspects']} suspects (inferred, not proven); unknown facts: "
                  f"{', '.join(s['unknown_facts']) or '-'}", "",
                  "| fact | item | why |", "|---|---|---|"]
        for f in s["findings"]:
            lines.append(f"| {f['fact']} | `{f.get('item', '')}` | {f.get('why', '')} |")
        lines.append("")
    elif diffs:
        d = jload(diffs[-1])
        lines += [f"## Latest diff: {diffs[-1].name}", "",
                  f"verdict **{d['verdict']}**, regressions {d['regressions']}, "
                  f"excepted {d['excepted']}, unknown facts: {', '.join(d['unknown']) or '-'}", "",
                  "| fact | status | item | note |", "|---|---|---|---|"]
        for f in d["findings"]:
            if f["status"] in ("missing", "fewer", "lost", "differs"):
                lines.append(f"| {f['fact']} | {'REGRESSION' if f['severity'] == 'regression' else 'excepted'}"
                             f" {f['status']} | `{f.get('item', '')}` | {f.get('excepted', '')} |")
        lines.append("")
    else:
        lines += ["## No diff yet", ""]
    lines += ["## Features (attempt counts)", ""]
    for feat, n in sorted(st.get("attempts", {}).items()):
        last = [x for x in decs if x.get("feature") == feat]
        res = last[-1]["outcome"]["result"] if last and last[-1].get("outcome") else "open"
        lines.append(f"- {feat}: {n} attempts, last outcome: {res}")
    lines += ["", "## Decisions", ""]
    for x in decs:
        res = x["outcome"]["result"] if x.get("outcome") else "no outcome"
        lines.append(f"- {x['id']} [{x['action']}] {x['question']} → **{x['choice']}** ({res})")
    out = JOBS / job / "REPORT.md"
    out.write_text("\n".join(lines) + "\n")
    return {"report": str(out)}
