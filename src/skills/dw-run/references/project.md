# dw.json / project manifest

路径相对清单目录。spec 中的数据路径相对 spec 文件。清单中同表只有一个作用域。

```json
{
  "version": 1,
  "environment": "offline",
  "partition": "20261115",
  "tables": [{
    "table": "mart.orders",
    "contract": "contracts/mart.orders.json",
    "ddl": "ddl_orders.sql",
    "sql": ["insert_orders.sql"],
    "reconcile": "reconcile_orders.json",
    "as_of": "20261116",
    "reference_rows": 3
  }]
}
```

`reconcile_orders.json` 需要真实且相互独立的输入。

```json
{
  "table": "mart.orders",
  "left": {"adapter": "file", "path": "expected_orders.csv", "partition": "20261115"},
  "right": {"adapter": "file", "path": "actual_orders.csv", "partition": "20261115", "partition_column": "partition_dt"},
  "keys": ["order_id"],
  "metrics": [{"column": "net_amount", "unit_left": "fen", "unit_right": "yuan", "abs_tol": "0", "rel_tol": "0"}]
}
```

目标 CSV 须提供完整契约字段与分区列。键与目标契约一致，币种字段全部纳入度量。
有历史契约时补 `baseline`，可为文件或 `git:<revision>:<path>`。外部 DQC 文件用
`dqc` 指定。契约设置时效或波动阈值时，清单需要提供对应的 `as_of` 或 `reference_rows`。
