"""Streaming contract assertions on CSV or a scoped database result.

Only counts and source line numbers are returned. No query, arbitrary
expression evaluation, or raw business key is needed to inspect a failure.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .ddl import INT_FAMILY, NUMERIC_FAMILY, parse_type


def _number(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise InvalidOperation
        return result
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("expected a finite number") from exc


def validate_quality(contract):
    q = contract.get("quality", {})
    names = {c["name"] for c in contract["columns"]}
    supported = {
        "min_rows",
        "max_rows",
        "freshness_days",
        "row_count_fluctuation_max",
        "money_tolerance",
        "ranges",
        "allowed_values",
    }
    errors = [f"unknown quality rule: {k}" for k in sorted(set(q) - supported)]
    for key in ("min_rows", "max_rows", "freshness_days"):
        if key in q and (type(q[key]) is not int or q[key] < 0):
            errors.append(f"quality.{key} must be a non-negative integer")
    if not errors and "max_rows" in q and q["max_rows"] < q.get("min_rows", 1):
        errors.append("quality.max_rows is below min_rows")
    for key in ("row_count_fluctuation_max", "money_tolerance"):
        if key in q and (not isinstance(q[key], str) or not re.fullmatch(r"\d+(?:\.\d+)?%", q[key])):
            errors.append(f"quality.{key} expects a percentage string")
    for key in ("ranges", "allowed_values"):
        mapping = q.get(key, {})
        if not isinstance(mapping, dict):
            errors.append(f"quality.{key} must be an object")
            continue
        for field, values in mapping.items():
            if field not in names:
                errors.append(f"quality.{key}: unknown field {field}")
            if key == "ranges":
                try:
                    if not isinstance(values, dict) or not values or set(values) - {"min", "max"}:
                        raise ValueError
                    bounds = [_number(values[k]) for k in ("min", "max") if k in values]
                    if bounds != sorted(bounds):
                        raise ValueError
                except ValueError:
                    errors.append(f"quality.ranges.{field}: expected finite min <= max")
            elif (
                not isinstance(values, list)
                or not values
                or not all(type(v) in (str, int, float) for v in values)
            ):
                errors.append(f"quality.allowed_values.{field}: expected nonempty scalar list")
    return errors


def csv_rows(path: Path, required):
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, strict=True)
        headers = [name.strip() for name in (reader.fieldnames or [])]
        missing = sorted(set(required) - set(headers))
        if missing:
            raise ValueError(f"missing required CSV columns: {', '.join(missing)}")
        if not all(headers) or len(set(headers)) != len(headers):
            raise ValueError("empty or duplicate CSV headers")
        reader.fieldnames = headers
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"CSV row {reader.line_num} does not match its header")
            yield reader.line_num, row


def _fits(value, col, parsed):
    if parsed.family in INT_FAMILY:
        if not re.fullmatch(r"[+-]?[0-9]+", value):
            return False
        bits = 8 << (INT_FAMILY[parsed.family] - 1)
        return -(1 << (bits - 1)) <= int(value) < (1 << (bits - 1))
    if parsed.family in NUMERIC_FAMILY or parsed.family in {"double", "float", "real"}:
        number = _number(value)
        precision = col.get("precision", parsed.precision)
        if parsed.family in NUMERIC_FAMILY and precision is not None:
            scale = col.get("scale", parsed.scale) or 0
            return number.is_zero() or (
                number.adjusted() < precision - scale and number.as_tuple().exponent >= -scale
            )
    if parsed.family in {"varchar", "char"} and parsed.precision:
        return len(value) <= parsed.precision
    if parsed.family == "date":
        datetime.strptime(value, "%Y-%m-%d")
    if parsed.family in {"timestamp", "datetime"}:
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[-+]\d{2}:\d{2})?", value
        ):
            return False
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.family in {"bool", "boolean"}:
        return value.lower() in ("true", "false", "0", "1")
    return True


def _day(value):
    if not re.fullmatch(r"\d{8}|\d{4}-\d{2}-\d{2}", value):
        raise ValueError("expected yyyyMMdd or yyyy-MM-dd")
    return datetime.strptime(value.replace("-", ""), "%Y%m%d").date()


class QualityScan:
    """One pass over the same data used for comparison. Store only key indexes."""

    def __init__(self, contract, partition="", *, as_of="", reference_rows=None, sample_rows=10):
        self.partition = partition
        self.as_of = as_of
        self.reference_rows = reference_rows
        self.sample_rows = sample_rows
        self.keys = contract["business_keys"]
        self.columns = {c["name"]: (c, parse_type(c["type"])) for c in contract["columns"]}
        self.part = contract["partition"]["column"]
        self.quality = q = contract["quality"]
        self.required = list(self.columns)
        if partition and self.part not in self.required:
            self.required.append(self.part)
        self.ranges = {
            k: {bound: _number(value) for bound, value in bounds.items()}
            for k, bounds in q.get("ranges", {}).items()
        }
        self.allowed = {k: set(map(str, vals)) for k, vals in q.get("allowed_values", {}).items()}
        self.counts, self.samples = Counter(), {}
        self.n = 0
        self.checks = []
        self.missing = []

    def start(self, db):
        if self.partition and not self.part:
            raise ValueError("partition requested but contract has no partition column")
        db.execute("CREATE TABLE quality_keys (k TEXT PRIMARY KEY) WITHOUT ROWID")
        supported = (
            set(INT_FAMILY)
            | NUMERIC_FAMILY
            | {
                "string",
                "varchar",
                "char",
                "text",
                "double",
                "float",
                "real",
                "date",
                "timestamp",
                "datetime",
                "bool",
                "boolean",
            }
        )
        for name, (_, parsed) in self.columns.items():
            if parsed.family not in supported:
                self.missing.append(f"unsupported data type for {name}")

    def mark(self, rule, line=None):
        self.counts[rule] += 1
        bucket = self.samples.setdefault(rule, [])
        if line and len(bucket) < self.sample_rows:
            bucket.append(line)

    def add(self, db, row, line=None):
        missing = [k for k in self.required if k not in row]
        if missing:
            raise ValueError("missing result columns: " + ", ".join(missing))
        self.n += 1

        def text(name):
            return "" if row[name] is None else str(row[name]).strip()

        key = [text(k) for k in self.keys]
        if not all(key):
            self.mark("key-null", line)
        elif not db.execute(
            "INSERT OR IGNORE INTO quality_keys VALUES (?)", (json.dumps(key),)
        ).rowcount:
            self.mark("key-duplicate", line)
        if self.partition and text(self.part) != self.partition:
            self.mark("partition", line)
        for name, (col, parsed) in self.columns.items():
            value = text(name)
            if not value:
                if col.get("nullable") is False and name not in self.keys:
                    self.mark("required." + name, line)
                continue
            try:
                if not _fits(value, col, parsed):
                    self.mark("type." + name, line)
            except (ValueError, OverflowError):
                self.mark("type." + name, line)
            if name in self.ranges:
                bounds = self.ranges[name]
                try:
                    v = _number(value)
                    if v < bounds.get("min", v) or v > bounds.get("max", v):
                        self.mark("range." + name, line)
                except ValueError:
                    self.mark("range." + name, line)
            if name in self.allowed and value not in self.allowed[name]:
                self.mark("allowed." + name, line)

    def result(self, status, reason):
        return {
            "status": status,
            "reason": reason,
            "rows": self.n,
            "checks": self.checks,
            "violations": dict(self.counts),
            "sample_lines": self.samples,
        }

    def finish(self):
        q = self.quality
        n = self.n
        self.checks.extend(["row-count", "key-null", "key-duplicate", "required", "type"])
        self.checks.extend("range." + k for k in self.ranges)
        self.checks.extend("allowed." + k for k in self.allowed)
        if self.partition:
            self.checks.append("partition")
        if n < q.get("min_rows", 1) or n > q.get("max_rows", n):
            self.mark("row-count")
        if self.reference_rows is not None:
            if type(self.reference_rows) is not int or self.reference_rows < 0:
                self.missing.append("reference_rows must be a non-negative integer")
            else:
                fraction = _number(q.get("row_count_fluctuation_max", "30%")[:-1]) / 100
                if abs(n - self.reference_rows) > fraction * self.reference_rows:
                    self.mark("row-count-drift")
                self.checks.append("row-count-drift")
        elif "row_count_fluctuation_max" in q:
            self.missing.append("row-count-drift requires reference_rows")
        if self.as_of:
            try:
                age = (_day(self.as_of) - _day(self.partition)).days
                if age < 0 or age > q.get("freshness_days", 1):
                    self.mark("freshness")
                self.checks.append("freshness")
            except ValueError:
                self.missing.append("freshness requires valid as_of and partition dates")
        elif "freshness_days" in q:
            self.missing.append("freshness requires as_of")
        problems = [f"{k}={v}" for k, v in sorted(self.counts.items())] + self.missing
        status = "fail" if self.counts else ("unverified" if self.missing else "pass")
        return self.result(status, ", ".join(problems) or f"{n} rows checked against contract")


def evaluate_csv(
    contract, path: Path, partition="", *, as_of="", reference_rows=None, sample_rows=10, max_rows=None
):
    """Check every exported row without collecting the export in memory."""
    from .contracts import validate_contract

    errors = validate_contract(contract)
    if errors:
        return {"status": "fail", "reason": "; ".join(errors), "checks": [], "rows": 0}
    scan = QualityScan(
        contract, partition, as_of=as_of, reference_rows=reference_rows, sample_rows=sample_rows
    )
    try:
        with closing(sqlite3.connect("")) as db:
            scan.start(db)
            for line, row in csv_rows(path, scan.required):
                if max_rows is not None and scan.n >= max_rows:
                    return scan.result("unverified", f"data exceeds row limit {max_rows}")
                scan.add(db, row, line)
            return scan.finish()
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        return scan.result("unverified", str(exc))
