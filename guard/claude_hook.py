#!/usr/bin/env python3
"""Claude Code PreToolUse hook: exit 2 blocks the tool call and shows stderr to the model."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import policy  # noqa: E402

try:
    data = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
tool = data.get("tool_name", "")
inp = data.get("tool_input", {}) or {}
if tool == "Bash":
    ok, why = policy.command_verdict(inp.get("command", ""))
elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
    ok, why = policy.path_verdict(inp.get("file_path", "") or inp.get("notebook_path", ""))
else:
    ok, why = True, "ok"
if not ok:
    print(f"freehop guard: {why}", file=sys.stderr)
    sys.exit(2)
sys.exit(0)
