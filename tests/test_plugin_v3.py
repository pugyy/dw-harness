"""Exercise the packaged launcher, CLI-only installs, session hooks and stdio."""

from __future__ import annotations

import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dw_core.doctor import run_doctor
from dw_core.files import read_json, write_json, write_text
from dw_core.mcp_selftest import mcp_selftest
from dw_core.migrate import run_init
from dw_core.starter import create_project
from dw_core.state import infer_step, last_review, session_card

from . import set_test_env
from .test_e2e_cli import REPO

PLUGIN = REPO / "plugins/dw-harness"
TEMPLATE = REPO / "template"


class PluginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), "PYTHONUTF8": "1"}
        self.env.pop("PYTHONPATH", None)

    def script(self, script, *args, code=0, payload=None):
        p = subprocess.run(
            [sys.executable, "-B", str(script), *args],
            env=self.env,
            cwd=self.root,
            input=json.dumps(payload) if payload is not None else "",
            capture_output=True,
            encoding="utf-8",
            timeout=40,
        )
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p

    def test_plugin_only_bootstrap_and_demo_no_external_cli(self):
        launcher = PLUGIN / "runner/dw.py"
        self.script(launcher, "init", "--dry-run", "--mcp")
        self.assertFalse((self.root / ".claude").exists())
        self.script(launcher, "init", "--mcp", "--python", sys.executable)
        self.assertFalse((self.root / ".claude/hooks/guard_shell.py").exists())
        self.assertTrue((self.root / "AGENTS.md").is_file())
        self.script(launcher, "mcp", "--selftest")
        # Check both translations against the same known arguments. Never execute
        # arbitrary shell commands extracted from the README.
        commands = ["git clone https://github.com/pugyy/dw-harness.git", "cd dw-harness"]
        for code, args in enumerate(
            (("demo", "--out", "orders-review"), ("demo", "--case", "swap", "--out", "orders-swap"))
        ):
            commands.append(" ".join(["python", launcher.relative_to(REPO).as_posix(), *args]))
            self.script(launcher, *args, code=code)
            folder = self.root / args[-1] / ".claude/dw"
            self.assertTrue((folder / "check_report.html").is_file())
            report = read_json(folder / "check_report.json")
            self.assertEqual(report["exit_code"], code)
            self.assertEqual(report["overall"], ("pass", "fail")[code])
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        chinese, heading, english = readme.partition("## English\n")
        self.assertTrue(heading)
        for section in (chinese, english):
            self.assertIn("\n".join(commands), section)

    def test_independent_statusline_bootstrap_from_plugin(self):
        launcher = PLUGIN / "runner/dw.py"
        self.script(launcher, "init", "--statusline", "--python", sys.executable)
        state = self.root / ".claude/dw/state.json"
        self.assertEqual(read_json(state)["table"], "")
        write_json(state, {"table": "mart.orders", "step": "5"})
        self.script(launcher, "init", "--statusline", "--python", sys.executable)
        self.assertFalse((self.root / ".mcp.json").exists())
        self.assertFalse((self.root / ".claude/hooks/guard_shell.py").exists())
        self.assertTrue((self.root / ".claude/dw_core/state.py").exists())
        proc = self.script(
            self.root / ".claude/hooks/statusline.py",
            payload={"model": {"display_name": "Demo\n\u001b[1m"}},
        )
        self.assertIn("mart.orders", proc.stdout)
        self.assertIn("Step 5", proc.stdout)
        self.assertNotIn("\u001b", proc.stdout)
        self.assertEqual(len(proc.stdout.splitlines()), 1)

    def test_installed_template_runner_and_agents(self):
        run_init(self.root, TEMPLATE, sys.executable, "", mcp=True)
        self.script(self.root / ".claude/runner/dw.py", "demo", "--out", "orders")
        self.script(self.root / ".claude/runner/dw.py", "mcp", "--selftest")
        for path in (self.root / ".claude/skills").glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("agent: dw-harness:", text)
        self.assertIn(
            "- dw-harness:dw-sql-reference",
            (PLUGIN / "agents/data-quality-checker.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "- dw-sql-reference",
            (self.root / ".claude/agents/data-quality-checker.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "agent: dw-harness:data-comparator",
            (PLUGIN / "skills/dw-data-comparison/SKILL.md").read_text(encoding="utf-8"),
        )

    def test_upgrade_preserves_v2_project_policy_and_user_files(self):
        run_init(self.root, TEMPLATE, sys.executable, "spark")
        cfg = self.root / ".claude/dw/harness.json"
        self.assertEqual(read_json(cfg)["dialect"]["default"], "spark")
        run_init(self.root, TEMPLATE, sys.executable, "")
        self.assertEqual(read_json(cfg)["dialect"]["default"], "spark")
        custom = {"version": 2, "dialect": {"default": "hive"}, "protected_objects": ["live.t"]}
        write_json(cfg, custom)
        user = self.root / ".claude/skills/dw-etl/SKILL.md"
        write_text(user, "my team")
        report = run_init(self.root, TEMPLATE, sys.executable, "spark")
        self.assertGreaterEqual(len(report.conflicts), 2)
        self.assertEqual(read_json(cfg), custom)
        self.assertEqual(user.read_text(), "my team")

    def test_doctor_refuses_empty_hook_wiring_and_stale_record(self):
        run_init(self.root, TEMPLATE, sys.executable, "")
        write_json(self.root / ".claude/settings.json", {"hooks": {}})
        write_json(self.root / ".claude/dw/wiring_verified.json", {"tool_version": "2.0.1"})
        with redirect_stdout(io.StringIO()) as log:
            code = run_doctor(self.root, mode="template", json_out=True)
        self.assertEqual(code, 1)
        results = {r["check"]: r["status"] for r in json.loads(log.getvalue())["doctor"]}
        self.assertEqual(results["settings-wiring"], "problem")
        self.assertEqual(results["app-wiring-verified"], "problem")

    def test_guard_evaluates_the_final_sql_on_edit(self):
        config = self.root / ".claude/dw/harness.json"
        write_json(config, {"protected_objects": ["db.protected"]})
        path = self.root / "a.sql"
        write_text(path, "INSERT INTO db.staging SELECT id FROM src")
        proc = self.script(
            PLUGIN / "hooks/guard_write.py",
            payload={
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": str(path),
                    "old_string": "staging",
                    "new_string": "protected",
                },
            },
        )
        self.assertEqual(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_guard_malformed_input_fails_closed(self):
        for script in ("guard_write.py", "guard_shell.py"):
            proc = self.script(PLUGIN / "hooks" / script, payload=[])
            self.assertEqual(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_post_write_contract_feedback(self):
        path = self.root / "contracts/mart.orders.json"
        write_json(path, {"columns": []})
        proc = self.script(
            PLUGIN / "hooks/validate_post.py",
            code=2,
            payload={"tool_name": "Write", "tool_input": {"file_path": str(path)}},
        )
        self.assertIn("missing required field", proc.stderr)

    def test_session_historical_result_and_advice(self):
        create_project(self.root, "swap")
        self.script(PLUGIN / "runner/dw.py", "run", "--mode", "local", code=1)
        review = last_review(self.root)
        self.assertTrue(review["historical"])
        self.assertIn("mart.orders/reconcile", review["blockers"])
        self.assertIn("dw run --verify-only", session_card(self.root))
        line = self.script(PLUGIN / "hooks/statusline.py", payload={})
        self.assertIn("last local FAIL", line.stdout)
        self.assertIn("mart.orders/reconcile", self.script(PLUGIN / "runner/dw.py", "next").stdout)
        self.assertEqual(infer_step(self.root)["next"]["step"], 1)

    def test_malformed_settings_and_registration_are_not_overwritten(self):
        files = [self.root / ".mcp.json", self.root / ".claude/settings.json"]
        for path, obj in zip(files, [{"mcpServers": []}, {"hooks": {"PreToolUse": [None]}}]):
            write_json(path, obj)
        prev = [f.read_bytes() for f in files]
        result = run_init(self.root, TEMPLATE, sys.executable, "", mcp=True)
        self.assertEqual(len(result.conflicts), 2)
        self.assertEqual([f.read_bytes() for f in files], prev)

    def test_mcp_selftest_does_not_invoke_foreign_registration(self):
        write_json(
            self.root / ".mcp.json",
            {"mcpServers": {"dw-harness": {"command": sys.executable, "args": ["-c", "print(23)"]}}},
        )
        with patch("dw_core.mcp_selftest._probe") as probe:
            self.assertFalse(mcp_selftest(root=self.root))
            probe.assert_not_called()


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = runpy.run_path(str(PLUGIN / "mcp/server.py"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        create_project(self.root)
        set_test_env(self, "CLAUDE_PROJECT_DIR", str(self.root))

    def request(self, method, **params):
        return self.server["handle"]({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_unsupported_protocol_negotiated(self):
        reply = self.request("initialize", protocolVersion="future")
        self.assertEqual(reply["result"]["protocolVersion"], "2025-11-25")
        descriptions = self.request("tools/list")["result"]["tools"]
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in descriptions))

    def test_local_plan_and_typed_response(self):
        result = self.request("tools/call", name="get_review_plan", arguments={})["result"]
        self.assertEqual(result["structuredContent"], json.loads(result["content"][0]["text"]))
        self.assertEqual(len(result["structuredContent"]["targets"]), 2)
        self.assertFalse((self.root / ".claude").exists())

    def test_report_error_semantics_and_path_scope(self):
        for path in ("../outside.json", "contracts/mart.orders.json", "reports/missing.json"):
            result = self.request("tools/call", name="get_check_report", arguments={"path": path})[
                "result"
            ]
            self.assertTrue(result["isError"])

    def test_schema_lookup_uses_exact_table_and_no_implicit_network(self):
        with patch("dw_core.impact.DataWorksLineage.fetch_lineage") as remote:
            self.request(
                "tools/call", name="get_lineage", arguments={"table": "raw.payments", "depth": 5}
            )
            remote.assert_not_called()
        for name, n in (("mart.orders", 1), ("mart", 0)):
            reply = self.request("tools/call", name="get_table_schema", arguments={"table": name})
            self.assertEqual(len(reply["result"]["structuredContent"]["matches"]), n)

    def test_invalid_messages_do_not_break_next_request(self):
        buf = io.StringIO()
        self.server["serve"](io.StringIO('[]\n{\n{"jsonrpc":"2.0","id":8,"method":"ping"}\n'), buf)
        messages = [json.loads(line) for line in buf.getvalue().splitlines()]
        self.assertEqual([x["error"]["code"] for x in messages[:2]], [-32600, -32700])
        self.assertEqual(messages[2]["id"], 8)
        self.assertIsNone(
            self.server["handle"]({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

    def test_invalid_parameters_and_tool_name(self):
        for name, args in (
            ("lint_sql", {}),
            ("get_lineage", {"table": "t", "depth": 0}),
            ("other", {}),
            ("get_contract", {"path": 12}),
        ):
            result = self.request("tools/call", name=name, arguments=args)
            self.assertEqual(result["error"]["code"], -32602)
