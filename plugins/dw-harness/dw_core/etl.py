"""Conservative INSERT-to-contract checks for a managed warehouse target."""

from __future__ import annotations

import re

from .ddl import parse_create_table
from .impact import _norm
from .sqlsplit import scan_sql, top_level

_WRITE = re.compile(
    r"\b(?:insert\s+(?:overwrite|into)(?:\s+table)?|merge\s+into|"
    r"update|delete\s+from|create\s+(?:external\s+)?table(?:\s+if\s+not\s+exists)?|"
    r"alter\s+table|drop\s+table|truncate\s+table)\s+([\w.`\[\]]+)",
    re.I,
)
_IDENT = r"[`\[]?[A-Za-z_]\w*[`\]]?"


def _projection(code, offset, expected):
    """Match positional columns. Do not infer an expression's business meaning."""
    outer = top_level(code)
    issues, unknown = [], []
    selects = list(re.finditer(r"\bselect\b(?:\s+(?:distinct|all)\b)?", outer[offset:], re.I))
    if not selects:
        return [], ["no checkable SELECT projection"]
    for select in selects:
        start = offset + select.end()
        end = re.search(
            r"\b(?:from|union|limit|where|order|group|having|qualify)\b", outer[start:], re.I
        )
        stop = start + end.start() if end else len(code)
        cuts = [start] + [start + m.end() for m in re.finditer(",", outer[start:stop])]
        fields = [code[a:b].strip() for a, b in zip(cuts, [v - 1 for v in cuts[1:]] + [stop])]
        if len(fields) != len(expected):
            issues.append(f"expected {len(expected)} projected fields, found {len(fields)}")
            continue
        for pos, (field, wanted) in enumerate(zip(fields, expected), 1):
            alias = re.search(rf"\bas\s+({_IDENT})\s*$", top_level(field).rstrip(), re.I)
            if alias:
                name = _norm(alias[1])
            elif re.fullmatch(rf"(?:{_IDENT}\.)*{_IDENT}", field):
                name = _norm(field.split(".")[-1])
            else:
                unknown.append(f"column {pos} needs explicit AS {wanted} for positional review")
                continue
            if name != wanted.lower():
                issues.append(
                    f"column {pos} maps {name} to {wanted}, review order or add an explicit alias"
                )
    return issues, unknown


def inspect_target(target, contract):
    """Return a check status and actionable reason without running the SQL."""
    errors, unknown = [], []
    tables = [
        t
        for t in parse_create_table(target.ddl.read_text(encoding="utf-8-sig"))
        if t.table.lower() in {target.table.lower(), target.table.lower().split(".")[-1]}
    ]
    if len(tables) != 1 or tables[0].unresolved:
        return "unverified", "no unique, fully parsed DDL for positional review"
    columns = [c.name.lower() for c in tables[0].columns]
    part_col = contract["partition"]["column"].lower()
    seen = 0
    for path in target.sql:
        statements, problems = scan_sql(path.read_text(encoding="utf-8-sig"))
        if problems:
            unknown.append(f"{path.name} contains incomplete SQL")
        for stmt in statements:
            outer = top_level(stmt.code)
            writes = list(_WRITE.finditer(outer))
            if not writes:
                continue
            if len(writes) != 1:
                unknown.append(f"{path.name} has multiple write targets in one statement")
                continue
            write = writes[0]
            name = _norm(write[1])
            wanted = target.table.lower()
            if name not in {wanted, wanted.split(".")[-1]}:
                errors.append(f"{path.name} also writes {name} outside {wanted}")
                continue
            if not write[0].lower().startswith("insert"):
                unknown.append(f"{path.name} requires review of a non-INSERT write")
                continue
            seen += 1
            tail = stmt.code[write.end() :]
            first = re.search(r"\b(select|values|with)\b", top_level(tail), re.I)
            head = tail[: first.start()] if first else tail
            selected = columns
            explicit = re.match(r"\s*\(([^()]*)\)", head)
            if explicit:
                selected = [_norm(name) for name in explicit[1].split(",")]
                if sorted(selected) != sorted(columns):
                    errors.append("explicit INSERT columns differ from physical DDL")
            part = re.search(r"\bpartition\s*\(([^()]*)\)", head, re.I)
            if part and part_col:
                literal = stmt.text[write.end() + part.start(1) : write.end() + part.end(1)]
                pair = re.fullmatch(rf"\s*({_IDENT})\s*=\s*['\"]?([\w-]+)['\"]?\s*", literal)
                if not pair:
                    unknown.append("render the partition expression to check the actual partition")
                elif _norm(pair[1]) != part_col or pair[2] != target.partition:
                    errors.append(f"expected partition {part_col}={target.partition}")
            elif part_col and part_col not in selected:
                unknown.append("target partition is not statically declared")
            failed, unproven = _projection(stmt.code, write.end(), selected)
            errors.extend(f"{path.name}: {e}" for e in failed)
            unknown.extend(f"{path.name}: {u}" for u in unproven)
    if errors:
        return "fail", " / ".join(errors[:5])
    if not seen:
        unknown.append("no INSERT target found in ETL")
    if unknown:
        return "unverified", " / ".join(unknown[:5])
    return "pass", f"{seen} INSERT target(s) and positional mappings reviewed"
