# Android distro: build plan

Plan date: 2026-11-29. Background: `research/gsi-quirk-catalog.md` (cited as §n).

**Current stage: proof of concept on one Galaxy A04e, with the AI agent as orchestrator.** See `ARCHITECTURE.md` for the proof-of-concept scope, the two pipelines (making the distro / using any distro) and how the proof of concept transitions into the target pipeline. The phases below describe the target build-out. In the proof of concept, the agent runs them in the order given in `ARCHITECTURE.md` §Proof of concept scope.

## Goal

A shared Android system image ("the base") that runs on any unlockable phone that launched with Android 13+, keeping that phone's stock vendor, kernel and firmware. Every feature should be at parity with the user's own stock phone, checked automatically. Per-phone work (quirk packages, last-mile device builds) is done by AI agents in an automated test loop. A user needs at most a printed page, a stand and a PC.

## Ground rules

1. **Reuse established projects and add as little as possible.** Our own code is glue, the per-phone data, and the few patches nobody else has.
2. **Verdicts come from the harness.** Pass/fail is computed by test tools from the device, never taken from an agent's summary.
3. **Agents never touch keys or the bootloader.** No access to signing keys. No lock/unlock, no `avb_custom_key`, no bootloader/radio flashing. Only phones on a list.
4. **A fix moves into the base only when a second phone needs it.** Until then it lives in that phone's package. Full per-device builds are the last mile. When a fix in our patch stack proves broadly useful, send it upstream (TrebleDroid, LineageOS, AOSP Gerrit). That shrinks the stack we rebase.
5. **Users extract OEM blobs from their own phone or OTA.** The project never redistributes them (§2, §6).

## Stack

| Layer | Use | We add |
|---|---|---|
| Base ROM | **Pluggable**: AOSP, LineageOS, or another AOSP-derived ROM's source, built as an ARM64 GSI target | — |
| Adaptation layer | **TrebleDroid** patch stack + `device_phh_treble` (§0), rebased onto the chosen base ROM | Our own patches on top (generalised signature trust, `SYSTEM_CAMERA` grant path, skip-mount change so our per-device product/system_ext layer mounts), kept as a patch stack per base ROM |
| Firmware intake | dumpyara, AOSP otatools (`lpunpack`, `unpack_bootimg`, `avbtool`, `simg2img`), REA for inspection | A script that produces a "device dossier" |
| Device config draft | aospdtgen, LineageOS extract-utils | Generated blob list (system-side only) |
| Shim analysis | REA (missing-method tracing, Frida), jadx, Ghidra, readelf/nm (§3) | — |
| Build / sign | AOSP build, `sign_target_files_apks`, `ota_from_target_files`, avbroot where relocking is supported | — |
| Lab | adb, fastboot/fastbootd, Mobly, uiautomator2, OboeTester, Camera ITS, CTS-on-GSI, uhubctl (§5) | Test cases, the Tier-0 snapshot/diff tool |
| Agent interface | Official MCP Python SDK, plus REA's own MCP server | `freehop` MCP server (~300–500 lines of wrappers) |
| Home kit | MTF Mapper, OpenCV ArUco, colour-checker detection (§5b, unverified) | Chart PDF, capture/compare app |

## Hardware to start

- **Build machine:** 600 GB+ NVMe and 32 GB RAM. 16 GB works with zram, a 64 GB swap file, `-j6..8` and `WITH_DEXPREOPT=false` for dev builds. Rent a 64 GB cloud VM for release builds.
- **Phone 1: Samsung Galaxy A04e** (owner's phone, test-only goal: how close to stock it gets). Expected: MediaTek SoC, launched on Android 12 and now on Android 14, so the vendor is at least an Android 12-level vendor (VNDK v31/v32 era). Confirm the SoC, model number, ABI and vendor API level from the Phase 1 dossier. Consequences:
  - Unlocking trips Knox permanently.
  - Samsung doesn't support relocking with a custom key, so the phone stays in orange state.
  - No official LineageOS tree, so there is no ground-truth oracle. Use TrebleDroid's Samsung/MTK quirks as the reference instead.
  - Super partition and storage are small, so a system-image size check comes first.
  - Flashing: the owner reports fastboot is available. Confirm whether that is recovery fastbootd (expected on Samsung). vbmeta still goes through Odin/Heimdall.
- **Later reference phone: a Pixel**, for the LineageOS oracle and the custom-key relocking path.
- **Phone 2 (Phase 6):** a Qualcomm non-Pixel with an official LineageOS tree (Xiaomi, Motorola or OnePlus).
- **Phone 3 (Phase 6):** a non-US Samsung on Exynos. It covers the Samsung install path and Exynos calling (IMS).
- A powered USB hub that uhubctl supports (per-port power), and one spare SIM with VoLTE.

## Phases

Each phase ends with a check the harness can run. Don't start the next phase until it passes.

### Phase 0: baseline build

- The A04e is already unlocked with fastbootd installed. The baseline needs a **stock system**, not stock userdata, so: download the full stock firmware for the build whose vendor we keep, flash it with Odin (the bootloader stays unlocked), capture the stock Tier-0 baseline (Phase 2 tool, or a raw `dumpsys`/`getprop` dump if the tool isn't ready), and keep the firmware archive. Then move on to the GSI.
- Sync AOSP + TrebleDroid at their current branch. Build the unmodified TrebleDroid ARM64 GSI.
- Boot it on Cuttlefish, then flash it to phone 1 via fastbootd. Record build time and peak RAM.
- **Exit:** the vanilla build boots on phone 1. Build numbers are recorded in `docs/build-host.md`.

### Phase 1: firmware intake → device dossier

- Script: full OTA or factory image → dumpyara/otatools → `dossier.json`, containing:
  - partitions and sizes, vendor API / FCM level, VINTF manifests
  - the list of HAL instances, key props, SELinux policy version
  - the system-side blob set from `product`/`system_ext`/`system`, with the signing certificate of each APK
- REA is used for inspection and to confirm the tooling's output.
- **Exit:** on phone 1's firmware, the dossier is complete, and a human has reviewed it against the extracted tree. On a Pixel, check it against LineageOS's `proprietary-files.txt` (minus the vendor lines).

### Phase 2: Tier-0 structural snapshot and diff

- Tool: an adb-only snapshot (no root):
  - `dumpsys media.camera`, `sensorservice`, IMS registration state, audio devices, `display`/SurfaceFlinger modes
  - fingerprint sensor type, `getprop`, the package list, `cmd vibrator` capabilities
- A diff tool with a per-field tolerance and a list of known exceptions.
- Capture stock on phone 1 **before** it's unlocked again. Reflash stock to get a baseline if needed.
- **Exit:** stock vs vanilla GSI on phone 1 produces a diff that lists the known gaps (§1: e.g. IMS, camera extensions, carrier settings) with no false alarms on a stock-vs-stock rerun.

This diff is the oracle for everything after it, so it comes before any agent work.

### Phase 3: per-device package format + base patches

- **Package format:**
  - RROs keyed by vendor fingerprint (the TrebleDroid `requiredSystemPropertyName` pattern)
  - a preset props file (the `treble_presets` pattern)
  - a `blobs.txt` manifest that the installer fills from the user's dump
  - optional shims
- **Base patch 1: signature trust.** Generalise TrebleDroid's trusted-cert patch (a4b66a0c6c) to read a per-device list of OEM certificates from the package, trusted only for those blobs.
- **Base patch 2: camera.** A privapp-permissions grant of `SYSTEM_CAMERA` to the carried-over OEM camera app under its original package name. Use per-device GSI-detection props where a vendor HAL hides lenses (§1b).
- Carry the IMS app, camera extension jar, CarrierSettings and the eSIM app for phone 1.
- **Exit:** phone 1's Tier-0 diff against stock is empty except for documented hard walls (§4).

### Phase 4: lab runner + `freehop` MCP server

- MCP tools:
  - `inventory`, `diff`, `build`, `flash`, `run`, `artifacts`, `restore_stock`
  - `snapshot` (Tier 0)
- Runner:
  - Mobly test cases: data with Wi-Fi off, VoLTE registration, a call to a programmable number, OboeTester `data_paths`
  - Camera ITS subset, CTS-on-GSI subset
  - uhubctl reset when a phone hangs, then restore stock
- Guardrails enforced in code: a serial allowlist, the partition allowlist (`system`, `system_ext`, `product`, `vbmeta_system`), and no key access.
- **Exit:** a 24 h unattended run on phone 1 (repeated build → flash → test) completes and recovers automatically from a deliberately broken boot.

### Phase 5: agent loop

- Loop: dossier + Tier-0 diff + failing test → agent patch (overlay, preset, blob entry, shim) → build → flash → test.
- Each feature gets a retry budget. When it runs out, the feature is flagged "needs human".
- Each change is tagged as package-local or base, following rule 4.
- **Exit:** seeded regressions on phone 1 (delete an overlay, drop the IMS blob, break a shim) are each restored by the agent with no human input. Results are recorded by the harness.

### Phase 6: phones 2 and 3

- Phone 2 (Qualcomm): the full loop, starting from the dossier only. Compare the agent's package against the LineageOS tree afterwards.
- Phone 3 (Samsung Exynos):
  - Install path: patched stock recovery to enable fastbootd (the phh A51 technique, §1i), flashed with Odin/Heimdall. This path is unverified (§6) and has to be checked first.
  - IMS: the user's own Shannon IMS blob + base patch 1. Measure Floss IMS as the open fallback.
- **Exit:** both phones pass Tier 0 except documented walls. Count how many fixes moved into the base: this is the "generalisation" metric.

### Phase 7: home kit (Tier 1 / 1b)

- Chart PDF: ArUco markers, slanted edges, gray ramp, colour patches.
- PC capture script through the OEM camera app, every lens and mode, with lux logged from the ambient light sensor.
- Metrics: MTF, noise, ΔE, video fps and resolution, shutter lag.
- Audio:
  - PC-mic sweep
  - Bluetooth A2DP sink recording
  - accelerometer-based haptics check
  - `dumpsys display` brightness steps
- Guided checks: proximity, fingerprint, buttons, one call to the project echo number.
- **Exit:** on phones 1–3 in a home setting, the kit detects seeded camera and audio regressions (extension jar removed, one mic path broken) and passes stock-vs-stock reruns.

### Phase 8: installer, updates, compatibility list

- PC installer:
  - stock baseline (Tier 0 + home kit) before unlock
  - unlock guidance per manufacturer
  - blob extraction from the user's phone
  - flash, then the post-install diff
- Distro OTAs: signed `update_engine` payloads. Relocking with a custom key where supported (avbroot), orange state otherwise.
- Release cadence: rebase on AOSP drops (twice a year per §1i, to be confirmed). Plan monthly security patches (open question, §6).
- Opt-in anonymous result reporting → a public list per model+firmware ("lab-verified" / "verified by N users" / "structural only").
- **Exit:** a fresh user path on a second phone 1-class device, from the stock phone to a verified install, with no manual steps beyond the guided ones.

### Phase 9: scale

- New models start from the dossier and the agent loop. Lab phones are only needed for the popular models.
- User-reported failures become agent tasks with the diff attached.

## MCP server (built 2026-11-29; end goal for maintainers and consumers)

The pipeline is exposed as an MCP server with a few coarse **stage tools** (`freehop/mcp_server.py` over `freehop/stages.py`; details in `docs/mcp.md`). The `./rl` CLI calls the same stage functions.

- **Why:**
  - Context shrinks: steps that need no judgement run inside a stage, and the agent gets a short summary with paths.
  - The guardrails become a boundary in run mode: MCP tools only, no shell.
  - The stages are the units the future deterministic orchestrator will call, so the transition swaps the caller, not the tools.
- **Two profiles:**
  - `consumer` (Pipeline 2): `status`, `intake`, `capture_baseline`, `prepare`, `decide`, `deploy`, `wait`, `evaluate`, `record_outcome`, `read_artifact`, `human`, `finish`
  - `maintainer` (Pipeline 1): consumer tools plus `investigate`, `change`, `search_refs`, `refs_fetch`, `propose_rule`
- **Long steps:** `deploy` runs in the background and returns at once. `wait` blocks until it finishes, and waiting costs no tokens. In Claude Code, `./rl deploy` can instead run as a background command that wakes the agent when it exits.
- **State:** compaction keeps the high-level idea. The job files are the source of truth, and `status(job)` restores the exact state in a few lines after compaction, restarts or usage-limit stops.
- **Modes:** dev mode (shell + MCP) while the tools meet real phones. Run mode (MCP only) for unattended runs.
- **Next:**
  - Exercise it on the A04e.
  - Persist deploy workers across server restarts (today `wait` reports `lost`).
  - Async-friendly `prepare` for long injections.
  - A consumer-facing installer that drives the consumer profile.
  - The catalog (rules, packages) published by maintainers and consumed by consumers.

## Decisions to confirm

- **Base: TrebleDroid's tree (recommended) vs plain AOSP + our own patches.** TrebleDroid already has the quirk mechanisms (§0), but we'd track its forks.
- **Phone 1 model**, and whether to buy phones 2 and 3 now or after Phase 5.
- **Echo test number provider: deferred.** Not needed for the A04e test. Phase 4 covers calls with VoLTE registration plus a manual call.
- **Base ROMs to support first:** AOSP/TrebleDroid, then LineageOS (it already builds GSI targets with TrebleDroid patches in community builds; unverified). GrapheneOS is Pixel-hardware-dependent: it can be a source of patches, not a base for other phones.
- **Distro name.**

## Signing keys

- Generate our own keys for every slot: release/platform/shared/media/networkstack APK keys, the AVB key and the OTA key. Never ship AOSP test-keys: they are public.
- Keys never live on the build machine and are never reachable by agents. Builds produce unsigned target-files. Signing is a separate step on an offline machine or a VM with no network (`sign_target_files_apks`, `ota_from_target_files`).
- Keys are passphrase-encrypted (AOSP `make_key` + password file at signing time). Later, move to a hardware token/HSM through avbtool's `--signing_helper` and apksigner's PKCS#11 support.
- Keep two encrypted offline backups in separate places. A lost key means no more updates for installed users.
- Publish the public-key fingerprints. Use rollback indexes in vbmeta so old builds can't be reinstalled over new ones.

## Security patches

- Two patch levels: system (`ro.build.version.security_patch`, ours) and vendor (`ro.vendor.build.security_patch`: kernel, firmware, modem, TEE). Only the OEM can patch the vendor level.
- System: Google publishes monthly bulletins, with AOSP patches within 48 h of publication. Partners get them at least a month earlier. Cherry-pick into each base ROM's branch monthly; apply full rebases at AOSP source drops.
- Vendor: when Samsung ships a new stock firmware, extract and flash its vendor/boot/firmware partitions while keeping our system. After the OEM's end of support, the vendor level stays frozen.
- Never let the reported security patch level go backwards. The TEE binds keys to it, and a downgrade breaks keystore (§1h `fixSPL`).

### EOL hardening profile (base feature)

Turns on automatically when the vendor patch level is older than a threshold or the model is on an OEM end-of-life list. The threat left on such phones is radio-range (modem, Wi-Fi, Bluetooth firmware), so the defaults narrow the radio attack surface:
- **2G off by default** through Android's allow-2G control (needs Radio HAL 1.6+ and carrier config not hiding it), **only when IMS/VoLTE is registered**, checked by the Tier-0 snapshot. Without VoLTE, calls fall back to 2G/3G, and disabling 2G would break calling. Emergency calls stay allowed.
- **Wi-Fi and Bluetooth idle timeouts**, porting GrapheneOS's patches.
- **NFC off by default** where the phone has it.
- **First-boot security card**: shows the vendor patch age honestly and recommends end-to-end messaging (Signal etc.). It is not forced: Signal has no SMS role, and messaging is the user's choice.
- Settings shows both patch levels separately (system: current, vendor: frozen at date X).

## Risks

| Risk | Mitigation |
|---|---|
| Blob licensing | User-side extraction only (rule 5) |
| Exynos/Tensor VoLTE without a usable blob | Measure Floss IMS in Phase 6. Label the phone "data/calls without VoLTE" if it fails |
| Samsung install path is unverified | Check it first in Phase 6, before investing in phone 3 |
| Monthly security patches between AOSP drops | Open question. Decide before Phase 8 |
| Home lighting noise | Lux matching, relative metrics, multi-user averaging (§5b) |
| 16 GB build host OOM | Swap + job limits + rented VM for release builds |
