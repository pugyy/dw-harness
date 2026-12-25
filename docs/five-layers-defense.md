# 数仓变更的检查边界 · Review boundaries

本页沿用历史链接。V3 把编辑器反馈、发布前验收和外部平台职责分开。

| 环节 | dw-harness 能做什么 | 还需要什么 |
|---|---|---|
| 项目约定 | 从 `AGENTS.md`、规则与契约提供口径 | 数据负责人确认业务定义 |
| 命令前 | 识别常见数据库命令、危险 DDL 和保护对象 | 只读账户、平台授权和审批 |
| 文件编辑 | 对候选写入检查 SQL 与敏感模式，保存后反馈 lint | 复核误报、未被 Hook 覆盖的写入，以及外部工具行为 |
| 变更前后 | 按 Git 和仓内来源计算下游，比较 DDL 与契约 | 动态依赖与跨仓任务核对 |
| 数据结果 | 遍历分区，检查关键字段并逐键比较金额 | 可靠的参照数据、完整导出、实际调度记录 |
| 复核与交接 | 校验输入、作用域、时效和签名，输出 CI 结果 | 独立密钥管理、受保护分支和人工审批 |

**English** · Pre-tool hooks provide early feedback on supported commands. The CLI checks the supplied inputs and compares actual rows. Warehouse permissions, protected CI, independent source records and approval remain essential.

[安全策略](../SECURITY.md) · [架构](architecture.md)
