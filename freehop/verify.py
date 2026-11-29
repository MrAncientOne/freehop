"""Human verification of a coverage change on real hardware, and the pull request that follows.

Order (docs/coverage.md):
  1. the AI proposes (requirement + check + fixture + test), commits on a branch
  2. a PERSON runs `./rl coverage verify <id> --job <job> --broken <label> --fixed <label>` at a
     terminal. The tool checks the evidence from real-hardware runs of real builds:
       - stock: the requirement's checks pass (it worked on stock)
       - broken build: the requirement is regressed (the new check catches it)
       - fixed build: the requirement is proven (the fix works) -- or --no-fix, for a detector
         added before any fix exists
     then the person attests interactively on /dev/tty. An agent's shell has no terminal, and
     the guard refuses the command for agents anyway.
  3. only then may the AI run `./rl coverage pr <id>`: it refuses unless the verification exists
     and nothing it covers changed since (requirement, fixtures, freehop/, tests/ at HEAD).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess

from .common import ROOT, RLError, jdump, jload, now, real_tool, run

VERIFIED = ROOT / "coverage" / "verified"


def _git(*args: str) -> str:
    cp = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if cp.returncode != 0:
        raise RLError(f"git {' '.join(args)} failed: {cp.stderr.strip()[:300]}")
    return cp.stdout.strip()


def content_hash(rid: str) -> str:
    """What the verification vouches for: the requirement file, its fixtures, and the committed
    tool and test code. Any change after verification needs a new verification."""
    from . import coverage
    p = coverage.COV / "requirements" / f"{rid}.json"
    if not p.exists():
        raise RLError(f"no requirement {rid}")
    doc = json.loads(p.read_text())
    doc.pop("status", None)
    dirty = _git("status", "--porcelain", "--", "freehop", "tests", "coverage/requirements",
                 "coverage/sources.json")
    if dirty:
        raise RLError("commit the change first: verification covers committed code only\n" + dirty[:500])
    h = hashlib.sha256(json.dumps(doc, sort_keys=True).encode())
    for fx in sorted((doc.get("found") or {}).get("fixtures", [])):
        h.update(fx.encode() + (ROOT / fx).read_bytes())
    h.update(_git("rev-parse", "HEAD:freehop").encode())
    h.update(_git("rev-parse", "HEAD:tests").encode())
    return h.hexdigest()


def _req_status(job: str, label: str, rid: str) -> dict:
    from . import coverage, stages
    st = coverage.status(stages.coverage_ctx(job, label), {rid: coverage.REQS[rid]})
    return st[rid]


def evidence(rid: str, job: str, broken: str, fixed: str | None) -> dict:
    """Tool-checked evidence from real runs. Raises if it doesn't show catch + fix."""
    from . import coverage
    from .stages import _st
    if rid not in coverage.REQS:
        raise RLError(f"no requirement {rid}")
    st = _st(job)
    dev, base = st["device"], st.get("baseline")
    builds = st.get("builds") or {}
    from .common import device_dir
    snaps = device_dir(dev) / "snapshots"
    out = {"job": job, "baseline": base, "builds": {}}
    for role, label in (("broken", broken), ("fixed", fixed)):
        if not label:
            continue
        snap = jload(snaps / f"{label}.json", default={})
        if not snap or snap.get("via") != "adb" or not snap.get("serial_hash"):
            raise RLError(f"{label}: no snapshot captured from a phone over adb")
        b = builds.get(label) or {}
        if not b.get("sha256") and not b.get("fingerprint"):
            raise RLError(f"{label}: no build recorded (image sha256 or fingerprint): run evaluate on it")
        s = _req_status(job, label, rid)
        out["builds"][role] = {"label": label, "taken": snap["taken"], "image_sha256": b.get("sha256"),
                               "fingerprint": b.get("fingerprint"), "status": s["status"],
                               "failed": s["failed"], "proven_by": s["proven_by"]}
    if out["builds"]["broken"]["status"] != "regressed":
        raise RLError(f"on the broken build ({broken}) {rid} is {out['builds']['broken']['status']}, "
                      "not regressed: the check doesn't catch the problem on real hardware")
    if fixed and out["builds"]["fixed"]["status"] != "proven":
        raise RLError(f"on the fixed build ({fixed}) {rid} is {out['builds']['fixed']['status']}, "
                      "not proven: the fix isn't shown to work")
    a, b = out["builds"]["broken"], out["builds"].get("fixed")
    if b and a["image_sha256"] and a["image_sha256"] == b["image_sha256"]:
        raise RLError("broken and fixed are the same build")
    dz = jload(device_dir(dev) / "dossier.json", default={})
    out["platform"] = {"soc": dz.get("platform"), "vendor_api_level": dz.get("vendor_api_level")}
    return out


def _tty_ask(prompt: str) -> str:
    """Read from the controlling terminal, never stdin: piped input can't attest."""
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(prompt)
            tty.flush()
            return tty.readline().strip()
    except OSError as e:
        raise RLError("verification needs a person at a terminal (no /dev/tty here)", 2) from e


def verify(rid: str, job: str, broken: str, fixed: str | None, no_fix: bool = False) -> dict:
    if os.environ.get("CLAUDECODE") or any(k.startswith("CODEX_") for k in os.environ):
        raise RLError("verification is a human step: an agent session can't run it", 2)
    if not fixed and not no_fix:
        raise RLError("give --fixed <label> (the build with the fix), or --no-fix for a detector only")
    from . import coverage
    from .governance import issue_approval
    doc = json.loads((coverage.COV / "requirements" / f"{rid}.json").read_text())
    approval = issue_approval(doc.get("issue"), [f"coverage/requirements/{rid}.json"])
    ev = evidence(rid, job, broken, fixed)
    h = content_hash(rid)
    lines = [f"Requirement {rid}: verify on real hardware", "",
             f"  broken build {ev['builds']['broken']['label']}: {ev['builds']['broken']['status']} "
             f"(failed: {', '.join(ev['builds']['broken']['failed'])})"]
    if fixed:
        lines.append(f"  fixed build  {fixed}: proven by {', '.join(ev['builds']['fixed']['proven_by'] or [])}")
    lines += ["", "Did YOU see the problem on the phone with the broken build"
              + (", and see it gone with the fixed build" if fixed else "") + "?",
              f"Type the requirement id ({rid}) to confirm: "]
    if _tty_ask("\n".join(lines)) != rid:
        raise RLError("not confirmed", 2)
    who = _tty_ask("Your name or GitHub handle (goes into the pull request): ")
    if len(who) < 2:
        raise RLError("a name is required", 2)
    note = _tty_ask("What you checked on the phone (one line): ")
    if len(note) < 10:
        raise RLError("describe what you checked", 2)
    rec = {"id": rid, "issue": approval["issue"], "approved_by": approval["approved_by"],
           "verified_by": who, "at": now(), "note": note, "content_hash": h,
           "commit": _git("rev-parse", "HEAD"), "no_fix": bool(no_fix), **ev}
    jdump(rec, VERIFIED / f"{rid}.json")
    _note_real(rid, ev)
    return {"verified": rid, "record": str((VERIFIED / f"{rid}.json").relative_to(ROOT)),
            "next": "commit the record; then the AI may run ./rl coverage pr " + rid}


def _note_real(rid: str, ev: dict) -> None:
    """A human hardware verification is real-hardware evidence for the requirement's checks."""
    from . import coverage
    p = coverage.COV / "real-evidence.json"
    data = json.loads(p.read_text()) if p.exists() else {}
    r = coverage.REQS.get(rid) or json.loads((coverage.COV / "requirements" / f"{rid}.json").read_text())
    plat = (ev.get("platform") or {}).get("soc") or "unknown"
    for c in {x for pset in r["proofs"] for x in pset}:
        e = data.setdefault(c, [])
        if not any(x.get("platform") == plat for x in e):
            e.append({"platform": plat, "source": f"hardware verification of {rid}", "date": now()[:10]})
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def pr(rid: str, base_branch: str = "main", dry_run: bool = False) -> dict:
    """Open the pull request, only for a verified, unchanged change."""
    from . import coverage
    rec = jload(VERIFIED / f"{rid}.json", default={})
    if not rec:
        raise RLError(f"{rid} is not verified: a person runs `./rl coverage verify {rid} ...` on real "
                      "hardware first", 2)
    # the record itself must be committed; then compare the content it vouches for
    if _git("status", "--porcelain", "--", f"coverage/verified/{rid}.json"):
        raise RLError("commit coverage/verified/%s.json first" % rid)
    if content_hash(rid) != rec["content_hash"]:
        raise RLError("the requirement, fixtures or code changed after verification: a person must "
                      "verify again", 2)
    from .governance import issue_approval
    doc0 = json.loads((coverage.COV / "requirements" / f"{rid}.json").read_text())
    if doc0.get("issue") != rec.get("issue"):
        raise RLError("the verification names a different issue than the requirement", 2)
    issue_approval(doc0.get("issue"), [f"coverage/requirements/{rid}.json"])
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch in (base_branch, "HEAD"):
        raise RLError(f"work on a branch (e.g. coverage/{rid}), not {branch}")
    doc = coverage.REQS.get(rid) or json.loads((coverage.COV / "requirements" / f"{rid}.json").read_text())
    body = coverage.pr_body(doc, coverage.SOURCES) + _verification_md(rec) + READINESS
    title = f"coverage: {rid} (#{rec['issue']})"
    if dry_run:
        return {"title": title, "branch": branch, "body": body}
    gh = real_tool("gh")
    if not gh:
        raise RLError("gh (GitHub CLI) not found")
    from .common import WORK
    bf = WORK / "proposals" / f"{rid}.pr.md"
    bf.parent.mkdir(parents=True, exist_ok=True)
    bf.write_text(body)
    cp = run(["git", "-C", str(ROOT), "push", "-u", "origin", branch], timeout=300)
    if cp.returncode != 0:
        raise RLError(f"git push failed: {(cp.stderr or '')[-500:]}")
    cp = run([gh, "pr", "create", "--base", base_branch, "--head", branch, "--title", title,
              "--body-file", str(bf)], timeout=300)
    if cp.returncode != 0:
        raise RLError(f"gh pr create failed: {(cp.stderr or '')[-500:]}")
    return {"pr": (cp.stdout or "").strip().splitlines()[-1:] or None, "branch": branch}


READINESS = """
## Author readiness

<!-- The human owner fills this in on GitHub. AI agents leave it unchecked. -->

Human owner: @

- [ ] I reviewed the final diff, understand the change and its edge cases, and take responsibility for all of it, including AI-assisted work.
- [ ] I checked the evidence above and recorded the gaps.
- [ ] I declare this PR ready for maintainer review.
"""


def _verification_md(rec: dict) -> str:
    lines = ["", "## Verified on real hardware", "",
             f"- issue #{rec.get('issue')} approved by @{rec.get('approved_by')}",
             f"- by **{rec['verified_by']}** on {rec['at']} (commit `{rec['commit'][:12]}`)",
             f"- what they checked: {rec['note']}",
             f"- platform: `{json.dumps(rec.get('platform'))}`"]
    for role, b in rec["builds"].items():
        lines.append(f"- {role} build `{b['label']}`: {b['status']}"
                     f" (image sha256 `{(b.get('image_sha256') or '-')[:16]}`, fingerprint `{b.get('fingerprint') or '-'}`)")
    if rec.get("no_fix"):
        lines.append("- detector only: no fix yet")
    return "\n".join(lines) + "\n"
