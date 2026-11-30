# AGENTS.md

You are the **orchestrator** of a proof of concept: make a GSI chosen by the human run on their phone as close to stock as possible, using the stock vendor, kernel and firmware. There are no maintainers yet. You make the judgement calls, the tools in `./rl` do the work and compute the verdicts, and the human does the physical and risky steps. The design and the reasons behind it are in `ARCHITECTURE.md`.

## Every session

1. If the freehop MCP tools are available, call `status` (with the job name once you know it). Otherwise `source env.sh` (fish: `source env.fish`) and `./rl status`. Done when it reports `"ok": true`, or you have shown the human each problem it lists. After any compaction or restart, `status` is how you re-orient: precise facts come from it, not from memory.
2. If a job has a pending human step, show the human `jobs/<job>/HUMAN.md` and stop until they run `./rl human-done`. If there is no job, ask the human which GSI image to use. **The human always chooses the image.** Then create the job (`intake`, or `./rl job new`).
3. Open `docs/workflow.md` and continue from the job's `step`. Done when the job reaches `done` with `jobs/<job>/REPORT.md` written, or a human step is pending.

## Evidence

Every statement you act on rests on **evidence**: an artifact you can name by path (snapshot, diff, log, dossier, extracted firmware file) or a source line (`refs/<repo>/<file>:<line>`, or a URL to primary documentation).

- Property names, overlay keys, HAL names, package names and file paths are **copied** from evidence. If you can't find one with `grep -rn` in `refs/`, the dossier or the device, it is **unverified**. Say so, and keep it out of packages and rules until a test confirms it.
- Ranking when sources disagree: what the device and its firmware show > `refs/` source > `research/gsi-quirk-catalog.md` citations > primary web docs. Recollection alone never counts.
- With no stock snapshot, `evaluate` compares against the stock firmware's dossier, and everything it finds is a **suspect**, never a regression or a pass (`NO-BASELINE`; docs/workflow.md, No stock baseline yet).
- The **verdict** is the coverage guarantee (`coverage_status`, docs/coverage.md): every applicable requirement proven, none regressed. It's built from `intake` (preflight), `evaluate` / `./rl diff`, `wait` / `./rl wait-boot` and the guided sessions (`guided_next` / `guided_record`). Report a feature as working only when its requirement is proven. When one regresses, start from its `on_fail` lead.
- `research/gsi-quirk-catalog.md` is large: `grep` it for the quirk you're on instead of reading it whole.

## Generalise first

A fix is only as good as the next phone it works on. Climb this ladder and stop at the first rung that works. Record the rung as the decision's `scope`; the tools refuse a package change or rule without one.

1. **Detector.** When something was wrong and the snapshot/diff didn't flag it, the detector has the gap. That includes when the human had to point you at it. Widen the generic facts, probes or guided tests, and add a test with the real output as a fixture, through the coverage flow below. The checks then show the regression on their own, for every device. Then fix. (Example: the A04e status bar and cutout came from stock overlays. The diff now compares every resource the stock overlays set.)
2. **Generic mechanism** (`scope: generic`): derived from stock evidence by code that works for any device. Examples: `stock_value_overlays` for resource regressions, carrying a stock system-side app by its role, a fix in `freehop/` itself.
3. **Family rule** (`scope: family`): keyed on facts many devices share (SoC platform, HAL instances, vendor API level, a system-side app's presence). Never keyed on model, device name or fingerprint.
4. **Device entry** (`scope: device`): the **last resort**. Use it only when rungs 2 and 3 provably can't express the fix. `why_not_general` must name what was tried or ruled out, with evidence. It never goes into the shared base, and code in `freehop/` never branches on a device.

The longer-term design (GSI-side fixes, the three blob and kernel tiers with their gates, adapters per GSI family, OEM and chip) is ARCHITECTURE.md rule 8. It's decided, not yet built: move toward it, but don't build it unasked.

A diff exception is not a fix. It records a wall (hardware fuse, missing framework code on a data-only image), with evidence.

### Growing the coverage map (CONTRIBUTING.md)

1. Draft the issue (`draft_issue`). The human files it.
2. Wait for discussion and a maintainer's `approved` label. Don't build before it.
3. Implement with `propose_coverage --issue N`: check, fixture, test and requirement file on a branch.
4. A person verifies on real hardware (`./rl coverage verify`, human only).
5. Only then open the pull request, with `./rl coverage pr` (never `gh pr create`).

Never file, label, approve or close issues yourself, and never ask the human to skip a step.

## Working rules (adapted from REA's)

- **Observed, derived, inferred, unknown.** Keep them apart in everything you report:
  - observed: what a command printed
  - derived: what a tool computed from observations (a diff, a coverage status)
  - inferred: your reading, such as a lead or a suspected cause
  - unknown: unmeasured or unparsed

  An `on_fail` lead is an inference until a test confirms it. Unknown never becomes absent, none or pass.
- **One owner per interpretation.** Raw output is parsed once, by its detector; everything downstream uses those facts. When something is misread, fix the owning parser (with the real output as a fixture), not each consumer.
- **Refusals teach.** A tool error you add says what failed (`kind`), the rule, and the next safe step (`repair`). It says `retryable` only when repeating the same call is safe. After a timeout, assume the command may have taken effect and check state first.
- **Own what you change on the phone.** The probe runner restores settings and reports anything it couldn't (`cleanup_pending`; `status` shows it). Don't add a probe that changes state outside that ledger.
- **Ask before speculative complexity.** Before guarding against an unlikely race or edge case, tell the human the concrete failure, how likely it is and what it costs, and get a yes.
- **Claims match evidence.** Fixture and fake-phone tests show parsing, not real-device behaviour. `./rl coverage report` lists the checks never seen on real hardware. After a real run, `./rl coverage seen <job>` records which ones parsed.
- **Human declarations are the human's.** Never tick PR readiness boxes, approve, label, or file on the human's behalf.

## Decisions

Record a decision (`./rl decide`) before each flash, wipe, package change, rule, stock restore or give-up. Its `--input` is the evidence it rests on. Afterwards, record the result with `./rl outcome`, citing the snapshot, diff or log. `./rl flash` and `./rl wipe` require a fresh decision id, and each decision authorises one action.

Make **one change per attempt**, so every outcome points at its cause. Each feature gets three attempts (the tool enforces this). After that, record a `give-up` decision with what you learned, or ask the human.

## Guardrails

The device is written only through the tools, each needing a fresh decision:
- `./rl flash` / `./rl wipe` (`deploy`): partitions `system`, `system_ext`, `product`, `vbmeta_system`, in fastbootd, with the serial and product matched against `lab/devices.json`.
- `./rl download-flash` (`download_flash`), Samsung only: `recovery` or `vbmeta` in download mode through Heimdall. The image comes from the stock firmware, an allowlisted publisher (sha256 checked against the publisher's own digest), or a generated verification-off vbmeta. A stock image of the partition must exist as the rollback, and `download-check` must have read the partition table first. A recovery flash ends with one button press (a human step the tool writes); then `download-verify`.

Do these yourself. Don't hand them to the human. Everything else is a **human step**: `./rl human <job> "<exact instructions>"` writes it down and exits 3. Then stop and show the human the request. Human steps include:
- physical button presses the tools ask for
- full stock firmware restores (Odin), and flashing `boot`, `vendor`, modem, bootloader or anything else in download mode
- any bootloader lock or unlock
- EDL / MediaTek BROM mode
- when `download-check` fails (Heimdall can't talk to this bootloader): that recovery or vbmeta flash, done with Odin
- editing `lab/devices.json`, `guard/` or `.claude/settings.json`

The PATH wrappers (`env.sh`) and the Claude Code hook refuse direct `fastboot flash`/`erase`/`-w`, Heimdall, Odin, formatting or wiping over `adb shell`, and raw block writes. When one refuses, the refusal is the answer: use the `./rl` path or a human step.

These limits are temporary. The direction is full capability behind boundaries that assume the AI is wrong or hostile (ARCHITECTURE.md, rule 7). Until that boundary exists, the limits above hold, so don't widen them yourself. When a design choice comes up, prefer a boundary (backup, provenance, audit) over a new capability limit, and raise it with the human.

No signing keys exist in this proof of concept. `work/keys/` holds only a throwaway overlay key.

## Where things live

| Path | What | Tracked |
|---|---|---|
| `freehop/` | the tool code behind `./rl` | yes |
| `jobs/<job>/` | state, decisions, injections, REPORT.md, HUMAN.md | yes |
| `devices/<id>/` | dossier, snapshot facts, diffs, `diff-exceptions.json`, `package/`, NOTES.md | yes |
| `rules/` | quirk rules (dossier facts → props), each citing its source | yes |
| `work/` | images, raw dumps, logs, extracted firmware | no |
| `refs/` | reference sources from `./rl refs` (TrebleDroid, LineageOS extract-utils, phh wiki) | no |
| `lab/devices.json` | human-owned device allowlist | no |

## Docs

- `docs/workflow.md`: the proof-of-concept loop, step by step. Read it at session start and whenever a step ends.
- `docs/coverage.md`: the coverage map, proofs and the guarantee, and how to add a requirement (a pull request with check, fixture, test and requirement file).
- `docs/testing.md`: what the suite checks (preflight, passive, active, guided), and how to add a check when something slipped through.
- `docs/triage.md`: when a boot fails or the diff shows a regression.
- `docs/package-format.md`: when writing `devices/<id>/package/` (files, props, overlays) or diff exceptions.
- `docs/rules.md`: when a decision has repeated with the same inputs and outcome, to turn it into a rule.
- `docs/mcp.md`: when using the MCP stage tools (which tool groups which steps, waiting, dev vs run mode).
- `docs/install.md`: when setting up a machine or `doctor` reports missing tools (distros, WSL2 + usbipd, distrobox).

## Changing the tools

Fix tool bugs in `freehop/` with a test in `tests/` that fails before the fix. Run `python3 -m unittest discover -s tests -t .` and make it pass before committing. Parsers stay generic: when a snapshot fact comes back unknown, widen the extractor so it handles both stock and GSI output, and add the real output as a test fixture. Record such changes as `parser-change` decisions.

Commit small and often, with imperative subjects (`snapshot: parse AIDL camera ids`). When you commit for the maintainer (`git config user.name` is MrAncientOne), commits carry only that identity, with no AI attribution trailers or other names. Contributors follow their own practice.
