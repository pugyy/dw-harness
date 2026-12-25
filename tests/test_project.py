"""V3 project review, including fresh production and independent verification."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from dw_core.files import project_lock, read_json, write_json, write_text
from dw_core.project import plan_project
from dw_core.run import execute
from dw_core.starter import create_project

from . import set_test_env
from .test_e2e_cli import run_cli


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "订单 review"
        self.path = create_project(self.root)
        self.dw = self.root / ".claude/dw"
        self.spec = self.root / "reconcile_orders.json"
        self.export = self.root / "actual_orders.csv"
        self.sql = self.root / "insert_orders.sql"
        set_test_env(self, "DW_HARNESS_EVIDENCE_KEY", "unit-test-only")

    def run_project(self, mode="strict", **kw):
        return execute(plan_project(self.path), mode, **kw)

    def cli(self, *args, exit_code=0):
        proc = run_cli(["run", *args, "--json"], self.root)
        self.assertEqual(proc.returncode, exit_code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_real_cli_one_command_and_portable_reports(self):
        report = self.cli()
        self.assertEqual(report["overall"], "pass")
        self.assertEqual(len(report["reports"]), 2)
        record = report["reports"][0]
        self.assertTrue(record["comparison"]["signed"])
        self.assertEqual(record["impact"][0]["path"], ["mart.orders", "ads.daily_gmv"])
        self.assertEqual(record["quality"]["rows"], 3)
        self.assertIn("freshness", record["quality"]["checks"])
        self.assertEqual(report, read_json(self.dw / "check_report.json"))
        for ext in ("json", "md", "html"):
            text = (self.dw / f"check_report.{ext}").read_text(encoding="utf-8")
            self.assertNotIn("unit-test-only", text)
            self.assertNotIn(str(self.root), text)
            self.assertNotIn("('A',)", text)
        self.assertEqual(self.cli("--verify-only")["overall"], "pass")

    def test_plan_makes_no_writes_or_connections(self):
        with patch("dw_core.reconcile.StarRocksAdapter._connect", side_effect=AssertionError):
            plan = self.cli("--plan", "--table", "mart.orders")
        self.assertEqual(len(plan["targets"]), 1)
        self.assertFalse(self.dw.exists())

    def test_fail_over_missing_and_no_raw_ids(self):
        self.export.write_bytes(
            self.export.read_bytes().replace(b"A,S1,10", b"A,S1,20").replace(b"B,S1,20", b"B,S1,10")
        )
        (self.root / "actual_daily_gmv.csv").unlink()
        data = self.cli(exit_code=1)
        self.assertEqual([r["overall"] for r in data["reports"]], ["fail", "unverified"])
        c = data["reports"][0]["comparison"]
        self.assertEqual(c["counts"]["differences"], 2)
        self.assertEqual(float(c["totals"]["net_amount"]["delta_base_unit"]), 0)
        self.assertNotIn("diffs", c)
        self.assertEqual(c["totals"]["net_amount"]["differences"], 2)
        self.assertIn("34.50", (self.dw / "check_report.html").read_text(encoding="utf-8"))
        self.assertIn("34.50", (self.dw / "check_report.md").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("--verify-only", exit_code=1)["overall"], "fail")

    def test_no_key_cannot_replace_signed_or_reuse_signed(self):
        self.assertEqual(self.run_project()["overall"], "pass")
        ev = list((self.dw / "evidence").glob("*.json"))
        before = [p.read_bytes() for p in ev]
        with patch.object(os, "environ", {**os.environ, "DW_HARNESS_EVIDENCE_KEY": ""}):
            self.assertEqual(self.run_project()["overall"], "unverified")
            self.assertEqual(self.run_project("local")["overall"], "pass")
        self.assertEqual([p.read_bytes() for p in ev], before)
        self.assertEqual(self.run_project(verify_only=True)["overall"], "pass")

    def test_partitions_do_not_overwrite_one_another(self):
        self.run_project()
        paths = [self.path, self.spec, self.export, self.sql]
        old = {p: p.read_bytes() for p in paths}
        for p in paths:
            p.write_bytes(old[p].replace(b"20261115", b"20261116"))
        other = execute(plan_project(self.path, table="mart.orders"))
        self.assertEqual(other["overall"], "pass", other)
        self.assertEqual(len(list((self.dw / "evidence").glob("reconcile-mart.orders*"))), 2)
        for p in paths:
            p.write_bytes(old[p])
        self.assertEqual(self.run_project(verify_only=True)["overall"], "pass")

    def test_sql_and_manifest_drift_invalidate_evidence(self):
        self.run_project()
        for p in (self.sql, self.path, self.export):
            original = p.read_bytes()
            p.write_bytes(original + b"\n")
            self.assertEqual(self.run_project(verify_only=True)["exit_code"], 2)
            p.write_bytes(original)

    def test_dynamic_input_change_during_comparison_is_not_signed(self):
        from dw_core.reconcile import reconcile

        def race(spec):
            result = reconcile(spec)
            self.export.write_bytes(self.export.read_bytes() + b"\n")
            return result

        with patch("dw_core.verification.reconcile", race):
            result = execute(plan_project(self.path, table="mart.orders"))
        self.assertEqual(result["overall"], "unverified")
        self.assertFalse((self.dw / "evidence").exists())

    def test_wrong_sql_target(self):
        self.sql.write_bytes(self.sql.read_bytes().replace(b"mart.orders", b"db.other"))
        self.assertEqual(self.run_project()["exit_code"], 1)

    def test_wrong_unit_or_key_never_signs(self):
        spec = read_json(self.spec)
        spec["metrics"][0]["unit_right"] = "fen"
        write_json(self.spec, spec)
        self.assertEqual(self.run_project()["exit_code"], 2)
        self.assertFalse(list((self.dw / "evidence").glob("reconcile-mart.orders*")))

    def test_remote_reads_explicit_only(self):
        spec = read_json(self.spec)
        spec["left"] = {"adapter": "starrocks", "table": "raw.t", "partition": "20261115"}
        write_json(self.spec, spec)
        with patch("dw_core.reconcile.StarRocksAdapter._connect") as connect:
            self.assertEqual(self.run_project()["exit_code"], 2)
            connect.assert_not_called()
        with self.assertRaises(ValueError):
            self.run_project(verify_only=True, allow_db=True)

    def test_duplicate_target_and_path_escape_refused(self):
        raw = read_json(self.path)
        raw["tables"].append(raw["tables"][0])
        write_json(self.path, raw)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            plan_project(self.path)
        raw["tables"].pop()
        raw["tables"][0]["sql"] = ["../outside.sql"]
        write_json(self.path, raw)
        with self.assertRaisesRegex(ValueError, "outside"):
            plan_project(self.path)

    def test_duplicate_json_fields_refused(self):
        write_text(self.path, '{"version":1,"version":2}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            plan_project(self.path)

    def test_crash_releases_writer_lock(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        code = (
            "import os; from pathlib import Path; from dw_core.files import project_lock; "
            "lock=project_lock(Path.cwd()); lock.__enter__(); os._exit(7)"
        )
        proc = subprocess.run([sys.executable, "-c", code], cwd=self.root, env=env, timeout=20)
        self.assertEqual(proc.returncode, 7)
        with project_lock(self.root):
            self.assertIn("lock", self.cli(exit_code=2)["error"])
            self.assertFalse((self.dw / "check_report.json").exists())
        self.cli()

    def test_interrupted_file_replace_preserves_previous_output(self):
        before = self.path.read_bytes()
        with patch("os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                write_text(self.path, "incomplete")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.root.glob(".dw-*")))

    def test_changed_selects_downstream_and_uses_git_contract_baseline(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True)

        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=dw", "-c", "user.email=dw@example.test", "commit", "-qm", "base")
        self.sql.write_bytes(self.sql.read_bytes() + b"-- changed\n")
        plan = plan_project(self.path, changed=True, base_ref="HEAD")
        self.assertEqual([t.table for t in plan.targets], ["mart.orders", "ads.daily_gmv"])
        self.assertTrue(plan.targets[0].baseline.startswith("git:"))
        self.assertEqual(execute(plan)["overall"], "pass")
        self.assertEqual(execute(plan, verify_only=True)["overall"], "pass")
        write_text(self.root / "unmapped.sql", "SELECT 1")
        self.assertEqual(
            self.cli("--changed", "--base-ref", "HEAD", exit_code=2)["overall"], "unverified"
        )

    def test_report_markup_escapes_untrusted_input(self):
        from dw_core.report import html_report

        report = self.run_project()
        report["reports"][0]["items"][0]["reason"] = "<img src=x onerror=alert(1)>"
        html = html_report(report)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;img", html)

    def test_demo_preserves_existing_files(self):
        with self.assertRaises(ValueError):
            create_project(self.root, "swap")
        self.assertTrue(self.path.exists())

    def use_snapshot(self, *, missing_shop=False):
        snapshot = self.root / "orders.sqlite"
        with closing(sqlite3.connect(snapshot)) as db:
            db.execute(
                "CREATE TABLE orders (order_id TEXT, shop_id TEXT, net_amount TEXT, partition_dt TEXT)"
            )
            db.executemany(
                "INSERT INTO orders VALUES (?,?,?,'20261115')",
                [("A", None if missing_shop else "S1", "10"), ("B", "S1", "20"), ("C", "S2", "4.50")],
            )
            db.execute("INSERT INTO orders VALUES ('A',NULL,'999','20261114')")
            db.commit()
        for path in (self.root / "ddl_orders.sql", self.sql, self.root / "contracts/mart.orders.json"):
            path.write_bytes(path.read_bytes().replace(b"mart.orders", b"orders"))
        manifest = read_json(self.path)
        manifest["tables"] = manifest["tables"][:1]
        manifest["tables"][0]["table"] = "orders"
        write_json(self.path, manifest)
        spec = read_json(self.spec)
        spec["table"] = "orders"
        spec["right"] = {
            "adapter": "sqlite",
            "path": snapshot.name,
            "table": "orders",
            "partition": "20261115",
        }
        write_json(self.spec, spec)
        return snapshot

    def test_snapshot_quality_reads_required_non_metric_columns(self):
        self.use_snapshot(missing_shop=True)
        result = self.cli(exit_code=1)["reports"][0]
        self.assertEqual(result["comparison"]["status"], "pass")
        self.assertEqual(result["quality"]["violations"], {"required.shop_id": 1})
        self.assertEqual(result["quality"]["rows"], 3)
        self.assertEqual(
            self.cli("--verify-only", exit_code=1)["reports"][0]["quality"], result["quality"]
        )

    def test_db_verification_uses_only_bound_summaries(self):
        snapshot = self.use_snapshot()
        fresh = self.run_project()["reports"][0]
        self.assertEqual(fresh["overall"], "pass", fresh)
        with patch(
            "dw_core.reconcile.SQLiteAdapter.iter_rows", side_effect=AssertionError("must not read SQL")
        ):
            verified = self.run_project(verify_only=True)["reports"][0]
        self.assertEqual(verified["quality"], fresh["quality"])
        self.assertEqual(verified["comparison"], fresh["comparison"])
        with closing(sqlite3.connect(snapshot)) as db:
            db.execute("UPDATE orders SET net_amount='200'")
            db.commit()
        self.assertEqual(self.run_project(verify_only=True)["overall"], "unverified")

    def test_missing_configured_references_do_not_silently_pass(self):
        raw = read_json(self.path)
        del raw["tables"][0]["reference_rows"], raw["tables"][0]["as_of"]
        write_json(self.path, raw)
        first = self.run_project()["reports"][0]
        self.assertEqual(first["overall"], "unverified")
        self.assertIn("reference_rows", first["quality"]["reason"])
        self.assertIn("as_of", first["quality"]["reason"])

    def test_contract_money_tolerance_caps_looser_spec(self):
        spec = read_json(self.spec)
        spec["metrics"][0].update(abs_tol="100000", rel_tol="1")
        write_json(self.spec, spec)
        contract_path = self.root / "contracts/mart.orders.json"
        contract = read_json(contract_path)
        contract["quality"]["money_tolerance"] = "0.01%"
        write_json(contract_path, contract)
        self.export.write_bytes(self.export.read_bytes().replace(b"A,S1,10", b"A,S1,11"))
        result = self.run_project()["reports"][0]
        self.assertEqual(result["overall"], "fail", result)
        self.assertEqual(result["comparison"]["counts"]["differences"], 1)

    def test_incorrect_spec_fields_and_key_types_return_diagnostics(self):
        for new in (
            {"max_row": 20},
            {"keys": [{}]},
            {"metrics": [{"column": "abc", "tolerence": "0"}]},
            {"left": {"path": "ex.csv", "key": "unused"}},
            {"right": False},
        ):
            with self.subTest(new=new):
                original = read_json(self.spec)
                write_json(self.spec, {**original, **new})
                self.assertEqual(self.run_project()["exit_code"], 2)
                write_json(self.spec, original)

    def test_shared_snapshot_cannot_be_its_own_reference(self):
        raw = read_json(self.spec)
        raw["left"] = raw["right"]
        write_json(self.spec, raw)
        result = self.run_project()["reports"][0]
        self.assertEqual(result["overall"], "unverified")
        self.assertIn("independent left and right", str(result["items"]))

    def test_changed_limits_scope_to_project_in_git_monorepo(self):
        parent = self.root.parent

        def git(*args):
            subprocess.run(["git", *args], cwd=parent, capture_output=True, check=True)

        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=dw", "-c", "user.email=dw@example.test", "commit", "-qm", "base")
        self.sql.write_bytes(self.sql.read_bytes() + b"-- changed\n")
        write_text(parent / "outside.sql", "SELECT 1")
        plan = plan_project(self.path, changed=True, base_ref="HEAD")
        self.assertFalse(plan.unresolved)
        self.assertEqual(len(plan.targets), 2)
        self.assertEqual(execute(plan)["overall"], "pass")

    def test_ddl_and_etl_both_follow_project_rules(self):
        write_json(self.dw / "harness.json", {"version": 3, "rules": {"column-comments": "error"}})
        path = self.root / "ddl_orders.sql"
        original = path.read_text(encoding="utf-8")
        write_text(path, original.replace(" COMMENT 'key|raw.payments|copy'", ""))
        result = self.run_project()["reports"][0]
        lint = next(i for i in result["items"] if i["name"] == "lint-sql")
        self.assertEqual(lint["status"], "fail", result)
        self.assertIn("ddl_orders.sql", lint["reason"])
        self.assertIn("column-comments", lint["reason"])

    def test_strict_remote_check_stops_before_query_without_key(self):
        raw = read_json(self.spec)
        raw["left"] = {"adapter": "starrocks", "table": "raw.payments", "partition": "20261115"}
        write_json(self.spec, raw)
        with (
            patch.object(os, "environ", {**os.environ, "DW_HARNESS_EVIDENCE_KEY": ""}),
            patch("dw_core.reconcile.StarRocksAdapter._connect") as conn,
        ):
            result = self.run_project(allow_db=True)
            conn.assert_not_called()
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("DW_HARNESS_EVIDENCE_KEY", str(result["reports"][0]["items"]))

    def test_stale_plan_refused_before_signing(self):
        plan = plan_project(self.path)
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            execute(plan)
        self.assertFalse((self.dw / "evidence").exists())

    def test_input_changed_while_later_table_was_running(self):
        from dw_core.verification import produce

        def second_table(*args, **kwargs):
            if kwargs["expected_scope"]["table"] == "ads.daily_gmv":
                self.sql.write_bytes(self.sql.read_bytes() + b"-- edited during another table\n")
            return produce(*args, **kwargs)

        with patch("dw_core.run.produce", second_table):
            result = self.run_project()
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["reports"][0]["items"][-1]["name"], "snapshot")
        self.assertEqual(result["reports"][1]["overall"], "pass")
