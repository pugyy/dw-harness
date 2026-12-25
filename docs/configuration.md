# 项目配置 · Project configuration

[README](../README.md) · [升级](upgrade-from-v2.md) · [验收](e2e-demo.md)

先运行 `dw demo --out orders-review`，进入 `orders-review` 对照以下配置。示例包含上游明细和下游汇总两张表。日常修改清单与契约，保留 Git 历史。

## 一张表的最小清单 · Project manifest

`dw.json` 的版本号独立于插件版本。每个表名在一个清单中出现一次。按需在表内覆盖全局的 `environment` 和 `partition`。所有项目路径相对清单所在目录，对账文件内的数据路径相对该文件。路径解析后必须留在项目内。

```json
{
  "version": 1,
  "environment": "offline",
  "partition": "20261115",
  "tables": [{
    "table": "mart.orders",
    "contract": "contracts/mart.orders.json",
    "sql": ["insert_orders.sql"],
    "ddl": "ddl_orders.sql",
    "reconcile": "reconcile_orders.json",
    "as_of": "20261116",
    "reference_rows": 3
  }]
}
```

| 字段 | 约定 |
|---|---|
| `sql` | 非空 ETL 路径列表。使用实际渲染后的 SQL，计算列显式写 `AS`。同一条语句有多个写入目标时需要人工检查 |
| `ddl` | 该目标的物理建表语句。列位置按物理 DDL 或显式 INSERT 列表确定 |
| `baseline` | 可选。旧契约路径或 `git:<revision>:<path>`，其中 path 相对当前项目。变更模式优先使用 Git 基线中同路径的契约 |
| `dqc` | 可选的外部规则 JSON。存在时检查规则与契约是否仍一致 |
| `as_of` | 按日判断分区年龄的基准日，`yyyyMMdd` 或 `yyyy-MM-dd`。配置 `freshness_days` 时必需 |
| `reference_rows` | 非负整数，业务提供的历史参照行数。配置 `row_count_fluctuation_max` 时必需。参照值为 0 时只接受 0 |

`dw run --plan` 仅列范围，适合在查询和出报告前复核。`--table` 和 `--changed` 互斥。`--changed` 比较本地基线提交和工作树，覆盖已暂存、未暂存、删除以及未忽略的新文件。默认依次尝试 `origin/main`、`main`、`HEAD~1`。CI 推荐显式传 `--base-ref <commit>` 并保证基线可读。未映射的 SQL、契约等以及没有可验收表的变更返回 `2`。

## 表契约 · Table contract

```json
{
  "contract_id": "mart.orders",
  "table": "mart.orders",
  "version": "1",
  "owner": "commerce",
  "granularity": "one row per order_id per day",
  "business_keys": ["order_id"],
  "sources": ["raw.payments"],
  "partition": {"column": "partition_dt", "type": "string", "format": "yyyyMMdd"},
  "columns": [
    {"name": "order_id", "type": "string", "nullable": false},
    {"name": "shop_id", "type": "string", "nullable": false},
    {"name": "net_amount", "type": "decimal(20,4)", "nullable": false, "currency": "CNY", "unit": "yuan"}
  ],
  "quality": {
    "min_rows": 1,
    "ranges": {"net_amount": {"min": "0"}},
    "row_count_fluctuation_max": "10%",
    "freshness_days": 1
  }
}
```

业务键须完整、非空、唯一。`quality` 可配置 `min_rows`、`max_rows`、按列的闭区间 `ranges` 和 `allowed_values` 数组映射。空字段按空值处理，非空要求用 `nullable: false`。日期时效比较分区日期与 `as_of`，不能证明调度按时完成。`sla` 供规则生成和运营交接使用。CSV 行号是诊断样本，数据库质量扫描只保留计数。

```sh
dw contract validate contracts/mart.orders.json
dw dqc run --contract contracts/mart.orders.json --csv actual_orders.csv --partition 20261115 --as-of 20261116 --reference-rows 3
dw dqc gen --contract contracts/mart.orders.json --out dqc_orders.json
dw dqc check --contract contracts/mart.orders.json --config dqc_orders.json
```

生成规则后，在清单中添加 `"dqc": "dqc_orders.json"` 即可纳入版本核对。规则定义检查和真实数据扫描分开报告。生成的联动、调度等规则仍需业务平台落地。

## 键级对账 · Comparison spec

```json
{
  "table": "mart.orders",
  "left": {"adapter": "file", "path": "expected_orders.csv", "partition": "20261115"},
  "right": {"adapter": "file", "path": "actual_orders.csv", "partition": "20261115", "partition_column": "partition_dt"},
  "keys": ["order_id"],
  "metrics": [{
    "column": "net_amount",
    "unit_left": "fen",
    "unit_right": "yuan",
    "abs_tol": "0",
    "rel_tol": "0"
  }]
}
```

- 左侧是独立参照，右侧是待验收目标。CSV 使用 UTF-8，可带 BOM。右侧 CSV 需完整契约字段及分区列。左侧没有 `partition_column` 时，分区来自文件声明，应由导出流程保证。文件目标固定使用 `offline`。
- 左右业务键、指标同名，目标业务键集合须与契约一致。托管验收覆盖全部金额列。币种由契约定义，可用 `currency_left` 与 `currency_right` 显式声明同一币种。禁止隐式汇率换算。
- 金额统一按最小单位比较。`fen`、`cent` 的系数为 1，`yuan` 为 100，`qian_yuan`、`thousand` 为 100000，`million` 为 100000000。无单位的普通数值不缩放。优先用十进制字符串传金额和阈值。
- 单键容差为 `max(abs_tol × 左单位系数, rel_tol × max(|左值|, |右值|))`。任一侧为零时，非零差异一律失败。`quality.money_tolerance` 如为 `"0.01%"`，还会对金额逐键及总额按左值绝对值的万分之一施加上限。两侧 NULL 相等，单侧 NULL 单计差异，必填列另做质量检查。
- 达到 `max_rows` 后继续探测一行，超限即 `UNVERIFIED`。`sample_rows` 只限制样本。空集合对空集合不能证明一致。文件与数据库使用磁盘支持的临时 SQLite 索引，预留与键、指标规模相称的临时空间。

## 只读数据源 · Read-only adapters

| adapter | 配置与凭据 |
|---|---|
| `file` | `path`，可指定 `partition_column` 逐行核验 |
| `sqlite` | `path`、简单表名 `table`、`partition` 和可选的 `partition_column`。使用已关闭、没有活动 WAL 的快照 |
| `maxcompute` | 安装 `.[odps]`，环境变量以 `DW_HARNESS_ODPS_` 开头，后接 `ACCESS_ID`、`ACCESS_KEY`、`PROJECT`、`ENDPOINT` |
| `starrocks` | 安装 `.[sr]`，环境变量以 `DW_HARNESS_SR_` 开头，后接 `HOST`、`USER`、`PASSWORD`、`DATABASE`，可选 `PORT`，默认 9030 |

数据库描述包含 `table` 和 `partition`，`partition_column` 默认 `partition_dt`。远程目标还需要 `right.environment` 与清单一致。StarRocks 分区名可显式填写 `partition_name`，默认尝试分区值与 `p<分区值>`。仅支持单列等值分区。下面展示两个描述片段，替换示例中对应对象后还要将清单环境同步为 `staging`。

```json
{
  "left": {"adapter": "maxcompute", "table": "raw.orders", "partition": "20261115"},
  "right": {"adapter": "starrocks", "table": "mart.orders", "environment": "staging", "partition": "20261115", "partition_name": "p20261115"}
}
```

先确认只读权限和查询范围，使用 `dw run --allow-db`。`--verify-only` 只核对已记录的快照结果，不能发现数据库在取证之后发生的变化。独立 `dw reconcile --spec <file>` 会直接使用配置中的数据源。避免在公共日志中打印该命令的键样本。

## 项目策略 · Policy

`dw init` 提供 [.claude/dw/harness.json 的默认内容](../src/scaffold/harness.json)。CLI 无配置时使用内置默认值。环境变量不需要写进项目文件。

| 配置 | 作用 |
|---|---|
| `dialect.default`、`dialect.by_path` | 显式 `--dialect` 优先，其次项目相对路径匹配、`DW_HARNESS_DIALECT`、默认值。支持 odps、starrocks、hive、spark |
| `rules`、`dialect_rules` | [规则名](../src/dw_core/rules.py) 对应 `error`、`warn`、`off`。方言级策略覆盖全局策略 |
| `protected_objects`、`guard` | 保护对象和危险操作策略。`DW_HARNESS_PROD=1` 启用生产判断。按项目保护这些配置文件 |
| `pii` | 控制指定路径中的手机号、身份证号和银行卡号模式提示。模式命中需要人工复核 |
| `reconcile` | 默认 `sample_rows=20`、`max_rows=1000000`、`query_timeout_seconds=60`。单个 spec 只能收紧项目上限 |
| `evidence.freshness_hours` | 默认 72 小时。无有效密钥、签名错误、过期或输入漂移会阻断严格复核 |

## 契约变更 · Contract migration

```sh
dw contract diff contracts/mart.orders.json --baseline git:HEAD:contracts/mart.orders.json
```

在负责人确认迁移与回滚方案后，使用相同基线执行 `dw contract decide <file> --baseline <baseline> --approver <owner> --reason <decision>`。决定记录在 `.claude/dw/migrations/`，绑定前后版本摘要。审批人文本由调用者提供，合并审批和权限仍由代码托管平台负责。

## English quick reference

The manifest directory is the project root. Scope one table per environment and partition in a single manifest. Resolve input files under that root, with data paths relative to the spec. Store real credentials outside the repository. The examples above match the offline orders project.

Set `reference_rows` when a volume threshold is declared and `as_of` when freshness is declared. Supply full target columns and all monetary metrics. Changes to SQL, schema, data files, policy or the manifest require fresh evidence. A database verification replays its recorded summary without re-reading current warehouse data.

Use the editor schemas for [dw.json](../contracts/schema/project.schema.json), [contracts](../contracts/schema/contract.schema.json) and [comparisons](../contracts/schema/reconcile.schema.json). Runtime checks additionally validate cross-file consistency and real data.
