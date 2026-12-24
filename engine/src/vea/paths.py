from __future__ import annotations

import os
import unicodedata
from pathlib import Path


def normalize_path(path: str | Path) -> str:
    """Resolve a path for I/O without rewriting Unicode names that can be distinct on disk."""
    return str(Path(path).expanduser().resolve())


def same_path(left: str | Path, right: str | Path) -> bool:
    left_path = normalize_path(left)
    right_path = normalize_path(right)
    left_key = os.path.normcase(left_path.replace("\\", "/"))
    right_key = os.path.normcase(right_path.replace("\\", "/"))
    if left_key == right_key:
        return True
    if unicodedata.normalize("NFC", left_key) != unicodedata.normalize("NFC", right_key):
        return False
    # Only the filesystem can tell if the two spellings refer to one file.
    try:
        return os.path.samefile(left_path, right_path)
    except OSError:
        return False


def same_recorded_path(left: str, right: str) -> bool:
    """Compare stored paths independent of slash and Unicode normalization."""
    left_key = unicodedata.normalize("NFC", left.replace("\\", "/")).casefold()
    right_key = unicodedata.normalize("NFC", right.replace("\\", "/")).casefold()
    return left_key == right_key
