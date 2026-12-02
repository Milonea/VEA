from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .paths import same_path, same_recorded_path


def aliases(left: Path, right: Path) -> bool:
    return same_path(left, right) or same_recorded_path(str(left.resolve()), str(right.resolve())) or (left.exists() and right.exists() and left.samefile(right))


def guard_outputs(outputs: list[Path], protected: list[Path], *, overwrite: bool = False) -> None:
    for index, output in enumerate(outputs):
        if any(aliases(output, source) for source in protected):
            raise ValueError(f"입력·원본 경로 별칭은 교체할 수 없습니다: {output}")
        if any(aliases(output, other) for other in outputs[:index]):
            raise ValueError(f"출력 경로가 서로 겹칩니다: {output}")
        if output.is_symlink():
            raise ValueError(f"출력 심볼릭 링크는 교체할 수 없습니다: {output}")
        if output.exists() and (not output.is_file() or not os.access(output, os.W_OK)):
            raise ValueError(f"출력 대상은 쓰기 가능한 일반 파일이어야 합니다: {output}")
        parent = output.parent
        while not parent.exists():
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError(f"출력 부모 경로는 쓰기 가능한 디렉터리여야 합니다: {output}")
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


def guard_output_suffix(output: Path, suffix: str) -> None:
    if output.suffix.casefold() != suffix:
        raise ValueError(f"출력 확장자는 {suffix}이어야 합니다: {output}")


def transcript_sources(data: object, base: Path) -> list[Path]:
    result = []
    if isinstance(data, dict):
        for key, value in data.items():
            if key in {"path", "source_file", "audio_file", "source_path", "audio_path", "source"} and isinstance(value, str):
                path = Path(value).expanduser()
                result.append(path if path.is_absolute() else base / path)
            elif isinstance(value, (dict, list)):
                result.extend(transcript_sources(value, base))
    elif isinstance(data, list):
        for value in data:
            result.extend(transcript_sources(value, base))
    return result
