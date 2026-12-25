<p align="center"><img src="src/icon.png" alt="dw-harness" width="92" height="92"></p>

<h1 align="center">dw-harness</h1>

<p align="center"><strong>Warehouse change review for Claude Code and CI</strong><br>
SQL checks · Data contracts · Key-level reconciliation<br>
面向 MaxCompute 和 StarRocks 的数仓变更验收</p>

<p align="center">
  <a href="https://github.com/pugyy/dw-harness/actions/workflows/tests.yml"><img alt="Build and tests" src="https://github.com/pugyy/dw-harness/actions/workflows/tests.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&amp;logoColor=white"></a>
  <a href="https://pypi.org/project/dw-harness/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/dw-harness?color=047b70&amp;logo=pypi&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-425466"></a>
</p>

<p align="center">
  <a href="#中文">中文</a> · <a href="#english">English</a> ·
  <a href="docs/e2e-demo.md">Demo</a> ·
  <a href="docs/configuration.md">Configuration</a> ·
  <a href="docs/upgrade-from-v2.md">Upgrade</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center"><strong>两边都是 34.50 元，为什么验收失败？</strong><br>
Two swapped orders. Same total. Two errors caught.</p>

<p align="center"><a href="docs/e2e-demo.md"><img src="docs/review.png" width="850" alt="Offline example showing a zero difference in totals and two mismatches by order ID"></a></p>

## 中文

dw-harness 用于 **MaxCompute → StarRocks** 数仓交付。你可以在 Claude Code 里按 OneData 八步流程开发，在本地和 CI 用同一套 Python 规则验收。核心命令 `dw run` 把 SQL、物理列顺序、表契约、数据质量和逐键对账放进一份可复核的报告。

在内置的订单案例里，上游以分记账，下游按元入仓。两笔订单的金额互换，门店汇总仍然正确。

| 订单 | 上游 · 分 | 目标 · 元 | 正确值 · 元 | 判定 |
|---|---:|---:|---:|---|
| A | 1,000 | 20.00 | 10.00 | FAIL |
| B | 2,000 | 10.00 | 20.00 | FAIL |
| C | 450 | 4.50 | 4.50 | PASS |
| **合计** | **3,450** | **34.50** | **34.50** | **2 处差异** |

### 两分钟跑通

使用 Python 3.9 或更高版本。以下两种方式任选一种，演示无需模型或数据库账号。

**从 [PyPI](https://pypi.org/project/dw-harness/) 安装 CLI**

```sh
python -m pip install --upgrade dw-harness
dw demo --out orders-review
dw demo --case swap --out orders-swap
```

**直接从源码运行**。已有 V3 源码时跳过前两行。JSON、CSV、SQLite 和报告只用 Python 标准库。

```sh
git clone https://github.com/pugyy/dw-harness.git
cd dw-harness
python plugins/dw-harness/runner/dw.py demo --out orders-review
python plugins/dw-harness/runner/dw.py demo --case swap --out orders-swap
```

正常样例返回 `0`。`--case swap` 故意互换金额，预期返回 `1`。打开 `orders-swap/.claude/dw/check_report.html`，展开 `mart.orders`。报告展示 3 个匹配键、2 处金额差异、合计差额 0，以及下游 `ads.daily_gmv` 的单独结果。演示只使用新目录或空目录。

### 直接装进 Claude Code

在 Claude Code 会话中执行以下两条命令，完成后用 `/reload-plugins` [重新加载插件](https://code.claude.com/docs/en/plugins/install)。

```text
/plugin marketplace add pugyy/dw-harness
/plugin install dw-harness@dw-harness
```

在业务项目运行 `/dw-harness:dw-bootstrap` 预览初始化，使用 `/dw-harness:dw-run` 检查变更。

### 从源码使用

| 使用方式 | 在源码根目录执行 | 适用场景 |
|---|---|---|
| Claude Code 插件 | `claude --plugin-dir ./plugins/dw-harness` | 试用插件，在会话中调用 `/dw-harness:dw-run` |
| Python CLI | `python -m pip install .` | 本地终端或 CI。可在虚拟环境里安装 |
| 自包含模板 | 安装 CLI 后执行 `dw init --target <项目路径> --dry-run` | 检查计划后去掉 `--dry-run`，保留裸命令 `/dw-run` |

插件要求 `python` 指向 Python 3.9+，Claude Code 最低版本为 2.1.295。进入业务仓库时，`--plugin-dir` 指向插件目录的绝对路径。先用 `/dw-harness:dw-bootstrap` 检查项目配置。插件和模板二选一，避免重复触发 Hook。详见[安装、升级与冲突处理](docs/upgrade-from-v2.md)。

### 从演示转到实际项目

安装 CLI 后，进入上一步的 `orders-review` 查看项目清单。每张表绑定契约、DDL、写入 SQL、对账配置和一个明确的分区。

```sh
cd orders-review
dw run --plan
dw run --table mart.orders --mode local
dw run --mode local
dw run --mode local --verify-only
```

- **改了什么**　`dw run --changed --base-ref origin/main --plan` 从 Git 变更出发，沿仓内 SQL 与契约引用查找已纳管的下游表。移除 `--plan` 后执行验收。需要本地已有可用的 Git 基线。
- **哪里错了**　检查目标表、显式投影、静态分区、类型收窄、单位变化、空键、重复键、少行、多行、金额互换和 NULL 差异。配置行数波动或时效阈值后，缺少对应基准会报告 `UNVERIFIED`。
- **能否复核**　`--verify-only` 重算本地检查，校验证据签名、时效、作用域和输入摘要。它不会启动新的数据库对账，也不会重新签发证据。
- **怎么交接**　默认写入 `.claude/dw/check_report.html`、`.md` 和 `.json`。HTML 可离线查看，Markdown 便于评审，JSON 提供退出码、规则和统计。项目报告省略原始业务键，独立的 `dw reconcile` 诊断命令会输出差异样本。

### 严格验收

`dw run` 默认严格模式。下面的临时密钥只适合在同一个终端做本地验证。

```powershell
$env:DW_HARNESS_EVIDENCE_KEY = (dw evidence keygen)
dw run
dw run --verify-only
```

在 Bash 中使用 `export DW_HARNESS_EVIDENCE_KEY="$(dw evidence keygen)"`。CI 应通过受保护的密钥存储注入固定密钥，只允许受信任的执行环境取得密钥。不要给外部 PR 暴露凭据。

| `dw run` | 退出码 | 含义 |
|---|---:|---|
| PASS | 0 | 所选范围的必需检查已通过 |
| FAIL | 1 | 已发现错误，优先于待验证项 |
| UNVERIFIED | 2 | 缺证据、输入改变、超限、配置或连接问题 |
| N/A | — | 单项不适用，保留原因 |

`--mode local` 不要求签名，待验证仍返回 `2`。本地与严格模式的证据分开保存。`dw run` 只有显式传入 `--allow-db` 才允许远程读取。文件验收验证所提供的数据，导出来自哪次作业仍需调度记录确认。更多边界见[安全说明](SECURITY.md)。

### 继续阅读

[项目配置与完整样例](docs/configuration.md) · [八步交付](docs/eight-steps-workflow.md) · [16 个技能与 4 个 Agent](docs/skill-commands.md) · [只读 MCP](docs/mcp.md) · [架构](docs/architecture.md) · [支持矩阵](docs/support-matrix.md)

回归套件包含 **205 个测试**，驱动与格式依赖缺失时会明确跳过对应项。复现命令见[验收手册](docs/e2e-demo.md)。真实云端和 Claude Code 账号验证单独记录。

---

## English

**dw-harness reviews warehouse changes from SQL to the rows they produce.** Use the eight-step OneData workflow in Claude Code or run the same deterministic checks in a terminal and CI. The main workflow targets MaxCompute → StarRocks.

The bundled example swaps the amounts on orders A and B. The shop total remains ¥34.50. Comparing each order in a common unit catches both errors while the downstream aggregate still passes.

### Try it offline

Use Python 3.9 or later. Choose one of the following paths. Neither demo needs model access or database credentials.

**Install the CLI from [PyPI](https://pypi.org/project/dw-harness/)**

```sh
python -m pip install --upgrade dw-harness
dw demo --out orders-review
dw demo --case swap --out orders-swap
```

**Run from source** with the bundled standard-library runner. Skip the first two lines if you already have a 3.0.0 checkout.

```sh
git clone https://github.com/pugyy/dw-harness.git
cd dw-harness
python plugins/dw-harness/runner/dw.py demo --out orders-review
python plugins/dw-harness/runner/dw.py demo --case swap --out orders-swap
```

The clean demo exits `0`. The `--case swap` demo intentionally fails with exit `1`. Open `orders-swap/.claude/dw/check_report.html` to see the matched keys, difference counts, totals and downstream result. Both commands require a new or empty output directory.

### Install in Claude Code

```text
/plugin marketplace add pugyy/dw-harness
/plugin install dw-harness@dw-harness
/reload-plugins
```

### Run from source

- **Claude Code** · Run `claude --plugin-dir ./plugins/dw-harness` with `python` on PATH. Use `/dw-harness:dw-bootstrap` to inspect project setup and `/dw-harness:dw-run` to review a change. Requires Claude Code 2.1.295 or later.
- **CLI and CI** · Run `python -m pip install .` from this checkout. JSON, CSV and read-only SQLite snapshots work with the standard library. Optional extras include `yaml`, `deep`, `odps` and `sr`.
- **Project template** · Preview `dw init --target <project> --dry-run`, then remove `--dry-run` to install self-contained project files. The template uses `/dw-run`. Use one integration per project to avoid duplicate hooks.

### Review a project

Each `dw.json` target declares a table, environment, partition, contract, DDL, ETL and reconciliation spec. Start with the generated example.

```sh
cd orders-review
dw run --plan
dw run --mode local
dw run --mode local --verify-only
```

For Git projects, preview `dw run --changed --base-ref origin/main --plan`. The selection includes managed downstream tables inferred from local SQL and contract sources. Remove `--plan` for a fresh check. Unknown scope stays visible.

The default strict mode requires `DW_HARNESS_EVIDENCE_KEY`. To test in one Bash session, run `export DW_HARNESS_EVIDENCE_KEY="$(dw evidence keygen)"` followed by `dw run` and `dw run --verify-only`. Use a protected persistent secret in trusted CI. Verification checks input digests, scope, signature and age without querying a warehouse or signing new evidence.

**Exit codes** · `0` passed, `1` known failure, `2` incomplete verification or input error. N/A applies to individual checks. Local mode keeps separate evidence and the same exit codes. `dw run` requires `--allow-db` for remote reads. Direct `dw reconcile` is a diagnostic command that can connect to configured sources and show key samples.

Open `.claude/dw/check_report.html` offline, review the Markdown summary, or consume the JSON in CI. Evidence binds the supplied inputs. Establishing which job generated an export requires independent run records.

[Configuration](docs/configuration.md) · [Migration](docs/upgrade-from-v2.md) · [Verification](docs/e2e-demo.md) · [Support matrix](docs/support-matrix.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

The suite contains **205 tests**. Optional dependencies, account-backed checks and live warehouse validation are documented separately.

[MIT License](LICENSE) · Built by [pugyy](https://github.com/pugyy)
