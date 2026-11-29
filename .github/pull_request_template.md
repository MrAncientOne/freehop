<!-- Issue first (CONTRIBUTING.md). Coverage PRs are opened by ./rl coverage pr after a person verified on real hardware. -->

Closes #

## What slipped through

- Symptom (what the human saw):
- Platform facts (SoC, HALs, vendor API level; no model or serial):
- Source (issue, thread or log path):

## What catches it now

- New or widened check (detector, probe or guided test):
- Requirement file: `coverage/requirements/<id>.json`
- Fixture (scrubbed): `tests/fixtures/coverage/<id>/...`

## Checklist

- [ ] the new check fails on the fixture without the change, and passes on stock output
- [ ] keyed on shared facts, not a model (AGENTS.md, Generalise first)
- [ ] fixtures scrubbed (no IMEI, serial, MAC, phone number, email, location)
- [ ] `python3 -m unittest discover -s tests -t .` passes
- [ ] `./rl coverage report` shows no requirement lost
- [ ] **verified on real hardware with real builds by a person** (`coverage/verified/<id>.json`, the "Verified on real hardware" section below)
