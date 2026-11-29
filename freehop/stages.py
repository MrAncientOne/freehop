"""Pipeline stages: the coarse units the MCP server exposes and the future deterministic
orchestrator will call. Each stage groups the steps that need no judgement and returns a
short summary; detail stays on disk (paths in the result).

The job's files are the source of truth. `status()` restores the exact state after a
compaction, a new session or a usage-limit stop.
"""
from __future__ import annotations

import difflib
import re
import subprocess
import threading
import time
import traceback
from pathlib import Path

from . import job as jobs
from .common import (JOBS, ROOT, WORK, RLError, device_dir, jdump, jload, lab_device, now,
                     real_tool)

RESEARCH = ROOT / "research"
MAX_REGRESSIONS_SHOWN = 40

# What to do next, per job step (a pointer into docs/workflow.md, not a script).
NEXT = {
    "setup": "intake: give firmware and/or image; make sure refs are fetched (refs_fetch).",
    "baseline": "phone must run stock: capture_baseline. If it doesn't, request a human step.",
    "dossier": "intake with the stock firmware path.",
    "image": "intake with the GSI image path the human chose.",
    "package": "prepare (applies rules, injects the package).",
    "inject": "prepare.",
    "flash": "decide (action flash, and wipe if switching systems), then deploy, then wait.",
    "boot": "wait for the running deploy.",
    "snapshot": "evaluate.",
    "diff": "evaluate.",
    "triage": "investigate the top regression, then change (one change), prepare, deploy.",
    "report": "finish.",
    "done": "nothing: job is done.",
}


# ---- helpers --------------------------------------------------------------------

def _st(job: str) -> dict:
    return jobs.load(job)


def _set(job: str, **fields) -> dict:
    st = _st(job)
    st.update(fields)
    jobs.save(st)
    return st


def _step(job: str, step: str, note: str) -> None:
    jobs.set_step(job, step, note)


def _run_file(job: str) -> Path:
    return JOBS / job / "run.json"


def _latest_diff(device: str) -> dict | None:
    diffs = sorted((device_dir(device) / "diffs").glob("*.json"), key=lambda p: p.stat().st_mtime)
    return (jload(diffs[-1]) | {"path": _rel(diffs[-1])}) if diffs else None


def _rel(p) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def _safe(fn, *a, **kw) -> dict:
    """Run a stage; turn tool errors into a result the agent can read (exit_code 2 = refused)."""
    try:
        return fn(*a, **kw)
    except RLError as e:
        return {"error": str(e), "exit_code": e.code,
                "meaning": {2: "refused by a guardrail", 3: "human step needed: stop",
                            4: "verdict FAIL"}.get(e.code, "error")}


# ---- status -------------------------------------------------------------------

def status(job: str | None = None) -> dict:
    """Everything needed to re-orient, in a few lines."""
    from .misc import doctor
    doc = doctor()
    out: dict = {"ok": doc["ok"], "problems": doc["problems"], "jobs": jobs.list_jobs()}
    if not job:
        return out
    st = _st(job)
    decs = jobs.decisions(job)
    out["job"] = {
        "job": job, "device": st["device"], "step": st["step"], "image": st.get("image"),
        "prepared_image": st.get("prepared_image"), "baseline": st.get("baseline"),
        "candidate": st.get("candidate"), "attempts": st.get("attempts", {}),
        "next": NEXT.get(st["step"], "see docs/workflow.md"),
        "recent_decisions": [{"id": d["id"], "action": d["action"], "feature": d.get("feature"),
                              "choice": d["choice"], "consumed": d.get("consumed"),
                              "outcome": (d.get("outcome") or {}).get("result")}
                             for d in decs[-5:]],
        "unused_flash_decisions": [d["id"] for d in decs
                                   if d["action"] in ("flash", "wipe") and not d.get("consumed")],
    }
    hp = JOBS / job / "HUMAN.md"
    if hp.exists():
        out["job"]["human_pending"] = hp.read_text()
    if _run_file(job).exists():
        out["job"]["run"] = jload(_run_file(job))
    d = _latest_diff(st["device"])
    if d:
        out["job"]["latest_diff"] = {"path": d["path"], "verdict": d["verdict"],
                                     "regressions": d["regressions"]}
    return out


# ---- intake -------------------------------------------------------------------

def intake(job: str, device: str, firmware: str | None = None, image: str | None = None,
           note: str = "") -> dict:
    lab_device(device)  # must be allowlisted
    if not (JOBS / job / "state.json").exists():
        jobs.new(job, device, image, note or "created by intake")
    out: dict = {"job": job}
    if firmware:
        from . import dossier
        ex = dossier.extract(device, Path(firmware))
        d = dossier.build(device)
        out["firmware"] = {"trees": list(ex["trees"]), **d}
        _step(job, "image", f"dossier built: {d['dossier']}")
    if image:
        from .image import ImageView, classify, prepare_raw
        from .common import stamp
        raw = prepare_raw(Path(image), WORK / "classify" / stamp())
        c = classify(ImageView(raw))
        _set(job, image=image, image_type=c["type"], image_fs=c["fs"])
        out["image"] = {"type": c["type"], "fs": c["fs"], "evidence": c["evidence"],
                        "capabilities": c["capabilities"],
                        "android": c["props"].get("ro.build.version.release")
                        or c["props"].get("ro.system.build.version.release")}
        dpath = device_dir(device) / "dossier.json"
        if dpath.exists():
            dz = jload(dpath)
            out["image"]["vendor_api_level"] = dz.get("vendor_api_level")
            out["image"]["check"] = ("compare the image's Android version with the vendor API level "
                                     "(research catalog §1i, compatibility window)")
        if c["type"] == "not-gsi":
            out["refused"] = "not a GSI; ask the human for another image"
    return out


def capture_baseline(job: str, label: str) -> dict:
    """Two stock snapshots and a stock-vs-stock diff: the extractor must be stable."""
    from .diff import run_diff
    from .snapshot import capture
    st = _st(job)
    dev = st["device"]
    dz = device_dir(dev) / "dossier.json"
    if not dz.exists() or not (jload(dz).get("overlay_keys") or {}).keys() - {"_missing"}:
        raise RLError("build the dossier first (intake with the stock firmware, aapt2 available): "
                      "the baseline must include the stock resource values to compare against")
    a = capture(dev, label)
    b = capture(dev, f"{label}-recheck")
    d = run_diff(dev, label, f"{label}-recheck")
    if d["verdict"] != "PASS":
        return {"baseline": None, "stable": False, "regressions": d["regressions"],
                "diff": _rel(d["written"]),
                "next": "the fact extractor is unstable on stock; fix the parser (dev mode)"}
    _set(job, baseline=label)
    _step(job, "dossier" if not (device_dir(dev) / "dossier.json").exists() else "package",
          f"baseline {label} captured and stable")
    return {"baseline": label, "stable": True, "unknown_facts": a["unknown_facts"],
            "snapshot": _rel(a["snapshot"])}


# ---- prepare ------------------------------------------------------------------

def prepare(job: str) -> dict:
    from .inject import run_inject
    from .rules import apply as apply_rules
    st = _st(job)
    if not st.get("image"):
        raise RLError("no image set; run intake with the human's chosen image")
    dev = st["device"]
    rules = apply_rules(dev) if (device_dir(dev) / "dossier.json").exists() else {"rules": [], "props": {}}
    if st.get("image_fs") == "erofs":
        _set(job, prepared_image=st["image"])
        _step(job, "flash", "EROFS image: flashing unmodified (inject is ext4-only)")
        return {"prepared_image": st["image"], "injected": False,
                "note": "EROFS: package not injected; see docs/package-format.md"}
    rec = run_inject(job, dev, Path(st["image"]))
    _set(job, prepared_image=rec["output_image"])
    _step(job, "flash", f"prepared {rec['output_image']}")
    return {"prepared_image": _rel(rec["output_image"]), "size": rec["output_size"],
            "ops": [{"op": o["op"], "path": o["path"]} for o in rec["ops"]],
            "rules": [r["id"] for r in rules["rules"]]}


# ---- deploy (background) + wait ---------------------------------------------------

_threads: dict[str, threading.Thread] = {}


def _write_run(job: str, **kw) -> dict:
    p = _run_file(job)
    cur = jload(p, default={})
    cur.update(kw)
    cur["updated"] = now()
    jdump(cur, p)
    return cur


def deploy(job: str, flash_decision: str, wipe_decision: str | None = None,
           boot_timeout: int = 900) -> dict:
    """Start reboot→fastbootd→flash→(wipe)→reboot→wait-boot in the background. Returns at once."""
    st = _st(job)
    if not st.get("prepared_image"):
        raise RLError("nothing prepared; run prepare first")
    run = jload(_run_file(job), default={})
    if run.get("state") == "running" and job in _threads and _threads[job].is_alive():
        raise RLError("a deploy is already running for this job; call wait")
    _write_run(job, state="running", stage="starting", started=now(), result=None, error=None,
               flash_decision=flash_decision, wipe_decision=wipe_decision)
    t = threading.Thread(target=_deploy_worker, daemon=True,
                         args=(job, flash_decision, wipe_decision, boot_timeout))
    _threads[job] = t
    t.start()
    return {"started": True, "next": "call wait (it blocks until the deploy finishes)"}


def _deploy_worker(job, flash_decision, wipe_decision, boot_timeout):
    from . import flash as fl
    from .device import fastboot_present, getvar
    try:
        st = _st(job)
        dev = st["device"]
        serial = lab_device(dev)["serial"]
        _write_run(job, stage="to-fastbootd")
        if not (fastboot_present(serial) and getvar(serial, "is-userspace") == "yes"):
            fl.reboot(dev, "fastboot")
            end = time.time() + 180
            while time.time() < end and not fastboot_present(serial):
                time.sleep(3)
        _write_run(job, stage="flash")
        fl.flash(job, "system", Path(st["prepared_image"]), flash_decision)
        if wipe_decision:
            _write_run(job, stage="wipe")
            fl.wipe(job, wipe_decision)
        _write_run(job, stage="reboot")
        fl.reboot(dev, "system")
        _step(job, "boot", "flashed; waiting for boot")
        _write_run(job, stage="wait-boot")
        b = fl.wait_boot(dev, boot_timeout)
        result = {"boot": b}
        if b["result"] != "booted":
            _write_run(job, stage="boot-logs")
            from .logs import capture_boot
            logs = capture_boot(dev, 180)
            result["logs"] = {"dir": _rel(logs["dir"]), "summary": _rel(logs["summary"]),
                              "signature_counts": logs["signature_counts"]}
            result["top_signatures"] = _top_signatures(Path(logs["dir"]) / "signatures.json")
            _step(job, "triage", f"boot failed: {b['result']}")
        else:
            _step(job, "snapshot", "booted")
        _write_run(job, state="done", stage="finished", result=result)
    except RLError as e:
        _write_run(job, state="failed", error=str(e), exit_code=e.code)
    except Exception as e:  # keep the record honest about tool bugs
        _write_run(job, state="failed", error=f"tool error: {e}", trace=traceback.format_exc()[-2000:])


def _top_signatures(path: Path, n: int = 12) -> list[str]:
    if not path.exists():
        return []
    sig = jload(path)
    flat = [(it["count"], cls, it["signature"]) for cls, items in sig.items() for it in items]
    flat.sort(reverse=True)
    return [f"{cls} x{c}: {s[:180]}" for c, cls, s in flat[:n]]


def wait(job: str, max_minutes: float = 10) -> dict:
    """Block until the running deploy finishes or max_minutes passes. Waiting costs no tokens."""
    end = time.time() + max_minutes * 60
    while True:
        run = jload(_run_file(job), default={})
        if run.get("state") in ("done", "failed") or not run:
            return run or {"state": "idle"}
        if run.get("state") == "running" and job not in _threads:
            # server restarted mid-deploy: the worker is gone, the phone state is unknown
            return {**run, "state": "lost",
                    "next": "the deploy worker was lost (server restart); check the phone with status"}
        if time.time() >= end:
            return {**run, "still_running": True, "next": "call wait again"}
        time.sleep(5)


def run_deploy_blocking(job: str, flash_decision: str, wipe_decision: str | None,
                        boot_timeout: int = 900) -> dict:
    """CLI path (`./rl deploy --wait`), e.g. as a background shell command."""
    deploy(job, flash_decision, wipe_decision, boot_timeout)
    _threads[job].join()
    return jload(_run_file(job))


# ---- evaluate ---------------------------------------------------------------------

def evaluate(job: str) -> dict:
    from .diff import run_diff
    from .snapshot import capture
    st = _st(job)
    dev, base = st["device"], st.get("baseline")
    if not base:
        raise RLError("no baseline; capture_baseline on stock first")
    n = 1 + max([int(m.group(1)) for p in (device_dir(dev) / "snapshots").glob("cand-*.json")
                 if (m := re.match(r"cand-(\d+)\.json$", p.name))] or [0])
    label = f"cand-{n}"
    snap = capture(dev, label)
    d = run_diff(dev, base, label)
    _set(job, candidate=label)
    regs = [f for f in d["findings"] if f["severity"] == "regression"]
    # Attach the outcome to the flash decision that produced this candidate.
    used = [x for x in jobs.decisions(job) if x["action"] == "flash" and x.get("consumed")
            and not x.get("outcome")]
    if used:
        jobs.outcome(job, used[-1]["id"], "pass" if d["verdict"] == "PASS" else "partial",
                     [_rel(d["written"]), _rel(snap["snapshot"])], f"evaluate {label}")
    pending_change = [x for x in jobs.decisions(job) if x["action"] == "package-change"
                      and not x.get("outcome")]
    _step(job, "report" if d["verdict"] == "PASS" else "triage", f"diff {d['verdict']} on {label}")
    return {"candidate": label, "verdict": d["verdict"], "regressions": len(regs),
            "excepted": d["excepted"], "unknown_facts": d["unknown"],
            "regression_list": [f"{f['fact']}: {f['status']} {f.get('item', '')}"
                                for f in regs[:MAX_REGRESSIONS_SHOWN]],
            "truncated": max(0, len(regs) - MAX_REGRESSIONS_SHOWN),
            "diff": _rel(d["written"]),
            "open_change_decisions": [x["id"] for x in pending_change],
            "next": "record_outcome for each open change decision, then investigate"
            if pending_change else ("finish" if d["verdict"] == "PASS" else "investigate")}


# ---- investigate --------------------------------------------------------------------

FACT_RAW = {"camera_ids": "camera", "camera_count": "camera", "sensor_types": "sensors",
            "display_modes": "display", "hdr_types": "display", "audio_devices": "audio_policy",
            "voice_reg": "telephony", "data_reg": "telephony", "ims_registered": "ims",
            "fingerprint_service": "fingerprint", "fingerprint_sensor_types": "fingerprint",
            "vibrator_service": "vibrator", "wifi_enabled": "wifi", "bluetooth_enabled": "bluetooth",
            "nfc_service": "nfc", "battery_present": "battery", "features": "features",
            "hals": "services", "services": "services"}
FACT_SIGNATURES = {"camera": ["camera", "service_missing", "hal_died", "permission",
                              "missing_class_or_method"],
                   "telephony": ["service_missing", "hal_died", "java_crash"],
                   "ims": ["ims", "permission", "missing_class_or_method", "service_missing"],
                   "fingerprint": ["service_missing", "hal_died", "selinux_denial"],
                   "audio_policy": ["service_missing", "hal_died", "selinux_denial"]}
FACT_KEYWORDS = {"camera": ["camera"], "telephony": ["radio", "ril"], "ims": ["ims"],
                 "fingerprint": ["fingerprint", "fod"], "audio_policy": ["audio"],
                 "display": ["brightness", "display"], "sensors": ["sensor"],
                 "vibrator": ["vibrat"], "bluetooth": ["bluetooth", "sysbta"]}


def investigate(job: str, fact: str, max_lines: int = 120) -> dict:
    """Evidence bundle for one regression: logs, raw stock-vs-candidate, reference hits."""
    from .logs import collect
    st = _st(job)
    dev, base, cand = st["device"], st.get("baseline"), st.get("candidate")
    if not (base and cand):
        raise RLError("need a baseline and a candidate (evaluate first)")
    raw_key = FACT_RAW.get(fact, fact)
    bundle: dict = {"fact": fact, "raw_key": raw_key}

    def raw_dir(label):
        return Path(jload(device_dir(dev) / "snapshots" / f"{label}.json")["raw_dir"])

    a = (raw_dir(base) / f"{raw_key}.txt")
    b = (raw_dir(cand) / f"{raw_key}.txt")
    if a.exists() and b.exists():
        diff = list(difflib.unified_diff(a.read_text(errors="replace").splitlines(),
                                         b.read_text(errors="replace").splitlines(),
                                         "stock", "candidate", lineterm="", n=1))
        bundle["raw_diff"] = diff[:max_lines // 2]
        bundle["raw_diff_truncated"] = max(0, len(diff) - max_lines // 2)
        bundle["raw_files"] = [_rel(a), _rel(b)]
    logs = collect(dev, f"investigate-{fact}")
    sig = jload(Path(logs["dir"]) / "signatures.json")
    wanted = FACT_SIGNATURES.get(raw_key)
    lines = []
    for cls, items in sig.items():
        if wanted and cls not in wanted:
            continue
        for it in items[:6]:
            lines.append(f"{cls} x{it['count']} (line {it['first_line']}): {it['signature'][:200]}")
    bundle["log_signatures"] = lines[:30]
    bundle["logs"] = _rel(logs["dir"])
    kws = FACT_KEYWORDS.get(raw_key, [raw_key])
    bundle["ref_hits"] = []
    for kw in kws:
        bundle["ref_hits"] += search_refs(kw, max_hits=8, roots=["refs/device_phh_treble",
                                                                 "refs/treble_app"])["hits"]
    bundle["catalog_hits"] = search_refs(kws[0], max_hits=6, roots=["research"])["hits"]
    dz = device_dir(dev) / "dossier.json"
    if dz.exists():
        c = jload(dz).get("candidates", {})
        if raw_key in ("ims", "camera"):
            bundle["stock_blob_candidates"] = c.get(raw_key, [])[:10]
    bundle["note"] = ("Leads, not facts: confirm each in the cited file before a change "
                      "(AGENTS.md, Evidence). See docs/triage.md for this fact.")
    return bundle


def search_refs(query: str, max_hits: int = 20, roots: list[str] | None = None) -> dict:
    """Fixed-string, case-insensitive search of refs/ and research/. Returns path:line hits."""
    roots = roots or ["refs", "research"]
    grep = real_tool("grep") or "grep"
    hits = []
    for r in roots:
        p = ROOT / r
        if not p.exists():
            continue
        cp = subprocess.run([grep, "-rniIF", "--exclude-dir=.git", "-m", "3", query, str(p)],
                            capture_output=True, text=True, timeout=60)
        for line in cp.stdout.splitlines():
            path, _, rest = line.partition(":")
            ln, _, text = rest.partition(":")
            hits.append(f"{_rel(path)}:{ln}: {text.strip()[:200]}")
            if len(hits) >= max_hits:
                break
    missing = [r for r in roots if not (ROOT / r).exists()]
    return {"query": query, "hits": hits[:max_hits],
            **({"missing_roots": missing, "hint": "run refs_fetch"} if missing else {})}


# ---- change -----------------------------------------------------------------------

def change(job: str, feature: str, edit: dict, question: str, options: list[str], choice: str,
           reason: str, evidence: list[str], scope: str = "", why_not_general: str = "") -> dict:
    """Record a package-change decision and apply one validated edit to the device package.

    edit keys (any subset): set_props {k: v}, unset_props [k], add_files [{src,dest,mode?,context?,why?}],
    remove_files [dest], add_overlays [name], add_exceptions [{fact,item,reason,evidence}].
    """
    from .inject import _resolve_file
    jobs.check_scope(scope, why_not_general)
    allowed = {"set_props", "unset_props", "add_files", "remove_files", "add_overlays",
               "add_exceptions"}
    if not edit or set(edit) - allowed:
        raise RLError(f"edit must use only {sorted(allowed)}")
    st = _st(job)
    dev = st["device"]
    pkg_dir = device_dir(dev) / "package"
    man_p = pkg_dir / "manifest.json"
    man = jload(man_p, default={"props": {}, "files": [], "overlays": []})
    # validate everything before recording anything
    for f in edit.get("add_files", []):
        _resolve_file(dev, pkg_dir, f)
    for k in edit.get("set_props", {}):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", k):
            raise RLError(f"bad prop name {k!r}")
    for e in edit.get("add_exceptions", []):
        if not (e.get("fact") and e.get("item") and e.get("reason") and e.get("evidence")):
            raise RLError("each exception needs fact, item, reason and evidence")
    dec = jobs.decide(job, question=question, options=options, choice=choice, reason=reason,
                      action="package-change", inputs=evidence, feature=feature,
                      scope=scope, why_not_general=why_not_general)
    man.setdefault("props", {}).update(edit.get("set_props", {}))
    for k in edit.get("unset_props", []):
        man["props"].pop(k, None)
    rm = set(edit.get("remove_files", []))
    man["files"] = [f for f in man.get("files", []) if f["dest"] not in rm]
    for f in edit.get("add_files", []):
        man["files"] = [x for x in man["files"] if x["dest"] != f["dest"]] + \
            [{**f, "why": f.get("why", f"decision {dec['id']}")}]
    for o in edit.get("add_overlays", []):
        if o not in man.setdefault("overlays", []):
            man["overlays"].append(o)
    jdump(man, man_p)
    if edit.get("add_exceptions"):
        ex_p = device_dir(dev) / "diff-exceptions.json"
        ex = jload(ex_p, default=[])
        jdump(ex + edit["add_exceptions"], ex_p)
    _step(job, "package", f"change {dec['id']} for {feature}")
    return {"decision": dec["id"], "feature": feature,
            "attempts": _st(job)["attempts"].get(feature), "next": "prepare, decide flash, deploy"}


# ---- artifacts, human, finish, rules -----------------------------------------------------

READABLE = ("work/", "devices/", "jobs/", "refs/", "research/", "docs/", "rules/")


def read_artifact(path: str, start: int = 1, lines: int = 120) -> dict:
    p = (ROOT / path).resolve()
    rel = _rel(p)
    if not rel.startswith(READABLE) or ".." in Path(path).parts:
        raise RLError(f"read_artifact is limited to {READABLE}")
    if not p.is_file():
        raise RLError(f"not a file: {rel}")
    lines = max(1, min(lines, 300))
    text = p.read_text(errors="replace").splitlines()
    chunk = text[start - 1: start - 1 + lines]
    return {"path": rel, "start": start, "lines": len(chunk), "total_lines": len(text),
            "text": "\n".join(f"{start + i}: {l[:400]}" for i, l in enumerate(chunk))}


def human(job: str, instructions: str) -> dict:
    try:
        jobs.human(job, instructions)
    except RLError as e:
        return {"human_step": _rel(JOBS / job / "HUMAN.md"), "message": str(e),
                "next": "stop and show the human the request"}
    return {}


def finish(job: str) -> dict:
    from .misc import report
    r = report(job)
    decs = jobs.decisions(job)
    groups: dict[tuple, list] = {}
    for d in decs:
        if d["action"] == "package-change" and (d.get("outcome") or {}).get("result") == "pass":
            groups.setdefault((d.get("feature"), d["choice"]), []).append(d["id"])
    cands = [{"feature": f, "choice": c, "decisions": ids} for (f, c), ids in groups.items()]
    _step(job, "done", "finished")
    return {"report": _rel(r["report"]), "rule_candidates": cands,
            "next": "add per-feature verdicts to REPORT.md; propose rules for candidates with a cited source"}


def propose_rule(rule: dict) -> dict:
    from .common import RULES
    from .rules import validate
    rule = {**rule, "status": "proposed"}
    validate(rule)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", rule["id"]):
        raise RLError("rule id: lowercase letters, digits, . _ -")
    p = RULES / f"{rule['id']}.json"
    if p.exists():
        raise RLError(f"rule {rule['id']} exists")
    jdump(rule, p)
    return {"rule": _rel(p)}


def record_outcome(job: str, decision: str, result: str, evidence: list[str], note: str = "") -> dict:
    r = jobs.outcome(job, decision, result, evidence, note)
    return {"decision": r["id"], "outcome": r["outcome"]["result"]}


def decide(job: str, action: str, question: str, options: list[str], choice: str, reason: str,
           evidence: list[str], feature: str | None = None, scope: str | None = None,
           why_not_general: str | None = None) -> dict:
    if action == "package-change":
        raise RLError("use change for package changes (it records the decision and applies the edit)")
    d = jobs.decide(job, question=question, options=options, choice=choice, reason=reason,
                    action=action, inputs=evidence, feature=feature, scope=scope,
                    why_not_general=why_not_general)
    return {"decision": d["id"], "action": action}
