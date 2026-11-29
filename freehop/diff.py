"""Compare two snapshots (baseline = stock, candidate = GSI). The diff computes the verdict."""
from __future__ import annotations

import fnmatch

from .common import WORK, device_dir, jdump, jload, stamp

# fact -> (kind, severity). severity "regression" counts toward the verdict; "info" never does.
FACT_RULES: dict[str, tuple[str, str]] = {
    "features": ("set", "regression"),
    "hals": ("set", "regression"),
    "services": ("set", "info"),          # OEM framework services are expected to differ
    "camera_ids": ("set", "regression"),
    "camera_count": ("count", "regression"),
    "sensor_types": ("set", "regression"),
    "display_modes": ("set", "regression"),
    "hdr_types": ("set", "regression"),
    "audio_devices": ("set", "regression"),
    "voice_reg": ("state", "regression"),
    "data_reg": ("state", "regression"),
    "ims_registered": ("bool", "regression"),
    "fingerprint_service": ("bool", "regression"),
    "fingerprint_sensor_types": ("set", "regression"),
    "face_service": ("bool", "info"),
    "vibrator_service": ("bool", "regression"),
    "wifi_enabled": ("bool", "regression"),
    "bluetooth_enabled": ("bool", "regression"),
    "nfc_service": ("bool", "regression"),
    "battery_present": ("bool", "regression"),
    # values of every resource the stock OEM overlays change (dossier overlay_keys)
    "resource_values": ("map", "regression"),
}


def _excepted(exceptions: list[dict], fact: str, item: str) -> str | None:
    for e in exceptions:
        if e.get("fact") == fact and fnmatch.fnmatchcase(item, e.get("item", "*")):
            return e.get("reason", "no reason given")
    return None


def compare(base: dict, cand: dict, exceptions: list[dict] | None = None) -> dict:
    """Pure function over two facts dicts."""
    exceptions = exceptions or []
    findings = []
    for fact, (kind, sev) in FACT_RULES.items():
        b, c = base.get(fact), cand.get(fact)
        if b is None or c is None:
            findings.append({"fact": fact, "status": "unknown", "severity": "info",
                             "baseline": b, "candidate": c})
            continue
        if kind == "set":
            for item in sorted(set(b) - set(c)):
                findings.append(_finding(fact, "missing", sev, item, exceptions))
            for item in sorted(set(c) - set(b)):
                findings.append({"fact": fact, "status": "extra", "severity": "info", "item": item})
        elif kind == "map":
            for key in sorted(set(b) & set(c)):
                if b[key] != c[key]:
                    findings.append(_finding(fact, "differs", sev, f"{key}: {b[key]} -> {c[key]}",
                                             exceptions))
        elif kind == "count" and c < b:
            findings.append(_finding(fact, "fewer", sev, f"{c} < {b}", exceptions))
        elif kind == "bool" and b is True and c is not True:
            findings.append(_finding(fact, "lost", sev, f"{b} -> {c}", exceptions))
        elif kind == "state" and b == "IN_SERVICE" and c != "IN_SERVICE":
            findings.append(_finding(fact, "lost", sev, f"{b} -> {c}", exceptions))
    regressions = [f for f in findings if f["severity"] == "regression"]
    return {
        "verdict": "PASS" if not regressions else "FAIL",
        "regressions": len(regressions),
        "excepted": sum(1 for f in findings if f.get("excepted")),
        "unknown": sorted(f["fact"] for f in findings if f["status"] == "unknown"),
        "findings": findings,
    }


def _finding(fact, status, sev, item, exceptions):
    reason = _excepted(exceptions, fact, str(item))
    f = {"fact": fact, "status": status, "severity": "info" if reason else sev, "item": item}
    if reason:
        f["excepted"] = reason
    return f


def run_diff(device_id: str, baseline: str, candidate: str) -> dict:
    snaps = device_dir(device_id) / "snapshots"
    b = jload(snaps / f"{baseline}.json")
    c = jload(snaps / f"{candidate}.json")
    exc = jload(device_dir(device_id) / "diff-exceptions.json", default=[])
    result = compare(b["facts"], c["facts"], exc)
    result.update({"device": device_id, "baseline": baseline, "candidate": candidate})
    out = WORK / "diffs" / device_id / f"{baseline}--{candidate}-{stamp()}.json"
    jdump(result, out)
    latest = device_dir(device_id) / "diffs" / f"{baseline}--{candidate}.json"
    jdump(result, latest)
    result["written"] = str(latest)
    return result


def summary_lines(result: dict) -> list[str]:
    lines = [f"verdict: {result['verdict']}  regressions: {result['regressions']}  "
             f"excepted: {result['excepted']}  unknown facts: {', '.join(result['unknown']) or '-'}"]
    for f in result["findings"]:
        if f["severity"] == "regression":
            lines.append(f"  REGRESSION {f['fact']}: {f['status']} {f.get('item', '')}")
    return lines
