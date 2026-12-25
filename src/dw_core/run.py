"""Execute an explicit project plan. No warehouse writes or implicit connections."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .check import STATUS_ORDER, CheckItem, CheckReport, run_checks
from .config import HarnessConfig
from .contracts import load_contract
from .etl import inspect_target
from .evidence import evidence_policy, file_digest, git_commit, path_binding
from .files import project_path
from .quality import evaluate_csv
from .reconcile import ReconcileSpec
from .verification import INPUT_ERRORS, contract_coverage, produce


def _item(report, name, status, reason):
    report.items.append(CheckItem(name, status, reason))


def _snapshot(plan, target):
    inputs = {}
    for path in [plan.manifest, *target.files(plan.root)]:
        inputs[path_binding(path, plan.root)] = file_digest(path) if path.is_file() else None
    return inputs


def _one(plan, config, target, mode, verify_only, allow_db):
    details = {"impact": target.impact, "quality": {}, "comparison": {}}
    try:
        before = _snapshot(plan, target)
        policy = evidence_policy(config)
        raw, spec = ReconcileSpec.load(target.spec, config.data["reconcile"])
        if spec.evidence_scope(raw.get("table")) != target.scope:
            raise ValueError("reconciliation scope differs from table, environment or partition")
        for path in spec.file_inputs().values():
            project_path(plan.root, path)
        spec.validate_independence()
        if raw.get("bindings"):
            raise ValueError("use manifest paths only, remove spec.bindings")
        if not verify_only:
            result = produce(
                config,
                target.spec,
                save=True,
                contract_path=target.contract,
                baseline=target.baseline,
                sql_files=target.sql,
                ddl_files=[target.ddl],
                dqc_path=target.dqc,
                expected_scope=target.scope,
                managed=True,
                allow_db=allow_db,
                mode=mode,
                manifest=plan.manifest,
                as_of=target.as_of,
                reference_rows=target.reference_rows,
            )
            # Key samples are available only in the explicitly invoked reconcile command.
            details["comparison"] = {
                k: result[k]
                for k in ("status", "counts", "totals", "truncated", "signed", "evidence_path")
                if k in result
            }
        else:
            result = None
    except INPUT_ERRORS as exc:
        spec, before, policy = None, None, None
        result = {"status": "unverified", "reasons": [f"invalid inputs: {exc}"]}

    try:
        report = run_checks(
            config,
            target.table,
            target.environment,
            target.partition,
            sql_files=target.sql,
            contract_path=target.contract,
            ddl_path=target.ddl,
            dqc_path=target.dqc,
            baseline=target.baseline,
            reconcile_spec=target.spec,
            mode=mode,
            managed=True,
            manifest=plan.manifest,
        )
    except INPUT_ERRORS as exc:
        report = CheckReport(**target.scope, mode=mode)
        _item(report, "inputs", "unverified", str(exc))
    if verify_only and result is None:
        details["comparison"] = {
            k: v
            for k, v in report.verified_summary.items()
            if k in ("status", "counts", "totals", "truncated", "signed", "evidence_path")
        }
    if result and result["status"] != "pass":
        # A failed or interrupted fresh comparison takes precedence over any prior file.
        report.items[:] = [item for item in report.items if item.name != "reconcile"]
        _item(report, "reconcile", result["status"], " / ".join(result["reasons"]))
    try:
        _item(report, "sql-target", *inspect_target(target, load_contract(target.contract)[0]))
    except INPUT_ERRORS as exc:
        _item(report, "sql-target", "unverified", str(exc))

    try:
        if spec is None:
            raise ValueError("no valid export selected")
        contract = load_contract(target.contract)[0]
        contract_coverage(spec, contract, require_money=True)
        if spec.right.get("adapter", "file") == "file":
            quality = evaluate_csv(
                contract,
                project_path(plan.root, spec.right["path"]),
                target.partition,
                as_of=target.as_of,
                reference_rows=target.reference_rows,
                max_rows=spec.max_rows,
                sample_rows=min(spec.sample_rows, 20),
            )
            details["quality"] = quality
            _item(report, "data-quality", quality["status"], quality["reason"])
        else:
            source = report.verified_summary if verify_only else result or {}
            quality = source.get("quality")
            if not isinstance(quality, dict) or quality.get("status") not in (
                "pass",
                "fail",
                "unverified",
            ):
                raise ValueError("no complete database quality scan for this scope")
            details["quality"] = quality
            _item(report, "data-quality", quality["status"], quality["reason"])
    except INPUT_ERRORS as exc:
        _item(report, "data-quality", "unverified", str(exc))
    if before is not None:
        try:
            if before != _snapshot(plan, target) or policy != evidence_policy(
                HarnessConfig.load(root=plan.root)
            ):
                _item(report, "snapshot", "unverified", "inputs changed during this run")
        except INPUT_ERRORS as exc:
            _item(report, "snapshot", "unverified", str(exc))
    details["inputs"] = before or {}
    return report, details


def execute(plan, mode="strict", *, verify_only=False, allow_db=False):
    if verify_only and allow_db:
        raise ValueError("--verify-only does not connect to databases")
    if mode not in ("strict", "local"):
        raise ValueError("mode must be strict or local")
    if file_digest(plan.manifest) != plan.manifest_digest:
        raise ValueError("manifest changed after planning, rerun with a stable manifest")
    config = HarnessConfig.load(root=plan.root)
    policy = evidence_policy(config)
    results = []
    for target in plan.targets:
        try:
            report, extras = _one(plan, config, target, mode, verify_only, allow_db)
        except INPUT_ERRORS as exc:
            report, extras = CheckReport(**target.scope, mode=mode), {}
            _item(report, "inputs", "unverified", str(exc))
        for item in report.items:
            if item.evidence and not item.evidence.startswith("git:"):
                if Path(item.evidence).is_absolute():
                    item.evidence = path_binding(Path(item.evidence), plan.root)
        record = {**report.to_dict(), **extras}
        # Unlike the legacy 'check --mode local', an incomplete project run exits 2.
        record["exit_code"] = {"pass": 0, "fail": 1, "unverified": 2}[report.overall]
        results.append(record)
    if len(plan.targets) > 1:
        # A later table can run for minutes. The earlier results must still
        # refer to the same files when the project result is published.
        for target, record in zip(plan.targets, results):
            if not record.get("inputs") or record["overall"] != "pass":
                continue
            try:
                if record["inputs"] == _snapshot(plan, target) and policy == evidence_policy(
                    HarnessConfig.load(root=plan.root)
                ):
                    continue
            except INPUT_ERRORS:
                pass
            record["items"].append(
                CheckItem(
                    "snapshot", "unverified", "project inputs changed before publication"
                ).to_dict()
            )
            record.update(overall="unverified", exit_code=2)
    if plan.unresolved:
        scope = CheckReport("(changeset)", "-", "-", mode=mode)
        _item(scope, "changeset-scope", "unverified", ", ".join(plan.unresolved))
        results.append({**scope.to_dict(), "exit_code": 2})
    overall = min((r["overall"] for r in results), key=STATUS_ORDER.get, default="unverified")
    return {
        "schema": "dw-run/1",
        "tool_version": __version__,
        "mode": mode,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": git_commit(plan.root),
        "base": plan.base,
        "verify_only": verify_only,
        "manifest": path_binding(plan.manifest, plan.root),
        "lineage_notes": plan.unknown,
        "overall": overall,
        "exit_code": {"pass": 0, "fail": 1, "unverified": 2}[overall],
        "reports": results,
    }
