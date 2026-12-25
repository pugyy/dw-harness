# dw-harness

**Warehouse change review for Claude Code and CI**

**面向 MaxCompute 和 StarRocks 的数仓变更验收**

[GitHub](https://github.com/pugyy/dw-harness) · [Configuration / 配置](https://github.com/pugyy/dw-harness/blob/v3.0.0/docs/configuration.md) · [Upgrade / 升级](https://github.com/pugyy/dw-harness/blob/v3.0.0/docs/upgrade-from-v2.md) · [Release notes / 版本说明](https://github.com/pugyy/dw-harness/releases/tag/v3.0.0)

Two orders swap amounts. The daily total still matches at ¥34.50. **Which rows are wrong?** Compare by order ID, convert cents to yuan and see both discrepancies in one offline report.

两笔订单的金额互换，门店日汇总仍然是 34.50 元。`dw-harness` 把上游的分和下游的元换算到同一单位，逐个订单核对，找出汇总校验漏掉的两处错账。

## Try it in a terminal · 两分钟跑通

Python 3.9+ · No runtime dependencies for the demo · 演示无需模型或数据库账号

```sh
python -m pip install dw-harness==3.0.0
dw demo --out orders-review
dw demo --case swap --out orders-swap
```

The clean example exits `0`. The swapped example deliberately exits `1`. Open `orders-swap/.claude/dw/check_report.html` to inspect the failed order table and the passing aggregate. Choose new or empty output directories.

正常样例返回 `0`，互换金额的反例预期返回 `1`。请使用新的或空的输出目录。打开上面的 HTML，展开 `mart.orders` 查看差异，再对照仍然通过的 `ads.daily_gmv`。

[![Two mismatches by order ID with a zero difference in totals / 总额相同的两笔错账](https://raw.githubusercontent.com/pugyy/dw-harness/v3.0.0/docs/review.png)](https://github.com/pugyy/dw-harness/blob/v3.0.0/docs/e2e-demo.md)

## Review a change · 验收一次变更

```sh
cd orders-review
dw run --plan
dw run --mode local
dw run --mode local --verify-only
```

- **Plan** · `dw.json` connects SQL, DDL, contracts and reconciliation inputs. In a Git project, use `dw run --changed --base-ref origin/main --plan` to preview affected tables and their managed downstream dependencies.
- **Check** · Review column order, partitions, contract drift, data quality and per-key differences. Read the HTML offline, share a Markdown summary or consume JSON in CI.
- **Verify** · The default strict mode requires `DW_HARNESS_EVIDENCE_KEY`. Keep it in a protected CI environment. `--verify-only` validates recorded evidence without querying a warehouse. Remote reads in `dw run` require `--allow-db`.

通过 `dw.json` 关联 SQL、DDL、契约和对账输入。在 Git 项目中可按变更预览受影响的下游表。验收同时检查字段顺序、分区、契约变更、数据质量和逐键差异，输出 HTML、Markdown 和 JSON。默认严格模式需要受保护的证据密钥。`--verify-only` 复核已有证据，不会重新访问数仓。

| `dw run` | Result | 含义 |
| --- | --- | --- |
| `0` | PASS | 所选范围通过 |
| `1` | FAIL | 已发现错误 |
| `2` | UNVERIFIED | 验证不完整或输入有误 |

## Claude Code

Run these commands in a Claude Code session to install the plugin. The plugin bundles its Python runner.

在 Claude Code 会话里执行以下命令安装插件。插件自带运行入口，需要 Python 3.9+ 和 Claude Code 2.1.295+。

```text
/plugin marketplace add pugyy/dw-harness
/plugin install dw-harness@dw-harness
/reload-plugins
```

Use `/dw-harness:dw-bootstrap` to preview setup, then `/dw-harness:dw-run` to review a project.

用 `/dw-harness:dw-bootstrap` 预览初始化，使用 `/dw-harness:dw-run` 验收变更。

[Verification / 验收手册](https://github.com/pugyy/dw-harness/blob/v3.0.0/docs/e2e-demo.md) · [Support matrix / 支持矩阵](https://github.com/pugyy/dw-harness/blob/v3.0.0/docs/support-matrix.md) · [Security / 安全说明](https://github.com/pugyy/dw-harness/blob/v3.0.0/SECURITY.md) · [MIT](https://github.com/pugyy/dw-harness/blob/v3.0.0/LICENSE)
