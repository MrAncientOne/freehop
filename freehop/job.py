"""Job state, decision records and human steps. All tracked in jobs/<job>/ so any session
(or, later, the deterministic orchestrator) can resume."""
from __future__ import annotations

import re

from .common import EXIT_HUMAN, JOBS, RLError, device_dir, jdump, jload, now

STEPS = ["setup", "baseline", "dossier", "image", "package", "inject", "flash", "boot",
         "snapshot", "diff", "triage", "report", "done"]
ACTIONS = {"flash", "wipe", "download-flash", "package-change", "rule", "give-up", "restore-stock", "code-change",
           "parser-change", "other"}
RESULTS = {"pass", "fail", "partial", "abandoned"}


def _check_name(job: str) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", job or ""):
        raise RLError(f"bad job name {job!r} (lowercase letters, digits, . _ -)")


def job_dir(job: str):
    _check_name(job)
    return JOBS / job


def new(job: str, device: str, image: str | None, note: str) -> dict:
    d = job_dir(job)
    if (d / "state.json").exists():
        raise RLError(f"job {job} already exists")
    device_dir(device)  # validates id
    state = {"job": job, "device": device, "image": image, "step": "setup", "created": now(),
             "attempts": {}, "history": [{"at": now(), "step": "setup", "note": note}]}
    jdump(state, d / "state.json")
    return state


def load(job: str) -> dict:
    return jload(job_dir(job) / "state.json")


def save(state: dict) -> None:
    jdump(state, job_dir(state["job"]) / "state.json")


def set_step(job: str, step: str, note: str) -> dict:
    if step not in STEPS:
        raise RLError(f"unknown step {step!r}; one of {STEPS}")
    st = load(job)
    st["step"] = step
    st["history"].append({"at": now(), "step": step, "note": note})
    save(st)
    return st


def set_field(job: str, key: str, value: str) -> dict:
    if key not in {"image", "baseline", "candidate", "notes"}:
        raise RLError("settable fields: image, baseline, candidate, notes")
    st = load(job)
    st[key] = value
    save(st)
    return st


def list_jobs() -> list[dict]:
    out = []
    for p in sorted(JOBS.glob("*/state.json")):
        s = jload(p)
        out.append({"job": s["job"], "device": s["device"], "step": s["step"],
                    "human_pending": (p.parent / "HUMAN.md").exists()})
    return out


# ---- decisions ------------------------------------------------------------------

SCOPES = {"generic", "family", "device"}
DEVICE_JUSTIFICATION_MIN = 60


def check_scope(scope: str | None, why_not_general: str | None) -> None:
    """Fixes generalise first (AGENTS.md, Generalise first). Device scope is the last resort."""
    if scope not in SCOPES:
        raise RLError(f"scope must be one of {sorted(SCOPES)} (generic first; device is last resort)")
    if scope == "device" and len((why_not_general or "").strip()) < DEVICE_JUSTIFICATION_MIN:
        raise RLError("a device-scope fix needs why_not_general: which generic mechanism and which "
                      "family rule were tried or ruled out, with evidence, and why neither can work")


def decide(job: str, *, question: str, options: list[str], choice: str, reason: str,
           action: str, inputs: list[str], feature: str | None,
           scope: str | None = None, why_not_general: str | None = None) -> dict:
    if action not in ACTIONS:
        raise RLError(f"action must be one of {sorted(ACTIONS)}")
    if not inputs:
        raise RLError("a decision needs at least one --input (artifact path or URL it rests on)")
    if choice not in options:
        raise RLError("--choice must be one of the --option values")
    if len(reason.strip()) < 15:
        raise RLError("--reason is too short to be useful to the next reader")
    if action in {"package-change", "rule"}:
        check_scope(scope, why_not_general)
    st = load(job)
    if feature:
        n = st["attempts"].get(feature, 0)
        if action in {"package-change", "code-change", "flash"} and n >= 3:
            raise RLError(f"retry budget exhausted for feature {feature!r} (3 attempts). "
                          "Record a 'give-up' decision or ask the human.", EXIT_HUMAN)
    ddir = job_dir(job) / "decisions"
    num = len(list(ddir.glob("*.json"))) + 1 if ddir.exists() else 1
    rec = {"id": f"{num:03d}", "job": job, "at": now(), "step": st["step"], "question": question,
           "options": options, "choice": choice, "reason": reason, "action": action,
           "inputs": inputs, "feature": feature, "scope": scope,
           "why_not_general": why_not_general, "outcome": None, "consumed": False}
    jdump(rec, ddir / f"{num:03d}.json")
    if feature and action in {"package-change", "code-change"}:
        st["attempts"][feature] = st["attempts"].get(feature, 0) + 1
        save(st)
    return rec


def outcome(job: str, dec_id: str, result: str, evidence: list[str], note: str) -> dict:
    if result not in RESULTS:
        raise RLError(f"result must be one of {sorted(RESULTS)}")
    if not evidence:
        raise RLError("an outcome needs --evidence (snapshot, diff or log path)")
    p = job_dir(job) / "decisions" / f"{dec_id}.json"
    rec = jload(p)
    rec["outcome"] = {"result": result, "evidence": evidence, "note": note, "at": now()}
    jdump(rec, p)
    return rec


def consume(job: str, dec_id: str, action: str) -> dict:
    """Mark a flash/wipe decision as used. Each such decision authorises exactly one action."""
    p = job_dir(job) / "decisions" / f"{dec_id}.json"
    rec = jload(p)
    if rec["action"] != action:
        raise RLError(f"decision {dec_id} is a '{rec['action']}' decision, not '{action}'", 2)
    if rec.get("consumed"):
        raise RLError(f"decision {dec_id} was already used; record a new one", 2)
    rec["consumed"] = True
    jdump(rec, p)
    return rec


def decisions(job: str) -> list[dict]:
    d = job_dir(job) / "decisions"
    return [jload(p) for p in sorted(d.glob("*.json"))] if d.exists() else []


# ---- human steps ----------------------------------------------------------------

def human(job: str, what: str) -> None:
    p = job_dir(job) / "HUMAN.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# Human step needed ({now()})\n\n{what.strip()}\n\n"
                 f"When done, run: ./rl human-done {job} \"<what you did>\"\n")
    raise RLError(f"human step written to {p}. Stop and show it to the human.", EXIT_HUMAN)


def human_done(job: str, note: str) -> dict:
    p = job_dir(job) / "HUMAN.md"
    if not p.exists():
        raise RLError("no pending human step")
    st = load(job)
    st["history"].append({"at": now(), "step": st["step"],
                          "note": f"human step done: {note}", "request": p.read_text()})
    save(st)
    p.unlink()
    return st
