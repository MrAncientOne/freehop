# Test fixtures

`a04e/` is real output from a Samsung Galaxy A04e (SM-A042F, MT6765) running TrebleDroid AOSP 15, captured in the first session (2026-11-29). It has no serials, IMEIs or MAC addresses.

- `sf-settings-client.txt`: `dumpsys SurfaceFlinger` excerpt. Every layer uses CLIENT composition; GPU missed frame count 1567.
- `gfxinfo-systemui.txt`: `dumpsys gfxinfo com.android.systemui` after shade cycles; janky 47.43%.
- `keymint-spl-boot.txt`: kernel log of the boot that couldn't unlock /data. The keys on userdata were bound to os_patchlevel 202504, the GSI reported 202503, and init rebooted into recovery (init_user0_failed).

- `aapt2-frameworkresoverlay.txt`: `aapt2 dump resources` of the stock MediaTek framework overlay (A042FXXSBEYD1). It's the source of the static overlay values used without a stock snapshot.

Fixtures written inline in the tests follow AOSP's printed formats and are marked `synthetic`. When a real phone prints something they don't parse, add that real output here and make the parser handle both (AGENTS.md, Changing the tools).
