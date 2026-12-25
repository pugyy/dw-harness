#!/usr/bin/env python3
"""Deterministic build: src/ -> plugins/dw-harness + template/ + marketplace.

Both distribution forms are generated artifacts; `build --check` (CI) fails
on drift so the two can never silently diverge from the single source.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Dict, List

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PLUGIN = REPO / "plugins" / "dw-harness"
TEMPLATE = REPO / "template"
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"

TEXT_SUFFIXES = {".py", ".md", ".json", ".tmpl", ".yml", ".yaml", ".txt", ".ps1", ".sh"}


def version() -> str:
    for line in (SRC / "dw_core" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("cannot read dw_core.__version__")


def hook_config() -> Dict:
    return json.loads((SRC / "dw_core/data/hooks.json").read_text(encoding="utf-8"))


def _write_bytes_deterministic(path: Path, data: bytes) -> None:
    """Write with platform-independent bytes: text content always LF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _copy_deterministic(src: Path, dst: Path) -> None:
    data = src.read_bytes()
    if src.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    _write_bytes_deterministic(dst, data)


def copy_tree(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    for item in sorted(src.rglob("*")):
        if any(part == "__pycache__" for part in item.parts):
            continue
        if item.is_symlink():
            raise ValueError(f"source symlinks cannot be packaged: {item}")
        if item.is_file() and item.suffix.lower() not in TEXT_SUFFIXES and item.name != ".gitignore":
            continue
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            _copy_deterministic(item, target)


def plugin_hook_entry(event: str, block: Dict) -> Dict:
    hook = {
        "type": "command",
        "command": "python",
        "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/" + block["script"]],
        "timeout": block.get("timeout", 30),
    }
    if "onFailure" in block:
        hook["onFailure"] = block["onFailure"]
    entry = {"matcher": block["matcher"]} if block.get("matcher") else {}
    entry["hooks"] = [hook]
    return entry


def template_hook_entry(block: Dict) -> Dict:
    hook = {
        "type": "command",
        "command": "python",
        "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/" + block["script"]],
        "timeout": block.get("timeout", 30),
    }
    if "onFailure" in block:
        hook["onFailure"] = block["onFailure"]
    entry = {"matcher": block["matcher"]} if block.get("matcher") else {}
    entry["hooks"] = [hook]
    return entry


def write_json(path: Path, data: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


PLUGIN_README = """# dw-harness

Review warehouse changes in Claude Code with /dw-harness:dw-run.
The plugin bundles its own Python CLI and requires python 3.9+ on PATH.
No pip installation is needed for JSON contracts or CSV comparisons.

Load this checkout with claude --plugin-dir ./plugins/dw-harness.
Or use /plugin marketplace add pugyy/dw-harness followed by
/plugin install dw-harness@dw-harness in Claude Code.
Start with /dw-harness:dw-bootstrap for project rules. In a terminal, try
python "<plugin-root>/runner/dw.py" demo --out orders-review
and open orders-review/.claude/dw/check_report.html.

Use dw run --plan before a full review. Database connections require explicit
opt-in. A strict run needs DW_HARNESS_EVIDENCE_KEY. Local mode is for preview.
Install the optional MCP server via init --mcp. Claude Code >= 2.1.295.
"""


def copy_skills(target: Path, *, plugin: bool) -> None:
    copy_tree(SRC / "skills", target)
    for path in target.glob("*/SKILL.md"):
        text = path.read_text(encoding="utf-8")
        if not plugin:
            text = text.replace("agent: dw-harness:", "agent: ")
        if "dw " in text and path.parent.name != "dw-bootstrap":
            idx = text.index("\n---\n", 4) + len("\n---\n")
            note = (
                '\n本版本命令入口为 `python "${CLAUDE_SKILL_DIR}/../../runner/dw.py"`。'
                "下文的 `dw` 均为这个入口的简写。\n"
            )
            text = text[:idx] + note + text[idx:]
        _write_bytes_deterministic(path, text.encode("utf-8"))


def copy_agents(target: Path, *, plugin: bool):
    copy_tree(SRC / "agents", target)
    if not plugin:
        for path in target.glob("*.md"):
            text = path.read_text(encoding="utf-8")
            text = text.replace("  - dw-harness:dw-sql-reference", "  - dw-sql-reference")
            _write_bytes_deterministic(path, text.encode("utf-8"))


def build(target_root: Path) -> List[str]:
    """Generate everything under target_root (REPO for real, temp for check)."""
    actions: List[str] = []
    ver = version()
    cfg = hook_config()
    if f'version = "{ver}"' not in (REPO / "pyproject.toml").read_text(encoding="utf-8").splitlines():
        raise SystemExit("pyproject.toml and dw_core versions differ")

    plugin = target_root / "plugins" / "dw-harness"
    (plugin / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    write_json(
        plugin / ".claude-plugin" / "plugin.json",
        {
            "name": "dw-harness",
            "version": ver,
            "description": "Review warehouse changes with SQL guards, contracts, "
            "reconciliation and the 8-step workflow for MaxCompute -> StarRocks.",
            "author": {"name": "pugyy"},
            "license": "MIT",
            "homepage": "https://github.com/pugyy/dw-harness",
            "repository": "https://github.com/pugyy/dw-harness",
            "keywords": ["data-engineering", "sql", "data-contracts", "reconciliation", "data-quality"],
        },
    )
    _copy_deterministic(SRC / "icon.png", plugin / ".claude-plugin" / "icon.png")
    hooks_json = {
        event: [plugin_hook_entry(event, b) for b in blocks] for event, blocks in cfg["hooks"].items()
    }
    write_json(plugin / "hooks" / "hooks.json", {"hooks": hooks_json})
    copy_tree(SRC / "hooks", plugin / "hooks")
    copy_tree(SRC / "dw_core", plugin / "dw_core")  # includes data/dialects packs
    copy_skills(plugin / "skills", plugin=True)
    copy_tree(SRC / "runner", plugin / "runner")
    copy_agents(plugin / "agents", plugin=True)
    copy_tree(SRC / "output-styles", plugin / "output-styles")
    copy_tree(REPO / "mcp", plugin / "mcp")
    _write_bytes_deterministic(plugin / "README.md", PLUGIN_README.replace("\r\n", "\n").encode("utf-8"))
    actions.append("plugins/dw-harness rebuilt")

    template = target_root / "template"
    settings = {
        "hooks": {
            event: [template_hook_entry(b) for b in blocks] for event, blocks in cfg["hooks"].items()
        }
    }
    write_json(template / ".claude" / "settings.json", settings)
    copy_tree(SRC / "hooks", template / ".claude" / "hooks")
    copy_tree(SRC / "dw_core", template / ".claude" / "dw_core")  # includes data/dialects
    copy_skills(template / ".claude" / "skills", plugin=False)
    copy_tree(SRC / "runner", template / ".claude" / "runner")
    copy_agents(template / ".claude" / "agents", plugin=False)
    copy_tree(SRC / "output-styles", template / ".claude" / "output-styles")
    scaffold = SRC / "scaffold"
    _copy_deterministic(scaffold / "CLAUDE.md", template / "CLAUDE.md")
    _copy_deterministic(scaffold / "AGENTS.md", template / "AGENTS.md")
    copy_tree(scaffold / "rules", template / ".claude" / "rules")
    (template / ".claude" / "dw").mkdir(parents=True, exist_ok=True)
    _copy_deterministic(scaffold / "harness.json", template / ".claude" / "dw" / "harness.json")
    _copy_deterministic(
        scaffold / "state.example.json", template / ".claude" / "dw" / "state.example.json"
    )
    _copy_deterministic(scaffold / "v1_hashes.json", template / ".claude" / "dw" / "v1_hashes.json")
    _copy_deterministic(
        scaffold / "policy_exceptions.json", template / ".claude" / "dw" / "policy_exceptions.json"
    )
    (template / ".claude" / "dw" / "mcp").mkdir(parents=True, exist_ok=True)
    _copy_deterministic(REPO / "mcp" / "server.py", template / ".claude" / "dw" / "mcp" / "server.py")
    (template / "contracts").mkdir(parents=True, exist_ok=True)
    _copy_deterministic(
        scaffold / "contract.example.json", template / "contracts" / "contract.example.json"
    )
    _copy_deterministic(scaffold / "dw.gitignore", template / ".claude/dw/.gitignore")
    # Minimal bootstrap resources. Never copy the plugin itself into the target.
    copy_tree(scaffold / "rules", plugin / "scaffold/.claude/rules")
    for rel in (
        "CLAUDE.md",
        "AGENTS.md",
        ".claude/hooks/_bootstrap.py",
        ".claude/hooks/statusline.py",
        "contracts/contract.example.json",
        ".claude/dw/mcp/server.py",
        ".claude/dw/.gitignore",
        ".claude/dw/harness.json",
        ".claude/dw/policy_exceptions.json",
        ".claude/dw/state.example.json",
        ".claude/dw/v1_hashes.json",
    ):
        _copy_deterministic(template / rel, plugin / "scaffold" / rel)
    actions.append("template/ rebuilt (copy-mode install, original command names)")

    write_json(
        target_root / ".claude-plugin" / "marketplace.json",
        {
            "name": "dw-harness",
            "description": "Warehouse change checks for MaxCompute and StarRocks.",
            "owner": {"name": "pugyy"},
            "plugins": [
                {
                    "name": "dw-harness",
                    "source": "./plugins/dw-harness",
                    "description": "Warehouse change review (SQL guards, contracts, "
                    "reconciliation, 8-step workflow)",
                    "version": ver,
                    "category": "data",
                }
            ],
        },
    )
    actions.append("marketplace.json written")
    return actions


def trees_equal(a: Path, b: Path) -> List[str]:
    diffs: List[str] = []

    def files(root: Path):
        return {
            p.relative_to(root).as_posix(): p
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        }

    sa, sb = files(a), files(b)
    for key in sorted(set(sa) | set(sb)):
        if key not in sa:
            diffs.append(f"extra in build: {key}")
        elif key not in sb:
            diffs.append(f"missing from build: {key}")
        elif sa[key].read_bytes() != sb[key].read_bytes():
            diffs.append(f"content drift: {key}")
    return diffs


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="build")
    parser.add_argument(
        "--check", action="store_true", help="verify committed artifacts match src/ (CI drift gate)"
    )
    args = parser.parse_args(argv)
    if not args.check:
        for action in build(REPO):
            print(action)
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        expected = Path(tmp)
        build(expected)
        diffs: List[str] = []
        for generated in ("plugins", "template", ".claude-plugin"):
            live = REPO / generated
            want = expected / generated
            if not live.exists():
                diffs.append(f"missing artifact dir: {generated}/")
                continue
            diffs.extend(trees_equal(want, live))
    if diffs:
        print("BUILD DRIFT DETECTED — regenerate with `python scripts/build.py`:")
        for d in diffs[:40]:
            print("  " + d)
        return 1
    print("build --check: clean (plugins/, template/, marketplace match src/)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
