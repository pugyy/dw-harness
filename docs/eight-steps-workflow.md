# 从需求到验收 · Eight-step workflow

这条流程以订单明细进入 MaxCompute、供 StarRocks 查询为例。一次迭代可以从已有交付物继续，`dw next` 负责寻找第一个缺失项。文件存在只代表有人产出过材料。

| 步骤 | 要解决的问题 | 进入下一步的依据 |
|---|---|---|
| 需求分析 | 退款、撤单、跨天支付如何归属 | 明确需求方、数据粒度、统计日、时间范围和未知项 |
| 技术设计 | 业务键是否唯一，币种与计量单位是否明确 | OneData 分层、命名、字段口径与表契约共同评审 |
| ETL | 插入顺序、金额换算和分区过滤是否正确 | 实际 DDL、渲染后的写入 SQL、`dw lint` 结果 |
| 自测 | 空键、重复、缺行、异常值、延迟是否可见 | 执行 `dw dqc run` 并对照 23 项清单。给没有数据支撑的项标记 UNVERIFIED |
| 比对 | 新旧总额一样时明细还对吗 | 用独立参照按键比较，保留完整差异计数与输入绑定 |
| StarRocks | 主键、分区、分桶和目标查询是否相容 | 评审目标 DDL、导入映射和回滚方案。实际导入由受权平台完成 |
| 性能 | 扫描、倾斜或连接放大如何量化 | 比较同条件下的执行计划与实际运行指标。静态判断应标明假设 |
| SLA / DQC | 哪些规则能落库监控，谁处理报警 | 核对配置、阈值和责任人，确认调度平台已接入 |

### 评审时刻

1. 提交前运行 `dw run --changed --base-ref origin/main --plan`，确认影响范围。
2. 在受信环境使用同一基线移除 `--plan` 重新验收。
3. 把 JSON 和判断摘要交给评审者。需要核验旧结果时使用相同参数加 `--verify-only`。
4. 会话重启后读取上次结论和阻塞项，变更输入后重新取证。

## English

The workflow ties business definitions to a real table contract. Validate the physical schema and write order, scan the target, compare independent sources by business key, then review the serving model, performance and operational quality rules. Verify scheduler and SLA behavior on the actual platform. Start with [skill names](skill-commands.md) or the [orders example](e2e-demo.md).
