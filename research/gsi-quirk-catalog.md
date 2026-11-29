# GSI quirk catalog: shared GSI plus per-device quirk packages

Research date: 2026-11-28. Scope: unlockable phones that launched with Android 13+. Stock vendor, kernel and firmware are kept, and the distro ships a single AOSP-based system image with per-device quirk packages.

**How to read this.** Every claim carries a source link. The primary sources are TrebleDroid source (read from tarballs of `device_phh_treble@android-16.0`, `treble_app@master`, `vendor_hardware_overlay@pie`, `vendor_interfaces@android-16.0`, `treble_presets@master`, plus the commit lists of TrebleDroid's AOSP forks at `android-16.0.0_r2-td`), AOSP (`source.android.com`, `android.googlesource.com` main), LineageOS (`android_frameworks_base`, `android_tools_extract-utils`, `android_packages_apps_Aperture` and real device trees), GrapheneOS docs, and REA docs. Secondary sources (XDA, forums, blogs, Wikipedia) are labelled **[secondary]**. Anything I could not check is marked **unverified**. Short commit SHAs are TrebleDroid fork commits; their URLs are `https://github.com/TrebleDroid/<repo>/commit/<sha>`.

Abbreviations: TD = TrebleDroid/phh. LOS = LineageOS. RRO = runtime resource overlay. FCM = framework compatibility matrix.

---

## Design-changing findings (summary)

1. **"Keep stock vendor" keeps only half the device software.** The GSI skips mounting `/product` and `/system_ext` (gsi_skip_mount.cfg). The OEM IMS APKs, camera extension jars, carrier apps and OEM framework jars live there (Pixel 7 and Xiaomi SM8450 blob lists, §1a/§1b). The per-device package must therefore include a **system-side blob set taken from the user's own dump**: in effect a LineageOS `proprietary-files.txt` without the vendor lines.
2. **Carrying OEM privileged APKs needs a signature mechanism.** IMS runs as `android.uid.system`. TrebleDroid hard-codes one trusted certificate that gets platform `seInfo` (a4b66a0c6c). The distro needs a generalised version that trusts the OEM's own certificate for that device's blobs.
3. **VoLTE on Exynos, Tensor and Unisoc has no redistributable path** except the experimental Floss IMS. Qualcomm and MediaTek are covered by IMS APKs that TrebleDroid hosts and appears to re-sign, with provenance unverified.
4. **Camera: AOSP's own `SYSTEM_CAMERA` permission is a lens-hiding mechanism.** TrebleDroid's fix exposes every camera to every app. The cleaner design keeps the OEM camera app as a priv-app and grants it `SYSTEM_CAMERA`. Vendor HALs that detect a GSI (`vendor.gsi.test`, `ro.vendor.gsi.build.flavor`, Agold `setNotGsi`) need a per-device property table found by testing in the lab.
5. **Compatibility window:** 7 FCM levels from 202404, and VNDK was removed in A15. Plan for two vendor generations: A13/A14 vendors that need VNDK APEX v33/v34, and A15+ vendors that don't.
6. **Testing:** Camera ITS, CTS-on-GSI and OboeTester can be scripted for stock-vs-distro diffs. OEM camera-app quality, VoLTE on real carriers, fingerprint and brightness have no off-the-shelf parity tool (§5).

---

## 0. Mechanisms TD uses (this is the quirk-package model you want to generalise)

| Mechanism | What it is | Source |
|---|---|---|
| **Fingerprint-matched static RROs** | About 450 overlay APKs. Each has `android:requiredSystemPropertyName` set to `ro.vendor.build.fingerprint` (most common), `ro.product.vendor.device`, `ro.boot.prjname`, `ro.hw.oemName` or `ro.boot.hardware.sku`, with glob values such as `+*samsung/a03nnxx*`. TD patched the framework to re-implement fnmatch for RRO matching (310841897b). The most frequently overlaid keys are `status_bar_height*`, `config_screenBrightnessSettingMinimum`, `config_autoBrightnessLevels`, `config_autoBrightnessLcdBacklightValues`, `config_mainBuiltInDisplayCutout`, `config_useDevInputEventForAudioJack`, `config_device_volte_available`, `config_device_wfc_ims_available` and `config_wifi_dual_band_support`. | https://github.com/TrebleDroid/vendor_hardware_overlay/tree/pie (e.g. `Samsung/A03/AndroidManifest.xml`); https://github.com/TrebleDroid/platform_frameworks_base/commit/310841897b |
| **Boot-time shell quirks** | `rw-system.sh` is 1,265 lines. It has about 98 conditionals on vendor fingerprint or device properties and 39 `mount -o bind` overrides of vendor files. It sets properties, bind-mounts patched copies of vendor files (audio policy, keylayouts, keymaster libs) and fakes props. | https://github.com/TrebleDroid/device_phh_treble/blob/android-16.0/rw-system.sh |
| **`persist.sys.phh.*` toggles + framework patches** | Roughly 60 `persist.sys.phh.*` properties gate code that TD patched into frameworks/base, frameworks/av, frameworks/native, system/core, Bluetooth, Wi-Fi and telephony. Users or presets flip them from the "Treble Settings" app (`me.phh.treble.app`). | https://github.com/TrebleDroid/treble_app/tree/master/app/src/main/java/me/phh/treble/app |
| **Runtime HAL probing** | The app asks `hwservicemanager`/`servicemanager` which vendor HAL instances exist (for example `vendor.qti.hardware.radio.ims.IImsRadio/<slot>`) and selects overlays or downloads from the answer. This is SoC-generic detection, not per-device. | https://github.com/TrebleDroid/treble_app/blob/master/app/src/main/java/me/phh/treble/app/Ims.kt#L65-L104 |
| **Presets (per-device data)** | `infos.json` holds about 60 entries of the form `{match_property: "vendor_fp", match_value: "realme/RMX3081.*", preferences: {key_…: true}}`. They are applied automatically "as soon as they get WiFi". | https://github.com/TrebleDroid/treble_presets/blob/master/infos.json, README in same repo |
| **OEM HAL interface definitions on the system side** | `vendor_interfaces` builds system-side client stubs for `vendor.samsung.hardware.{biometrics,camera,light,radio,sysinput,wifi,miscpower,…}`, `vendor.xiaomi.hardware.{fingerprintextension,displayfeature,motor,touchfeature}`, `vendor.oplus.*`, `vendor.mediatek.*`, `vendor.qti.*`, `vendor.sprd.*`, `vendor.huawei.*`, `vendor.semc/somc.*` and others. | https://github.com/TrebleDroid/vendor_interfaces/tree/android-16.0 |
| **Small native helpers** | `cmds/` contains helpers such as `sec-camera-list`, `sec-ril`, `xiaomi-fp`, `xiaomi-touch`, `xiaomi-display-feature`, `oplus-alert-slider`, `goodix-fp`, `mtk-power`, `lightsctl-sec/-seh/-huawei` and `re-libged_sys`. | https://github.com/TrebleDroid/device_phh_treble/tree/android-16.0/cmds |
| **Own OTA** | `phh-ota` creates `system_otaphh_{a,b}` libfiemap images on /data via `IImageManager::Open("phh")` and writes the active slot to `/metadata/phh/img`. The updater reads `ro.system.ota.json_url`. It does not depend on the device's own A/B. | https://github.com/TrebleDroid/device_phh_treble/blob/android-16.0/ota/phh-ota.cpp; `UpdaterActivity.kt` L34 |

**What LOS does instead.** LOS builds a full device tree and re-extracts blobs. `extract-utils` reads a device, a factory zip, `payload.bin`, `super.img` or sparse/brotli images. It drives `proprietary-files.txt` and Python `blob_fixup()` chains: `replace_needed`, `add_needed`, `remove_needed`, `clear_symbol_version`, `fix_soname`, `patchelf_version`, `regex_replace`, `apktool_patch`, `patch_dir`, `strip_debug_sections`. Sources: https://github.com/LineageOS/android_tools_extract-utils/blob/lineage-24.0/extract_utils/fixups_blob.py and `extract.py` (`PAYLOAD_BIN_FILE_NAME`, `SUPER_IMG_NAME`). A real example is https://github.com/LineageOS/android_device_oneplus_sm8550-common/blob/lineage-23.0/extract-files.py, which uses `add_needed('libshims_aidl_fingerprint_v2.oplus.so')`, `add_needed('libbase_shim.so')`, `add_needed('libcodec2_shim.so')`, `add_needed('libhidlbase_shim.so')` and `regex_replace('/my_product', '/product')`.

---

## 1. Quirk catalog

Column key: **Gen?** — **B** = generalisable into the base GSI (one mechanism keyed on SoC or HAL presence), **D** = per-device data only (an overlay or preset, which can be auto-generated), **L** = last mile (needs device-specific code or blobs). **Wall?** — whether no system image can fix it.

### 1a. Telephony

| Class | Symptom on stock AOSP GSI | Root cause | SoC/OEM | TD/phh mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **IMS (VoLTE/VoWiFi) — framework binding** | No VoLTE/VoWiFi toggle, no IMS registration | The framework binds to an `ImsService` only if it "must be verified as the trusted IMS implementation either in the carrier configuration or device overlay" (https://source.android.com/docs/core/connect/ims). The OEM's IMS APK sits in system/system_ext/product, which a GSI replaces or skips (§1i skip_mount). | all | The SoC-detected overlay sets `config_ims_package` plus `config_dynamic_bind_ims`: `org.codeaurora.ims` (CAF-IMS), `com.mediatek.ims` (MTK-IMS), `com.shannon.imsservice` (SEC-IMS), `com.spreadtrum.ims` (SPRD-IMS), `com.huawei.ims` (HW-IMS) (https://github.com/TrebleDroid/vendor_hardware_overlay/tree/pie/CAF-IMS etc.). A force toggle sets `persist.dbg.volte_avail_ovr`, `persist.dbg.wfc_avail_ovr` and `persist.dbg.allow_ims_off` (Ims.kt L56-58). | Ships the OEM's own IMS APK as a blob, e.g. `system_ext/priv-app/ims/ims.apk;REQUIRED=QtiTelephonyCompat` (https://github.com/LineageOS/android_device_xiaomi_sm8450-common/blob/lineage-22.2/proprietary-files.txt L652) and `system_ext/framework/oplus-ims-ext.jar` (oneplus sm8550-common proprietary-files.txt L717-749) | B (overlay by HAL probe) | no |
| IMS — Qualcomm | as above | The vendor exposes `vendor.qti.hardware.radio.ims@1.0::IImsRadio` (HIDL) or `vendor.qti.hardware.radio.ims.IImsRadio/<slot>` (AIDL). A system-side IMS APK has to talk to it. | QTI | Detects both. Downloads `ims-caf-u` (SDK≥34), `ims-caf-s`, `ims-q.64` or a Motorola variant from treble.phh.me (ImsSettings.kt L120-133). Provenance and licence of these APKs: **unverified**. | OEM blob `ims.apk` (above) | B | no |
| IMS — MediaTek | as above | `vendor.mediatek.hardware.mtkradioex@{1,2,3}.0::IMtkRadioEx` or AIDL `vendor.mediatek.hardware.mtkradioex.ims.IMtkRadioExIms/<slot>` | MTK | Detects P/Q/R/S/AIDL and downloads `ims-mtk-u` (SDK≥34) or a per-generation APK. Sets `persist.vendor.vilte_support=0` (ImsSettings.kt L122-127, L168). | blob (**unverified** for specific LOS MTK trees; LOS has few MTK devices) | B | no |
| IMS — Exynos/Samsung (S.LSI Shannon) | as above | `vendor.samsung_slsi.telephony.hardware.radio@1.0::IOemSamsungslsi`. IMS app `com.shannon.imsservice` | Samsung Exynos; also Tensor modems (Shannon) — Tensor IMS package **unverified** | Detection plus overlay only. **No SLSI APK is offered**, so it falls through to "Floss IMS (EXPERIMENTAL)" `me.phh.ims` (Ims.kt L82-83, L103; ImsSettings.kt L133) | **unverified** | L (needs the user's own stock APK) or experimental FLOSS IMS | effectively a wall for redistribution, not technical |
| IMS — Google Tensor | as above | The Pixel IMS is the Shannon stack, on **system_ext**: LOS `panther` (Pixel 7) extracts `system_ext/priv-app/ShannonIms/ShannonIms.apk;PRESIGNED`, `system_ext/priv-app/ShannonRcs/ShannonRcs.apk`, `system_ext/etc/permissions/com.shannon.imsservice.xml` and `product/etc/sysconfig/allowlist_com.shannon.imsservice.xml` (https://github.com/LineageOS/android_device_google_pantah/blob/lineage-24.0/panther/proprietary-files.txt L37-38, L133-141). The GSI's skip_mount means it is lost. | Tensor | No Tensor branch in the probe. The SEC-IMS overlay already names `com.shannon.imsservice` (https://github.com/TrebleDroid/vendor_hardware_overlay/blob/pie/SEC-IMS/res/values/config.xml), but it is selected only when the `vendor.samsung_slsi…IOemSamsungslsi` HIDL is present; whether Tensor vendors expose it is **unverified**. Otherwise Floss IMS (ImsSettings.kt L133) | Re-ships the stock `ShannonIms.apk` blob, `PRESIGNED` (keeps Google's signature) | L (user's own blob + signature handling, see next row) | redistribution only |
| IMS — signature problem when carrying the OEM APK | OEM IMS APK refuses to install, or runs without privileges | OEM IMS APKs run as `android.uid.system` / platform-signed. On a GSI, the platform key is the distro's, so the OEM APK's signature no longer matches. Floss IMS shows the requirement: `android:sharedUserId="android.uid.system"`, service guarded by `android.permission.BIND_IMS_SERVICE` (https://github.com/phhusson/ims/blob/master/app/src/main/AndroidManifest.xml) | all | TD patch "Allow APKs of a certain signature to install/work like platform-signed" — "Intended usecase - one authoritative set of signed IMS APKs for any GSI, regardless of their signature". It hard-codes the TrebleDroid certificate (`PHH_SIGNATURE`), skips signature checks in `verifySignatures`, and gives the package `seInfo = "platform"` (https://github.com/TrebleDroid/platform_frameworks_base/commit/a4b66a0c6c). treble_app downloads a `-resigned` APK variant when the system has the phh signature (`checkHasPhhSignature()`, ImsSettings.kt). So the phh-hosted OEM-derived IMS APKs are **re-signed** binaries (inference from the file names; their origin is **unverified**). | `PRESIGNED` blobs, because LOS builds the whole device and the platform cert question is handled in the device build (**unverified** how LOS handles uid.system OEM IMS on non-Pixel trees) | B (one "trusted-cert" mechanism in the base) + L (per-device APK from the user's dump, re-signed on device or trusted by its original cert) | no technically; legal for redistribution |
| Floss IMS (`me.phh.ims`) | — | Fully open implementation: Kotlin SIP stack (`me/phh/sip/SipHandler.kt`, `SipConnection.kt`, `SipChallenge.kt`), `PhhImsService`, `PhhMmTelFeature`, `PhhImsSms`, Rnnoise for audio (https://github.com/phhusson/ims, last push 2025-01-15). treble_app labels it "Floss IMS (EXPERIMENTAL)". Carrier coverage: **unverified**. | SoC-independent in principle (talks SIP over the IMS APN itself) | `persist.sys.phh.ims.floss`, overlay `me.phh.treble.overlay.flossims_telephony` (Ims.kt) | none | B — the only redistributable path for VoLTE on Exynos/Tensor/Unisoc | maturity, not a wall |
| IMS — Unisoc | as above | `vendor.sprd.hardware.radio@1.0::IExtRadio`, IMS app `com.spreadtrum.ims` | Unisoc | Overlay only, no APK, so Floss IMS (Ims.kt L84-85, L104) | n/a (few LOS devices) | L | redistribution |
| Telephony quirks | 5G icon missing, SMS fails, RIL won't start | OEM radio extensions (Samsung `ISehRadio`/`ISehRadioNetwork`) and odd SMSC formats | Samsung, Huawei, MTK | Patches: "Initialize Samsung AIDL ISehRadioNetwork. Fixes 5G on S24" (8bb603c8f9); "Initialize Samsung HIDL ISehRadio" (21d4d87056); SMSC parse fixes (38875d0128, 284192d850 `persist.sys.phh.patch_smsc`); baseband prop >91 chars fix (72d83ab53f); Huawei USSD (f7d5fe2002); `persist.sys.phh.restart_ril` (vndk.rc L75-81) | Device-tree telephony overlays and blobs | B (keyed on HAL presence) | no |
| **Carrier config / APN** | Wrong or missing APNs, VoLTE disabled per carrier, missing carrier features | CarrierConfig is AOSP `packages/apps/CarrierConfig` plus a carrier app or `CarrierService` (`KEY_CARRIER_VOLTE_AVAILABLE_BOOL` …) (https://source.android.com/docs/core/connect/carrier). OEM carrier customisations live in OEM system/product and are lost on a GSI. | all | Overlays `config_carrier_volte_available`, `config_device_vt_available`, Telephony-LTE overlay enabling `config_enabled_lte` (vendor_hardware_overlay README). TD forks `platform_packages_services_Telephony` (android-14 branch) and `frameworks_opt_telephony`. | Ships AOSP/LOS CarrierConfig + APN database (location/content **unverified**) | B (one database for every device) | no |

### 1b. Camera

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **Aux lens exposure (framework side)** | Only 2 cameras visible to apps | LOS/CAF framework filter: `Camera.shouldExposeAuxCamera()` reads `vendor.camera.aux.packagelist` (default = caller's package, which means expose) and `vendor.camera.aux.packageexcludelist`. IDs ≥2 are hidden unless the package is listed (https://github.com/LineageOS/android_frameworks_base/blob/lineage-23.0/core/java/android/hardware/Camera.java ~L273-287; `CameraManager.java` uses it at ~L2508, L3092). **Not present in AOSP** (AOSP code not checked line-by-line; the property appears only in CAF/LOS-derived trees: e.g. /e/ OS commit https://gitlab.e.foundation/e/os/android_frameworks_base/-/commit/6f19af80813fbb4ee12b1f2423d4d8560d16b737) | QTI devices / CAF-derived | "Expose all cameras" toggle sets `persist.sys.phh.include_all_cameras`. If unset, it also sets `vendor.camera.aux.packagelist` and `camera.aux.packagelist` to `nothing` and restarts `vendor.camera-provider-2-4` and `cameraserver` (Misc.kt L99-111). The provider restart implies the **vendor HAL** also reads the property (inference). av patch "Make camera IDs filter-out optional" (a36b1995fc) | Framework patch plus a per-device `vendor.camera.aux.packagelist` prop (device prop values **unverified**) | B (drop the filter, expose everything) | no |
| **Aux lens exposure (vendor side / GSI detection)** | Aux cams hidden or broken only when running a GSI | The vendor camera HAL checks the caller's package or detects a GSI. TD comments: the Galaxy A20s "stock vendor blocks camera HAL access to auxiliary cameras when [`vendor.gsi.test`] is not set to 0 or is absent" (rw-system.sh L472-478). Realme: `resetprop ro.vendor.gsi.build.flavor byPass` and `setprop oppo.camera.packname com.oppo.engineermode.camera` (L952-955). Unihertz/Agold: "Tell Unihertz/Agold we are not a GSI. Fixes aux cam" (av c86daf5697) | Samsung (some), Oppo/Realme, Agold/Unihertz, likely more | Prop spoofing per fingerprint | n/a (LOS uses the stock package names in its own camera app, **unverified**) | D (prop table) | soft: closed vendor logic; each device must be discovered |
| **AOSP "system cameras" (Camera2-side hiding)** | Lenses missing for every non-system app, including Aperture | AOSP mechanism, Android 11+: a camera whose HAL advertises `ANDROID_REQUEST_AVAILABLE_CAPABILITIES_SYSTEM_CAMERA` is visible only to holders of `android.permission.SYSTEM_CAMERA` (protection level `system\|signature`). The app must be allowlisted in `privapp-permissions.xml`; "Third-party public apps can't access system cameras". CTS test `Camera2PermissionTest.testSystemCameraDiscovery` (https://source.android.com/docs/core/camera/system-cameras). The API1 path also collapses logical/physical groups to "one camera per facing" (`Camera.getNumberOfCameras` javadoc, https://github.com/LineageOS/android_frameworks_base/blob/lineage-23.0/core/java/android/hardware/Camera.java) | any OEM HAL that marks lenses SYSTEM_CAMERA | `persist.sys.phh.include_all_cameras=true` makes `getSystemCameraKind()` skip the SYSTEM_CAMERA check **and** skips `filterLogicalCameraIdsLocked()` (https://github.com/TrebleDroid/platform_frameworks_av/commit/878794cf29). This exposes system cameras to all apps, which weakens the AOSP access control. | Keep the OEM camera app as a priv-app with `SYSTEM_CAMERA` in its privapp-permissions (standard LOS blob practice, **unverified** per tree) | **B, preferably without TD's global bypass**: keep the OEM camera under its own package name as a priv-app and grant `SYSTEM_CAMERA` through a per-device privapp-permissions file. That matches the camera-parity plan and keeps AOSP's restriction for third-party apps. | no |
| Samsung hidden cameras / modes | Missing lenses or modes | Samsung HAL exposes extra IDs and modes only through proprietary vendor tags | Samsung | `persist.sys.phh.samsung.camera_ids` (f6ba4b8c2c), "Include Samsung AIDL camera ids" (24d4c33698), "Support Samsung R multi-cams" (fbf7a9036e), "Allow using camera modes declared in Samsung proprietary values" (69a1b8f347), flash strength `persist.sys.phh.flash_strength` (06d5e2b21e), `cmds/sec-camera-list.cpp` | n/a (Samsung LOS trees rare) | B within the Samsung family | no |
| Camera misc | Wrong default camera, timestamp jitter, motor cameras | HAL oddities | various | `persist.sys.phh.camera.force_timestampsource` (5624fa13fe), override default camera (0e28224f15, 48f956ab99), Asus ZF6 motor cam (423f0748c4) | device trees | D | no |
| **Vendor tags / OEM processing (HDR+, night, portrait)** | AOSP/3rd-party apps get only basic HAL output | Quality processing lives in the OEM camera **app** and its system-side libs, which use private vendor tags. They are not part of the HAL contract. | all OEMs | Not addressed beyond the above | LOS ships Aperture, which uses only CameraX (§2) | L (or accept lower quality) | **yes, practically**: the OEM app and libs are proprietary system-side code |
| **Camera2 / CameraX vendor extensions** | Night/HDR/bokeh extensions unavailable | The OEM library must be named `androidx.camera.extensions.impl`, registered via `/etc/permissions/*.xml` `<library name="androidx.camera.extensions.impl" file=…/>`, with `ro.camerax.extensions.enabled=true`. Example path `/system/framework/androidx.camera.extensions.impl.jar` (https://source.android.com/docs/core/camera/camerax-vendor-extensions). If the OEM installed it in system/system_ext/product, the GSI drops it. **Pixel confirmed lost**: LOS `panther` extracts `product/etc/permissions/androidx.camera.extensions.impl.xml`, `system_ext/framework/com.google.android.camera.extensions.jar`, `system_ext/framework/com.google.android.camerax.extensions.jar` and `product/priv-app/PixelCameraServices/PixelCameraServices.apk` (https://github.com/LineageOS/android_device_google_pantah/blob/lineage-24.0/panther/proprietary-files.txt). Camera2 (not CameraX) reaches the extensions through a framework-bound proxy: `PROXY_PACKAGE_NAME = "com.android.cameraextensions"`, service `com.android.cameraextensions.CameraExtensionsProxyService` (https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/hardware/camera2/CameraExtensionCharacteristics.java L258-260). The distro must ship that proxy and the OEM jar together. Other OEMs' partitions: **unverified**. | all | none found | LOS carries them as blobs (Pixel example above) | L (carry the user's blob; the permission XML + jar + proxy are a generic recipe) | redistribution only |
| Camera HAL inside a vendor APEX | Camera HAL never starts on a GSI | On Pixels "camera HAL are exclusively in vendor apex", which the GSI's init refused on some kernels | Tensor | system/core patch "Allow apex on > 5.0 kernels. This is needed because on Pixels, camera HAL are exclusively in vendor apex" (TrebleDroid `platform_system_core` branch `android-16.0.0_r4-td`, commit `284d74b`) | n/a | B | no |

### 1c. Biometrics

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **Fingerprint (rear/side)** | Not detected, enrol fails, or "already claimed" | OEM HAL names such as `vendor.oppo/oplus.hardware.biometrics.fingerprint` and Huawei; key layouts; /dev/uinput perms | various | rw-system.sh greps vendor manifests for `android.hardware.biometrics.fingerprint`, `vendor.oppo…`, `vendor.oplus…` (L396-412). Huawei keylayout bind (L153-156). `/dev/uinput` 0666 (system/core bb2c1ab3a2). `persist.sys.phh.fingerprint.nocleanup` for Realme that "cant enumerate" (fwb 9a6e270efb). Old sensors marked "strong" (9a3192c672). `cmds/goodix-fp`, `op-fp`, `xiaomi-fp` | Per-device HAL wrappers / shims, e.g. `libshims_aidl_fingerprint_v2.oplus.so` (oneplus extract-files.py L71) | B (HAL-name table) + D | no |
| **UDFPS / FOD** | No in-display icon, sensor doesn't fire, no HBM/dim layer | AOSP UDFPS needs the sensor location plus OEM-specific "finger down" and HBM signalling through OEM HALs (Samsung, Xiaomi `fingerprintextension`, Asus, BBK/vivo) | Samsung, Xiaomi, Asus, RedMagic, vivo/BBK | "FOD support for Asus, Samsung recent Xiaomi and RedMagic 8" (fwb 58d1e27248), "commonize … start supporting AIDL Samsung" (e6f4b1dbae), native "FOD support for Samsung and Asus" (fn 138803bd39). Props `persist.sys.phh.fod.{samsung,xiaomi,asus,bbk}`, `persist.sys.phh.fod_color`, `persist.sys.phh.ultrasonic_udfps` (set for `samsung/o1s`, `t2s`, `p3s`, rw-system.sh L1024-1026). "Don't crash system_server if we fail to parse dynamic udfps position" (75124c1e86) | Per-device `udfps` HAL extensions / overlays (**unverified** details) | B per OEM family + D (position from overlay) | no, but each OEM family is a separate integration |
| Face unlock | No face unlock | AOSP has `IFace`, but nearly all OEM face unlock is a proprietary system app. A vendor face HAL is rare. | all | Only "Failing to create facedata shouldn't be fatal" (vold efabc7b3ef). "Treat virtual biometric sensors as real" `persist.sys.phh.virtual_sensors_are_real` (00c324dbe0) | Generally unsupported (**unverified**) | L | practically yes (OEM app; class-1/convenience at best) |

### 1d. Display

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **Brightness curve / min / max** | Too dim, slider does nothing in the top half, auto-brightness broken | `config_autoBrightness*`, `config_screenBrightness*` overlays are OEM-specific and lived in OEM product overlays. Backlight scale (e.g. 0-2047 vs 255) differs. Samsung HBM is reached only via a Samsung HAL. | all | RRO keys above. Props `persist.sys.phh.backlight.scale` (vndk.rc L63-64), `persist.sys.phh.linear_brightness` (47fcac3b10), `persist.sys.phh.low_gamma_brightness`, `persist.sys.qcom-brightness=$(cat …/max_brightness)` (rw-system.sh ~L463-468), "Fix brightness range … Samsung" (3e82681341), "Samsung full brightness on their AIDL HAL" (7221657305), fallback "stupid autobrightness" (49bdea6620), Xperia 1 IV crash catch (28b3073ccb) | Per-device overlay in the device tree | D (auto-extract from stock overlays, §4) | no |
| Max brightness / HBM / colour | No HBM, wrong colour space | OEM display HALs (`vendor.xiaomi.hardware.displayfeature`, Samsung) | Samsung, Xiaomi | `persist.sys.phh.samsung_backlight`, `persist.sys.phh.samsung_colorspace`, `cmds/xiaomi-display-feature.cpp`, HWC `vendor800` command (hardware_interfaces 81b26dfd81) | device HAL | B per OEM | no |
| **Refresh rate** | Stuck at 60 Hz, or no adaptive switching | Display-mode policy / content detection | many | `persist.sys.phh.dynamic_fps` → `ro.surface_flinger.use_content_detection_for_refresh_rate` (vndk.rc L105-106). SF back-pressure toggles `persist.sys.phh.enable_sf_gl_backpressure` / `enable_sf_hwc_backpressure` (fn 63611905e8). MTK `persist.sys.phh.mtk_ged_kpi` (fn 68efe2a8cc) | device overlay/props | B | no |
| **Rounded corners / cutout / status bar** | Clock under the notch, clipped corners | `config_mainBuiltInDisplayCutout`, `rounded_corner_radius`, `status_bar_height*` come from OEM overlays | all | RRO data (most common keys), `persist.sys.phh.rounded_corners_padding` (Misc.kt L145), cutout crash catch (fwb 7c2acd1691) | device overlay | D (auto-extract) | no |
| HDR | HDR video not flagged | HDR caps come from the vendor HWC/display HAL; no system quirk found | — | none found | — | **unverified** | **unverified** |

### 1e. Audio / Bluetooth

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **Audio routing (speaker/earpiece/mic/in-call)** | No earpiece, echo, mic dead during video, high-pitched VoIP | Vendor `audio_policy_configuration.xml` quirks; newer frameworks are stricter | QTI, Exynos, FIH, Xiaomi | av patches: echo prop (406d1a1c42), `persist.sys.phh.disable_fast_audio` (c2f237fc6b), "broken mic while video recording on some Exynos" (3de045d8d5), "high pitched voice on Qualcomm" (3805ebcf37), fake volume policy (b66fa5bb29), tolerate broken route sources (cff192fbcc), FIH earpiece (1386e7aa4f), legacy telephony audio behaviour (bb68766386), "trimmed audio port name" (92928f81af). Props `persist.sys.phh.caf.audio_policy`, `persist.sys.phh.disable_back_mic`, `persist.sys.phh.disable_stereo_voip`, `persist.sys.phh.disable_voice_call_in`. rw-system.sh rewrites `/mnt/phh/audio_policy_configuration.xml` (L1166) | Device tree audio configs on a rebuilt vendor | B (framework tolerance) + D (preset) | no |
| **BT audio offload / A2DP** | No BT audio, or no in-call BT | Vendor A2DP offload HAL vs system expectations | QTI, Samsung | System-side BT audio HAL "sysbta" (`audio.sysbta.default`, `sysbta_audio_policy_configuration*.xml`, base.mk L11-18). `audio_hal_interface: Optionally use sysbta HAL` (Bluetooth ec748123d4), "Fix BT in-call on CAF" (av 0679144c28), SCO fallback (884123d101), Samsung NB/WB hint (388d7db403), eSCO transport size (001f96e953). Preset key `key_misc_dynamic_sysbta` | Device tree | B | no |
| Bluetooth controller quirks | Crashes or LE failures | Chips that advertise unsupported features | Unisoc etc. | "cap declared le vendor version. Found needed on unisoc" (f66c538d4d), disable declared-but-unsupported features (962efbc952), RT-priority tolerance (6743503fe7) | device | B (props) + D | no |

### 1f. Connectivity

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| Wi-Fi / hotspot | No 5 GHz, WPA3 failures, tethering broken | Overlays (`config_wifi_dual_band_support`, `config_tether_usb_regexs`), SAE support, BPF-less kernels | various | Wifi5G overlay gated on `persist.sys.overlay.wifi5g` (WifiOverlay/Wifi5G manifests). `persist.sys.phh.wifi_disable_sae` (Wifi d16bd1eb2e). `Tethering`/`Tethering-nobpf` overlays. Samsung AIDL wifi interface | device overlay | B + D | no |
| **NFC / eSE / payments** | NFC off, or tap-to-pay unavailable | NFC HAL is vendor-side, so basic NFC usually works. Payments need GMS plus Play Integrity (§1h). OEM wallets need OEM attestation. | all | TD forks `platform_system_nfc`, `platform_packages_apps_Nfc` (android-14/15 branches) and ships `device_phh_treble/nfc` | device | B | payments: **yes** (integrity) |

### 1g. Sensors, haptics, power

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| Sensors | Missing sensors, proximity broken, crashes | Samsung HAL needs a "hack-message"; a NaN proximity max range; vec3-vs-scalar light sensor; Samsung permission | Samsung, Xiaomi | "On Samsung, we need to send a hack-message to HAL to get all Sensors" (fn 98508c2052), Samsung sensor permission (0b9a5b5665), S23 crash (hw_if 73b48301b1), Xiaomi 13 light (cb6e424312), NaN proximity (fwb 33fdf12716), Samsung touch/hover proximity fallback (d57a2c5696), pickup sensor auto-detect (029c63575f). Props `persist.sys.phh.samsung_sensors`, `persist.sys.phh.disable_sensor_direct_report` | device | B per OEM | no |
| Vibration / haptics | No vibration | Non-default HAL instance names | Xiaomi (MIUI 13) | "hide their vibrator HAL behind non-default name: 'vibratorfeature'" (fn fa58020ba6); `cmds/vibrator-lge.cpp` | device | B (name table) | no |
| Power / perf hints | Jank, bad battery | OEM power HALs (Samsung miscpower, MTK hints) | Samsung, MTK | Samsung miscpower in libpowermanager (fn 2e5169f5b1), "Mediatek power hints on touch" (fwb 3374963d1d), dummy HintManager support (f0c25cd128), `cmds/mtk-power.cpp` | device power HAL | B | no |
| Charging / battery stats | Offline charging broken, no battery info | healthd/charger differences; Huawei charger | various | "healthd : offline charger fix" (core 05d70a7358), `charger/`, `huawei_charger/` dirs. Samsung `exthealth` interface in vendor_interfaces | device | B | battery-stats power profile: D (**unverified**) |

### 1h. Security, DRM, attestation

| Class | Symptom | Root cause | SoC/OEM | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|---|
| **Keymaster/KeyMint SPL & identity mismatch** | Keystore fails, or lockscreen credential lost after GSI flash | The TEE binds keys to OS version and patch level, and some TEEs check model/brand. The GSI reports different values. | MTK trustkernel, Samsung, QTI KM3 | `fixSPL()` reads the SPL and Android version from the boot image or vbmeta and sets `ro.keymaster.xxx.release`/`security_patch`/`vbmeta_state=unlocked`/`verifiedbootstate=orange`. It **binary-patches copies of vendor keymaster libs** (sed of `ro.build.version.security_patch` → `ro.keymaster.xxx.security_patch`, `ro.product.model` → `ro.keymaster.mod`) and bind-mounts them. Per-process prop redirection: `debug.phh.props.<proc>=keymaster` (rw-system.sh L70-140). Also `setprop ro.product.first_api_level "$vndk"` (L882) | n/a (system and vendor are built together) | B | no |
| **Widevine L1 → L3** | Netflix/Prime SD only | On some OEMs, the TEE/OEMCrypto provisioning is gated on lock state. It is OEM-specific: OnePlus 7 Pro reports drop "instantly"; Asus ROG 2 dropped but ROG 3 kept L1 **[secondary]** (https://www.gizchina.com/oneplus-phones/oneplus-7-pro-widevine-l1-ceritification, https://zentalk.asus.com/en/discussion/comment/120950) | OEM-dependent | none (vendor/TEE) | none | — | **yes** where the OEM ties it to the lock state |
| **Samsung Knox e-fuse** | Knox, Secure Folder, Samsung Pay/Pass dead forever | "one-time programmable bit e-fuse" tripped by "flashing a non-Samsung Certified binary"; restoring Knox cloud services requires replacing the PBA (Samsung docs: https://docs.samsungknox.com/admin/fundamentals/kbas/kba-360039680233/). Effect on Secure Folder/Pay **[secondary]** Wikipedia https://en.wikipedia.org/wiki/Samsung_Knox | Samsung | n/a | n/a | — | **yes (hardware fuse, irreversible)** |
| **Sony DRM keys (TA partition)** | Loss of Sony DRM-dependent features | Sony warns that unlocking removes "DRM security keys" (https://opendevices.sony.net/aosp-on-xperia-open-devices/get-started/unlock-bootloader/ — summarised via search, **not fetched directly**). Not restorable without a pre-unlock TA backup **[secondary]** | Sony | n/a | n/a | — | **yes** |
| **Play Integrity** | Banking, Wallet, some games refuse | `MEETS_DEVICE_INTEGRITY`: "On Android 13 and higher, there is hardware-backed proof that the device bootloader is locked and the loaded Android OS is a certified device manufacturer image." `MEETS_BASIC_INTEGRITY` "requires only that the attestation root of trust is provided by Google" (opt-in label). `MEETS_STRONG_INTEGRITY` needs DEVICE plus security updates "in the last year for all partitions … OS … and vendor" (https://developer.android.com/google/play/integrity/verdicts) | all | TD includes microG signature spoofing (fwb 2562e109bb, 44bd0c7593); no integrity bypass found | — | — | **yes for DEVICE/STRONG**: a custom-key relock is still not a "certified device manufacturer image" |
| **Key attestation** | Attestation-gated apps fail | The TEE signs a `RootOfTrust { verifiedBootKey, deviceLocked, verifiedBootState }` plus `osPatchLevel`, `vendorPatchLevel`, `bootPatchLevel` (https://source.android.com/docs/security/features/keystore/attestation). The system image cannot alter it. | all | n/a | n/a | — | **yes** |
| Verified boot relock | Device stays "orange" (unlocked) forever | A user-settable root of trust is **optional**: "Devices can optionally allow the user to configure the root of trust … Google Pixel devices do" (https://source.android.com/docs/security/features/verifiedboot/device-state). GrapheneOS requires "Support for using alternate operating systems including full hardware security functionality" and uses `avb_custom_key` on Pixels (https://grapheneos.org/faq, https://grapheneos.org/install/cli) | most non-Pixel OEMs lack it (per-OEM list **unverified**) | n/a; TD even "If AVB fails, ignore/disable AVB" (core b12504708c) | n/a | — | **yes on devices without custom-key support** |

### 1i. Platform / boot / partitions

| Class | Symptom | Root cause | TD mechanism | LOS mechanism | Gen? | Wall? |
|---|---|---|---|---|---|---|
| **OTA / A-B / Virtual A/B for a GSI** | No updates, or the stock updater bricks | The device's update_engine expects OEM-signed payloads. Virtual A/B is a GMS requirement for devices launching with Android 11+ (https://source.android.com/docs/core/ota/virtual_ab). | Own OTA via libfiemap images on /data plus `/metadata/phh/img` slot pointer (§0). Patch "Add my own OTA mechanism going over /data" (core bde4234a42) | Standard A/B / VAB `payload.bin` per device | B (TD's design is device-independent) | no |
| **Dynamic partitions / super sizing** | `Not enough space to resize partition` | `super` groups cap the system/vendor/product total (`BOARD_SUPER_PARTITION_SIZE`, `BOARD_<group>_SIZE`; on A/B "group … should cover only one slot") (https://source.android.com/docs/core/ota/dynamic_partitions/implement) | AOSP's suggested workaround is `fastboot delete-logical-partition product_a` (https://source.android.com/docs/core/tests/vts/gsi) | Built to fit | B (measure super free space in the lab; trim the image) | soft: a hard ceiling per device |
| **vbmeta / AVB** | Boot loop after flashing system | The system image isn't signed with the OEM key | AOSP: `fastboot --disable-verification flash vbmeta vbmeta.img` (https://source.android.com/docs/core/tests/vts/gsi). TD: "If AVB fails, ignore/disable AVB", "Ignore dm-verity setup issues" (core b12504708c, 2a4413ef0a) | Own vbmeta | B | Samsung: the bootloader has no fastboot (Odin download mode; **[secondary]**), and stock recovery's userspace fastbootd is gated. phh's script for the Galaxy A51 unpacks the stock `recovery.img`, binary-patches `system/bin/recovery` ("Reverse fastbootd ENG mode check"), repacks it, and signs with a self-generated key (https://github.com/phhusson/samsung-galaxy-a51-gsi-boot/blob/master/run.sh). ⇒ the Samsung install path is a per-model patched recovery: **L**, not a wall |
| **fstab / FBE / metadata encryption** | Data won't decrypt, first-boot fscrypt errors, quota issues | fstab lives in vendor (`keydirectory=/metadata/vold/metadata_encryption`, `fileencryption=…:inlinecrypt_optimized`, `metadata_encryption=…:wrappedkey`). "Devices launching with Android 11 or higher must have metadata encryption" (https://source.android.com/docs/security/features/encryption/metadata). The GSI sets `ro.crypto.metadata_init_delete_all_keys.enabled=false` (https://android.googlesource.com/platform/build/+/refs/heads/main/target/product/gsi_release.mk) | "Ignore errors when setting fscrypt directory" (core ca7443d6e9), FDE → FBE fallback (0254815825), quota/project_quota tweaks (511fe6b64d, 3ed3789089), exfat/sdfat/texfat (vold 41eb58c7b3) | rebuilt with the device | B | no (format data on first install) |
| **SELinux policy mismatch** | Denials, services won't start | The platform ships `/system/etc/selinux/mapping/<ver>.cil` compat for older vendor policy (https://source.android.com/docs/security/features/selinux/compatibility). OEM labels outside the expected sets | TD: `sepolicy/` (asus.te, fingerprint.te, hal_audio_sysbta.te …). "Revert 'Remove 28.0 compat support'" (sepolicy 9a9d06e878); kernel<5.10 bpf ctx fix (e995d88776) | device sepolicy | B (system-side policy for distro services) | no for system-side; vendor-side denials can't be fixed without editing vendor |
| **VNDK deprecation / vendor API level / FCM window** | Vendor libs fail to link; device not upgradable | "deprecate VNDK starting with Android 15"; `ro.vndk.version` removed for vendors built for 15 (https://source.android.com/docs/core/architecture/vndk). The GSI carries `PRODUCT_EXTRA_VNDK_VERSIONS := 30 31 32 33 34` (gsi_release.mk), so A13/A14 vendors use VNDK v33/v34 APEXes from the system image. `ro.board.api_level` / `ro.vendor.api_level` semantics (https://source.android.com/docs/core/architecture/api-flags). FCM window: "a framework release supports six FCMs … increased to … seven total for `202404` and beyond"; FCM 7 = A13, 8 = A14, 202404 = A15, 202504 = A16 (https://source.android.com/docs/core/architecture/vintf/fcm) | Detects the vendor version from `persist.sys.vndk`, then `ro.vndk.version`, then the lowest `init_NN` in `/vendor/etc/selinux/nonplat_sepolicy.cil` (`vndk-detect`, rw-system.sh L54-56). Maintains `platform_prebuilts_vndk_v29`. Many `vndk -le NN` branches | n/a | B | **time wall**: once the framework drops FCM 7 (A13 vendors), those devices can't take newer GSIs without OEM vendor updates. The exact drop release is **unverified** |
| **system_ext / product skip-mount** | OEM overlays, IMS, camera extensions and OEM apps disappear | First-stage init skips mount points listed in `/system/system_ext/etc/init/config/skip_mount.cfg`, "For GSI to skip mounting /product and /system_ext, until there are well-defined interfaces" (https://android.googlesource.com/platform/system/core/+/refs/heads/main/fs_mgr/libfstab/fstab.cpp L815-833). The GSI file skips `/oem`, `/product`, `/system_ext` and children (https://android.googlesource.com/platform/build/+/refs/heads/main/target/product/gsi/gsi_skip_mount.cfg). `/vendor/overlay` and `/odm/overlay` still load. | TD keeps vendor/odm overlays and can hide them with `persist.sys.phh.no_vendor_overlay` (phh-on-data.sh L6-8). Hides specific broken vendor overlays by bind-mounting empty files (rw-system.sh L583-584, L692-693) | Device's own product/system_ext rebuilt from blobs | B | no, but this is **the main reason per-device data exists** |
| Vendor RROs with private framework IDs | SystemUI crash loop on a GSI | AOSP: "referencing private framework resource IDs from RRO packages in the vendor partition crashes on these devices when GSI is used … private framework resource don't have a stable ID" (b/245806899). The GSI adds a system_ext RRO with higher precedence to override them. Lifetime "Starts at: Android 14" (https://android.googlesource.com/device/generic/common/+/refs/heads/main/README.md) | Same family as TD's empty bind-mounts over specific vendor overlays (above) | n/a | B (generic guard overlay + lab detection of crashing vendor RROs) | no |
| **OEM-specific HAL interfaces** | OEM features silently missing | Vendor HALs speak `vendor.samsung.hardware.*`, `vendor.xiaomi.hardware.*`, `vendor.oplus.*` etc.; AOSP has no clients | `vendor_interfaces` stubs plus per-OEM framework patches (§0) | Device-tree HAL wrappers and `libshims_*` | B per OEM family | no |
| Boot / init oddities | Stuck adb, missing firmware mounts, cgroup errors | Vendor init assumptions | `ro.adb.secure` override (core 26ebccecc0), `/vendor/firmware_mnt` (34b8e5c40e), cgroup v1 support (4fa990e205), APEX on vendor for Pixel cameras (ba11de2283), "Don't abandon creating property tree if there is a conflict" (058ac4342b) | device | B | no |

---

## 2. Replacement apps

| App | What it is | Device coupling | Licence / redistribution | Source |
|---|---|---|---|---|
| **Aperture** (LOS) | CameraX app (`camera-camera2`, `camera-core`, `camera-extensions`, `camera-video`). `org.lineageos.aperture` | Per-device RRO knobs: `config_enableAuxCameras` (default false), `config_ignoredAuxCameraIds`, `config_ignoreLogicalAuxCameras`, `config_backwardCompatibleCameraIds`, `config_additionalVideoConfigurations`, `config_logicalZoomRatios`, `config_enableHighResolution`. Also overlays `config_defaultQrCodeComponent` | Apache-2.0 (LICENSES/) | https://github.com/LineageOS/android_packages_apps_Aperture/blob/lineage-24.0/app/src/main/res/values/config.xml, `gradle/libs.versions.toml` L29-33 |
| **GrapheneOS Camera** | "based on Android's modern CameraX library. It replaces AOSP Camera". Supports CameraX vendor extensions (Portrait, HDR, Night, Face Retouch, Auto) "on devices where they're available" | Generic CameraX. Pixel quality comes from HAL-side lightweight HDR+ | open source (licence file not checked: **unverified**) | https://github.com/GrapheneOS/Camera, https://grapheneos.org/usage |
| **Google/Pixel Camera ports** | Modified Google proprietary APKs | Need a per-device config (libs/XML); rely on Camera2 and vendor tags | Proprietary Google code with no redistribution licence. Bundling it in a distro is a legal risk (**unverified legal opinion; no primary licence text found**) | — |
| **How aux lenses get blocked** | (1) Framework filter `vendor.camera.aux.packagelist`/`packageexcludelist` in CAF/LOS framework (§1b). (2) Vendor HAL package checks (e.g. Oppo `oppo.camera.packname`) or GSI detection (`vendor.gsi.test`, `ro.vendor.gsi.build.flavor`) (rw-system.sh L472-478, L952-955). Fix (1) in the base. (2) needs a per-device prop table. | | | |
| IMS | phh-hosted SoC IMS APKs or "Floss IMS" `me.phh.ims` (experimental) vs the OEM's own ims.apk | §1a | phh APK licences **unverified** | ImsSettings.kt L120-133 |
| Google Play stack | microG via signature-spoofing patches (TD) or GrapheneOS-style sandboxed Play ("compatibility layer … expanded on a case-by-case basis") | — | — | fwb 2562e109bb; https://grapheneos.org/usage |
| Other common swaps | Gallery, Dialer, Messaging, Launcher, Settings "device parts" (LOS `*Parts` apps) | — | **unverified** (not researched) | — |

---

## 3. REA (morluto/rea): what it actually does

**What it is.** REA is "One MCP for reverse engineering across binaries, applications, and runtime behavior". It is an MCP server and CLI that analyses local targets and returns "Evidence" records (https://github.com/morluto/rea, README).

**Android-relevant tools, quoted from its docs:**
- **APK/DEX (via JADX):** `inspect_android_package`, `search_android_classes`, `inspect_android_class`, `inspect_android_method` (Java or smali decompilation), `trace_android_references` (incoming static refs), `inspect_android_jni_bindings` (DEX native decls → ELF candidates). Optional R8 `mapping_path`. It "wraps an existing headless JADX engine". It needs a separately supplied JADX MCP JAR 0.8.0 and Java 17+; "The APK is never launched" (https://github.com/morluto/rea/blob/main/docs/guides/android/android-analysis.md, `.agents/skills/reverse-engineer-anything/references/android-applications.md`).
- **Resources:** Apktool 2.7.0+ wrapper (`REA_APKTOOL_COMMAND`). JEB is an optional provider (`docs/guides/android/apktool-resource-analysis.md`).
- **ELF:** `inspect_elf_dependencies` lists `DT_NEEDED`, soname, rpath/runpath, GNU version requirements, and undefined `.dynsym` imports with `library@version`. It "does not invoke the dynamic loader, `ldd`" (`docs/elf-dependencies.md`). Native decompilation uses an existing Ghidra, IDA, Hopper or Kuna install. `match_native_functions` pairs two procedure inventories across builds (`docs/native-function-matching.md`).
- **Firmware containers:** boot/vendor_boot header v0-4 including SPL/OS version decoding (`docs/android-boot-image.md`), vbmeta headers and descriptors without signature verification (`docs/guides/firmware/android-vbmeta.md`), sparse images, DTBO/devicetree, kernel modules. It reads OTA `payload.bin` manifests, but **only extracts a partition when every op is REPLACE/ZERO/REPLACE_ZSTD and the size is ≤32 MiB**. "Delta payloads therefore inventory completely and fail a full extract" (`docs/guides/firmware/android-ota-payload.md`). It is therefore **not** a vendor.img extractor.

**How it helps shim writing:**
1. Find missing symbols. Run `inspect_elf_dependencies` on a vendor or carried-over blob, list its undefined imports, and diff them against the GSI's exports. That diff is what a LOS `add_needed('lib…_shim.so')` must provide.
2. Find missing classes and methods. JADX inspection of OEM `ims.apk` or framework jars shows which hidden or removed framework APIs they call. TD's patches restoring removed APIs (`getSimStateForSlotIndex` 2a8271ca96, `getNetworkClass()` 6dc3035169, `ImsManager.updateImsServiceConfig` net_ims 256b81900b) are exactly this class of fix.
3. Map JNI to native code and decompile native code via Ghidra to learn what a missing function was expected to do.
4. Produce auditable Evidence that agents can cite in a per-device report.

**More shim-relevant capabilities (read from the repo's docs at `fedff66`, package 6.10.1):**
- `trace_android_references` also reports callers of targets **not defined in the APK**: `target_definition: "external"`, `reference_scope: "direct_dex_invokes"`. Running it on an OEM camera or IMS APK lists the call sites of framework or OEM-jar methods. Diffing that list against the distro's framework gives the shim surface. Caveat from the doc: "It does not resolve reflection, JNI, method handles, inherited method lookup or possible runtime dispatch" (https://github.com/morluto/rea/blob/main/docs/guides/android/android-analysis.md).
- Input is an **APK** (`/path/Example.apk`). The docs show no path for bare framework `.jar`/`.dex`/`.odex`/`.vdex`. To analyse OEM framework jars, wrap them or use jadx directly (**unverified** whether a jar works).
- **Runtime tools exist after all.** ADB device tools (`list-adb-packages`, `pull-adb-package`, `read-adb-logcat`, `collect-adb-bugreport`, `list-adb-services`, `push-adb-file` … through the caller's `adb`, https://github.com/morluto/rea/blob/main/docs/guides/android/adb-device-analysis.md). Frida sessions (`start_frida_session`, `load_frida_script`, `instrument-with-frida`; "REA does not install Frida server on a target", https://github.com/morluto/rea/blob/main/docs/guides/runtime/frida-instrumentation.md). These can hook an OEM camera app on the stock ROM to record which hidden APIs it actually calls at runtime, which partly covers the reflection gap above. Frida server needs root on a production build (general Frida knowledge, **unverified** here).
- Offline Android containers: sparse images "expand one raw partition image offline … nothing is mounted", and "ext4 or EROFS partitions stay `file`", so filesystem contents are not listed (https://github.com/morluto/rea/blob/main/docs/guides/firmware/android-sparse-image.md). vbmeta is read "without verifying a signature or digest" (https://github.com/morluto/rea/blob/main/docs/guides/firmware/android-vbmeta.md).

**Engineering practices adopted from REA** (read at `43f7680`, 2026-11-29; README, AGENTS.md, CONTRIBUTING.md, docs/development/tool-design.md, testing.md):
- **Evidence classes:** observation, derivation, inference and unknown, kept apart.
- **Fail closed:** an unresolved scope or effect means no merge.
- **Human ownership:** every PR has a human owner and a readiness declaration that agents leave unchecked; each PR also lists its device effects.
- **Recovery:** errors state the kind, the repair, and whether a retry is honest. A timed-out write may have taken effect.
- **Lifecycle ownership:** cleanup is checked at one boundary, and anything not restored is reported.
- **Unverified coverage is reported:** simulated providers don't establish real behaviour.
- **Test hygiene:** a loop of assertions over an empty list proves nothing.
- **Ask first:** get buy-in before adding complexity for speculative edge cases.

Not adopted:
- REA's specs-out-of-git policy, because freehop keeps PLAN.md and ARCHITECTURE.md by choice.
- Mutation testing (Stryker), only noted for later.

**What it does NOT do:**
- It does not produce shims or patches.
- It does not establish runtime behaviour. Its own docs say: "A complete text result does not establish complete semantics"; "reflection, dynamic loading, and unresolved calls remain unknown"; "Runtime registration and loading remain unknown"; manifest/decompiled text "are static observations, not execution".
- It doesn't verify signatures (vbmeta/APK "not_performed").
- It doesn't install JADX or Apktool.
- Shim semantics (return values, side effects, threading, HAL state machines) still need on-device testing in the phone lab.

**Complementary established tools** (URLs not re-fetched this session):
- jadx https://github.com/skylot/jadx
- Apktool https://github.com/iBotPeaches/Apktool
- Ghidra https://github.com/NationalSecurityAgency/ghidra
- binutils readelf/nm/objdump https://sourceware.org/binutils/
- patchelf, used by LOS `patchelf_version` (fixups_blob.py)
- LOS extract-utils `blob_fixup` (§0). It is the established shim-injection pattern: `add_needed`/`replace_needed` plus a small `libfoo_shim.so` exporting the missing symbol.
- TD's runtime bind-mount plus `sed` binary patching (rw-system.sh fixSPL), the GSI-side equivalent without rebuilding vendor.
- For full-OTA extraction use extract-utils (`payload.bin`, super, sparse, brotli). REA can't do it.

---

## 4. Hard walls (no system image fixes these)

1. **Play Integrity DEVICE/STRONG on A13+.** Passing needs a locked bootloader **and** "a certified device manufacturer image" (https://developer.android.com/google/play/integrity/verdicts). Relocking with a custom key gives a locked state but not a certified image. Expect banking and Wallet breakage. Only `MEETS_BASIC_INTEGRITY` is reachable, and it is an opt-in label that apps may ignore.
2. **Hardware key attestation is TEE-signed** (`RootOfTrust.deviceLocked`, `verifiedBootState`, `verifiedBootKey`, patch levels) (https://source.android.com/docs/security/features/keystore/attestation). Faking it means using leaked keys, which is out of bounds and revocable.
3. **Irreversible unlock damage.** Samsung Knox e-fuse (https://docs.samsungknox.com/admin/fundamentals/kbas/kba-360039680233/). Sony TA/DRM key wipe (https://opendevices.sony.net/aosp-on-xperia-open-devices/get-started/unlock-bootloader/ via search summary; **[secondary]** for unrecoverability). OEM-specific Widevine L1 → L3 **[secondary]**. These happen at unlock, before the distro is installed, so the installer must warn.
4. **No verified boot on most devices.** The user-settable root of trust is optional (https://source.android.com/docs/security/features/verifiedboot/device-state). Without it the device runs unlocked/orange permanently.
5. **Firmware, vendor and kernel security patches come only from the OEM.** Keeping stock vendor means the distro can't patch TEE, modem, GPU or kernel CVEs. Compare GrapheneOS's requirement list ("Complete monthly Android Security Bulletin patches … for device support code (firmware, drivers and HALs)", https://grapheneos.org/faq). `MEETS_STRONG_INTEGRITY` explicitly checks the vendor patch age.
6. **Framework/vendor compatibility window.** Each framework supports a bounded set of FCM levels (six or seven) (https://source.android.com/docs/core/architecture/vintf/fcm). An A13-launched device whose OEM stops vendor updates will age out of new GSIs.
7. **OEM proprietary system-side code is not redistributable**: OEM camera app and processing libs, OEM IMS (Shannon/Unisoc), camera extension jars, face unlock. You can extract them from the user's own phone at install time, but you can't ship them. This is legal rather than technical. The quality gap for camera, and VoLTE on Exynos/Tensor/Unisoc without a working FLOSS IMS, are the biggest "out of the box" gaps.
8. **Closed vendor logic that fingerprints the GSI** (camera HALs checking `vendor.gsi.test`, `ro.vendor.gsi.build.flavor`, a package name). Spoofing works, but each device must be discovered empirically. This is an ongoing whack-a-mole rather than a wall.

---

## 5. Testing parity (stock vs distro on the same phone)

Key point: almost all of Google's suites check **conformance** (pass/fail against the CDD/API contract), not **parity**. A parity lab must run the same suite on stock and on the distro and diff the results and the measured values. It also needs its own app-level tests for anything that runs through OEM apps.

| Area | Tool | What it measures | Automation | Parity use / gap | Source |
|---|---|---|---|---|---|
| Camera HAL + framework | **Camera ITS** (in CTS Verifier, `cts/apps/CameraITS`) | "configure the camera in a specific manner, capture one or more shots, and examine the shots to see if they contain the expected image data". Needs target charts and controlled light. Host + DUT over ADB, `CtsVerifier.apk` installed | Host-driven Python, scriptable | Runs through its own capture path, **not the OEM camera app**. It shows whether the GSI framework passes vendor HAL output through intact (metadata, formats, 3A, RAW, per-lens). Run on stock and distro and diff per-test results. It does not measure OEM-app image quality. | https://source.android.com/docs/compatibility/cts/camera-its |
| Camera rig | **ITS-in-a-box**: modular base rig (+ tele extension), chart tablet or paper chart, internal lighting; rig choice by FoV and minimum focus distance | repeatable scenes | rig hardware | The same box can hold the scene for OEM-app A/B captures (UI-automated shutter) that are compared with an IQ metric. The IQ metric tooling (e.g. commercial Imatest) is **unverified** / not researched. | https://source.android.com/docs/compatibility/cts/camera-its-box |
| Camera/gyro sync | **Sensor fusion** test and box | "timestamp accuracy of sensors … camera image sensors and gyroscopes" | rig | Catches timestamp-source quirks (cf. TD `persist.sys.phh.camera.force_timestampsource`); EIS depends on it | https://source.android.com/docs/compatibility/cts/sensor-fusion-quick-start |
| Camera extensions | CameraX extensions test app `camera/integration-tests/extensionstestapp/` + "camera extensions validation tool" | OEM extension library correctness | semi | Confirms the carried-over extension jar + proxy work (§1b) | https://source.android.com/docs/core/camera/camerax-vendor-extensions |
| Manual-ish device features | **CTS Verifier** | APIs "that can't be tested on a stationary device without manual input or positioning, such as audio quality, touchscreen, accelerometer, and camera". Needs a second Android device for BT, Wi-Fi Direct/Aware, UWB, NFC HCE; a Wi-Fi router that can drop internet; SE-UICC for NFC transaction tests | mostly manual | Gives the checklist of what a lab robot must cover. Many tests need a human or actuator. | https://source.android.com/docs/compatibility/cts/verifier |
| Audio latency | Round-trip latency method: noise-burst tone, loopback, normalized correlation. Speaker→mic needs no hardware; 3.5 mm needs the loopback dongle; USB needs an adapter or interface | latency | automated by test software | Run identical configs on stock and distro and diff. Catches the fast-path regressions TD toggles (`persist.sys.phh.disable_fast_audio`) | https://source.android.com/docs/core/audio/latency/measure |
| Audio paths / glitches | **OboeTester** intents: `adb shell am start -n com.mobileer.oboetester/.MainActivity --es test {latency, glitch, data_paths, input, output, cpu_load}`; `data_paths` "will verify input and output streams in many possible configurations" (input presets, channel masks, devices) | latency, glitches, per-path working/not | fully scriptable over ADB, results to file | Best fit for automatically diffing routing (speaker, earpiece, mics, USB) between stock and distro. In-call routing is **not** covered: it needs a live call. | https://github.com/google/oboe/blob/main/apps/OboeTester/docs/AutomatedTesting.md |
| HAL/kernel conformance | **VTS** (Trade Federation): kernel and HAL tests | vendor HAL contract | automated | On a GSI distro the vendor is stock, so VTS mostly re-confirms it. Useful for spotting HALs the distro framework mis-binds. | https://source.android.com/docs/core/tests/vts |
| Framework-on-vendor | **CTS-on-GSI** ("test plan CTS-on-GSI is also reduced for testing vendor interface") | vendor interface with a generic system | automated | The closest official "does this vendor work under a generic system" suite. Run it with the distro image instead of Google's GSI. | https://source.android.com/docs/core/tests/vts/gsi |
| IMS | AOSP `ImsTestService` test app; CTS covers only the framework side: "Tools for verifying the IMS implementation itself are not included since the IMS specifications are extremely large and use special verification equipment. The tests can only verify that the telephony framework properly responds to the ImsService API." | framework↔ImsService | automated | **Gap.** VoLTE/VoWiFi parity needs real SIMs and live calls (registration state, call setup time, audio both ways, SMS over IMS, handover). Alternatively a network simulator (vendor equipment; not researched, **unverified**). | https://source.android.com/docs/core/connect/ims |
| Multi-device (BT, Wi-Fi, calls between phones) | **Mobly**: "Python-based test framework that specializes in supporting test cases that require multiple devices, complex environments, or custom hardware setups" ("not an official Google product") | orchestration | yes | Natural harness for the lab: drive DUT plus a peer phone for calls, BT audio and hotspot | https://github.com/google/mobly |
| Power / battery | Perfetto / Battery Historian (not fetched this session; **unverified** specifics) | energy and wakelocks | yes | Stock-vs-distro drain under a fixed scripted workload | — |

Parity gaps with no off-the-shelf tool: OEM camera **app** output quality (needs your own IQ pipeline in the ITS box); VoLTE/VoWiFi on real carriers; fingerprint/UDFPS (needs an actuator or artificial finger; not researched); display brightness curves (needs a light meter/colorimeter in front of the panel; not researched).

### 5b. Consumer-grade parity kit (design proposal, 2026-11-29)

**Status: design from discussion, not researched against primary sources.** Tools named here that aren't sourced in §5 are **unverified** for fitness: MTF Mapper, OpenCV ArUco, colour-checker detection, the `dumpsys display` brightness/nits fields, the PC acting as a Bluetooth A2DP sink, and matching lighting by ambient light sensor.

**Goal.** Every model gets a parity check against **the user's own stock phone**, not only lab models. "Perfect" means *no detectable regression against your own stock phone*. The user's kit is a printed A4 page, a phone stand (or books), one lamp, a darkenable room, and the PC already used for flashing, with its built-in mic.

**Ordering constraint.** Unlocking wipes userdata, so the installer captures the stock baseline over adb **before unlock**: the structural snapshot (Tier 0) plus the camera and audio sessions below. The adb shell user can run `dumpsys` without root.

**Tiers**

| Tier | Who | Hardware | Catches |
|---|---|---|---|
| 0 · Structural diff | Every user, every install, about 1 min | none | Missing lenses or modes, sensors, IMS registration, audio devices, display modes, fingerprint type. Stock snapshot vs distro snapshot. |
| 1 · Guided checks | User, optional, about 2 min | phone only | Proximity, fingerprint enroll, buttons, one real call |
| 1b · Home kit (below) | User, optional, about 15 min | printed chart, stand, lamp, PC mic | Camera IQ and audio regressions |
| 2 · Lab rig (ITS-in-a-box etc., §5) | Maintainers, popular models | rig | Near-certification image quality, call audio, brightness curves |

Opt-in anonymous aggregation per model+firmware feeds the public compatibility list ("lab-verified" / "verified by N users" / "structural only"). User-reported failures become agent tasks, with the stock-vs-distro diff attached as the bug report.

**Camera: before/after on a printed chart**
- Chart PDF (provided by the distro; Camera ITS already uses printable scene charts, §5):
  - corner **ArUco markers** for page detection, angle correction and distance
  - **slanted-edge squares** for MTF (sharpness)
  - a **gray step ramp** for exposure, noise and dynamic range
  - **colour patches**, measured relative to the gray patches so the result is robust to white-balance drift
- Session, driven by the PC over adb + UI automation, using the **OEM camera app** in both runs:
  - every lens (main, ultrawide, tele, front with the phone turned around)
  - night with the lamp dimmed, portrait, and a 5 s video
- Lighting match: the phone's ambient light sensor logs lux (and colour temperature where the sensor reports it). If session 2 differs beyond a threshold, the user is told to adjust, or to test at night with only the lamp on.
- Metrics:
  - lens and mode presence, resolution, EXIF
  - per-lens MTF (MTF Mapper), noise and DR from the ramp, colour ΔE from the patches
  - video resolution and fps
  - shutter lag, time to first frame
- Result: within tolerance of the user's own stock shots, or flagged. Averaging across users of the same model reduces home-setup noise.

**Audio: mics**
- Speaker → own mic loopback: OboeTester `data_paths` over adb (sourced in §5).
- Speaker and earpiece response: the PC mic records a sweep from the phone on the fixed stand, and the spectra are compared between sessions.
- Bluetooth audio: the PC acts as an A2DP sink and records what the phone sends.
- Call audio: the **project** runs one shared echo test number (answers, plays tones, records the uplink, returns the result). This is a project cost, not a user cost. VoLTE registration is checked structurally, without a call.

**No extra hardware**

| Feature | Method |
|---|---|
| Vibration / haptics | Trigger patterns and record the phone's own accelerometer. Compare amplitude and duration vs stock. |
| Brightness curve | Step the slider and read brightness/nits from `dumpsys display`, vs stock |
| Refresh rate, HDR, display modes | `dumpsys display` / SurfaceFlinger structural diff |
| Sensors | List diff plus a still-on-table sanity check of readings |
| Proximity, fingerprint, buttons | Guided prompts with automatic pass/fail |
| Battery drain | Optional overnight idle run on stock (before unlock) vs distro |

**Limits**
- Home lighting is never identical. Lux matching plus relative metrics catches real regressions (a missing processing step, a soft lens), but can't certify "identical within 1%".
- Night mode and portrait can only be compared roughly at home. Tier 2 stays for that.
- Front camera and macro/tele lenses need different chart distances. The ArUco markers give scale, so the app instructs the distance per lens.

---

### 5c. Test-suite sources (sweep 2026-11-29)

These sources drive `freehop/coverage.py`. Each requirement there cites them by key.

- **LineageOS device support requirements** ([charter](https://raw.githubusercontent.com/LineageOS/charter/main/device-support-requirements.md)) is the most complete list of what must work, each item marked MUST, SHOULD or MAY:
  - media, in-call and speaker audio, plus every audio output stock supports
  - RIL calls and data; emergency calling with a SIM
  - hardware-backed encryption where stock had it
  - Wi-Fi with the same MAC as stock; hotspot
  - MTP and USB tethering
  - GPS
  - Bluetooth with the same MAC as stock
  - front and rear cameras, all lenses (SHOULD); video recording
  - hardware codecs
  - same resolution as stock (density SHOULD)
  - NFC, fingerprint, SD card
  - accelerometer, gyroscope, proximity and light sensors
  - SELinux enforcing
  - no "screen of death", no abnormal battery drain
- **phh / TrebleDroid "Common Issues and fixes"** ([wiki](https://github.com/phhusson/treble_experimentations/wiki/Common-Issues-and-fixes)), the fixes as quoted there:
  - no in-call audio: disable A2DP offload, or "Disable Voice Call In"
  - low maximum brightness: alternate backlight scale, `persist.sys.qcom-brightness`
  - wired headset not detected: `persist.sys.overlay.devinputjack true`
  - fingerprint settings crash: disable the setup wizard
  - fingerprint not detected: `persist.sys.phh.fingerprint.nocleanup true`
  - high refresh rate: the force option
  - Bluetooth connects then disconnects, or crashes SystemUI: A2DP offload; "Show media recommendations"
  - AOD: "Force always on display"
  - no internet at all: `settings put global restricted_networking_mode 0`
- **TrebleDroid issues** ([tracker](https://github.com/TrebleDroid/treble_experimentations/issues)):
  - #200: MediaTek incoming calls never ring. The cause given is `rw-system.sh` rewriting `AT+EAIC=2` to `=3` in `libmtk-ril.so`, so the IMS stack never sees the incoming call. Proposed, not merged.
  - #240 and #235: Qualcomm incoming SMS lost with the screen off.
  - #228: MT6761 BPF broken on 15+, so no Wi-Fi.
  - #239: VPN connect crashes system_server on a 4.14 kernel.
  - #237: Adreno vs a 4.19 kgsl causes a watchdog soft-reboot loop.
  - #225: sec_tsp touch dead after wake.
  - #234: Xiaomi MTK UDFPS enrolment times out.
  - #218: the screen lock never registers.
  - #233: the 3.5 mm jack gives error -38.
- **XDA:** the forum blocks automated fetches (HTTP 403), so only search snippets were read. **Unverified** beyond the snippets:
  - the A04e GSI thread: incoming SMS fail on GSIs 12-14, SIM 2 data partial, a misaligned status bar, TWRP touch issues
  - "Current bugs on phh GSIs": VoLTE, SMS receive, UDFPS, macro and ultrawide cameras, launcher lag at 90 Hz
  - "SIM and service issues": signal flapping, no 4G/5G
- **Deep sleep:** measured as the screen-off uptime/realtime share from `dumpsys batterystats`. The pattern of a wakeup source aborting every suspend comes from [sonim-xp8-gsi #41](https://github.com/ndoo/sonim-xp8-gsi/issues/41). USB keeps many phones awake, so the measurement runs on battery.
- **First A04e session:** all four were found by hand. Each now has its own check:
  - display insets, detected by `resource_values` and `inset_frames`
  - in-call audio route, by the guided test AUD-02
  - the KeyMint patch-level rollback, by preflight `spl` and the `patchlevel_rollback` signature
  - all-client composition with GPU deadline misses, by the probe `client_composition_active` and `sf_*_missed_delta`

## 6. Unverified / open questions

- Licence and provenance of the phh-hosted IMS APKs (`ims-caf-u`, `ims-mtk-u`, …). The `-resigned` naming plus the TrebleDroid trusted-cert patch (https://github.com/TrebleDroid/platform_frameworks_base/commit/a4b66a0c6c) suggest these are re-signed OEM binaries. If so, a distro cannot redistribute them. Floss IMS `me.phh.ims`: licence file not checked.
- ~~Tensor IMS package/partition~~ — answered: `system_ext/priv-app/ShannonIms/ShannonIms.apk` (§1a). Still open: does Floss IMS register VoLTE on Tensor or Exynos with real carriers? Does a Tensor vendor expose `vendor.samsung_slsi.telephony.hardware.radio@1.0::IOemSamsungslsi`?
- Which OEMs (besides Pixel) support `avb_custom_key`-style relocking on Android 13+ launches?
- Which Android release will drop FCM 7 (Android 13 vendors)? When will AOSP drop `PRODUCT_EXTRA_VNDK_VERSIONS` 33/34?
- The AOSP banner now says AOSP source will be published "in Q2 and Q4" starting 2026 (https://source.android.com/docs/security/features/verifiedboot/device-state page header). How does that affect monthly security patching of a GSI distro? Not researched.
- Whether OEMs place `androidx.camera.extensions.impl` in system/system_ext (lost) or vendor (kept), per OEM. Pixel: system_ext/product (lost), confirmed. Others: open.
- AOSP release cadence: "publish source code to AOSP in Q2 and Q4" from 2026 (https://source.android.com/docs/whatsnew/site-updates). How monthly security patches reach a GSI distro between drops was not researched.
- Whether REA's Android tools accept bare framework `.jar`/`.dex`, or only APKs.
- Exact vendor-side semantics of `vendor.camera.aux.packagelist` in QTI camera HALs. TD restarting the provider suggests the HAL reads it.
- Samsung flashing path (Odin/Heimdall, no fastboot) and how vbmeta disabling works there. Not researched from primary sources.
- Widevine behaviour per OEM after unlock (only secondary reports).
- Carrier config/APN source of truth to ship (LOS vs AOSP vs OEM). Not researched in depth.
- Face unlock options. Battery power_profile per device. HDR display quirks. Not researched.
