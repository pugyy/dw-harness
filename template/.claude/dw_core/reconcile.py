"""dw reconcile: key-level reconciliation with Decimal money semantics.

Adapters: file (CSV fixtures, full offline demo), MaxCompute, StarRocks.
Database adapters use parameter binding for values and a strict identifier
allowlist for table/partition names (identifiers cannot be bound); read-only
credentials come exclusively from environment variables.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from itertools import islice
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .files import read_json
from .quality import csv_rows

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,2}$")
UNIT_FACTORS = {  # to the smallest unit (fen) for CNY-style scaling
    "fen": Decimal(1),
    "cent": Decimal(1),
    "yuan": Decimal(100),
    "qian_yuan": Decimal(100000),
    "thousand": Decimal(100000),
    "million": Decimal(100000000),
}


@dataclass
class ReconcileSpec:
    left: Dict  # {adapter, path|table, partition}
    right: Dict
    keys: List[str]
    metrics: List[Dict]  # {column, abs_tol, rel_tol, unit_left, unit_right}
    sample_rows: int = 20
    max_rows: int = 1000000

    query_timeout_seconds: int = 60
    # Bound by the managed contract only, never accepted from a spec file.
    money_caps: Dict[str, Decimal] = field(default_factory=dict, init=False, repr=False)

    def to_dict(self) -> Dict:
        return {
            "left": public_side(self.left),
            "right": public_side(self.right),
            "keys": self.keys,
            "metrics": self.metrics,
            "sample_rows": self.sample_rows,
            "max_rows": self.max_rows,
            "query_timeout_seconds": self.query_timeout_seconds,
        }

    @classmethod
    def load(cls, path: Path, defaults=None) -> Tuple[Dict, "ReconcileSpec"]:
        raw = read_json(path)
        if not isinstance(raw, dict):
            raise ValueError("reconciliation spec must be an object")
        if not all(isinstance(raw.get(key), list) and raw[key] for key in ("metrics", "keys")):
            raise ValueError("keys and metrics must be nonempty arrays")
        if not all(isinstance(m, dict) and isinstance(m.get("column"), str) for m in raw["metrics"]):
            raise ValueError("each metric requires a column")
        fields = ("left", "right", "keys", "metrics", "sample_rows", "max_rows", "query_timeout_seconds")
        unknown = set(raw) - set(fields) - {"table", "bindings", "$schema"}
        if unknown:
            raise ValueError(f"unknown spec fields: {sorted(unknown)}")
        if not all(isinstance(raw.get(side), dict) for side in ("left", "right")):
            raise ValueError("left and right must be objects")
        if not all(isinstance(key, str) and key.strip() for key in raw["keys"]):
            raise ValueError("keys must be column names")
        for metric in raw["metrics"]:
            extra = set(metric) - {
                "column",
                "abs_tol",
                "rel_tol",
                "unit_left",
                "unit_right",
                "currency_left",
                "currency_right",
            }
            if extra:
                raise ValueError(f"unknown metric fields: {sorted(extra)}")
        if "bindings" in raw and (
            not isinstance(raw["bindings"], dict)
            or set(raw["bindings"]) - {"sql", "ddl", "contract", "baseline"}
        ):
            raise ValueError("invalid spec.bindings")
        values = {k: raw[k] for k in fields if k in raw}
        for key in ("max_rows", "sample_rows", "query_timeout_seconds"):
            if key in values and (type(values[key]) is not int or values[key] <= 0):
                raise ValueError(f"invalid {key}")
            if defaults and key in defaults:
                values[key] = min(values.get(key, defaults[key]), defaults[key])
        spec = cls(**values)
        for side in ("left", "right"):
            desc = getattr(spec, side)
            if not all(isinstance(v, str) and v.strip() and v == v.strip() for v in desc.values()):
                raise ValueError(f"{side} must contain nonempty strings")
            kind = desc.get("adapter", "file")
            if kind not in ADAPTERS:
                raise ValueError(f"unknown adapter on {side}")
            required = {"path"} if kind == "file" else {"table", "partition"}
            if kind == "sqlite":
                required.add("path")
            allowed = required | {"adapter", "partition", "partition_column", "environment"}
            if kind == "starrocks":
                allowed.add("partition_name")
            if required - set(desc) or set(desc) - allowed:
                raise ValueError(
                    f"invalid fields on {side}: missing {sorted(required - set(desc))}, unknown {sorted(set(desc) - allowed)}"
                )
            if "partition_column" in desc and "partition" not in desc:
                raise ValueError(f"{side}.partition is required with partition_column")
            if kind in ("file", "sqlite"):
                desc = {**desc, "path": str((path.resolve().parent / desc["path"]).resolve())}
                setattr(spec, side, desc)
        return raw, spec

    def evidence_scope(self, table: str) -> Dict:
        if not isinstance(table, str) or not IDENT_RE.fullmatch(table):
            raise ReconcileError("an explicit target table is required for evidence")
        offline = self.right.get("adapter", "file") in ("file", "sqlite")
        if offline and self.right.get("environment", "offline") != "offline":
            raise ReconcileError("file snapshots can only identify the offline environment")
        environment = "offline" if offline else self.right.get("environment")
        if not isinstance(self.left.get("partition"), str) or not self.left.get("partition", "").strip():
            raise ReconcileError("left.partition is required for evidence")
        if not isinstance(environment, str) or (
            not offline and (not environment or environment == "offline")
        ):
            raise ReconcileError("right.environment must identify the database environment")
        if self.left.get("partition") and self.left.get("partition") != self.right.get("partition"):
            raise ReconcileError("left and right partitions differ")
        if (not offline or self.right.get("adapter") == "sqlite") and self.right.get("table") != table:
            raise ReconcileError("right.table must match the evidence target")
        partition = self.right.get("partition")
        if not isinstance(partition, str) or not partition.strip():
            raise ReconcileError("right.partition is required for evidence")
        return {"table": table, "environment": environment, "partition": partition}

    def validate_independence(self):
        left = self.left.get("adapter", "file")
        right = self.right.get("adapter", "file")
        if left != right:
            return
        same_table = self.left.get("table", "").lower() == self.right.get("table", "").lower()
        if left in ("file", "sqlite"):
            a, b = Path(self.left["path"]), Path(self.right["path"])
            if a != b and not (a.exists() and b.exists() and a.samefile(b)):
                return
        if same_table:
            raise ValueError("manifest requires independent left and right inputs")

    def file_inputs(self) -> Dict[str, Path]:
        return {
            f"reconcile:{side}:file": Path(desc["path"])
            for side, desc in (("left", self.left), ("right", self.right))
            if desc.get("adapter", "file") in ("file", "sqlite")
        }


def public_side(desc):
    return {
        k: desc[k]
        for k in (
            "adapter",
            "path",
            "table",
            "environment",
            "partition",
            "partition_column",
            "partition_name",
        )
        if k in desc
    }


class ReconcileError(Exception):
    pass


def _to_decimal(raw) -> Optional[Decimal]:
    if raw is None or raw == "":
        return None
    try:
        text = str(raw).strip()
        if "," in text and not re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            raise InvalidOperation
        value = Decimal(text.replace(",", ""))
        if (
            not value.is_finite()
            or len(value.as_tuple().digits) > 76
            or not -100 <= value.as_tuple().exponent <= 100
        ):
            raise InvalidOperation
        return value
    except (InvalidOperation, ValueError):
        raise ReconcileError("value not numeric or outside supported precision") from None


class FileAdapter:
    kind = "file"

    def __init__(self, desc: Dict, keys: List[str], metrics: List[str]):
        self.path = Path(desc["path"])
        self.partition_column = desc.get("partition_column")
        self.partition = desc.get("partition", "")
        self.keys = keys
        self.metrics = metrics

    def partition_exists(self) -> bool:
        return self.path.is_file()

    def iter_rows(self, limit):
        required = [*self.keys, *self.metrics]
        if self.partition_column:
            required.append(self.partition_column)
        for line, row in islice(csv_rows(self.path, required), limit + 1):
            if self.partition_column and row[self.partition_column] != self.partition:
                raise ReconcileError(f"CSV partition mismatch on line {line}")
            yield row

    def fetch(self, limit: int) -> Tuple[List[Dict], bool]:
        rows = list(self.iter_rows(limit))
        return rows[:limit], len(rows) > limit


class SQLiteAdapter(FileAdapter):
    """Read one explicitly scoped partition from a local SQLite snapshot."""

    kind = "sqlite"

    def __init__(self, desc, keys, metrics):
        super().__init__(desc, keys, metrics)
        self.table = _q(desc["table"])
        self.partition_column = _q(desc.get("partition_column", "partition_dt"))
        if not self.partition or "." in self.table:
            raise ReconcileError("SQLite needs a simple table name and explicit partition")
        if Path(str(self.path) + "-wal").exists():
            raise ReconcileError("use a closed SQLite snapshot without a live WAL")

    def iter_rows(self, limit):
        names = [*self.keys, *self.metrics]
        cols = ", ".join(_quoted(name) for name in names)
        sql = (
            f"SELECT {cols} FROM {_quoted(self.table)} "
            f"WHERE {_quoted(self.partition_column)} = ? LIMIT ?"
        )
        uri = self.path.resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            cursor = db.execute(sql, (self.partition, limit + 1))
            found = False
            for row in cursor:
                found = True
                yield dict(zip(names, row))
            if not found:
                raise ReconcileError("empty SQLite partition")


def _q(identifier: str) -> str:
    """Re-validate an identifier against the allowlist before it may appear
    in a query string. Identifiers cannot be parameter-bound; values can and
    always are. Raises instead of returning anything unvalidated."""
    if not IDENT_RE.fullmatch(identifier or ""):
        raise ReconcileError(f"identifier rejected (allowlist): {identifier!r}")
    return identifier


def _quoted(identifier: str) -> str:
    return ".".join(f"`{part}`" for part in _q(identifier).split("."))


class _DbAdapter:
    kind = "db"

    def __init__(self, desc: Dict, keys: List[str], metrics: List[str], timeout: int = 60):
        self.table = desc["table"]
        self.partition = desc.get("partition", "")
        self.partition_column = desc.get("partition_column", "partition_dt")
        self.partition_name = desc.get("partition_name")
        self.keys = keys
        self.metrics = metrics
        self.timeout = timeout
        if not isinstance(self.partition, str) or not self.partition.strip():
            raise ReconcileError("an explicit database partition is required")
        for ident in [self.table, self.partition_column, *keys, *metrics]:
            _q(ident)

    def partition_exists(self) -> bool:
        """Metadata-level check: is the partition present at all?

        COUNT cannot distinguish 'missing' from 'present but empty'; adapters
        must consult metadata (audit R6). Value is parameter-bound where the
        query is SQL; identifiers stay allowlist-validated.
        """
        exists = self._partition_in_metadata()
        if exists is None:
            raise ReconcileError(f"partition existence undeterminable for {self.table}")
        return exists

    def fetch(self, limit: int) -> Tuple[List[Dict], bool]:
        rows = list(self.iter_rows(limit))
        return rows[:limit], len(rows) > limit

    def _partition_in_metadata(self) -> Optional[bool]:
        raise ReconcileError("partition metadata not implemented for this adapter")


class MaxComputeAdapter(_DbAdapter):
    def _connect(self):
        try:
            from odps import ODPS  # type: ignore
        except ImportError as exc:
            raise ReconcileError(
                "MaxCompute adapter needs the optional pyodps capability "
                "(pip install dw-harness[odps]) and read-only credentials from "
                "DW_HARNESS_ODPS_ACCESS_ID / _ACCESS_KEY / _PROJECT / _ENDPOINT env vars"
            ) from exc
        import os

        for var in (
            "DW_HARNESS_ODPS_ACCESS_ID",
            "DW_HARNESS_ODPS_ACCESS_KEY",
            "DW_HARNESS_ODPS_PROJECT",
            "DW_HARNESS_ODPS_ENDPOINT",
        ):
            if not os.environ.get(var):
                raise ReconcileError(f"missing read-only credential env var: {var}")
        return ODPS(
            os.environ["DW_HARNESS_ODPS_ACCESS_ID"],
            os.environ["DW_HARNESS_ODPS_ACCESS_KEY"],
            project=os.environ["DW_HARNESS_ODPS_PROJECT"],
            endpoint=os.environ["DW_HARNESS_ODPS_ENDPOINT"],
        )

    def _partition_in_metadata(self) -> Optional[bool]:
        from odps.types import PartitionSpec

        table = self._connect().get_table(self.table)
        spec = PartitionSpec()
        spec[self.partition_column] = self.partition
        return bool(table.exist_partition(spec))

    def iter_rows(self, limit):
        from odps import dbapi

        names = [*self.keys, *self.metrics]
        cols = ", ".join(_quoted(c) for c in names)
        sql = (
            f"SELECT {cols} FROM {_quoted(self.table)} "
            f"WHERE {_quoted(self.partition_column)} = ? LIMIT ?"
        )
        conn = dbapi.connect(self._connect())
        try:
            cursor = conn.cursor()
            try:
                cursor.execute(sql, (self.partition, limit + 1), async_=True)
                cursor.instance.wait_for_success(timeout=self.timeout)
                remaining = limit + 1
                while remaining:
                    batch = cursor.fetchmany(min(4096, remaining))
                    if not batch:
                        break
                    for row in batch:
                        yield dict(zip(names, row))
                    remaining -= len(batch)
            finally:
                cursor.close()
        finally:
            conn.close()


class StarRocksAdapter(_DbAdapter):
    def _connect(self):
        try:
            import pymysql  # type: ignore
        except ImportError as exc:
            raise ReconcileError(
                "StarRocks adapter needs the optional pymysql capability "
                "(pip install dw-harness[sr]) and read-only credentials from "
                "DW_HARNESS_SR_HOST / _PORT / _USER / _PASSWORD / _DATABASE env vars"
            ) from exc
        import os

        for var in (
            "DW_HARNESS_SR_HOST",
            "DW_HARNESS_SR_USER",
            "DW_HARNESS_SR_PASSWORD",
            "DW_HARNESS_SR_DATABASE",
        ):
            if not os.environ.get(var):
                raise ReconcileError(f"missing read-only credential env var: {var}")
        return pymysql.connect(
            host=os.environ["DW_HARNESS_SR_HOST"],
            port=int(os.environ.get("DW_HARNESS_SR_PORT", "9030")),
            user=os.environ["DW_HARNESS_SR_USER"],
            password=os.environ["DW_HARNESS_SR_PASSWORD"],
            database=os.environ["DW_HARNESS_SR_DATABASE"],
            connect_timeout=self.timeout,
            read_timeout=self.timeout,
            cursorclass=pymysql.cursors.SSDictCursor,
        )

    def _partition_in_metadata(self) -> Optional[bool]:
        # StarRocks returns PartitionName and Range, rather than Hive-style
        # partition key/value strings. An explicit partition name supports
        # projects with a custom naming policy.
        names = [self.partition_name] if self.partition_name else [self.partition, f"p{self.partition}"]
        conn = self._connect()
        try:
            with conn.cursor() as cursor:
                for name in names:
                    cursor.execute(
                        f"SHOW PARTITIONS FROM {_quoted(self.table)} WHERE PartitionName = %s", (name,)
                    )
                    if any(row.get("PartitionName") == name for row in cursor.fetchall()):
                        return True
                return False
        finally:
            conn.close()

    def iter_rows(self, limit):
        conn = self._connect()
        cols = ", ".join(_quoted(c) for c in [*self.keys, *self.metrics])
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"SELECT {cols} FROM {_quoted(self.table)} "
                    f"WHERE {_quoted(self.partition_column)} = %s LIMIT %s",
                    (self.partition, limit + 1),
                )  # parameter binding, no string assembly
                yield from cursor
        finally:
            conn.close()


ADAPTERS = {
    "file": FileAdapter,
    "sqlite": SQLiteAdapter,
    "maxcompute": MaxComputeAdapter,
    "starrocks": StarRocksAdapter,
}


def _key_of(row: Dict, keys: List[str]) -> Tuple:
    return tuple(_key_part(row.get(k)) for k in keys)


def _key_part(value) -> str:
    return "" if value is None else str(value).strip()


def _unit_factor(unit: Optional[str]) -> Decimal:
    return UNIT_FACTORS.get((unit or "").lower(), Decimal(1))


@dataclass
class ReconcileResult:
    status: str  # pass | fail | unverified
    reasons: List[str] = field(default_factory=list)
    prechecks: Dict = field(default_factory=dict)
    totals: Dict = field(default_factory=dict)
    diffs: List[Dict] = field(default_factory=list)
    null_mismatches: List[Dict] = field(default_factory=list)
    truncated: bool = False
    counts: Dict = field(default_factory=dict)
    quality: Dict = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "status": self.status,
            "reasons": self.reasons,
            "prechecks": self.prechecks,
            "totals": self.totals,
            "diffs": self.diffs,
            "null_mismatches": self.null_mismatches,
            "truncated": self.truncated,
            "counts": self.counts,
            "quality": self.quality,
        }


def reconcile(spec: ReconcileSpec, *, quality=None) -> ReconcileResult:
    result = ReconcileResult(status="unverified", reasons=[])
    try:
        if not isinstance(spec.metrics, list) or not all(isinstance(m, dict) for m in spec.metrics):
            raise ValueError("metrics must be a list of objects")
        metric_cols = [m["column"] for m in spec.metrics]
        if (
            not isinstance(spec.keys, list)
            or not spec.keys
            or not metric_cols
            or not all(isinstance(col, str) and col for col in spec.keys + metric_cols)
            or any(
                type(n) is not int or n <= 0
                for n in (spec.sample_rows, spec.max_rows, spec.query_timeout_seconds)
            )
        ):
            raise ValueError("keys, metrics, sample_rows and max_rows must be nonempty")
        if not isinstance(spec.left, dict) or not isinstance(spec.right, dict):
            raise ValueError("left and right must be objects")
        if len(set(spec.keys + metric_cols)) != len(spec.keys + metric_cols):
            raise ValueError("keys and metrics must be unique and disjoint")
        for metric in spec.metrics:
            if bool(metric.get("unit_left")) != bool(metric.get("unit_right")):
                raise ValueError("declare both units or neither")
            if metric.get("currency_left") != metric.get("currency_right"):
                raise ValueError("currency conversion requires an explicit upstream transformation")
            for key in ("abs_tol", "rel_tol"):
                value = _to_decimal(metric.get(key, 0))
                if value is None or value < 0:
                    raise ValueError(f"{key} must be nonnegative")
            for key in ("unit_left", "unit_right"):
                if metric.get(key) and str(metric[key]).lower() not in UNIT_FACTORS:
                    raise ValueError(f"unsupported reconciliation unit: {metric[key]}")
    except (KeyError, TypeError, ValueError, ReconcileError) as exc:
        result.reasons.append(f"invalid reconciliation spec: {exc}")
        return result
    left_desc = spec.left or {}
    right_desc = spec.right or {}
    try:
        left_ad = ADAPTERS[left_desc.get("adapter", "file")](left_desc, spec.keys, metric_cols)
        right_cols = list(metric_cols)
        if quality is not None:
            right_cols.extend(k for k in quality.required if k not in spec.keys and k not in metric_cols)
        right_ad = ADAPTERS[right_desc.get("adapter", "file")](right_desc, spec.keys, right_cols)
        for adapter in (left_ad, right_ad):
            if isinstance(adapter, _DbAdapter):
                adapter.timeout = spec.query_timeout_seconds
    except KeyError as exc:
        result.reasons.append(f"unknown adapter: {exc}")
        return result
    except ReconcileError as exc:  # bad identifiers, missing required fields
        result.reasons.append(f"adapter rejected the spec: {exc}")
        return result
    except (TypeError, ValueError) as exc:  # malformed spec shapes
        result.reasons.append(f"spec malformed: {type(exc).__name__}: {exc}")
        return result

    def _partition_present(adapter, side: str) -> Optional[bool]:
        """None = existence undeterminable (missing credentials, metadata
        query failure...): a distinguishable UNVERIFIED, never a traceback."""
        try:
            return adapter.partition_exists()
        except ReconcileError as exc:
            result.reasons.append(f"{side} partition check failed: {exc}")
        except Exception as exc:  # driver errors (timeout, auth, schema)
            result.reasons.append(f"{side} partition check failed: {type(exc).__name__}")
        return None

    left_present = _partition_present(left_ad, "left")
    if left_present is None:
        return result
    right_present = _partition_present(right_ad, "right")
    if right_present is None:
        return result
    if not left_present:
        result.reasons.append(
            f"left partition missing/unreadable: {spec.left.get('path', spec.left.get('table'))}"
        )
        return result
    if not right_present:
        result.reasons.append(
            f"right partition missing/unreadable: {spec.right.get('path', spec.right.get('table'))}"
        )
        return result
    try:
        with localcontext() as ctx, closing(sqlite3.connect("")) as db:
            # Accommodate the entire accepted exponent range and aggregate carry.
            ctx.prec = 512
            return _compare(db, spec, result, left_ad, right_ad, quality)
    except (ReconcileError, ValueError) as exc:
        result.reasons.append(f"adapter error: {exc}")
    except Exception as exc:
        result.reasons.append(f"query or comparison failed: {type(exc).__name__}")
    return result


def _compare(db, spec, result, left, right, quality=None):
    """Store the join index in temporary SQLite, keeping only samples in memory.

    Decimal values are serialized as strings. SQLite only compares business
    keys, never numeric values. A sample cap never stops a full comparison.
    """
    cap = spec.sample_rows
    metrics = spec.metrics
    sums = {}
    pre = result.prechecks = {"rows": {}, "empty_keys": {}, "duplicate_keys": {}}
    counts = Counter()
    for side, adapter in (("left", left), ("right", right)):
        name = "rows_" + side
        db.execute(f"CREATE TABLE {name}(k TEXT PRIMARY KEY, v TEXT, n INTEGER) WITHOUT ROWID")
        factors = [_unit_factor(m.get("unit_" + side)) for m in metrics]
        totals = [Decimal(0)] * len(metrics)
        n = empty = 0
        run_quality = side == "right" and quality is not None
        if run_quality:
            quality.start(db)
        rows = adapter.iter_rows(spec.max_rows)
        for row in rows:
            if n >= spec.max_rows:
                result.truncated = True
                rows.close()
                break
            n += 1
            if run_quality:
                quality.add(db, row)
            if not all(k in row for k in spec.keys):
                raise ReconcileError(f"{side} missing business key columns")
            key = _key_of(row, spec.keys)
            if not all(key):
                empty += 1
            values = []
            for i, metric in enumerate(metrics):
                col = metric["column"]
                if col not in row:
                    raise ReconcileError(f"{side} missing column: {col}")
                value = _to_decimal(row[col])
                if value is not None:
                    value *= factors[i]
                    totals[i] += value
                values.append(str(value) if value is not None else None)
            db.execute(
                f"INSERT INTO {name} VALUES (?,?,1) ON CONFLICT(k) DO UPDATE SET n=n+1",
                (json.dumps(key), json.dumps(values)),
            )
        pre["rows"][side] = n
        pre["empty_keys"][side] = empty
        pre["duplicate_keys"][side] = {
            str(tuple(json.loads(k))): size
            for k, size in db.execute(f"SELECT k,n FROM {name} WHERE n>1 ORDER BY k LIMIT ?", (cap,))
        }
        counts[f"duplicate_keys_{side}"] = db.execute(
            f"SELECT count(*) FROM {name} WHERE n>1"
        ).fetchone()[0]
        sums[side] = totals
    result.counts = counts
    if result.truncated:
        result.reasons.append(f"row limit ({spec.max_rows}) exceeded, truncated comparison discarded")
        return result
    if quality is not None:
        result.quality = quality.finish()
    if not any(pre["rows"].values()):
        result.reasons.append("both partitions empty, no comparable keys")
        return result
    if any(pre["duplicate_keys"].values()):
        result.status = "fail"
        result.reasons.append("duplicate business keys found")
    if any(pre["empty_keys"].values()):
        result.status = "fail"
        result.reasons.append("empty business keys found")
    if result.status == "fail":
        return result
    for side, other in (("left", "right"), ("right", "left")):
        label = "keys_missing_on_" + side
        pre[label] = []
        counts[label] = 0
        for (k,) in db.execute(
            f"SELECT k FROM rows_{other} EXCEPT SELECT k FROM rows_{side} ORDER BY k"
        ):
            counts[label] += 1
            if len(pre[label]) < cap:
                pre[label].append(str(tuple(json.loads(k))))
        if counts[label]:
            result.reasons.append(f"{counts[label]} business keys missing on {side}")
    tolerances = []
    for i, metric in enumerate(metrics):
        lsum, rsum = sums["left"][i], sums["right"][i]
        result.totals[metric["column"]] = {
            "left_base_unit": str(lsum),
            "right_base_unit": str(rsum),
            "delta_base_unit": str(rsum - lsum),
            "target_unit": metric.get("unit_right") or "",
            "left_in_target_unit": format(lsum / _unit_factor(metric.get("unit_right")), "f"),
            "right_in_target_unit": format(rsum / _unit_factor(metric.get("unit_right")), "f"),
            "delta_in_target_unit": format((rsum - lsum) / _unit_factor(metric.get("unit_right")), "f"),
            "differences": 0,
            "null_mismatches": 0,
        }
        ceiling = spec.money_caps.get(metric["column"])
        if ceiling is not None and abs(rsum - lsum) > ceiling * abs(lsum):
            result.reasons.append(f"{metric['column']} total exceeds contract money tolerance")
        tolerances.append(
            (
                _to_decimal(metric.get("abs_tol", 0)) * _unit_factor(metric.get("unit_left")),
                _to_decimal(metric.get("rel_tol", 0)),
            )
        )
    counts["differences"] = counts["null_mismatches"] = counts["matched_keys"] = 0
    for k, lv, rv in db.execute(
        "SELECT l.k,l.v,r.v FROM rows_left l JOIN rows_right r ON l.k=r.k ORDER BY l.k"
    ):
        counts["matched_keys"] += 1
        if lv == rv:
            continue
        for i, (a, b) in enumerate(zip(json.loads(lv), json.loads(rv))):
            if a == b:
                continue
            metric = metrics[i]["column"]
            if a is None or b is None:
                counts["null_mismatches"] += 1
                result.totals[metric]["null_mismatches"] += 1
                if len(result.null_mismatches) < cap:
                    result.null_mismatches.append(
                        {
                            "key": str(tuple(json.loads(k))),
                            "column": metric,
                            "left": a or "NULL",
                            "right": b or "NULL",
                        }
                    )
                continue
            lbase, rbase = Decimal(a), Decimal(b)
            delta = rbase - lbase
            abs_tol, rel_tol = tolerances[i]
            tolerance = max(abs_tol, rel_tol * max(abs(lbase), abs(rbase)))
            if metric in spec.money_caps:
                tolerance = min(tolerance, spec.money_caps[metric] * abs(lbase))
            zero = not lbase or not rbase
            if delta and (zero or abs(delta) > tolerance):
                counts["differences"] += 1
                result.totals[metric]["differences"] += 1
                if len(result.diffs) < cap:
                    result.diffs.append(
                        {
                            "key": str(tuple(json.loads(k))),
                            "column": metric,
                            "left": a,
                            "right": b,
                            "delta": str(delta),
                            "tolerance": "zero-baseline: any nonzero delta fails"
                            if zero
                            else str(tolerance),
                        }
                    )
    if counts["null_mismatches"]:
        result.reasons.append(f"{counts['null_mismatches']} NULL vs value mismatches")
    if counts["differences"]:
        result.reasons.append(
            f"{counts['differences']} {'value' if counts['differences'] == 1 else 'values'} outside tolerance across {counts['matched_keys']} matched {'key' if counts['matched_keys'] == 1 else 'keys'}."
        )
    result.status = "fail" if result.reasons else "pass"
    if result.status == "pass":
        result.reasons.append(f"{counts['matched_keys']} keys compared within per-metric tolerances")
    return result
