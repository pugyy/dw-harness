"""Shared project boundaries, deterministic discovery and atomic local outputs."""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

IGNORED = {
    ".git",
    ".claude",
    ".venv",
    "venv",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    ".idea",
    ".vscode",
}


def project_path(root: Path, name) -> Path:
    root = root.resolve()
    target = (root / name).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"path lies outside the project: {name}")
    return target


def project_files(root: Path, suffixes, *, skip=()):
    """Prune at directory boundaries, including links and Windows junctions."""
    root = root.resolve()
    for here, dirs, files in os.walk(root):
        base = Path(here)
        dirs[:] = sorted(
            d for d in dirs if d not in IGNORED and d not in skip and (base / d).resolve() == base / d
        )
        for filename in sorted(files):
            item = base / filename
            if item.suffix.lower() in suffixes and item.resolve() == item and item.is_file():
                yield item


def _object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"duplicate JSON key: {key!r}")
        data[key] = value
    return data


def _invalid_number(token):
    raise ValueError(f"invalid JSON number: {token}")


def _finite_number(token):
    number = float(token)
    if not math.isfinite(number):
        return _invalid_number(token)
    return number


def parse_json(text: str):
    try:
        return json.loads(
            text, object_pairs_hook=_object, parse_constant=_invalid_number, parse_float=_finite_number
        )
    except RecursionError as exc:
        raise ValueError("excessive JSON nesting") from exc


def read_json(path: Path):
    return parse_json(path.read_text(encoding="utf-8-sig"))


def write_text(path: Path, text: str):
    """A reader sees the old file or the entire new one, even on interruption."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".dw-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text.encode("utf-8"))
            f.close()
            if path.is_file():
                tmp.chmod(path.stat().st_mode & 0o777)
            os.replace(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)
    return path


def write_json(path: Path, value):
    return write_text(path, json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def project_lock(root: Path):
    """Serialise publishers across processes. OS locks release on crashes."""
    from contextlib import contextmanager

    @contextmanager
    def acquire():
        path = project_path(root, ".claude/dw/.publish.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as stream:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ValueError(
                    "another dw publisher is running or workspace locking is unavailable"
                ) from exc
            yield

    return acquire()
