# 如何选择验收命令 · Choosing a check

| 你要回答的问题 | 使用命令 | 不能据此推断 |
|---|---|---|
| 这份 SQL 是否违反项目规范 | `dw lint <sql> --json` | 引擎一定能执行，或业务口径正确 |
| 字段是否收窄或改变口径 | `dw contract diff <file> --baseline <old>` | 变更已经审批 |
| 分区导出是否满足表契约 | `dw dqc run --contract <file> --csv <csv> --partition <day>` | 上游和目标逐键一致 |
| 两侧金额是否落到了对应业务键 | `dw reconcile --spec <file>` | 导出一定来自预期作业 |
| 还需要检查哪些下游表 | `dw run --changed --base-ref <ref> --plan` | 所有跨仓或动态依赖都已发现 |
| 本次项目验收是否可以放行 | `dw run` | 生产调度和时效一定满足要求 |
| 已记录结果是否仍与当前输入相符 | `dw run --verify-only` | 远程数据库自取证后没有变化 |

**English** · Choose a command by the question it can answer. Use a fresh `dw run` for a release decision. Use `--verify-only` to inspect recorded evidence against the current inputs. Review dynamic lineage, source provenance and scheduling separately.

[配置与使用示例](configuration.md) · [证据与安全](../SECURITY.md)
