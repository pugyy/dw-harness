# 端到端验收 · Verification guide

这些命令从 V3 源码目录开始。演示使用合成数据，不需要接入业务数据库。

## 1. 金额互换与离线报告

```sh
python plugins/dw-harness/runner/dw.py demo --out orders-clean
python plugins/dw-harness/runner/dw.py demo --case swap --out orders-swap
```

| 目录 | `mart.orders` | `ads.daily_gmv` | 预期退出码 |
|---|---|---|---:|
| `orders-clean` | 3 个键匹配 | 2 个键匹配 | 0 |
| `orders-swap` | 合计 34.50 元不变，2 个金额值出错 | 2 个键仍匹配 | 1 |

打开 `orders-swap/.claude/dw/check_report.html`。下面是反例的真实输出。HTML 自包含，可离线查找表名和规则。

![两笔错账与相同的总额](review.png)

## 2. 完整验收与证据复核

安装本地 CLI 后，进入上一步生成的正常样例。以下为 PowerShell 示例。

```powershell
python -m pip install .
Set-Location orders-clean
dw run --plan
$env:DW_HARNESS_EVIDENCE_KEY = (dw evidence keygen)
dw run
dw run --verify-only
dw impact --table mart.orders --depth 3
```

在 Bash 中使用 `cd orders-clean` 和 `export DW_HARNESS_EVIDENCE_KEY="$(dw evidence keygen)"`。两次验收均应返回 0。

只在演示目录中为 `insert_orders.sql` 加一行 SQL 注释，再运行 `dw run --verify-only`。预期该表变为 `UNVERIFIED`，命令返回 2。重新运行 `dw run` 后应恢复。严格流程需要同一个密钥，CI 不应每个作业临时生成不同密钥。

## 3. 构建和回归

回到源码根目录，在独立环境执行。

```sh
python -m pip install -e ".[test,deep,sr,odps]"
python scripts/build.py --check
python -m unittest discover -s tests -t . -v
python scripts/run_demo.py
dw doctor --mode cli
dw mcp --selftest
```

`scripts/run_demo.py` 保留旧版 20 个正反例，输出到 `examples/demo/report`。驱动测试用真实 Python 库与受控的离线响应，不消耗真实集群资源。安装包检查见[发布手册](publishing.md)。

## 4. Claude Code 集成

```sh
claude plugin validate .
claude plugin validate ./plugins/dw-harness
python scripts/check_plugin_live.py ./plugins/dw-harness
dw doctor --mode plugin --plugin-dir ./plugins/dw-harness
```

启动测试在临时项目里使用 `--init-only`，检查插件加载和 SessionStart 脚本退出状态。它不进行模型调用。需要账号的完整验证在可信 Linux 环境中执行 `python scripts/check_plugin_live.py ./plugins/dw-harness --with-model`。它使用临时假命令验证写后反馈与危险操作拒绝，模型调用可能产生费用。

`dw doctor --strict` 还要求实际 CLI 版本满足要求并有当前版本的操作员记录。实际验证后方可生成 `.claude/dw/wiring_verified.json`，字段为 `tool_version`、`mode`、`startup`、`write_feedback`、`guard_deny`。版本必须与工具一致，模式为 `plugin` 或 `template`，三个结果均需为布尔真。该文件记录人工验收，不能替代现场验证。

## 5. 真实环境验收

1. 在隔离项目准备两个可独立核对的已知分区，记录预期业务键数、金额和作业标识。先用 CSV 或只读 SQLite 回放。
2. 安装需要的驱动并按[配置](configuration.md)设置只读凭据。预览 `dw run --plan`，核对环境、分区与行数上限。
3. 经授权后执行 `dw run --allow-db`。校验元数据、分区过滤、精度、NULL 与真实返回行数。用预置反例检查差异计数与缺分区行为。查询超时或达到读取上限不能放行。
4. 在没有数据库访问权限但具有相同证据密钥和输入的环境中执行 `dw run --verify-only`。保留执行时间、工具版本、驱动版本和平台结论，避免共享原始日志或敏感数据。

## English

Run the two demo commands above. The swapped amounts must return exit 1 with two differences, even though the shop totals agree. In the clean example, use one temporary signing key, run `dw run` and `dw run --verify-only`, change one SQL file, and verify again. Expect exit 2 until the comparison is regenerated.

Manifest validation, SessionStart, account-backed tool use and live adapters are separate checks. The default plugin probe runs without a model. Only use `--with-model` in a trusted environment, with an authorized account and an isolated test project. Verify actual warehouse behavior against known read-only partitions.
