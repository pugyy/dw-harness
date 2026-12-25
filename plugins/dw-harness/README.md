# dw-harness

Review warehouse changes in Claude Code with /dw-harness:dw-run.
The plugin bundles its own Python CLI and requires python 3.9+ on PATH.
No pip installation is needed for JSON contracts or CSV comparisons.

Load this checkout with claude --plugin-dir ./plugins/dw-harness.
Or use /plugin marketplace add pugyy/dw-harness followed by
/plugin install dw-harness@dw-harness in Claude Code.
Start with /dw-harness:dw-bootstrap for project rules. In a terminal, try
python "<plugin-root>/runner/dw.py" demo --out orders-review
and open orders-review/.claude/dw/check_report.html.

Use dw run --plan before a full review. Database connections require explicit
opt-in. A strict run needs DW_HARNESS_EVIDENCE_KEY. Local mode is for preview.
Install the optional MCP server via init --mcp. Claude Code >= 2.1.295.
