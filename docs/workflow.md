# Workflow: the proof-of-concept loop

With the MCP server, each step below maps to one stage tool (docs/mcp.md): baseline → `capture_baseline`; dossier/image → `intake`; package/inject → `change` + `prepare`; flash/boot → `decide` + `deploy` + `wait`; snapshot/diff → `evaluate`; triage → `investigate`; report → `finish`. The **done when** criteria are the same either way.

Each section is one job `step`. When a step's **done when** holds, run `./rl job step <job> <next> --note "<what happened, with artifact paths>"`. A human step can interrupt anything: `./rl human` exits 3, and you stop.

## setup

- `./rl doctor` is ok. `./rl refs` has cloned the reference sources (`refs/VERSIONS.txt` exists).
- `devices/<id>/NOTES.md` exists. Create it with what you know about the phone, each line citing its evidence.

**Done when** doctor is ok, refs are present, and the job has a device and an image path (`./rl job set <job> image <path>`, the human's choice).

## baseline

The baseline is a snapshot of the **stock** system, taken by the same tool as every candidate.

Build the dossier (next section) **before** the baseline. The snapshot resolves every resource the stock overlays set (`overlay_keys`), and without the dossier those values are missing from the baseline. `capture_baseline` refuses until the dossier has them.

1. If `devices/<id>/snapshots/stock-*.json` exists, reuse it. Check that its `identity` vendor fingerprint matches the firmware you will keep.
2. Otherwise the phone must run stock. Write a human step:
   - flash the full stock firmware for this phone with Odin (name the firmware build you need)
   - finish setup, enable USB debugging, and authorise this computer
   - if the stock flash removed their fastbootd-capable recovery, reinstall it the way they did before
3. Once the phone runs stock: `./rl snapshot <id> --label stock-<build>`. Then take a second one with `--label stock-<build>-b` and run `./rl diff <id> stock-<build> stock-<build>-b`. The verdict must be PASS. If it isn't, the extractor is flaky: fix it (AGENTS.md, Changing the tools) before going on.
4. Note every fact listed under `unknown_facts` in NOTES.md. An unknown fact is not compared.

**Done when** a stock snapshot exists and stock-vs-stock passes.

## No stock baseline yet

Without a stock snapshot, `evaluate` falls back to the stock **firmware** as the reference (`freehop/nobaseline.py`). That needs the dossier (intake with the stock firmware):
- **Static comparison:** the HALs the vendor declares, the features stock declares, and the values the stock overlay APKs set, written as the pseudo-snapshot `stock-static`.
- **Candidate-only checks:**
  - SELinux not enforcing
  - crashing processes, and vendor services stopped or restarting
  - system-level crashes, and SELinux denials
  - no network with internet
  - a SIM not READY, GPU-only composition
  - unknown facts

Everything it reports is a **suspect** (inferred), never a regression, and the verdict is `NO-BASELINE`, never PASS. `coverage_status` says the guarantee is "not available". `investigate`, `guided_next` and `finish` still work: the guided plan uses what the firmware declares plus what the candidate shows. Capture the stock baseline later to turn suspects into a verdict.

You can also work **without any verdict**, using `snapshot`, `investigate`, the logs and the guided steps by hand. Report what you observed, and don't present it as parity.

## guided tests on stock (optional, recommended)

With stock still on the phone, run `guided_next <job>` (label: the baseline) until done. Each candidate failure is then compared with what stock really did. docs/testing.md has the layers.

## dossier

1. The human provides the stock firmware archive (for Samsung, the zip with `AP_*.tar.md5`). Put it under `firmware/` (untracked).
2. `./rl firmware extract <id> <path>`, then `./rl firmware dossier <id>`.
   Extraction handles Odin tarballs (`AP_*.tar.md5`, lz4), zips, raw or sparse images and `super`. Full OTA zips and bare `payload.bin` go through `payload-dumper-go` (`./rl tools fetch payload-dumper-go`). Incremental OTAs need a base image, so ask the human for a full OTA or factory image. With `avbtool` fetched, the dossier's `avb` key summarises vbmeta (flags, chained partitions). Cite it when deciding whether vbmeta needs a human step.
3. Read `devices/<id>/dossier.json`: platform, vendor API level, VNDK version, HAL list, and the `candidates` for IMS, camera and carrier apps. Write the key facts into NOTES.md with paths.

**Done when** the dossier exists and NOTES.md records platform, vendor API level and the candidate system-side blobs.

## image

`./rl image classify <image>`. Record the `type` and its evidence in NOTES.md.

- `trebledroid`: the full quirk path is available.
- `aosp-gsi`, `unknown-system-image`: data only. List the framework-level quirks this rules out.
- `not-gsi`: stop and tell the human why. They choose another image.

Check the image's Android version against the vendor API level from the dossier (research catalog §1i, compatibility window). Write the result down.

**Done when** the classification and the version check are in NOTES.md.

## package

1. `./rl rules apply <id>` writes `package/rules-applied.json` from `rules/`.
2. Add anything else the first boot needs to `devices/<id>/package/manifest.json` (docs/package-format.md). For the first boot, keep the package minimal: an empty package is a valid first attempt, and it tells you what the bare GSI does.

**Done when** the package validates (`./rl inject` will refuse a bad one) and a `package-change` decision records what it contains.

## inject

`./rl inject <job> <image>`. The output image path is in the result and in `jobs/<job>/injections/`.

**Done when** inject succeeds (it verifies labels and runs `e2fsck -fn`). For an EROFS image, inject refuses: record a decision. Options are flashing the image unmodified (empty package), asking the human for an ext4 build of the same GSI, or extending the tool.

## Samsung: recovery with fastbootd

`deploy` needs fastbootd. Many Samsung stock recoveries lack it. If `./rl reboot <id> fastboot` doesn't reach fastbootd, the tools install a recovery that has it:
1. `download-check <job>`: enters download mode from adb and reads the partition table. If Heimdall can't talk to this bootloader, that's the one case for an Odin human step.
2. The owner picks the recovery (the official TWRP for the device on twrp.me, for example). Copy its URL and the sha256 from the publisher's page into the source, and record a `download-flash` decision.
3. `download-flash <job> recovery --source published --url ... --sha256 ... --decision <id>`. The stock recovery stays as the rollback.
4. Show the human the button press in HUMAN.md (boot straight into the new recovery, so stock doesn't restore its own). After `human-done`, run `download-verify <job>`. It checks `ro.twrp.version` and that fastbootd answers with the allowlisted product.

## flash

1. `./rl where <id>`. If the phone isn't in fastbootd, run `./rl reboot <id> fastboot` (from Android or recovery).
2. vbmeta verification must already be disabled on this phone. If NOTES.md has no evidence for that: on Samsung, `download-check`, then a `download-flash` decision and `download-flash vbmeta --source vbmeta-off`. Elsewhere, it's a human step.
3. `./rl decide <job> --action flash ...` → `./rl flash <job> system <injected image> --decision <id>`.
4. When switching to a different GSI, or from stock: `./rl decide ... --action wipe` → `./rl wipe <job> --decision <id>`.
5. `./rl reboot <id> system`.

**Done when** the flash succeeded and the phone is rebooting.

## boot

`./rl wait-boot <id> --timeout 900`.
- `booted` → snapshot.
- `bootloop` or `timeout` → `./rl logs boot <id> --seconds 300` while it loops, then triage (docs/triage.md, "No boot").

**Done when** booted, or a boot failure has a log capture and a triage decision.

## snapshot

`./rl snapshot <id> --label cand-<n>`, where `<n>` increases per attempt. Then `./rl job set <job> candidate cand-<n>`.

## diff

`./rl diff <id> <baseline> cand-<n>`. Exit 0 is PASS, exit 4 is FAIL. The written file lists each regression.

**Done when** the diff has run and its outcome is recorded against the decision that produced this candidate (`./rl outcome`).

## triage

Work regressions in this order: boot stability, telephony and data, IMS, audio, display, camera, sensors, fingerprint, the rest. For each one, follow docs/triage.md:
- collect logs
- find the cause with evidence
- decide one change
- loop back to package → inject → flash → boot → snapshot → diff

A regression is closed when either:
- the diff no longer shows it, or
- it's a documented **wall** in `diff-exceptions.json`: a reason plus evidence, such as a hardware fuse, a missing framework patch on a data-only image, or an OEM-only service.

Needing framework code (Pipeline 1) is a wall *for this image*. Record it with the patch it would need, cited from `refs/`.

**Done when** every regression is closed or has used its three attempts with a give-up decision.

## guided tests on the candidate

After `evaluate` passes, run `guided_next` one test at a time and record each result with `guided_record`. Tests that adb can decide are recorded for you. PWR-01 needs `soak_start`, an hour on battery with the screen off, then `soak_finish`. `finish` refuses while guided tests regress.

## report

1. `./rl report <job>` writes `jobs/<job>/REPORT.md`.
2. Below the generated part, add per feature: works, partial or wall, with the evidence path, and what transferred into `rules/`.
3. Promote decisions that repeated with the same inputs and passing outcomes into rules (docs/rules.md, status `proposed`).
4. Commit.

**Done when** REPORT.md covers every regression from the first diff, and the step is `done`.
