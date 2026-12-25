"""Generate a small reviewable project from the installed package, offline."""

from __future__ import annotations

from pathlib import Path

from .files import write_json, write_text


def create_project(folder: Path, case="clean"):
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError("demo requires a new or empty output directory, no files replaced")
    partition = "20261115"
    manifest = {"version": 1, "environment": "offline", "partition": partition, "tables": []}
    for table, upstream, key, metric, rows in (
        ("mart.orders", "raw.payments", "order_id", "net_amount", 3),
        ("ads.daily_gmv", "mart.orders", "shop_id", "gmv", 2),
    ):
        stem = table.split(".")[-1]
        orders = stem == "orders"
        contract = {
            "contract_id": table,
            "table": table,
            "version": "1",
            "owner": "commerce",
            "granularity": f"one row per {key} per day",
            "business_keys": [key],
            "sources": [upstream],
            "partition": {"column": "partition_dt", "type": "string", "format": "yyyyMMdd"},
            "columns": [
                {"name": key, "type": "string", "nullable": False},
                *([{"name": "shop_id", "type": "string", "nullable": False}] if orders else []),
                {
                    "name": metric,
                    "type": "decimal(20,4)",
                    "currency": "CNY",
                    "unit": "yuan",
                    "nullable": False,
                },
            ],
            "quality": {
                "min_rows": 1,
                "ranges": {metric: {"min": "0"}},
                "row_count_fluctuation_max": "10%",
                "freshness_days": 1,
            },
        }
        fields = [f"  {key} STRING NOT NULL COMMENT 'key|{upstream}|copy'"]
        if orders:
            fields.append("  shop_id STRING NOT NULL COMMENT 'shop|raw.payments|copy'")
        fields.append(f"  {metric} DECIMAL(20,4) NOT NULL COMMENT 'CNY yuan|{upstream}|net paid'")
        ddl = (
            f"CREATE TABLE {table} (\n"
            + ",\n".join(fields)
            + "\n) PARTITIONED BY (partition_dt STRING);\n"
        )
        projection = (
            "order_id, shop_id, CAST(net_amount / 100 AS DECIMAL(20,4)) AS net_amount"
            if orders
            else "shop_id, SUM(net_amount) AS gmv"
        )
        etl = (
            f"INSERT OVERWRITE TABLE {table} PARTITION (partition_dt='{partition}')\n"
            f"SELECT {projection}\nFROM {upstream}\nWHERE partition_dt='{partition}'"
            + ("" if orders else "\nGROUP BY shop_id")
            + ";\n"
        )
        reference = (
            "order_id,net_amount\nA,1000\nB,2000\nC,450\n" if orders else "shop_id,gmv\nS1,30\nS2,4.50\n"
        )
        if orders:
            first, second = ("20", "10") if case == "swap" else ("10", "20")
            export = (
                f"order_id,shop_id,net_amount,partition_dt\nA,S1,{first},{partition}\n"
                f"B,S1,{second},{partition}\nC,S2,4.50,{partition}\n"
            )
        else:
            export = f"shop_id,gmv,partition_dt\nS1,30,{partition}\nS2,4.50,{partition}\n"
        spec = {
            "table": table,
            "keys": [key],
            "metrics": [
                {
                    "column": metric,
                    "currency_left": "CNY",
                    "currency_right": "CNY",
                    "unit_left": "fen" if orders else "yuan",
                    "unit_right": "yuan",
                    "abs_tol": "0",
                    "rel_tol": "0",
                }
            ],
            "left": {"adapter": "file", "path": f"expected_{stem}.csv", "partition": partition},
            "right": {
                "adapter": "file",
                "path": f"actual_{stem}.csv",
                "partition": partition,
                "partition_column": "partition_dt",
            },
        }
        entry = {
            "table": table,
            "contract": f"contracts/{table}.json",
            "ddl": f"ddl_{stem}.sql",
            "sql": [f"insert_{stem}.sql"],
            "reconcile": f"reconcile_{stem}.json",
            "reference_rows": rows,
            "as_of": "20261116",
        }
        write_json(folder / entry["contract"], contract)
        write_text(folder / entry["ddl"], ddl)
        write_text(folder / entry["sql"][0], etl)
        write_text(folder / spec["left"]["path"], reference)
        write_text(folder / spec["right"]["path"], export)
        write_json(folder / entry["reconcile"], spec)
        manifest["tables"].append(entry)
    write_json(folder / "dw.json", manifest)
    write_text(
        folder / ".gitignore",
        ".claude/dw/evidence/\n.claude/dw/check_report.*\n.claude/dw/.publish.lock\n",
    )
    return folder / "dw.json"
