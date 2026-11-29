"""No stock baseline yet: judge a candidate against the stock FIRMWARE instead of the stock phone.

Two sources, both clearly weaker than a stock snapshot and labelled so:
  - static stock facts from the dossier (what stock firmware declares): vendor HALs, declared
    features, and the values stock overlay APKs set. Written as the pseudo-snapshot
    `stock-static` (via: dossier), so the ordinary diff runs against it.
  - candidate-only checks that need no comparison: crashing processes, SELinux not enforcing,
    stopped vendor services, SELinux denials, system-level crashes, no validated network,
    facts that came back unknown.

Every finding here is a SUSPECT (inferred), not a proven regression: a declared HAL may be lazy,
a feature may be declared by a partition the GSI replaces on purpose, and a candidate-only
problem may happen on stock too. The verdict is always NO-BASELINE, never PASS.
"""
from __future__ import annotations

from .common import RLError, device_dir, jdump, jload, now
from .snapshot import norm_value

STATIC = "stock-static"


def static_facts(dossier: dict) -> dict:
    vals = dossier.get("overlay_values") or {}
    return {
        "hals": sorted(dossier.get("hals") or []) or None,
        "features": dossier.get("declared_features") or None,
        "resource_values": {k: norm_value(v) for k, v in vals.items()} or None,
    }


def ensure_static(device: str) -> str:
    """Write devices/<id>/snapshots/stock-static.json from the dossier; return its label."""
    dz = jload(device_dir(device) / "dossier.json", default={})
    if not dz:
        raise RLError("no stock baseline and no dossier: intake the stock firmware first (the "
                      "dossier is the only stock reference without a stock snapshot)",
                      kind="prerequisite", repair="intake <job> <device> --firmware <stock firmware>")
    facts = static_facts(dz)
    if not any(facts.values()):
        raise RLError("the dossier has no HALs, features or overlay values to compare against",
                      kind="prerequisite", repair="rebuild the dossier with aapt2 available "
                                                  "(./rl tools fetch build-tools)")
    jdump({"device": device, "label": STATIC, "taken": now(), "via": "dossier",
           "note": "static stock facts from firmware files, not a stock phone", "facts": facts},
          device_dir(device) / "snapshots" / f"{STATIC}.json")
    return STATIC


def candidate_only(cand: dict) -> list[dict]:
    """Problems visible on the candidate alone. Severity 'suspect': stock may do the same."""
    out = []

    def add(fact, item, why):
        out.append({"fact": fact, "status": "suspect", "severity": "suspect", "item": item,
                    "why": why})
    if cand.get("selinux") and cand["selinux"] != "Enforcing":
        add("selinux", cand["selinux"], "stock Android ships Enforcing")
    for p in cand.get("crashing_processes") or []:
        add("crashing_processes", p, "in the crash buffer since boot")
    for svc, state in sorted((cand.get("init_services") or {}).items()):
        if state in ("restarting", "stopped") and svc.startswith(("vendor.", "hal_", "android.hardware")):
            add("init_services", f"{svc}: {state}", "vendor service not running")
    for tag, n in sorted((cand.get("dropbox_crashes") or {}).items()):
        if tag in ("system_server_crash", "system_server_watchdog", "SYSTEM_RESTART", "system_server_anr",
                   "system_app_native_crash", "SYSTEM_TOMBSTONE"):
            add("dropbox_crashes", f"{tag}: {n}", "system-level crash recorded")
    if cand.get("avc_denials"):
        add("avc_denials", f"{len(cand['avc_denials'])} distinct denials",
            "may be normal for this vendor: compare once a stock snapshot exists")
    if cand.get("validated_transports") == []:
        add("validated_transports", "none", "no network has internet")
    for i, s in enumerate(cand.get("sim_states") or []):
        if s not in ("READY", "ABSENT", "NOT_READY", ""):
            add("sim_states", f"slot {i}: {s}", "SIM present but not READY")
    if cand.get("client_composition_active"):
        add("client_composition_active", True, "every layer composed on the GPU")
    return out


def summarise(diff: dict, cand: dict) -> dict:
    """Turn a diff against stock-static into suspects; add candidate-only checks."""
    suspects = []
    for f in diff["findings"]:
        if f["severity"] == "regression":
            suspects.append({**f, "severity": "suspect",
                             "why": "differs from what the stock firmware declares (static)"})
    suspects += candidate_only(cand)
    unknown = sorted(k for k, v in cand.items() if v is None)
    return {"verdict": "NO-BASELINE", "suspects": len(suspects), "findings": suspects,
            "unknown_facts": unknown,
            "caveat": "inferred, not proven: no stock snapshot. Capture the stock baseline to turn "
                      "these into a verdict."}
