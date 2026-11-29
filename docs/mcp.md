# freehop MCP server

The pipeline as a few coarse **stage tools**. Each stage groups the steps that need no judgement and returns a short summary. Detail stays on disk, and `read_artifact` fetches a slice when one is needed. The agent keeps only the judgement calls: reading `investigate`, choosing a `change`, giving up, writing human steps.

Start it with `./rl-mcp --profile maintainer|consumer` (stdio). Claude Code picks it up from `.mcp.json`. Any MCP client can launch the same command. The CLI (`./rl status|prepare|deploy|evaluate|investigate`) calls the same functions in `freehop/stages.py`, so both paths share one implementation.

## Profiles

| Tool | consumer | maintainer | Groups |
|---|---|---|---|
| `status(job?)` | ✓ | ✓ | doctor, jobs, exact job state, next step, recent decisions, pending human step, running deploy, latest diff |
| `intake(job, device, firmware?, image?)` | ✓ | ✓ | job creation, firmware extract + dossier, image classify + version check |
| `capture_baseline(job, label)` | ✓ | ✓ | two stock snapshots + stock-vs-stock stability diff |
| `prepare(job)` | ✓ | ✓ | rules apply + package inject + verify |
| `decide(...)` | ✓ | ✓ | decision record (flash, wipe, give-up, ...) |
| `deploy(job, flash_decision, wipe_decision?)` | ✓ | ✓ | background: fastbootd, flash, wipe, reboot, wait-boot, boot logs + signatures on failure |
| `wait(job, max_minutes)` | ✓ | ✓ | blocks until the deploy finishes |
| `download_check(job)` | ✓ | ✓ | Samsung: adb → download mode, read the partition table |
| `download_flash(job, partition, source, decision)` | ✓ | ✓ | Samsung: recovery or vbmeta via Heimdall, digest-checked, stock rollback kept |
| `download_verify(job)` | ✓ | ✓ | after the button press: in the new recovery? fastbootd answers? |
| `evaluate(job)` | ✓ | ✓ | candidate snapshot (passive + probes) + diff vs baseline + coverage status + attaches the outcome to the flash decision |
| `guided_next(job, label?)` | ✓ | ✓ | the next human-in-the-loop test (one at a time; adb-decidable ones recorded automatically) |
| `guided_record(job, results)` | ✓ | ✓ | record a whole session `{test_id: result}`; returns the next session |
| `coverage_status(job)` | ✓ | ✓ | the guarantee: proven / regressed (with lead) / unproven (with what would prove it) |
| `soak_start(job)` / `soak_finish(job)` | ✓ | ✓ | deep-sleep test on battery (PWR-01) |
| `draft_issue(job, title, symptom, stock_behaviour, proposal, ...)` | ✓ | ✓ | draft the GitHub issue for a regression nothing caught; a person files it |
| `record_outcome(...)` | ✓ | ✓ | outcome for a decision |
| `read_artifact(path, start, lines)` | ✓ | ✓ | a slice of a file under work/ devices/ jobs/ refs/ research/ docs/ rules/ |
| `human(job, instructions)` | ✓ | ✓ | HUMAN.md |
| `finish(job)` | ✓ | ✓ | REPORT.md + rule candidates |
| `investigate(job, fact)` | | ✓ | stock-vs-candidate raw diff, filtered log signatures, refs and research hits, stock blob candidates |
| `change(job, feature, edit, ..., scope, why_not_general?)` | | ✓ | package-change decision + one validated package edit; `scope` generic / family / device (last resort, needs `why_not_general`) |
| `stock_value_overlays(device)` | | ✓ | generic fix: static RROs restoring the stock values of regressed resources |
| `propose_coverage(issue, requirement, fixtures, new_sources?)` | | ✓ | grow the map for an approved issue: requirement file + scrubbed fixtures + PR body |
| `coverage_pr(requirement_id)` | | ✓ | open the PR, only after a human verified it on real hardware (`./rl coverage verify`, human only) and nothing changed since |
| `search_refs(query)` | | ✓ | path:line hits in refs/ and research/ |
| `refs_fetch()` | | ✓ | clone or update reference sources |
| `tools_fetch(names?)` | | ✓ | verified external tools into tools/vendor/ (docs/install.md) |
| `propose_rule(rule)` | | ✓ | rules/<id>.json as `proposed` (source citation enforced) |

The consumer profile adapts a chosen image with the existing catalog (rules and packages) and checks it against stock. The maintainer profile adds the tools that change the catalog.

Errors come back as `{"error", "exit_code", "meaning"}`. Exit code 2 means a guardrail refused (the refusal is the answer), 3 means a human step (stop), 4 means verdict FAIL.

## Codex

Codex reads MCP servers from `~/.codex/config.toml`, or from `.codex/config.toml` in a trusted project ([Codex MCP docs](https://developers.openai.com/codex/mcp)). It doesn't read `.mcp.json`. Add, with your clone's absolute path:

```toml
[mcp_servers.freehop]
command = "/home/you/freehop/rl-mcp"
args = ["--profile", "maintainer"]
cwd = "/home/you/freehop"
```

Or use `codex mcp add freehop -- /home/you/freehop/rl-mcp --profile maintainer`. `rl-mcp` is a POSIX shell launcher, so run Codex inside Linux or WSL2, not native Windows (docs/install.md). Codex doesn't run Claude Code hooks, so in dev mode the PATH wrappers (`source env.sh` in Codex's shell) and the checks inside `./rl` are the guards. In run mode, give Codex only the MCP tools.

## Waiting costs nothing

`deploy` returns immediately. `wait` blocks inside one call until the deploy finishes or `max_minutes` passes, so a 15-minute flash + boot is about two turns. Keep `max_minutes` under the client's tool-call timeout and call `wait` again if it returns `still_running`.

In Claude Code there's a second route: run `./rl deploy <job> --flash-decision <id> [--wipe-decision <id>]` as a background command. The agent is woken only when it exits.

## Context: summaries for the idea, files for the facts

Compaction (for whatever reason) keeps the high-level picture. The exact state lives in `jobs/<job>/` and `devices/<id>/`, and `status(job)` returns it in a few lines. After a compaction, a new session or a usage-limit stop, the first call is `status(job)`. Anything precise (decision ids, attempt counts, evidence paths, the verdict) is taken from tool results, never from the summary.

## Alongside REA

In maintainer dev mode, REA's own MCP server (docs/install.md, REA) can sit next to freehop for APK decompilation and signature checks. Its findings are evidence like any other: cite the APK path and the class or method in `change`.

## Modes

- **Dev mode** (now, while the tools meet real phones): shell + MCP tools. The agent can fix parsers and tools, with tests (AGENTS.md, Changing the tools).
- **Run mode** (unattended): MCP tools only, no shell and no file edits. The guardrails inside the tools then become the boundary instead of a mistake-catcher. In Claude Code, start the session with the freehop MCP tools allowed and Bash/Edit/Write disallowed (`--allowedTools` / `--disallowedTools`, or permission rules). Optionally allow just `Bash(./rl deploy:*)` for the background-wait route. Check the exact flag and rule syntax against your Claude Code version's docs.

A deploy running inside the server dies if the server restarts. `wait` then reports `lost`, and `status` shows the last stage reached, so the agent can check the phone and decide.
