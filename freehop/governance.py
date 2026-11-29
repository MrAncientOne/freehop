"""Issue -> discussion -> approval -> implementation -> verified -> PR -> review (CONTRIBUTING.md).

The tools enforce the order; GitHub (branch protection + .github/workflows/ci.yml) enforces it
again on the server:
  - issues are drafted by the AI and FILED BY A PERSON (gh issue create is refused for agents)
  - approval is the `approved` label on an open issue, added by a maintainer listed in
    .github/CODEOWNERS (the label event's actor is checked, not just the label)
  - propose, verify and pr all re-check the approval
"""
from __future__ import annotations

import json
import re

from .common import ROOT, RLError, real_tool, run

APPROVED = "approved"
TRIAGE_LABELS = {"coverage": "a regression no check caught, or a coverage change",
                 "needs-triage": "new, not yet looked at by a maintainer",
                 "needs-info": "the reporter must add something before triage can continue",
                 "needs-repro": "a maintainer could not reproduce it yet",
                 "confirmed": "reproduced by a maintainer; discussion open",
                 APPROVED: "a maintainer approved the approach; implementation may start"}


def maintainers(path: str = "") -> set[str]:
    """GitHub logins that may approve, from .github/CODEOWNERS. With a path, only the owners of
    the last matching rule (CODEOWNERS semantics); without, everyone listed."""
    p = ROOT / ".github" / "CODEOWNERS"
    if not p.exists():
        return set()
    rules = []
    for line in p.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        pat, *owners = line.split()
        rules.append((pat, {o.lstrip("@").lower() for o in owners if o.startswith("@") and "/" not in o}))
    if not path:
        return set().union(*(o for _, o in rules)) if rules else set()
    found: set[str] = set()
    for pat, owners in rules:
        if _codeowners_match(pat, path):
            found = owners
    return found


def _codeowners_match(pat: str, path: str) -> bool:
    import fnmatch
    if pat == "*":
        return True
    anchored = pat.startswith("/")
    pat = pat.lstrip("/")
    if pat.endswith("/"):
        return path.startswith(pat) if anchored else (path.startswith(pat) or f"/{pat}" in f"/{path}")
    return fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(path, pat + "/*") or \
        (not anchored and fnmatch.fnmatch(path.rsplit("/", 1)[-1], pat))


def _gh_json(*args: str):
    gh = real_tool("gh")
    if not gh:
        raise RLError("gh (GitHub CLI) is needed to check the issue's approval; install and log in "
                      "(`gh auth login` is a human step)")
    cp = run([gh, *args], timeout=60)
    if cp.returncode != 0:
        raise RLError(f"gh {' '.join(args[:3])} failed: {(cp.stderr or '').strip()[:300]}")
    return json.loads(cp.stdout or "null")


def issue_approval(number: int, paths: list[str] = ()) -> dict:
    """The issue must be open, carry `approved`, and the label must have been added by a
    maintainer (CODEOWNERS for the changed paths, or any listed maintainer)."""
    if not isinstance(number, int) or number <= 0:
        raise RLError("an approved issue number is required (CONTRIBUTING.md: issue first)", 2)
    issue = _gh_json("issue", "view", str(number), "--json", "number,state,labels,url,title,author")
    labels = {l["name"] for l in issue.get("labels", [])}
    if issue.get("state", "").upper() != "OPEN":
        raise RLError(f"issue #{number} is {issue.get('state')}, not open", 2)
    if APPROVED not in labels:
        raise RLError(f"issue #{number} is not approved yet (labels: {sorted(labels) or 'none'}). "
                      "Discussion and a maintainer's `approved` label come before any branch.", 2)
    events = _gh_json("api", f"repos/{{owner}}/{{repo}}/issues/{number}/events", "--paginate")
    approvers = [e.get("actor", {}).get("login", "").lower() for e in events or []
                 if e.get("event") == "labeled" and (e.get("label") or {}).get("name") == APPROVED]
    allowed = set().union(*(maintainers(p) for p in paths)) if paths else maintainers()
    if not allowed:
        raise RLError(".github/CODEOWNERS lists no maintainers", 2)
    ok = [a for a in approvers if a in allowed]
    if not ok:
        raise RLError(f"issue #{number}: `approved` was not added by a maintainer "
                      f"(added by {approvers or 'nobody'}; maintainers: {sorted(allowed)})", 2)
    return {"issue": number, "url": issue.get("url"), "title": issue.get("title"), "approved_by": ok[-1]}


# ---- drafting an issue (the AI drafts; a person files it) ---------------------------------------

def draft_issue(job: str, title: str, symptom: str, stock_behaviour: str, proposal: dict,
                evidence_paths: list[str] = (), workaround: str = "", sources: list[str] = ()) -> dict:
    """Write work/issues/<slug>.md with every field the regression form asks for, filled from the
    run, and the exact command a person runs to file it.

    proposal: {requirement: new id or existing id, new: bool, checks: [...], rung: generic|family|device}
    """
    from . import coverage, stages
    from .common import WORK, device_dir, jload
    st = stages._st(job)
    dev = st["device"]
    dz = jload(device_dir(dev) / "dossier.json", default={})
    cand = st.get("candidate")
    build = (st.get("builds") or {}).get(cand or "", {})
    cov = stages.coverage_status(job) if cand else None
    if proposal.get("rung") not in ("generic", "family", "device"):
        raise RLError("proposal.rung: generic | family | device (AGENTS.md, Generalise first)")
    if proposal.get("rung") == "device" and len(proposal.get("why_not_general", "")) < 60:
        raise RLError("a device-rung proposal needs why_not_general (what generic/family options fail)")
    rid = proposal.get("requirement", "")
    if not proposal.get("new") and rid not in coverage.REQS:
        raise RLError(f"{rid} is not an existing requirement; set new: true to propose one")
    serials = [d.get("serial", "") for d in jload(ROOT / "lab" / "devices.json", default={}).get("devices", [])]
    ev = []
    for p in evidence_paths:
        fp = (ROOT / p).resolve()
        if not str(fp).startswith(str(WORK.resolve())) or not fp.is_file():
            raise RLError(f"evidence must be files under work/: {p}")
        text = fp.read_text(errors="replace")
        ev.append((p, coverage.scrub(text[-4000:], serials)))
    platform = {"soc": dz.get("platform"), "vendor_api_level": dz.get("vendor_api_level"),
                "vndk": dz.get("vndk_version")}
    body = [f"### Symptom\n\n{symptom.strip()}\n",
            f"### What stock does\n\n{stock_behaviour.strip()}\n",
            f"### Platform facts\n\n`{json.dumps(platform)}`\n",
            f"### GSI image\n\n{st.get('image', '-')}  \nbuild fingerprint: `{build.get('fingerprint') or '-'}`  "
            f"\nimage sha256: `{(build.get('sha256') or '-')[:16]}`\n",
            "### Coverage status at the time\n\n```json\n" + json.dumps(cov, indent=1)[:3000] + "\n```\n",
            "### Proposal\n\n" + "\n".join([
                f"- requirement: `{rid}` ({'new' if proposal.get('new') else 'extends existing'})",
                f"- checks: {', '.join(proposal.get('checks', [])) or '-'}",
                f"- fix rung: {proposal['rung']}" + (f" (why not general: {proposal['why_not_general']})"
                                                     if proposal["rung"] == "device" else "")]) + "\n",
            f"### Workaround found\n\n{workaround.strip() or '-'}\n",
            "### Sources\n\n" + ("\n".join(f"- {s}" for s in sources) or "-") + "\n",
            "### Evidence (scrubbed)\n\n" + "\n\n".join(f"`{p}` (last 4000 chars)\n```\n{t}\n```" for p, t in ev)]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50] or "issue"
    out = WORK / "issues" / f"{slug}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(body) + "\n")
    cmd = (f"gh issue create --title {json.dumps('[coverage] ' + title)} --body-file {out} "
           f"--label coverage --label needs-triage")
    return {"draft": str(out), "human_files_it_with": cmd,
            "next": "show the human the draft; they file it, discuss, and a maintainer approves. "
                    "Nothing is built before the `approved` label."}
