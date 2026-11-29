#!/usr/bin/env python3
"""PATH wrapper for fastboot/adb/human-only tools. Installed by `source env.sh`."""
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import policy  # noqa: E402

def main(name=None):
    name = name or os.path.basename(sys.argv[0])
    args = sys.argv[1:]
    if name in policy.HUMAN_ONLY_TOOLS:
        ok, why = False, f"{name} is a human-only tool"
    elif name == "fastboot":
        ok, why = policy.fastboot_verdict(args)
    elif name == "adb":
        ok, why = policy.adb_verdict(args)
    else:
        ok, why = True, "ok"
    if not ok:
        print(f"freehop guard: refused `{name} {' '.join(args)}`: {why}", file=sys.stderr)
        sys.exit(2)
    bindir = os.path.join(HERE, "bin")
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep)
            if p and os.path.realpath(p) != os.path.realpath(bindir)]
    for d in path:
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            os.execv(cand, [cand] + args)
    print(f"freehop guard: {name} not found on PATH", file=sys.stderr)
    sys.exit(127)


if __name__ == "__main__":
    main()
