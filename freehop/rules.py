"""Quirk rules: dossier facts -> package props. Every rule must cite its source.

Rule file (rules/<id>.json):
{
  "id": "mtk-example",
  "status": "proposed" | "confirmed",
  "source": "refs/device_phh_treble/rw-system.sh:123 or https://...",
  "evidence": ["jobs/a04e-poc/decisions/004.json"],
  "when": {"all": [{"fact": "prop:ro.board.platform", "matches": "^mt67"}]},
  "then": {"props": {"persist.sys.phh.example": "true"}},
  "note": "why"
}
Conditions: equals, matches (regex), exists (bool), contains (for list facts), prefix (any
list item starts with). Facts: prop:<name>, hal, app_path, vendor_api_level, platform.
"""
from __future__ import annotations

import re

from .common import RULES, RLError, device_dir, jdump, jload

OPS = {"equals", "matches", "exists", "contains", "prefix"}


def validate(rule: dict) -> None:
    for k in ("id", "status", "source", "when", "then"):
        if k not in rule:
            raise RLError(f"rule missing '{k}': {rule.get('id', '?')}")
    if rule["status"] not in ("proposed", "confirmed"):
        raise RLError(f"rule {rule['id']}: status must be proposed or confirmed")
    src = rule["source"]
    if not (src.startswith("http") or re.match(r"^(refs|research|devices)/\S+:\d+", src)):
        raise RLError(f"rule {rule['id']}: source must be a URL or path:line in refs/, research/ "
                      f"or devices/ (got {src!r})")
    if rule["status"] == "confirmed" and not rule.get("evidence"):
        raise RLError(f"rule {rule['id']}: confirmed rules need evidence (decision/diff paths)")
    conds = rule["when"].get("all")
    if not isinstance(conds, list) or not conds:
        raise RLError(f"rule {rule['id']}: when.all must be a non-empty list")
    for c in conds:
        ops = OPS & set(c)
        if "fact" not in c or len(ops) != 1:
            raise RLError(f"rule {rule['id']}: each condition needs 'fact' and exactly one of {OPS}")
    # Rules key on hardware/software facts shared by many devices (platform, HALs, vendor API,
    # system-side apps). Keying on one model's identity is the device-scope last resort.
    identity = [c["fact"] for c in conds if re.match(
        r"^prop:ro\.(product|build|vendor\.build|system\.build)[\w.]*\.(model|device|name|fingerprint)$|"
        r"^prop:ro\.(product\.)?(model|device)$|^prop:ro\.[\w.]*fingerprint$", c["fact"])]
    if identity:
        if rule.get("scope") != "device" or len(rule.get("why_not_general", "")) < 60:
            raise RLError(f"rule {rule['id']}: conditions on device identity ({', '.join(identity)}) "
                          "make it device-scope. Key it on shared facts instead, or set "
                          "scope=device with why_not_general (last resort).")
    props = rule["then"].get("props", {})
    if not isinstance(props, dict):
        raise RLError(f"rule {rule['id']}: then.props must be an object")


def load_rules() -> list[dict]:
    rules = []
    for p in sorted(RULES.glob("*.json")):
        r = jload(p)
        validate(r)
        rules.append(r)
    return rules


def fact_value(dossier: dict, name: str):
    if name.startswith("prop:"):
        return dossier.get("props", {}).get(name[5:])
    if name == "hal":
        return dossier.get("hals", [])
    if name == "app_path":
        return [a["path"] for a in dossier.get("apps", [])]
    return dossier.get(name)


def matches(rule: dict, dossier: dict) -> bool:
    for c in rule["when"]["all"]:
        v = fact_value(dossier, c["fact"])
        if "exists" in c:
            ok = (v not in (None, [], "")) == bool(c["exists"])
        elif "equals" in c:
            ok = v == c["equals"]
        elif "matches" in c:
            ok = isinstance(v, str) and re.search(c["matches"], v) is not None
        elif "contains" in c:
            ok = isinstance(v, list) and c["contains"] in v
        else:  # prefix
            ok = isinstance(v, list) and any(str(x).startswith(c["prefix"]) for x in v)
        if not ok:
            return False
    return True


def apply(device_id: str) -> dict:
    dossier = jload(device_dir(device_id) / "dossier.json")
    hit, props, conflicts = [], {}, []
    for r in load_rules():
        if matches(r, dossier):
            hit.append({"id": r["id"], "status": r["status"], "source": r["source"]})
            for k, v in r["then"].get("props", {}).items():
                if k in props and props[k] != v:
                    conflicts.append({"prop": k, "values": [props[k], v], "rule": r["id"]})
                props[k] = v
    if conflicts:
        raise RLError(f"rule conflicts: {conflicts}")
    out = {"device": device_id, "rules": hit, "props": props}
    jdump(out, device_dir(device_id) / "package" / "rules-applied.json")
    return out
