"""Forbid hardcoded colors in theme code. Colors live only in ``tokens.json``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

HEX_LITERAL = re.compile(r"(?<![0-9A-Za-z_&])#(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3,4})(?![0-9A-Za-z_])")
RGB_FUNCTION = re.compile(r"\brgba?\s*\(\s*\d", re.IGNORECASE)
QCOLOR_NUMERIC = re.compile(r"\bQColor(?:\.fromRgb)?\s*\(\s*\d")
QT_GLOBAL_COLOR = re.compile(r"\bQt\.(?:GlobalColor\.)?(?:white|black|red|green|blue|cyan|magenta|yellow|gray|darkGray|lightGray)\b")
PATTERNS = (
    ("hex color literal", HEX_LITERAL),
    ("rgb()/rgba() literal", RGB_FUNCTION),
    ("numeric QColor", QCOLOR_NUMERIC),
    ("Qt global color", QT_GLOBAL_COLOR),
)
DEFAULT_SUFFIXES = (".py", ".qss", ".ui", ".qml")


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    kind: str
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.text.strip()}"


def lint_text(text: str, path: Path) -> list[Violation]:
    found: list[Violation] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in PATTERNS:
            if pattern.search(line):
                found.append(Violation(path, number, kind, line))
    return found


def lint_paths(paths: Iterable[Path], suffixes: tuple[str, ...] = DEFAULT_SUFFIXES) -> list[Violation]:
    violations: list[Violation] = []
    for root in paths:
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
        for file in files:
            if file.suffix in suffixes and "__pycache__" not in file.parts:
                violations.extend(lint_text(file.read_text(encoding="utf-8"), file))
    return violations
