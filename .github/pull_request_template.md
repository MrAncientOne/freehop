<!-- Issue first (CONTRIBUTING.md). AI-assisted work is welcome; a human owner is responsible for all of it. -->

Closes #

## Problem and change

<!-- What was wrong, what the change does, why this approach (and which rung: generic, family, device). -->

## Device effects

What does this change make the tools do to a phone? Check every line that applies.
- [ ] Read-only adb commands only
- [ ] Changes phone settings or radios, and restores them (active probes)
- [ ] Writes partitions (fastbootd or download mode)
- [ ] Wipes or formats data
- [ ] Downloads files from a new host
- [ ] No device interaction (docs, tests, host-side code)
- [ ] Not sure yet: needs maintainer guidance

A new kind of device write, or any effect still unknown, needs a maintainer's scope decision in the issue before merge (CONTRIBUTING.md, Fail closed).

## Evidence

- [ ] Observed facts, derived results and inferences stay distinguishable (a lead is not a finding)
- [ ] Unknown and unmeasured outcomes stay visible (never turned into "none" or "pass")
- [ ] What ran on a real phone, and what only ran on fixtures or the fake phone:

## Coverage checklist (coverage changes)

- [ ] the new check fails on the fixture without the change, and passes on stock output
- [ ] keyed on shared facts, not a model (AGENTS.md, Generalise first)
- [ ] fixtures scrubbed (no IMEI, serial, MAC, phone number, email, location)
- [ ] `python3 -m unittest discover -s tests -t .` passes
- [ ] `./rl coverage report` shows no requirement lost
- [ ] verified on real hardware with real builds by a person (`coverage/verified/<id>.json`)

## Author readiness

<!-- The human owner fills this in. AI agents leave it unchecked. -->

Human owner: @

- [ ] I reviewed the final diff, understand the change and its edge cases, and take responsibility for all of it, including AI-assisted work.
- [ ] I checked the evidence above and recorded the gaps.
- [ ] I declare this PR ready for maintainer review.
