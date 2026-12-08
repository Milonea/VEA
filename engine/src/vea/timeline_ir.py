"""Export a prepared rough cut as the shared ``TimelineIR`` v1 contract.

The engine's ``04_ROUGHCUT/edit_map.json`` is the source of truth for cut
frames. This module re-expresses it in the language-neutral contract
(``contracts/schemas/contracts-v1.schema.json#/$defs/TimelineIR``) so editor
adapters and other tools can read the rough cut without parsing FCP7 XML.
It only reads project files and writes one new JSON file; media is untouched.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cfr import cfr_sidecar_path
from .output_guard import aliases, guard_outputs
from .write_tracking import prepare_write


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))

SOURCE_ASSET_ID = "source-main"
GENERATED_BY = "vea export-timeline-ir"
VIDEO_TRACK_ID = "video-1"
FINGERPRINT_FIELDS = ("size_bytes", "mtime_ns", "hash_mode", "sha256")


class TimelineExportError(ValueError):
    pass


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TimelineExportError(f"{field}는 0 이상의 정수 프레임이어야 합니다: {value!r}")
    return value


def _portable_fingerprint(value: Any) -> dict[str, Any]:
    # Drop the absolute path so the exported contract carries no local path.
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in FINGERPRINT_FIELDS if key in value}


def build_timeline_ir(root: str | Path) -> dict[str, Any]:
    project = Path(root).expanduser().resolve()
    edit_map_path = project / "04_ROUGHCUT" / "edit_map.json"
    if not edit_map_path.is_file():
        raise TimelineExportError("04_ROUGHCUT/edit_map.json이 없습니다. 먼저 vea prepare 또는 resume을 완료하세요.")
    edit_map = read_json(edit_map_path)
    metadata = read_json(project / "project.json") if (project / "project.json").is_file() else {}
    media_info_path = project / "03_ANALYSIS" / "media_info.json"
    media_info = read_json(media_info_path) if media_info_path.is_file() else {}

    fps = edit_map.get("fps") or {}
    numerator, denominator = fps.get("numerator"), fps.get("denominator")
    if not all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in (numerator, denominator)):
        raise TimelineExportError(f"edit_map.json의 fps가 정수 분수가 아닙니다: {fps!r}")
    project_id = metadata.get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        raise TimelineExportError("project.json에 project_id가 없습니다.")

    audio_streams = sorted(
        (stream for stream in media_info.get("audio_streams", []) if isinstance(stream, dict)),
        key=lambda stream: stream.get("audio_ordinal", 0),
    )
    tracks: list[dict[str, Any]] = [{"track_id": VIDEO_TRACK_ID, "kind": "video", "index": 0, "name": "V1"}]
    for position, stream in enumerate(audio_streams):
        tracks.append(
            {
                "track_id": f"audio-{position + 1}",
                "kind": "audio",
                "index": position,
                "name": f"A{position + 1} (source stream {stream.get('global_index')})",
            }
        )

    clips: list[dict[str, Any]] = []
    previous_end = 0
    for number, clip in enumerate(edit_map.get("clips", []), start=1):
        start = _positive_int(clip.get("timeline_start_frame"), f"clips[{number}].timeline_start_frame")
        end = _positive_int(clip.get("timeline_end_frame"), f"clips[{number}].timeline_end_frame")
        source_in = _positive_int(clip.get("source_in_frame"), f"clips[{number}].source_in_frame")
        source_out = _positive_int(clip.get("source_out_frame"), f"clips[{number}].source_out_frame")
        if end <= start or source_out <= source_in:
            raise TimelineExportError(f"clips[{number}]의 길이가 0 이하입니다.")
        if end - start != source_out - source_in:
            raise TimelineExportError(f"clips[{number}]의 타임라인 길이와 원본 길이가 다릅니다.")
        if start < previous_end:
            raise TimelineExportError(f"clips[{number}]가 앞 클립과 겹칩니다.")
        previous_end = end
        shared = {
            "asset_id": SOURCE_ASSET_ID,
            "start_frame": start,
            "end_frame": end,
            "source_in_frame": source_in,
            "source_out_frame": source_out,
        }
        label = clip.get("label") or ""
        clips.append(
            {
                "clip_id": f"clip-{number:04d}-v1",
                "track_id": VIDEO_TRACK_ID,
                **shared,
                **({"label": label} if label else {}),
                "metadata": {"ordering": clip.get("ordering", number)},
            }
        )
        for position, stream in enumerate(audio_streams):
            clips.append(
                {
                    "clip_id": f"clip-{number:04d}-a{position + 1}",
                    "track_id": f"audio-{position + 1}",
                    **shared,
                    "metadata": {
                        "source_global_stream_index": stream.get("global_index"),
                        "source_audio_ordinal": stream.get("audio_ordinal"),
                        "enabled": not bool(clip.get("mute_audio")),
                    },
                }
            )

    timeline_metadata: dict[str, Any] = {
        "generated_by": GENERATED_BY,
        "edit_map": "04_ROUGHCUT/edit_map.json",
        "duration_frames": edit_map.get("duration_frames"),
        "source_fingerprint": _portable_fingerprint(edit_map.get("source_fingerprint")),
        "source_mutation": "forbid",
    }
    if edit_map.get("cfr_conversion"):
        timeline_metadata["cfr_conversion"] = {
            key: value for key, value in edit_map["cfr_conversion"].items() if key in {"map_file", "fps", "source_time_to_proxy_frame"}
        }
    return {
        "schema_version": 1,
        "project_id": project_id,
        "timeline_id": "roughcut",
        "frame_rate": {"numerator": numerator, "denominator": denominator},
        # The FCP7 export writes NDF timecode; frame positions are exact either way.
        "drop_frame": False,
        "tracks": tracks,
        "clips": clips,
        "metadata": timeline_metadata,
    }


# Files in 04_ROUGHCUT that resume and the Premiere hand-off read back.
RESERVED_ROUGHCUT_NAMES = frozenset({"edit_map.json", "cuts.csv", "roughcut.xml"})


def _is_within(path: Path, directory: Path) -> bool:
    """True when ``path`` or any existing parent is ``directory`` under any alias."""
    if not directory.exists():
        return False
    for candidate in (path, *path.parents):
        if aliases(candidate, directory):
            return True
    return False


def _is_previous_export(payload: bytes) -> bool:
    try:
        document = json.loads(payload.decode("utf-8"))
    except ValueError:
        return False
    return (
        isinstance(document, dict)
        and isinstance(document.get("metadata"), dict)
        and document["metadata"].get("generated_by") == GENERATED_BY
    )


def _protected_paths(project: Path) -> list[Path]:
    """Originals and the files ``resume`` needs; the export must never replace them."""
    protected = [
        project / "project.json",
        project / "02_INSTRUCTIONS" / "request.json",
        project / "03_ANALYSIS" / "media_info.json",
        project / "03_ANALYSIS" / "cfr_time_map.json",
        *(project / "04_ROUGHCUT" / name for name in sorted(RESERVED_ROUGHCUT_NAMES)),
    ]
    metadata_path = project / "project.json"
    metadata = read_json(metadata_path) if metadata_path.is_file() else {}
    value = metadata.get("source_file") if isinstance(metadata, dict) else None
    if isinstance(value, str) and value:
        source = Path(value).expanduser()
        sidecar = cfr_sidecar_path(source)
        protected.extend([source, sidecar])
        # A CFR proxy project also keeps the VFR original behind the proxy.
        try:
            original = read_json(sidecar).get("source_path") if sidecar.is_file() else None
        except (OSError, ValueError, AttributeError):
            original = None
        if isinstance(original, str) and original:
            protected.append(Path(original).expanduser())
    return protected


@dataclass(frozen=True)
class _CheckedFile:
    """The regular file ``--overwrite`` may replace: its identity and bytes."""

    device: int
    inode: int
    payload: bytes


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _read_checked(path: Path) -> _CheckedFile | None:
    """Read a regular file and its identity from one open handle.

    ``None`` when nothing is at ``path``. A symlink or any non-regular entry
    is refused rather than followed.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise TimelineExportError(f"출력 대상은 일반 파일이어야 합니다: {path} ({exc})") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise TimelineExportError(f"출력 대상은 일반 파일이어야 합니다: {path}")
        device, inode = _identity(info)
        return _CheckedFile(device, inode, handle.read())


def _guard_timeline_output(project: Path, target: Path, overwrite: bool) -> _CheckedFile | None:
    """Check the destination and return the file ``--overwrite`` may replace.

    ``None`` fixes the export as a new file: without ``--overwrite``, and also
    with it when nothing was at the destination at check time. The commit then
    publishes only into an empty name.
    """
    if target.suffix.casefold() != ".json":
        raise TimelineExportError("TimelineIR 출력 확장자는 .json이어야 합니다.")
    if _is_within(target, project):
        # Inside the project only a new file directly in 04_ROUGHCUT is allowed:
        # every other folder holds originals or state that resume reads back.
        roughcut = project / "04_ROUGHCUT"
        if not (
            target.parent.exists()
            and aliases(target.parent, roughcut)
            and target.name.casefold() not in RESERVED_ROUGHCUT_NAMES
        ):
            raise TimelineExportError(
                f"프로젝트 원본·재개 파일 자리에는 TimelineIR를 쓰지 않습니다: {target}. "
                "프로젝트 안에서는 04_ROUGHCUT/timeline_ir.json 같은 새 JSON만 출력할 수 있습니다."
            )
    # The first and only look at the destination decides the mode: empty now
    # means a new-file export even with --overwrite, whatever appears later.
    checked = _read_checked(target) if overwrite else None
    try:
        guard_outputs([target], _protected_paths(project), overwrite=overwrite)
    except FileExistsError as exc:
        raise FileExistsError(f"기존 파일을 덮어쓰지 않았습니다: {target}. 교체하려면 --overwrite를 지정하세요.") from exc
    except ValueError as exc:
        raise TimelineExportError(f"입력·원본 파일을 출력으로 덮어쓸 수 없습니다: {exc}") from exc
    if not overwrite:
        # Without --overwrite the commit must find the destination empty, even
        # if a valid export appears there after the check above.
        return None
    if checked is None:
        return None
    if not _is_previous_export(checked.payload):
        # --overwrite replaces only an earlier TimelineIR export. This also
        # catches hard links to project files that no path comparison can see.
        raise TimelineExportError(f"이전 TimelineIR 내보내기가 아닌 파일은 --overwrite로도 교체하지 않습니다: {target}")
    return checked


def _write_new_file(path: Path, payload: bytes) -> None:
    """Write a work file inside the private work directory, then fsync it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


class HardLinkUnsupportedError(TimelineExportError):
    """The output volume cannot publish a file only into an empty name."""


def _place_no_clobber(source: Path, destination: Path) -> None:
    """Give ``destination`` the finished file ``source`` only if the name is free.

    The single way this module puts a file at a user-visible path, for both a
    new export and putting a previous file back. A hard link never replaces an
    existing entry and never exposes a half-written file. There is no fallback:
    a volume without hard links is refused instead of written to directly.
    """
    try:
        os.link(source, destination)
    except FileExistsError:
        raise
    except (AttributeError, NotImplementedError, OSError) as exc:
        if isinstance(exc, OSError) and not _means_no_hard_links(exc):
            raise
        raise HardLinkUnsupportedError(
            f"출력 폴더의 볼륨이 하드 링크를 지원하지 않아 쓰지 않았습니다: {destination.parent} ({exc}). "
            "빈 자리에만 완성된 파일을 놓을 수 없는 볼륨입니다. "
            "NTFS·APFS·ext4 같은 볼륨의 다른 경로를 --output으로 지정하세요."
        ) from exc


_NO_LINK_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EPERM", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "ENOSYS", None),
        getattr(errno, "EMLINK", None),
        getattr(errno, "EXDEV", None),
        getattr(errno, "EINVAL", None),
    )
    if code is not None
)
# Windows: ERROR_INVALID_FUNCTION (FAT/exFAT), ERROR_NOT_SAME_DEVICE,
# ERROR_NOT_SUPPORTED, ERROR_INVALID_PARAMETER.
_NO_LINK_WINERRORS = frozenset({1, 17, 50, 87})


def _means_no_hard_links(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _NO_LINK_WINERRORS
    return exc.errno in _NO_LINK_ERRNOS


def _raced(target: Path) -> FileExistsError:
    return FileExistsError(
        f"확인 뒤 다른 작성자가 출력 파일을 만들었거나 바꿔서 쓰지 않았습니다: {target}. "
        "그 자리의 파일은 그대로 두었습니다. 내용을 확인한 뒤 다시 실행하세요."
    )


class PreservedPreviousError(FileExistsError):
    """The previous file was moved aside and could not be put back safely."""


def _matches(path: Path, checked: _CheckedFile) -> bool:
    """True when ``path`` is the same regular file, with the same bytes, as checked."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or _identity(info) != (checked.device, checked.inode):
            return False
        return path.read_bytes() == checked.payload
    except OSError:
        return False


def _commit(target: Path, payload: bytes, expected: _CheckedFile | None) -> None:
    """Publish ``payload`` at ``target`` only into an empty name or over ``expected``.

    The finished, fsynced file is staged in a private ``mkdtemp`` directory
    next to ``target`` and only ever reaches ``target`` by hard link. With
    ``expected`` the previous file is first renamed into that private
    directory (a name nobody else can hold) and compared by identity and
    bytes. Nothing at ``target`` is ever written to, truncated or deleted.
    """
    prepare_write(target)
    work = Path(tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".vea-tmp", dir=target.parent))
    prepare_write(work)
    staged = work / "new.json"
    previous = work / "previous.json"
    keep_previous = False
    try:
        _write_new_file(staged, payload)
        # Learn that the volume links before anything at ``target`` moves.
        _place_no_clobber(staged, work / "link-probe.json")
        if expected is None:
            try:
                _place_no_clobber(staged, target)
            except FileExistsError:
                raise _raced(target) from None
            return
        try:
            os.rename(target, previous)
        except FileNotFoundError:
            raise _raced(target) from None
        # From here the moved file is kept unless it is safely replaced or put
        # back, so even an unexpected error never loses it.
        keep_previous = True
        publish_error: BaseException | None = None
        if _matches(previous, expected):
            try:
                _place_no_clobber(staged, target)
                keep_previous = False
                return
            except (OSError, TimelineExportError) as exc:
                publish_error = exc
        # Changed, substituted, or a new file took the name in between: put
        # the moved file back into the empty name, or keep both and say where.
        try:
            _place_no_clobber(previous, target)
        except (OSError, TimelineExportError) as exc:
            cause = "출력 자리에 다른 작성자의 파일이 생겼습니다" if isinstance(exc, FileExistsError) else str(exc)
            raise PreservedPreviousError(
                f"출력 파일을 교체하지도 되돌리지도 못했습니다: {target}. 원인: {cause}. "
                f"옮겨 둔 이전 파일은 {previous.resolve()} 에 그대로 보존했고, "
                "출력 자리에 있는 파일도 건드리지 않았습니다."
            ) from None
        keep_previous = False
        if publish_error is not None and not isinstance(publish_error, FileExistsError):
            raise publish_error
        raise _raced(target)
    finally:
        for leftover in (staged, work / "link-probe.json", previous):
            if keep_previous and leftover == previous:
                continue
            try:
                os.unlink(leftover)
            except FileNotFoundError:
                pass
        if not keep_previous:
            try:
                os.rmdir(work)
            except OSError:
                pass


def export_timeline_ir(root: str | Path, output: str | Path | None = None, overwrite: bool = False) -> Path:
    project = Path(root).expanduser().resolve()
    target = Path(output).expanduser().absolute() if output else project / "04_ROUGHCUT" / "timeline_ir.json"
    expected = _guard_timeline_output(project, target, overwrite)
    document = build_timeline_ir(project)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    _commit(target, payload, expected)
    return target
