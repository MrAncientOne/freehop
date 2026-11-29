"""refs (reference source clones), doctor (environment check), report (parity report)."""
from __future__ import annotations

import os

from . import job as jobs
from .common import GUARD_BIN, JOBS, LAB, REFS, ROOT, RLError, device_dir, jload, now, real_tool, run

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
    "adb": "required (android-tools)",
    "fastboot": "required (android-tools)",
    "debugfs": "required (e2fsprogs)", "e2fsck": "required (e2fsprogs)",
    "resize2fs": "required (e2fsprogs)", "dumpe2fs": "required (e2fsprogs)",
    "xz": "required", "openssl": "required", "git": "required",
    "lpunpack": "firmware extraction of super.img (android-tools)",
    "lz4": "Samsung firmware (lz4)",
    "fsck.erofs": "EROFS images (erofs-utils)",
    "aapt2": "overlay builds (SDK build-tools)", "zipalign": "overlay builds",
    "apksigner": "overlay builds",
}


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
    if missing_required:
        problems.append(f"missing required tools: {', '.join(missing_required)}")
    if not guard_active:
        problems.append("guard wrappers not on PATH: run `source env.sh`")
    if not lab.exists():
        problems.append("lab/devices.json missing (human creates it from lab/devices.example.json)")
    if pending:
        problems.append(f"human steps pending in jobs: {', '.join(pending)}")
    return {"ok": not problems, "problems": problems, "tools": tools, "devices": devices,
            "repo": str(ROOT)}


def report(job: str) -> dict:
    st = jobs.load(job)
    dev = st["device"]
    decs = jobs.decisions(job)
    diffs = sorted((device_dir(dev) / "diffs").glob("*.json"), key=lambda p: p.stat().st_mtime)
    lines = [f"# Parity report: {job}", "", f"- device: {dev}", f"- image: {st.get('image')}",
             f"- step: {st['step']}", f"- generated: {now()}", ""]
    if diffs:
        d = jload(diffs[-1])
        lines += [f"## Latest diff: {diffs[-1].name}", "",
                  f"verdict **{d['verdict']}**, regressions {d['regressions']}, "
                  f"excepted {d['excepted']}, unknown facts: {', '.join(d['unknown']) or '-'}", "",
                  "| fact | status | item | note |", "|---|---|---|---|"]
        for f in d["findings"]:
            if f["status"] in ("missing", "fewer", "lost"):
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
