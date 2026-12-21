"""Shared diagnostics, exit codes and path helpers for architecture gates."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List


EXIT_OK = 0
EXIT_VIOLATION = 2
EXIT_UNCHECKABLE = 3
EXIT_GOVERNANCE = 4


@dataclass
class Diagnostic:
    code: str
    severity: str  # violation | unable | governance | debt | info
    rule: str
    message: str
    ticket: str = ""
    symbol: str = ""
    path: List[str] = field(default_factory=list)
    file: str = ""
    line: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "rule": self.rule,
            "message": self.message,
            "ticket": self.ticket,
            "symbol": self.symbol,
            "path": self.path,
            "file": self.file,
            "line": self.line,
        }


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def module_from_file(path: Path, root: Path) -> str:
    relpath = path.resolve().relative_to(root.resolve())
    parts = list(relpath.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def normalize_type(text: str) -> str:
    text = re.sub(r"\s+", " ", text.strip())
    text = re.sub(r"\s*([<>,\[\]|])\s*", r"\1", text)
    return text


def is_valid_iso_date(value: str) -> bool:
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""))
