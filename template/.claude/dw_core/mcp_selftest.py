"""Spawn the MCP server and verify the handshake end-to-end."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def mcp_selftest(server_path: Path = None, root: Path = None) -> bool:
    package = Path(__file__).resolve().parent
    candidates = (
        [server_path]
        if server_path
        else [
            package / "data/template/.claude/dw/mcp/server.py",
            package.parent / "mcp/server.py",
            package.parent / "dw/mcp/server.py",
            package.parents[1] / "mcp/server.py",
        ]
    )
    bundled = next((p for p in candidates if p and p.is_file()), None)
    if bundled is None:
        return False
    root = (root or Path.cwd()).resolve()
    registration = root / ".mcp.json"
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root), "PYTHONUTF8": "1"}
    env.pop("PYTHONPATH", None)
    command = [sys.executable, str(bundled)]
    try:
        if server_path is None and registration.is_file():
            from .files import project_path, read_json

            server = read_json(registration)["mcpServers"]["dw-harness"]
            executable = shutil.which(server["command"])
            args = server["args"]
            installed = project_path(root, ".claude/dw/mcp/server.py")
            if (
                not executable
                or Path(executable).stem.lower()
                not in {
                    "python",
                    "python3",
                    "py",
                    f"python{sys.version_info.major}.{sys.version_info.minor}",
                }
                or not isinstance(args, list)
                or not args
                or server.get("env")
                or any(flag not in ("-3", "-u", "-B") for flag in args[:-1])
                or project_path(root, args[-1]) != installed
                or installed.read_bytes() != bundled.read_bytes()
            ):
                return False
            command = [executable, *args[:-1], str(installed)]
        return _probe(command, root, env)
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
        return False


def _probe(command, root, env) -> bool:
    lines = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "lint_sql", "arguments": {"sql": "SELECT * FROM t"}},
            }
        ),
    ]
    proc = subprocess.run(
        command,
        cwd=root,
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        return False
    responses = {}
    for line in proc.stdout.splitlines():
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") is not None:
            responses[msg["id"]] = msg
    if 1 not in responses or "result" not in responses.get(1, {}):
        return False
    tools = responses.get(2, {}).get("result", {}).get("tools", [])
    if not {"lint_sql", "get_review_plan", "get_check_report"}.issubset({t.get("name") for t in tools}):
        return False
    call = json.dumps(responses.get(3, {}).get("result", {}).get("structuredContent"))
    return "no-select-star" in call and "isError" not in responses.get(3, {}).get("result", {})
