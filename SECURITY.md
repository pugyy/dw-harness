# 安全与信任边界 · Security

## 保护项目和凭据

- CLI、Hook、模板、Agent 工具和 MCP 以当前用户的权限运行。只在信任的项目和插件目录中初始化服务或运行 `dw doctor`。对陌生提交，先检查代码、配置和脚本。
- 在受信任务中注入密钥。不要把 `DW_HARNESS_EVIDENCE_KEY`、数据库凭据或 GitHub 令牌写入配置、提示词、截图、仓库或公开日志。CI 验收任务应使用经过审核的固定工具版本，密钥与外部 PR 隔离。
- 真实数据库使用最小权限的只读身份，同时在集群侧限制资源、网络和查询时间。`dw run` 默认不访问远端，`--allow-db` 才允许查询。独立 `dw reconcile` 会直接读取 spec 指向的数据源。
- DataWorks 血缘通过团队自建的 HTTPS 代理接入，仅在显式指定 `dw impact --dataworks` 时使用。地址由 `DW_HARNESS_DW_ENDPOINT` 提供，令牌和项目使用 `DW_HARNESS_DW_TOKEN`、`DW_HARNESS_DW_PROJECT`。代理需提供 `GET /lineage?project=...&table=...`，返回 `edges` 数组。应配合网络层出口限制。
- 项目报告包含表、分区、文件名、原因与金额汇总。对外分享前先确认脱敏要求。独立诊断可能包含业务键。保护临时目录、数据导出、Hook 日志、MCP 响应和本地备份。

## 守卫范围

PreToolUse 针对已注册的数据库命令与文件编辑检查。内部异常时策略 Hook 选择拒绝，配置使用 `onFailure: block`。默认 PII 检测仅提供提示，可以在 `harness.json` 把 `pii.action` 改为 `deny`。受保护对象、生产标记和策略文件都需要真实的仓库权限保护。

操作例外位于 `.claude/dw/policy_exceptions.json`，要求明确的 `id`、`approver`、`reason`、`environment`、`operations`、`objects` 与有效的 `not_after` 日期。审批信息由团队审核。`guard_log.jsonl` 记录时间、事件、输入摘要、判断与例外标识，本地文件可被具有写权限的用户改动。

守卫无法覆盖所有外部程序、动态生成的 SQL、命令包装器或未触发的工具事件。正式写入与发布权限应由数据库、调度系统、受保护分支和审批流程控制。

## 证据

严格复核校验 HMAC、输入摘要、表、环境、分区和时间。拥有密钥的主体也具备签发能力。证据可以说明本次比较绑定了哪些输入。确认导出来源、快照完整性、仓库后续变化以及审批人身份需要独立记录。密钥泄露后立即轮换并重新生成证据。

## 报告问题

发现安全问题时，通过仓库的私密安全报告入口（如已启用）或私下联系维护者。提供版本、受影响组件和脱敏后的复现步骤。不要公开上传凭据、原始数据和可识别客户的信息。

## English

Run only trusted plugins, project scripts and MCP registrations. Use a read-only warehouse role and protected CI secrets. Keep untrusted pull requests separate from signing jobs. Protect policy files and review exceptions as code. Hooks cover recognized tools and commands. Database IAM and deployment controls enforce production access.

Project reports omit raw key samples but contain business metadata and totals. Standalone comparison output can contain key samples. Treat local artifacts as sensitive. A signing key authenticates evidence to other key holders. Establish the job that produced an export separately. Rotate exposed secrets promptly and regenerate affected evidence.

Report security issues privately to the maintainer with a sanitized reproduction and affected version.
