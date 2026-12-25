"""dw impact: table-level lineage from repo SQL + contracts, column paths when provable.

A DataWorks metadata adapter exists as an opt-in capability; it only talks to
https endpoints whose host is public (localhost/loopback/private/reserved
addresses are rejected before any request is made).
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlencode, urlparse

from .contracts import ContractError, load_contract
from .files import project_files
from .sqlsplit import scan_sql

_TARGET_RE = re.compile(
    r"\b(?:insert\s+(?:overwrite|into)(?:\s+table)?|merge\s+into|"
    r"create\s+(?:or\s+replace\s+)?(?:external\s+)?(?:table|view)(?:\s+if\s+not\s+exists)?)"
    r"\s+([\w.`\[\]]+)",
    re.I,
)
_FROM_RE = re.compile(r"\b(?:from|join)\s+([\w.`\[\]]+)", re.I)
_CTE = re.compile(r"(?:\bwith(?:\s+recursive)?|,)\s*([`\w]+)\s+as\s*\(", re.I)


def _norm(table: str) -> str:
    return re.sub(r'[`\[\]"]', "", table.strip()).lower()


def collect_repo_edges(project_root: Path, unknown=None) -> List[Dict]:
    root = project_root.resolve()
    edges = {}
    unknown = [] if unknown is None else unknown

    def add(source, target, rel, columns, origin):
        if not source or not target or target == source:
            return
        item = edges.setdefault(
            (source, target),
            {
                "source": source,
                "target": target,
                "evidence_files": set(),
                "columns": set(),
                "origins": set(),
            },
        )
        item["evidence_files"].add(rel)
        item["origins"].add(origin)
        item["columns"].update(columns)

    for path in project_files(root, {".sql", ".json", ".yaml", ".yml"}):
        rel = path.relative_to(root)
        try:
            if path.suffix.lower() != ".sql":
                if (
                    "contracts" not in rel.parts
                    and path.stem != "contract"
                    or "schema" in rel.parts
                    or ".example." in path.name
                    or path.name.endswith(".contract.json")
                ):
                    continue
                contract = load_contract(path)[0]
                for name in contract["sources"]:
                    add(_norm(name), _norm(contract["table"]), rel.as_posix(), set(), "contract")
                continue
            statements, problems = scan_sql(path.read_text(encoding="utf-8-sig"))
            if problems:
                unknown.append(f"{rel.as_posix()}: incomplete SQL")
            for stmt in statements:
                code = stmt.code
                targets = {_norm(m[1]) for m in _TARGET_RE.finditer(code)}
                if not targets:
                    continue
                ctes = {_norm(m[1]) for m in _CTE.finditer(code)}
                sources = {_norm(m[1]) for m in _FROM_RE.finditer(code)} - ctes
                plain = (
                    len(sources) == len(targets) == 1
                    and not ctes
                    and len(re.findall(r"\bselect\b", code, re.I)) == 1
                )
                columns = _projection_columns(code) if plain else set()
                for target in targets:
                    for src in sources:
                        add(src, target, rel.as_posix(), columns, "repo-sql")
        except (OSError, ValueError, ContractError, TypeError, AttributeError):
            unknown.append(f"{rel.as_posix()}: could not read lineage input")
    out = []
    for _, edge in sorted(edges.items()):
        for key in ("evidence_files", "columns", "origins"):
            edge[key] = sorted(edge[key])
        edge["column_coverage"] = "plain projection" if edge["columns"] else "table-level only"
        out.append(edge)
    return out


def _projection_columns(code: str):
    match = re.search(r"\bselect\b(.*?)\bfrom\b", code, re.I | re.S)
    if not match:
        return set()
    fields = [c.strip() for c in match[1].split(",")]
    if not all(re.fullmatch(r"[\w.`\[\]]+", c) for c in fields):
        return set()
    return {_norm(c.split(".")[-1]) for c in fields}


def paths_from(edges, table, depth=10, *, upstream=False):
    """One shortest path per reachable table, including cyclic graphs."""
    graph = {}
    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        if source and target:
            if upstream:
                source, target = target, source
            graph.setdefault(_norm(source), set()).add(_norm(target))
    start = _norm(table)
    queue, seen, result = deque([[start]]), {start}, []
    while queue:
        path = queue.popleft()
        if len(path) > depth:
            continue
        for node in sorted(graph.get(path[-1], ())):
            if node not in seen:
                seen.add(node)
                extended = path + [node]
                queue.append(extended)
                result.append({"table": node, "depth": len(path), "path": extended})
    return result


class AdapterNotConfigured(Exception):
    pass


def _host_allowed(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment:
        return False
    hostname = parsed.hostname or ""
    if hostname in ("localhost", "0.0.0.0", "::1", ""):
        return False
    try:
        addr = ipaddress.ip_address(hostname)
        return not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        )
    except ValueError:
        if hostname.endswith(".inner") or "." not in hostname:
            return False
        try:
            records = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
            return bool(records) and all(ipaddress.ip_address(r[4][0]).is_global for r in records)
        except (ValueError, OSError):
            return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class DataWorksLineage:
    """Opt-in adapter; credentials come from env, never from source."""

    def __init__(self, endpoint: str = "", token: str = "", project: str = ""):
        import os

        self.endpoint = endpoint or os.environ.get("DW_HARNESS_DW_ENDPOINT", "")
        self.token = token or os.environ.get("DW_HARNESS_DW_TOKEN", "")
        self.project = project or os.environ.get("DW_HARNESS_DW_PROJECT", "")

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.token)

    def fetch_lineage(self, table: str) -> List[Dict]:
        if not self.configured:
            raise AdapterNotConfigured(
                "DataWorks adapter needs DW_HARNESS_DW_ENDPOINT / _TOKEN env vars"
            )
        url = (
            self.endpoint.rstrip("/")
            + "/lineage?"
            + urlencode({"project": self.project, "table": table})
        )
        if not _host_allowed(url):
            raise AdapterNotConfigured(f"endpoint host rejected by policy: {urlparse(url).hostname}")
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=15) as resp:
            payload = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
        return [
            {
                "source": e.get("source"),
                "target": e.get("target"),
                "columns": e.get("columns", []),
                "origin": "dataworks",
            }
            for e in payload.get("edges", [])
        ]


@dataclass
class ImpactReport:
    table: str
    upstream: List[Dict] = field(default_factory=list)
    downstream: List[Dict] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)
    unknown: List[str] = field(default_factory=list)
    paths: Dict = field(default_factory=dict)
    freshness: str = "current project files"

    def to_dict(self) -> Dict:
        return {
            "table": self.table,
            "upstream": self.upstream,
            "downstream": self.downstream,
            "sources": self.sources,
            "unknown": self.unknown,
            "freshness": self.freshness,
            "paths": self.paths,
        }


def analyze_impact(
    project_root: Path, table: str, adapter: Optional[DataWorksLineage] = None, depth=1
) -> ImpactReport:
    want = _norm(table)
    report = ImpactReport(table=want)
    edges = collect_repo_edges(project_root, report.unknown)
    report.sources.extend(sorted({o for e in edges for o in e["origins"]}))
    for edge in edges:
        if edge["target"] == want and edge["source"]:
            report.upstream.append(edge)
        if edge["source"] == want:
            report.downstream.append(edge)
    if adapter is not None:
        if adapter.configured:
            try:
                for edge in adapter.fetch_lineage(want):
                    if "dataworks" not in report.sources:
                        report.sources.append("dataworks")
                    edges.append(edge)
                    if edge["target"] == want:
                        report.upstream.append(edge)
                    elif edge["source"] == want:
                        report.downstream.append(edge)
            except (AdapterNotConfigured, OSError, ValueError, AttributeError, TypeError):
                report.unknown.append(
                    "dataworks adapter configured but query failed; lineage treated as unknown"
                )
        else:
            report.unknown.append("dataworks adapter not configured")
    report.paths = {
        "downstream": paths_from(edges, want, depth),
        "upstream": paths_from(edges, want, depth, upstream=True),
    }
    if not report.upstream and not report.downstream:
        report.unknown.append("no repo SQL references this table; lineage unknown")
    return report
