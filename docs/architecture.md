# 架构 · Architecture

dw-harness 以表、环境、分区作为一次验收的范围。项目负责提供输入和业务定义，Python 核心计算结果，Claude Code 解释问题并协助修改。所有接口均可脱离模型单独测试。

```mermaid
flowchart LR
  M["dw.json + Git"] --> P["Review plan"]
  S["SQL + DDL + contracts"] --> P
  P --> V["dw run"]
  D["CSV · SQLite · warehouse"] --> C["Compare by key + scan quality"]
  C --> E["Scoped evidence"]
  E --> V
  S --> V
  V --> R["HTML · Markdown · JSON"]
  V --> X["Exit 0 / 1 / 2"]
```

## 运行路径

1. [project.py](../src/dw_core/project.py) 解析项目范围。按变更筛选时将文件映射到表，沿 SQL 和契约来源查找下游路径。输入缺失时保留对应表和诊断。`--plan` 到此为止。
2. [run.py](../src/dw_core/run.py) 逐表执行。对账前后检查输入快照。[etl.py](../src/dw_core/etl.py) 针对物理列、显式投影和分区做保守判断。[contracts.py](../src/dw_core/contracts.py) 负责契约、基线差异与迁移决定。
3. [reconcile.py](../src/dw_core/reconcile.py) 以 Decimal 做数值运算。两侧流式读取，复合键使用有序 JSON 数组表示，临时 SQLite 索引完成查重、缺键检测和连接。只将诊断样本保留在内存。达到样本上限仍继续计数。
4. [quality.py](../src/dw_core/quality.py) 的同一个扫描器处理 CSV 和数据库结果。CSV 单独读取以提供源文件行号，数据库目标复用对账查询，同时投影契约所需列。
5. [verification.py](../src/dw_core/verification.py) 在稳定输入上记录对账结果。[evidence.py](../src/dw_core/evidence.py) 保存作用域、版本、时间、输入摘要、生产者与签名。[check.py](../src/dw_core/check.py) 按当前输入重新验证。对账通过只覆盖该项，DDL 或其他规则仍可阻断验收。
6. [report.py](../src/dw_core/report.py) 用同一份结构化结果写出三种视图。项目级写锁防止并发发布，每个文件通过同目录临时文件替换，JSON 最后写入。进程中断时应以命令退出结果和 JSON 时间为准，三份文件不保证跨文件事务。

## 证据与判定

`dw-evidence/3` 的文件名区分表、环境、分区和运行模式。调用方提供的 SQL、DDL、契约、基线、规则、清单、对账 spec 与文件输入进入校验范围。策略摘要含配置、方言环境、工具版本和例外文件。Git 提交号提供溯源线索，内容与策略摘要决定是否可复用。

`--verify-only` 重新检查本地契约和 SQL，对 CSV 重新执行质量检查。数据库结果来自上次证据中的摘要。没有可用证据、证据已过期或文件发生变化时需要重新取证。严格模式需要受保护的 HMAC 密钥。密钥持有人具备签发能力，签名不代表独立的人工审批。

已知失败优先于缺证据。`dw run` 对单表与多表使用相同的 `0 / 1 / 2` 退出约定。外部 DQC 配置和历史基线未声明时可为 N/A。

## 交付形态

| 来源 | 使用方 |
|---|---|
| `src/dw_core` | CLI、6 个 Hook 绑定、MCP、CI、离线示例 |
| `src/dw_core/data/hooks.json` | 模板、插件、安装器与诊断共用的事件定义 |
| `src/skills`、`src/agents`、`src/output-styles` | 构建时按插件和模板分别生成路径及命令 |
| `src/scaffold` | 安装时与项目规则和状态合并 |
| `mcp/server.py` | 可选的本地只读服务 |
| `scripts/build.py` | 生成 `plugins/dw-harness`、`template`、`.claude-plugin/marketplace.json`。`--check` 比对文件清单和内容 |
| `setup.py` | 从同一套源码生成 wheel 内置模板。模板安装时复制已安装的核心包 |

## English

The manifest scopes each review by table, environment and partition. Git selection adds managed downstream targets. SQL and contracts are checked independently of data reconciliation. Temporary SQLite indexes bound the in-memory footprint while Decimal preserves unit-aware comparisons. Database quality checks consume the target query in one pass.

Signed evidence covers the reconciliation and its local inputs. A separate verification rechecks that evidence, reruns local assertions and avoids remote queries. A known failure outranks incomplete verification. Each output is atomically replaced, with JSON written last. Treat the command result as authoritative for automation.
