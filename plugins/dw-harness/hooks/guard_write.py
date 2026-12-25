#!/usr/bin/env python3
"""PreToolUse adapter: PII / protected-object guard for Write and Edit."""

from __future__ import annotations

import sys
from pathlib import Path

from _bootstrap import (
    emit_additional_context,
    emit_pretool_decision,
    project_root,
    read_payload,
    selftest,
)


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest("guard_write")
    payload = read_payload()
    tool = str(payload.get("tool_name") or "")
    if tool and tool not in ("Write", "Edit"):
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        emit_pretool_decision("deny", ["dw-harness: invalid write tool payload"])
        return 0
    file_path = str(tool_input.get("file_path") or "")
    content = str(tool_input.get("content") or tool_input.get("new_string") or "")
    if not file_path:
        emit_pretool_decision("deny", ["dw-harness: missing file path"])
        return 0
    try:
        from dw_core.config import HarnessConfig
        from dw_core.guard import GuardEngine

        config = HarnessConfig.load(root=project_root())
        engine = GuardEngine(config)
        if tool == "Edit" and file_path.lower().endswith(".sql"):
            from dw_core.files import project_path

            path = project_path(config.root, Path(payload.get("cwd") or config.root) / file_path)
            if path.is_file():
                if path.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError("SQL edit exceeds 5 MiB")
                original = path.read_text(encoding="utf-8-sig")
                old = tool_input.get("old_string")
                if old and old in original:
                    content = original.replace(old, content, -1 if tool_input.get("replace_all") else 1)
                elif original:
                    emit_pretool_decision("ask", ["Cannot reconstruct the edited SQL. Review the edit."])
                    return 0
        decision = engine.evaluate_write(file_path, content)
        engine.log("PreToolUse:Write", {"file_path": file_path}, decision, file_path)
        if decision.decision in ("deny", "ask"):
            emit_pretool_decision(decision.decision, decision.reasons or ["write denied by policy"])
            return 0
        if decision.reasons:
            emit_additional_context("PreToolUse", "[dw-harness] " + "; ".join(decision.reasons))
        return 0
    except Exception as exc:  # fail closed for policy hooks
        emit_pretool_decision(
            "deny", [f"dw-harness write guard error (fail-closed): {type(exc).__name__}: {exc}"]
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
