"""freehop MCP server: the pipeline as a few coarse stage tools.

Profiles:
  consumer    - Pipeline 2: adapt a chosen GSI to your phone and check it against stock.
  maintainer  - consumer tools + investigate/change/search/rules (Pipeline 1 work).

Run: .venv/bin/python -m freehop.mcp_server --profile maintainer
Run mode (unattended): give the agent ONLY these tools (no shell), so the guardrails in the
tools are the boundary. Dev mode: shell + these tools, while the tools are being fixed.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer

from . import stages

INSTRUCTIONS = """\
freehop: make a GSI chosen by the human run on their phone as close to stock as possible.
Rules (full text in AGENTS.md):
- Start every session with `status` (with the job name). It is the source of truth; your
  memory or a compacted summary is not.
- The human always chooses the image. Physical, Odin/Heimdall, bootloader and allowlist
  steps go through `human`; then stop.
- Verdicts come from `evaluate` and `wait`, never from your own reading.
- Every name you put into a change (prop, path, HAL) must come from evidence: `investigate`,
  `search_refs`, `read_artifact`. Cite it in `evidence`.
- One change per attempt; three attempts per feature.
- `deploy` returns at once; then call `wait`, which blocks (costs nothing while it waits).
- A result with "error" and "exit_code" 2 is a guardrail refusal: the refusal is the answer.
"""


async def _call(fn, *a, **kw) -> dict:
    return await anyio.to_thread.run_sync(lambda: stages._safe(fn, *a, **kw))


def build(profile: str) -> MCPServer:
    srv = MCPServer(name=f"freehop-{profile}", instructions=INSTRUCTIONS)

    @srv.tool()
    async def status(job: str | None = None) -> dict[str, Any]:
        """Environment health, jobs, and (with job) the exact job state, next step, recent
        decisions, pending human step, running deploy and latest diff. Call first."""
        return await _call(stages.status, job)

    @srv.tool()
    async def intake(job: str, device: str, firmware: str | None = None,
                     image: str | None = None, note: str = "") -> dict[str, Any]:
        """Create the job if needed. firmware: stock firmware path -> extract + dossier.
        image: the human's chosen GSI -> classify (trebledroid / aosp-gsi / not-gsi)."""
        return await _call(stages.intake, job, device, firmware, image, note)

    @srv.tool()
    async def capture_baseline(job: str, label: str) -> dict[str, Any]:
        """Phone running stock: two snapshots + stock-vs-stock diff; sets the baseline if stable.
        label e.g. 'stock-<build>'."""
        return await _call(stages.capture_baseline, job, label)

    @srv.tool()
    async def prepare(job: str) -> dict[str, Any]:
        """Apply rules and inject the device package into the chosen image (data only)."""
        return await _call(stages.prepare, job)

    @srv.tool()
    async def decide(job: str, action: str, question: str, options: list[str], choice: str,
                     reason: str, evidence: list[str], feature: str | None = None,
                     scope: str | None = None, why_not_general: str | None = None) -> dict[str, Any]:
        """Record a decision before acting. action: flash | wipe | download-flash | restore-stock | give-up |
        rule | code-change | parser-change | other. flash/wipe decisions authorise one deploy."""
        return await _call(stages.decide, job, action, question, options, choice, reason,
                           evidence, feature, scope, why_not_general)

    @srv.tool()
    async def deploy(job: str, flash_decision: str, wipe_decision: str | None = None,
                     boot_timeout: int = 900) -> dict[str, Any]:
        """Start in the background: to fastbootd, flash system, wipe (if a wipe decision is
        given), reboot, wait for boot, capture logs on failure. Returns at once; then call wait."""
        return await _call(stages.deploy, job, flash_decision, wipe_decision, boot_timeout)

    @srv.tool()
    async def wait(job: str, max_minutes: float = 10) -> dict[str, Any]:
        """Block until the running deploy finishes (or max_minutes). Returns boot result and,
        on failure, the top log signatures."""
        return await _call(stages.wait, job, max_minutes)

    @srv.tool()
    async def download_check(job: str) -> dict[str, Any]:
        """Samsung only: reboot the allowlisted phone into download mode and read its partition
        table (Heimdall). Required once before download_flash. The phone reboots afterwards."""
        from . import download
        return await _call(download.check, job)

    @srv.tool()
    async def download_flash(job: str, partition: str, source: dict[str, Any],
                             decision: str) -> dict[str, Any]:
        """Samsung only: flash `recovery` or `vbmeta` in download mode (needs a 'download-flash'
        decision). source: {kind: stock} | {kind: published, url: https://dl.twrp.me/...,
        sha256: <publisher digest>} | {kind: vbmeta-off}. The tool verifies the digest and keeps
        the stock image as rollback. After a recovery flash, one button press is a human step;
        then call download_verify."""
        from . import download
        return await _call(download.flash, job, partition, source, decision,
                           partition != "recovery")

    @srv.tool()
    async def download_verify(job: str) -> dict[str, Any]:
        """After a recovery flash and the button press: is the phone in the new recovery
        (ro.twrp.version), and does fastbootd come up with the allowlisted product?"""
        from . import download
        return await _call(download.verify, job)

    @srv.tool()
    async def evaluate(job: str) -> dict[str, Any]:
        """Snapshot the booted candidate and diff it against the stock baseline. The verdict."""
        return await _call(stages.evaluate, job)

    @srv.tool()
    async def guided_next(job: str, label: str | None = None) -> dict[str, Any]:
        """The next guided session: tests sharing one setup, only those that can still prove an
        unproven requirement (adb-decidable ones are recorded automatically). Show the human
        `setup` and each test's `steps` and `passes`, then guided_record the whole session."""
        return await _call(stages.guided_next, job, label)

    @srv.tool()
    async def guided_record(job: str, results: dict[str, Any], label: str | None = None) -> dict[str, Any]:
        """Record a whole session: {test_id: "pass"|"na"|"skip"} or {test_id: {"result": "fail",
        "note": "what the human saw or heard"}}. Returns the next session."""
        return await _call(stages.guided_record, job, results, label)

    @srv.tool()
    async def coverage_status(job: str, label: str | None = None) -> dict[str, Any]:
        """The guarantee: requirements proven / regressed (with the lead to follow) / unproven
        (with the cheapest checks that would prove them)."""
        return await _call(stages.coverage_status, job, label)

    @srv.tool()
    async def soak_start(job: str) -> dict[str, Any]:
        """PWR-01 deep-sleep test: reset battery stats; then the human unplugs for an hour."""
        return await _call(stages.soak_start, job)

    @srv.tool()
    async def soak_finish(job: str, label: str | None = None) -> dict[str, Any]:
        """After the hour on battery: read screen-off awake share and drain, record PWR-01."""
        return await _call(stages.soak_finish, job, label)

    @srv.tool()
    async def draft_issue(job: str, title: str, symptom: str, stock_behaviour: str,
                          proposal: dict[str, Any], evidence_paths: list[str] | None = None,
                          workaround: str = "", sources: list[str] | None = None) -> dict[str, Any]:
        """A regression nothing caught: draft the GitHub issue (every field of the regression form,
        evidence scrubbed). A PERSON files it with the returned command; the AI never files,
        labels or approves issues. proposal: {requirement, new, checks, rung, why_not_general?}."""
        from .governance import draft_issue as di
        return await _call(di, job, title, symptom, stock_behaviour, proposal,
                           evidence_paths or [], workaround, sources or [])

    @srv.tool()
    async def record_outcome(job: str, decision: str, result: str, evidence: list[str],
                             note: str = "") -> dict[str, Any]:
        """Record what a decision led to. result: pass | fail | partial | abandoned."""
        return await _call(stages.record_outcome, job, decision, result, evidence, note)

    @srv.tool()
    async def read_artifact(path: str, start: int = 1, lines: int = 120) -> dict[str, Any]:
        """Read a slice of a file under work/, devices/, jobs/, refs/, research/, docs/, rules/."""
        return await _call(stages.read_artifact, path, start, lines)

    @srv.tool()
    async def human(job: str, instructions: str) -> dict[str, Any]:
        """Write exact instructions for a human step (jobs/<job>/HUMAN.md). Then stop."""
        return await _call(stages.human, job, instructions)

    @srv.tool()
    async def finish(job: str) -> dict[str, Any]:
        """Write REPORT.md and list decisions that repeated with passing outcomes (rule candidates)."""
        return await _call(stages.finish, job)

    if profile == "maintainer":
        @srv.tool()
        async def investigate(job: str, fact: str) -> dict[str, Any]:
            """Evidence bundle for one regressed fact: stock-vs-candidate raw diff, filtered log
            signatures, reference and research hits, stock blob candidates."""
            return await _call(stages.investigate, job, fact)

        @srv.tool()
        async def change(job: str, feature: str, edit: dict[str, Any], question: str,
                         options: list[str], choice: str, reason: str,
                         evidence: list[str], scope: str,
                         why_not_general: str = "") -> dict[str, Any]:
            """Record a package-change decision and apply ONE validated edit. edit keys:
            set_props {k:v}, unset_props [k], add_files [{src: 'firmware:...'|'pkg:...', dest:
            '/system/...', mode?, context?, why?}], remove_files [dest], add_overlays [name],
            add_exceptions [{fact, item, reason, evidence}].
            scope: generic (a mechanism that works for any device, e.g. stock_value_overlays) |
            family (keyed on hardware/vendor facts shared by many devices) | device (LAST resort:
            why_not_general must name what generic and family options were tried and why they fail)."""
            return await _call(stages.change, job, feature, edit, question, options, choice,
                               reason, evidence, scope, why_not_general)

        @srv.tool()
        async def stock_value_overlays(device: str) -> dict[str, Any]:
            """Generic fix for resource_values regressions: write static RROs that restore the
            stock values (from the latest diff). Then change(add_overlays) + prepare."""
            from .overlay import stock_value_overlays as svo
            return await _call(svo, device, None)

        @srv.tool()
        async def propose_coverage(issue: int, requirement: dict[str, Any], fixtures: dict[str, str],
                                   new_sources: dict[str, str] | None = None) -> dict[str, Any]:
            """Grow the coverage map from a regression no check caught: a requirement document
            (id, requirement, level, sources, proofs, indicators, on_fail, found{symptom,
            platform}), fixtures {name.txt: path under work/ of the real output}. Fixtures are
            scrubbed of identifiers. The checks must exist (add detector + test first).
            Writes a PR body. Refused unless `issue` is open and a maintainer added `approved`
            after discussion (CONTRIBUTING.md): never start before that."""
            from . import coverage
            from .common import LAB, ROOT, WORK, jload
            texts = {}
            for name, path in fixtures.items():
                p = (ROOT / path).resolve()
                if not str(p).startswith(str(WORK.resolve())):
                    return {"error": "fixtures come from work/ (raw snapshots and logs)", "exit_code": 2}
                texts[name] = p.read_text(errors="replace")
            serials = [d.get("serial", "") for d in jload(LAB / "devices.json", default={}).get("devices", [])]
            return await _call(coverage.propose, requirement, texts, new_sources, serials, issue)

        @srv.tool()
        async def coverage_pr(requirement_id: str, base: str = "main") -> dict[str, Any]:
            """Open the pull request for a coverage change. Refused unless a PERSON verified it on
            real hardware with real builds (`./rl coverage verify`, human only) and nothing changed
            since. Never ask the human to skip verification; there is no way around it."""
            from . import verify
            return await _call(verify.pr, requirement_id, base)

        @srv.tool()
        async def search_refs(query: str, max_hits: int = 20) -> dict[str, Any]:
            """Case-insensitive fixed-string search in refs/ and research/; returns path:line hits."""
            return await _call(stages.search_refs, query, max_hits)

        @srv.tool()
        async def refs_fetch() -> dict[str, Any]:
            """Clone or update the reference sources (TrebleDroid, extract-utils, phh wiki)."""
            from .misc import refs_fetch as rf
            return await _call(rf, None)

        @srv.tool()
        async def tools_fetch(names: list[str] | None = None) -> dict[str, Any]:
            """Fetch verified external tools into tools/vendor/ (default: platform-tools,
            payload-dumper-go, avbtool; others: build-tools, jadx, apktool, node)."""
            from .tools import fetch
            return await _call(fetch, names)

        @srv.tool()
        async def propose_rule(rule: dict[str, Any]) -> dict[str, Any]:
            """Write rules/<id>.json as 'proposed'. Needs id, source (URL or refs/...:line),
            evidence, when.all conditions and then.props (docs/rules.md)."""
            return await _call(stages.propose_rule, rule)

    return srv


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="freehop-mcp")
    p.add_argument("--profile", choices=["consumer", "maintainer"], default="maintainer")
    a = p.parse_args(argv)
    print(f"freehop MCP server ({a.profile}) on stdio", file=sys.stderr)
    build(a.profile).run()


if __name__ == "__main__":
    main()
