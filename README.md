# freehop: GSI-to-stock proof of concept

Run a GSI of your choice on your phone as close to stock as possible, keeping the phone's own vendor, kernel and firmware. An AI agent orchestrates, the `./rl` tools do the work and decide pass/fail, and you do the physical and risky steps.

- Why and where this is going: `ARCHITECTURE.md`, `PLAN.md`
- Background research: `research/gsi-quirk-catalog.md`
- Agent instructions: `AGENTS.md` (Claude Code reads it through `CLAUDE.md`)

## Setup (once)

1. Install the tools for your system: Linux (any distro), Windows 11 via WSL2, or a distrobox to keep a main machine clean. See `docs/install.md`. On CachyOS/Arch:
   ```
   sudo pacman -S --needed android-tools e2fsprogs erofs-utils lz4 xz openssl git python
   ```
   `./rl doctor` prints the right command for your distro. On Samsung, the tools flash recovery and vbmeta themselves through Heimdall (guarded). You press the buttons they ask for.
2. Create the device allowlist. This file is yours, and the agent can't edit it:
   ```
   cp lab/devices.example.json lab/devices.json
   ```
   Fill in `serial` from `adb devices`, and `fastboot_product` from `fastboot getvar product` while the phone is in fastbootd.
3. The MCP server (optional for the CLI path, needed for the MCP path):
   ```
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   ```
4. `./rl tools fetch`: verified current adb/fastboot, payload-dumper-go and avbtool into `tools/vendor/` (docs/install.md lists the others).
5. `source env.sh` (bash/zsh) or `source env.fish`, then `./rl doctor`.

## Running it

Plug the phone in. Then open your AI agent in this directory and tell it:

> Read AGENTS.md and continue. The GSI to use is `<path to image>`.

Claude Code loads `CLAUDE.md` → `AGENTS.md`, the guard hook in `.claude/settings.json` and the freehop MCP server from `.mcp.json` on its own (approve the server on first use). For other MCP clients, launch `./rl-mcp --profile maintainer` (or `consumer`). See `docs/mcp.md` for the tools and for run mode (MCP tools only, no shell). With other agents, run `source env.sh` in the shell they use, so the guard wrappers sit in front of `fastboot`/`adb`.

When the agent needs you, it writes `jobs/<job>/HUMAN.md` and stops. Do what it asks, then run:
```
./rl human-done <job> "what you did"
```
Then tell the agent to continue.

## What the agent can and can't do

- **Can:** read the phone over adb, extract firmware, build and inject packages into the image you chose, flash `system`/`system_ext`/`product`/`vbmeta_system` in fastbootd (each flash needs a recorded decision), wipe userdata (same), reboot, and collect logs.
- **Can't:** lock or unlock the bootloader, flash boot/vendor/radio or anything outside recovery and vbmeta in download mode, use EDL mode, or edit `lab/devices.json` or the guardrails. These all come to you as human steps.

The guard is there to catch mistakes. It isn't a sandbox against a hostile program. Use a test phone.

## Tests

```
python3 -m unittest discover -s tests -t .          # MCP tests skip without the SDK
.venv/bin/python -m unittest discover -s tests -t .  # everything
```
They cover the guard policy, the fact extraction and diff, sparse images, a real ext4 injection (needs e2fsprogs), rules, log filtering, the decision flow, and an end-to-end run against fake adb/fastboot. No real phone is needed for the tests. The real-device path hasn't been run yet.

## Contributing

Issue first, then discussion, a maintainer's approval, verification on real hardware by a person, and a pull request. See CONTRIBUTING.md.
