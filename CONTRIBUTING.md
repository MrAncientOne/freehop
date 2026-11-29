# Contributing

freehop follows the workflow most established projects use: **issue → discussion → approval → implementation → verified on hardware → pull request → review → merge.**

- **Anyone** can open issues and pull requests, under their own account.
- **Merging** is limited to the maintainers in `.github/CODEOWNERS`: the owner and a small trusted set.
- **Same order with or without an AI:** a person files the issue, a maintainer approves, and a person verifies on a real phone before the pull request opens.

Documentation-only changes (`*.md`, `docs/`, `research/`) skip straight to a pull request.

## Human owner

AI-assisted contributions are welcome. Every pull request has a **human owner**, the author unless the PR names someone else who accepts it. The owner takes responsibility for all of it: code, tests, docs and claims, including AI-assisted ones. Before asking for review, the owner:
- reviews the final diff and can explain the problem, the approach and the edge cases
- summarises what was checked and what wasn't: what ran on a real phone, and what ran only on fixtures or the fake phone. An unrun check is never reported as passing
- names themselves and ticks the **Author readiness** declarations in the PR template

AI agents leave those declarations unchecked; the guard refuses `gh pr edit`. Readiness asks for review; it is not approval or permission to merge.

## Fail closed

If a change's device effects, scope or verification are still unresolved, it isn't merged or enabled. Keep it pending, narrow it, or decline it. Unknown effects stay recorded as unknown, never as "none". Passing CI, finished code or silence from maintainers is not approval.

A **new kind of device effect** needs an explicit maintainer scope decision in the issue before substantial implementation: a new partition write, a new download-mode or recovery action, a probe that changes settings, a new download host. The decision covers the final behaviour, and widening it needs a new decision. Routine fixes inside existing boundaries don't need one, but must not quietly widen them.

## 1. Issue

A regression no check caught, or any code or coverage change, starts as an issue using the **Regression no check caught** form. It needs:
- the symptom, and what stock does instead
- platform facts (SoC, vendor API level, HALs; never a model or serial)
- the GSI build
- the coverage status at the time
- a proposal: the requirement, the check, and the fix rung (generic, family or device)
- any workaround, with its source
- scrubbed evidence

If you work with an AI, it drafts the issue from the run (`draft_issue`, or `./rl coverage draft-issue <job> spec.json`) and gives you the `gh issue create` command. **You file it.** The tools refuse to let an agent create, edit, label or close issues.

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

Open it from your own account once 1 to 5 are done. With an AI, `./rl coverage pr <id>` (MCP `coverage_pr`) opens it for you, and refuses before then. The body says `Closes #N` and adds a "Verified on real hardware" section. Direct `gh pr create` is refused for agents.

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
- **Who merges:**
  - Require 1 approving review and "Require review from Code Owners".
  - Restrict merging and pushing to `main` to the maintainers (a ruleset with only them on the bypass list, or "Restrict who can push").
  - Contributors' pull requests are then merged only after a maintainer approves.
- **A maintainer's own pull requests:** GitHub doesn't let an author approve their own PR. Another trusted maintainer reviews it, or, while there's only one maintainer, that maintainer is on the ruleset's bypass list. The `tests` and `gate` checks still apply to everyone.
