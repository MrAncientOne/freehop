"""What the suite must catch, where each requirement comes from, and which checks catch it.

A check is a diff fact (snapshot, detector or probe; see diff.FACT_RULES), a log signature
(logs.SIGNATURES), a preflight check (stages), or a guided test id (guided.TESTS).
tests/test_coverage.py fails if any requirement has no check, any check doesn't exist, or any
check isn't tied to a requirement, so the suite and this map can't drift apart.

When a regression is found that no check caught (or a human had to point at it), add the
requirement here with its source, then the detector, then the test (AGENTS.md, Generalise first).
"""

SOURCES = {
    "LOS": "https://raw.githubusercontent.com/LineageOS/charter/main/device-support-requirements.md",
    "PHH-WIKI": "https://github.com/phhusson/treble_experimentations/wiki/Common-Issues-and-fixes",
    "TD-200": "https://github.com/TrebleDroid/treble_experimentations/issues/200",
    "TD-240": "https://github.com/TrebleDroid/treble_experimentations/issues/240",
    "TD-235": "https://github.com/TrebleDroid/treble_experimentations/issues/235",
    "TD-225": "https://github.com/TrebleDroid/treble_experimentations/issues/225",
    "TD-228": "https://github.com/TrebleDroid/treble_experimentations/issues/228",
    "TD-237": "https://github.com/TrebleDroid/treble_experimentations/issues/237",
    "TD-239": "https://github.com/TrebleDroid/treble_experimentations/issues/239",
    "TD-218": "https://github.com/TrebleDroid/treble_experimentations/issues/218",
    "TD-233": "https://github.com/TrebleDroid/treble_experimentations/issues/233",
    "TD-234": "https://github.com/TrebleDroid/treble_experimentations/issues/234",
    "XDA-A04E": "https://xdaforums.com/t/custom-recovery-gsi-how-to-install-twrp-and-gsis-in-the-a04e.4640124/",
    "XDA-PHH-BUGS": "https://xdaforums.com/t/current-bugs-on-phh-gsi-roms.4657986/",
    "XDA-SIM": "https://xdaforums.com/t/sim-and-service-issues-on-most-gsi-roms.4609741/",
    "A04E-SESSION": "notes: first A04e session 2026-11-29 (display insets, call audio, KeyMint SPL, UI jank)",
    "CATALOG": "research/gsi-quirk-catalog.md",
    "SUSPEND": "https://github.com/ndoo/sonim-xp8-gsi/issues/41",
}

# id: (requirement, level, [sources], [checks])
REQUIREMENTS: dict[str, tuple[str, str, list[str], list[str]]] = {
    # audio
    "audio-media": ("Media audio playback", "MUST", ["LOS"], ["AUD-01", "audio_devices"]),
    "audio-call": ("In-call audio (earpiece) both directions", "MUST",
                   ["LOS", "PHH-WIKI", "A04E-SESSION"], ["AUD-02"]),
    "audio-speaker": ("Speakerphone", "MUST", ["LOS"], ["AUD-03"]),
    "audio-mic": ("Microphones, incl. during video", "SHOULD", ["LOS", "CATALOG"], ["AUD-04", "AUD-05"]),
    "audio-outputs": ("Every output stock supports (jack, USB-C, Bluetooth)", "MUST",
                      ["LOS", "PHH-WIKI", "TD-233"], ["AUD-06", "AUD-07", "NET-05", "audio_devices"]),
    "audio-ring": ("Ringtone and notification sound", "MUST", ["LOS"], ["AUD-08"]),
    # telephony
    "ril-calls": ("RIL calls and data", "MUST", ["LOS", "XDA-SIM"],
                  ["TEL-02", "TEL-06", "voice_reg", "data_reg", "sim_states", "network_types"]),
    "ril-incoming": ("Incoming calls ring (MTK EAIC rewrite breaks this)", "MUST",
                     ["TD-200"], ["TEL-03"]),
    "ril-sms": ("SMS send and receive, also with the screen off", "MUST",
                ["XDA-A04E", "XDA-PHH-BUGS", "TD-240", "TD-235"], ["TEL-04", "TEL-05"]),
    "ril-emergency": ("Emergency calling numbers present (never dialled in tests)", "MUST",
                      ["LOS"], ["TEL-10", "emergency_numbers"]),
    "ril-sim-slots": ("Every SIM slot as on stock", "MUST", ["XDA-A04E", "XDA-SIM"], ["TEL-01", "TEL-09", "sim_states"]),
    "ims": ("VoLTE / VoWiFi where stock had it", "SHOULD", ["CATALOG", "XDA-PHH-BUGS"],
            ["TEL-07", "TEL-08", "ims_registered"]),
    # encryption, security
    "crypto": ("Encryption as stock (hardware-backed, FBE/metadata)", "MUST", ["LOS"],
               ["SEC-03", "crypto_state", "crypto_type", "metadata_encryption"]),
    "keystore-spl": ("Candidate patch level not older than the keys on userdata (else no unlock)", "MUST",
                     ["A04E-SESSION", "CATALOG"], ["preflight:spl", "sig:patchlevel_rollback", "sig:data_unlock_failed"]),
    "lockscreen": ("Screen lock set, survives reboot", "MUST", ["TD-218"], ["SEC-01"]),
    "selinux": ("SELinux enforcing, no new denials", "MUST", ["LOS"], ["selinux", "avc_denials"]),
    "fingerprint": ("Fingerprint enrol and unlock", "MUST", ["LOS", "PHH-WIKI", "TD-234"],
                    ["SEC-02", "fingerprint_service", "fingerprint_sensor_types"]),
    "face": ("Face unlock where a vendor face HAL exists (usually an OEM app: info only)", "INFO",
             ["CATALOG"], ["face_service"]),
    # connectivity
    "wifi": ("Wi-Fi works with internet, same bands", "MUST", ["LOS", "PHH-WIKI"],
             ["NET-01", "wifi_enabled", "wifi_enable_ok", "validated_transports", "wifi_scan_count",
              "wifi_bands_seen"]),
    "wifi-mac": ("Wi-Fi MAC same as stock", "MUST", ["LOS"], ["wifi_mac_hash"]),
    "wifi-bpf": ("Networking on old kernels (BPF) and VPN don't crash system_server", "MUST",
                 ["TD-228", "TD-239"], ["validated_transports", "crashing_processes", "dropbox_crashes"]),
    "hotspot": ("Wi-Fi hotspot", "MUST", ["LOS"], ["NET-02", "tetherable"]),
    "usb-mtp": ("USB MTP file access", "MUST", ["LOS"], ["NET-03", "usb_config"]),
    "usb-tether": ("USB tethering where stock had it", "MUST", ["LOS"], ["NET-04", "tetherable"]),
    "bt": ("Bluetooth works, audio stable, SystemUI stable", "MUST", ["LOS", "PHH-WIKI", "TD-228"],
           ["NET-05", "NET-06", "bluetooth_enabled", "bt_enable_ok", "bt_profiles", "a2dp_offload_disabled"]),
    "bt-mac": ("Bluetooth MAC same as stock", "MUST", ["LOS"], ["bt_mac_hash"]),
    "bt-tether": ("Bluetooth tethering", "SHOULD", ["LOS"], ["NET-07"]),
    "nfc": ("NFC where stock had it", "MUST", ["LOS", "PHH-WIKI"], ["NET-08", "nfc_service", "nfc_enable_ok"]),
    "gps": ("GPS where stock had it", "MUST", ["LOS"], ["NET-09", "location_providers", "gnss_hardware"]),
    # camera, media
    "camera": ("Front and rear cameras; all lenses stock had", "MUST/SHOULD", ["LOS", "XDA-PHH-BUGS", "CATALOG"],
               ["CAM-01", "CAM-02", "camera_ids", "camera_count", "camera_opened_ids"]),
    "video": ("Video recording front and rear", "MUST", ["LOS"], ["CAM-03", "hw_encoder_ok"]),
    "flash": ("Flash and torch", "SHOULD", ["CATALOG"], ["CAM-04"]),
    "camera-quality": ("Photo quality parity", "SHOULD", ["CATALOG"], ["CAM-05"]),
    "codecs": ("Hardware encode/decode as stock", "MUST", ["LOS"], ["MED-01", "hw_encoder_ok", "hals"]),
    # display, input, sensors
    "display-res": ("Same resolution (and density) as stock", "MUST/SHOULD", ["LOS"],
                    ["display_size", "display_density", "display_modes"]),
    "display-insets": ("Status bar / cutout / corners as stock", "MUST",
                       ["A04E-SESSION", "XDA-A04E", "CATALOG"], ["DSP-01", "resource_values", "inset_frames"]),
    "brightness": ("Full brightness range, auto-brightness", "MUST", ["PHH-WIKI", "CATALOG"],
                   ["DSP-02", "DSP-03", "resource_values"]),
    "refresh": ("Refresh rates as stock", "SHOULD", ["PHH-WIKI", "XDA-PHH-BUGS"], ["DSP-05", "display_modes"]),
    "hdr": ("HDR10 where stock had it", "SHOULD", ["LOS"], ["hdr_types"]),
    "ui-smooth": ("UI as smooth as stock (composition, missed frames)", "MUST",
                  ["A04E-SESSION", "XDA-PHH-BUGS"],
                  ["ui_janky_pct_settings", "ui_p90_ms_settings", "ui_janky_pct_shade", "ui_p90_ms_shade",
                   "sf_gpu_missed_delta", "sf_hwc_missed_delta", "client_composition_active", "client_composition"]),
    "touch-wake": ("Touch works after wake (sec_tsp)", "MUST", ["TD-225", "XDA-A04E"],
                   ["DSP-04", "input_devices"]),
    "wake-gestures": ("DT2W / AOD as stock", "SHOULD", ["PHH-WIKI"], ["DSP-06"]),
    "sensors": ("Accelerometer, gyroscope, proximity, light", "MUST", ["LOS"],
                ["SNS-01", "SNS-02", "SNS-03", "DSP-03", "sensor_types"]),
    "vibration": ("Vibration", "MUST", ["CATALOG"], ["SNS-04", "vibrator_service", "vibrator_cmd_ok"]),
    "keys": ("Hardware keys", "MUST", ["CATALOG"], ["KEY-01", "input_devices"]),
    "sdcard": ("SD card where the phone has a slot", "MUST", ["LOS"], ["STO-01", "volumes"]),
    # power, stability, platform
    "deep-sleep": ("Suspends with the screen off; no abnormal drain", "MUST", ["LOS", "SUSPEND"],
                   ["PWR-01", "suspend_success"]),
    "charging": ("Charging, offline charging", "MUST", ["CATALOG"], ["PWR-02", "battery_present"]),
    "boot": ("Boots reliably; boot time similar to stock", "MUST", ["LOS", "TD-237"],
             ["STB-01", "boot_ms", "sig:boot_failure"]),
    "stability": ("No screen-of-death, no crash loops, vendor services stay up", "MUST", ["LOS", "TD-237"],
                  ["STB-02", "crashing_processes", "dropbox_crashes", "init_services", "hals"]),
    "vintf": ("Vendor HALs all bound (VINTF)", "MUST", ["CATALOG"], ["hals", "services", "features", "sig:vintf"]),
    "oem-overlays": ("OEM overlay values carried over", "MUST", ["A04E-SESSION", "CATALOG"], ["resource_values"]),
    "patch-levels": ("Patch levels recorded", "INFO", ["LOS"], ["system_spl", "vendor_spl"]),
    "media-playback": ("Video playback and streaming", "MUST", ["LOS"], ["MED-01"]),
    "tests-identical": ("Same checks on stock and candidate", "MUST", ["CATALOG"], ["identity"]),
    "gpu-renderer": ("GPU driver in use as on stock", "SHOULD", ["A04E-SESSION"], ["gles_renderer"]),
}

PRE_CHECKS = {"preflight:spl"}
