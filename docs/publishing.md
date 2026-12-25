# 发布检查 · Release checklist

Updating the default branch updates the GitHub source and Marketplace manifests. The repository has a separate PyPI publishing workflow. Publishing a GitHub Release or manually dispatching `publish.yml` can upload packages to PyPI. Only perform that step for an authorized package release.

## 1. Validate the source

Use an isolated Python 3.9+ environment in a clean worktree. Match `pyproject.toml`, `src/dw_core/__init__.py`, both generated manifests and the current changelog section. Run the checks in [CONTRIBUTING](../CONTRIBUTING.md). Inspect the [support matrix](support-matrix.md) for checks requiring real credentials.

## 2. Build and install outside the checkout

```sh
python -m pip install build twine
python -m build
python -m twine check dist/*
python scripts/check_wheel_install.py dist/dw_harness-3.0.0-py3-none-any.whl
```

Use the actual wheel name on the last line. In PowerShell use `python -m twine check (Get-ChildItem dist -File).FullName` when wildcard expansion is unavailable. Inspect the archive lists. The wheel must ship one core, the dialect packs, hook configuration, standalone launcher and template resources. The source distribution includes the inputs needed to regenerate the template.

The smoke test creates a disposable environment, installs the wheel without an index, initializes a project, checks MCP, runs a signed review and verifies that swapped values fail. Real service checks follow the [verification guide](e2e-demo.md).

## 3. Review and release

Review only the intended staged files. Confirm the GitHub Actions result for the exact commit. Test the Marketplace installation in a separate Claude Code profile. Keep customer exports, runtime evidence, session state, personal settings, API tokens and locally built packages out of Git.

PyPI Trusted Publishing is configured in `.github/workflows/publish.yml` with OIDC permission scoped to the publish job. The publisher must match owner `pugyy`, repository `dw-harness` and workflow `publish.yml`. Verify the project and version at the destination after an authorized release. No credentials belong in source control.

## 中文

推送 GitHub 后先确认默认分支、Marketplace 清单、双语首页和 Actions 对应提交。发布 PyPI 是独立操作。创建并发布 GitHub Release 或手动运行 `publish.yml` 可能触发上传。正式发布前，应完成源代码检查、安装包隔离安装、插件实测和适用的真实环境验证。
