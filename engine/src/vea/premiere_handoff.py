"""R5: editable Premiere handoff built from one approved plan.

Three steps, each a ``vea premiere-handoff`` command:

``approve``
    Freezes the current rough cut (``04_ROUGHCUT/edit_map.json``), the source
    media summary, the Premiere output audio selection, the reviewed subtitle
    file and the checkpoints into ``04_ROUGHCUT/premiere_handoff_plan.json`` and
    issues an ``ApprovalRecord`` (contracts v1) bound to it. The approval id is
    registered in the project ledger ``04_ROUGHCUT/premiere_handoff_ledger.json``.

``build``
    Re-derives the plan from live project state and refuses (``APPROVAL_STALE``)
    when anything the approval covered has changed. Otherwise it writes a new
    folder ``06_HANDOFF/premiere/<approval_id>/`` with the XML, the SRT on the
    cut (output) timeline, the source↔output time map, the missing-media report,
    the expected Premiere checks and an observation template. Everything comes
    from the frozen plan; existing bundles are never overwritten.

``verify``
    Compares what a person observed in a real Premiere import
    (``premiere-handoff-observation-v1``) against the expected checks: every
    checkpoint's video, audio and subtitle error must be at most one frame, the
    audio track order must match the source order and the mute ranges must match.

The engine cannot see Premiere. ``verify`` only judges the recorded
observation; real-host evidence still follows docs/INTEGRATION_TEST_CHECKLIST.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

from . import __version__
from .checkpoint import atomic_write_json, atomic_write_text, canonical_hash
from .media import AudioStream, MediaInfo
from .models import FrameRate, TimelineClip
from .premiere import export_fcp7_xml
from .subtitles import SubtitleSegment, parse_srt, write_srt
from .timecode import frames_to_seconds, parse_timecode, seconds_to_frames

PLAN_FILE = "04_ROUGHCUT/premiere_handoff_plan.json"
APPROVAL_FILE = "04_ROUGHCUT/premiere_handoff_approval.json"
LEDGER_FILE = "04_ROUGHCUT/premiere_handoff_ledger.json"
LEDGER_LOCK_FILE = "04_ROUGHCUT/.premiere_handoff_ledger.lock"
LEDGER_LOCK_TIMEOUT_SECONDS = 60.0
BUNDLE_ROOT = "06_HANDOFF/premiere"
BUNDLE_MANIFEST = "handoff_bundle.json"
REPORT_JSON = "10_REPORTS/premiere_handoff_verification.json"
REPORT_MD = "10_REPORTS/premiere_handoff_verification.md"
MEDIA_CHECK_REPORT = "10_REPORTS/premiere_handoff_media_check.json"
MAX_FRAME_ERROR = 1
SUBTITLE_TIMEBASES = ("roughcut", "source")
DEFAULT_SUBTITLE_CANDIDATES = (
    "07_TRANSCRIPTS/transcript_reviewed.srt",
    "07_TRANSCRIPTS/transcript.srt",
)
BUNDLE_FILES = {
    "xml": "roughcut.xml",
    "srt": "roughcut_cut.srt",
    "time_map": "time_map.json",
    "missing_media": "missing_media.json",
    "expected_checks": "expected_checks.json",
    "observation_template": "observation_template.json",
}
_APPROVAL_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SHA256_FINGERPRINT = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class HandoffError(ValueError):
    """The handoff cannot be approved, built or verified; nothing was written."""


class ApprovalProblem(HandoffError):
    def __init__(self, code: str, message: str, changed_fields: list[str] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.changed_fields = list(changed_fields or [])


class ApprovalMismatch(ApprovalProblem):
    """The caller expected a different approval or plan than the one in effect."""

    def __init__(self, expected: dict[str, str], current: dict[str, str]) -> None:
        fields = sorted(key for key, value in expected.items() if value != current.get(key))
        super().__init__(
            "APPROVAL_MISMATCH",
            "호출자가 기대한 승인·계획이 현재 유효한 승인과 다릅니다. 인계 묶음을 만들지 않았습니다.",
            fields,
        )
        self.expected = dict(expected)
        self.current = dict(current)


# ---------------------------------------------------------------------------
# small helpers


def _fingerprint(value: Any) -> str:
    return "sha256:" + canonical_hash(value)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise HandoffError(f"JSON을 읽을 수 없습니다: {path.name} ({exc})") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_record(path: Path) -> dict[str, Any]:
    return {"sha256": _sha256_file(path), "size_bytes": path.stat().st_size}


def frames_to_timecode(frames: int, fps: FrameRate) -> str:
    """Non-drop HH:MM:SS:FF on the nominal timebase (Premiere's NDF display)."""
    nominal = fps.nominal
    total_seconds, frame = divmod(int(frames), nominal)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frame:02d}"


def _media_from_dict(data: dict[str, Any]) -> MediaInfo:
    return MediaInfo(
        path=data["path"],
        duration=float(data["duration"]),
        format_name=str(data.get("format_name", "")),
        size_bytes=int(data.get("size_bytes", 0)),
        video=data.get("video"),
        audio_streams=[AudioStream(**item) for item in data.get("audio_streams", [])],
        all_stream_count=int(data.get("all_stream_count", 0)),
        diagnostics=list(data.get("diagnostics", [])),
    )


def _clip_from_dict(item: dict[str, Any]) -> TimelineClip:
    return TimelineClip(
        source_file=item["source_file"],
        source_in_frame=int(item["source_in_frame"]),
        source_out_frame=int(item["source_out_frame"]),
        timeline_start_frame=int(item["timeline_start_frame"]),
        timeline_end_frame=int(item["timeline_end_frame"]),
        source_in_seconds=Fraction(str(item["source_in_seconds"])),
        source_out_seconds=Fraction(str(item["source_out_seconds"])),
        label=item.get("label", "") or "",
        notes=item.get("notes", "") or "",
        ordering=int(item.get("ordering", 0)),
        mute_audio=bool(item.get("mute_audio", False)),
        preserve=item.get("preserve") is True,
    )


def _plan_clip(clip: TimelineClip) -> dict[str, Any]:
    return {
        "source_file": clip.source_file,
        "source_in_frame": clip.source_in_frame,
        "source_out_frame": clip.source_out_frame,
        "timeline_start_frame": clip.timeline_start_frame,
        "timeline_end_frame": clip.timeline_end_frame,
        "source_in_seconds": str(clip.source_in_seconds),
        "source_out_seconds": str(clip.source_out_seconds),
        "label": clip.label,
        "notes": clip.notes,
        "ordering": clip.ordering,
        "mute_audio": clip.mute_audio,
        "preserve": clip.preserve,
    }


def _check_timeline(clips: list[TimelineClip]) -> None:
    if not clips:
        raise HandoffError("edit_map.json에 컷이 없습니다. 먼저 `vea prepare`/`vea roughcut`을 실행하세요.")
    cursor = 0
    for index, clip in enumerate(clips, 1):
        span = clip.source_out_frame - clip.source_in_frame
        if clip.source_in_frame < 0 or span <= 0:
            raise HandoffError(f"컷 {index}의 원본 구간이 잘못되었습니다: {clip.source_in_frame}–{clip.source_out_frame}")
        if clip.timeline_start_frame != cursor or clip.duration_frames != span:
            raise HandoffError(
                f"컷 {index}의 출력 위치가 앞 컷과 이어지지 않거나 원본 길이와 다릅니다. "
                "edit_map.json을 손으로 고쳤다면 `vea roughcut`으로 다시 만드세요."
            )
        cursor = clip.timeline_end_frame


def _resolve_inside(root: Path, value: str) -> tuple[Path, str]:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    try:
        relative = resolved.relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise HandoffError(f"자막 파일은 VEA 프로젝트 폴더 안에 있어야 합니다: {value}") from exc
    return resolved, relative


def _output_audio_selection(root: Path, metadata: dict[str, Any], media: MediaInfo) -> list[int]:
    selection = metadata.get("audio_selection") if isinstance(metadata.get("audio_selection"), dict) else None
    if selection is None:
        legacy = root / "03_ANALYSIS" / "voice_selection.json"
        if legacy.is_file():
            selection = _read_json(legacy)
    values = (selection or {}).get("output_global_stream_indexes")
    if not isinstance(values, list):
        values = []
    known = {stream.global_index for stream in media.audio_streams}
    output = sorted({int(value) for value in values if isinstance(value, int) and not isinstance(value, bool)})
    unknown = [value for value in output if value not in known]
    if unknown:
        raise HandoffError(f"출력 오디오 선택 {unknown}이 원본 스트림에 없습니다. `vea select-audio`로 다시 선택하세요.")
    return output


# ---------------------------------------------------------------------------
# time mapping


def source_frame_to_output(clips: list[TimelineClip], source_frame: int) -> int | None:
    """Output frame showing ``source_frame``; ``None`` when that frame was cut."""
    for clip in clips:
        if clip.source_in_frame <= source_frame < clip.source_out_frame:
            return clip.timeline_start_frame + source_frame - clip.source_in_frame
    return None


def output_frame_to_source(clips: list[TimelineClip], output_frame: int) -> tuple[int, int]:
    """(clip index, source frame) shown at ``output_frame``."""
    for index, clip in enumerate(clips):
        if clip.timeline_start_frame <= output_frame < clip.timeline_end_frame:
            return index, clip.source_in_frame + output_frame - clip.timeline_start_frame
    raise HandoffError(f"출력 프레임 {output_frame}은 시퀀스 길이를 벗어납니다.")


def removed_source_ranges(clips: list[TimelineClip], source_duration_frames: int) -> list[dict[str, int]]:
    covered = sorted((clip.source_in_frame, clip.source_out_frame) for clip in clips)
    ranges: list[dict[str, int]] = []
    cursor = 0
    for start, end in covered:
        if start > cursor:
            ranges.append({"source_in_frame": cursor, "source_out_frame": start})
        cursor = max(cursor, end)
    if source_duration_frames > cursor:
        ranges.append({"source_in_frame": cursor, "source_out_frame": source_duration_frames})
    return ranges


def map_subtitles(
    segments: list[SubtitleSegment],
    clips: list[TimelineClip],
    fps: FrameRate,
    timebase: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (output cues, dropped cues) on the cut timeline.

    ``roughcut`` cues are already on the output timeline and are only clamped to
    the sequence. ``source`` cues are intersected with every kept clip; a cue
    that spans a removed range becomes one cue per kept piece, and a cue that
    lies wholly in removed material is dropped and reported.
    """
    duration = frames_to_seconds(clips[-1].timeline_end_frame, fps)
    mapped: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for number, segment in enumerate(segments, 1):
        start = Fraction(str(segment.start))
        end = Fraction(str(segment.end))
        base = {"input_index": number, "text": segment.text, "input_start_seconds": str(start), "input_end_seconds": str(end)}
        if end <= start:
            dropped.append({**base, "reason": "invalid_interval"})
            continue
        pieces: list[tuple[Fraction, Fraction, int | None]] = []
        if timebase == "roughcut":
            if start < duration:
                pieces.append((start, min(end, duration), None))
        else:
            for index, clip in enumerate(clips):
                clip_in = frames_to_seconds(clip.source_in_frame, fps)
                clip_out = frames_to_seconds(clip.source_out_frame, fps)
                piece_start, piece_end = max(start, clip_in), min(end, clip_out)
                if piece_end <= piece_start:
                    continue
                offset = frames_to_seconds(clip.timeline_start_frame, fps) - clip_in
                pieces.append((piece_start + offset, piece_end + offset, index))
        if not pieces:
            dropped.append({**base, "reason": "outside_kept_ranges" if timebase == "source" else "after_sequence_end"})
            continue
        for out_start, out_end, clip_index in pieces:
            start_frame = seconds_to_frames(out_start, fps)
            end_frame = seconds_to_frames(out_end, fps)
            if end_frame <= start_frame:
                # A piece shorter than half a frame cannot be shown on its own.
                dropped.append({**base, "reason": "shorter_than_one_frame_after_cut"})
                continue
            if clip_index is None:
                clip_index, _ = output_frame_to_source(clips, start_frame)
            mapped.append(
                {
                    **base,
                    "split_at_cut": len(pieces) > 1,
                    "clip_index": clip_index + 1,
                    "output_start_seconds": str(out_start),
                    "output_end_seconds": str(out_end),
                    "output_start_frame": start_frame,
                    "output_end_frame": end_frame,
                }
            )
    mapped.sort(key=lambda cue: (Fraction(cue["output_start_seconds"]), cue["input_index"]))
    for index, cue in enumerate(mapped, 1):
        cue["index"] = index
    return mapped, dropped


# ---------------------------------------------------------------------------
# plan and approval


def _checkpoint_spec(values: list[str] | None, source_values: list[str] | None) -> dict[str, list[str]]:
    return {
        "output": [str(value).strip() for value in (values or []) if str(value).strip()],
        "source": [str(value).strip() for value in (source_values or []) if str(value).strip()],
    }


def _resolve_checkpoints(
    spec: dict[str, list[str]],
    clips: list[TimelineClip],
    fps: FrameRate,
) -> list[dict[str, Any]]:
    duration = clips[-1].timeline_end_frame
    last = len(clips) - 1
    points: list[dict[str, Any]] = [
        {"id": "cut-first", "kind": "cut", "clip_index": 1, "output_frame": clips[0].timeline_start_frame},
        {"id": "cut-middle", "kind": "cut", "clip_index": last // 2 + 1, "output_frame": clips[last // 2].timeline_start_frame},
        {"id": "cut-last", "kind": "cut", "clip_index": last + 1, "output_frame": clips[last].timeline_start_frame},
    ]
    for number, value in enumerate(spec.get("output", []), 1):
        try:
            frame = seconds_to_frames(parse_timecode(value, fps), fps)
        except ValueError as exc:
            raise HandoffError(f"검사점 {value!r}을 읽을 수 없습니다: {exc}") from exc
        if frame >= duration:
            raise HandoffError(f"검사점 {value!r}(출력 프레임 {frame})이 시퀀스 길이 {duration}프레임을 벗어납니다.")
        points.append({"id": f"output-{number}", "kind": "designated", "spec": value, "timebase": "output", "output_frame": frame})
    for number, value in enumerate(spec.get("source", []), 1):
        try:
            source_frame = seconds_to_frames(parse_timecode(value, fps), fps)
        except ValueError as exc:
            raise HandoffError(f"원본 검사점 {value!r}을 읽을 수 없습니다: {exc}") from exc
        frame = source_frame_to_output(clips, source_frame)
        if frame is None:
            raise HandoffError(f"원본 검사점 {value!r}(원본 프레임 {source_frame})은 잘린 구간이라 출력에 없습니다.")
        points.append({"id": f"source-{number}", "kind": "designated", "spec": value, "timebase": "source", "output_frame": frame})
    return points


def _live_plan(
    root: Path,
    *,
    subtitle: str | None,
    subtitle_timebase: str,
    checkpoint_spec: dict[str, list[str]],
    sequence_name: str | None,
) -> tuple[dict[str, Any], list[str]]:
    """Plan derived from current project state, plus missing-input notes."""
    if subtitle_timebase not in SUBTITLE_TIMEBASES:
        raise HandoffError(f"자막 시간 기준은 {', '.join(SUBTITLE_TIMEBASES)} 중 하나여야 합니다.")
    try:
        metadata = _read_json(root / "project.json")
        edit_map = _read_json(root / "04_ROUGHCUT" / "edit_map.json")
        media_data = _read_json(root / "03_ANALYSIS" / "media_info.json")
    except FileNotFoundError as exc:
        raise HandoffError(f"프로젝트 파일이 없습니다: {exc.filename}. 먼저 `vea prepare`를 실행하세요.") from exc
    media = _media_from_dict(media_data)
    if not media.video:
        raise HandoffError("Premiere XML 인계에는 영상 스트림이 필요합니다.")
    fps = FrameRate.parse(Fraction(edit_map["fps"]["numerator"], edit_map["fps"]["denominator"]))
    clips = [_clip_from_dict(item) for item in edit_map.get("clips", [])]
    _check_timeline(clips)
    source_frames = seconds_to_frames(Fraction(str(media.duration)), fps)
    if any(clip.source_out_frame > source_frames for clip in clips):
        raise HandoffError("컷이 원본 길이를 벗어납니다. `vea roughcut`으로 다시 만드세요.")
    notes: list[str] = []
    subtitle_record: dict[str, Any] | None = None
    candidates = [subtitle] if subtitle else list(DEFAULT_SUBTITLE_CANDIDATES)
    for candidate in candidates:
        path, relative = _resolve_inside(root, candidate)
        if path.is_file():
            subtitle_record = {"path": relative, "timebase": subtitle_timebase, **_file_record(path)}
            break
        if subtitle:
            subtitle_record = {"path": relative, "timebase": subtitle_timebase, "sha256": None, "size_bytes": None}
            notes.append(f"자막 파일이 없습니다: {relative}")
    if subtitle_record is None:
        raise HandoffError(
            "컷 이후 SRT를 만들 자막이 없습니다. 전사·검수 후 07_TRANSCRIPTS/transcript_reviewed.srt를 두거나 --srt로 지정하세요."
        )
    project_id = str(metadata.get("project_id") or "")
    if not project_id:
        raise HandoffError("project.json에 project_id가 없습니다.")
    name = (sequence_name or metadata.get("title") or "VEA Roughcut").strip() or "VEA Roughcut"
    plan: dict[str, Any] = {
        "schema_version": 1,
        "kind": "vea_premiere_handoff_plan",
        "project_id": project_id,
        "sequence_name": name,
        "fps": fps.to_json(),
        "source": {
            "path": media.path,
            "fingerprint": edit_map.get("source_fingerprint"),
            "duration_frames": source_frames,
        },
        "media": media.to_dict(),
        "output_audio_global_stream_indexes": _output_audio_selection(root, metadata, media),
        "clips": [_plan_clip(clip) for clip in clips],
        "edit_map_sha256": canonical_hash(edit_map.get("clips", [])),
        "subtitle": subtitle_record,
        "checkpoint_spec": checkpoint_spec,
        "checkpoints": _resolve_checkpoints(checkpoint_spec, clips, fps),
        "tolerance_frames": MAX_FRAME_ERROR,
    }
    plan["plan_id"] = plan_id_for(plan)
    return plan, notes


def plan_id_for(plan: dict[str, Any]) -> str:
    body = {key: value for key, value in plan.items() if key != "plan_id"}
    return "plan-" + canonical_hash(body)[:20]


def binding_for(plan: dict[str, Any]) -> dict[str, str]:
    """ApprovalBinding (contracts v1) for a plan."""
    source = plan["source"]
    fingerprint = source.get("fingerprint") if isinstance(source.get("fingerprint"), dict) else {}
    return {
        "plan_id": plan["plan_id"],
        "project_id": plan["project_id"],
        "sequence_id": f"vea-xmeml:{plan['sequence_name']}",
        "input_fingerprint": _fingerprint(
            {
                "source_path": source["path"],
                "source": {key: fingerprint.get(key) for key in ("sha256", "size_bytes", "mtime_ns", "hash_mode")},
                "audio_streams": plan["media"].get("audio_streams"),
                "video": plan["media"].get("video"),
                "subtitle": {key: plan["subtitle"].get(key) for key in ("path", "sha256", "size_bytes")},
            }
        ),
        "operation_fingerprint": _fingerprint(
            {
                "clips": plan["clips"],
                "fps": plan["fps"],
                "output_audio_global_stream_indexes": plan["output_audio_global_stream_indexes"],
                "sequence_name": plan["sequence_name"],
                "subtitle_timebase": plan["subtitle"]["timebase"],
                "checkpoints": plan["checkpoints"],
                "tolerance_frames": plan["tolerance_frames"],
            }
        ),
    }


@contextmanager
def _ledger_lock(root: Path, timeout: float | None = None) -> Iterator[None]:
    """Serialize every read-modify-write of the approval ledger.

    An OS advisory lock (``flock`` / ``msvcrt.locking``) on a sidecar lock file
    is released by the OS when the process ends, so a crash cannot leave a
    stale lock behind. Separate opens of the file also exclude each other
    inside one process.
    """
    path = root / LEDGER_LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    deadline = time.monotonic() + (LEDGER_LOCK_TIMEOUT_SECONDS if timeout is None else timeout)
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise HandoffError("다른 VEA 작업이 인계 승인 원장을 쓰고 있습니다. 끝난 뒤 다시 실행하세요.")
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _load_ledger(root: Path) -> dict[str, Any]:
    path = root / LEDGER_FILE
    if not path.is_file():
        return {"schema_version": 1, "issued": {}}
    ledger = _read_json(path)
    if not isinstance(ledger, dict) or not isinstance(ledger.get("issued"), dict):
        raise ApprovalProblem("APPROVAL_PROVENANCE_UNAVAILABLE", "승인 원장 형식이 올바르지 않습니다.")
    return ledger


def preview_plan(
    project_dir: str | Path,
    *,
    subtitle: str | None = None,
    subtitle_timebase: str = "roughcut",
    checkpoints: list[str] | None = None,
    source_checkpoints: list[str] | None = None,
    sequence_name: str | None = None,
) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    root = Path(project_dir).expanduser().resolve()
    plan, notes = _live_plan(
        root,
        subtitle=subtitle,
        subtitle_timebase=subtitle_timebase,
        checkpoint_spec=_checkpoint_spec(checkpoints, source_checkpoints),
        sequence_name=sequence_name,
    )
    return plan, binding_for(plan), notes


def approve_plan(
    project_dir: str | Path,
    *,
    subtitle: str | None = None,
    subtitle_timebase: str = "roughcut",
    checkpoints: list[str] | None = None,
    source_checkpoints: list[str] | None = None,
    sequence_name: str | None = None,
    approved_at: str | None = None,
) -> dict[str, Any]:
    """Freeze the live plan and issue an approval record for it."""
    root = Path(project_dir).expanduser().resolve()
    plan, binding, notes = preview_plan(
        root,
        subtitle=subtitle,
        subtitle_timebase=subtitle_timebase,
        checkpoints=checkpoints,
        source_checkpoints=source_checkpoints,
        sequence_name=sequence_name,
    )
    if notes:
        raise HandoffError("승인할 수 없습니다: " + " / ".join(notes))
    approval_id = f"{plan['plan_id']}.{uuid.uuid4().hex[:8]}"
    record = {
        "schema_version": 1,
        "approval_id": approval_id,
        "binding": binding,
        "binding_digest": _fingerprint(binding),
        "approved_at": approved_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    with _ledger_lock(root):
        # Read the ledger under the lock so a concurrent build or approve
        # cannot overwrite this entry with an older copy (or vice versa).
        ledger = _load_ledger(root)
        ledger["issued"][approval_id] = {
            "binding_digest": record["binding_digest"],
            "plan_id": plan["plan_id"],
            "approved_at": record["approved_at"],
        }
        # The ledger entry comes first: an approval file never names an id
        # the ledger has not issued.
        atomic_write_json(root / LEDGER_FILE, ledger)
        atomic_write_json(root / PLAN_FILE, plan)
        atomic_write_json(root / APPROVAL_FILE, record)
    return {"plan": plan, "approval": record}


def _validate_record_shape(record: Any) -> None:
    if not isinstance(record, dict):
        raise ApprovalProblem("APPROVAL_RECORD_INVALID", "승인 기록이 JSON 객체가 아닙니다.")
    allowed = {"schema_version", "approval_id", "binding", "binding_digest", "approved_at"}
    if set(record) - allowed or not {"schema_version", "approval_id", "binding", "binding_digest"} <= set(record):
        raise ApprovalProblem("APPROVAL_RECORD_INVALID", "승인 기록 필드가 계약과 다릅니다.")
    binding = record["binding"]
    fields = ("plan_id", "project_id", "sequence_id", "input_fingerprint", "operation_fingerprint")
    if (
        record["schema_version"] != 1
        or not isinstance(record["approval_id"], str)
        or not _APPROVAL_ID.fullmatch(record["approval_id"])
        or not isinstance(binding, dict)
        or set(binding) != set(fields)
        or not all(isinstance(binding[key], str) and binding[key] for key in fields)
        or not _SHA256_FINGERPRINT.fullmatch(binding["input_fingerprint"])
        or not _SHA256_FINGERPRINT.fullmatch(binding["operation_fingerprint"])
        or not isinstance(record["binding_digest"], str)
        or not _SHA256_FINGERPRINT.fullmatch(record["binding_digest"])
    ):
        raise ApprovalProblem("APPROVAL_RECORD_INVALID", "승인 기록 형식이 올바르지 않습니다.")


def check_approval(root: Path) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Return (approval record, frozen plan, missing-input notes) or raise ApprovalProblem."""
    approval_path = root / APPROVAL_FILE
    plan_path = root / PLAN_FILE
    if not approval_path.is_file() or not plan_path.is_file():
        raise ApprovalProblem("APPROVAL_REQUIRED", "승인된 인계 계획이 없습니다. `vea premiere-handoff approve`로 먼저 승인하세요.")
    record = _read_json(approval_path)
    _validate_record_shape(record)
    if _fingerprint(record["binding"]) != record["binding_digest"]:
        raise ApprovalProblem("APPROVAL_RECORD_TAMPERED", "승인 기록의 digest가 결속 값과 맞지 않습니다.")
    issued = _load_ledger(root)["issued"].get(record["approval_id"])
    if not isinstance(issued, dict) or issued.get("binding_digest") != record["binding_digest"]:
        raise ApprovalProblem("APPROVAL_NOT_ISSUED", "이 프로젝트 원장이 발급하지 않은 승인 기록입니다.")
    plan = _read_json(plan_path)
    if not isinstance(plan, dict) or plan.get("plan_id") != plan_id_for(plan) or binding_for(plan) != record["binding"]:
        raise ApprovalProblem("APPROVAL_RECORD_TAMPERED", "승인 뒤 고정된 계획 파일이 바뀌었습니다.")
    try:
        live, notes = _live_plan(
            root,
            subtitle=plan["subtitle"]["path"],
            subtitle_timebase=plan["subtitle"]["timebase"],
            checkpoint_spec=plan.get("checkpoint_spec") or {"output": [], "source": []},
            sequence_name=plan["sequence_name"],
        )
    except HandoffError as exc:
        raise ApprovalProblem("APPROVAL_STALE", f"현재 프로젝트에서 계획을 다시 만들 수 없습니다: {exc}", ["operation_fingerprint"]) from exc
    current = binding_for(live)
    approved = record["binding"]
    changed: list[str] = []
    if approved["plan_id"] != current["plan_id"]:
        changed.append("plan_id")
    if (approved["project_id"], approved["sequence_id"]) != (current["project_id"], current["sequence_id"]):
        changed.append("target")
    for key in ("input_fingerprint", "operation_fingerprint"):
        if approved[key] != current[key]:
            changed.append(key)
    if changed:
        detail = (" " + " / ".join(notes)) if notes else ""
        raise ApprovalProblem(
            "APPROVAL_STALE",
            "승인 뒤 바뀐 항목이 있습니다: " + ", ".join(changed) + "." + detail + " 미리보기를 다시 확인하고 새로 승인하세요.",
            changed,
        )
    return record, plan, notes


# ---------------------------------------------------------------------------
# bundle


def _expected_tracks(plan: dict[str, Any]) -> list[dict[str, Any]]:
    enabled = set(plan["output_audio_global_stream_indexes"])
    tracks: list[dict[str, Any]] = [{"track": "V1", "source": "video"}]
    for stream in sorted(plan["media"].get("audio_streams", []), key=lambda item: item["audio_ordinal"]):
        tracks.append(
            {
                "track": f"A{stream['audio_ordinal'] + 1}",
                "source": "audio",
                "source_audio_ordinal": stream["audio_ordinal"],
                "source_global_index": stream["global_index"],
                "title": stream.get("title"),
                "enabled": stream["global_index"] in enabled,
            }
        )
    return tracks


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _expected_mute_ranges(plan: dict[str, Any], clips: list[TimelineClip], tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    duration = clips[-1].timeline_end_frame
    muted_clips = [(clip.timeline_start_frame, clip.timeline_end_frame) for clip in clips if clip.mute_audio]
    ranges: list[dict[str, Any]] = []
    for track in tracks:
        if track["source"] != "audio":
            continue
        if not track["enabled"]:
            ranges.append({"track": track["track"], "start_frame": 0, "end_frame": duration, "reason": "track_disabled"})
            continue
        for start, end in _merge_ranges(muted_clips):
            ranges.append({"track": track["track"], "start_frame": start, "end_frame": end, "reason": "clip_muted"})
    return ranges


def _expected_checkpoints(
    plan: dict[str, Any],
    clips: list[TimelineClip],
    cues: list[dict[str, Any]],
    fps: FrameRate,
) -> list[dict[str, Any]]:
    results = []
    for point in plan["checkpoints"]:
        frame = int(point["output_frame"])
        clip_index, source_frame = output_frame_to_source(clips, frame)
        active = next((cue for cue in cues if cue["output_start_frame"] <= frame < cue["output_end_frame"]), None)
        if active is None:
            active = next((cue for cue in cues if cue["output_start_frame"] >= frame), None)
        results.append(
            {
                **point,
                "output_timecode": frames_to_timecode(frame, fps),
                "clip_index": clip_index + 1,
                "video": {"source_frame": source_frame, "source_timecode": frames_to_timecode(source_frame, fps)},
                "audio": {"source_frame": source_frame, "muted": clips[clip_index].mute_audio},
                "subtitle": (
                    None
                    if active is None
                    else {
                        "cue_index": active["index"],
                        "text": active["text"],
                        "output_start_frame": active["output_start_frame"],
                        "output_end_frame": active["output_end_frame"],
                        "relation": "active" if active["output_start_frame"] <= frame else "next",
                    }
                ),
            }
        )
    return results


def _missing_media_report(xml_path: Path, plan: dict[str, Any], root: Path) -> dict[str, Any]:
    """Check every file the XML points at, plus the subtitle the SRT came from."""
    entries: list[dict[str, Any]] = []
    tree = ET.parse(xml_path)
    fingerprint = plan["source"].get("fingerprint") if isinstance(plan["source"].get("fingerprint"), dict) else {}
    seen: set[str] = set()
    for node in tree.getroot().iter("pathurl"):
        url = node.text or ""
        if url in seen:
            continue
        seen.add(url)
        parsed = urlparse(url)
        path_text = unquote(parsed.path)
        if parsed.netloc and parsed.netloc != "localhost":
            path_text = "//" + parsed.netloc + path_text
        if os.name == "nt" and len(path_text) > 2 and path_text[0] == "/" and path_text[2] == ":":
            path_text = path_text[1:]
        path = Path(path_text)
        entry: dict[str, Any] = {"role": "source_media", "pathurl": url, "name": path.name}
        if not path.is_file():
            entry.update(status="missing", action="원본을 원래 경로에 두거나 `vea relink`로 다시 연결한 뒤 새로 승인·생성하세요.")
        else:
            stat = path.stat()
            expected_size = fingerprint.get("size_bytes")
            status = "present"
            if isinstance(expected_size, int) and stat.st_size != expected_size:
                status = "changed"
            elif fingerprint.get("sha256"):
                # Same size and mtime do not prove the same content: compare
                # the bytes whenever the approval recorded a SHA-256.
                if _sha256_file(path) != fingerprint.get("sha256"):
                    status = "changed"
            entry["status"] = status
            entry["size_bytes"] = stat.st_size
            if status == "changed":
                entry["action"] = "승인 때와 다른 원본입니다. 원본을 확인하고 `vea relink` 후 새로 승인하세요."
        entries.append(entry)
    if not seen:
        entries.append({"role": "source_media", "pathurl": None, "status": "missing", "action": "XML에 미디어 경로가 없습니다."})
    subtitle_path = root / plan["subtitle"]["path"]
    subtitle_status = "missing"
    if subtitle_path.is_file():
        expected_subtitle = plan["subtitle"].get("sha256")
        subtitle_status = "present" if not expected_subtitle or _sha256_file(subtitle_path) == expected_subtitle else "changed"
    entries.append({"role": "subtitle_input", "path": plan["subtitle"]["path"], "status": subtitle_status})
    missing = [entry for entry in entries if entry["status"] != "present"]
    return {
        "schema_version": 1,
        "kind": "vea_missing_media_report",
        "status": "complete" if not missing else "missing_media",
        "missing_count": len(missing),
        "entries": entries,
    }


def _observation_template(bundle: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "approval_id": bundle["approval_id"],
        "plan_id": bundle["plan_id"],
        "binding_digest": bundle["binding_digest"],
        "environment": {"premiere_version": "", "os": "", "machine": "", "vea_version": __version__},
        "input": {
            "source_identifier": bundle["source_identifier"],
            "xml_sha256": bundle["files"][BUNDLE_FILES["xml"]]["sha256"],
            "srt_sha256": bundle["files"][BUNDLE_FILES["srt"]]["sha256"],
        },
        "checkpoints": [
            {
                "id": point["id"],
                "video_source_frame": None,
                "audio_source_frame": None,
                "subtitle_start_frame": None,
                "subtitle_end_frame": None,
            }
            for point in expected["checkpoints"]
        ],
        "track_order": [
            {key: track[key] for key in ("track", "source", "source_audio_ordinal", "enabled") if key in track}
            for track in expected["track_order"]
        ],
        "mute_ranges": [],
        "reproduction": [],
        "evidence": [],
    }


def _bundle_problem(root: Path, approval_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """Return (manifest, None) for the bundle this project built for ``approval_id``.

    The bundle is checked against the ledger, which lives outside the bundle:
    the approval must have been issued here, the manifest must name the same
    approval, plan and binding digest, and its SHA-256 must equal the one
    recorded when ``build`` created it. A bundle built for another approval and
    copied into this folder therefore fails even though it is internally
    consistent.
    """
    folder = root / BUNDLE_ROOT / approval_id
    issued = _load_ledger(root)["issued"].get(approval_id)
    if not isinstance(issued, dict):
        return None, "이 프로젝트 원장이 발급하지 않은 승인 ID입니다."
    built = issued.get("bundle")
    if not isinstance(built, dict) or not isinstance(built.get("manifest_sha256"), str):
        return None, "원장에 이 승인으로 만든 묶음 기록이 없습니다."
    manifest_path = folder / BUNDLE_MANIFEST
    if not manifest_path.is_file():
        return None, "묶음 manifest가 없습니다."
    if _sha256_file(manifest_path) != built["manifest_sha256"]:
        return None, "묶음 manifest가 원장에 기록된 생성 기록과 다릅니다."
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "묶음 manifest를 읽을 수 없습니다."
    if not isinstance(manifest, dict):
        return None, "묶음 manifest 형식이 올바르지 않습니다."
    if (
        manifest.get("approval_id") != approval_id
        or manifest.get("plan_id") != issued.get("plan_id")
        or manifest.get("binding_digest") != issued.get("binding_digest")
    ):
        return None, "묶음의 승인 ID·계획 ID·결속 digest가 발급 기록과 다릅니다."
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(BUNDLE_FILES.values()):
        return None, "묶음 파일 목록이 올바르지 않습니다."
    for name, record in files.items():
        path = folder / name
        if not path.is_file() or not isinstance(record, dict) or _sha256_file(path) != record.get("sha256"):
            return None, f"묶음 파일이 생성 뒤 바뀌었습니다: {name}"
    return manifest, None


def load_bundle(root: Path, approval_id: str) -> tuple[Path, dict[str, Any]]:
    if not isinstance(approval_id, str) or not _APPROVAL_ID.fullmatch(approval_id):
        raise HandoffError("approval_id 형식이 올바르지 않습니다.")
    manifest, problem = _bundle_problem(root, approval_id)
    if manifest is None:
        raise HandoffError(f"인계 묶음을 믿을 수 없습니다({BUNDLE_ROOT}/{approval_id}): {problem}")
    return root / BUNDLE_ROOT / approval_id, manifest


def _record_bundle_state(root: Path, approval_id: str, manifest_sha256: str, state: str) -> None:
    """Pin the bundle manifest hash in the ledger. Caller holds the ledger lock."""
    ledger = _load_ledger(root)
    entry = ledger["issued"].get(approval_id)
    if not isinstance(entry, dict):
        raise ApprovalProblem("APPROVAL_NOT_ISSUED", "이 프로젝트 원장이 발급하지 않은 승인 기록입니다.")
    previous = entry.get("bundle") if isinstance(entry.get("bundle"), dict) else {}
    bundle = {
        "folder": f"{BUNDLE_ROOT}/{approval_id}",
        "manifest_sha256": manifest_sha256,
        "state": state,
        "recorded_at": previous.get("recorded_at") if previous.get("manifest_sha256") == manifest_sha256 else None,
    }
    bundle["recorded_at"] = bundle["recorded_at"] or datetime.now(timezone.utc).isoformat()
    if state == "published":
        bundle["published_at"] = datetime.now(timezone.utc).isoformat()
    entry["bundle"] = bundle
    atomic_write_json(root / LEDGER_FILE, ledger)


def _reuse_bundle(root: Path, approval_id: str, record: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Reuse the existing folder for this approval. Caller holds the ledger lock."""
    target = root / BUNDLE_ROOT / approval_id
    manifest, problem = _bundle_problem(root, approval_id)
    if manifest is None:
        raise HandoffError(
            f"{BUNDLE_ROOT}/{approval_id}이 이미 있지만 생성 기록과 다릅니다({problem}). "
            "덮어쓰지 않았습니다. 새로 승인해 다른 묶음을 만드세요."
        )
    if manifest["plan_id"] != plan["plan_id"] or manifest["binding_digest"] != record["binding_digest"]:
        raise HandoffError(f"{BUNDLE_ROOT}/{approval_id}은 현재 승인과 다른 계획의 묶음입니다. 덮어쓰지 않았습니다.")
    issued = _load_ledger(root)["issued"][approval_id]
    if issued["bundle"].get("state") != "published":
        # A previous run published the folder but stopped before marking it.
        _record_bundle_state(root, approval_id, issued["bundle"]["manifest_sha256"], "published")
    return manifest


def build_bundle(
    project_dir: str | Path,
    *,
    expected_approval_id: str | None = None,
    expected_plan_id: str | None = None,
) -> dict[str, Any]:
    """Write ``06_HANDOFF/premiere/<approval_id>/`` from the approved plan.

    ``expected_approval_id`` / ``expected_plan_id`` (optional) name the approval
    and plan the caller showed the user. They are compared with the approval in
    effect right after it is checked and before anything is written, so a
    caller holding a replaced approval gets ``APPROVAL_MISMATCH`` and no bundle
    folder is created or touched.
    """
    root = Path(project_dir).expanduser().resolve()
    record, plan, _ = check_approval(root)
    approval_id = record["approval_id"]
    expected = {key: value for key, value in (("approval_id", expected_approval_id), ("plan_id", expected_plan_id))
                if value is not None}
    current = {"approval_id": approval_id, "plan_id": record["binding"]["plan_id"]}
    if any(value != current[key] for key, value in expected.items()):
        raise ApprovalMismatch(expected, current)
    target = root / BUNDLE_ROOT / approval_id
    if target.exists():
        with _ledger_lock(root):
            manifest = _reuse_bundle(root, approval_id, record, plan)
        # Reuse never trusts the earlier media check: look at the source now.
        current = _missing_media_report(target / BUNDLE_FILES["xml"], plan, root)
        return _result(root, target, manifest, current, reused=True)

    fps = FrameRate.parse(Fraction(plan["fps"]["numerator"], plan["fps"]["denominator"]))
    clips = [_clip_from_dict(item) for item in plan["clips"]]
    media = _media_from_dict(plan["media"])
    subtitle_path = root / plan["subtitle"]["path"]
    # Read the subtitle once, check those bytes against the approved hash and
    # build everything from the same bytes, so a file swapped (and restored)
    # between the approval check and here cannot reach the output.
    try:
        subtitle_bytes = subtitle_path.read_bytes()
    except OSError as exc:
        raise ApprovalProblem("APPROVAL_STALE", f"자막 파일을 읽을 수 없습니다: {plan['subtitle']['path']}", ["input_fingerprint"]) from exc
    if hashlib.sha256(subtitle_bytes).hexdigest() != plan["subtitle"]["sha256"]:
        raise ApprovalProblem(
            "APPROVAL_STALE",
            f"자막 파일이 승인 때와 다릅니다: {plan['subtitle']['path']}. 미리보기를 다시 확인하고 새로 승인하세요.",
            ["input_fingerprint"],
        )
    try:
        # Same newline handling as reading the file in text mode.
        subtitle_text = subtitle_bytes.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise HandoffError(f"자막 파일이 UTF-8이 아닙니다: {plan['subtitle']['path']}") from exc
    segments = parse_srt(subtitle_text, plan["subtitle"]["path"])
    cues, dropped = map_subtitles(segments, clips, fps, plan["subtitle"]["timebase"])
    if not cues:
        raise HandoffError("컷 이후 시간축에 남는 자막이 없습니다. 자막 시간 기준(--srt-timebase)을 확인하세요.")
    tracks = _expected_tracks(plan)
    expected = {
        "schema_version": 1,
        "kind": "vea_premiere_expected_checks",
        "tolerance_frames": plan["tolerance_frames"],
        "fps": plan["fps"],
        "sequence_duration_frames": clips[-1].timeline_end_frame,
        "checkpoints": _expected_checkpoints(plan, clips, cues, fps),
        "track_order": tracks,
        "mute_ranges": _expected_mute_ranges(plan, clips, tracks),
    }
    time_map = {
        "schema_version": 1,
        "kind": "vea_source_output_time_map",
        "plan_id": plan["plan_id"],
        "approval_id": approval_id,
        "fps": plan["fps"],
        "source_duration_frames": plan["source"]["duration_frames"],
        "sequence_duration_frames": clips[-1].timeline_end_frame,
        "segments": [
            {
                "clip_index": index,
                "ordering": clip.ordering,
                "label": clip.label,
                "source_in_frame": clip.source_in_frame,
                "source_out_frame": clip.source_out_frame,
                "output_start_frame": clip.timeline_start_frame,
                "output_end_frame": clip.timeline_end_frame,
                "source_in_timecode": frames_to_timecode(clip.source_in_frame, fps),
                "source_out_timecode": frames_to_timecode(clip.source_out_frame, fps),
                "output_start_timecode": frames_to_timecode(clip.timeline_start_frame, fps),
                "output_end_timecode": frames_to_timecode(clip.timeline_end_frame, fps),
                "source_in_seconds": str(frames_to_seconds(clip.source_in_frame, fps)),
                "source_out_seconds": str(frames_to_seconds(clip.source_out_frame, fps)),
                "output_start_seconds": str(frames_to_seconds(clip.timeline_start_frame, fps)),
                "output_end_seconds": str(frames_to_seconds(clip.timeline_end_frame, fps)),
                "mute_audio": clip.mute_audio,
                "preserve": clip.preserve,
            }
            for index, clip in enumerate(clips, 1)
        ],
        "removed_source_ranges": removed_source_ranges(clips, plan["source"]["duration_frames"]),
        "subtitles": {
            "input": plan["subtitle"],
            "cue_count": len(cues),
            "cues": cues,
            "dropped": dropped,
        },
    }

    parent = root / BUNDLE_ROOT
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{approval_id}.", suffix=".tmp", dir=parent))
    try:
        export_fcp7_xml(
            staging / BUNDLE_FILES["xml"],
            media,
            clips,
            fps,
            sequence_name=plan["sequence_name"],
            enabled_audio_global_indexes=set(plan["output_audio_global_stream_indexes"]),
        )
        write_srt(
            [
                SubtitleSegment(
                    start=float(Fraction(cue["output_start_seconds"])),
                    end=float(Fraction(cue["output_end_seconds"])),
                    text=cue["text"],
                )
                for cue in cues
            ],
            staging / BUNDLE_FILES["srt"],
        )
        atomic_write_json(staging / BUNDLE_FILES["time_map"], time_map)
        missing = _missing_media_report(staging / BUNDLE_FILES["xml"], plan, root)
        atomic_write_json(staging / BUNDLE_FILES["missing_media"], missing)
        atomic_write_json(staging / BUNDLE_FILES["expected_checks"], expected)
        fingerprint = plan["source"].get("fingerprint") if isinstance(plan["source"].get("fingerprint"), dict) else {}
        source_identifier = (
            f"sha256:{fingerprint['sha256']}" if fingerprint.get("sha256") else f"size:{fingerprint.get('size_bytes')}"
        )
        files = {
            name: _file_record(staging / name)
            for key, name in BUNDLE_FILES.items()
            if key != "observation_template"
        }
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "kind": "vea_premiere_handoff_bundle",
            "status": "ready" if missing["status"] == "complete" else "needs_relink",
            "approval_id": approval_id,
            "plan_id": plan["plan_id"],
            "binding_digest": record["binding_digest"],
            "project_id": plan["project_id"],
            "sequence_name": plan["sequence_name"],
            "source_identifier": source_identifier,
            "subtitle_timebase": plan["subtitle"]["timebase"],
            "cue_count": len(cues),
            "dropped_cue_count": len(dropped),
            "clip_count": len(clips),
            "missing_media_count": missing["missing_count"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "vea_version": __version__,
            "files": files,
        }
        template = _observation_template(manifest, expected)
        atomic_write_json(staging / BUNDLE_FILES["observation_template"], template)
        manifest["files"][BUNDLE_FILES["observation_template"]] = _file_record(staging / BUNDLE_FILES["observation_template"])
        atomic_write_json(staging / BUNDLE_MANIFEST, manifest)
        manifest_sha256 = _sha256_file(staging / BUNDLE_MANIFEST)
        with _ledger_lock(root):
            if target.exists():
                # Another build of the same approval published first.
                shutil.rmtree(staging, ignore_errors=True)
                manifest = _reuse_bundle(root, approval_id, record, plan)
                reused = True
            else:
                # Pin the hash before publishing: if the process stops right
                # after the rename, a retry with the same approval finds a
                # folder that matches the ledger and reuses it.
                _record_bundle_state(root, approval_id, manifest_sha256, "pending")
                os.rename(staging, target)
                reused = False
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if not reused:
        # Best effort only: the pending record already identifies the folder.
        try:
            with _ledger_lock(root):
                _record_bundle_state(root, approval_id, manifest_sha256, "published")
        except (OSError, HandoffError):
            pass
        return _result(root, target, manifest, missing, reused=False)
    current = _missing_media_report(target / BUNDLE_FILES["xml"], plan, root)
    return _result(root, target, manifest, current, reused=True)


def _result(root: Path, folder: Path, manifest: dict[str, Any], media_check: dict[str, Any], *, reused: bool) -> dict[str, Any]:
    """Build result; ``status`` reflects the media check made in this run."""
    status = "ready" if media_check["status"] == "complete" else "needs_relink"
    atomic_write_json(root / MEDIA_CHECK_REPORT, {**media_check, "bundle": f"{BUNDLE_ROOT}/{manifest['approval_id']}",
                                                  "checked_at": datetime.now(timezone.utc).isoformat()})
    return {"folder": folder, "manifest": manifest, "reused": reused, "status": status, "media_check": media_check}


# ---------------------------------------------------------------------------
# observation and verification


def _is_frame(value: Any) -> bool:
    """Non-negative JSON integer; like Draft 2020-12, ``2.0`` counts as an integer."""
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return value.is_integer() and value >= 0
    return isinstance(value, int) and value >= 0


def _non_empty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


OBSERVATION_FIELDS = (
    "schema_version",
    "approval_id",
    "plan_id",
    "binding_digest",
    "environment",
    "input",
    "checkpoints",
    "track_order",
    "mute_ranges",
    "reproduction",
    "evidence",
)


def validate_observation(observation: Any) -> list[str]:
    """Structural rules of premiere-handoff-observation-v1 (schema kept in step by tests)."""
    if not isinstance(observation, dict):
        return ["observation must be a JSON object"]
    errors = [f"missing required field: {key}" for key in OBSERVATION_FIELDS if key not in observation]
    if "schema_version" in observation and observation["schema_version"] != 1:
        errors.append("schema_version must be 1")
    if "approval_id" in observation and not (
        isinstance(observation["approval_id"], str) and _APPROVAL_ID.fullmatch(observation["approval_id"])
    ):
        errors.append("approval_id must match ^[A-Za-z0-9._-]{1,128}$")
    if "plan_id" in observation and not _non_empty(observation["plan_id"]):
        errors.append("plan_id must be a non-empty string")
    if "binding_digest" in observation and not (
        isinstance(observation["binding_digest"], str) and _SHA256_FINGERPRINT.fullmatch(observation["binding_digest"])
    ):
        errors.append("binding_digest must look like sha256:<64 hex>")
    environment = observation.get("environment")
    if "environment" in observation:
        if not isinstance(environment, dict):
            errors.append("environment must be an object")
        else:
            for key in ("premiere_version", "os", "vea_version"):
                if not _non_empty(environment.get(key)):
                    errors.append(f"environment.{key} must be a non-empty string")
    source = observation.get("input")
    if "input" in observation:
        if not isinstance(source, dict):
            errors.append("input must be an object")
        else:
            if not _non_empty(source.get("source_identifier")):
                errors.append("input.source_identifier must be a non-empty string")
            for key in ("xml_sha256", "srt_sha256"):
                if not (isinstance(source.get(key), str) and _SHA256.fullmatch(source[key])):
                    errors.append(f"input.{key} must be 64 lowercase hex characters")
    checkpoints = observation.get("checkpoints")
    if "checkpoints" in observation:
        if not isinstance(checkpoints, list) or not checkpoints:
            errors.append("checkpoints must be a non-empty array")
        else:
            for index, point in enumerate(checkpoints):
                if not isinstance(point, dict):
                    errors.append(f"checkpoints[{index}] must be an object")
                    continue
                if not _non_empty(point.get("id")):
                    errors.append(f"checkpoints[{index}].id must be a non-empty string")
                for key in ("video_source_frame", "audio_source_frame"):
                    if not _is_frame(point.get(key)):
                        errors.append(f"checkpoints[{index}].{key} must be a non-negative integer")
                for key in ("subtitle_start_frame", "subtitle_end_frame"):
                    if key not in point or not (point[key] is None or _is_frame(point[key])):
                        errors.append(f"checkpoints[{index}].{key} must be a non-negative integer or null")
    tracks = observation.get("track_order")
    if "track_order" in observation:
        if not isinstance(tracks, list) or not tracks:
            errors.append("track_order must be a non-empty array")
        else:
            for index, track in enumerate(tracks):
                if not isinstance(track, dict) or not _non_empty(track.get("track")) or track.get("source") not in {"video", "audio"}:
                    errors.append(f"track_order[{index}] needs track and source (video|audio)")
                elif track["source"] == "audio" and (
                    not _is_frame(track.get("source_audio_ordinal")) or not isinstance(track.get("enabled"), bool)
                ):
                    errors.append(f"track_order[{index}] audio tracks need source_audio_ordinal and enabled")
    ranges = observation.get("mute_ranges")
    if "mute_ranges" in observation:
        if not isinstance(ranges, list):
            errors.append("mute_ranges must be an array")
        else:
            for index, item in enumerate(ranges):
                if (
                    not isinstance(item, dict)
                    or not _non_empty(item.get("track"))
                    or not _is_frame(item.get("start_frame"))
                    or not _is_frame(item.get("end_frame"))
                    or item["end_frame"] <= item["start_frame"]
                ):
                    errors.append(f"mute_ranges[{index}] needs track and start_frame < end_frame")
    reproduction = observation.get("reproduction")
    if "reproduction" in observation and (
        not isinstance(reproduction, list) or not reproduction or not all(_non_empty(step) for step in reproduction)
    ):
        errors.append("reproduction must be a non-empty array of steps")
    evidence = observation.get("evidence")
    if "evidence" in observation:
        if not isinstance(evidence, list) or not evidence:
            errors.append("evidence must be a non-empty array")
        else:
            for index, item in enumerate(evidence):
                if not isinstance(item, dict) or not _non_empty(item.get("label")) or not _non_empty(item.get("link")):
                    errors.append(f"evidence[{index}] needs label and link")
    return errors


def _frame_error(expected: int, observed: int) -> int:
    return abs(int(observed) - int(expected))


def match_mute_ranges(
    expected: list[dict[str, Any]],
    observed: list[dict[str, Any]],
    tolerance: int,
) -> dict[int, int]:
    """Maximum one-to-one matching ``expected index → observed index``.

    Two ranges may pair when they are on the same track and both boundaries are
    within ``tolerance`` frames. A maximum bipartite matching (augmenting paths)
    makes the verdict independent of the order of either array.
    """
    candidates: dict[int, list[int]] = {}
    for left, item in enumerate(expected):
        candidates[left] = sorted(
            (
                right
                for right, seen in enumerate(observed)
                if seen["track"] == item["track"]
                and _frame_error(item["start_frame"], seen["start_frame"]) <= tolerance
                and _frame_error(item["end_frame"], seen["end_frame"]) <= tolerance
            ),
            key=lambda right: (observed[right]["start_frame"], observed[right]["end_frame"], right),
        )
    owner: dict[int, int] = {}

    def assign(left: int, visited: set[int]) -> bool:
        for right in candidates[left]:
            if right in visited:
                continue
            visited.add(right)
            if right not in owner or assign(owner[right], visited):
                owner[right] = left
                return True
        return False

    order = sorted(range(len(expected)), key=lambda left: (expected[left]["track"], expected[left]["start_frame"], expected[left]["end_frame"]))
    for left in order:
        assign(left, set())
    return {left: right for right, left in owner.items()}


def compare_observation(expected: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    """Compare a well-formed observation with the bundle's expected checks."""
    tolerance = int(expected.get("tolerance_frames", MAX_FRAME_ERROR))
    observed_points = {point["id"]: point for point in observation["checkpoints"]}
    checkpoint_results = []
    failures: list[str] = []
    for point in expected["checkpoints"]:
        seen = observed_points.get(point["id"])
        result: dict[str, Any] = {"id": point["id"], "output_frame": point["output_frame"], "expected": {
            "video_source_frame": point["video"]["source_frame"],
            "audio_source_frame": point["audio"]["source_frame"],
            "subtitle_start_frame": point["subtitle"]["output_start_frame"] if point["subtitle"] else None,
            "subtitle_end_frame": point["subtitle"]["output_end_frame"] if point["subtitle"] else None,
        }}
        if seen is None:
            result.update(observed=None, passed=False, problems=["관측값 없음"])
            failures.append(f"{point['id']}: 관측값 없음")
            checkpoint_results.append(result)
            continue
        problems: list[str] = []
        errors: dict[str, int | None] = {
            "video": _frame_error(point["video"]["source_frame"], seen["video_source_frame"]),
            "audio": _frame_error(point["audio"]["source_frame"], seen["audio_source_frame"]),
            "subtitle": None,
        }
        subtitle = point["subtitle"]
        if subtitle is None:
            if seen["subtitle_start_frame"] is not None or seen["subtitle_end_frame"] is not None:
                problems.append("자막이 없어야 하는데 관측됨")
        elif seen["subtitle_start_frame"] is None or seen["subtitle_end_frame"] is None:
            problems.append("자막 시작·끝 프레임 관측값 없음")
        else:
            errors["subtitle"] = max(
                _frame_error(subtitle["output_start_frame"], seen["subtitle_start_frame"]),
                _frame_error(subtitle["output_end_frame"], seen["subtitle_end_frame"]),
            )
        for kind, value in errors.items():
            if value is not None and value > tolerance:
                problems.append(f"{kind} 오차 {value}프레임 > 허용 {tolerance}프레임")
        result.update(
            observed={key: seen.get(key) for key in result["expected"]},
            frame_error=errors,
            passed=not problems,
            problems=problems,
        )
        failures.extend(f"{point['id']}: {problem}" for problem in problems)
        checkpoint_results.append(result)
    extra = sorted(set(observed_points) - {point["id"] for point in expected["checkpoints"]})

    def track_key(track: dict[str, Any]) -> tuple[Any, ...]:
        if track.get("source") == "audio":
            return (track.get("track"), "audio", track.get("source_audio_ordinal"), track.get("enabled"))
        return (track.get("track"), track.get("source"))

    expected_tracks = [track_key(track) for track in expected["track_order"]]
    observed_tracks = [track_key(track) for track in observation["track_order"]]
    track_ok = expected_tracks == observed_tracks
    if not track_ok:
        failures.append("트랙 순서 또는 활성 상태가 원본 순서와 다름")

    pairs = match_mute_ranges(expected["mute_ranges"], observation["mute_ranges"], tolerance)
    observed_ranges = list(observation["mute_ranges"])
    used = set(pairs.values())
    unmatched = [seen for index, seen in enumerate(observed_ranges) if index not in used]
    mute_results = []
    for index, item in enumerate(expected["mute_ranges"]):
        match = observed_ranges[pairs[index]] if index in pairs else None
        mute_results.append({"expected": item, "observed": match, "passed": match is not None})
        if match is None:
            failures.append(f"음소거 범위 {item['track']} {item['start_frame']}–{item['end_frame']} 관측 안 됨")
    for seen in unmatched:
        failures.append(f"예상 밖 음소거 범위 {seen['track']} {seen['start_frame']}–{seen['end_frame']}")
    return {
        "tolerance_frames": tolerance,
        "checkpoints": checkpoint_results,
        "unexpected_checkpoint_ids": extra,
        "track_order": {"expected": expected["track_order"], "observed": observation["track_order"], "passed": track_ok},
        "mute_ranges": {"results": mute_results, "unexpected": unmatched, "passed": not unmatched and all(r["passed"] for r in mute_results)},
        "failures": failures,
        "passed": not failures,
    }


def verify_observation(project_dir: str | Path, observation_path: str | Path) -> dict[str, Any]:
    root = Path(project_dir).expanduser().resolve()
    observation = _read_json(Path(observation_path).expanduser())
    problems = validate_observation(observation)
    report: dict[str, Any] = {
        "schema_version": 1,
        "kind": "vea_premiere_handoff_verification",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "verifier": {"vea_version": __version__, "os": platform.system(), "python": platform.python_version()},
        "scope": "Premiere 실기 관측 기록과 엔진 기대값의 대조. 실제 Premiere 동작은 관측 기록의 출처로만 확인합니다.",
    }
    if problems:
        report.update(status="invalid_observation", problems=problems)
        _write_report(root, report)
        return report
    try:
        folder, manifest = load_bundle(root, observation["approval_id"])
    except HandoffError as exc:
        report.update(status="invalid_observation", problems=[str(exc)])
        _write_report(root, report)
        return report
    identity: list[str] = []
    if observation["plan_id"] != manifest["plan_id"]:
        identity.append("plan_id가 인계 묶음과 다름")
    if observation["binding_digest"] != manifest["binding_digest"]:
        identity.append("binding_digest가 인계 묶음과 다름")
    if observation["input"]["xml_sha256"] != manifest["files"][BUNDLE_FILES["xml"]]["sha256"]:
        identity.append("가져온 XML의 sha256이 인계 묶음 XML과 다름")
    if observation["input"]["srt_sha256"] != manifest["files"][BUNDLE_FILES["srt"]]["sha256"]:
        identity.append("가져온 SRT의 sha256이 인계 묶음 SRT와 다름")
    if observation["input"]["source_identifier"] != manifest["source_identifier"]:
        identity.append("원본 식별자가 인계 묶음과 다름")
    expected = _read_json(folder / BUNDLE_FILES["expected_checks"])
    comparison = compare_observation(expected, observation)
    passed = comparison["passed"] and not identity
    report.update(
        status="verified" if passed else "failed",
        approval_id=manifest["approval_id"],
        plan_id=manifest["plan_id"],
        bundle=f"{BUNDLE_ROOT}/{manifest['approval_id']}",
        environment=observation["environment"],
        input=observation["input"],
        identity_problems=identity,
        comparison=comparison,
        reproduction=observation["reproduction"],
        evidence=observation["evidence"],
    )
    _write_report(root, report)
    return report


def _write_report(root: Path, report: dict[str, Any]) -> None:
    atomic_write_json(root / REPORT_JSON, report)
    lines = [
        "# Premiere 인계 실기 대조 결과 (R5)",
        "",
        f"- 상태: `{report['status']}`",
        f"- 확인 시각: {report['checked_at']}",
        f"- 검증기: vea {report['verifier']['vea_version']} / {report['verifier']['os']}",
    ]
    if report.get("approval_id"):
        lines += [f"- 승인 ID: `{report['approval_id']}`", f"- 계획 ID: `{report['plan_id']}`", f"- 인계 묶음: `{report['bundle']}`"]
    if report.get("environment"):
        environment = report["environment"]
        lines.append(
            f"- 환경: Premiere {environment.get('premiere_version')} / {environment.get('os')} / vea {environment.get('vea_version')}"
        )
    for problem in report.get("problems", []):
        lines.append(f"- 관측 기록 문제: {problem}")
    for problem in report.get("identity_problems", []):
        lines.append(f"- 입력 식별 문제: {problem}")
    comparison = report.get("comparison")
    if comparison:
        lines += ["", f"## 검사점 (허용 오차 {comparison['tolerance_frames']}프레임)", "", "| 검사점 | 기대(영상/음성/자막) | 관측 | 오차 | 판정 |", "| --- | --- | --- | --- | --- |"]
        for item in comparison["checkpoints"]:
            exp = item["expected"]
            obs = item.get("observed") or {}
            err = item.get("frame_error") or {}
            lines.append(
                f"| {item['id']} | {exp['video_source_frame']}/{exp['audio_source_frame']}/"
                f"{exp['subtitle_start_frame']}–{exp['subtitle_end_frame']} | "
                f"{obs.get('video_source_frame')}/{obs.get('audio_source_frame')}/"
                f"{obs.get('subtitle_start_frame')}–{obs.get('subtitle_end_frame')} | "
                f"{err.get('video')}/{err.get('audio')}/{err.get('subtitle')} | {'PASS' if item['passed'] else 'FAIL'} |"
            )
        lines += [
            "",
            f"- 트랙 순서: {'PASS' if comparison['track_order']['passed'] else 'FAIL'}",
            f"- 음소거 범위: {'PASS' if comparison['mute_ranges']['passed'] else 'FAIL'}",
        ]
        for failure in comparison["failures"]:
            lines.append(f"- 실패: {failure}")
    if report.get("reproduction"):
        lines += ["", "## 재현 절차", ""] + [f"{index}. {step}" for index, step in enumerate(report["reproduction"], 1)]
    if report.get("evidence"):
        lines += ["", "## 증거", ""] + [f"- {item['label']}: {item['link']}" for item in report["evidence"]]
    atomic_write_text(root / REPORT_MD, "\n".join(lines) + "\n")
