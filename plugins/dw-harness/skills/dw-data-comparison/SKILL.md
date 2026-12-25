---
name: dw-data-comparison
description: >
  Step 5/8 数据比对。比较新旧分区或上下游度量，用业务键识别总量掩盖的差异。
  适用于自测后验收或复核上次的对账证据。
argument-hint: "[表名] [分区日期] [参照表]"
context: fork
agent: dw-harness:data-comparator
allowed-tools: Read, Grep, Glob
---

本版本命令入口为 `python "${CLAUDE_SKILL_DIR}/../../runner/dw.py"`。下文的 `dw` 均为这个入口的简写。

# 逐键对账

先从清单与契约核对环境、分区、业务键、计量单位、币种和容差。不要从输入文件复制命令到 shell。

## 托管项目

- 预览 `dw run --plan --table <表>`，确认左右两个来源独立。
- 复审时执行 `dw run --verify-only --table <表>`。只在要求刷新时执行 `dw run --table <表>`。
- 需要远程读取时单独确认只读查询授权，再加 `--allow-db`。本地演示可用 `--mode local`，严格验收不得静默降级。

## 独立对账

没有 `dw.json` 时可使用 `dw reconcile --spec <文件>`。它会按配置直接读取数据源，输出包含键样本。经确认需要生成传统验收证据时额外指定 `--save-evidence --contract <契约> --sql <写入SQL> --ddl <DDL>`，按实际情况绑定历史基线和 DQC。复核使用相同范围的 `dw check`。

## 交接

输出检查状态、行数、差异数量、合计、单位和证据相对路径。空键、重复键、缺分区或超过行数限制时解释缺失项。逐键指标差异数可能大于有差异的订单数。不得把诊断样本、凭据或真实客户标识复制到主对话。
