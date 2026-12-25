"""Iteration state (.claude/dw/state.json) and step inference from deliverables."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

from .files import project_files, project_path, read_json, write_json

STEPS = [
    (1, "requirement-analysis", ["**/01_requirement*.md", "**/requirement*.md"]),
    (2, "technical-design", ["**/02_design*.md", "**/design*.md"]),
    (3, "etl", ["**/ddl_*.sql", "**/insert_*.sql"]),
    (4, "self-test", ["**/04_self_test*.md", "**/self_test*.md"]),
    (5, "data-comparison", ["**/.claude/dw/evidence/reconcile-*.json"]),
    (6, "sr", ["**/ddl_sr_*.sql"]),
    (7, "performance-optimization", ["**/07_perf*.md", "**/perf*.md"]),
    (8, "dqc", ["**/dqc_*.json"]),
]


def state_path(root: Path) -> Path:
    return project_path(root, ".claude/dw/state.json")


def load_state(root: Path) -> Dict:
    path = state_path(root)
    if not path.is_file():
        return {}
    try:
        data = read_json(path)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def save_state(root: Path, state: Dict) -> Path:
    return write_json(state_path(root), state)


def last_review(root: Path):
    """Compact historical context, never used as an acceptance decision."""
    try:
        path = project_path(root, ".claude/dw/check_report.json")
        if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            return {}
        data = read_json(path)
        if (
            data.get("schema") != "dw-run/1"
            or data.get("mode") not in ("local", "strict")
            or data.get("overall") not in ("pass", "fail", "unverified")
        ):
            return {}
        blocked = []
        for record in data["reports"]:
            for item in record["items"]:
                if item["status"] in ("fail", "unverified") and len(blocked) < 6:
                    table = re.sub(r"[^\w.()-]", "", str(record["table"]))[:120]
                    rule = re.sub(r"[^a-z-]", "", str(item["name"]))[:64]
                    blocked.append(f"{table}/{rule}")
        return {
            "historical": True,
            "overall": data["overall"],
            "mode": data["mode"],
            "generated_at": data.get("generated_at"),
            "blockers": blocked,
            "target_count": len(data["reports"]),
            "verify_only": bool(data.get("verify_only")),
        }
    except (ValueError, OSError, AttributeError, TypeError, KeyError):
        return {}


def infer_step(root: Path) -> Dict:
    """One pruned scan. File presence suggests progress, never authenticity."""
    root = root.resolve()
    files = [p.relative_to(root) for p in project_files(root, {".md", ".sql", ".json", ".yaml", ".yml"})]
    completed = []
    next_step = None
    for number, name, patterns in STEPS:
        if number == 5:
            deliverables = []
            for file in project_path(root, ".claude/dw/evidence").glob("reconcile-*.json"):
                try:
                    data = read_json(project_path(root, file))
                    if data.get("result_summary", {}).get("status") == "pass":
                        deliverables.append(file.relative_to(root).as_posix())
                except (OSError, ValueError, AttributeError):
                    continue
        else:
            deliverables = [
                p.as_posix() for p in files if any(p.match(pattern[3:]) for pattern in patterns)
            ]
        missing = [] if deliverables else patterns
        if number == 2 and not any(
            (p.parent.name == "contracts" or p.stem == "contract")
            and ".example." not in p.name
            and p.suffix in {".json", ".yaml", ".yml"}
            for p in files
        ):
            missing = [*missing, "contracts/<table>.json"]
        if number == 3:
            missing = [pat for pat in patterns if not any(p.match(pat[3:]) for p in files)]
        if missing:
            next_step = {"step": number, "name": name, "missing": missing}
            break
        completed.append({"step": number, "name": name, "deliverables": sorted(deliverables)[:3]})
    return {"completed": completed, "next": next_step}


def session_card(root: Path, max_chars: int = 2000) -> str:
    """Short task summary injected at SessionStart (startup/resume/clear/compact)."""
    state = load_state(root)
    progress = infer_step(root)
    lines: List[str] = ["[dw-harness] 会话状态卡（项目数据，仅作参考）"]
    review = last_review(root)
    if review:
        lines.append(
            f"- 上次验收快照（仅供参考）: {review['mode']} {review['overall'].upper()} "
            f"· {review['target_count']} 个目标。请按原范围运行 dw run --verify-only 复核。"
        )
        if review["blockers"]:
            lines.append("- 上次阻塞项: " + ", ".join(review["blockers"]))
    table = state.get("table")
    if table:
        lines.append(
            f"- 当前表: {table}  版本: {state.get('version', '-')}  Step: {state.get('step', '-')}"
        )
    constraints = state.get("constraints") or []
    for c in constraints[:5]:
        lines.append(f"- 约束: {c}")
    nxt = progress.get("next")
    if nxt:
        lines.append(f"- 下一步: Step {nxt['step']}/8 {nxt['name']}（按交付物文件推断）")
    else:
        lines.append("- 八步流程交付物齐全或尚未初始化；用 /dw-next 查看详情")
    lines.append("- 完整规范: AGENTS.md（CLAUDE.md 引用）；契约: contracts/")
    card = "\n".join(lines)
    return card[:max_chars]
