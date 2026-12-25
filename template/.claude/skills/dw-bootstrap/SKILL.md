---
name: dw-bootstrap
description: 安装或升级当前仓库的数仓规范，预览保留项与冲突。仅在明确要求初始化或升级时使用。
disable-model-invocation: true
allowed-tools: Read, Glob
---

# 项目初始化

插件模式在项目根目录运行以下入口，内置脚本会选择 plugin 模式。

```bash
python "${CLAUDE_SKILL_DIR}/../../runner/dw.py" init --target . --dry-run
```

1. 如果是复制模板升级，使用安装好的新版本 CLI 运行 `dw init --mode template --target . --dry-run`。
2. 展示预览里的冲突，保留团队改过的文件。用户要求写入时用相同参数去掉 `--dry-run`。
   `--mcp` 和 `--statusline` 按需开启。已有插件提供 hooks，无需再安装一套模板 hooks。
3. 用相同入口执行 `doctor`，说明哪些检查尚未执行。已有 `dw.json` 时执行 `run --plan`。
4. 初始化不会导入示例订单到用户项目。若想体验，用 `demo --out <空目录>` 创建隔离样例。
