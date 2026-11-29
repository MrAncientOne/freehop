# Contributing

freehop follows the workflow most established projects use: **issue → discussion → approval → implementation → verified on hardware → pull request → review → merge.** Contributors are people. An AI may draft and implement, but a person files every issue, a maintainer approves, and a person verifies on a real phone before any pull request opens. Commits and pull requests carry no AI attribution.

Documentation-only changes (`*.md`, `docs/`, `research/`) skip straight to a pull request.

## 1. Issue

A regression no check caught, or any code or coverage change, starts as an issue using the **Regression no check caught** form. It needs:
- the symptom, and what stock does instead
- platform facts (SoC, vendor API level, HALs; never a model or serial)
- the GSI build
- the coverage status at the time
- a proposal: the requirement, the check, and the fix rung (generic, family or device)
- any workaround, with its source
- scrubbed evidence

The AI drafts it from the run (`draft_issue`, or `./rl coverage draft-issue <job> spec.json`) and gives you the `gh issue create` command. **You file it.** The tools refuse to let an agent create, edit, label or close issues.

## 2. Triage and discussion

| Label | Meaning |
|---|---|
| `coverage` | a regression no check caught, or a coverage change |
| `needs-triage` | new; a maintainer hasn't looked yet |
| `needs-info` | the reporter must add something |
| `needs-repro` | a maintainer couldn't reproduce it yet |
| `confirmed` | reproduced; discussion open |
| `approved` | the approach is agreed; implementation may start |

The discussion settles what the check measures, which rung the fix belongs on, and whether a requirement changes. Changes to the coverage map's meaning (removing or weakening a proof) need a stated reason and a few days open for comment.

## 3. Approval

A maintainer from `.github/CODEOWNERS` adds `approved`. The tools check **who** added the label, not just that it's there. Today the only maintainer is @MrAncientOne. Later, SoC or device maintainers are listed per path, like LineageOS's per-device +2.

Nothing is built before this. `propose_coverage` / `./rl coverage propose --issue N` refuse without it.

## 4. Implementation

Work on a branch `coverage/<issue>-<id>`. One change holds:
- the check (detector, probe or guided test)
- the real output as a scrubbed fixture
- a test that fails without the check's logic
- the requirement file, which names the issue

## 5. Verified on real hardware (a person)

```
./rl coverage verify <id> --job <job> --broken <cand-N> --fixed <cand-M>
```

This is Android's "Verified" label, done by a person on a phone. The tool checks the evidence from real builds: the check catches the problem on the broken build, and the fix proves the requirement on the fixed one. Then the person attests at the terminal. Agents can't run it. Commit `coverage/verified/<id>.json`.

## 6. Pull request

The AI may open it once 1 to 5 are done: `./rl coverage pr <id>` (MCP `coverage_pr`). It is opened from your account, so contributors are real people. The body says `Closes #N` and adds a "Verified on real hardware" section. Direct `gh pr create` is refused for agents.

## 7. Review and merge

CI (`.github/workflows/ci.yml`) runs the tests and the coverage report. It also checks that the PR links an approved issue and that each new requirement is verified and unchanged since. A maintainer reviews. On merge the issue closes, and `./rl coverage accept <id>` marks the requirement accepted.

## Repository settings (maintainer, once)

GitHub settings aren't files, so a maintainer sets these by hand:
- **Labels:** create the six above (`gh label create <name>` is yours to run).
- **Branch protection on `main`** (or a ruleset):
  - require a pull request before merging
  - require the status checks `tests` and `gate`
  - require conversation resolution
  - block force pushes
- **Reviews:** GitHub doesn't let a PR's author approve it. With one maintainer, who is also the author of PRs opened from their account, set required approvals to 0 and rely on the status checks and your own review. Once a second maintainer exists, require 1 approval and "Require review from Code Owners".
