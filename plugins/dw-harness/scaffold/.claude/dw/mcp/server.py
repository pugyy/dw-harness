#!/usr/bin/env python3
"""dw-harness local stdio MCP server (default OFF; register explicitly).

Registration (independent and verifiable):
    dw init --mcp          # writes .mcp.json entry pointing at this file
    dw mcp --selftest      # spawns the server, performs MCP handshake + tools/list

Protocol: newline-delimited JSON-RPC 2.0 over stdio (MCP stdio transport).
All tools are read-only and return limited, structured results.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

INSTALL_ROOT = Path(__file__).resolve().parent.parent
for candidate in (INSTALL_ROOT, INSTALL_ROOT.parent, INSTALL_ROOT / "src"):
    if (candidate / "dw_core").is_dir():
        sys.path.insert(0, str(candidate))
        break

from dw_core import __version__  # noqa: E402

MAX_RESULTS = 50
MAX_BYTES = 2 * 1024 * 1024
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

TOOLS = [
    {
        "name": "lint_sql",
        "description": "Lint SQL text with project rules; returns structured issues.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "dialect": {"type": "string", "enum": ["odps", "hive", "spark", "starrocks"]},
            },
            "required": ["sql"],
        },
    },
    {
        "name": "get_contract",
        "description": "Return the compiled table contract (source file + freshness).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "contract yaml/json path"},
            },
        },
    },
    {
        "name": "get_table_schema",
        "description": "Table schema parsed from repo DDL files (source: repo-ddl).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {"type": "string"},
            },
            "required": ["table"],
        },
    },
    {
        "name": "get_lineage",
        "description": "Local SQL and contract lineage with bounded transitive paths.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "depth": {"type": "integer", "minimum": 1, "maximum": 10},
                "table": {"type": "string"},
            },
            "required": ["table"],
        },
    },
    {
        "name": "get_review_plan",
        "description": "Read the dw.json target scope and downstream impact. No queries or writes.",
        "inputSchema": {"type": "object", "properties": {"table": {"type": "string"}}},
    },
    {
        "name": "get_check_report",
        "description": "Historical dw run or dw check report. Does not revalidate evidence.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "report json path"},
            },
        },
    },
]


for tool in TOOLS:
    tool["inputSchema"]["additionalProperties"] = False
    tool["annotations"] = {"readOnlyHint": True, "openWorldHint": False}


def _root() -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env).resolve()
    from dw_core.config import find_project_root

    return find_project_root()


def _project_path(root: Path, path: Path) -> Path:
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("path lies outside the project")
    return resolved


def _tool_lint_sql(params: dict) -> dict:
    from dw_core.config import HarnessConfig
    from dw_core.rules import lint_sql

    config = HarnessConfig.load(root=_root())
    result = lint_sql(
        str(params.get("sql", "")), config.resolve_dialect(explicit=params.get("dialect")), config
    )
    payload = result.to_dict()
    payload["issues"] = payload["issues"][:MAX_RESULTS]
    payload["truncated"] = len(result.issues) > MAX_RESULTS
    return payload


def _tool_get_contract(params: dict) -> dict:
    from dw_core.contracts import load_contract

    path = Path(params.get("path") or "") if params.get("path") else None
    if path is None:
        root = _root()
        matches = [
            p
            for p in (root / "contracts").glob("*")
            if p.suffix.lower() in {".json", ".yml", ".yaml"}
            and not p.name.endswith((".contract.json", ".example.json", ".schema.json"))
        ]
        if len(matches) != 1:
            return {"error": "expected exactly one contract, pass explicit path"}
        path = matches[0]
    try:
        root = _root()
        path = _project_path(root, path)
        if path.suffix.lower() not in {".json", ".yaml", ".yml"} or (
            not path.is_relative_to(root / "contracts")
            and (path.parent != root or path.stem != "contract")
        ):
            raise ValueError("path must point to a project contract")
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("contract exceeds the response size limit")
        contract, _ = load_contract(path)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"contract unreadable: {exc}"}
    import datetime

    return {
        "source": path.relative_to(root).as_posix(),
        "freshness": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        "contract": contract,
    }


def _tool_get_table_schema(params: dict) -> dict:
    from dw_core.ddl import parse_create_table

    root = _root()
    want = str(params.get("table", "")).lower()
    found = []
    from dw_core.files import project_files

    for sql_file in project_files(root, {".sql"}):
        try:
            sql_file = _project_path(root, sql_file)
            tables = parse_create_table(sql_file.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, ValueError):
            continue
        for table in tables:
            if want == table.table.lower():
                found.append(
                    {
                        "source": f"repo-ddl:{sql_file.relative_to(root).as_posix()}",
                        "table": table.table,
                        "columns": [
                            {
                                "name": c.name,
                                "type": c.type_key(),
                                "nullable": c.nullable,
                                "comment": c.comment,
                            }
                            for c in table.columns
                        ],
                        "partition_columns": [c.name for c in table.partition_columns],
                        "unresolved": table.unresolved,
                    }
                )
    return {
        "table": want,
        "matches": found[:MAX_RESULTS],
        "note": "schema proven from repo DDL only; live catalog not queried",
    }


def _tool_get_lineage(params: dict) -> dict:
    from dw_core.impact import analyze_impact

    report = analyze_impact(_root(), params["table"], depth=params.get("depth", 1)).to_dict()
    report["truncated"] = False
    for group in (report, report["paths"]):
        for key in ("upstream", "downstream"):
            report["truncated"] |= len(group[key]) > MAX_RESULTS
            group[key] = group[key][:MAX_RESULTS]
    return report


def _tool_get_review_plan(params: dict) -> dict:
    from dw_core.project import plan_project

    path = _project_path(_root(), Path("dw.json"))
    plan = plan_project(path, table=params.get("table", "")).to_dict()
    plan["truncated"] = len(plan["targets"]) > MAX_RESULTS
    plan["targets"] = plan["targets"][:MAX_RESULTS]
    return plan


def _tool_get_check_report(params: dict) -> dict:
    root = _root()
    path = (
        Path(params.get("path") or "")
        if params.get("path")
        else root / ".claude" / "dw" / "check_report.json"
    )
    path = _project_path(root, path)
    if path.suffix.lower() != ".json" or not any(
        path.is_relative_to(root / folder) for folder in (".claude/dw", "reports")
    ):
        raise ValueError("report must be under .claude/dw or reports")
    if not path.is_file():
        return {"error": "no check report; run dw check first"}
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("report exceeds the response size limit")
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict) or report.get("schema") not in {
        "dw-check/1",
        "dw-check-batch/1",
        "dw-run/1",
    }:
        raise ValueError("file is not a dw check report")
    return report


HANDLERS = {
    "lint_sql": _tool_lint_sql,
    "get_contract": _tool_get_contract,
    "get_table_schema": _tool_get_table_schema,
    "get_lineage": _tool_get_lineage,
    "get_check_report": _tool_get_check_report,
    "get_review_plan": _tool_get_review_plan,
}


def _arguments(name, data):
    schema = next(t["inputSchema"] for t in TOOLS if t["name"] == name)
    fields = schema["properties"]
    if (
        not isinstance(data, dict)
        or set(data) - set(fields)
        or set(schema.get("required", [])) - set(data)
    ):
        raise ValueError("missing or unknown tool arguments")
    for key, value in data.items():
        field = fields[key]
        if field["type"] == "string" and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"invalid {key}")
        if field["type"] == "integer" and (
            type(value) is not int or not field["minimum"] <= value <= field["maximum"]
        ):
            raise ValueError(f"invalid {key}")
        if "enum" in field and value not in field["enum"]:
            raise ValueError(f"invalid {key}")
    return data


def _error(identifier, code, message):
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


def handle(message: dict) -> dict | None:
    if (
        not isinstance(message, dict)
        or message.get("jsonrpc") != "2.0"
        or not isinstance(message.get("method"), str)
    ):
        return _error(None, -32600, "invalid request")
    if "id" not in message:
        return None
    key, method = message["id"], message["method"]
    if type(key) not in (int, str):
        return _error(None, -32600, "invalid request id")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(key, -32602, "invalid params")
    if method == "initialize":
        requested = params.get("protocolVersion")
        result = {
            "protocolVersion": requested if requested in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "dw-harness", "version": __version__},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in HANDLERS:
            return _error(key, -32602, "unknown tool")
        try:
            arguments = _arguments(name, params.get("arguments", {}))
        except ValueError as exc:
            return _error(key, -32602, str(exc))
        try:
            payload = HANDLERS[name](arguments)
            text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            if len(text.encode("utf-8")) > MAX_BYTES:
                raise ValueError("response too large, narrow the request")
        except Exception as exc:
            payload = {"error": str(exc)[:400]}
            text = json.dumps(payload, ensure_ascii=False)
        result = {"content": [{"type": "text", "text": text}], "structuredContent": payload}
        if "error" in payload:
            result["isError"] = True
    else:
        return _error(key, -32601, "method not found")
    return {"jsonrpc": "2.0", "id": key, "result": result}


def serve(stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    while True:
        line = stdin.readline(MAX_BYTES + 1)
        if not line:
            break
        if len(line) > MAX_BYTES or len(line.encode("utf-8")) > MAX_BYTES:
            while line and not line.endswith("\n"):
                line = stdin.readline(MAX_BYTES + 1)
            response = _error(None, -32600, "request too large")
        elif not line.strip():
            continue
        else:
            try:
                response = handle(json.loads(line))
            except (ValueError, RecursionError):
                response = _error(None, -32700, "parse error")
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    raise SystemExit(serve())
