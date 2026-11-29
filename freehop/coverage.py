"""The coverage map: what must work, where each requirement comes from, and what proves it.

One file per requirement in coverage/requirements/<id>.json, so a new finding is one
self-contained pull request (docs/coverage.md):

  requirement   what must work, in a sentence
  level         MUST | SHOULD | INFO
  sources       keys of coverage/sources.json (URL or in-repo evidence)
  proofs        alternative sets of checks; the requirement is PROVEN when every applicable
                check in one set passed. Cheap automatic sets come first, so guided tests are
                asked only when no automatic set could prove it (compression without losing
                coverage: the map is unchanged, fewer tests run)
  indicators    checks that inform triage but don't prove anything
  on_fail       what a failure means and where to look: the AI's first lead
  status        accepted | proposed
  found         for requirements added from a real regression: date, platform facts (never a
                model or serial), symptom, fixture paths

A check is a diff fact (diff.FACT_RULES), a guided test (guided.TESTS), a log signature
(sig:<name>), a preflight check (preflight:<name>) or `identity`.
"""
from __future__ import annotations

import json
import re

from .common import ROOT, RLError, now

COV = ROOT / "coverage"
PRE_CHECKS = {"preflight:spl"}
LEVELS = {"MUST", "SHOULD", "INFO", "MUST/SHOULD"}


def _load():
    reqs = {}
    for p in sorted((COV / "requirements").glob("*.json")):
        d = json.loads(p.read_text())
        reqs[d["id"]] = d
    return reqs, json.loads((COV / "sources.json").read_text())


REQS, SOURCES = _load()
# flat view: id -> (text, level, sources, every check named)
REQUIREMENTS = {k: (v["requirement"], v["level"], v["sources"],
                    sorted({c for p in v["proofs"] for c in p} | set(v["indicators"])))
                for k, v in REQS.items()}


def known_checks() -> set[str]:
    from . import guided, logs
    from .diff import FACT_RULES
    return set(FACT_RULES) | set(guided.BY_ID) | {f"sig:{n}" for n, _ in logs.SIGNATURES} | \
        PRE_CHECKS | {"identity"}


def validate(req: dict, sources: dict | None = None, known: set[str] | None = None) -> None:
    sources = SOURCES if sources is None else sources
    known = known_checks() if known is None else known
    rid = req.get("id", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,48}", rid):
        raise RLError("id: lowercase words joined by '-'")
    for k in ("requirement", "level", "sources", "proofs", "indicators", "on_fail", "status"):
        if k not in req:
            raise RLError(f"{rid}: missing {k}")
    if req["level"] not in LEVELS:
        raise RLError(f"{rid}: level must be one of {sorted(LEVELS)}")
    if req["status"] not in ("accepted", "proposed"):
        raise RLError(f"{rid}: status accepted | proposed")
    if not req["sources"] or any(s not in sources for s in req["sources"]):
        raise RLError(f"{rid}: every source must be a key of coverage/sources.json")
    if not req["proofs"] or any(not p for p in req["proofs"]):
        raise RLError(f"{rid}: at least one non-empty proof set")
    for c in [c for p in req["proofs"] for c in p] + req["indicators"]:
        if c not in known:
            raise RLError(f"{rid}: check {c!r} does not exist (add the detector or guided test first)")
    for p in req["proofs"]:
        if any(c.startswith("sig:") for c in p):
            raise RLError(f"{rid}: a log signature can only be an indicator (its absence proves nothing)")
    if len(req["on_fail"].strip()) < 15:
        raise RLError(f"{rid}: on_fail must tell the next reader where to look")
    f = req.get("found")
    if f:
        for k in ("date", "platform", "fixtures", "symptom"):
            if not f.get(k):
                raise RLError(f"{rid}: found.{k} is required for a requirement added from a regression")
        if re.search(r"\bSM-[A-Z]\d{3}|\b(model|serial|device_name|fingerprint)\b",
                     json.dumps(f.get("platform")), re.I):
            raise RLError(f"{rid}: found.platform holds shared facts (SoC, HAL, vendor API), not a model")
        for fx in f["fixtures"]:
            if not (ROOT / fx).is_file():
                raise RLError(f"{rid}: fixture {fx} does not exist")
        if not isinstance(req.get("issue"), int):
            raise RLError(f"{rid}: a requirement added from a regression names its approved issue")


# ---- evaluation: requirement status from one run's results -----------------------------------

def check_status(check: str, ctx: dict) -> str:
    """pass | fail | na | unknown for one check in this run.

    ctx: findings (diff findings), stock / cand (facts), plan (applicable guided ids),
    gstock / gcand (guided results), pre (preflight results by name)."""
    from .diff import FACT_RULES
    if check == "identity":
        return "pass" if ctx["cand"].get("identity") else "unknown"
    if check.startswith("preflight:"):
        r = (ctx.get("pre") or {}).get(check.split(":", 1)[1])
        if not r or r.get("status") == "unknown":
            return "unknown"
        return "pass" if r["status"] == "ok" else "fail"
    if check.startswith("sig:"):
        return "unknown"
    if check in FACT_RULES:
        b, c = ctx["stock"].get(check), ctx["cand"].get(check)
        if b is None:
            return "unknown"
        if c is None:
            return "unknown"
        bad = [f for f in ctx["findings"] if f["fact"] == check and f["severity"] == "regression"]
        return "fail" if bad else "pass"
    if check not in ctx["plan"]:
        return "na"                                   # stock lacks the hardware
    sr = (ctx["gstock"].get(check) or {}).get("result")
    if sr in ("fail", "na", "skip"):
        return "na"                                   # didn't work on stock either
    cr = (ctx["gcand"].get(check) or {}).get("result")
    return {"pass": "pass", "fail": "fail", "na": "na"}.get(cr, "unknown")


def _cost(checks: list[str]) -> tuple:
    from . import guided
    g = [c for c in checks if c in guided.BY_ID]
    return (len({guided.BY_ID[c].get("session", c) for c in g}), len(g), len(checks))


def status(ctx: dict, reqs: dict | None = None) -> dict:
    """Per requirement: proven | regressed | unproven | na, with the cheapest open proof."""
    reqs = REQS if reqs is None else reqs
    out = {}
    for rid, r in reqs.items():
        sets = [[(c, check_status(c, ctx)) for c in p] for p in r["proofs"]]
        allc = [x for s in sets for x in s] + [(c, check_status(c, ctx)) for c in r["indicators"]]
        failed = sorted({c for c, st in allc if st == "fail"})
        proven = [s for s in sets if all(st in ("pass", "na") for _, st in s)
                  and any(st == "pass" for _, st in s)]
        from . import guided
        flat = [x for s in sets for x in s]
        g_states = [stt for c, stt in flat if c in guided.BY_ID]
        if failed:
            st = "regressed"
        elif proven:
            st = "proven"
        elif all(stt in ("na", "unknown") for _, stt in flat) and g_states and \
                all(stt == "na" for stt in g_states):
            st = "na"     # the human-checkable path says stock lacks it or it failed on stock too
        else:
            st = "unproven"
        # what could still prove it: sets whose only open checks are guided tests (a human can
        # do those; an unknown fact needs a re-run or a parser fix instead)
        open_sets, stuck = [], set()
        for s in sets:
            if any(stt == "fail" for _, stt in s):
                continue
            unk = [c for c, stt in s if stt == "unknown"]
            if unk and all(c in guided.BY_ID for c in unk):
                open_sets.append(unk)
            stuck |= {c for c in unk if c not in guided.BY_ID}
        out[rid] = {"status": st, "level": r["level"], "failed": failed,
                    "proven_by": [c for c, _ in proven[0]] if proven else None,
                    "needs": min(open_sets, key=_cost) if st == "unproven" and open_sets else None,
                    "unknown_facts": sorted(stuck) if st == "unproven" and not open_sets else None,
                    "on_fail": r["on_fail"] if st == "regressed" else None}
    return out


def summary(st: dict) -> dict:
    """What the AI needs: the guarantee, regressions with their lead, and what is unproven."""
    by: dict[str, list] = {}
    for rid, v in st.items():
        by.setdefault(v["status"], []).append(rid)
    must_open = [r for r in by.get("unproven", []) if st[r]["level"].startswith("MUST")]
    return {"guarantee": "met" if not must_open and not by.get("regressed") else "not met",
            "counts": {k: len(v) for k, v in sorted(by.items())},
            "regressed": [{"requirement": r, "failed": st[r]["failed"], "lead": st[r]["on_fail"]}
                          for r in by.get("regressed", [])],
            "unproven": [{"requirement": r, "level": st[r]["level"], "needs": st[r]["needs"],
                          **({"unknown_facts": st[r]["unknown_facts"],
                              "fix": "re-run evaluate, or widen the parser with this output as a fixture"}
                             if st[r]["unknown_facts"] else {})}
                         for r in by.get("unproven", [])]}


def needed_guided(st: dict) -> set[str]:
    """Guided tests worth asking for: those in the cheapest open proof of an unproven requirement."""
    from . import guided
    return {c for v in st.values() if v["status"] == "unproven" and v["needs"]
            for c in v["needs"] if c in guided.BY_ID}


# ---- growing the map: proposals ---------------------------------------------------------------

_SCRUB = [
    (re.compile(r"\b\d{15}\b"), "<IMEI>"),
    (re.compile(r"\b89\d{17,18}\b"), "<ICCID>"),
    (re.compile(r"\b([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"), "<MAC>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<EMAIL>"),
    (re.compile(r"(?<![\w.:\[])\+\d[\d -]{8,14}\d(?![\w.])"), "<PHONE>"),
    (re.compile(r"(?<![\w.:\[\]])0?[6-9]\d{9}(?![\w.])"), "<PHONE>"),
    (re.compile(r"((?:ro\.(?:boot\.)?serialno|serial)\]?\s*[:=]\s*\[?)[\w-]+", re.I), r"\1<SERIAL>"),
    (re.compile(r"(\b(?:lat|lon|latitude|longitude)\s*[=:]\s*)-?\d+\.\d+", re.I), r"\1<GEO>"),
]


def scrub(text: str, extra: list[str] = ()) -> str:
    """Remove identifiers before a fixture leaves the machine: IMEI, ICCID, MAC, email, phone
    numbers, serials, coordinates, plus literal strings given (the lab serial)."""
    for s in extra:
        if s:
            text = text.replace(s, "<SERIAL>")
    for pat, rep in _SCRUB:
        text = pat.sub(rep, text)
    return text


def propose(req: dict, fixtures: dict[str, str], new_sources: dict[str, str] | None = None,
            serials: list[str] = (), issue: int | None = None) -> dict:
    """Write a proposed requirement + scrubbed fixtures + a pull-request body.

    req: the requirement document (status becomes 'proposed'; found.symptom/platform required).
    fixtures: {name.txt: raw text}; scrubbed into tests/fixtures/coverage/<id>/.
    new_sources: {key: url-or-path} added to coverage/sources.json.
    The checks must already exist: add the detector or guided test and its test in the same
    change (docs/coverage.md)."""
    rid = req.get("id", "")
    if rid in REQS:
        raise RLError(f"{rid} exists: extend its proofs or indicators in that file instead")
    from .governance import issue_approval
    approval = issue_approval(issue, [f"coverage/requirements/{rid}.json"])
    sources = {**SOURCES, **(new_sources or {})}
    fx_dir = ROOT / "tests" / "fixtures" / "coverage" / rid
    found = dict(req.get("found") or {})
    found.setdefault("date", now()[:10])
    for name in fixtures:
        if not re.fullmatch(r"[\w.-]+\.txt", name):
            raise RLError("fixture names: letters, digits, . _ - and .txt")
    found["fixtures"] = [str((fx_dir / n).relative_to(ROOT)) for n in fixtures]
    doc = {**req, "status": "proposed", "issue": approval["issue"], "found": found}
    fx_dir.mkdir(parents=True, exist_ok=True)
    for name, text in fixtures.items():
        (fx_dir / name).write_text(scrub(text, serials))
    try:
        validate(doc, sources)
    except RLError:
        for name in fixtures:
            (fx_dir / name).unlink(missing_ok=True)
        raise
    if new_sources:
        (COV / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False) + "\n")
    p = COV / "requirements" / f"{rid}.json"
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    from .common import WORK
    pr = WORK / "proposals" / f"{rid}.md"
    pr.parent.mkdir(parents=True, exist_ok=True)
    pr.write_text(pr_body(doc, sources))
    return {"requirement": str(p.relative_to(ROOT)), "fixtures": found["fixtures"], "pr_body": str(pr),
            "issue": approval,
            "next": "run the tests and commit requirement + detector + test + fixtures on a branch; a "
                    "person then verifies on real hardware (./rl coverage verify, human only); only "
                    "after that, ./rl coverage pr"}


def pr_body(doc: dict, sources: dict) -> str:
    f = doc.get("found") or {}
    lines = [f"# Coverage: {doc['id']}", "",
             *( [f"Closes #{doc['issue']}", ""] if doc.get("issue") else [] ),
             f"**Requirement ({doc['level']}):** {doc['requirement']}", "",
             f"**Symptom:** {f.get('symptom', '-')}", "",
             f"**Platform facts:** `{json.dumps(f.get('platform'))}`", "",
             "**Sources:**"] + [f"- {s}: {sources.get(s, '?')}" for s in doc["sources"]] + [
             "", "**Proofs** (all of any one set proves it):"] + [f"- {' + '.join(p)}" for p in doc["proofs"]] + [
             "", f"**Indicators:** {', '.join(doc['indicators']) or '-'}", "",
             f"**On failure:** {doc['on_fail']}", "",
             "**Fixtures (scrubbed):**"] + [f"- `{x}`" for x in f.get("fixtures", [])] + [
             "", "## Checklist",
             "- [ ] the new check fails on the fixture (before the fix) and passes on stock output",
             "- [ ] keyed on shared facts (SoC, HAL, vendor API), not a model (AGENTS.md, Generalise first)",
             "- [ ] fixtures scrubbed (no IMEI, serial, MAC, phone number, email, location)",
             "- [ ] `python3 -m unittest discover -s tests -t .` passes",
             "- [ ] `./rl coverage report` shows no requirement lost",
             "- [ ] a person verified it on real hardware with real builds (`./rl coverage verify`)"]
    return "\n".join(lines) + "\n"


def accept(rid: str) -> dict:
    """After the pull request is reviewed: requires the human verification record."""
    if not (COV / "verified" / f"{rid}.json").exists():
        raise RLError(f"{rid} has no human verification (coverage/verified/{rid}.json)", 2)
    p = COV / "requirements" / f"{rid}.json"
    d = json.loads(p.read_text())
    d["status"] = "accepted"
    validate(d)
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    return {"accepted": rid}


def real_evidence() -> dict:
    p = COV / "real-evidence.json"
    return {k: v for k, v in json.loads(p.read_text()).items() if not k.startswith("_")} if p.exists() else {}


def record_seen(job: str) -> dict:
    """After a run on a real phone: every fact the candidate and stock snapshots parsed (not
    unknown) is recorded as seen on this platform. Evidence of parsing, not of correctness."""
    from . import stages
    from .common import device_dir, jload
    st = stages._st(job)
    dev = st["device"]
    plat = jload(device_dir(dev) / "dossier.json", default={}).get("platform") or "unknown"
    seen = []
    for label in {st.get("baseline"), st.get("candidate")} - {None}:
        snap = jload(device_dir(dev) / "snapshots" / f"{label}.json", default={})
        if snap.get("via") != "adb":
            continue
        for k, v in (snap.get("facts") or {}).items():
            if v is not None and k in known_checks():
                seen.append(k)
    p = COV / "real-evidence.json"
    data = json.loads(p.read_text()) if p.exists() else {}
    added = []
    for k in sorted(set(seen)):
        entries = data.setdefault(k, [])
        if not any(e.get("platform") == plat for e in entries):
            entries.append({"platform": plat, "source": f"snapshots of job {job}", "date": now()[:10]})
            added.append(k)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"platform": plat, "added": added, "facts_seen": len(set(seen))}


def report() -> dict:
    """Compression view: human interactions the map needs at worst vs when automatic proofs pass."""
    from . import guided
    worst, best, auto_only = set(), set(), []
    for rid, r in REQS.items():
        g_sets = [[c for c in p if c in guided.BY_ID] for p in r["proofs"]]
        for s in g_sets:
            worst |= set(s)
        if any(not s for s in g_sets):
            auto_only.append(rid)
        else:
            best |= set(min(g_sets, key=len))
    sessions = lambda ids: len({guided.BY_ID[i].get("session", i) for i in ids})
    used = {c for r in REQS.values() for c in [x for p in r["proofs"] for x in p] + r["indicators"]}
    return {"requirements": len(REQS),
            "proposed": sorted(k for k, v in REQS.items() if v["status"] == "proposed"),
            "provable_without_a_human": len(auto_only),
            "guided_tests_worst_case": len(worst), "guided_sessions_worst_case": sessions(worst),
            "guided_sessions_if_automatic_proofs_pass": sessions(best),
            "guided_tests_if_automatic_proofs_pass": len(best),
            "unused_checks": sorted(c for c in known_checks() - used if not c.startswith("sig:")),
            "checks_never_seen_on_real_hardware": sorted(c for c in used - set(real_evidence())
                                                         if c not in guided.BY_ID and c != "identity"),
            "note": "fixture and fake-phone tests establish parsing, not real-device behaviour"}
