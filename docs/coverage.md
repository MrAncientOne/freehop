# The coverage map

`coverage/requirements/<id>.json` lists everything a candidate must do, one requirement per file. `coverage/sources.json` holds the sources they cite. The map is the guarantee: a candidate is done when every applicable requirement is **proven**.

## Proofs and compression

Each requirement lists alternative **proofs**: sets of checks. It is proven when every applicable check in one set passed (and at least one of them actually ran). Automatic sets (diff facts, probes, the preflight) come first. When one passes, the guided tests in the other sets aren't asked. **Indicators** don't prove anything, but they show up in triage.

| Status | Meaning |
|---|---|
| proven | one proof set passed |
| regressed | a check failed on the candidate that passed on stock. `on_fail` gives the first lead |
| unproven | nothing proved it yet. `needs` is the cheapest set of guided tests that would. `unknown_facts` means a re-run or a parser fix (with that output as a fixture) is needed, not a human |
| na | stock lacks the hardware, or the human-checkable test failed on stock too |

The guarantee is met when nothing is regressed and no MUST is unproven. `finish` refuses otherwise, unless a `give-up` decision names the requirement as its feature. `./rl coverage report` shows how many guided tests the map needs at worst and when the automatic proofs pass.

Compressing the suite means adding automatic proofs (a detector or probe that measures the outcome itself), merging guided tests into sessions, and adding dependencies. It never means deleting a requirement. `tests/test_coverage_map` pins the core ones, and every check must serve some requirement.

## Adding a requirement (when something slipped through)

Rung 1 of AGENTS.md, Generalise first. One pull request holds all of it:

1. **The check.** Add a detector, probe or guided test that would have caught it, keyed on shared facts (SoC, HAL, vendor API), never on a model.
2. **The fixture.** Use the real output that shows the problem, from `work/` (raw snapshot, logs). `propose` scrubs it of IMEI, ICCID, MAC, phone numbers, email, serials and coordinates.
3. **The test.** It fails on the fixture without the new check's logic and passes with it.
4. **The requirement file.** Use `propose_coverage` (MCP) or `./rl coverage propose spec.json [--device <id>]`:

```json
{
  "requirement": {
    "id": "mtk-incoming-sms",
    "requirement": "Incoming SMS with the screen off",
    "level": "MUST",
    "sources": ["TD-240", "ISSUE-12"],
    "proofs": [["TEL-05"]],
    "indicators": ["sig:ims"],
    "on_fail": "What the failure means and where to look first",
    "found": {"symptom": "what the human saw", "platform": {"soc": "mt6765", "hal": "mtkradioex@3.0"}}
  },
  "fixtures": {"radio.txt": "work/logs/<id>/.../logcat.txt"},
  "new_sources": {"ISSUE-12": "https://github.com/<you>/freehop/issues/12"}
}
```

5. **The pull request.** `propose` writes the body to `work/proposals/<id>.md`, with the symptom, platform facts, sources, proofs, fixtures and a checklist. Opening it is a human step unless the human says otherwise. Once it's reviewed and merged, `./rl coverage accept <id>` sets `"status": "accepted"`.

To extend an existing requirement (a new proof set, an indicator, a better lead), edit its file directly in the same kind of pull request. `propose` refuses an id that already exists.
