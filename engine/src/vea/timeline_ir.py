"""Export a prepared rough cut as the shared ``TimelineIR`` v1 contract.

The engine's ``04_ROUGHCUT/edit_map.json`` is the source of truth for cut
frames. This module re-expresses it in the language-neutral contract
(``contracts/schemas/contracts-v1.schema.json#/$defs/TimelineIR``) so editor
adapters and other tools can read the rough cut without parsing FCP7 XML.
It only reads project files and writes one new JSON file; media is untouched.
"""

from __future__ import annotations

import json
import os
import uuid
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


def _guard_timeline_output(project: Path, target: Path, overwrite: bool) -> bytes | None:
    """Check the destination and return the bytes of the export it may replace.

    ``None`` means the destination was empty at check time, so the commit must
    find it still empty. Bytes mean ``--overwrite`` may replace exactly them.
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
    try:
        guard_outputs([target], _protected_paths(project), overwrite=overwrite)
    except FileExistsError as exc:
        raise FileExistsError(f"기존 파일을 덮어쓰지 않았습니다: {target}. 교체하려면 --overwrite를 지정하세요.") from exc
    except ValueError as exc:
        raise TimelineExportError(f"입력·원본 파일을 출력으로 덮어쓸 수 없습니다: {exc}") from exc
    if not target.exists():
        return None
    previous = target.read_bytes()
    if not _is_previous_export(previous):
        # --overwrite replaces only an earlier TimelineIR export. This also
        # catches hard links to project files that no path comparison can see.
        raise TimelineExportError(f"이전 TimelineIR 내보내기가 아닌 파일은 --overwrite로도 교체하지 않습니다: {target}")
    return previous


def _sibling(target: Path, kind: str) -> Path:
    return target.with_name(f".{target.name}.{uuid.uuid4().hex}.{kind}")


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _write_new_file(path: Path, payload: bytes) -> None:
    """Create ``path`` with O_EXCL; an existing file there is never opened."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        _unlink_quietly(path)
        raise


def _raced(target: Path) -> FileExistsError:
    return FileExistsError(
        f"확인 뒤 다른 작성자가 출력 파일을 만들었거나 바꿔서 쓰지 않았습니다: {target}. "
        "그 파일은 그대로 두었습니다. 내용을 확인한 뒤 다시 실행하세요."
    )


def _publish_if_absent(staged: Path, target: Path, payload: bytes) -> None:
    """Make ``target`` hold ``payload`` only if no file is at ``target`` now."""
    try:
        # A hard link never replaces an existing name, so a file another writer
        # created after the check keeps its bytes and the link fails instead.
        os.link(staged, target)
        return
    except FileExistsError:
        raise _raced(target) from None
    except (AttributeError, NotImplementedError, OSError):
        pass
    # File systems without hard links (FAT/exFAT, some network shares):
    # an exclusive create is still never able to replace another file.
    try:
        _write_new_file(target, payload)
    except FileExistsError:
        raise _raced(target) from None


def _commit(target: Path, payload: bytes, expected: bytes | None) -> None:
    """Publish ``payload`` at ``target`` only if it still holds ``expected``.

    ``expected`` is ``None`` when the destination was empty at check time.
    A file that appears or changes after the check is left byte for byte.
    """
    prepare_write(target)
    staged = _sibling(target, "tmp")
    prepare_write(staged)
    _write_new_file(staged, payload)
    try:
        if expected is None:
            _publish_if_absent(staged, target, payload)
            return
        # Take the current name off the destination in one rename so nobody
        # can change it under us, then compare it with what was checked.
        aside = _sibling(target, "previous")
        prepare_write(aside)
        try:
            os.rename(target, aside)
        except FileNotFoundError:
            raise _raced(target) from None
        try:
            unchanged = aside.read_bytes() == expected
        except OSError:
            unchanged = False
        if not unchanged:
            _restore(aside, target)
            raise _raced(target)
        try:
            _publish_if_absent(staged, target, payload)
        except BaseException:
            _restore(aside, target)
            raise
        _unlink_quietly(aside)
    finally:
        _unlink_quietly(staged)


def _restore(aside: Path, target: Path) -> None:
    """Put a file moved aside back at ``target`` without replacing anything."""
    try:
        os.link(aside, target)
    except OSError:
        try:
            if not os.path.lexists(target):
                os.rename(aside, target)
                return
        except OSError:
            pass
        raise FileExistsError(
            f"출력 자리에 다른 파일이 생겨 이전 파일을 되돌리지 못했습니다. 이전 파일은 {aside} 에 그대로 있습니다."
        ) from None
    _unlink_quietly(aside)


def export_timeline_ir(root: str | Path, output: str | Path | None = None, overwrite: bool = False) -> Path:
    project = Path(root).expanduser().resolve()
    target = Path(output).expanduser().absolute() if output else project / "04_ROUGHCUT" / "timeline_ir.json"
    expected = _guard_timeline_output(project, target, overwrite)
    document = build_timeline_ir(project)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    _commit(target, payload, expected)
    return target
