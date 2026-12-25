"""dw doctor: config present / scripts runnable / real-app wiring verified.

Distinguishes install modes: plugin (hooks live under the plugin root) vs
template (hooks live under <project>/.claude/hooks). Exit code counts only
critical checks; app-wiring is informational unless --strict.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .files import read_json
from .migrate import HOOKS

# Hook onFailure is required for the policy hooks.
MIN_CLAUDE_CODE = "2.1.295"

SCRIPT_NAMES = [
    "guard_shell.py",
    "guard_write.py",
    "validate_post.py",
    "session_context.py",
    "post_compact.py",
    "handoff.py",
    "statusline.py",
]


def _version_tuple(text: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", text)[:3])


def _detect_mode(root: Path, mode: str, plugin_dir: str) -> Dict:
    if mode == "cli":
        return {"mode": "cli", "hooks_dir": root / ".claude/hooks"}
    if mode == "plugin" or plugin_dir:
        if plugin_dir:
            return {"mode": "plugin", "hooks_dir": Path(plugin_dir).resolve() / "hooks"}
        for candidate in ([plugin_dir] if plugin_dir else []) + [
            os.environ.get("CLAUDE_PLUGIN_ROOT", ""),
            str(root / "plugins" / "dw-harness"),
        ]:
            if candidate and (Path(candidate) / "hooks").is_dir():
                return {"mode": "plugin", "hooks_dir": Path(candidate) / "hooks"}
        return {"mode": "plugin", "hooks_dir": root / ".claude" / "hooks"}
    if mode == "template":
        return {"mode": "template", "hooks_dir": root / ".claude" / "hooks"}
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "")
    if plugin_root and (Path(plugin_root) / "hooks").is_dir():
        return {"mode": "plugin", "hooks_dir": Path(plugin_root) / "hooks"}
    if (root / ".claude" / "settings.json").is_file() or (root / ".claude" / "hooks").is_dir():
        return {"mode": "template", "hooks_dir": root / ".claude" / "hooks"}
    repo_plugin = root / "plugins" / "dw-harness" / "hooks"
    if repo_plugin.is_dir():
        return {"mode": "plugin (repo checkout)", "hooks_dir": repo_plugin}
    return {"mode": "cli", "hooks_dir": root / ".claude" / "hooks"}


def run_doctor(
    root: Path,
    python: str = sys.executable,
    hooks_dir: Optional[Path] = None,
    json_out: bool = False,
    mode: str = "auto",
    plugin_dir: str = "",
    strict: bool = False,
) -> int:
    detected = _detect_mode(root, mode, plugin_dir)
    hooks_dir = hooks_dir or detected["hooks_dir"]
    results: List[Dict] = []

    def add(name: str, ok: bool, detail: str, critical: bool = True) -> None:
        results.append(
            {"check": name, "status": "ok" if ok else "problem", "detail": detail, "critical": critical}
        )

    add("python-version", sys.version_info >= (3, 9), f"{sys.version.split()[0]} at {sys.executable}")

    from .config import ConfigError, HarnessConfig

    try:
        config = HarnessConfig.load(root=root)
        add("config-present", True, str(config.path or "defaults (no harness.json yet)"))
    except ConfigError as exc:
        config = None
        add("config-present", False, str(exc))

    add("core-import", True, f"dw_core {__version__} from {Path(__file__).parent}", critical=False)

    # dialect packs actually loadable (wheel-safe package data)
    try:
        from .config import HarnessConfig as _HC

        pack = _HC(data={}, root=root, path=None).dialect_pack("starrocks")
        add(
            "dialect-packs",
            bool(pack.get("rule_levels")),
            f"starrocks pack: {pack.get('rule_levels')} from bundled package data",
        )
    except Exception as exc:  # noqa: BLE001
        add("dialect-packs", False, f"pack load failed: {exc}")

    if (root / "dw.json").is_file():
        try:
            from .project import _load

            targets = _load(root, root / "dw.json")
            missing = sorted(
                {p.name for t in targets.values() for p in t.files(root) if not p.is_file()}
            )
            add(
                "project-inputs",
                not missing,
                "missing: " + ", ".join(missing[:10])
                if missing
                else f"{len(targets)} managed target(s)",
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            add("project-inputs", False, str(exc))
    if detected["mode"] == "cli":
        add(
            "hook-installation",
            False,
            "CLI only. Pass --mode plugin --plugin-dir <path> "
            "or initialise template hooks to check Claude Code",
            critical=strict,
        )
        return _display(results, detected, json_out)

    runnable = True
    detail_parts: List[str] = []
    for name in SCRIPT_NAMES:
        path = hooks_dir / name
        if not path.is_file():
            runnable = False
            detail_parts.append(f"{name}: MISSING")
            continue
        try:
            proc = subprocess.run(
                [python, str(path), "--selftest"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            runnable = False
            detail_parts.append(f"{name}: {exc}")
            continue
        if proc.returncode != 0 or f"dw_core={__version__}" not in proc.stdout:
            runnable = False
            detail_parts.append(f"{name}: exit {proc.returncode} {proc.stderr.strip()[:80]}")
        else:
            detail_parts.append(f"{name}: ok")
    add("hook-scripts", runnable, f"[{detected['mode']}] " + "; ".join(detail_parts))

    is_plugin = "plugin" in detected["mode"]
    settings_path = hooks_dir / "hooks.json" if is_plugin else root / ".claude/settings.json"
    prefix = "${CLAUDE_PLUGIN_ROOT}/hooks/" if is_plugin else "${CLAUDE_PROJECT_DIR}/.claude/hooks/"
    issues = []
    try:
        hooks = read_json(settings_path)["hooks"]
        count = 0
        for event, expected in HOOKS.items():
            for rule in expected:
                matches = [
                    handler
                    for entry in hooks.get(event, [])
                    if entry.get("matcher") == rule.get("matcher")
                    for handler in entry["hooks"]
                    if handler.get("type") == "command"
                    and (handler.get("args") or [None])[-1] == prefix + rule["script"]
                ]
                if len(matches) != 1:
                    issues.append(
                        f"{event} {rule['script']}: expected one binding, found {len(matches)}"
                    )
                    continue
                handler = matches[0]
                if not handler.get("command") or (
                    event == "PreToolUse" and handler.get("onFailure") != "block"
                ):
                    issues.append(f"{event} {rule['script']}: invalid command or failure policy")
                count += 1
        add("settings-wiring", not issues, "; ".join(issues) or f"{count} hook bindings matched")
    except (KeyError, OSError, ValueError, AttributeError, TypeError, IndexError) as exc:
        add("settings-wiring", False, f"invalid {settings_path.name}: {exc}")

    # live claude --version check when the CLI is present
    claude_ok: Optional[bool] = None
    claude_note = f"min Claude Code {MIN_CLAUDE_CODE}"
    try:
        proc = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=15)
        version_text = (proc.stdout or proc.stderr).strip()
        if proc.returncode == 0 and version_text:
            if _version_tuple(version_text) >= _version_tuple(MIN_CLAUDE_CODE):
                claude_ok = True
                claude_note = f"claude {version_text} >= {MIN_CLAUDE_CODE}"
            else:
                claude_ok = False
                claude_note = f"claude {version_text} < required {MIN_CLAUDE_CODE}"
    except (OSError, subprocess.SubprocessError):
        claude_note += "; claude CLI not on PATH (checked only when installed)"
    # a PRESENT but too-old claude breaks fail-closed -> critical;
    # an absent one simply cannot be judged -> informational
    add("claude-version", bool(claude_ok), claude_note, critical=strict or claude_ok is False)

    verified = False
    note = "no current real-app verification record (see docs/e2e-demo.md)"
    try:
        record = read_json(root / ".claude/dw/wiring_verified.json")
        verified = (
            isinstance(record, dict)
            and record.get("tool_version") == __version__
            and record.get("mode") == ("plugin" if is_plugin else "template")
            and all(record.get(k) is True for k in ("startup", "write_feedback", "guard_deny"))
        )
        if verified:
            note = "operator record for this version and mode, not a live probe"
    except (OSError, ValueError):
        pass
    add("app-wiring-verified", verified, note, critical=strict)
    return _display(results, detected, json_out)


def _display(results, detected, json_out):
    if json_out:
        print(
            json.dumps(
                {"doctor": results, "tool_version": __version__, "mode": detected["mode"]}, indent=2
            )
        )
    else:
        for r in results:
            mark = "OK " if r["status"] == "ok" else ("!! " if r["critical"] else "!  ")
            print(f"{mark}{r['check']}: {r['detail']}")
    critical_failures = [r for r in results if r["status"] != "ok" and r["critical"]]
    return 1 if critical_failures else 0
