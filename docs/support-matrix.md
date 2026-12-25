# 支持矩阵 · Support matrix

本页区分实现、可重现的离线验证和外部环境验收。版本范围是项目要求，当前支持情况还需结合实际测试记录。

| 能力 | V3 范围 | 验证边界 |
|---|---|---|
| Python | 3.9+，核心零运行依赖 | 开发套件通过 `.[test]` 安装。CI 配置覆盖 3.9、3.13、3.14 和 Linux、Windows、macOS |
| Claude Code | 最低 2.1.295。插件与模板两种形态 | CLI 清单和启动检查可独立运行。真实模型写入反馈与工具拒绝单独测试 |
| 契约与规则 | JSON、可选 YAML、物理 DDL 比对、基线差异、迁移决定 | 仅支持本项目声明的契约字段与约定。复杂类型和动态 SQL 可能需要手工复核 |
| SQL | MaxCompute、StarRocks，另有 Hive、Spark 规则 | 标准库扫描与可选 SQLGlot 解析。MaxCompute 深检使用 Hive 近似方言。实际可执行性需要引擎验证 |
| CSV / SQLite | UTF-8 CSV、关闭后的只读 SQLite 快照 | 单分区、复合业务键、十进制数值、全行断言。SQLite 使用简单表名 |
| MaxCompute | 可选 PyODPS，检查分区并按键读取 | 离线验证参数传递与驱动调用。真实权限、资源组、分区元数据和作业超时需在目标环境验证 |
| StarRocks | 可选 PyMySQL，单列等值分区 | 离线验证驱动调用。不同版本的分区名、元数据和连接策略需现场确认 |
| 本地血缘 | 仓内 SQL 和契约来源，多跳路径、循环去重 | 动态表名、外部调度任务、视图、宏和跨仓依赖可能遗漏 |
| DataWorks | 可选组织自建 HTTPS 血缘代理 | 需要匹配代理接口并实测。默认不开启 |
| MCP | 本地 stdio，6 个只读工具 | 握手、工具清单和调用可用 `dw mcp --selftest` 检查。默认不注册 |
| 运行证据 | V3，默认 72 小时，HMAC 和输入摘要 | 依赖密钥管理与可信执行环境。无法证明导出数据的原始作业身份 |

## 能力安装 · Extras

在源码根目录按需选择。插件的可选依赖应安装到 Hook 实际使用的 Python 中。

```sh
python -m pip install ".[yaml,deep]"
python -m pip install ".[odps,sr]"
python -m pip install ".[test]"
```

**English** · Python 3.9+ runs the standard library core, offline CSV and closed SQLite snapshots. Install optional extras in the interpreter used by the relevant hook or CLI. SQLGlot uses Hive as an approximation for MaxCompute. A passing offline suite covers adapter behavior with isolated inputs. Authentication, warehouse metadata, scheduling, account-backed Claude Code actions and platform CI each require independent verification.

[验收步骤 · Verification](e2e-demo.md) · [安全说明 · Security](../SECURITY.md)
