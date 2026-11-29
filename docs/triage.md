# Triage

Each entry starts from a symptom and gives the first evidence to collect plus **leads**: where the answer usually is. A lead is a place to look, not a fact. Confirm every lead in `refs/`, the dossier or the device before acting on it (AGENTS.md, Evidence).

Always start with `./rl logs collect <id> --label <regression>` (or `logs boot` for boot problems), then read the `SIGNATURES.md` it writes. It's the deduplicated short list. Open the raw log only around a signature's line number.

Search the references like this:
```
grep -rn "<prop or keyword>" refs/device_phh_treble refs/treble_app refs/treble_presets
grep -rln "<model or codename>" refs/vendor_hardware_overlay refs/treble_experimentations.wiki
grep -n "<keyword>" research/gsi-quirk-catalog.md
```

## No boot / boot loop

- **Evidence:**
  - the `logs boot` capture: `native_crash`, `init_service`, `vintf` and `linker` signatures from the first adb session
  - `sys.boot.reason`
  - whether adb ever came up
- **Leads:**
  - Verified boot not disabled: the phone shows a verification error or returns to download mode. On Samsung, `download-flash vbmeta --source vbmeta-off`, with a decision. Elsewhere, a human step.
  - Vendor/framework incompatibility: `vintf` signatures. Compare the image's Android version with the dossier's vendor API level (research catalog §1i).
  - Userdata from a different system: wipe (decision first).
  - Keystore/SPL mismatch: `keystore` signatures (catalog §1h, `fixSPL`).
- **Done when** the cause is named with a log line, or three attempts are used.

## Telephony / data lost (`voice_reg`, `data_reg`)

- **Evidence:** `logs collect`, then the `service_missing` and `hal_died` signatures for radio. Also: are the dossier's radio HALs present in the candidate's `hals`?
- **Leads:** the catalog's §1a telephony rows. OEM radio extensions (Samsung `ISehRadio`) need TrebleDroid framework support, so check the image type.

## IMS / VoLTE lost (`ims_registered`, `android.hardware.telephony.ims`)

- **Evidence:**
  - the dossier `candidates.ims` (which IMS APK stock uses, and its cert)
  - the candidate's IMS HAL instances
  - `ims` and `permission` signatures
- **Leads:**
  - catalog §1a for the SoC (MediaTek: TrebleDroid's MTK IMS path)
  - the IMS app is system-side: carry the user's own APK through `firmware:` in the package
  - a platform-signature requirement is a framework patch (catalog §0/§1a trusted-cert) and a wall for data-only images
- Disabling 2G without working IMS breaks calls. Leave that for after IMS works.

## Camera lenses missing (`camera_ids`, `camera_count`)

- **Evidence:** the camera dump in raw snapshots (stock vs candidate), and `camera` signatures.
- **Leads:**
  - `SYSTEM_CAMERA` permission for the camera app (catalog §1b)
  - vendor HALs that hide aux lenses on GSIs (catalog §1b: `vendor.gsi.test`, `ro.vendor.gsi.build.flavor`, OEM package checks)
  - the OEM camera app as a carried blob under its original package name

## Audio devices missing (`audio_devices`)

- **Leads:** audio policy config differences (catalog §1e), TrebleDroid's `sysbta` for Bluetooth audio, `persist.sys.phh.*` audio props (grep `refs/device_phh_treble`).

## Stock resource values differ (`resource_values`): display, cutout, status bar, brightness, telephony config

The dossier lists every resource the stock firmware's own overlays set (`overlay_keys`, via aapt2). The snapshot resolves each one on the phone, and the diff reports each value the GSI resolves differently.
- **Fix (generic):** `stock_value_overlays` (`./rl overlay from-diff <id>`) writes static RROs that restore the stock values. Then `change` with `add_overlays` and `scope: generic`, `./rl overlay build`, prepare, deploy.
- If `overlay_keys` is empty, aapt2 was missing when the dossier was built: `./rl tools fetch build-tools`, then rebuild the dossier.
- Array resources (brightness curves) aren't resolvable with `cmd overlay lookup`. If brightness still differs after the generated overlay, widen the detector first (AGENTS.md, Generalise first).

## Display modes (`display_modes`, `hdr_types`)

- **Leads:** vendor display HAL and composer. Look for refresh-rate and HDR properties in `refs/device_phh_treble` and the catalog §1d.

## Sensors, fingerprint, vibrator

- **Leads:** catalog §1c/§1g rows for the OEM. Samsung sensor and fingerprint quirks are framework patches (TrebleDroid props like `persist.sys.phh.samsung_sensors`, `persist.sys.phh.fod.samsung`), so they work only on TrebleDroid-type images.

## Missing classes or methods in an OEM app (`missing_class_or_method`)

The carried OEM app (IMS, camera) calls framework APIs that the GSI lacks.
- **Evidence:** the signature's class and method name, and the stock APK under `work/firmware/<id>/extracted/`.
- **Leads:** decompile the stock APK with REA (docs/install.md, REA) and list its references to the missing class. That list is the shim surface. Check whether the class lives in an OEM framework jar in the dossier (`apps` and `permission_files` show what stock ships).
- A shim is code: on a data-only image this is a wall. Record it with the class list as evidence, so a Pipeline 1 build can supply the shim later.

## SELinux denials

Record them, then find the mismatch they point at: a vendor service with no matching system policy. Adding allow rules or permissive domains is outside this tool's reach by design. When a denial blocks a feature, the feature is a wall for this image, and the evidence goes in the report.

## When nothing in the logs explains it

Diff the raw snapshot file for that fact (`work/snapshots/<id>/<label>-*/<key>.txt`) between stock and candidate, and compare the dossier's files for that subsystem with what the image ships. Write down what you checked, even when it found nothing. The next session reads it.

## Behaviour and stability facts

| Fact | What it means | Leads |
|---|---|---|
| `init_services` not_running | a vendor service that runs on stock is stopped or restarting | `investigate`: crash log and `hal_died`/`linker` signatures. A missing library is usually a VNDK/APEX version gap (catalog §1i) |
| `crashing_processes` / `dropbox_crashes` new | a process crashes only on the candidate | the crash buffer in the raw snapshot. SystemUI crashes with Bluetooth media: phh wiki "Show media recommendations" |
| `avc_denials` new | SELinux denies something stock allowed | the signature names source and target types. Look for a TrebleDroid sepolicy fix before an exception |
| `client_composition_active` appeared, `ui_*` / `sf_*_missed_delta` worse | all layers on the GPU, missed frames | A04e session: TrebleDroid's GL backpressure toggle made it worse there. Compare HWC composer HAL version and `gles_renderer`; refresh-rate and backpressure props in catalog §1d |
| `inset_frames` / `resource_values` differ | status bar or cutout misplaced | `stock_value_overlays` (generic) |
| `validated_transports` lost | connected without internet | `settings get global restricted_networking_mode` (phh wiki); BPF on old kernels (TrebleDroid #228, #239) |
| `sim_states` lost, `voice_reg` lost | SIM slot or radio down | MTK: EAIC rewrite (TrebleDroid #200); radio log `logcat -b radio` |
| `wifi_scan_count` lost, `wifi_bands_seen` missing 5 | Wi-Fi radio or band overlay | `config_wifi_dual_band_support`, `persist.sys.overlay.wifi5g` (catalog §1f) |
| `camera_opened_ids` missing | the default camera app can't open a lens | catalog §1b (aux cameras, SYSTEM_CAMERA) |
| `hw_encoder_ok` lost | MediaCodec hardware encoder fails | `hals` for media.c2 / omx; linker signatures |

## Log signatures that name the cause

- `patchlevel_rollback` and `data_unlock_failed` together: the candidate reports an older patch level than the keys on userdata. Pick a GSI with a newer `security_patch` (intake's `spl` check says which), or record a wipe decision. Never retry the same image without one of the two.
- `boot_failure` with `HASH_MISMATCH`: vbmeta verification isn't disabled (Samsung: `download-flash vbmeta --source vbmeta-off`).
