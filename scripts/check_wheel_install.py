"""Exercise the wheel from outside the source tree in an isolated venv."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path


def main() -> None:
    wheel = Path(sys.argv[1]).resolve()
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for path in (
            "data/hooks.json",
            "data/dialects/odps.json",
            "data/template/.claude/dw/.gitignore",
            "data/template/.claude/runner/dw.py",
            "data/template/.claude/skills/dw-run/SKILL.md",
        ):
            if "dw_core/" + path not in names:
                raise SystemExit(f"wheel is missing {path}")
        unwanted = (
            "__pycache__/",
            ".bak-",
            "settings.local.json",
            "guard_log.jsonl",
            "check_report.",
            "/.claude/dw_core/",
            "/evidence/",
            "/dw/state.json",
            ".mimosa/",
        )
        if any(marker in name for marker in unwanted for name in names):
            raise SystemExit("wheel includes a local artifact or duplicate core")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONUTF8"] = "1"
    with tempfile.TemporaryDirectory(prefix="dw-wheel-") as directory:
        project = Path(directory)
        venv.create(project / "venv", with_pip=True)
        bin_dir = project / "venv" / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = str(bin_dir / ("python" + suffix))
        dw = str(bin_dir / ("dw" + suffix))

        def run(*args):
            subprocess.run(args, cwd=project, env=env, check=True, timeout=120)

        run(python, "-m", "pip", "install", "--no-index", "--no-deps", str(wheel))
        run(dw, "init", "--target", ".", "--python", python, "--mcp")
        run(dw, "doctor", "--mode", "template")
        run(dw, "mcp", "--selftest")
        run(dw, "demo", "--out", "orders")
        env["DW_HARNESS_EVIDENCE_KEY"] = os.urandom(32).hex()
        run(dw, "run", "--manifest", "orders/dw.json")
        run(dw, "run", "--manifest", "orders/dw.json", "--verify-only")
        report = json.loads(
            (project / "orders/.claude/dw/check_report.json").read_text(encoding="utf-8")
        )
        if report["overall"] != "pass" or len(report["reports"]) != 2:
            raise SystemExit("installed project review failed")
        swap = subprocess.run(
            [dw, "demo", "--out", "swap", "--case", "swap"], cwd=project, env=env, timeout=120
        )
        if swap.returncode != 1:
            raise SystemExit("installed CLI missed the swapped amounts")


if __name__ == "__main__":
    main()
