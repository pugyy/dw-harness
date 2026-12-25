"""Review positional INSERT mappings, lineage and guard parity."""

import tempfile
import unittest
from pathlib import Path

from dw_core.config import ConfigError, HarnessConfig
from dw_core.contracts import load_contract
from dw_core.etl import inspect_target
from dw_core.files import write_json, write_text
from dw_core.guard import GuardEngine
from dw_core.impact import analyze_impact
from dw_core.plan import plan_backfill, plan_ddl
from dw_core.project import plan_project
from dw_core.rules import lint_sql
from dw_core.starter import create_project


class SQLReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = plan_project(create_project(self.root))
        self.target = self.plan.targets[0]
        self.sql = self.target.sql[0]
        self.contract = load_contract(self.target.contract)[0]

    def status(self, sql):
        write_text(self.sql, sql)
        return inspect_target(self.target, self.contract)[0]

    def test_static_partition_and_position(self):
        original = self.sql.read_text(encoding="utf-8")
        self.assertEqual(self.status(original), "pass")
        self.assertEqual(self.status(original.replace("order_id, shop_id", "shop_id, order_id")), "fail")
        self.assertEqual(self.status(original.replace("20261115", "20261116", 1)), "fail")
        self.assertEqual(self.status(original.replace("20261115", "$" + "{day}")), "unverified")
        self.assertEqual(self.status(original.replace(" AS net_amount", "")), "unverified")
        self.assertEqual(self.status(original.replace("order_id, ", "")), "fail")
        self.assertEqual(self.status(original + "\nDELETE FROM db.t WHERE id=1"), "fail")

    def test_ctes_backticks_and_commas_in_function_arguments(self):
        sql = """
            WITH src AS (SELECT id, shop_id, price FROM raw.orders)
            INSERT OVERWRITE TABLE `mart`.`orders` PARTITION (`partition_dt`='20261115')
            SELECT id AS order_id, shop_id, coalesce(price, 0) AS net_amount FROM src
            UNION ALL SELECT order_id, shop_id, net_amount FROM other.src;
        """
        self.assertEqual(self.status(sql), "pass")
        self.assertEqual(
            self.status(sql.replace("SELECT order_id, shop_id", "SELECT shop_id, order_id")), "fail"
        )

    def test_explicit_insert_order(self):
        statement = """INSERT INTO mart.orders (shop_id,order_id,net_amount)
                       PARTITION (partition_dt='20261115')
                       SELECT shop_id, order_id, net_amount FROM a;"""
        self.assertEqual(self.status(statement), "pass")

    def test_scanner_reports_bad_sql_with_line(self):
        for sql in ("SELECT 'broken", "SELECT `unfinished", "SELECT x FROM (SELECT a", "SELECT a)"):
            result = lint_sql(sql, "odps")
            self.assertIn("sql-parse", [i.rule for i in result.errors])
        result = lint_sql("-- heading\nSELECT x;\n -- heading\n SELECT t.* FROM t;", "odps")
        self.assertEqual(result.errors[0].line, 4)
        self.assertFalse(lint_sql("SELECT count(*) FROM a", "odps").errors)

    def test_config_overrides_pack_and_top_level_glob(self):
        config = self.root / ".claude/dw/harness.json"
        write_json(
            config,
            {
                "rules": {"insert-requires-partition": "off"},
                "dialect_rules": {"starrocks": {"insert-requires-partition": "error"}},
            },
        )
        cfg = HarnessConfig.load(self.root)
        self.assertEqual(cfg.resolve_dialect("sr/orders.sql"), "starrocks")
        self.assertTrue(lint_sql("INSERT INTO t SELECT a FROM s", "starrocks", cfg).errors)
        self.assertFalse(lint_sql("INSERT INTO t SELECT a FROM s", "hive", cfg).errors)
        with self.assertRaises(ConfigError):
            cfg.resolve_dialect("x", "typo")
        write_json(config, {"guard": {"destructive": "bad"}})
        with self.assertRaises(ConfigError):
            HarnessConfig.load(self.root)

    def test_lint_money_is_column_scoped(self):
        cfg = HarnessConfig.load(self.root)
        self.assertFalse(
            lint_sql("CREATE TABLE t (net_amount DECIMAL(20,4), speed DOUBLE)", "odps", cfg).errors
        )
        result = lint_sql("SELECT a;\nCREATE TABLE t (id int,\n total_amount FLOAT)", "odps", cfg)
        self.assertEqual(result.errors[0].rule, "money-decimal")
        self.assertEqual(result.errors[0].line, 3)
        cfg.data["rules"]["column-comments"] = "warn"
        q = "CREATE TABLE t (id int COMMENT 'x|y|z', shop string)"
        self.assertEqual(
            len([i for i in lint_sql(q, "odps", cfg).warns if i.rule == "column-comments"]), 1
        )

    def test_transitive_edges_cycles_ctes_and_contracts(self):
        write_text(
            self.root / "lineage.sql",
            "WITH tmp AS (SELECT a FROM ads.daily_gmv) INSERT INTO x SELECT a FROM tmp; "
            "INSERT INTO raw.payments SELECT b FROM x;",
        )
        report = analyze_impact(self.root, "raw.payments", depth=6)
        paths = report.paths["downstream"]
        self.assertEqual([p["table"] for p in paths], ["mart.orders", "ads.daily_gmv", "x"])
        self.assertIn("contract", report.sources)
        self.assertNotIn("tmp", str(analyze_impact(self.root, "x").upstream))
        self.assertEqual(report.downstream[0]["columns"], [])

    def test_ddl_migration_rejects_ambiguous_and_incomplete_sql(self):
        source = "CREATE TABLE t (id int, c varchar(10));"
        for target in ("CREATE TABLE x (id int);", source * 2, "CREATE TABLE t AS SELECT a FROM b"):
            with self.assertRaises(ValueError):
                plan_ddl(source, target)
        plan = plan_ddl(source, "CREATE TABLE t (id int NOT NULL, c varchar(5))")
        self.assertEqual({r["kind"] for r in plan.risks}, {"narrow", "nullability_change"})
        self.assertFalse(plan.candidates)

    def test_backfill_rehearsal_rejects_unsafe_scope(self):
        sql = self.sql.read_text(encoding="utf-8")
        plan = plan_backfill("mart.orders", "20240228", "20240301", sql)
        self.assertEqual(plan.scan_estimation["partition_count"], 3)
        for bad in (
            sql.replace("OVERWRITE", "INTO"),
            sql.replace("mart.", "oops."),
            sql + "DROP TABLE x",
        ):
            with self.assertRaises(ValueError):
                plan_backfill("mart.orders", "20261114", "20261115", bad)
        with self.assertRaises(ValueError):
            plan_backfill("mart.orders", "20261116", "20261115")


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = HarnessConfig.load(self.root)
        self.guard = GuardEngine(self.cfg, env={})

    def test_dml_in_cte_and_subquery(self):
        sql = "WITH x AS (SELECT id FROM b WHERE n = 1) DELETE FROM db.t"
        self.assertEqual(self.guard.evaluate_command(f'mysql -e "{sql}"').decision, "deny")
        self.assertIn("dml-requires-where", {i.rule for i in lint_sql(sql, "odps").errors})

    def test_quoted_protected_target_and_stdin_file(self):
        self.cfg.data["protected_objects"] = ["DB.T"]
        sql = "INSERT INTO `db`.`t` SELECT id FROM s;"
        self.assertEqual(self.guard.evaluate_write("job.sql", sql).decision, "deny")
        write_text(self.root / "a.sql", sql)
        result = self.guard.evaluate_command("env X=1 mysql < a.sql", self.root)
        self.assertEqual(result.decision, "deny")

    def test_policy_exception_needs_approval_and_scope(self):
        path = self.root / ".claude/dw/policy_exceptions.json"
        exception = {
            "id": "t",
            "reason": "temporary",
            "objects": ["db.t"],
            "environment": "dev",
            "operations": ["destructive"],
            "not_after": "2099-01-01",
        }
        for value in (
            exception,
            dict(exception, approver="lead", objects=[]),
            dict(exception, approver="lead", environment="*"),
        ):
            write_json(path, [value])
            self.assertEqual(self.guard.evaluate_command("mysql -e 'DROP TABLE db.t'").decision, "deny")

    def test_root_pii_glob_ask_action_and_mask(self):
        self.cfg.data["pii"]["action"] = "ask"
        d = self.guard.evaluate_write("export.csv", "13812345678")
        self.assertEqual(d.decision, "ask")
        self.assertNotIn("13812345678", str(d.to_dict()))
