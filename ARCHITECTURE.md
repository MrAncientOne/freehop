# Architecture: AI-orchestrated proof of concept → two-pipeline system

Date: 2026-11-29. Related: `PLAN.md` (phases, keys, patches), `research/gsi-quirk-catalog.md` (quirks, tools).

## Why the AI orchestrates at the start

There is no distro, no maintainers and no volunteers yet. Someone still has to make the judgement calls:
- which quirks to try
- what a failure means
- when to give up on a feature
- when to restore stock
- whether a fix is data or code

In the proof of concept, an AI agent (Claude Code, headless or interactive) makes those calls. The owner of the test phone (A04e) is the only human. **The owner always chooses which GSI/base image to use.** The agent never picks it, in either pipeline. The owner also handles physical steps and approves anything risky.

The proof of concept must be **built so it can be taken over by the deterministic pipeline later** without a rewrite. That shapes every rule below.

## Rules that make the transition possible

1. **The agent calls scripts, not ad-hoc commands.** Every repeatable step is a script in `tools/` (extract, dossier, snapshot, diff, build, flash, restore, test). The agent may write a new script when it needs one, but once a step works it runs through the script every time after that. Later, the deterministic orchestrator calls the same scripts.
2. **State lives in files, not in the agent's context.** Each job has `state/<job>/state.json` (current step, build id, device serial, attempt counts) plus its artifacts. The agent reads and writes the state file. A new session, or later the pipeline, resumes from it.
3. **Every decision is recorded.** Each judgement call produces a decision record (`decisions/<job>/NNN.json`):
   - inputs: diff lines, log signature, dossier facts
   - options considered, choice, reason
   - outcome, filled in after the test run
   Decisions that repeat with the same inputs and the same successful outcome are the candidates for becoming rules.
4. **Fixes are written in the final formats from day one.** These are the package format (RRO overlays, a props/preset file, a blob manifest, shims) and rules keyed on dossier facts. No throwaway formats.
5. **Verdicts come from tools.** Pass/fail is what the snapshot diff and the tests compute. The agent's summary is never a verdict.
6. **Guardrails are enforced outside the agent.** Claude Code hooks (PreToolUse) and wrapper scripts refuse:
   - unknown serials
   - flashing outside `system`, `system_ext`, `product`, `vbmeta_system`
   - any bootloader lock/unlock, `avb_custom_key` or radio/bootloader partition writes
   - reading key material
   The budget is capped per session (`--max-turns`, `--max-budget-usd`) plus a wall-clock timeout.
7. **Security direction: full capability, boundaries that assume a hostile AI** (owner, 2026-11-29). The aim is not to limit what the tools can do. The aim is for the tools to do everything a person with Odin or Heimdall could: write any partition, flash and reflash, with untested functions hidden until the owner enables them. Security assumes the AI hallucinates or is prompt-injected, and is built so that even then it can't cause lasting damage. Everything the AI writes (code, image changes) stays auditable. The planned shape:
   - a human-owned device broker holds the phone; the AI only sends it typed requests
   - writes are classified by reversibility, not by partition
   - backups are taken before any write
   - only hashed blobs with provenance are flashed
   - a tamper-evident log the AI can't write
   - limits on damage, and restoring a known-good state is always allowed

   Added after the audit against battle-tested projects (owner, 2026-12-01; evidence in the design notes §3n):
   - **The broker has no network.** It is handed only local, already-fetched content (fwupd's daemon works this way).
   - **Hashes and signatures are verified inside the broker,** never trusted from the planner's request. fwupd's CVE-2020-10759 was a client-side signature check that could be bypassed.
   - **Overriding anti-rollback or a safety check is a human confirmation at the broker's own terminal,** never a flag in a request.
   - **Isolation is a separate OS user at minimum, a VM preferred.** Processes under the same user are not a boundary (REA SECURITY.md).
   - **Resource limits are enforced outside the tools** (cgroups) for kernel builds and firmware work. A tool's own limits are not host limits.
   - **Provenance records use in-toto/SLSA** rather than a home-made format.

   Today's narrower limits (rule 6, AGENTS.md Guardrails) stay in force until that boundary exists. They are temporary, not the design. Design decisions should move toward this direction, not away from it: don't add a capability limit where a boundary would do. The open decisions are still to be discussed with the owner.

8. **Design direction: how a GSI is made to fit any device** (owner, 2026-11-30). Decided, not yet built. Design decisions should move toward it:
   - **Fixes live on the GSI side, as data.** Each phone gets its own copy of the GSI with only its fixes baked in. The published GSI is never changed, and no image carries every device's quirks.
   - **The order of mechanisms:**
     1. Mechanisms Android itself standardises: RROs, AOSP props, `/system/etc/init` scripts, APN, permissions and sysconfig XML.
     2. A fix vocabulary that says *what* to fix, with one adapter per GSI family that says *how* (TrebleDroid's `persist.sys.phh.*` props, another GSI's knob, or "not applicable").
     3. Later, a published convention: GSIs declare their capabilities in one file, fix packages use a versioned format, offered to GSI projects once freehop has shown it works.
   - **Past what the stock vendor and kernel allow, three tiers,** cheapest first:
     1. Newer blobs from a sibling device on the same chip, from any company. Blobs stay local, extracted from firmware the user downloaded, never redistributed.
     2. Kernel feature backports, each an upstream commit with its origin recorded.
     3. A full kernel port, as a research track, only when tiers 1 and 2 provably can't reach the target.
   - **Gates: nothing wrong is set up.** Every tier is checked statically before flashing and fails closed: provenance, a verified rollback image, libraries and symbols resolved, VINTF, SELinux labels and policy, init services, the kernel interfaces a blob uses. A kernel is built with the stock compiler and config, and the unmodified source is rebuilt first as a control. After flashing, the coverage guarantee and the kernel test suites (VTS, kselftest, LTP subsets, a deep-sleep soak) prove it. The full list is in the design notes and is still to be confirmed.
   - **Any company and model.** Nothing is keyed on an OEM, chip vendor or model; everything is keyed on facts. What differs goes into adapters, so a new company means one adapter and every rule and gate works on its phones:
     - **an OEM adapter:** firmware format, flash path, anti-rollback rules, where kernel source is published
     - **a chip adapter:** kernel tree base, known vendor kernel bugs, what counts as a sibling
     - **kernel generation as a fact:** older kernels get backports in the device kernel; GKI kernels get a newer generic kernel and a check that the vendor modules still load
     - **facts read from the images themselves:** kernel banner and config, patch level, rollback index, chip id
   - **Blobs: publish the recipe, never the payload.**
     - **Issues, PRs and the fix library carry:**
       - the donor firmware's build id
       - each blob's path in it, and its sha256
       - the rule and any shims (freehop's own code)
       - fixtures made from metadata (needed libraries, undefined symbols, VINTF entries), never blob bytes
     - **On the user's machine,** freehop fetches the donor firmware and extracts by path. It refuses unless the hashes match the recipe.
     - **Verification:** a hardware verifier, and anyone reproducing, must get the same hashes.
     - **Kernel:** patches and builds are GPL and can be published with their source. Closed vendor kernel modules follow the recipe rule.
     - **Granularity:** one issue per fix per chip family, with the recipe listing every blob.
     - **Precedent:** LineageOS pins blobs by path and SHA1 in `proprietary-files.txt`; freehop never hosts them at all.
     - **Two hashes per blob:** the source hash (as extracted) and the hash after fixups (extract-utils does this).
     - **A prohibited-blob list:** blobs with takedown risk are refused (extract-utils `prohibited_files.py`; a Xiaomi blob repo went offline after a SenseTime takedown).
     - **A build index of known stock firmware** (build id, source, published digest) is the catalogue of donor and stock sources (adevtool's build index).
   - **Blob fixups reuse extract-utils' vocabulary** (`replace_needed`, `add_needed`, `remove_needed`, `clear_symbol_version`, `fix_soname`, patches; Apache-2.0) instead of new shim operations.
   - **Golden lockfiles.** After any change to the resolver, the rules or the adapters, every known device's lockfile is regenerated and must come out identical unless the change is reviewed. A human-readable generated form is committed so reviews read text, not hashes (adevtool's generate-all and vendor-specs).
   - **Tier 1 gates parse with REA's inspectors** (ELF needed libraries and symbol versions, kernel module CRCs, boot image headers, APK signatures), run on the maintainer's side, rather than a freehop ELF checker.
   - **Formats carry a version field and a migration note for every breaking change** (REA's practice); the numbering scheme matters less.
   - **Known limits these don't remove:**
     - Samsung has no official public firmware API. Fetching donor firmware depends on unofficial clients (samloader, archived since 2023), and Samsung's servers publish only an MD5.
     - Never hosting is stricter than LineageOS (TheMuppets hosts blobs) or postmarketOS (packages firmware). The cost: a recipe becomes unreproducible when its firmware disappears.
     - Reproducible isn't trustworthy: a reproducible build of a malicious recipe is still malicious, so human review of recipes and rules stays required.
   - **Still open:**
     - whether blobs may come from firmware for a different device than the one the user owns (legal and policy)
     - what happens when a donor firmware disappears from its source (current lean: mark the recipe unreproducible, never fetch the blob elsewhere)
     - a vendor/odm fix layer (current lean: the vendor stays stock)
     - repackaging inside a GSI: a rule, or human-approved each time
     - GSIs without quirk switches
     - who opts a device into tier 3
     - who owns the fix vocabulary

## Transition path

Each step type moves through the same stages over time:

| Stage | Who decides | Trigger to move on |
|---|---|---|
| **A. AI decides** | Agent, with a decision record | The same decision repeats with the same inputs and passes tests (e.g. 3+ times, or across 2 phones) |
| **B. Rule proposed** | Agent writes the rule. The rules engine applies it, and the agent only confirms | The rule fires correctly with no agent correction |
| **C. Rule** | Rules engine, 0 tokens | — |
| **D. Novel failures only** | Agent is called only when no rule matches (the triage → fix path of the target pipeline) | — |

Orchestration moves the same way. At first the agent drives the whole loop. Then a small orchestrator script runs build → flash → test and only wakes the agent on failure. Eventually there is the full deterministic pipeline (§Target). Data fixes may stay auto-accepted all the way. Code fixes always go to human review once humans exist. Until then, the owner reviews them in the proof of concept.

## The two pipelines

### Pipeline 1: making the distro (contributors, testers, later maintainers)

Purpose: produce and improve **the base, the rules and the per-phone packages**.

```
phone firmware ─► dossier ─► rules ─► build/inject ─► flash ─► tests vs stock ─► pass: package + rules to the catalog
                                                                     │ fail
                                                                     ▼
                                        triage (agent now, rules + agent later) ─► fix ─► retry
```

Outputs, published to a shared catalog:
- the base image(s) with our patch stack
- the **rules database** (dossier facts → quirk settings)
- per-phone packages
- the compatibility list with test evidence

Test results from every contributor's phone feed back in, so the catalog gets better with use.

### Pipeline 2: using a distro (anyone, including unsupported combinations)

Purpose: let a user pick **any AOSP-based GSI**, including one nobody has tested, and adapt it to their phone as far as that image allows.

```
user picks image ─► classify image ─► user's own dump ─► dossier ─► apply rules from catalog ─► inject ─► flash ─► Tier-0 self-check ─► report
```

What can be done depends on the image, so the first step is **classifying the chosen image**:

| Image type | How to detect | What we can apply | Expected result |
|---|---|---|---|
| **TrebleDroid-based GSI** (most community GSIs: AOSP, LineageOS and crDroid builds on TD patches) | `me.phh.treble.app` present, `persist.sys.phh.*` handling, TD overlays | Full quirk set through TD's existing hooks (props, presets) + injected overlays + blobs | Closest to supported |
| **Plain AOSP-style GSI** (no TD patches) | No TD markers | Overlays, props, blobs injected into the image. Framework-level quirks (fingerprint, Samsung sensors, IMS signature trust) are **not** possible | Partial. The report lists the expected gaps up front |
| **Source available** (any ROM) | User or catalog supplies a manifest | Rebuild with our patch stack applied | Full, but slow (hours of build) |
| **Not a GSI** (device-specific ROM for another phone) | No GSI build flavour, device-specific props | Refuse, with an explanation | — |

**Injecting into a downloaded image is limited to data, never code:**
- unpack `system.img` (ext4 or EROFS)
- add RRO APKs, the props file, the blob set and the privapp-permission XMLs
- repack (`mkfs.erofs`/`make_ext4fs`) and check it fits the super partition
- keep or replace vbmeta as the phone requires

Framework patches need source (see `PLAN.md`). The modified image is the user's own local artifact, built from their own blobs. Nothing OEM-owned is redistributed.

After flashing, the Tier-0 self-check compares against the user's stock snapshot and produces the report. With the user's opt-in, the report goes back to Pipeline 1's catalog. This is how unsupported combinations become supported over time.

### How the pipelines connect

- Pipeline 1 publishes the base images, rules, packages and the compatibility list.
- Pipeline 2 consumes them and sends results back: snapshot diffs, failing checks, the image type and model+firmware.
- In the proof of concept, the same agent runs both, on one phone.

## Proof of concept scope (now)

- **Phone:** Galaxy A04e (already unlocked, fastbootd installed, currently a broken GSI).
- **Goal:** measure how close to stock a GSI can get on it. No echo number, no home kit, no rollout.
- **Steps:**
  1. Diagnose the current broken GSI (image, symptoms, logs) → the first decision records.
  2. Get the stock firmware for the build whose vendor we keep, flash it with Odin, capture the stock snapshot, keep the firmware.
  3. Dossier from the firmware (`tools/dossier`).
  4. Pipeline 2 first, on the GSI the owner chooses. Classify → inject rules/overlays/blobs → flash → Tier-0 diff. If the owner wants the fast path, a TrebleDroid-based GSI gives the most to work with, but the choice stays theirs. This needs no 6–12 h build, so the loop is fast.
  5. Iterate fixes on Pipeline 2's injection path until the diff stops improving.
  6. Only then Pipeline 1: build our own base (from the source the owner chooses) with the patch stack for the gaps that need code (e.g. signature trust for IMS).
- **Exit:** a written parity report for the A04e: each feature as pass, fail or wall, with the decision log and the rules produced. Wins: features that work out of the box and rules that would transfer to the next phone.

## Target architecture (later, when maintainers/volunteers exist)

The deterministic pipeline described in discussion on 2026-11-29. The proof of concept grows into it through the transition path above.

- **Orchestrator:** a plain state machine or GitLab CI (what LineageOS uses). Owns every step that needs no judgement.
- **Rules engine:** dossier facts → quirk settings, 0 tokens. Every tested fix becomes a rule, so cost per phone falls as the catalog grows.
- **Log filtering:** deterministic extraction of Android failure signatures (tombstones, AVC denials, HAL crashes, `FATAL EXCEPTION`) before any model sees a log.
- **Two model tiers:** a cheap classifier (Claude Haiku 5.5, $0.10/$0.50 per M tokens) tags failures. A strong fixer (Claude Opus 5.5, $4/$20) works only on new quirks, headless with `--max-turns`/`--max-budget-usd` caps, sandboxed to the package directory. The Batch API (50% off) handles non-urgent analysis. Few CLI tools rather than a large MCP surface (tool definitions cost tokens).
- **Rough cost (estimate; to be measured in the proof of concept):** ~$0.003 per classification; ~$0.50–1.00 per fix attempt; ~$20–60 for the first phone of a new brand or SoC; ~$5–20 for later phones from the same family; +$50–150 for hard camera shim work. Volunteers can run the loop with their own API key.
- **Change classes:**
  - Data (overlays, allowlisted props, blob entries): auto-accepted if all gates pass.
  - Code (shims, framework patches, init scripts, SELinux): review model + human maintainer, never automatic. Justification: agent PRs show security smells at high rates (38.9% in one 4,022-PR study), and LLM patches introduced about 9× more new vulnerabilities than developers on SWE-bench.
- **Policy checks (deterministic):** no permissive domains or broad SELinux allows, no disabled verity, no new setuid, props allowlist, no new permissions, AOSP `neverallow` enforcement.
- **Release gates:** CTS-on-GSI subset, STS, Tier-0 parity, 24 h soak (monkey + reboots), OTA upgrade from the previous release, idle drain vs stock.
- **Release:** reproducible build → **human signs** with offline keys → staged rollout (lab → opt-in canary → stable) → A/B automatic rollback.

Sources for the target-architecture claims: Anthropic, "Building effective agents" (https://www.anthropic.com/research/building-effective-agents); "Code execution with MCP" (https://www.anthropic.com/engineering/code-execution-with-mcp); Claude Code headless docs (https://code.claude.com/docs/en/headless); LineageOS infra changelog (https://www.lineageos.org/Changelog-21/); STS SDK (https://source.android.com/security/test/sts-sdk); agent PR security smells (https://arxiv.org/abs/2607.12428); SWE-bench patch security (https://arxiv.org/html/2507.02976v2); CI log triage (https://arxiv.org/html/2601.22264, https://dev.to/devtocash/build-a-ci-failure-triage-agent-auto-diagnose-failing-github-actions-runs-3b2o). Model prices from Anthropic's model table as of 2026-11-03.
