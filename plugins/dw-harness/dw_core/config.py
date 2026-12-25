"""Project configuration (harness.json) and dialect resolution.

Resolution order for dialects (documented contract, see docs/configuration.md):
    1. explicit argument (--dialect / API parameter)
    2. project path mapping  (dialect.by_path)
    3. legacy env variable   (DW_HARNESS_DIALECT)
    4. configured default    (dialect.default, fallback "odps")
"""

from __future__ import annotations

import copy
import fnmatch
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .files import project_path, read_json

SUPPORTED_DIALECTS = ("odps", "hive", "spark", "starrocks")
DIALECT_ENV = "DW_HARNESS_DIALECT"

DEFAULT_CONFIG: Dict[str, Any] = {
    "version": 3,
    "dialect": {
        "default": "odps",
        "by_path": {
            "**/sr/**": "starrocks",
            "**/*_sr_*.sql": "starrocks",
            "**/spark/**": "spark",
            "**/*_spark*.sql": "spark",
            "**/hive/**": "hive",
            "**/*_hive*.sql": "hive",
        },
    },
    "rules": {},
    "money_fields": "amount|amt|price|fee|cost|money|pay|revenue|gmv|refund|tax|balance|net_amount",
    "partition_column": "partition_dt",
    "protected_objects": [],
    "pii": {
        "enabled": True,
        "scan_globs": ["**/*.sql", "**/*.csv", "**/data/**"],
        "patterns": ["cn_phone", "cn_id_card", "bank_card"],
        "action": "warn",
    },
    "guard": {
        "destructive": "deny",
        "overwrite_without_partition": "ask",
        "future_partition": "ask",
        "unknown_write": "ask",
    },
    "reconcile": {"sample_rows": 20, "max_rows": 1000000, "query_timeout_seconds": 60},
    "evidence": {"freshness_hours": 72},
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def normalize_dialect(value: Optional[str]) -> str:
    value = (value or "").strip().lower()
    if value == "maxcompute":
        return "odps"
    if value == "sr":
        return "starrocks"
    return value if value in SUPPORTED_DIALECTS else ""


def find_project_root(start: Optional[Path] = None) -> Path:
    """Walk up looking for the harness config marker (.claude/dw or .git)."""
    cur = Path(start or os.getcwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / ".claude" / "dw").is_dir() or (candidate / "dw.json").is_file():
            return candidate
        if (candidate / ".git").exists():
            return candidate
    return cur


class HarnessConfig:
    def __init__(
        self, data: Dict[str, Any], root: Path, path: Optional[Path], dialect_dir: Optional[Path] = None
    ):
        self.data = data
        self.root = root
        self.path = path
        # dialect packs ship INSIDE the dw_core package (wheel-safe); an
        # explicit dialect_dir wins (tests / custom packs)
        self.dialect_dir = dialect_dir or _bundled_dialect_dir()
        self._dialect_packs: Dict[str, Dict[str, Any]] = {}

    # -- loading ---------------------------------------------------------
    @classmethod
    def load(cls, root: Optional[Path] = None, start: Optional[Path] = None) -> "HarnessConfig":
        project = Path(root) if root else find_project_root(start)
        cfg_path = project_path(project, ".claude/dw/harness.json")
        data: Dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        if cfg_path.is_file():
            try:
                user = read_json(cfg_path)
            except (OSError, ValueError) as exc:
                raise ConfigError(f"harness.json is not valid JSON: {exc}") from exc
            if not isinstance(user, dict):
                raise ConfigError("harness.json must be an object")
            data = _deep_merge(data, user)
            _validate(data)
        return cls(data, project, cfg_path if cfg_path.is_file() else None)

    @property
    def exists(self) -> bool:
        return self.path is not None

    # -- dialect packs ----------------------------------------------------
    def dialect_pack(self, dialect: str) -> Dict[str, Any]:
        if dialect not in SUPPORTED_DIALECTS:
            raise ConfigError(f"unsupported dialect: {dialect}")
        if dialect in self._dialect_packs:
            return self._dialect_packs[dialect]
        pack: Dict[str, Any] = {}
        path = self.dialect_dir / f"{dialect}.json"
        if path.is_file():
            try:
                pack = read_json(path)
            except (ValueError, OSError):
                pack = {}
        self._dialect_packs[dialect] = pack
        return pack

    # -- dialect ---------------------------------------------------------
    def resolve_dialect(
        self,
        file_path: Optional[str] = None,
        explicit: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> str:
        dialect = normalize_dialect(explicit)
        if dialect:
            return dialect
        if explicit:
            raise ConfigError(f"unsupported SQL dialect: {explicit}")
        posix = Path(file_path).as_posix().replace(chr(92), "/") if file_path else ""
        if self.root and file_path and Path(file_path).is_absolute():
            try:
                posix = Path(file_path).relative_to(self.root).as_posix()
            except ValueError:
                pass
        for pattern, value in (self.data.get("dialect", {}).get("by_path") or {}).items():
            if posix and matches_path(posix, pattern):
                dialect = normalize_dialect(value)
                if dialect:
                    return dialect
        env_map = env if env is not None else dict(os.environ)
        dialect = normalize_dialect(env_map.get(DIALECT_ENV, ""))
        if dialect:
            return dialect
        return normalize_dialect(self.data.get("dialect", {}).get("default")) or "odps"

    # -- rules -----------------------------------------------------------
    def rule_level(self, rule_id: str, default_level: str, dialect: Optional[str] = None) -> str:
        overrides = dict(self.dialect_pack(dialect).get("rule_levels") or {}) if dialect else {}
        overrides.update(self.data.get("rules") or {})
        if dialect:
            overrides.update((self.data.get("dialect_rules") or {}).get(dialect) or {})
        level = str(overrides.get(rule_id, default_level)).lower()
        return level if level in ("error", "warn", "off") else default_level

    # -- helpers ---------------------------------------------------------
    @property
    def money_fields_pattern(self) -> str:
        return str(self.data.get("money_fields") or DEFAULT_CONFIG["money_fields"])

    @property
    def partition_column(self) -> str:
        return str(self.data.get("partition_column") or "partition_dt")

    @property
    def protected_objects(self) -> List[str]:
        return [str(o) for o in (self.data.get("protected_objects") or [])]

    def dw_dir(self) -> Path:
        return self.root / ".claude" / "dw"

    def is_prod(self, env: Optional[Dict[str, str]] = None) -> bool:
        env_map = env if env is not None else dict(os.environ)
        markers = ["DW_HARNESS_PROD"]
        for marker in markers:
            if env_map.get(marker, "") not in ("", "0", "false", "False"):
                return True
        return False


class ConfigError(Exception):
    pass


def matches_path(path: str, pattern: str) -> bool:
    path, pattern = path.replace("\\", "/").lower(), pattern.lower()
    return fnmatch.fnmatchcase(path, pattern) or (
        pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])
    )


def _validate(data):
    if type(data["version"]) is not int or data["version"] not in (2, 3):
        raise ConfigError("expected harness.json version 2 or 3")
    for key in ("dialect", "rules", "dialect_rules", "guard", "pii", "evidence", "reconcile"):
        if not isinstance(data.get(key, {}), dict):
            raise ConfigError(f"{key} must be an object")
    # v2 allowed project-specific extension fields. Keep reading that format.
    if data["version"] == 3:
        from .guard import PII_PATTERNS
        from .rules import RULE_REGISTRY

        unknown = set(data) - set(DEFAULT_CONFIG) - {"dialect_rules", "$schema"}
        if unknown:
            raise ConfigError(f"unknown harness.json fields: {sorted(unknown)}")
        for section in ("dialect", "guard", "pii", "reconcile", "evidence"):
            extra = set(data[section]) - set(DEFAULT_CONFIG[section])
            if extra:
                raise ConfigError(f"unknown fields in {section}: {sorted(extra)}")
        if set(data.get("dialect_rules", {})) - set(SUPPORTED_DIALECTS):
            raise ConfigError("unknown dialect in dialect_rules")
        for group in (data["rules"], *data.get("dialect_rules", {}).values()):
            if isinstance(group, dict) and set(group) - set(RULE_REGISTRY):
                raise ConfigError(f"unknown SQL rules: {sorted(set(group) - set(RULE_REGISTRY))}")
    dialect = data["dialect"]
    if not isinstance(dialect["by_path"], dict) or not all(
        isinstance(v, str) and normalize_dialect(v)
        for v in [dialect["default"], *dialect["by_path"].values()]
    ):
        raise ConfigError("invalid dialect.default or dialect.by_path")
    for rules in (data["rules"], *data.get("dialect_rules", {}).values()):
        if not isinstance(rules, dict) or any(v not in ("off", "warn", "error") for v in rules.values()):
            raise ConfigError("rule levels must be error, warn or off")
    if any(v not in ("allow", "ask", "deny") for v in data["guard"].values()):
        raise ConfigError("guard actions must be allow, ask or deny")
    pii = data["pii"]
    if type(pii["enabled"]) is not bool or pii["action"] not in ("warn", "ask", "deny"):
        raise ConfigError("invalid pii.enabled or pii.action")
    for values in (data["protected_objects"], pii["scan_globs"], pii["patterns"]):
        if not isinstance(values, list) or not all(isinstance(i, str) and i for i in values):
            raise ConfigError("expected a list of strings for protected objects or PII settings")
    if data["version"] == 3 and set(pii["patterns"]) - set(PII_PATTERNS):
        raise ConfigError("unknown PII pattern")
    if not re.fullmatch(r"[A-Za-z_]\w*", str(data["partition_column"])) or not isinstance(
        data["partition_column"], str
    ):
        raise ConfigError("invalid partition_column")
    try:
        re.compile(r"\b(" + data["money_fields"] + r")\w*\b")
    except (re.error, TypeError) as exc:
        raise ConfigError("invalid money_fields expression") from exc
    for key in ("sample_rows", "max_rows", "query_timeout_seconds", "freshness_hours"):
        value = data["evidence" if key == "freshness_hours" else "reconcile"][key]
        if type(value) is not int or value <= 0:
            raise ConfigError(f"{key} must be a positive integer")


def _bundled_dialect_dir() -> Path:
    """dw_core/data/dialects via importlib.resources (works in editable,
    wheel and plugin/template copies alike)."""
    try:
        import importlib.resources as _res

        return Path(str(_res.files("dw_core") / "data" / "dialects"))
    except Exception:  # pragma: no cover - very old importlib
        return Path(__file__).resolve().parent / "data" / "dialects"
