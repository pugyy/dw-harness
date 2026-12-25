#!/usr/bin/env python3
"""Self-contained CLI launcher for installed Claude Code skills."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "dw_core" / "__init__.py").is_file():
    raise SystemExit("dw-harness installation incomplete: bundled core missing")
sys.path.insert(0, str(ROOT))

from dw_core.cli import main  # noqa: E402

if __name__ == "__main__":
    args = sys.argv[1:]
    if (ROOT / ".claude-plugin/plugin.json").is_file() and args:
        if args[0] == "init":
            if any(a == "--mode" or a.startswith("--mode=") for a in args):
                if "--mode=plugin" not in args and not any(
                    a == "--mode" and b == "plugin" for a, b in zip(args, args[1:])
                ):
                    raise SystemExit("Use the installed dw CLI for template mode")
            args.extend(["--mode", "plugin", "--scaffold", str(ROOT / "scaffold")])
        elif args[0] == "doctor":
            args.extend(["--mode", "plugin", "--plugin-dir", str(ROOT)])
    raise SystemExit(main(args))
