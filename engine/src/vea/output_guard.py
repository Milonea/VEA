from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from .paths import same_path


def aliases(left: Path, right: Path) -> bool:
    return same_path(left, right) or (left.exists() and right.exists() and left.samefile(right))


def guard_outputs(outputs: list[Path], protected: list[Path], *, overwrite: bool = False) -> None:
    for index, output in enumerate(outputs):
        if any(aliases(output, source) for source in protected):
            raise ValueError(f"입력·원본 경로 별칭은 교체할 수 없습니다: {output}")
        if any(aliases(output, other) for other in outputs[:index]):
            raise ValueError(f"출력 경로가 서로 겹칩니다: {output}")
        if output.is_symlink():
            raise ValueError(f"출력 심볼릭 링크는 교체할 수 없습니다: {output}")
        if output.exists() and not overwrite:
            raise FileExistsError(f"기존 산출물은 --overwrite를 명시해야 교체합니다: {output}")


def snapshot_roughcut(project: Path, protected: list[Path]) -> Path | None:
    # This must finish for every existing member before either member is written.
    outputs = [project / "04_ROUGHCUT" / name for name in ("edit_map.json", "cuts.csv")]
    guard_outputs(outputs, protected, overwrite=True)
    existing = [path for path in outputs if path.exists()]
    if not existing:
        return None
    directory = project / "04_ROUGHCUT" / "snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    snapshot = Path(tempfile.mkdtemp(prefix="before-regenerate-", dir=directory))
    try:
        for path in existing:
            shutil.copy2(path, snapshot / path.name)
    except BaseException:
        shutil.rmtree(snapshot)
        raise
    return snapshot
