"""dw-harness core: shared by CLI, Claude Code hooks, CI and MCP.

Standard-library only at this layer. Optional capabilities (YAML contracts,
deep SQL parsing, database clients) degrade gracefully and are reported as
"unavailable" instead of raising.
"""

__version__ = "3.0.0"

EVIDENCE_SCHEMA = "dw-evidence/3"
CONTRACT_SCHEMA = "dw-contract/2"
