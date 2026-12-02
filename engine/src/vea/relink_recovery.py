"""File recovery boundary for relink and its subsequent handoff writes."""
from __future__ import annotations

import shutil
import json
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .checkpoint import atomic_write_bytes
from .output_guard import aliases

_active: ContextVar[Path | None] = ContextVar("relink_recovery", default=None)


def _targets(root: Path) -> set[Path]:
    paths = {root / name for name in (
        "project.json", "manifest.json", "checkpoint.json", "project_versions.json", "validation.md",
    )}
    paths.update(root.glob("checkpoint.corrupt*.json"))
    for folder in ("02_INSTRUCTIONS", "03_ANALYSIS", "04_ROUGHCUT", "10_REPORTS"):
        paths.update(path for path in (root / folder).rglob("*") if path.is_file() or path.is_symlink())
    return paths


@contextmanager
def relink_recovery(project: Path, protected: list[Path]):
    root = project.resolve()
    if _active.get() == root:
        yield
        return
    metadata = json.loads((root / "project.json").read_text(encoding="utf-8"))
    protected = [*protected, Path(metadata["source_file"])]
    # Inventory source copies without reading or backing up original media.
    original_files = {p for p in root.rglob("*") if p.is_file() or p.is_symlink()}
    original_dirs = {p for p in root.rglob("*") if p.is_dir()}
    targets = _targets(root)
    for path in targets:
        if path.is_symlink() or any((root / parent).is_symlink() for parent in path.relative_to(root).parents):
            raise ValueError(f"relink 복구 대상 심볼릭 링크를 거부했습니다: {path}")
        if path.exists() and any(aliases(path, source) for source in protected):
            raise ValueError(f"relink 복구 대상이 원본 경로 별칭입니다: {path}")
    for folder in ("01_SOURCE", "02_INSTRUCTIONS", "03_ANALYSIS", "04_ROUGHCUT", "10_REPORTS"):
        if (root / folder).is_symlink():
            raise ValueError(f"relink 출력 폴더 심볼릭 링크를 거부했습니다: {folder}")
    if any(p.is_symlink() for p in (root / "01_SOURCE").glob("*")):
        raise ValueError("relink 원본 복사 폴더의 심볼릭 링크를 거부했습니다.")
    if any((root / "01_SOURCE" / f".{source.name}.copying").exists() for source in protected):
        raise ValueError("relink 원본 복사 임시 파일이 이미 존재합니다. 먼저 복구 상태를 확인하세요.")
    backup_root = root / "relink_backups"
    if backup_root.is_symlink():
        raise ValueError("relink_backups 심볼릭 링크를 거부했습니다.")
    backup_root.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="before-relink-", dir=backup_root))
    existing = {p for p in targets if p.is_file()}
    # All copies finish before the first mutation. A failed backup is retained.
    try:
        for path in existing:
            destination = backup / path.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    except BaseException as exc:
        raise RuntimeError(f"RELINK_BACKUP_FAILED: 프로젝트 변경 전 중단; 불완전 백업: {backup}; {exc}") from exc
    token = _active.set(root)
    try:
        yield backup
    except BaseException as failure:
        errors = []
        for path in existing:
            try:
                atomic_write_bytes(path, (backup / path.relative_to(root)).read_bytes())
            except BaseException as exc:
                errors.append(f"{path.relative_to(root)}: {exc}")
        # Only files absent at entry in relink-owned output areas are removed.
        candidates = _targets(root) | {
            p for p in (root / "01_SOURCE").glob("*") if p.is_file() or p.is_symlink()
        }
        for path in candidates - original_files:
            try:
                path.unlink(missing_ok=True)
            except BaseException as exc:
                errors.append(f"{path.relative_to(root)}: {exc}")
        for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_relative_to(backup_root) or path in original_dirs or not path.is_dir():
                continue
            try:
                path.rmdir()
            except OSError:
                pass
        status = "RELINK_ROLLBACK_FAILED" if errors else "RELINK_ROLLED_BACK"
        raise RuntimeError(f"{status}: {failure}; 백업: {backup}; 복구 오류: {errors}") from failure
    finally:
        _active.reset(token)
