---
name: dw-check
description: >
  复核已有证据，定位上线前缺失的验证与已知问题。有 dw.json 时检查 V3 项目，
  其他项目保留单表 dw check 四态评审。
argument-hint: "[表名] [--env dev|prod|offline] [--partition yyyyMMdd]"
allowed-tools: Read, Glob, Grep
---

本版本命令入口为 `python "${CLAUDE_SKILL_DIR}/../../runner/dw.py"`。下文的 `dw` 均为这个入口的简写。

# 验收复核

有 `dw.json` 时先执行 `dw run --plan` 确定范围，再用相同参数执行 `dw run --verify-only`。若此前按 Git 变更、单表或特定基线取证，复核沿用同一范围。复核会写出报告，保留原有证据。只要求阅读上次报告时直接读取现有 JSON 并标明历史结果。

传统单表项目需要由 `dw reconcile --save-evidence` 生成匹配的证据。以下为文件对账示例，路径和范围需要按实际输入核实。

```bash
dw check --table mart.orders --env offline --partition 20261115 \
    --sql insert_orders.sql --contract contracts/mart.orders.json \
    --ddl ddl_orders.sql --dqc dqc_orders.json \
    --reconcile-spec reconcile_orders.json
```

## 结论

- FAIL 是已知失败，优先于待验证项，退出码 1。
- UNVERIFIED 表示证据不足，说明具体缺失或过期的输入。严格模式和项目验收返回 2。
- PASS 仅覆盖本次已查范围。N/A 需要说明当前范围为何不适用。
- 传统 `dw check --mode local` 对待验证项可能返回 0，不能据此放行。
- 避免输出原始样本、凭据、敏感路径和未经审阅的日志。未经明确请求不得重新签发证据。
