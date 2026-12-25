# 本地 MCP · Local MCP

MCP 默认关闭。它为支持 stdio 的客户端提供仓库内的只读查询，适合先看范围再决定是否运行验收。

## 注册

```sh
dw init --mode plugin --mcp --dry-run
dw init --mode plugin --mcp
dw mcp --selftest
```

模板项目把 `plugin` 改成 `template`。初始化将注册写入项目的 `.mcp.json`，服务脚本位于 `.claude/dw/mcp/server.py`，同名不同配置会保留并报告冲突。移动项目后核对绝对路径。客户端仍需信任项目与服务。

## 六个工具 · Tools

| 工具 | 参数 | 返回 |
|---|---|---|
| `lint_sql` | `sql`，可选 `dialect` | 离线规则、行号和可选深度解析状态 |
| `get_contract` | 可选 `path` | 项目契约。存在多份时显式给出文件 |
| `get_table_schema` | `table` | 仓内 DDL 解析结果 |
| `get_lineage` | `table`，可选 `depth`，1 到 10 | 本地 SQL 和契约构成的血缘路径 |
| `get_review_plan` | 可选 `table` | `dw.json` 对应的目标与下游影响 |
| `get_check_report` | 可选 `path` | `.claude/dw` 或 `reports` 下已有的 JSON 报告 |

服务没有执行 SQL、联网取数、写入文件、签发证据或批准变更的工具。已有报告只反映当时的输入。需要复核时使用 `dw run --verify-only`。

请求按 UTF-8 单行 JSON-RPC 2.0 传输。初始化时协商协议版本。单条请求及工具结果正文各限制在 2 MiB，部分列表最多返回 50 条。结果同时给出 `structuredContent` 与可读文本。工具执行错误使用 `isError`，参数或协议错误返回 JSON-RPC 错误。

## English

Opt in with `dw init --mode plugin --mcp` or `dw init --mode template --mcp` after reviewing the dry run. Run `dw mcp --selftest` to test the handshake, tool discovery and a real lint call. Unrelated server registrations are left untouched. If a conflicting registration exists, inspect the executable and script path before changing it.

The six tools read project files and return structured output. They cannot issue database queries or approve a change. Use `dw run` for fresh evidence. Keep the server root restricted to a trusted checkout.
