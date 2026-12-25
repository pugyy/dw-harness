#!/usr/bin/env python3
"""After Write/Edit, validate the actual SQL or project document now on disk."""

from __future__ import annotations

import sys
from pathlib import Path

from _bootstrap import emit_additional_context, project_root, read_payload, selftest


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest("validate_post")
    payload = read_payload()
    name = (payload.get("tool_input") or {}).get("file_path")
    if not name:
        return 0
    root = project_root()
    path = Path(payload.get("cwd") or root) / name
    suffix = path.suffix.lower()
    if suffix not in (".sql", ".json", ".yaml", ".yml"):
        return 0
    errors, warnings = [], []
    try:
        from dw_core.config import HarnessConfig
        from dw_core.files import read_json
        from dw_core.verification import INPUT_ERRORS

        if suffix == ".sql":
            from dw_core.rules import lint_sql

            config = HarnessConfig.load(root=root)
            if path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("file exceeds interactive lint size, run dw lint explicitly")
            result = lint_sql(
                path.read_text(encoding="utf-8-sig"), config.resolve_dialect(str(path)), config
            )
            for issue in result.issues:
                dest = errors if issue.severity == "error" else warnings
                dest.append(f"line {issue.line} {issue.rule}: {issue.message}")
        elif path.name == "dw.json":
            from dw_core.project import _load

            _load(path.parent.resolve(), path)
        elif path.name == "harness.json":
            HarnessConfig.load(root=root)
        elif path.name.startswith("reconcile_") and suffix == ".json":
            from dw_core.reconcile import ReconcileSpec

            raw, spec = ReconcileSpec.load(path)
            spec.evidence_scope(raw.get("table"))
        elif (
            ("contracts" in path.parts or path.stem == "contract")
            and "schema" not in path.parts
            and ".example." not in path.name
        ):
            from dw_core.contracts import load_contract, validate_contract

            errors.extend(validate_contract(load_contract(path)[0]))
        elif path.name.startswith("dqc_") and suffix == ".json":
            from dw_core.contracts import load_contract
            from dw_core.dqc import check_rules
            from dw_core.project import _load

            data = read_json(path)
            if (root / "dw.json").is_file():
                for t in _load(root, root / "dw.json").values():
                    if t.dqc == path.resolve():
                        errors.extend(check_rules(data, load_contract(t.contract)[0]))
        else:
            return 0
    except INPUT_ERRORS as exc:
        errors.append(f"validation incomplete: {exc}")
    if errors:
        print(f"[dw-harness] {path.name} saved, fix the following issues:", file=sys.stderr)
        for message in errors[:10]:
            print(f"  [ERROR] {message[:350]}", file=sys.stderr)
        return 2
    if (root / "dw.json").is_file() and (root / ".claude/dw/check_report.json").is_file():
        warnings.insert(
            0, "Inputs may have changed. Review the scope with dw run --plan before rechecking."
        )
    if warnings:
        emit_additional_context("PostToolUse", "[dw-harness] " + "\n".join(warnings[:10])[:1800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
