"""One evidence producer for direct CLI use and multi-table runs."""

from __future__ import annotations

import os
import subprocess
from decimal import Decimal
from pathlib import Path

from .config import ConfigError, HarnessConfig
from .contracts import ContractError, load_contract, read_baseline, validate_contract
from .evidence import build_evidence, evidence_policy, file_digest, path_binding, save_evidence
from .files import project_path
from .quality import QualityScan
from .reconcile import ReconcileError, ReconcileSpec, public_side, reconcile

INPUT_ERRORS = (
    ValueError,
    OSError,
    TypeError,
    KeyError,
    ConfigError,
    ReconcileError,
    ContractError,
    subprocess.SubprocessError,
)


def contract_coverage(spec, contract, *, require_money=False):
    if set(contract["business_keys"]) != set(spec.keys):
        raise ValueError("reconciliation keys differ from contract business keys")
    cols = {c["name"]: c for c in contract["columns"]}
    metrics = {m["column"]: m for m in spec.metrics}
    for name, metric in metrics.items():
        if name not in cols:
            raise ValueError(f"reconciliation metric {name} absent from contract")
        col = cols[name]
        if col.get("currency") and col.get("unit") != metric.get("unit_right"):
            raise ValueError(f"right unit does not match contract for {name}")
        if metric.get("currency_right") and metric["currency_right"] != col.get("currency"):
            raise ValueError(f"right currency does not match contract for {name}")
    if require_money:
        problems = validate_contract(contract)
        if problems:
            raise ValueError("invalid table contract: " + "; ".join(problems[:5]))
        part = contract["partition"]["column"]
        if not part:
            raise ValueError("managed reviews require a partition column in the contract")
        if (
            spec.right.get(
                "partition_column",
                part if spec.right.get("adapter", "file") == "file" else "partition_dt",
            )
            != part
        ):
            raise ValueError("target partition column differs from the contract")
        threshold = contract["quality"].get("money_tolerance")
        if threshold:
            spec.money_caps = {
                name: Decimal(threshold[:-1]) / 100 for name, c in cols.items() if c.get("currency")
            }
        missing = sorted(k for k, c in cols.items() if c.get("currency") and k not in metrics)
        if missing:
            raise ValueError("money metrics not covered: " + ", ".join(missing))


def produce(
    config,
    spec_path,
    *,
    save=False,
    contract_path=None,
    baseline=None,
    sql_files=(),
    ddl_files=(),
    dqc_path=None,
    expected_scope=None,
    allow_db=True,
    managed=False,
    mode="strict",
    manifest=None,
    as_of="",
    reference_rows=None,
):
    """Read inputs before and after comparison. Never sign a moving snapshot."""
    root = config.root
    quality = None
    try:
        spec_path = Path(spec_path).resolve()
        raw, spec = ReconcileSpec.load(spec_path, config.data["reconcile"])
        remote = any(d.get("adapter", "file") not in ("file", "sqlite") for d in (spec.left, spec.right))
        if remote:
            if not allow_db:
                raise ValueError("remote sources require explicit --allow-db")
            if managed and mode == "strict" and not os.environ.get("DW_HARNESS_EVIDENCE_KEY"):
                raise ValueError("set DW_HARNESS_EVIDENCE_KEY before a strict database review")
        if save:
            scope = spec.evidence_scope(raw.get("table"))
            if expected_scope and expected_scope != scope:
                raise ValueError("spec scope differs from manifest table, environment or partition")
            bindings = raw.get("bindings", {})
            if not isinstance(bindings, dict):
                raise ValueError("bindings must be an object")
            if managed and bindings:
                raise ValueError("use manifest paths only, remove spec.bindings")
            baseline = baseline or bindings.get("baseline")
            contract_path = contract_path or bindings.get("contract")
            paths = {}
            bound = {"reconcile:spec": spec_path, **spec.file_inputs()}
            if managed:
                bound["manifest"] = manifest
                for p in bound.values():
                    project_path(root, p)
                spec.validate_independence()
            if contract_path:
                bound["contract"] = Path(contract_path)
            if dqc_path:
                bound["dqc"] = Path(dqc_path)
            for prefix, names in (("sql", sql_files), ("ddl", ddl_files)):
                extra = bindings.get(prefix, [])
                if not isinstance(extra, list):
                    raise ValueError(f"bindings.{prefix} must be a list")
                for name in [*names, *extra]:
                    path = Path(name).resolve()
                    role = f"{prefix}:{path_binding(path, root)}"
                    bound[role] = path
                    paths[role] = path_binding(path, root)

            def snapshot(settings):
                files = {role: file_digest(path) for role, path in bound.items()}
                files["policy"] = evidence_policy(settings)
                files["contract-baseline"] = read_baseline(baseline, root)[1] if baseline else "none"
                return files

            inputs = snapshot(config)
            if ReconcileSpec.load(spec_path, config.data["reconcile"])[0] != raw:
                raise ValueError("spec changed before verification")
            if contract_path:
                contract = load_contract(Path(contract_path))[0]
                if contract["table"] != scope["table"]:
                    raise ValueError("contract table does not match reconciliation target")
                contract_coverage(spec, contract, require_money=managed)
                if managed and spec.right.get("adapter", "file") != "file":
                    quality = QualityScan(
                        contract,
                        scope["partition"],
                        as_of=as_of,
                        reference_rows=reference_rows,
                        sample_rows=0,
                    )
    except INPUT_ERRORS as exc:
        return {"status": "unverified", "reasons": [f"invalid reconciliation inputs: {exc}"]}
    result = reconcile(spec, quality=quality) if quality is not None else reconcile(spec)
    payload = {"spec": spec.to_dict(), **result.to_dict()}
    if save:
        try:
            if snapshot(HarnessConfig.load(root=root)) != inputs:
                raise ValueError("inputs changed during verification")
            if managed and mode == "strict":
                if not os.environ.get("DW_HARNESS_EVIDENCE_KEY"):
                    raise ValueError("strict runs require DW_HARNESS_EVIDENCE_KEY")
            name = f"reconcile-{scope['table']}" + (f"--run-{mode}" if managed else "")
            summary = {
                "status": result.status,
                "counts": result.counts,
                "totals": result.totals,
                "truncated": result.truncated,
                "quality": result.quality,
                "rows": result.prechecks.get("rows", {}),
            }
            environments = {"left": public_side(spec.left), "right": public_side(spec.right)}
            for side in environments.values():
                if "path" in side:
                    side["path"] = path_binding(Path(side["path"]), root)
            ev = build_evidence(
                name,
                inputs,
                summary,
                root,
                environments=environments,
                producer="dw-reconcile",
                scope=scope,
                binding_paths=paths,
            )
            output = save_evidence(ev, root, name)
            payload.update(
                evidence="saved", evidence_path=path_binding(output, root), signed=bool(ev["signature"])
            )
        except INPUT_ERRORS as exc:
            if result.status != "fail":
                payload["status"] = "unverified"
            payload["reasons"].append(f"evidence was not saved: {exc}")
    return payload
