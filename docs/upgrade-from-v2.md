# 升级至 V3 · Upgrade from v2

[README](../README.md) · [配置](configuration.md) · [验收](e2e-demo.md)

## 1. 选择原有安装方式

在 V3 源码目录运行 `python -m pip install .`，然后确认 `dw --version` 显示 `3.0.0`。多个 Python 共存时，先激活预期环境。插件自带的 `runner/dw.py` 可以独立运行。

| 目前使用方式 | 推荐路径 |
|---|---|
| CLI / CI | 在独立 Python 3.9+ 环境安装，先运行 `dw doctor --mode cli` |
| 插件 | 用 `claude --plugin-dir <V3 插件绝对目录>` 加载，项目侧使用 `dw init --mode plugin --dry-run` |
| 模板 | 在项目根运行 `dw init --mode template --dry-run`，检查升级动作和冲突 |
| 从 v1 直接升级 | 先看 [v1 迁移背景](upgrade-from-v1.md)，再按模板流程预览。V3 仍识别内置的 v1 文件摘要和旧 Hook 命令 |

插件项目可改用 `python "<plugin-root>/runner/dw.py" init --dry-run`，它会选择正确的插件模式。CLI 里的 `dw init` 默认安装模板。只需要命令行时可跳过初始化。

## 2. 审阅项目文件

使用干净的版本控制工作树。审阅预演清单后去掉 `--dry-run`。默认安装不注册 MCP，也不修改已有状态栏。需要时额外选择 `--mcp` 或 `--statusline`，用 `--python` 指定 Hook 解释器。

- `.claude/dw/managed.json` 记录安装过的文件摘要。未修改的托管文件可自动更新，手改文件保留并列入冲突。`harness.json`、`state.json` 和 `policy_exceptions.json` 创建后归项目维护。
- 已有 `settings.json` 的用户 Hook 和权限会保留，已有 `CLAUDE.md` 会合并 `@AGENTS.md` 引用。改动已有设置或说明文件时可能生成带时间戳的 `.bak-*` 文件，复核后按团队策略处理。
- 冲突返回 `2`。安装过程按文件合并，部分无冲突项可能已写入。检查 Git diff，合入所需自定义规则后重跑。若在插件和模板之间切换，应复查旧的技能、Agent 与 Hook，避免同一规则触发两次。
- `harness.json` 版本 2 仍可读。切到 3 前检查自定义键、规则名和方言名。表契约保留 `dw-contract/2`，有重复键或形状不合法的旧配置需要修正。

## 3. 添加验收清单

`dw init` 不猜测业务表和基线。可用 `dw demo --out <新目录>` 查看两个完整示例，按[配置参考](configuration.md)建立自己的 `dw.json`。保留原来的 SQL、DDL、契约和真实对账导出，先从一张表接入。

```sh
dw run --plan
dw run --mode local --table mart.orders
dw run --mode local
```

主键、目标金额单位和表名须与契约匹配。配置时效与波动阈值后，提供 `as_of`、`reference_rows`。旧 spec 中的 `bindings` 仍可供独立对账使用，托管验收把绑定关系集中在清单里。

## 4. 更新门禁

在受保护环境配置 `DW_HARNESS_EVIDENCE_KEY`，重新执行 `dw run`。V2 的证据不能直接复用。生成和复核使用相同清单、模式、表范围、分区和基线。证据文件默认在 `.claude/dw/evidence/`。跨任务传递时需同时提供匹配的输入、相同的项目相对路径和真实的 Git 基线。

| 行为 | V3 |
|---|---|
| `dw run` | 0 通过，1 已知失败，2 待验证或输入错误。支持项目、单表、变更集 |
| `dw check` | 保留 V2 参数和传统报告。`--mode local` 允许待验证项以 0 退出，切勿用作合并门禁 |
| `dw reconcile` | 独立诊断。`--save-evidence` 用于传统 `dw check`，与托管验收分开 |
| `dw demo` | 在新目录或空目录创建可运行项目。原有反例套件使用 `python scripts/run_demo.py` |

## English

Install from the V3 checkout and keep the current integration mode. For plugins, preview `dw init --mode plugin --dry-run`. For a project template, preview `dw init --mode template --dry-run`. Inspect the actions before applying them. Existing project policy, local edits, unrelated hooks and custom status lines are preserved. Exit 2 means conflicts may need attention. Changes to other files may already have been applied.

Add a version 1 `dw.json` manifest using your actual sources. Move managed bindings from the comparison spec into that manifest, run `dw run --plan`, then try `dw run --mode local`. Recreate evidence in trusted CI. V3 keeps local and strict evidence separate and returns 2 for incomplete results in both modes. The older `dw check --mode local` remains advisory. Keep v2 contract data, review stricter validation and handle unknown configuration fields before switching the policy version to 3.
