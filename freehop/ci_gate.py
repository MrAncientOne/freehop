"""CI gate for pull requests (.github/workflows/ci.yml): the same order the local tools enforce,
checked again on GitHub so nothing depends on an agent's good behaviour.

  - documentation-only changes (*.md, docs/, research/) need nothing more
  - every other PR names an issue with "Closes #N", and that issue carries `approved`
    added by a maintainer (CODEOWNERS); a human owner is named and has ticked the readiness
    declarations (after REA: AI-assisted work is welcome, a person owns it)
  - every added or changed requirement file has coverage/verified/<id>.json for the same issue,
    and the content it vouches for is unchanged (requirement, fixtures, freehop/, tests/)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from .common import ROOT, RLError

DOC_ONLY = re.compile(r"(^|/)[^/]+\.md$|^docs/|^research/|^\.github/ISSUE_TEMPLATE/")


def linked_issue(body: str) -> int | None:
    m = re.search(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", body or "", re.I)
    return int(m.group(1)) if m else None


READY_BOXES = ("take responsibility for all of it", "checked the evidence above",
               "ready for maintainer review")


def readiness_problems(body: str) -> list[str]:
    """The human owner names themselves and ticks the three declarations (agents never do)."""
    out = []
    if not re.search(r"^Human owner:\s*@[\w-]+", body or "", re.M):
        out.append("Author readiness: name the human owner ('Human owner: @handle')")
    for phrase in READY_BOXES:
        if not re.search(r"^- \[[xX]\] [^\n]*" + re.escape(phrase), body or "", re.M):
            out.append(f"Author readiness: the human owner hasn't ticked '{phrase}'")
    return out


def changed_files(base: str, head: str) -> list[str]:
    cp = subprocess.run(["git", "-C", str(ROOT), "diff", "--name-only", f"{base}...{head}"],
                        capture_output=True, text=True, check=True)
    return [l for l in cp.stdout.splitlines() if l.strip()]


def check(body: str, files: list[str]) -> list[str]:
    """Problems with this PR; empty means it may be reviewed."""
    from . import verify
    from .governance import issue_approval
    problems = []
    code = [f for f in files if not DOC_ONLY.search(f)]
    if not code:
        return []
    n = linked_issue(body)
    if not n:
        return ["no linked issue: the PR body needs 'Closes #N' for an approved issue (CONTRIBUTING.md)"]
    problems += readiness_problems(body)
    try:
        issue_approval(n, code)
    except RLError as e:
        problems.append(str(e))
    reqs = sorted({m.group(1) for f in files
                   if (m := re.fullmatch(r"coverage/requirements/([\w-]+)\.json", f))})
    for rid in reqs:
        p = ROOT / "coverage" / "requirements" / f"{rid}.json"
        if not p.exists():
            continue   # removal: the coverage tests decide whether that is allowed
        doc = json.loads(p.read_text())
        if not doc.get("found") and "issue" not in doc:
            continue   # an edit to a seeded requirement without a regression: review only
        rec_p = ROOT / "coverage" / "verified" / f"{rid}.json"
        if not rec_p.exists():
            problems.append(f"{rid}: not verified on real hardware (coverage/verified/{rid}.json missing)")
            continue
        rec = json.loads(rec_p.read_text())
        if rec.get("issue") != n or doc.get("issue") != n:
            problems.append(f"{rid}: verification and requirement must name issue #{n}")
        try:
            if verify.content_hash(rid) != rec.get("content_hash"):
                problems.append(f"{rid}: changed after the hardware verification; verify again")
        except RLError as e:
            problems.append(f"{rid}: {e}")
    return problems


def main() -> int:
    event = json.loads(open(os.environ["GITHUB_EVENT_PATH"]).read())
    pr = event["pull_request"]
    files = changed_files(pr["base"]["sha"], pr["head"]["sha"])
    problems = check(pr.get("body") or "", files)
    for p in problems:
        print(f"::error::{p}")
    if not problems:
        print("gate: ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
