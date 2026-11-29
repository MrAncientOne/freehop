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

Rung 1 of AGENTS.md, Generalise first. The full flow, with the reasons behind it, is in CONTRIBUTING.md:

1. **Issue.** The AI drafts it from the run: `draft_issue` / `./rl coverage draft-issue <job> spec.json`, which fills every field of the regression form and scrubs the evidence. A person files it with the command it returns.
2. **Discussion and approval.** Triage labels, then a maintainer (CODEOWNERS) adds `approved`. Nothing is built before this.
3. **Implementation** on `coverage/<issue>-<id>`:
   - the check that would have caught it (detector, probe or guided test), keyed on shared facts, never a model
   - the real output from `work/` as a fixture
   - a test that fails without the check's logic
   - the requirement file, via `propose_coverage` / `./rl coverage propose spec.json --issue N`, which refuses unless the issue is approved

```json
{
  "requirement": {
    "id": "mtk-incoming-sms",
    "requirement": "Incoming SMS with the screen off",
    "level": "MUST",
    "sources": ["TD-240"],
    "proofs": [["TEL-05"]],
    "indicators": ["sig:ims"],
    "on_fail": "What the failure means and where to look first",
    "found": {"symptom": "what the human saw", "platform": {"soc": "mt6765", "hal": "mtkradioex@3.0"}}
  },
  "fixtures": {"radio.txt": "work/logs/<id>/.../logcat.txt"}
}
```

   Fixtures are scrubbed of IMEI, ICCID, MAC, phone numbers, email, serials and coordinates.
4. **Verified on real hardware (a person):**

   ```
   ./rl coverage verify <id> --job <job> --broken <cand-N> --fixed <cand-M>
   ```

   Agents can't run it: the guard refuses it, it refuses inside an agent session, and it reads answers only from the terminal. The tool checks the evidence before asking anything:
   - snapshots captured from the phone over adb, each with its build recorded (image sha256, fingerprint)
   - the requirement **regressed** on the broken build: the check catches it on real hardware
   - **proven** on the fixed build: the fix works
   - two different builds
   - the issue still approved

   Use `--no-fix` for a detector added before any fix exists. Then the person confirms, gives a name and says what they checked. Commit `coverage/verified/<id>.json`.
5. **Pull request:** `./rl coverage pr <id>` (MCP `coverage_pr`). It refuses unless the issue is approved and the verification is committed and unchanged since (requirement, fixtures, `freehop/` and `tests/` at HEAD). The body has `Closes #N` and a "Verified on real hardware" section. Direct `gh pr create` is refused for agents.
6. **Review:** CI checks the same rules on GitHub. A maintainer reviews. After merge, `./rl coverage accept <id>`.

What this guards against: work that skipped the discussion, an AI attesting its own work, a check that never ran on a phone, a fix proven only on fixtures, and changes slipped in after the human looked. What it doesn't: someone who controls the machine forging records on purpose. Review is the last check.

To extend an existing requirement (a new proof set, an indicator, a better lead), edit its file directly in the same kind of pull request. `propose` refuses an id that already exists.
