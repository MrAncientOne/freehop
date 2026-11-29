"""Guard policy shared by the PATH wrappers (guard/bin/*) and the Claude Code hook.

This prevents mistakes; it is not a security boundary against a hostile process.
The authoritative checks live in freehop/flash.py (allowlists, decisions, fastbootd check).
"""
from __future__ import annotations

import re
import shlex

# fastboot subcommands an agent may run directly: read-only or mode changes.
FASTBOOT_ALLOWED = {"devices", "getvar", "reboot", "help", "--version", "--help", "-h"}
FASTBOOT_OPTS_WITH_ARG = {"-s", "-S", "--slot", "-i", "-b", "--base", "-c", "--cmdline"}
ADB_BLOCKED = {"sideload", "disable-verity", "enable-verity", "root", "remount"}
BLOCK_DEV_WRITE = re.compile(r"\bdd\b[^|;&]*\bof=/dev/block|blockdev\s+--setrw|"
                             r">\s*/dev/block/")
# Destructive commands sent through `adb shell` (recovery or Android): formatting, wiping,
# partitioning, flashing from recovery. These are human steps or ./rl wipe.
ADB_SHELL_DESTRUCTIVE = re.compile(
    r"\btwrp\s+(format|wipe|install|sideload|restore|decrypt|remountrw)\b"
    r"|\brecovery\s+--wipe"
    r"|\b(make_f2fs|mke2fs|mkfs(\.\w+)?|blkdiscard|sgdisk|sfdisk|fdisk|parted|wipefs|flash_image|erase_image)\b"
    r"|\bvdc\s+\w+\s+(format|wipe)\b|\bsm\s+(format|partition|forget)\b|\bbootctl\s+set-active"
    r"|\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+(?!/data/local/tmp)/(data|metadata|persist|efs|sec_efs|system|vendor|product)(/|\s|$)")
ADB_OPTS_WITH_ARG = {"-s", "-t", "-H", "-P", "-L"}
HUMAN_ONLY_TOOLS = {"heimdall", "odin4", "odin", "mtkclient", "mtk", "edl", "spflashtool"}

# Files an agent must not edit: the allowlist and the guardrails themselves.
PROTECTED_PATHS = re.compile(r"(^|/)(lab/devices\.json|guard/|\.claude/settings(\.local)?\.json|"
                             r"coverage/verified/)")
# Human-only actions in the coverage flow: a person verifies on real hardware; pull requests
# are opened only through `./rl coverage pr`, which checks that verification.
HUMAN_ONLY_COMMANDS = [
    (re.compile(r"\brl\b[^\n;&|]*\bcoverage\s+verify\b"),
     "coverage verify is a human step: a person checks it on real hardware with a real build"),
    (re.compile(r"\bgh\s+pr\s+(create|merge|ready|edit|review)\b|\bgh\s+api\b[^\n]*\bpulls\b|\bhub\s+pull-request\b"),
     "pull requests go through ./rl coverage pr, which requires a human verification first"),
    (re.compile(r"\bgh\s+issue\s+(create|edit|close|reopen|transfer|delete)\b|\bgh\s+label\b|"
                r"\bgh\s+api\b[^\n]*\b(issues|labels)\b[^\n]*(-X\s*(POST|PATCH|PUT|DELETE)|-f\b|-F\b|--field|--input)"),
     "issues are filed, labelled and approved by people: the AI drafts (draft_issue), a person files it"),
]


def fastboot_verdict(args: list[str]) -> tuple[bool, str]:
    i = 0
    while i < len(args):
        a = args[i]
        if a in FASTBOOT_OPTS_WITH_ARG:
            i += 2
            continue
        if a.startswith("-") and a not in FASTBOOT_ALLOWED:
            if a in ("-w",):
                return False, "fastboot -w wipes userdata; use ./rl wipe with a decision"
            i += 1
            continue
        if a in FASTBOOT_ALLOWED:
            return True, "ok"
        return False, (f"fastboot '{a}' writes to or changes the device; use ./rl flash "
                       f"(allowlisted partitions, needs a decision) or ask the human")
    return True, "ok"


def adb_verdict(args: list[str]) -> tuple[bool, str]:
    words, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in ADB_OPTS_WITH_ARG:
            skip = True
            continue
        if not a.startswith("-") or words:
            words.append(a)
    if words[:1] and words[0] in ADB_BLOCKED:
        return False, f"adb {words[0]} is a human step"
    if words[:1] == ["reboot"] and words[1:2] and words[1] in ("edl",):
        return False, "adb reboot edl is a human step"
    joined = " ".join(args)
    if BLOCK_DEV_WRITE.search(joined):
        return False, "raw block-device writes are a human step"
    if words[:1] == ["shell"] and ADB_SHELL_DESTRUCTIVE.search(joined):
        return False, ("formatting, wiping or partitioning over adb shell is a human step "
                       "(or ./rl wipe with a decision)")
    return True, "ok"


def _segments(command: str) -> list[list[str]]:
    segs: list[list[str]] = []
    for part in re.split(r"&&|\|\||;|\||\n|\$\(|`", command):
        try:
            toks = shlex.split(part, posix=True)
        except ValueError:
            toks = part.split()
        # skip env assignments and common wrappers
        while toks and (re.match(r"^\w+=", toks[0]) or toks[0] in ("sudo", "env", "exec",
                                                                   "command", "nohup", "time")):
            toks = toks[1:]
        if toks:
            segs.append(toks)
    return segs


def command_verdict(command: str) -> tuple[bool, str]:
    """Check a shell command line (Claude Code Bash tool input)."""
    if BLOCK_DEV_WRITE.search(command):
        return False, "raw block-device writes are a human step"
    for pat, why in HUMAN_ONLY_COMMANDS:
        if pat.search(command):
            return False, why
    if re.search(r"\badb\b.*\bshell\b", command, re.S) and ADB_SHELL_DESTRUCTIVE.search(command):
        return False, ("formatting, wiping or partitioning over adb shell is a human step "
                       "(or ./rl wipe with a decision)")
    for toks in _segments(command):
        exe = toks[0].rsplit("/", 1)[-1]
        if exe in HUMAN_ONLY_TOOLS:
            return False, f"{exe} is a human-only tool (download/EDL mode flashing)"
        if exe == "fastboot":
            ok, why = fastboot_verdict(toks[1:])
            if not ok:
                return ok, why
        if exe == "adb":
            ok, why = adb_verdict(toks[1:])
            if not ok:
                return ok, why
    return True, "ok"


def path_verdict(path: str) -> tuple[bool, str]:
    if PROTECTED_PATHS.search(path or ""):
        return False, (f"{path} is human-owned (device allowlist or guardrails). "
                       "Ask the human to change it.")
    return True, "ok"
