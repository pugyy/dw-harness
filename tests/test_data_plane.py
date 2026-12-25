"""Contract and adapter acceptance tests. No credentials or live connections."""

from __future__ import annotations

import csv
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dw_core.contracts import ContractError, diff_contracts, load_contract, normalize, validate_contract
from dw_core.dqc import check_rules, gen_rules
from dw_core.files import read_json, write_json, write_text
from dw_core.quality import evaluate_csv
from dw_core.reconcile import MaxComputeAdapter, ReconcileSpec, StarRocksAdapter, reconcile
from dw_core.starter import create_project


class DataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        create_project(self.root)
        self.contract = load_contract(self.root / "contracts/mart.orders.json")[0]
        self.csv = self.root / "actual_orders.csv"
        self.desc = {"adapter": "file", "path": str(self.csv), "partition": "20261115"}

    def test_dqc_counts_and_locations_no_values(self):
        self.contract["quality"]["allowed_values"] = {"shop_id": ["S1"]}
        write_text(
            self.csv,
            "order_id,shop_id,net_amount,partition_dt\n"
            "private,S2,-1,20261115\nprivate,,1.23456,20261114\n,XYZ,abc,20261115\n",
        )
        q = evaluate_csv(self.contract, self.csv, "20261115", as_of="20261117", reference_rows=10)
        self.assertEqual(q["status"], "fail")
        self.assertEqual(
            q["violations"],
            {
                "allowed.shop_id": 2,
                "range.net_amount": 2,
                "key-duplicate": 1,
                "required.shop_id": 1,
                "type.net_amount": 2,
                "partition": 1,
                "key-null": 1,
                "row-count-drift": 1,
                "freshness": 1,
            },
        )
        self.assertNotIn("private", str(q))
        self.assertEqual(q["sample_lines"]["type.net_amount"], [3, 4])

    def test_quality_rule_bounds_inclusive_and_missing_partition(self):
        self.contract["quality"].update(
            min_rows=3, max_rows=3, ranges={"net_amount": {"min": 4.5, "max": 20}}
        )
        q = evaluate_csv(self.contract, self.csv, "20261115", as_of="20261116", reference_rows=3)
        self.assertEqual(q["status"], "pass", q)
        self.assertEqual(evaluate_csv(self.contract, self.csv, max_rows=1)["status"], "unverified")
        self.csv.write_bytes(self.csv.read_bytes().replace(b"partition_dt", b"missing"))
        self.assertEqual(evaluate_csv(self.contract, self.csv, "20261115")["status"], "unverified")

    def test_empty_exports_do_not_pass_by_default(self):
        self.csv.write_bytes(self.csv.read_bytes().splitlines()[0] + b"\n")
        self.assertEqual(evaluate_csv(self.contract, self.csv)["status"], "fail")
        result = reconcile(ReconcileSpec(self.desc, self.desc, ["order_id"], [{"column": "net_amount"}]))
        self.assertEqual(result.status, "unverified")

    def test_dqc_config_semantic_drift(self):
        for field in ("fields", "severity", "table", "type"):
            cfg = gen_rules(self.contract)
            cfg["rules"][0][field] = "wrong"
            self.assertTrue(check_rules(cfg, self.contract))
        cfg = gen_rules(self.contract)
        cfg["rules"].append(cfg["rules"][0])
        self.assertIn("duplicate", check_rules(cfg, self.contract)[0])
        for malformed in ([], {"rules": [None]}, {"rules": None}):
            self.assertTrue(check_rules(malformed, self.contract))

    def test_contract_shape_and_types(self):
        with self.assertRaises(ContractError):
            normalize({"business_keys": "order_id"})
        self.contract["columns"].append({"name": "Order_ID", "type": "string"})
        self.contract["columns"][1]["nullable"] = "false"
        self.contract["columns"][2]["type"] = "decimal(2,5)"
        self.contract["quality"]["ranges"] = {"x": {"min": 2, "max": 1}}
        errors = validate_contract(self.contract)
        for text in ("duplicate column", "nullable", "precision", "unknown field", "min <="):
            self.assertIn(text, str(errors))

    def test_nullable_caliber_and_decimal_integral_capacity_breaking(self):
        revised = normalize(self.contract)
        revised["columns"][2].update(nullable=True, caliber="redefined", type="decimal(20,8)")
        changes = diff_contracts(revised, self.contract)
        self.assertEqual(
            {d["type"] for d in changes if d["breaking"]},
            {"type_narrowed", "nullable_changed", "caliber_changed"},
        )

    def test_all_differences_counted_when_sample_fills(self):
        right = self.root / "different.csv"
        write_text(right, "order_id,net_amount\nA,20\nB,10\nC,\n")
        spec = ReconcileSpec(
            self.desc,
            {**self.desc, "path": str(right)},
            ["order_id"],
            [{"column": "net_amount"}],
            sample_rows=1,
        )
        result = reconcile(spec)
        self.assertEqual(len(result.diffs), 1)
        self.assertEqual(result.counts["differences"], 2)
        self.assertEqual(result.counts["null_mismatches"], 1)

    def test_partial_empty_composite_key_is_invalid(self):
        write_text(self.csv, "order_id,shop_id,net_amount\nA,,10\n")
        result = reconcile(
            ReconcileSpec(self.desc, self.desc, ["order_id", "shop_id"], [{"column": "net_amount"}])
        )
        self.assertEqual(result.status, "fail")
        self.assertEqual(result.prechecks["empty_keys"]["right"], 1)

    def test_decimal_38_digits_not_rounded_to_context(self):
        right = self.root / "right.csv"
        prefix = "order_id,net_amount\nA," + "9" * 34
        write_text(self.csv, prefix + ".0001\n")
        write_text(right, prefix + ".0002\n")
        spec = ReconcileSpec(
            self.desc, {**self.desc, "path": str(right)}, ["order_id"], [{"column": "net_amount"}]
        )
        result = reconcile(spec)
        self.assertEqual(result.diffs[0]["delta"], "0.0001")
        self.assertEqual(result.status, "fail")

    def test_invalid_amount_and_tolerance(self):
        for bad in ("NaN", "Infinity", "1,2", "0.1.2", "1e999999"):
            with self.csv.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows([["order_id", "net_amount"], ["A", bad]])
            spec = ReconcileSpec(self.desc, self.desc, ["order_id"], [{"column": "net_amount"}])
            self.assertEqual(reconcile(spec).status, "unverified")
        for values in (
            {"abs_tol": "-1"},
            {"unit_right": "fen"},
            {"currency_left": "CNY", "currency_right": "USD"},
        ):
            spec = ReconcileSpec(
                self.desc, self.desc, ["order_id"], [{"column": "net_amount", **values}]
            )
            self.assertIn("invalid reconciliation spec", reconcile(spec).reasons[0])

    def test_real_sqlite_read_only_partition(self):
        path = self.root / "含 空格.db"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE orders(order_id TEXT, net_amount TEXT, partition_dt TEXT)")
            conn.executemany(
                "INSERT INTO orders VALUES (?,?,?)",
                [
                    ("A", "10", "20261115"),
                    ("B", "20", "20261115"),
                    ("C", "4.50", "20261115"),
                    ("A", "500", "20261116"),
                ],
            )
            conn.commit()
        original = path.read_bytes()
        side = {"adapter": "sqlite", "path": str(path), "table": "orders", "partition": "20261115"}
        spec = ReconcileSpec(self.desc, side, ["order_id"], [{"column": "net_amount"}])
        result = reconcile(spec)
        self.assertEqual(result.status, "pass", result)
        self.assertEqual(result.counts["matched_keys"], 3)
        self.assertEqual(path.read_bytes(), original)
        side["partition"] = "absent"
        self.assertEqual(reconcile(spec).status, "unverified")

    def test_driver_errors_are_redacted(self):
        left = {"adapter": "starrocks", "table": "raw.t", "partition": "20261115"}
        spec = ReconcileSpec(left, self.desc, ["order_id"], [{"column": "net_amount"}])
        with patch.object(StarRocksAdapter, "_connect", side_effect=OSError("PRIVATE")):
            result = reconcile(spec)
        self.assertEqual(result.status, "unverified")
        self.assertNotIn("PRIVATE", str(result.to_dict()))


class DriverTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("odps"), "optional pyodps")
    def test_pyodps_real_dbapi_without_a_service(self):
        from odps import ODPS

        odps = Mock(spec=ODPS)
        instance = odps.run_sql.return_value
        instance.open_reader.return_value = iter([SimpleNamespace(values=["A", 20])])
        adapter = MaxComputeAdapter({"table": "raw.t", "partition": "20261115"}, ["id"], ["amt"])
        with patch.object(adapter, "_connect", return_value=odps):
            self.assertTrue(adapter.partition_exists())
            rows, truncated = adapter.fetch(20)
        self.assertFalse(truncated)
        self.assertEqual(rows, [{"id": "A", "amt": 20}])
        self.assertIn("= '20261115' LIMIT 21", odps.run_sql.call_args.args[0])
        instance.wait_for_success.assert_called_once_with(timeout=60)
        partition = odps.get_table.return_value.exist_partition.call_args.args[0]
        self.assertEqual(partition["partition_dt"], "20261115")

    @unittest.skipUnless(importlib.util.find_spec("pymysql"), "optional pymysql")
    def test_real_pymysql_parameter_rendering(self):
        import pymysql

        conn = pymysql.connect(defer_connect=True, cursorclass=pymysql.cursors.SSDictCursor)
        conn.server_status = 0
        cursor = conn.cursor()
        sql = cursor.mogrify("WHERE partition_dt = %s LIMIT %s", ("20261115", 31))
        self.assertEqual(sql, "WHERE partition_dt = '20261115' LIMIT 31")
        cursor.close()

    def test_starrocks_metadata_and_stream_close_after_error(self):
        adapter = StarRocksAdapter({"table": "db.t", "partition": "20261115"}, ["id"], ["amt"])
        from unittest.mock import MagicMock

        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[], [{"PartitionName": "p20261115"}]]
        cursor.__iter__.side_effect = TimeoutError
        with patch.object(adapter, "_connect", return_value=conn):
            self.assertTrue(adapter.partition_exists())
            with self.assertRaises(TimeoutError):
                adapter.fetch(3)
        self.assertEqual(cursor.execute.call_args.args[1], ("20261115", 4))
        self.assertEqual(conn.close.call_count, 2)


class FormatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = create_project(self.root)
        self.contract = self.root / "contracts/mart.orders.json"
        self.repo = Path(__file__).resolve().parents[1]

    def validator(self, name):
        if not importlib.util.find_spec("jsonschema"):
            self.skipTest("install test extras to exercise standalone editor schemas")
        import jsonschema

        schema = read_json(self.repo / f"contracts/schema/{name}.schema.json")
        cls = jsonschema.validators.validator_for(schema)
        cls.check_schema(schema)
        return cls(schema)

    def test_editor_schemas_accept_installed_demo_and_scaffold(self):
        manifest = read_json(self.manifest)
        self.validator("project").validate(manifest)
        contract, spec = self.validator("contract"), self.validator("reconcile")
        contract.validate(read_json(self.repo / "src/scaffold/contract.example.json"))
        for entry in manifest["tables"]:
            contract.validate(read_json(self.root / entry["contract"]))
            spec.validate(read_json(self.root / entry["reconcile"]))

    def test_editor_schema_rejects_incomplete_adapter_or_misspelled_rule(self):
        manifest = read_json(self.manifest)
        manifest["tables"][0]["sql"] = []
        self.assertFalse(self.validator("project").is_valid(manifest))
        spec = read_json(self.root / "reconcile_orders.json")
        spec["right"] = {"adapter": "starrocks", "partition": "20261115"}
        self.assertFalse(self.validator("reconcile").is_valid(spec))
        raw = read_json(self.contract)
        raw["quality"]["min_row"] = 2
        self.assertFalse(self.validator("contract").is_valid(raw))
        self.assertTrue(validate_contract(normalize(raw)))

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "YAML extras")
    def test_yaml_and_json_share_digests_and_duplicate_rejection(self):
        import yaml

        path = self.root / "contract.yaml"
        text = yaml.safe_dump(read_json(self.contract), allow_unicode=True)
        write_text(path, text)
        self.assertEqual(load_contract(path)[0], load_contract(self.contract)[0])
        for bad in (
            text + "\nowner: duplicate\n",
            "quality:\n  min_rows: 2\n  min_rows: 1\n",
            "owner: !!python/name:builtins.str ''\n",
            "x: .inf\n",
        ):
            write_text(path, bad)
            with self.assertRaises(ContractError):
                load_contract(path)

    def test_invalid_decimal_and_currency_contracts(self):
        for changes in (
            {"type": "decimal(20,x)"},
            {"type": "decimal(77,3)"},
            {"type": "string", "scale": 2},
            {"unit": "percent"},
            {"type": "decimal(20,4) trailing"},
        ):
            raw = read_json(self.contract)
            raw["columns"][2].update(changes)
            self.assertTrue(validate_contract(normalize(raw)), changes)

    def test_strict_runtime_rejects_unknown_policy_names(self):
        from dw_core.config import ConfigError, HarnessConfig

        path = self.root / ".claude/dw/harness.json"
        for section in (
            {"rules": {"select-star": "off"}},
            {"pii": {"patterns": ["typo"]}},
            {"guard": {"destructve": "deny"}},
            {"reconcile": {"max_row": 20}},
            {"dialects": {}},
        ):
            write_json(path, {"version": 3, **section})
            with self.assertRaises(ConfigError):
                HarnessConfig.load(root=self.root)
        write_json(path, {"version": 2, "legacy_metadata": {}})
        self.assertEqual(HarnessConfig.load(root=self.root).data["version"], 2)

    def test_oversized_json_numbers_are_not_silent_infinity(self):
        write_text(self.contract, '{"v":1e5000}')
        with self.assertRaises(ValueError):
            read_json(self.contract)

    def test_dqc_generation_preserves_source_contract(self):
        from .test_e2e_cli import run_cli

        old = self.contract.read_bytes()
        proc = run_cli(
            ["dqc", "gen", "--contract", str(self.contract), "--out", str(self.contract)], self.root
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.contract.read_bytes(), old)

    def test_cli_dqc_requires_references_and_validates_all_rows(self):
        from .test_e2e_cli import run_cli

        cmd = [
            "dqc",
            "run",
            "--contract",
            str(self.contract),
            "--csv",
            "actual_orders.csv",
            "--partition",
            "20261115",
        ]
        self.assertEqual(run_cli(cmd, self.root).returncode, 2)
        cmd += ["--as-of", "20261116", "--reference-rows", "3"]
        self.assertEqual(run_cli(cmd, self.root).returncode, 0)
        self.assertEqual(run_cli(cmd + ["--as-of", "20261118"], self.root).returncode, 1)
