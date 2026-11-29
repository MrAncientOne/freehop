#!/usr/bin/env python3
"""Entry point: ./rl <command>. See ./rl --help and AGENTS.md."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from freehop.cli import main  # noqa: E402

raise SystemExit(main())
