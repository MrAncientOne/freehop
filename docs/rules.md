# Rules

A rule turns a repeated decision into data the tools apply on their own: dossier facts → package props. Rules are how the agent's judgement becomes zero-token automation (ARCHITECTURE.md, transition path).

## Scope

Rules are rung 3 of the ladder in AGENTS.md (Generalise first): they key on facts many devices share, such as the platform, HAL instances, vendor API level or system-side apps. A condition on a model, device name or fingerprint makes the rule device-scope. Validation refuses such a rule unless it carries `"scope": "device"` and a `why_not_general` of at least 60 characters, which is the last resort.

## When to write one

A decision has repeated with the same inputs and a passing outcome. That means 3+ times, or on 2 phones. Or a `refs/` source states the mapping outright (e.g. a TrebleDroid preset keyed on a vendor fingerprint).

## Format: `rules/<id>.json`

```json
{
  "id": "mtk-ims-example",
  "status": "proposed",
  "source": "refs/treble_app/app/src/main/java/me/phh/treble/app/Ims.kt:82",
  "evidence": ["jobs/a04e-poc/decisions/007.json", "devices/a04e/diffs/stock--cand-3.json"],
  "when": {"all": [
    {"fact": "prop:ro.board.platform", "matches": "^mt6"},
    {"fact": "hal", "prefix": "vendor.mediatek.hardware.mtkradioex"}
  ]},
  "then": {"props": {"persist.sys.phh.example": "true"}},
  "note": "What it fixes and on which image types it works."
}
```

(The prop and the source line above are placeholders showing the shape.)

- `source` must be a URL or `path:line` under `refs/`, `research/` or `devices/`. Validation refuses anything else, so a rule always leads back to where its mapping came from.
- `status`: `proposed` until a diff confirms it on a device. `confirmed` requires `evidence`.
- Facts:
  - `prop:<name>` (a dossier prop)
  - `hal` (a list of HAL instances)
  - `app_path` (a list of system-side APK paths)
  - `platform`, `vendor_api_level`
- Conditions (exactly one per entry): `equals`, `matches` (regex), `exists`, `contains` (list membership), `prefix` (any list item starts with).
- Conflicting props from two matching rules make `./rl rules apply` fail. Resolve the conflict by making the conditions more specific.

`./rl rules check` validates every rule. Run it after writing one.
