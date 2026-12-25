"""Select a review scope from a versioned project manifest and local lineage."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .batch import _git_paths, changed_files
from .contracts import load_contract
from .evidence import file_digest, path_binding
from .files import project_path, read_json
from .impact import collect_repo_edges, paths_from
from .reconcile import IDENT_RE, ReconcileSpec
from .verification import INPUT_ERRORS


@dataclass
class Target:
    table: str
    environment: str
    partition: str
    contract: Path
    ddl: Path
    sql: list
    spec: Path
    dqc: Optional[Path] = None
    baseline: Optional[str] = None
    as_of: str = ""
    reference_rows: Optional[int] = None
    impact: list = field(default_factory=list)

    @property
    def scope(self):
        return {"table": self.table, "environment": self.environment, "partition": self.partition}

    def files(self, root):
        files = [self.contract, self.ddl, *self.sql, self.spec]
        if self.dqc:
            files.append(self.dqc)
        if self.baseline and not self.baseline.startswith("git:"):
            files.append(root / self.baseline)
        try:
            _, spec = ReconcileSpec.load(self.spec)
            files.extend(project_path(root, p) for p in spec.file_inputs().values())
        except INPUT_ERRORS:
            pass  # Report a bad spec on its own table, without dropping other tables.
        return files


@dataclass
class Plan:
    root: Path
    manifest: Path
    targets: list
    manifest_digest: str
    base: str = ""
    unresolved: list = field(default_factory=list)
    unknown: list = field(default_factory=list)

    def to_dict(self):
        return {
            "schema": "dw-plan/1",
            "manifest": path_binding(self.manifest, self.root),
            "base": self.base,
            "manifest_digest": self.manifest_digest,
            "unresolved": self.unresolved,
            "lineage_notes": self.unknown,
            "targets": [
                {
                    **t.scope,
                    "impact": t.impact,
                    "files": [path_binding(p, self.root) for p in t.files(self.root)],
                    "baseline": t.baseline,
                }
                for t in self.targets
            ],
        }


def _load(root, manifest):
    data = read_json(manifest)
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("expected a dw.json project manifest with version 1")
    if set(data) - {"version", "tables", "environment", "partition", "$schema"}:
        raise ValueError("unknown project fields in dw.json")
    entries = data.get("tables")
    if not isinstance(entries, list) or not entries:
        raise ValueError("dw.json needs a nonempty tables array")
    targets = {}

    def local(value):
        if not isinstance(value, str) or not value.strip() or Path(value).is_absolute():
            raise ValueError("manifest paths must be relative filenames")
        return project_path(root, manifest.parent / value)

    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("expected a table object")
        name = item.get("table", "")
        if not isinstance(name, str) or not IDENT_RE.fullmatch(name):
            raise ValueError("invalid table name in dw.json")
        if name.lower() in targets:
            raise ValueError(f"duplicate table {name}")
        extra = set(item) - {
            "table",
            "environment",
            "partition",
            "sql",
            "contract",
            "ddl",
            "reconcile",
            "baseline",
            "dqc",
            "as_of",
            "reference_rows",
        }
        if extra:
            raise ValueError(f"{name}: unknown manifest fields {sorted(extra)}")
        scope = [item.get(k, data.get(k)) for k in ("environment", "partition")]
        if not all(isinstance(s, str) and s.strip() and s == s.strip() for s in scope):
            raise ValueError(f"{name}: supply environment and partition as strings")
        if not isinstance(item.get("sql"), list) or not item["sql"]:
            raise ValueError(f"{name}: sql must be a nonempty list")
        missing = [k for k in ("contract", "ddl", "reconcile") if not item.get(k)]
        if missing:
            raise ValueError(f"{name}: missing {', '.join(missing)}")
        baseline = item.get("baseline")
        if baseline is not None:
            if not isinstance(baseline, str):
                raise ValueError(f"{name}: invalid baseline")
            if not baseline.startswith("git:"):
                baseline = path_binding(local(baseline), root)
        if not isinstance(item.get("as_of", ""), str):
            raise ValueError(f"{name}: as_of must be a date string")
        if "reference_rows" in item and (
            type(item["reference_rows"]) is not int or item["reference_rows"] < 0
        ):
            raise ValueError(f"{name}: reference_rows must be a non-negative integer")
        if "as_of" in item:
            from .quality import _day

            _day(item["as_of"])
        paths = [local(p) for p in item["sql"]]
        if len(set(paths)) != len(paths):
            raise ValueError(f"{name}: duplicate sql paths")
        targets[name.lower()] = Target(
            name,
            *scope,
            local(item["contract"]),
            local(item["ddl"]),
            paths,
            local(item["reconcile"]),
            local(item["dqc"]) if "dqc" in item else None,
            baseline,
            item.get("as_of", ""),
            item.get("reference_rows"),
        )
    return targets


def plan_project(manifest: Path, *, table="", changed=False, base_ref=""):
    manifest = manifest.resolve()
    root = manifest.parent
    digest = file_digest(manifest)
    targets = _load(root, manifest)
    plan = Plan(root, manifest, [], digest)
    if table and changed:
        raise ValueError("--table and --changed are mutually exclusive")
    if base_ref and not changed:
        raise ValueError("--base-ref requires --changed")
    if table and table.lower() not in targets:
        raise ValueError(f"table {table} is not managed in this manifest")
    edges = collect_repo_edges(root, plan.unknown)
    for target in targets.values():
        try:
            for source in load_contract(target.contract)[0]["sources"]:
                edges.append({"source": source, "target": target.table})
        except INPUT_ERRORS:
            continue
    for target in targets.values():
        target.impact = paths_from(edges, target.table, max(1, len(edges)))
    selected = {table.lower()} if table else set(targets)
    if changed:
        selected = set()
        plan.base, changes = changed_files(
            root,
            {".sql", ".json", ".yml", ".yaml", ".csv", ".db", ".sqlite", ".sqlite3"},
            base_ref,
            include_deleted=True,
        )
        index = {}
        for name, target in targets.items():
            for path in target.files(root):
                index.setdefault(path, set()).add(name)
        for path in changes:
            rel = path_binding(path, root)
            if path == manifest or rel in (
                ".claude/dw/harness.json",
                ".claude/dw/policy_exceptions.json",
            ):
                selected.update(targets)
            elif path in index:
                selected.update(index[path])
            elif rel.startswith(".claude/dw/migrations/"):
                selected.update(targets)
            elif (
                path.suffix.lower() == ".sql"
                or "contracts" in Path(rel).parts
                or path.name.startswith(("dqc_", "reconcile_"))
            ):
                plan.unresolved.append(rel)
        for name in sorted(selected):
            selected.update(p["table"] for p in targets[name].impact if p["table"] in targets)
        existing = _git_paths(root, plan.base)
        for name in selected:
            target = targets[name]
            relative = path_binding(target.contract, root)
            if relative in existing:
                target.baseline = f"git:{plan.base}:{relative}"
        if not selected and not plan.unresolved:
            plan.unresolved.append("no managed table changed against this Git base")
    if file_digest(manifest) != digest:
        raise ValueError("manifest changed during planning, rerun with a stable manifest")
    plan.targets = [v for k, v in targets.items() if k in selected]
    return plan
