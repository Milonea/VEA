"""File recovery boundary for relink and its subsequent handoff writes."""
from __future__ import annotations

import shutil
import json
import tempfile
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .checkpoint import atomic_write_bytes
from .output_guard import aliases
from .write_tracking import write_observer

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
    backup = None
    existing = {p for p in targets if p.is_file()}
    try:
        backup_root.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="before-relink-", dir=backup_root))
        for path in existing:
            destination = backup / path.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    except BaseException as exc:
        message = f"RELINK_BACKUP_FAILED: 프로젝트 변경 전 중단; 불완전 백업: {backup or backup_root}; {exc}"
        if isinstance(exc, KeyboardInterrupt):
            print(message, file=sys.stderr)
            raise
        raise RuntimeError(message) from exc

    prepared: dict[Path, bool] = {}
    touched: dict[Path, bool] = {}

    def record(path: Path, event: str) -> None:
        path = path.absolute()
        if event != "prepare":
            # A freshly allocated temporary is already an actual mutation.
            touched[path] = prepared.get(path, False)
            return
        if path in prepared:
            return
        relative = path.relative_to(root)
        if path.is_symlink() or any(aliases(path, source) for source in protected):
            raise ValueError(f"relink 쓰기 대상이 원본 별칭 또는 심볼릭 링크입니다: {path}")
        existed = path.is_file()
        if existed and path not in existing:
            destination = backup / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
        prepared[path] = existed

    token = _active.set(root)
    observer_token = write_observer.set(record)
    try:
        yield backup
    except BaseException as failure:
        # Disable recording during rollback itself.
        write_observer.reset(observer_token)
        observer_token = None
        errors = []
        for path, existed in reversed(list(touched.items())):
            try:
                if existed:
                    atomic_write_bytes(path, (backup / path.relative_to(root)).read_bytes())
                    shutil.copystat(backup / path.relative_to(root), path)
                else:
                    path.unlink(missing_ok=True)
            except BaseException as exc:
                errors.append(f"{path.relative_to(root)}: {exc}")
        status = "RELINK_ROLLBACK_FAILED" if errors else "RELINK_ROLLED_BACK"
        message = f"{status}: {failure}; 백업: {backup}; 복구 오류: {errors}"
        if isinstance(failure, KeyboardInterrupt) and not errors:
            print(message, file=sys.stderr)
            raise
        raise RuntimeError(message) from failure
    finally:
        if observer_token is not None:
            write_observer.reset(observer_token)
        _active.reset(token)
