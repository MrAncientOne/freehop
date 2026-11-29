# Testing a candidate against stock

The verdict comes from the same checks run on the stock phone and on every candidate. There are four layers, cheapest first. A candidate is done when all four pass.

| Layer | Where | Who | What |
|---|---|---|---|
| Preflight | `intake` | tool | the image's patch level against the newest one that booted with this userdata (`spl`) |
| Passive facts | `snapshot.py`, `detectors.py` | tool | read-only adb: HALs, features, cameras, sensors, audio devices, display size and density, status bar and cutout frames, OEM overlay values, composition type, crash buffer, SELinux denials, dropbox crashes, vendor services that stopped running, validated networks, tethering types, emergency numbers, GNSS, input devices, volumes, encryption, SIM slots, MAC hashes |
| Active probes | `probes.py` | tool | short, reversible actions: the UI workload (janky %, p90, missed GPU/HWC frames), a Wi-Fi scan with bands, Bluetooth and NFC switch-on, camera open, hardware encoder, vibrator |
| Guided tests | `guided.py` | human + tool | calls, SMS, audio paths, camera lenses, GPS outdoors, NFC tap, MTP, tethering, fingerprint, sleep on battery, and more; only for hardware stock has |

The coverage map (`coverage/requirements/`, docs/coverage.md) ties every requirement to the checks that prove it, with sources: the LineageOS device support requirements, the phh/TrebleDroid wiki and issues, XDA threads, and the first A04e session. Automatic proofs come first, so guided tests are asked only for requirements nothing automatic proved.

## Running it

- `capture_baseline` takes two stock snapshots, passive and active. Behaviour facts (jank, missed frames, new denials or crashes, boot time) keep the worse of the two runs, and the stability check judges only the structural facts. `./rl snapshot <id> --label x --passive` skips the probes.
- The guided tests on stock are **optional but recommended**: `guided_next` with the stock label. A candidate failure counts as a regression unless the same test failed (or was `na`) on stock.
- `evaluate` runs the passive and active layers and returns the coverage status: what's proven, what regressed (with its lead) and what still needs a guided session.
- After the structural diff passes, run `guided_next` until it returns no next session. It gives **one session at a time**: tests that share a setup (one call covers earpiece, speaker, proximity and the outgoing call). Only tests that can still prove an unproven requirement are included. Tests adb can decide are recorded automatically, and a test whose prerequisite failed is recorded as `blocked`. Show the human the `setup` and each test's `steps` and `passes`, then record the whole session with `guided_record`. A fail needs a note saying what the human saw or heard.
- PWR-01 (deep sleep): `soak_start`, then the phone sits on battery with the screen off for at least an hour, then `soak_finish`. It reads the screen-off awake share from batterystats. USB keeps many phones awake, so this can't run plugged in.
- `coverage_status` is the verdict. `finish` refuses while the guarantee isn't met.

## Safety rules for probes and tests

- Probes restore what they change: screen timeout, radios they switched on, apps they opened. They write only `/data/local/tmp/freehop-*`.
- Nothing places calls, sends messages or dials emergency numbers. Emergency numbers are checked as a list; `tests/test_probes_guided` enforces that.
- MAC addresses are stored only as salted hashes, with the salt in untracked `work/`.

## Real hardware vs fixtures

Tests on fixtures and the fake phone show that parsers and logic work. They don't show that a detector reads a real phone correctly. `./rl coverage report` lists `checks_never_seen_on_real_hardware`. After a run on a real phone, `./rl coverage seen <job>` records every fact that parsed on that platform, and a human hardware verification records its checks (`coverage/real-evidence.json`). If a probe can't restore a phone setting, the next snapshot restores it first, and `status` reports it until then.

## When something slips through

When a regression is found that no layer caught (or the human had to point at it), add the requirement and its source to `coverage.py`, then the detector or guided test, then a test with the real output as a fixture (`tests/fixtures/`). Fix it only after that. This is rung 1 of the ladder in AGENTS.md, Generalise first.
