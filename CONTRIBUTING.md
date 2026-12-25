# Contributing · 参与开发

Start with a small, reproducible warehouse case. Include the expected status, the affected table and the smallest useful SQL or synthetic input. Keep credentials, real orders and internal hostnames out of fixtures and logs.

## Local checks

Use Python 3.9+ in an isolated environment. From the repository root, run the following commands.

```sh
python -m pip install -e ".[test,deep,sr,odps]"
python -m pip install ruff
python scripts/build.py
python scripts/build.py --check
ruff check src scripts mcp tests setup.py
ruff format --check src scripts mcp tests setup.py
python -m unittest discover -s tests -t .
python scripts/run_demo.py
```

If you work on the standard library core only, use `.[test]` and review explicit skips. Verify a packaged installation before changing release or installation logic. See [publishing](docs/publishing.md) and [plugin verification](docs/e2e-demo.md).

## What belongs in a change

- Edit `src/dw_core`, `src/hooks`, `src/skills`, `src/agents`, `src/scaffold`, `src/runner`, `src/output-styles` or `mcp/server.py`. Regenerate `plugins/`, `template/` and `.claude-plugin/marketplace.json` with `scripts/build.py`.
- Keep the Python core dependency-free. Import optional drivers only for the requested capability. Report unsupported or incomplete data explicitly.
- Cover both a positive example and a failure that an aggregate or a superficial validation would miss. Test invalid input, missing data, stale evidence and existing user configuration when relevant.
- Include docs and CLI behavior changes in both README languages. Update the current test count in README and CHANGELOG with the suite. Preserve historical release notes.
- Before committing, inspect the full staged diff and exclude secrets, session state, logs, generated reports, database exports, caches, build output and personal configuration.

## 中文

先用最小的合成数据重现问题，给出期望状态和退出码。修改单一源码后统一构建三种分发形态。对新规则至少提供正常样例和反例，特别关注总量一致但明细错误、输入变化、超限、缺权限和已有项目升级。合并前完成上述本地校验，核对版本、双语说明和暂存文件清单。安全问题请按 [SECURITY.md](SECURITY.md) 私下反馈。
