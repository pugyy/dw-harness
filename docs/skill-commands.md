# 技能与 Agent · Skill reference

插件使用 `/dw-harness:dw-run` 这样的全名，项目模板使用 `/dw-run`。下表只写技能名。每个技能提供相关上下文、命令选择和交付要求，判定来自实际检查结果。

## 常用入口

| 技能 | 用途 | 对应动作 |
|---|---|---|
| `dw-bootstrap` | 初始化或升级 | 先预览 `dw init --dry-run`，明确需要后写入 |
| `dw-run` | 选择范围、整体验收或复核 | `dw run --plan`、`dw run`、`dw run --verify-only` |
| `dw-contract` | 校验或对比表契约 | `dw contract validate`、`dw contract diff` |
| `dw-check` | 单表或传统验收 | 有清单时复核 V3，未接入时使用 `dw check` |
| `dw-next` | 从交付物恢复进度 | `dw next`。历史结果仅供参考 |
| `dw-review` | 评审 SQL 和口径风险 | 列出验证结果、人工待确认项和影响范围 |
| `dw-backfill` | 分区回填预演 | `dw plan backfill`，不提交任务 |
| `dw-sql-reference` | 方言与规范参考 | 供模型参考，隐藏于手动命令列表 |

## 八步开发流程

| 步骤 | 技能 | 主要产物 |
|---|---|---|
| 1 | `dw-requirement-analysis` | 业务目标、粒度、指标口径、未决问题 |
| 2 | `dw-technical-design` | OneData 设计、契约、分区和业务键 |
| 3 | `dw-etl` | 建表与 ETL SQL，显式投影和单位 |
| 4 | `dw-self-test` | 23 项自测清单与实际检查摘要 |
| 5 | `dw-data-comparison` | 业务键及度量对账、差异计数、证据路径 |
| 6 | `dw-sr` | StarRocks 目标模型与导入方案 |
| 7 | `dw-performance-optimization` | 扫描、连接、分桶风险与验证建议 |
| 8 | `dw-dqc` | 稳定规则 ID、规则一致性、导出质量验证 |

## Agent

`data-quality-checker` 与 `data-comparator` 分别承接自测和比对的独立上下文。`sql-validator` 定位 SQL 违规，`dw-explorer` 读取结构与血缘。分享结果时优先返回规则名、数量、位置和建议，省略真实业务键与敏感数据。

## English

Use `/dw-harness:dw-run` in plugin mode or `/dw-run` in a copied template. Start with a scope preview. Recheck existing evidence for an audit or request a fresh review for new data. The workflow skills cover requirements, design, ETL, testing, comparison, StarRocks, performance and DQC. The SQL reference loads as background material. Tool output determines the result, including unknowns.
