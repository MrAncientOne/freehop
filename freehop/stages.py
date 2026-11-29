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
        out = {"error": str(e), "exit_code": e.code, "kind": e.kind,
               "meaning": {2: "refused by a guardrail: the refusal is the answer",
                           3: "human step needed: stop", 4: "verdict FAIL"}.get(e.code, "error")}
        if e.repair:
            out["repair"] = e.repair
        if e.retryable is not None:
            out["retryable"] = e.retryable
        if e.may_have_taken_effect:
            out["may_have_taken_effect"] = True
        return out


# ---- status -------------------------------------------------------------------

def status(job: str | None = None) -> dict:
    """Everything needed to re-orient, in a few lines."""
    from .misc import doctor
    doc = doctor()
    out: dict = {"ok": doc["ok"], "problems": doc["problems"], "jobs": jobs.list_jobs()}
    pend = {p.stem: jload(p) for p in (WORK / "pending-restore").glob("*.json")}
    if pend:
        out["ok"] = False
        out["phone_settings_not_restored"] = pend
        out["problems"] = out["problems"] + [
            "a probe could not restore phone settings (adb dropped?): reconnect the phone; the next "
            "snapshot restores them first, or run the listed commands with adb shell"]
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
        spl = spl_check(device, c["props"].get("ro.build.version.security_patch"))
        if spl:
            out["image"]["spl"] = spl
            _set(job, preflight={"spl": spl})
        if c["type"] == "not-gsi":
            out["refused"] = "not a GSI; ask the human for another image"
    return out


def spl_check(device: str, image_spl: str | None) -> dict | None:
    """Preflight: KeyMint binds userdata keys to the newest patch level that has booted with them.
    A candidate reporting an older one cannot unlock /data (A04e: key_os_patchlevel(202504) >
    os_patchlevel(202503), init_user0_failed). Newest known = stock dossier and every snapshot."""
    if not image_spl:
        return None
    # a userdata wipe resets the binding: only boots after the latest wipe count
    last_wipe = ""
    for sp in JOBS.glob("*/state.json"):
        stj = jload(sp)
        if stj.get("device") == device:
            for h in stj.get("history", []):
                if "wiped userdata" in h.get("note", "") or h.get("step") == "wipe":
                    last_wipe = max(last_wipe, h.get("at", ""))
    seen = []
    dz = jload(device_dir(device) / "dossier.json", default={})
    if not last_wipe and (dz.get("props") or {}).get("ro.build.version.security_patch"):
        seen.append(("stock firmware", dz["props"]["ro.build.version.security_patch"]))
    for p in sorted((device_dir(device) / "snapshots").glob("*.json")):
        snap = jload(p)
        v = (snap.get("facts") or {}).get("system_spl")
        if v and snap.get("taken", "") > last_wipe:
            seen.append((f"snapshot {p.stem}", v))
    if not seen:
        return {"image": image_spl, "status": "unknown",
                "note": "no stock patch level known yet; build the dossier or take the baseline"}
    newest_src, newest = max(seen, key=lambda s: s[1])
    if image_spl[:7] >= newest[:7]:   # KeyMint compares YYYYMM for the OS patch level
        return {"image": image_spl, "newest_booted": newest, "status": "ok"}
    return {"image": image_spl, "newest_booted": newest, "from": newest_src, "status": "older",
            "consequence": "the keys on userdata were bound to a newer patch level: this image will "
                           "fail to unlock /data (KeyMint rollback check) unless userdata is wiped",
            "options": ["ask the human for a GSI build with security_patch >= " + newest,
                        "or record a wipe decision before deploy (data loss: say so to the human)"]}


def _merge_behaviour(dev: str, label: str, recheck: str) -> list[str]:
    """Behaviour facts (jank, missed frames, new denials or crashes, boot time) vary run to run.
    The baseline keeps the worse of the two stock runs for each, so a candidate is held to what
    stock actually does, and the stability check judges only the structural facts."""
    from .diff import FACT_RULES
    snaps = device_dir(dev) / "snapshots"
    A, B = jload(snaps / f"{label}.json"), jload(snaps / f"{recheck}.json")
    fa, fb = A["facts"], B["facts"]
    noisy = []
    for fact, (kind, _) in FACT_RULES.items():
        k = kind[0] if isinstance(kind, tuple) else kind
        x, y = fa.get(fact), fb.get(fact)
        if k == "numeric_high" and x is not None and y is not None:
            fa[fact] = fb[fact] = max(x, y)
        elif k == "set_new" and x is not None and y is not None:
            fa[fact] = fb[fact] = sorted(set(x) | set(y))
        elif k == "counts_new" and x is not None and y is not None:
            fa[fact] = fb[fact] = {t: max(x.get(t, 0), y.get(t, 0)) for t in set(x) | set(y)}
        elif k in ("nonzero", "bool_bad") or fact in ("camera_opened_ids", "wifi_bands_seen"):
            if x != y:   # environment-dependent: keep the better stock result as the bar
                better = y if (k == "bool_bad" and x) or (k != "bool_bad" and not x) else x
                if fact in ("camera_opened_ids", "wifi_bands_seen") and x and y:
                    better = sorted(set(x) | set(y))
                fa[fact] = fb[fact] = better
        else:
            continue
        if x != y:
            noisy.append(fact)
    jdump(A, snaps / f"{label}.json")
    jdump(B, snaps / f"{recheck}.json")
    return noisy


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
    noisy = _merge_behaviour(dev, label, f"{label}-recheck")
    d = run_diff(dev, label, f"{label}-recheck")
    if d["verdict"] != "PASS":
        return {"baseline": None, "stable": False, "regressions": d["regressions"],
                "diff": _rel(d["written"]),
                "next": "the fact extractor is unstable on stock; fix the parser (dev mode)"}
    _set(job, baseline=label)
    _step(job, "dossier" if not (device_dir(dev) / "dossier.json").exists() else "package",
          f"baseline {label} captured and stable")
    return {"baseline": label, "stable": True, "unknown_facts": a["unknown_facts"],
            "varied_between_stock_runs": noisy, "snapshot": _rel(a["snapshot"]),
            "next": "optionally run the guided tests on stock (guided_next) so candidate failures "
                    "are compared with what stock did; then build the package"}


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

def _sha256(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _base(st: dict) -> str:
    """The stock reference: the stock snapshot when there is one, otherwise the static stock
    facts from the dossier (no-baseline mode, nobaseline.py)."""
    if st.get("baseline"):
        return st["baseline"]
    from .nobaseline import ensure_static
    return ensure_static(st["device"])


def evaluate(job: str) -> dict:
    from .diff import run_diff
    from .snapshot import capture
    st = _st(job)
    dev = st["device"]
    base = _base(st)
    n = 1 + max([int(m.group(1)) for p in (device_dir(dev) / "snapshots").glob("cand-*.json")
                 if (m := re.match(r"cand-(\d+)\.json$", p.name))] or [0])
    label = f"cand-{n}"
    snap = capture(dev, label)
    d = run_diff(dev, base, label)
    builds = dict(_st(job).get("builds") or {})
    img = st.get("prepared_image")
    builds[label] = {"prepared_image": _rel(img) if img else None,
                     "sha256": _sha256(Path(img)) if img and Path(img).is_file() else None,
                     "fingerprint": (snap_facts := jload(Path(snap["snapshot"])).get("facts", {}))
                     .get("identity", {}).get("ro.system.build.fingerprint")
                     or snap_facts.get("identity", {}).get("ro.build.fingerprint"),
                     "at": now()}
    _set(job, candidate=label, builds=builds)
    if not st.get("baseline"):
        from .nobaseline import summarise
        s = summarise(d, jload(Path(snap["snapshot"]))["facts"])
        jdump(s, device_dir(dev) / "diffs" / f"{base}--{label}.suspects.json")
        _step(job, "triage", f"no-baseline evaluate on {label}: {s['suspects']} suspects")
        return {"candidate": label, "verdict": "NO-BASELINE", "suspects": s["suspects"],
                "suspect_list": [f"{f['fact']}: {f.get('item', '')} ({f['why']})"
                                 for f in s["findings"][:MAX_REGRESSIONS_SHOWN]],
                "truncated": max(0, s["suspects"] - MAX_REGRESSIONS_SHOWN),
                "unknown_facts": s["unknown_facts"],
                "suspects_file": _rel(device_dir(dev) / "diffs" / f"{base}--{label}.suspects.json"),
                "coverage": coverage_status(job, label),
                "caveat": s["caveat"],
                "next": "investigate suspects (they are leads, not regressions); guided_next for "
                        "what only a person can check"}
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
            "coverage": coverage_status(job, label),
            "next": "record_outcome for each open change decision, then investigate"
            if pending_change else ("finish" if d["verdict"] == "PASS" else "investigate")}


# ---- guided tests (human-in-the-loop, one at a time) -----------------------------------

def _labels(job: str, label: str | None) -> tuple[str, str, str]:
    st = _st(job)
    base = _base(st)
    return st["device"], base, label or st.get("candidate") or base


def _facts(dev: str, label: str) -> dict:
    p = device_dir(dev) / "snapshots" / f"{label}.json"
    return (jload(p).get("facts") or {}) if p.exists() else {}


def _plan_facts(dev: str, base: str, lab: str | None) -> dict:
    """Facts that say which hardware exists, for the guided plan. With a stock snapshot: stock.
    Without one: what the firmware declares plus what the candidate shows (best effort)."""
    from .nobaseline import STATIC
    stock = _facts(dev, base)
    if base != STATIC:
        return stock
    cand = _facts(dev, lab) if lab and lab != base else {}
    return {**cand, **{k: v for k, v in stock.items() if v}}


def coverage_ctx(job: str, label: str | None = None) -> dict:
    """Everything coverage.status needs for one candidate, from files on disk."""
    from . import guided
    st = _st(job)
    dev = st["device"]
    base = _base(st)
    lab = label or st.get("candidate") or base
    stock, cand = _facts(dev, base), _facts(dev, lab)
    d = jload(device_dir(dev) / "diffs" / f"{base}--{lab}.json", default={}) if lab != base else {}
    return {"findings": d.get("findings", []), "stock": stock, "cand": cand,
            "plan": {t["id"] for t in guided.plan(_plan_facts(dev, base, lab))},
            "gstock": guided.results(dev, base), "gcand": guided.results(dev, lab),
            "pre": st.get("preflight") or {}}


def coverage_status(job: str, label: str | None = None) -> dict:
    from . import coverage
    s = coverage.summary(coverage.status(coverage_ctx(job, label)))
    if not _st(job).get("baseline"):
        s["guarantee"] = "not available"
        s["baseline"] = ("static (dossier): 'regressed' means differs from what the stock firmware "
                         "declares, a suspect, not proven. Capture the stock baseline for a verdict.")
    return s


def guided_next(job: str, label: str | None = None) -> dict:
    """The next guided session for the current candidate (or stock, before any candidate).
    On a candidate, only tests that can still prove an unproven requirement are asked."""
    from . import coverage, guided
    dev, base, lab = _labels(job, label)
    stock = _plan_facts(dev, base, lab)
    if lab == base:
        r = guided.next_test(dev, lab, stock, None, None)
    else:
        needed = coverage.needed_guided(coverage.status(coverage_ctx(job, lab)))
        r = guided.next_test(dev, lab, stock, _facts(dev, lab), base, needed)
        if r["next"] is None:
            r["coverage"] = coverage_status(job, lab)
    r["label"] = lab
    return r


def guided_record(job: str, results: dict, label: str | None = None) -> dict:
    """results: {test_id: result} or {test_id: {"result": .., "note": ..}} for a whole session."""
    from . import guided
    dev, base, lab = _labels(job, label)
    for tid, v in results.items():
        v = v if isinstance(v, dict) else {"result": v}
        guided.record(dev, lab, tid, v["result"], v.get("note", ""))
    return guided_next(job, lab)


def soak_start(job: str) -> dict:
    """PWR-01: reset battery stats; the human unplugs and leaves the screen off for an hour."""
    dev = _st(job)["device"]
    from .device import shell
    serial = lab_device(dev)["serial"]
    shell(serial, "dumpsys batterystats --reset")
    jdump({"started": now()}, WORK / "soak" / dev / "started.json")
    return {"started": True, "human": "unplug USB, screen off, leave it at least 1 hour, plug back in, "
                                      "then soak_finish"}


def soak_finish(job: str, label: str | None = None) -> dict:
    from . import guided
    from .device import shell
    dev, base, lab = _labels(job, label)
    serial = lab_device(dev)["serial"]
    _, text = shell(serial, "dumpsys batterystats", timeout=180)
    (WORK / "soak" / dev).mkdir(parents=True, exist_ok=True)
    raw = WORK / "soak" / dev / f"{lab}-batterystats.txt"
    raw.write_text(text)
    m = guided.parse_batterystats(text)
    if not m["screen_off_s"] or m["screen_off_s"] < 1800:
        return {"soak": m, "result": None, "note": "less than 30 min screen off on battery; repeat"}
    stock = guided.results(dev, base).get("PWR-01", {}).get("evidence", "")
    ok = m["awake_share"] is not None and m["awake_share"] < 0.10
    note = f"awake {m['awake_share']:.1%} of {m['screen_off_s'] / 3600:.1f} h screen off, " \
           f"{m['discharge_screen_off_mah']} mAh"
    guided.record(dev, lab, "PWR-01", "pass" if ok else "fail", note, _rel(raw))  # noqa
    return {"soak": m, "result": "pass" if ok else "fail", "stock_evidence": stock or None}


# ---- investigate --------------------------------------------------------------------

FACT_RAW = {"camera_ids": "camera", "camera_count": "camera", "sensor_types": "sensors",
            "display_modes": "display", "hdr_types": "display", "audio_devices": "audio_policy",
            "voice_reg": "telephony", "data_reg": "telephony", "ims_registered": "ims",
            "fingerprint_service": "fingerprint", "fingerprint_sensor_types": "fingerprint",
            "vibrator_service": "vibrator", "wifi_enabled": "wifi", "bluetooth_enabled": "bluetooth",
            "nfc_service": "nfc", "battery_present": "battery", "features": "features",
            "hals": "services", "services": "services",
            "display_size": "wm", "display_density": "wm", "inset_frames": "window",
            "client_composition": "surfaceflinger", "gles_renderer": "surfaceflinger",
            "crashing_processes": "crash_log", "avc_denials": "avc", "boot_ms": "boot_events",
            "dropbox_crashes": "dropbox", "validated_transports": "connectivity",
            "tetherable": "tethering", "emergency_numbers": "emergency",
            "location_providers": "location", "gnss_hardware": "location", "input_devices": "input",
            "volumes": "storage", "suspend_success": "suspend", "wifi_mac_hash": "macs",
            "bt_mac_hash": "macs", "bt_profiles": "bt_profiles", "init_services": "getprop",
            "crypto_state": "getprop", "crypto_type": "getprop", "metadata_encryption": "getprop",
            "sim_states": "getprop", "resource_values": "resources",
            **{k: "probes" for k in ("ui_janky_pct_settings", "ui_janky_pct_shade", "ui_p90_ms_settings",
                                     "ui_p90_ms_shade", "sf_gpu_missed_delta", "sf_hwc_missed_delta",
                                     "client_composition_active", "wifi_scan_count", "wifi_bands_seen",
                                     "wifi_enable_ok", "bt_enable_ok", "nfc_enable_ok",
                                     "camera_opened_ids", "hw_encoder_ok", "vibrator_cmd_ok")}}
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
    dev, cand = st["device"], st.get("candidate")
    base = st.get("baseline")
    if not cand:
        raise RLError("no candidate yet: evaluate first", kind="input", repair="run evaluate")
    raw_key = FACT_RAW.get(fact, fact)
    bundle: dict = {"fact": fact, "raw_key": raw_key}

    def raw_dir(label):
        return Path(jload(device_dir(dev) / "snapshots" / f"{label}.json")["raw_dir"])

    b = (raw_dir(cand) / f"{raw_key}.txt")
    a = (raw_dir(base) / f"{raw_key}.txt") if base else None
    if not base and b.exists():
        lines = b.read_text(errors="replace").splitlines()
        bundle["candidate_raw"] = lines[:max_lines // 2]
        bundle["candidate_raw_truncated"] = max(0, len(lines) - max_lines // 2)
        bundle["baseline_note"] = "no stock snapshot: candidate output only"
    elif a and a.exists() and b.exists():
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
    st = _st(job)
    cov = None
    if not st.get("baseline") and st.get("candidate"):
        cov = coverage_status(job)
        _step(job, "done", "finished without a stock baseline (no verdict)")
        return {"report": _rel(r["report"]), "rule_candidates": cands, "coverage": cov,
                "verdict": "NO-BASELINE",
                "next": "capture the stock baseline and evaluate again for a verdict"}
    if st.get("baseline") and st.get("candidate"):
        cov = coverage_status(job)
        gave_up = {d.get("feature") for d in decs if d["action"] == "give-up"}
        blocking = [x["requirement"] for x in cov["regressed"]] + \
                   [x["requirement"] for x in cov["unproven"] if x["level"].startswith("MUST")]
        blocking = [r for r in blocking if r not in gave_up]
        if blocking:
            raise RLError(f"coverage guarantee not met: {blocking}. Prove them (guided_next), fix "
                          "them, or record a give-up decision with feature=<requirement id>", 4)
    _step(job, "done", "finished")
    return {"report": _rel(r["report"]), "rule_candidates": cands, "coverage": cov,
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
