from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import __version__
from .output_guard import guard_output_suffix, guard_outputs, snapshot_roughcut, transcript_sources
from .config import SUPPORTED_PROFILES, ConfigResult, check_transcription_value
from .config import load_config as load_layered_config
from .audio import build_voice_roughcut
from .benchmark import benchmark_media, write_benchmark_report
from .cfr import cfr_sidecar_path, create_cfr_proxy
from .timeline_ir import TimelineExportError, export_timeline_ir
from . import client_profile as client_profiles
from .checkpoint import Checkpoint, atomic_write_json, atomic_write_text, canonical_hash, file_fingerprint
from .disk_space import (
    disk_space_message,
    disk_space_report,
    estimate_prepare_space,
    estimate_transcription_scratch,
)
from .environment import collect_environment, select_transcription_device
from .glossary import revert_glossary_corrections
from .instruction_parser import blocking_edits, parse_instructions
from .media import (
    AudioStream,
    MediaInfo,
    OFFLINE_MEDIA_PROTOCOL_WHITELIST,
    audio_preview_paths,
    make_audio_previews,
    preflight_media_streams,
    probe_media,
    require_binary,
)
from .models import EditDecision, FrameRate, InstructionSet, TimelineClip
from .package import finalize_handoff, premiere_verification_status, refresh_codex_handoff_report, write_cuts_csv, _has_verified_premiere_subtitles
from .premiere import export_fcp7_xml, export_video_only_source_xml
from . import premiere_handoff
from . import diagnostics as diagnostics_export
from . import distribution_build
from . import licensing
from . import recovery
from . import sample_project
from . import setup_check
from .paths import normalize_path, same_path
from .project import find_existing_projects, initialize_project, safe_project_name
from .relink import relink_project
from .relink_recovery import relink_recovery
from .subtitles import (
    SubtitleSegment,
    detect_silence_intervals,
    make_silence_tail_preview,
    read_srt,
    safe_transcript_name,
    validate_subtitles,
    write_srt,
    write_transcript_artifacts,
)
from .timecode import format_srt_timestamp, frames_to_seconds
from .timeline import TimelineError, build_timeline, make_edit_map
from .runtime_settings import (
    ResolvedTranscription,
    requested_backend,
    resolve_transcription_settings,
    transcription_backend_status,
    transcription_value_diagnostics,
)
from .transcriber import transcribe_project
from .transcription_backends import all_backend_availability, backend_availability, check_backend_name
from .validation import ValidationIssue, validate_manifest_assets, validate_project, write_validation_report
from .workspace import (
    WorkspaceError,
    create_workspace_manifest,
    resolve_workspace,
)
from .silence_split import analyze_caption_gaps, apply_instruction_guards, read_whisper_json, write_candidate_artifacts
from .versioning import (
    PROJECT_STAGES,
    create_version_snapshot,
    now_kst,
    refresh_project_versions,
    register_project_version,
    verify_project_versions,
    version_filename,
)


def _json_read(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _load_config_result(
    config_path: str | Path | None,
    project_dir: Path | None = None,
    profile: str | None = None,
) -> ConfigResult:
    project_config = project_dir / "config.toml" if project_dir and (project_dir / "config.toml").is_file() else None
    return load_layered_config(project_config_path=project_config, explicit_path=config_path, profile=profile)


def _load_config(
    config_path: str | Path | None,
    project_dir: Path | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    return _load_config_result(config_path, project_dir, profile).values


def _constraint_adjustment_lines(result: ConfigResult) -> list[str]:
    lines: list[str] = []
    for constraint in result.active_constraints:
        for item in constraint.adjustments:
            lines.append(
                f"호스트 제약 {constraint.name} 적용: {item['key']} {item['before']!r} → {item['after']!r} "
                f"({item['replaced_origin'] or '기본값'} 값을 낮춤)"
            )
    return lines


def _format_memory(value: Any) -> str:
    return f"{int(value) / 1024**3:.1f} GiB" if isinstance(value, int) else "확인 불가"


def _code_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _command_config_status(args: argparse.Namespace) -> int:
    project_dir = Path(args.project_dir).expanduser().resolve() if getattr(args, "project_dir", None) else None
    result = _load_config_result(args.config, project_dir, getattr(args, "profile", None))
    report: dict[str, Any] = {"status": "valid", "sources": list(result.sources), "sections": sorted(result.values)}
    if not getattr(args, "resolved", False):
        if args.json:
            print(json.dumps(report, ensure_ascii=True, indent=2))
        else:
            print("VEA 설정 레이어: " + (" → ".join(result.sources) if result.sources else "기본값만 적용"))
            print("설정 섹션: " + (", ".join(report["sections"]) if report["sections"] else "없음"))
            for constraint in result.active_constraints:
                print(f"호스트 제약 적용: {constraint.name} ({constraint.reason}). 자세한 값은 --resolved")
        # stdout keeps its historical shape; problems go to stderr so they are
        # never silently dropped. --resolved turns errors into exit code 2.
        for item in transcription_value_diagnostics(result):
            label = "오류" if item["severity"] == "error" else "경고"
            print(f"{label}[{item['code']}]: {item['message']}", file=sys.stderr)
        return 0

    resolved = resolve_transcription_settings(result, select_device=select_transcription_device)
    selected_profile = next((item.split(":", 1)[1] for item in result.sources if item.startswith("profile:")), None)
    report.update(
        {
            "status": "invalid" if resolved.errors else "valid",
            "profile": selected_profile,
            "host": dict(result.host),
            "host_constraints": [item.to_dict() for item in result.host_constraints],
            "transcription": resolved.to_dict(),
            "backend": transcription_backend_status(resolved.backend),
            "warnings": list(resolved.warnings),
            "errors": list(resolved.errors),
            "diagnostics": [dict(item) for item in resolved.diagnostics],
        }
    )
    if resolved.backend is not None and not report["backend"]["installed"]:
        message = f"{resolved.backend}가 설치되지 않아 이 호스트에서는 전사를 실행할 수 없습니다"
        report["warnings"].append(message)
        report["diagnostics"].append(
            {"severity": "warning", "code": "backend_not_installed", "key": None, "message": message}
        )
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        _print_resolved_status(report, resolved)
    return 2 if resolved.errors else 0


def _print_resolved_status(report: dict[str, Any], resolved: ResolvedTranscription) -> None:
    print("VEA 설정 레이어: " + (" → ".join(report["sources"]) if report["sources"] else "기본값만 적용"))
    print(f"실행 프로필: {report['profile'] or '없음'}")
    host = report["host"]
    print(f"호스트: {host.get('config')} | 전체 메모리 {_format_memory(host.get('total_memory_bytes'))}")
    for constraint in report["host_constraints"]:
        state = "적용" if constraint["active"] else "미적용"
        print(f"호스트 제약 {constraint['name']}: {state} ({constraint['reason']})")
        for item in constraint["adjustments"]:
            print(
                f"  {item['key']}: {item['before']!r} → {item['after']!r} "
                f"({item['replaced_origin'] or '기본값'} 값을 낮춤)"
            )
    values = resolved.to_dict()
    origins = values.pop("origins")
    print("전사 설정 (값 ← 출처):")
    for key in ("backend", "model", "fallback_models", "language", "beam_size", "chunk_seconds", "word_timestamps", "cpu_fallback", "glossary_file"):
        print(f"  {key} = {values[key]!r} ← {origins.get(key)}")
    device = values["device"] or "선택 실패"
    print(f"  device = {values['requested_device']} → {device} ← {origins.get('device')}")
    if values["compute_type"] is None:
        print(f"  compute_type = {values['requested_compute_type']} → 결정 불가 ← {origins.get('compute_type')}")
    else:
        compute = values["compute_type"]
        if values["effective_compute_type"] != compute:
            compute = f"{compute} (실행 시 {values['effective_compute_type']})"
        print(f"  compute_type = {values['requested_compute_type']} → {compute} ← {origins.get('compute_type')}")
    backend = report["backend"]
    if backend["name"] is not None:
        state = f"설치됨, {backend['version'] or 'version unknown'}" if backend["installed"] else "설치되지 않음"
        print(f"전사 backend: {backend['name']} ({state}). {backend['note']}")
    for message in report["warnings"]:
        print(f"경고: {message}")
    for message in report["errors"]:
        print(f"오류: {message}")


def _command_workspace_resolve(args: argparse.Namespace) -> int:
    config = _load_config(args.config, profile=getattr(args, "profile", None))
    resolution = resolve_workspace(
        config=config,
        explicit_root=args.root,
        code_root=_code_root(),
    )
    report = resolution.to_dict()
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        print(f"워크스페이스 ID: {report['workspace_id']}")
        print(f"프로젝트 루트: {report['projects_root']}")
        print(f"탐색 방식: {report['source']}")
        print(f"프로젝트 루트 존재: {'예' if report['projects_root_exists'] else '아니요'}")
    return 0


def _command_workspace_init(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    try:
        root.relative_to(_code_root().resolve())
    except ValueError:
        pass
    else:
        raise ValueError("워크스페이스 manifest를 VEA 코드 저장소 안에 만들 수 없습니다.")
    preview = {
        "workspace_root": str(root),
        "manifest_path": str(root / ".vea-workspace.json"),
        "workspace_id": args.workspace_id,
        "workspace_type": "video_projects",
        "projects_relative_path": args.projects_path,
    }
    if not args.apply:
        preview["status"] = "dry_run"
        print(json.dumps(preview, ensure_ascii=True, indent=2))
        return 0
    path = create_workspace_manifest(
        root,
        workspace_id=args.workspace_id,
        projects_relative_path=args.projects_path,
    )
    preview["status"] = "created"
    preview["manifest_path"] = str(path)
    print(json.dumps(preview, ensure_ascii=True, indent=2))
    return 0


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


def _clips_from_map(data: dict[str, Any]) -> list[TimelineClip]:
    clips: list[TimelineClip] = []
    for item in data.get("clips", []):
        clips.append(
            TimelineClip(
                source_file=item["source_file"],
                source_in_frame=int(item["source_in_frame"]),
                source_out_frame=int(item["source_out_frame"]),
                timeline_start_frame=int(item["timeline_start_frame"]),
                timeline_end_frame=int(item["timeline_end_frame"]),
                source_in_seconds=Fraction(item["source_in_seconds"]),
                source_out_seconds=Fraction(item["source_out_seconds"]),
                label=item.get("label", ""),
                notes=item.get("notes", ""),
                ordering=int(item.get("ordering", 0)),
                mute_audio=bool(item.get("mute_audio", False)),
                preserve=item.get("preserve") is True,
            )
        )
    return clips


def _parse_fps(value: str | None, media: MediaInfo) -> FrameRate:
    if value:
        return FrameRate.parse(value)
    rate = media.video.get("frame_rate") if media.video else None
    if not rate:
        raise ValueError("영상 FPS를 확인할 수 없습니다. --fps로 시퀀스 FPS를 지정하세요.")
    return FrameRate.parse(rate)


def _load_cfr_conversion_map(source: Path, project_dir: Path | None = None) -> dict[str, Any] | None:
    candidates = [cfr_sidecar_path(source)]
    if project_dir is not None:
        candidates.append(project_dir / "03_ANALYSIS" / "cfr_time_map.json")
    sidecar = next((path for path in candidates if path.is_file()), None)
    if sidecar is None:
        return None
    data = _json_read(sidecar)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError(f"CFR 시간 매핑 sidecar 형식이 지원되지 않습니다: {sidecar}")
    recorded = data.get("proxy_fingerprint") or {}
    current = source.stat()
    if recorded.get("size_bytes") != current.st_size or recorded.get("mtime_ns") != current.st_mtime_ns:
        raise ValueError("CFR proxy가 sidecar 생성 후 변경되었습니다. 원본에서 다시 변환하세요.")
    return data


def _run_disk_preflight(
    project_dir: Path,
    stage_name: str,
    components: dict[str, int],
) -> dict[str, Any]:
    report = disk_space_report(project_dir, components)
    report_path = project_dir / "10_REPORTS" / f"{stage_name}-disk-preflight.json"
    atomic_write_json(report_path, report)
    checkpoint = Checkpoint(project_dir)
    signature = canonical_hash({"stage": stage_name, "components": components})
    checkpoint.start(f"{stage_name}_disk_preflight", signature, [report_path])
    print(disk_space_message(report))
    if not report["sufficient"]:
        message = (
            "사용 가능한 공간이 예상 산출물과 512 MiB 보존 여유보다 적습니다. "
            "다른 볼륨을 선택하거나 공간을 확보한 뒤 다시 실행하세요."
        )
        checkpoint.fail(f"{stage_name}_disk_preflight", RuntimeError(message), status="needs_review")
        raise RuntimeError(message)
    checkpoint.complete(f"{stage_name}_disk_preflight", report)
    return report


def _run_media_preflight(
    project_dir: Path,
    media: MediaInfo,
    source_fingerprint: dict[str, Any],
    checkpoint: Checkpoint,
) -> list[dict[str, Any]]:
    report_path = project_dir / "03_ANALYSIS" / "media_preflight.json"
    signature = canonical_hash({"source": source_fingerprint, "preflight": "ffmpeg-sample-v1"})
    if checkpoint.cached("media_preflight", signature, [report_path]):
        try:
            report = _json_read(report_path)
            diagnostics = report.get("diagnostics")
            if report.get("source_fingerprint") == source_fingerprint and isinstance(diagnostics, list):
                if not any(item.get("severity") == "error" for item in diagnostics if isinstance(item, dict)):
                    media.diagnostics = diagnostics
                    return diagnostics
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            pass
    checkpoint.start("media_preflight", signature, [report_path])
    diagnostics = preflight_media_streams(media)
    atomic_write_json(
        report_path,
        {"schema_version": 1, "source_fingerprint": source_fingerprint, "diagnostics": diagnostics},
    )
    checkpoint.complete("media_preflight", {"diagnostic_count": len(diagnostics)})
    return diagnostics


def _write_text(path: Path, value: str) -> None:
    atomic_write_text(path, value)


def _command_inspect(args: argparse.Namespace) -> int:
    media = probe_media(args.source)
    preflight_media_streams(media)
    _print_media_summary(media)
    if args.previews:
        paths = make_audio_previews(media, args.previews)
        print(f"미리듣기 파일 {len(paths)}개 생성: {Path(args.previews).resolve()}")
    print(f"원본: {media.path}")
    print(f"길이: {media.duration:.3f}초 | 용량: {media.size_bytes:,}바이트 | 포맷: {media.format_name}")
    if args.output:
        atomic_write_json(args.output, media.to_dict())
    return 0


def _print_media_summary(media: MediaInfo) -> None:
    if media.video:
        video = media.video
        print(
            f"영상 스트림 {video.get('global_index')} | {video.get('codec') or '코덱 미상'} | "
            f"{video.get('width') or '?'}x{video.get('height') or '?'} | "
            f"FPS {video.get('frame_rate') or '확인 불가'} | VFR 의심 {bool(video.get('is_vfr_heuristic'))}"
        )
    else:
        print("영상 스트림이 없습니다.")
    print(f"오디오 스트림 {len(media.audio_streams)}개:")
    for stream in media.audio_streams:
        print(
            f"  오디오 순번 {stream.audio_ordinal} | 전체 스트림 인덱스 {stream.global_index} | "
            f"{stream.codec} | {stream.channels or '?'}ch | {stream.sample_rate or '?'}Hz | "
            f"이름={stream.title or '(없음)'} | 후보={stream.candidate} | 시작={stream.start_time:.3f}s"
        )
    for diagnostic in media.diagnostics:
        label = "오류" if diagnostic.get("severity") == "error" else "안내"
        print(f"{label} [{diagnostic.get('code')}]: {diagnostic.get('message')}")


def _cfr_proxy_file_name(source: Path, rate: FrameRate | None = None) -> str:
    rate_label = f"{rate.value.numerator}-{rate.value.denominator}" if rate else "source-fps"
    return f"{source.stem}_cfr_{rate_label}.mp4"


def _vfr_guidance_message(source: Path, sequence_rate: FrameRate | None = None) -> str:
    """Explain the CFR recovery path using only options the real parser accepts."""
    proxy_name = _cfr_proxy_file_name(source, sequence_rate)
    return (
        "원본은 VFR일 가능성이 있어 프레임 단위 XML 생성을 보류했습니다. "
        "먼저 `vea cfr-proxy SOURCE --project-dir PROJECT`를 실행하세요"
        "(FPS를 고정하려면 `vea cfr-proxy SOURCE --project-dir PROJECT --fps 30000/1001`처럼 지정). "
        f"변환본은 `PROJECT/01_SOURCE/{proxy_name}`에 저장됩니다"
        "(--fps를 지정하면 source-fps 대신 분자-분모, 예: 30000-1001). "
        "그다음 `vea prepare --source PROXY --project-dir PROJECT --instructions-file INSTRUCTIONS_FILE`로 "
        "그 변환본을 PROXY 자리에 넣어 다시 실행하세요. 변환기는 source 시간→CFR 프레임 매핑을 함께 기록합니다."
        + (
            f" 이 프로젝트 요청에 시퀀스 FPS {sequence_rate.value}가 기록돼 있어 --fps 없이 실행하면 cfr-proxy가 그 FPS를 씁니다."
            if sequence_rate
            else ""
        )
    )


def _command_cfr_proxy(args: argparse.Namespace) -> int:
    source = Path(normalize_path(args.source))
    project_dir = Path(args.project_dir).expanduser().resolve()
    metadata_path = project_dir / "project.json"
    metadata = _json_read(metadata_path) if metadata_path.is_file() else None
    request_path = project_dir / "02_INSTRUCTIONS" / "request.json"
    fps_rule = "user_fps"
    if args.fps is None and metadata and request_path.is_file():
        # `prepare --fps` (or project.sequence_fps) is stored in request.json;
        # a proxy at any other rate would make the next prepare fail.
        requested_fps = _json_read(request_path).get("fps")
        if requested_fps:
            args.fps = str(requested_fps)
            fps_rule = "project_request_fps"
            print(f"프로젝트 요청의 시퀀스 FPS {FrameRate.parse(args.fps).value}로 CFR proxy를 만듭니다.")
    rate = FrameRate.parse(args.fps) if args.fps else None
    output = project_dir / "01_SOURCE" / _cfr_proxy_file_name(source, rate)
    if metadata:
        recorded_source = metadata.get("source_file")
        if not recorded_source or not same_path(recorded_source, source):
            raise ValueError("기존 VEA 프로젝트의 원본과 CFR 변환 입력이 다릅니다.")
        if (project_dir / "04_ROUGHCUT" / "roughcut.xml").exists() or (project_dir / "04_ROUGHCUT" / "edit_map.json").exists():
            raise ValueError("러프컷 산출물이 이미 있어 기존 프로젝트 원본을 CFR proxy로 바꾸지 않았습니다.")
    result = create_cfr_proxy(source, output_path=output, fps=args.fps, fps_rule=fps_rule)
    if metadata:
        previous_fingerprint = metadata.get("source_fingerprint") or {}
        proxy_fingerprint = file_fingerprint(result["proxy"], full_hash=bool(previous_fingerprint.get("sha256")))
        metadata["source_file"] = str(result["proxy"])
        metadata["source_fingerprint"] = proxy_fingerprint
        metadata["cfr_conversion"] = {
            "map_file": "03_ANALYSIS/cfr_time_map.json",
            "fps": result["mapping"]["fps"],
            "source_time_to_proxy_frame": result["mapping"]["source_time_to_proxy_frame"],
        }
        atomic_write_json(metadata_path, metadata)
        request_path = project_dir / "02_INSTRUCTIONS" / "request.json"
        if request_path.is_file():
            request = _json_read(request_path)
            request["source"] = str(result["proxy"])
            request["conversion_map_file"] = "03_ANALYSIS/cfr_time_map.json"
            atomic_write_json(request_path, request)
    print(f"CFR proxy: {result['proxy']}")
    selection = result["mapping"].get("fps_selection") or {}
    chosen = result["mapping"]["fps"]
    if selection.get("mode") == "auto":
        print(
            f"출력 FPS {chosen['numerator']}/{chosen['denominator']}을 자동 선택했습니다"
            f"(규칙 {selection.get('rule')}, 원본 평균 {selection.get('source_avg_frame_rate')}, "
            f"r_frame_rate {selection.get('source_r_frame_rate')}). 다른 시퀀스 FPS가 필요하면 --fps로 지정하세요."
        )
    print(f"시간 매핑: {result['sidecar']}")
    print(f"매핑 식: {result['mapping']['source_time_to_proxy_frame']['formula']}")
    return 0


def _command_benchmark(args: argparse.Namespace) -> int:
    result = benchmark_media(args.source, sample_seconds=args.seconds)
    report_path = Path(args.project_dir).expanduser().resolve() / "10_REPORTS" / "benchmark.json"
    path = write_benchmark_report(report_path, result)
    print(f"벤치마크 리포트: {path}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _command_parse(args: argparse.Namespace) -> int:
    text = Path(args.file).read_text(encoding="utf-8-sig") if args.file else args.text
    fps = FrameRate.parse(args.fps) if args.fps else None
    duration = Fraction(args.duration) if args.duration else None
    result = parse_instructions(text, source_file=args.source, fps=fps, duration=duration)
    atomic_write_json(args.output, result.to_dict())
    print(f"편집 지시 {len(result.edits)}개를 기록했습니다: {Path(args.output).resolve()}")
    print(f"해석 상태: {result.interpretation_status} | 검증 상태: {result.validation_status}")
    for issue in result.issues:
        print(f"- 확인 필요: {issue}")
    return 0


def _command_tracks(args: argparse.Namespace) -> int:
    media = probe_media(args.source)
    preflight_media_streams(media)
    _print_media_summary(media)
    print(f"track_signature: {canonical_hash([stream.to_dict() for stream in media.audio_streams])}")
    if args.preview_dir:
        paths = make_audio_previews(
            media,
            args.preview_dir,
            sample_positions=tuple(float(value) for value in args.positions.split(",") if value.strip()) if args.positions else None,
            preview_seconds=args.preview_seconds,
        )
        print(f"청취 후 선택할 미리듣기 파일: {Path(args.preview_dir).resolve()} ({len(paths)}개)")
    return 0


def _command_select_audio(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    tracks_path = root / "03_ANALYSIS" / "tracks.json"
    if not tracks_path.is_file():
        raise FileNotFoundError("프로젝트 트랙 정보가 없습니다. 먼저 vea prepare 또는 vea inspect를 실행하세요.")
    data = _json_read(tracks_path)
    allowed = {int(item["global_index"]) for item in data["audio_streams"]}
    has_legacy = getattr(args, "streams", None) is not None
    transcribe_value = getattr(args, "transcribe_streams", None)
    output_value = getattr(args, "output_streams", None)
    if has_legacy and (transcribe_value is not None or output_value is not None):
        raise ValueError("기존 --streams와 --transcribe-streams/--output-streams를 함께 쓸 수 없습니다.")
    if not has_legacy and transcribe_value is None and output_value is None:
        raise ValueError("--streams 또는 --transcribe-streams/--output-streams 중 하나를 지정하세요.")
    if has_legacy:
        transcribe = _parse_stream_list(args.streams)
        output = list(transcribe)
        fallback_used = True
    else:
        transcribe = _parse_stream_list(transcribe_value) if transcribe_value is not None else []
        output = _parse_stream_list(output_value) if output_value is not None else []
        fallback_used = False
    _validate_stream_indexes(transcribe, allowed, "전사")
    _validate_stream_indexes(output, allowed, "출력")
    selection = {
        "schema_version": 1,
        "transcribe_global_stream_indexes": transcribe,
        "output_global_stream_indexes": output,
        "track_signature": canonical_hash(data["audio_streams"]),
        "source_fingerprint": data.get("source_fingerprint") or {},
        "selected_by_user": True,
        "legacy_fallback_used": fallback_used,
    }
    _persist_audio_selection(root, selection)
    print(f"전사 대상 스트림: {transcribe}")
    print(f"Premiere 출력 스트림: {output}")
    print(f"기록 위치: {root / '03_ANALYSIS' / 'voice_selection.json'}")
    return 0


PENDING_VOICE_SELECTION = Path("03_ANALYSIS") / "pending_voice_selection.json"


def _parse_stream_list(value: str) -> list[int]:
    if value is None:
        return []
    return [int(item.strip()) for item in value.split(",") if item.strip()]


def _validate_stream_indexes(selected: list[int], allowed: set[int], purpose: str) -> None:
    if len(selected) != len(set(selected)):
        raise ValueError(f"{purpose} 대상 오디오 스트림 인덱스가 중복되었습니다: {selected}")
    missing = sorted(set(selected) - allowed)
    if missing:
        raise ValueError(
            f"{purpose} 대상으로 선택한 오디오 인덱스가 원본에 없습니다: {missing}. "
            f"사용 가능한 전체 오디오 인덱스: {sorted(allowed)}. `vea tracks SOURCE --preview-dir DIR`로 미리 듣고 다시 선택하세요."
        )


def _record_pending_voice_selection(
    root: Path,
    source: Path,
    media: MediaInfo,
    transcribe_value: str,
    output_value: str | None = None,
) -> dict[str, list[int]]:
    """Keep audio choices made on a VFR original until its CFR proxy exists.

    The VFR original is blocked before any stem is written, and the CFR proxy
    has different stream fingerprints, so both choices are recorded by audio
    ordinal and re-mapped onto the proxy's streams by the next prepare.
    """
    transcribe = _parse_stream_list(transcribe_value)
    output = _parse_stream_list(output_value) if output_value is not None else list(transcribe)
    by_index = {stream.global_index: stream for stream in media.audio_streams}
    _validate_stream_indexes(transcribe, set(by_index), "전사")
    _validate_stream_indexes(output, set(by_index), "출력")
    if not transcribe and not output:
        return {"transcribe_global_stream_indexes": [], "output_global_stream_indexes": []}
    atomic_write_json(
        root / PENDING_VOICE_SELECTION,
        {
            "schema_version": 1,
            "reason": "vfr_source_waiting_for_cfr_proxy",
            "source_path": str(source),
            # Full content hash: size and mtime alone can match a different file.
            "source_fingerprint": file_fingerprint(source, full_hash=True),
            "audio_stream_count": len(media.audio_streams),
            "selected_global_stream_indexes": transcribe,
            "selected_audio_ordinals": [by_index[index].audio_ordinal for index in transcribe],
            "transcribe_global_stream_indexes": transcribe,
            "transcribe_audio_ordinals": [by_index[index].audio_ordinal for index in transcribe],
            "output_global_stream_indexes": output,
            "output_audio_ordinals": [by_index[index].audio_ordinal for index in output],
            "selected_by_user": True,
        },
    )
    return {
        "transcribe_global_stream_indexes": transcribe,
        "output_global_stream_indexes": output,
    }


def _same_stat_fingerprint(left: Any, right: Any) -> bool:
    keys = ("size_bytes", "mtime_ns")
    return (
        isinstance(left, dict)
        and isinstance(right, dict)
        and all(left.get(key) is not None and left.get(key) == right.get(key) for key in keys)
    )


def _pending_selection_mismatch(pending: dict[str, Any], cfr_conversion: dict[str, Any]) -> str | None:
    """Explain why a recorded voice choice does not belong to this proxy's original.

    The choice carries over only when the proxy was converted from the very
    file the voice was chosen on: same path, unchanged size and mtime since
    both records, and the same full SHA-256 content hash both when the voice
    was chosen and when the proxy was converted.
    """
    recorded_path = pending.get("source_path")
    converted_path = cfr_conversion.get("source_path")
    if not recorded_path or not converted_path or not same_path(recorded_path, converted_path):
        return "CFR proxy의 원본 경로가 보이스를 고른 원본 경로와 다릅니다"
    recorded = pending.get("source_fingerprint")
    if not isinstance(recorded, dict) or not recorded.get("sha256"):
        return "보류된 보이스 선택에 원본 콘텐츠 해시가 없습니다"
    converted = cfr_conversion.get("source_fingerprint")
    if not isinstance(converted, dict) or not converted.get("sha256"):
        # Older sidecars only kept size and mtime: the original could have been
        # swapped during conversion and restored afterwards without notice.
        return "CFR 변환 기록에 변환에 쓴 원본 콘텐츠 해시가 없습니다"
    if converted.get("sha256") != recorded.get("sha256"):
        return "CFR proxy를 만든 원본 내용이 보이스를 고른 원본과 다릅니다"
    original = Path(converted_path)
    if not original.is_file():
        return "보이스를 고른 원본 파일을 찾을 수 없어 내용을 확인하지 못했습니다"
    current = file_fingerprint(original, full_hash=True)
    if not _same_stat_fingerprint(current, cfr_conversion.get("source_fingerprint")):
        return "CFR proxy를 만든 뒤 원본이 바뀌었습니다"
    if not _same_stat_fingerprint(current, recorded) or current.get("sha256") != recorded.get("sha256"):
        return "CFR proxy의 원본 내용이 보이스를 고른 원본과 다릅니다"
    return None


def _carry_pending_audio_selection(
    root: Path,
    media: MediaInfo,
    cfr_conversion: dict[str, Any],
) -> dict[str, list[int]] | None:
    """Map independent VFR audio choices onto the matching CFR proxy streams."""
    path = root / PENDING_VOICE_SELECTION
    if not path.is_file():
        return None
    pending = _json_read(path)
    if not isinstance(pending, dict) or pending.get("schema_version") != 1:
        print("보류된 보이스 선택 기록 형식이 맞지 않아 이어서 쓰지 않았습니다. 트랙을 다시 선택하세요.")
        return None
    mismatch = _pending_selection_mismatch(pending, cfr_conversion)
    if mismatch:
        print(f"{mismatch}. 이전 보이스 선택을 이어서 쓰지 않았습니다. 트랙을 다시 선택하세요.")
        return None
    if pending.get("audio_stream_count") != len(media.audio_streams):
        print("CFR proxy의 오디오 스트림 수가 원본과 달라 이전 보이스 선택을 이어서 쓰지 않았습니다. 트랙을 다시 선택하세요.")
        return None
    by_ordinal = {stream.audio_ordinal: stream.global_index for stream in media.audio_streams}
    transcribe_ordinals = [
        int(value)
        for value in pending.get("transcribe_audio_ordinals", pending.get("selected_audio_ordinals", []))
    ]
    output_ordinals = [int(value) for value in pending.get("output_audio_ordinals", transcribe_ordinals)]
    if any(ordinal not in by_ordinal for ordinal in transcribe_ordinals + output_ordinals):
        print("보류된 오디오 선택의 순번이 proxy에 없어 이어서 쓰지 않았습니다. 트랙을 다시 선택하세요.")
        return None
    transcribe = [by_ordinal[ordinal] for ordinal in transcribe_ordinals]
    output = [by_ordinal[ordinal] for ordinal in output_ordinals]
    print(
        f"VFR 원본 선택(전사 오디오 순번 {transcribe_ordinals}, 출력 오디오 순번 {output_ordinals})을 "
        f"CFR proxy 전체 스트림(전사 {transcribe}, 출력 {output})로 이어서 사용합니다."
    )
    return {
        "transcribe_global_stream_indexes": transcribe,
        "output_global_stream_indexes": output,
    }


def _carry_pending_voice_selection(root: Path, media: MediaInfo, cfr_conversion: dict[str, Any]) -> str | None:
    """Compatibility wrapper for callers expecting the legacy single voice list."""
    selection = _carry_pending_audio_selection(root, media, cfr_conversion)
    if selection is None:
        return None
    return ",".join(str(value) for value in selection["transcribe_global_stream_indexes"])


def _persist_audio_selection(root: Path, selection: dict[str, Any]) -> None:
    """Write the current split choice to project metadata and its legacy path."""
    target = root / "03_ANALYSIS" / "voice_selection.json"
    atomic_write_json(target, selection)
    project_path = root / "project.json"
    if project_path.is_file():
        metadata = _json_read(project_path)
        metadata["audio_selection"] = selection
        atomic_write_json(project_path, metadata)


def _audio_output_fingerprint(path: str | Path) -> dict[str, int]:
    stat = Path(path).stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}


_SELECTION_SIDES = ("transcribe", "output")


def _selection_sources(record: dict[str, Any]) -> dict[str, Any]:
    """Per-side origin of a saved selection: a client profile identity or ``None`` (person/config)."""
    by_side = record.get("selected_from_by_side")
    if isinstance(by_side, dict):
        return {side: by_side.get(side) if isinstance(by_side.get(side), dict) else None for side in _SELECTION_SIDES}
    # Earlier R4 records kept one origin for both sides.
    legacy = record.get("selected_from")
    return {side: legacy if isinstance(legacy, dict) else None for side in _SELECTION_SIDES}


def _read_saved_audio_selection(
    root: Path,
    media: MediaInfo,
    tracks: dict[str, Any],
    profile_identity: dict[str, Any] | None = None,
    *,
    check_profile: bool = False,
) -> dict[str, Any] | None:
    selection_path = root / "03_ANALYSIS" / "voice_selection.json"
    voice_tracks_path = root / "05_AUDIO" / "voice_tracks.json"
    record_path = selection_path if selection_path.is_file() else voice_tracks_path
    if not record_path.is_file():
        return None
    record = _json_read(record_path)
    sources = _selection_sources(record)
    # Sides that were left undecided (for example cleared by a profile change
    # with no rule to replace them). They differ from a side a person emptied
    # on purpose: a later client profile may still fill them.
    raw_unresolved = record.get("unresolved_sides")
    unresolved_sides = [
        side for side in _SELECTION_SIDES if isinstance(raw_unresolved, list) and side in raw_unresolved
    ]
    dropped_sides: list[str] = []
    open_sides: list[str] = []
    if check_profile:
        # R4: a side (transcribe or output) that came from a client profile's
        # track rule belongs to that profile version. Another (or no) profile
        # re-derives it, so a channel's track choice never leaks into the next
        # channel. Sides a person chose explicitly are kept.
        current = {"kind": "client_profile", **profile_identity} if profile_identity else None
        dropped_sides = [
            side
            for side, source in sources.items()
            if isinstance(source, dict) and source.get("kind") == "client_profile" and source != current
        ]
        open_sides = [side for side in _SELECTION_SIDES if side in dropped_sides or side in unresolved_sides]
        if len(open_sides) == len(_SELECTION_SIDES):
            return None
    if record.get("track_signature") != canonical_hash(tracks["audio_streams"]):
        raise ValueError("오디오 구성이 바뀌어 이전 오디오 선택을 재사용할 수 없습니다. 트랙을 다시 듣고 선택하세요.")
    if record.get("source_fingerprint") != tracks.get("source_fingerprint"):
        raise ValueError("원본 파일이 바뀌어 이전 오디오 선택을 재사용할 수 없습니다. 트랙을 다시 듣고 선택하세요.")
    transcribe_values = record.get("transcribe_global_stream_indexes")
    output_values = record.get("output_global_stream_indexes")
    legacy = transcribe_values is None and output_values is None
    if legacy:
        # Older projects used one list for both the voice roughcut and XML enablement.
        selected = [int(value) for value in record.get("selected_global_stream_indexes", [])]
        transcribe = list(selected)
        output = list(selected)
    else:
        transcribe = [int(value) for value in transcribe_values or []]
        output = [int(value) for value in output_values or []]
    if "transcribe" in open_sides:
        transcribe = []
    if "output" in open_sides:
        output = []
    allowed = {item.global_index for item in media.audio_streams}
    _validate_stream_indexes(transcribe, allowed, "전사")
    _validate_stream_indexes(output, allowed, "출력")
    return {
        "transcribe_global_stream_indexes": transcribe,
        "output_global_stream_indexes": output,
        "track_signature": record["track_signature"],
        "source_fingerprint": record["source_fingerprint"],
        "selected_by_user": bool(record.get("selected_by_user", True)),
        "legacy_fallback_used": bool(record.get("legacy_fallback_used", False) or legacy),
        "sources": {side: (None if side in dropped_sides else sources[side]) for side in _SELECTION_SIDES},
        "dropped_sides": dropped_sides,
        "open_sides": open_sides,
        "unresolved_sides": unresolved_sides,
    }


def _resolve_audio_selection(
    root: Path,
    media: MediaInfo,
    *,
    legacy_override: str | None = None,
    transcribe_override: str | None = None,
    output_override: str | None = None,
    configured_streams: list[int] | None = None,
    configured_signature: str | None = None,
    profile_record: dict[str, Any] | None = None,
    apply_client_profile: bool = False,
) -> dict[str, Any]:
    """Resolve the transcribe/output audio choice.

    ``apply_client_profile`` is set by ``prepare`` only: it applies the
    profile track rule (R4) and drops a saved selection that came from a
    different client profile version.
    """
    tracks = _json_read(root / "03_ANALYSIS" / "tracks.json")
    replace_both = legacy_override is not None or (
        transcribe_override is not None and output_override is not None
    )
    profile_identity = client_profiles.identity(profile_record) if profile_record else None
    saved = (
        None
        if replace_both
        else _read_saved_audio_selection(root, media, tracks, profile_identity, check_profile=apply_client_profile)
    )
    selection_path = root / "03_ANALYSIS" / "voice_selection.json"
    stale_profile_selection = bool(
        apply_client_profile
        and not replace_both
        and (
            (saved is not None and saved["dropped_sides"])
            or (
                saved is None
                and selection_path.is_file()
                and any(_selection_sources(_json_read(selection_path)).values())
            )
        )
    )
    sources: dict[str, Any] = dict(saved["sources"]) if saved else {side: None for side in _SELECTION_SIDES}
    # Sides with no usable saved value: a client profile may fill them.
    open_sides = set(saved["open_sides"]) if saved else set(_SELECTION_SIDES)
    # Outside prepare the undecided marker is carried forward unchanged.
    carried_unresolved = set(saved["unresolved_sides"]) if saved and not apply_client_profile else set()
    track_rule_status = "saved_selection" if saved else "not_applied"
    transcribe = list(saved["transcribe_global_stream_indexes"]) if saved else []
    output = list(saved["output_global_stream_indexes"]) if saved else []
    fallback_used = bool(saved and saved["legacy_fallback_used"])
    selected_by_user = bool(saved and saved["selected_by_user"])

    if legacy_override is not None and (transcribe_override is not None or output_override is not None):
        raise ValueError("기존 --audio-streams와 --transcribe-streams/--output-streams를 함께 쓸 수 없습니다.")
    if legacy_override is not None:
        transcribe = _parse_stream_list(legacy_override)
        output = list(transcribe)
        fallback_used = True
        selected_by_user = True
        sources = {side: None for side in _SELECTION_SIDES}
        open_sides = set()
        carried_unresolved = set()
        track_rule_status = "explicit_selection"
    else:
        # Overriding one side leaves the other side's origin untouched.
        if transcribe_override is not None:
            transcribe = _parse_stream_list(transcribe_override)
            selected_by_user = True
            sources["transcribe"] = None
            open_sides.discard("transcribe")
            carried_unresolved.discard("transcribe")
            track_rule_status = "explicit_selection"
        if output_override is not None:
            output = _parse_stream_list(output_override)
            selected_by_user = True
            sources["output"] = None
            open_sides.discard("output")
            carried_unresolved.discard("output")
            track_rule_status = "explicit_selection"

    current_signature = canonical_hash(tracks["audio_streams"])
    no_override = legacy_override is None and transcribe_override is None and output_override is None
    filled_sides: set[str] = set()
    if open_sides and apply_client_profile and profile_record is not None:
        # R4: a client profile fills every side without a saved or explicit
        # choice, and replaces the configured default selection.
        rule = profile_record["settings"]["audio_track_rule"]
        label = f"{profile_record['profile_id']}@{profile_record['version']}"
        if rule is None:
            if track_rule_status != "explicit_selection":
                track_rule_status = "not_set"
        elif rule["track_signature"] == current_signature:
            profile_source = {"kind": "client_profile", **(profile_identity or {})}
            filled_sides = set(open_sides)
            if "transcribe" in open_sides:
                transcribe = list(rule["transcribe_stream_indexes"])
                sources["transcribe"] = profile_source
            if "output" in open_sides:
                output = list(rule["output_stream_indexes"])
                sources["output"] = profile_source
            selected_by_user = True
            track_rule_status = "applied"
            print(
                f"클라이언트 프로필 {label}의 트랙 선택 규칙을 적용했습니다"
                f"({', '.join('전사' if side == 'transcribe' else '출력' for side in _SELECTION_SIDES if side in open_sides)}): "
                f"전사 {transcribe}, 출력 {output}"
            )
        else:
            track_rule_status = "track_layout_mismatch"
            print(
                f"새 원본의 오디오 트랙 구성이 클라이언트 프로필 {label}에 저장된 구성과 달라 트랙 선택 규칙을 적용하지 않았습니다. "
                "미리듣기 후 vea select-audio로 트랙을 다시 선택하세요."
            )
    elif not saved and no_override:
        if configured_streams and configured_signature == current_signature:
            transcribe = [int(value) for value in configured_streams]
            output = list(transcribe)
            selected_by_user = True
            fallback_used = True
            open_sides = set()
        elif configured_streams:
            print("저장된 녹화 환경의 오디오 구성이 달라 기본 보이스 선택을 적용하지 않았습니다. 트랙을 다시 선택하세요.")

    allowed = {item.global_index for item in media.audio_streams}
    _validate_stream_indexes(transcribe, allowed, "전사")
    _validate_stream_indexes(output, allowed, "출력")
    result: dict[str, Any] = {
        "schema_version": 1,
        "transcribe_global_stream_indexes": transcribe,
        "output_global_stream_indexes": output,
        "track_signature": current_signature,
        "source_fingerprint": tracks.get("source_fingerprint") or {},
        "selected_by_user": selected_by_user,
        "legacy_fallback_used": fallback_used,
    }
    if apply_client_profile:
        unresolved = open_sides - filled_sides
    else:
        unresolved = carried_unresolved
    if unresolved:
        result["unresolved_sides"] = [side for side in _SELECTION_SIDES if side in unresolved]
    if any(sources.values()):
        result["selected_from_by_side"] = sources
        if sources["transcribe"] == sources["output"]:
            result["selected_from"] = sources["transcribe"]
    if apply_client_profile and profile_record is not None:
        result["client_profile_track_rule"] = track_rule_status
    if stale_profile_selection:
        result["replaced_client_profile_selection"] = True
    return result


def _selected_streams(root: Path, media: MediaInfo, override: str | None) -> list[int]:
    """Compatibility helper returning the transcribe stream list."""
    selection = _resolve_audio_selection(root, media, legacy_override=override)
    return list(selection["transcribe_global_stream_indexes"])


def _full_source_audio(root: Path, requested_stream_index: int | None) -> tuple[Path, int]:
    metadata = _json_read(root / "project.json")
    source_value = metadata.get("source_file")
    conversion_map = root / "03_ANALYSIS" / "cfr_time_map.json"
    if conversion_map.is_file():
        mapping = _json_read(conversion_map)
        source_value = mapping.get("source_path") or source_value
    if not source_value:
        raise ValueError("프로젝트의 원본 경로가 없습니다. --audio로 전사할 파일을 지정하세요.")
    source = Path(source_value).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(
            f"전체 원본을 찾지 못했습니다: {source}. 원본 저장 장치를 연결하거나 --audio로 파일을 지정하세요."
        )
    media = probe_media(source, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST)
    available = {stream.global_index for stream in media.audio_streams}
    if requested_stream_index is None:
        selected = _selected_streams(root, media, None)
        if not selected:
            raise ValueError("전체 원본 전사 전에 vea select-audio로 보이스 스트림을 선택하세요.")
        if len(selected) != 1:
            raise ValueError(
                f"선택된 보이스가 여러 개입니다: {selected}. 한 번에 하나씩 --audio-stream-index로 지정하세요."
            )
        requested_stream_index = selected[0]
    if requested_stream_index not in available:
        raise ValueError(
            f"원본에 전체 오디오 스트림 인덱스 {requested_stream_index}가 없습니다. 사용 가능: {sorted(available)}"
        )
    return source, requested_stream_index


def _client_profile_changes(args: argparse.Namespace) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if getattr(args, "settings_json", None):
        loaded = _json_read(args.settings_json)
        if not isinstance(loaded, dict):
            raise client_profiles.ClientProfileError("--settings-json은 설정 섹션 객체여야 합니다.")
        changes.update(loaded)
    if getattr(args, "clear_glossary", False):
        changes["glossary"] = {"terms": [], "corrections": []}
    if getattr(args, "glossary", None):
        changes["glossary"] = client_profiles.glossary_from_file(args.glossary)
    if getattr(args, "clear_track_rule", False):
        changes["audio_track_rule"] = None
    if getattr(args, "track_rule_from", None):
        changes["audio_track_rule"] = client_profiles.track_rule_from_project(args.track_rule_from)
    silence = dict(changes.get("silence") or {})
    if getattr(args, "min_gap", None) is not None:
        silence["min_silence_gap_seconds"] = args.min_gap
    if getattr(args, "subtitle_tail", None) is not None:
        silence["subtitle_tail_seconds"] = args.subtitle_tail
    if silence:
        changes["silence"] = silence
    padding = dict(changes.get("cut_padding") or {})
    if getattr(args, "padding_before", None) is not None:
        padding["before_seconds"] = args.padding_before
    if getattr(args, "padding_after", None) is not None:
        padding["after_seconds"] = args.padding_after
    if padding:
        changes["cut_padding"] = padding
    if getattr(args, "clear_recipe", False):
        changes["recipe"] = None
    if getattr(args, "recipe_id", None) or getattr(args, "recipe_version", None):
        if not (args.recipe_id and args.recipe_version):
            raise client_profiles.ClientProfileError("--recipe-id와 --recipe-version을 함께 지정하세요.")
        changes["recipe"] = {"recipe_id": args.recipe_id, "recipe_version": args.recipe_version}
    return changes


def _print_client_profile(record: dict[str, Any]) -> None:
    settings = record["settings"]
    print(f"프로필: {record['profile_id']}@{record['version']} ({record.get('display_name') or record['profile_id']})")
    print(f"content_hash: {record['content_hash']}")
    if record.get("parent"):
        print(f"이전 버전: {record['parent']['profile_id']}@{record['parent']['version']}")
    if record.get("cloned_from"):
        print(f"복제 원본: {record['cloned_from']['profile_id']}@{record['cloned_from']['version']}")
    glossary = settings["glossary"]
    print(f"용어집: 용어 {len(glossary['terms'])}개, 교정 규칙 {len(glossary['corrections'])}개")
    rule = settings["audio_track_rule"]
    if rule:
        print(
            f"트랙 선택 규칙: 전사 {rule['transcribe_stream_indexes']}, 출력 {rule['output_stream_indexes']} "
            f"(트랙 구성 {rule['track_signature'][:12]})"
        )
    else:
        print("트랙 선택 규칙: 없음(원본마다 선택)")
    silence = settings["silence"]
    print(f"무음 기준: 최소 간격 {silence['min_silence_gap_seconds']}초, 자막 꼬리 {silence['subtitle_tail_seconds']}초")
    padding = settings["cut_padding"]
    print(f"컷 앞뒤 여백: 앞 {padding['before_seconds']}초, 뒤 {padding['after_seconds']}초")
    recipe = settings["recipe"]
    print(f"Recipe: {recipe['recipe_id']}@{recipe['recipe_version']}" if recipe else "Recipe: 없음")
    if record.get("note"):
        print(f"메모: {record['note']}")


def _command_client_profile(args: argparse.Namespace) -> int:
    action = args.client_profile_command
    if action == "status":
        root = Path(args.project_dir).expanduser().resolve()
        record = client_profiles.active_project_profile(root)
        if args.json:
            print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
        elif record is None:
            print("이 프로젝트에는 적용된 클라이언트 프로필이 없습니다.")
        else:
            _print_client_profile(record)
            track_rule = (_json_read(root / "project.json").get("client_profile") or {}).get("track_rule")
            if track_rule:
                print(f"트랙 규칙 적용 결과: {track_rule}")
        return 0
    config = _load_config(getattr(args, "config", None))
    store = Path(args.store).expanduser() if args.store else client_profiles.default_store_dir(config)
    if action == "create":
        record = client_profiles.create_profile(
            store, args.profile_id, _client_profile_changes(args), display_name=args.display_name, note=args.note
        )
    elif action == "update":
        changes = _client_profile_changes(args)
        if not changes:
            raise client_profiles.ClientProfileError("바꿀 설정을 하나 이상 지정하세요.")
        record = client_profiles.update_profile(store, args.profile_id, changes, note=args.note)
    elif action == "clone":
        record = client_profiles.clone_profile(
            store, args.source_ref, args.profile_id, display_name=args.display_name, note=args.note
        )
    elif action == "show":
        record = client_profiles.load_profile(store, args.profile_ref)
    elif action == "history":
        profile_id, _version = client_profiles.parse_ref(args.profile_ref)
        records = client_profiles.history(store, profile_id)
        if args.json:
            print(json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            for item in records:
                print(f"{item['profile_id']}@{item['version']}  {item['created_at']}  {item['content_hash'][:12]}  {item.get('note') or ''}")
        return 0
    elif action == "list":
        rows = client_profiles.list_profiles(store)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            if not rows:
                print(f"저장된 클라이언트 프로필이 없습니다: {store}")
            for row in rows:
                print(f"{row['profile_id']}  최신 v{row['latest_version']}  (버전 {len(row['versions'])}개)")
        return 0
    elif action == "diff":
        left = client_profiles.load_profile(store, args.left_ref)
        right = client_profiles.load_profile(store, args.right_ref)
        differences = client_profiles.diff_settings(left["settings"], right["settings"])
        if args.json:
            print(
                json.dumps(
                    {
                        "left": client_profiles.identity(left),
                        "right": client_profiles.identity(right),
                        "differences": differences,
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        elif not differences:
            print("설정 차이가 없습니다.")
        else:
            for item in differences:
                print(f"{item['key']}: {item['left']!r} → {item['right']!r}")
        return 0
    else:  # pragma: no cover - argparse restricts the choices
        raise ValueError(f"지원하지 않는 client-profile 명령입니다: {action}")
    if args.json:
        print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if action in {"create", "update", "clone"}:
            print(f"저장했습니다: {store / record['profile_id'] / ('v%04d.json' % record['version'])}")
        _print_client_profile(record)
    return 0


def _resolve_prepare_client_profile(
    args: argparse.Namespace,
    project_dir: Path,
    config: dict[str, Any],
    preserve_client_request: bool,
) -> dict[str, Any] | None:
    """Pick the client profile for this run (R4).

    ``--client-profile`` reads the profile store. ``roughcut``/``resume`` reuse
    the project's own snapshot so a later store change cannot alter them. A
    plain ``prepare`` without the option runs without any profile.
    """
    reference = getattr(args, "client_profile", None)
    request_path = project_dir / "02_INSTRUCTIONS" / "request.json"
    previous = _json_read(request_path) if request_path.is_file() else {}
    previous_pointer = previous.get("client_profile") if isinstance(previous, dict) else None
    if reference:
        store = getattr(args, "client_profile_store", None) or client_profiles.default_store_dir(config)
        record = client_profiles.load_profile(store, reference)
    elif preserve_client_request and previous_pointer:
        record = client_profiles.active_project_profile(project_dir)
    else:
        if previous_pointer:
            print(
                f"이전 실행의 클라이언트 프로필 {previous_pointer.get('profile_id')}@{previous_pointer.get('version')}은 "
                "이번 실행에 적용하지 않았습니다. 같은 프로필을 쓰려면 --client-profile을 지정하세요."
            )
        return None
    if record is not None:
        print(
            f"클라이언트 프로필: {record['profile_id']}@{record['version']} "
            f"(content_hash {record['content_hash'][:12]})"
        )
    return record


def _command_prepare(args: argparse.Namespace) -> int:
    source = Path(normalize_path(args.source))
    if not source.is_file():
        raise FileNotFoundError(f"원본 영상이 없습니다: {source}")
    if args.instructions_file:
        instruction_text = Path(args.instructions_file).read_text(encoding="utf-8-sig")
    else:
        instruction_text = args.instructions or ""
    if not instruction_text.strip():
        raise ValueError("--instructions 또는 --instructions-file을 입력하세요.")
    config_source = Path(args.config).expanduser().resolve() if args.config else None
    initial_config = _load_config(config_source, profile=getattr(args, "profile", None))
    workspace_resolution = None
    if args.project_dir:
        project_dir = Path(args.project_dir).expanduser().resolve()
        if getattr(args, "video_workspace_root", None):
            workspace_resolution = resolve_workspace(
                config=initial_config,
                explicit_root=args.video_workspace_root,
                code_root=_code_root(),
            )
            try:
                project_dir.relative_to(workspace_resolution.projects_root)
            except ValueError as exc:
                raise ValueError(
                    "--project-dir은 지정한 영상 워크스페이스의 프로젝트 루트 안이어야 합니다."
                ) from exc
    else:
        try:
            workspace_resolution = resolve_workspace(
                config=initial_config,
                explicit_root=getattr(args, "video_workspace_root", None),
                code_root=_code_root(),
            )
        except WorkspaceError:
            # A caller may name an existing project search root for a resume.
            # It is read-only discovery; a new project still requires a resolved
            # video workspace and is never created in the current directory.
            if not args.search_root:
                raise
        search_root = Path(args.search_root).expanduser().resolve() if args.search_root else (
            workspace_resolution.projects_root if workspace_resolution else None
        )
        existing = find_existing_projects(source, search_root) if search_root else []
        if len(existing) > 1:
            raise ValueError(f"같은 원본을 참조하는 기존 프로젝트가 여러 개입니다. --project-dir로 지정하세요: {existing}")
        if existing:
            project_dir = existing[0]
        elif workspace_resolution:
            project_dir = (workspace_resolution.projects_root / safe_project_name(f"{source.stem}_VEA")).resolve()
        else:
            raise WorkspaceError(
                "새 영상 프로젝트를 만들려면 외장 워크스페이스를 연결하거나 "
                "--video-workspace-root/--project-dir을 명시하세요. 현재 폴더에 대체 프로젝트를 만들지 않았습니다."
            )
    preserve_client_request = bool(getattr(args, "preserve_client_request", False))
    request_instruction_file = getattr(args, "request_instruction_file", None)
    if preserve_client_request:
        if not request_instruction_file:
            raise ValueError("재개 중 원문 요청을 보존하려면 저장된 instruction_file 경로가 필요합니다.")
        instruction_record_path = Path(request_instruction_file)
        if instruction_record_path.is_absolute() or ".." in instruction_record_path.parts:
            raise ValueError("재개용 instruction_file은 프로젝트 내부 상대 경로여야 합니다.")
        if not (project_dir / instruction_record_path).is_file():
            raise FileNotFoundError(f"재개용 지시 파일이 프로젝트에 없습니다: {instruction_record_path}")
    config = _load_config(config_source, project_dir, getattr(args, "profile", None))
    project_config = project_dir / "config.toml"
    project_settings = config.get("project", {})
    audio_settings = config.get("audio", {})
    configured_streams = audio_settings.get("selected_voice_stream_indexes", [])
    configured_signature = audio_settings.get("track_signature")
    profile_record = _resolve_prepare_client_profile(args, project_dir, config, preserve_client_request)
    if args.sample_rate is None:
        args.sample_rate = int(project_settings.get("audio_sample_rate", 48000))
    if args.crossfade_ms is None:
        args.crossfade_ms = int(project_settings.get("audio_crossfade_ms", 5))
    resume_hash_media_policy = getattr(args, "resume_hash_media_policy", None)
    if isinstance(resume_hash_media_policy, bool):
        # Resume the fingerprint policy recorded with the original request. A
        # newer default must not turn a legacy stat fingerprint into a new
        # SHA-256 fingerprint before its saved audio selection is validated.
        if bool(args.hash_media) and not resume_hash_media_policy:
            print("재개는 저장된 입력 지문 정책을 유지합니다. hash_media 전환은 적용하지 않았습니다.")
        args.hash_media = resume_hash_media_policy
    else:
        args.hash_media = bool(args.hash_media or project_settings.get("hash_media", True))
    args.include_source = bool(args.include_source or project_settings.get("copy_source_to_package", False))
    if args.fps is None:
        args.fps = project_settings.get("sequence_fps")
    title = args.title or project_settings.get("title") or source.stem
    metadata = initialize_project(
        project_dir,
        title,
        source,
        workspace_id=workspace_resolution.workspace_id if workspace_resolution else None,
        workspace_root=workspace_resolution.workspace_root if workspace_resolution else None,
    )
    metadata["progress_status"] = "preparing"
    metadata["last_run_at"] = datetime.now(timezone.utc).isoformat()
    metadata["last_run_environment"] = {
        "operating_system": platform.system(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "vea_version": __version__,
    }
    metadata["next_step"] = "검증 리포트와 Codex 인계 자료 확인"
    atomic_write_json(project_dir / "project.json", metadata)
    if config_source and config_source != project_config.resolve():
        # Store a portable snapshot so resume on Windows does not depend on a
        # Mac-only absolute config path.
        _write_text(project_config, config_source.read_text(encoding="utf-8"))
    checkpoint = Checkpoint(project_dir, metadata["project_id"])
    request_record = {
        "source": str(source),
        "title": title,
        "fps": args.fps,
        "include_source": args.include_source,
        "instruction_file": request_instruction_file if preserve_client_request else "02_INSTRUCTIONS/client_request.txt",
        "config_file": "config.toml" if project_config.is_file() else None,
        "hash_media": args.hash_media,
    }
    if profile_record is not None:
        # Snapshot first, then the pointer: request.json never names a
        # profile version the project does not hold.
        request_record["client_profile"] = client_profiles.write_project_snapshot(project_dir, profile_record)
        metadata["client_profile"] = dict(request_record["client_profile"])
    else:
        metadata.pop("client_profile", None)
    atomic_write_json(project_dir / "project.json", metadata)
    atomic_write_json(project_dir / "02_INSTRUCTIONS" / "request.json", request_record)
    if not preserve_client_request:
        _write_text(project_dir / "02_INSTRUCTIONS" / "client_request.txt", instruction_text)

    source_fp = file_fingerprint(source, full_hash=args.hash_media)
    metadata["source_fingerprint"] = source_fp
    atomic_write_json(project_dir / "project.json", metadata)
    probe_signature = canonical_hash({"source": source_fp, "ffprobe": "json-v1"})
    info_path = project_dir / "03_ANALYSIS" / "media_info.json"
    tracks_path = project_dir / "03_ANALYSIS" / "tracks.json"
    media: MediaInfo | None = None
    if checkpoint.cached("media_probe", probe_signature, [info_path, tracks_path]):
        try:
            cached_media = _media_from_dict(_json_read(info_path))
            cached_tracks = _json_read(tracks_path)
            if (
                cached_media.path == str(source)
                and cached_tracks.get("source") == str(source)
                and cached_tracks.get("source_fingerprint") == source_fp
                and cached_tracks.get("audio_streams") == [stream.to_dict() for stream in cached_media.audio_streams]
            ):
                media = cached_media
        except (AttributeError, OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            # A missing or malformed cached probe is recoverable: probe again
            # and replace both analysis files atomically.
            pass
    if media is None:
        checkpoint.start("media_probe", probe_signature, [info_path, tracks_path])
        try:
            media = probe_media(source)
            atomic_write_json(info_path, media.to_dict())
            atomic_write_json(
                tracks_path,
                {
                    "source": media.path,
                    "source_fingerprint": source_fp,
                    "audio_streams": [stream.to_dict() for stream in media.audio_streams],
                    "selection_required": bool(media.audio_streams),
                    "note": "트랙명은 후보 정보이며 보이스 판정이 아닙니다. 미리듣기 후 전체 스트림 인덱스로 선택하세요.",
                },
            )
            checkpoint.complete("media_probe", {"audio_stream_count": len(media.audio_streams), "duration": media.duration})
        except Exception as exc:
            checkpoint.fail("media_probe", exc)
            raise
    assert media is not None

    _run_media_preflight(project_dir, media, source_fp, checkpoint)
    manual_fps = FrameRate.parse(args.fps) if args.fps else None
    tracks_data = {
        "source": media.path,
        "source_fingerprint": source_fp,
        "video": media.video,
        "frame_rate": media.video.get("frame_rate") if media.video else None,
        "is_vfr_heuristic": bool(media.video and media.video.get("is_vfr_heuristic")),
        "audio_streams": [stream.to_dict() for stream in media.audio_streams],
        "selection_required": bool(media.audio_streams),
        "diagnostics": media.diagnostics,
        "note": "트랙명과 후보 분류는 참고 정보이며 전사 대상을 자동 판정하지 않습니다. 미리 듣고 전사/출력 대상을 각각 선택하세요.",
    }
    atomic_write_json(info_path, media.to_dict())
    atomic_write_json(tracks_path, tracks_data)
    checkpoint.complete("media_probe", {"audio_stream_count": len(media.audio_streams), "duration": media.duration})
    _print_media_summary(media)

    cfr_conversion = _load_cfr_conversion_map(source, project_dir)
    legacy_override = getattr(args, "audio_streams", None)
    transcribe_override = getattr(args, "transcribe_streams", None)
    output_override = getattr(args, "output_streams", None)
    pending_selection = None
    if (
        cfr_conversion
        and legacy_override is None
        and transcribe_override is None
        and output_override is None
        and not (project_dir / "03_ANALYSIS" / "voice_selection.json").is_file()
    ):
        pending_selection = _carry_pending_audio_selection(project_dir, media, cfr_conversion)
        if pending_selection is not None:
            transcribe_override = ",".join(str(value) for value in pending_selection["transcribe_global_stream_indexes"])
            output_override = ",".join(str(value) for value in pending_selection["output_global_stream_indexes"])

    selection = _resolve_audio_selection(
        project_dir,
        media,
        legacy_override=legacy_override,
        transcribe_override=transcribe_override,
        output_override=output_override,
        configured_streams=configured_streams,
        configured_signature=configured_signature,
        profile_record=profile_record,
        apply_client_profile=True,
    )
    if selection.pop("replaced_client_profile_selection", False):
        # The earlier selection came from another client profile. Record the
        # current (possibly empty) choice so later commands cannot reuse it.
        print("이전 클라이언트 프로필의 트랙 선택 규칙으로 저장된 오디오 선택을 이번 실행에 쓰지 않았습니다.")
        _persist_audio_selection(project_dir, selection)
    if profile_record is not None:
        metadata["client_profile"] = {
            **client_profiles.identity(profile_record),
            "track_rule": selection.get("client_profile_track_rule"),
        }
        atomic_write_json(project_dir / "project.json", metadata)
    transcribe_selected = list(selection["transcribe_global_stream_indexes"])
    output_selected = list(selection["output_global_stream_indexes"])

    failed_audio_indexes = {
        int(item["stream_index"])
        for item in media.diagnostics
        if item.get("severity") == "error" and isinstance(item.get("stream_index"), int)
    }
    selected_bad_audio = sorted(set(transcribe_selected + output_selected) & failed_audio_indexes)
    video_errors = [
        item
        for item in media.diagnostics
        if item.get("severity") == "error"
        and (
            str(item.get("code", "")).startswith("video_")
            or item.get("code") == "ffmpeg_missing"
            or (item.get("code") == "frame_rate_missing" and manual_fps is None)
        )
    ]
    no_usable_audio = bool(
        media.audio_streams
        and len(failed_audio_indexes & {stream.global_index for stream in media.audio_streams}) == len(media.audio_streams)
        and not (transcribe_selected or output_selected)
    )
    if video_errors or selected_bad_audio or no_usable_audio:
        relevant = video_errors + [item for item in media.diagnostics if item.get("stream_index") in selected_bad_audio]
        if no_usable_audio and not relevant:
            relevant = [item for item in media.diagnostics if item.get("stream_index") in failed_audio_indexes]
        issues = [ValidationIssue("error", str(item["code"]), str(item["message"])) for item in relevant]
        write_validation_report(
            project_dir / "10_REPORTS" / "validation.md",
            issues,
            {"원본": str(source), "미디어 입고 사전 검사": "실패", "Premiere 앱 검증": "미수행"},
        )
        message = "선택한 미디어 스트림을 분석할 수 없습니다. `10_REPORTS/validation.md`의 원인과 복구 방법을 확인하세요."
        checkpoint.fail("media_preflight", ValueError(message), status="needs_review")
        print(message)
        return 2

    fps = _parse_fps(args.fps, media)
    if cfr_conversion:
        map_rate = cfr_conversion.get("fps") or {}
        mapped_fps = FrameRate.parse(Fraction(int(map_rate["numerator"]), int(map_rate["denominator"])))
        if mapped_fps.value != fps.value:
            raise ValueError(
                f"CFR proxy FPS({mapped_fps.value})와 시퀀스 FPS({fps.value})가 다릅니다. "
                "proxy 변환과 같은 FPS를 지정하세요."
            )
        cfr_conversion["proxy_path"] = str(source)
        cfr_conversion["proxy_fingerprint"] = source_fp
        request_record["conversion_map_file"] = "03_ANALYSIS/cfr_time_map.json"
        atomic_write_json(project_dir / "03_ANALYSIS" / "cfr_time_map.json", cfr_conversion)
        metadata["cfr_conversion"] = {
            "map_file": "03_ANALYSIS/cfr_time_map.json",
            "fps": mapped_fps.to_json(),
            "source_time_to_proxy_frame": cfr_conversion["source_time_to_proxy_frame"],
        }
        atomic_write_json(project_dir / "project.json", metadata)
        atomic_write_json(project_dir / "02_INSTRUCTIONS" / "request.json", request_record)

    if media.video and media.video.get("is_vfr_heuristic") and cfr_conversion is None:
        message = _vfr_guidance_message(source, FrameRate.parse(args.fps) if args.fps else None)
        if transcribe_selected or output_selected:
            _record_pending_voice_selection(
                project_dir,
                source,
                media,
                ",".join(str(value) for value in transcribe_selected),
                ",".join(str(value) for value in output_selected),
            )
            message += (
                f" 전사 대상 {transcribe_selected}, 출력 대상 {output_selected}은 {PENDING_VOICE_SELECTION.as_posix()}에 기록했으며, "
                "CFR proxy로 다시 prepare할 때 해당 오디오 순번을 각각 이어서 사용합니다."
            )
        checkpoint.fail("vfr_conversion", ValueError(message), status="needs_review")
        write_validation_report(
            project_dir / "10_REPORTS" / "validation.md",
            [ValidationIssue("needs_review", "possible_vfr", message)],
            {"원본": str(source), "Premiere 앱 검증": "미수행"},
        )
        print(message)
        return 2

    source_rate = FrameRate.parse(media.video["frame_rate"]) if media.video and media.video.get("frame_rate") else None
    if source_rate and source_rate.value != fps.value:
        raise ValueError(
            f"원본 FPS({source_rate.value})와 시퀀스 FPS({fps.value})가 다릅니다. "
            "VEA 0.1은 두 프레임레이트가 같은 소스만 지원합니다. 소스와 같은 FPS를 사용하거나 먼저 CFR 변환본을 준비하세요."
        )
    if selection["selected_by_user"] or transcribe_selected or output_selected:
        # Persist the split R1 choice before parser/timeline work can be
        # interrupted, so resume does not silently lose a reviewed selection.
        _persist_audio_selection(project_dir, selection)
    instructions_path = project_dir / "03_ANALYSIS" / "instructions.json"
    default_padding = client_profiles.padding_seconds(profile_record)
    parse_inputs: dict[str, Any] = {
        "instruction_text": instruction_text,
        "source_file": str(source),
        "source_fingerprint": source_fp,
        "fps": fps.to_json(),
        "duration_seconds": str(Fraction(str(media.duration))),
        "parser_version": 6,
    }
    if default_padding is not None:
        # R4: the profile's default padding changes the parsed ranges.
        parse_inputs["client_profile_padding"] = [str(value) for value in default_padding]
    parse_signature = canonical_hash(parse_inputs)
    parsed: InstructionSet | None = None
    if checkpoint.cached("instruction_parse", parse_signature, [instructions_path]):
        try:
            cached_parsed = InstructionSet.from_dict(_json_read(instructions_path))
            if cached_parsed.original_text == instruction_text and cached_parsed.source_file == str(source):
                parsed = cached_parsed
        except (AttributeError, OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            pass
    if parsed is None:
        checkpoint.start("instruction_parse", parse_signature, [instructions_path])
        try:
            parsed = parse_instructions(
                instruction_text,
                source_file=str(source),
                fps=fps,
                duration=Fraction(str(media.duration)),
                default_padding=default_padding,
            )
            atomic_write_json(instructions_path, parsed.to_dict())
        except Exception as exc:
            checkpoint.fail("instruction_parse", exc)
            raise
    if parsed is not None and checkpoint.data.get("stages", {}).get("instruction_parse", {}).get("status") != "completed":
        checkpoint.complete("instruction_parse", {"edit_count": len(parsed.edits), "status": parsed.interpretation_status})
    blocked_edits = blocking_edits(parsed.edits)
    if blocked_edits:
        # R3: contradictory instructions and invalid time ranges stop the run
        # instead of being dropped silently from the rough cut.
        write_validation_report(
            project_dir / "10_REPORTS" / "validation.md",
            [
                ValidationIssue("needs_review", "instruction_conflict", issue)
                for issue in (parsed.issues or ["충돌하거나 잘못된 편집 지시가 있습니다."])
            ],
        )
        orderings = ", ".join(f"{edit.ordering}({edit.validation_status})" for edit in blocked_edits)
        checkpoint.fail(
            "timeline",
            TimelineError(f"의뢰서 지시 충돌 또는 잘못된 시간 범위: {orderings}"),
            status="needs_review",
        )
        print(
            "의뢰서 지시가 서로 충돌하거나 시간 범위가 잘못되어 러프컷 생성을 막았습니다. "
            f"지시 {orderings}을(를) 검토해 의뢰문을 고친 뒤 `vea roughcut`으로 다시 실행하세요. "
            f"확인 결과: {project_dir / '03_ANALYSIS/instructions.json'}"
        )
        for issue in parsed.issues:
            print(f"- 확인 필요: {issue}")
        return 2
    if not any(edit.action in {"keep", "delete"} and edit.source_out is not None for edit in parsed.edits):
        write_validation_report(
            project_dir / "10_REPORTS" / "validation.md",
            [ValidationIssue("needs_review", "no_resolved_ranges", "확정된 시작/종료 구간이 없습니다. 편집 지시를 확인하세요.")],
        )
        print(f"확정 편집 구간이 없어 준비를 보류했습니다. 확인 결과: {project_dir / '03_ANALYSIS/instructions.json'}")
        return 2
    try:
        clips = build_timeline(parsed.edits, source, Fraction(str(media.duration)), fps)
    except TimelineError as exc:
        checkpoint.fail("timeline", exc, status="needs_review")
        print(f"타임라인 생성 보류: {exc}")
        return 2

    if selection["selected_by_user"] or transcribe_selected or output_selected:
        _persist_audio_selection(project_dir, selection)
    needs_previews = bool(
        media.audio_streams
        and not transcribe_selected
    )
    timeline_seconds = sum(float(clip.source_out_seconds - clip.source_in_seconds) for clip in clips)
    components = estimate_prepare_space(
        duration_seconds=media.duration,
        timeline_seconds=timeline_seconds,
        audio_stream_count=len(media.audio_streams) if needs_previews else 0,
        selected_audio_stream_count=len(transcribe_selected),
        sample_rate=args.sample_rate,
        source_path=source,
        project_dir=project_dir,
        source_size_bytes=media.size_bytes,
        include_source=args.include_source,
    )
    _run_disk_preflight(project_dir, "prepare", components)

    preview_dir = project_dir / "05_AUDIO" / "previews"
    if needs_previews:
        preview_outputs = audio_preview_paths(media, preview_dir)
        preview_signature = canonical_hash(
            {
                "source": source_fp,
                "streams": [stream.to_dict() for stream in media.audio_streams],
                "positions": "spread-v1",
                "preview_seconds": 12,
            }
        )
        if not checkpoint.cached("audio_previews", preview_signature, preview_outputs):
            checkpoint.start("audio_previews", preview_signature, preview_outputs)
            try:
                previews = make_audio_previews(media, preview_dir)
                checkpoint.complete("audio_previews", {"preview_count": len(previews)})
                print(f"미리듣기 {len(previews)}개 생성: {preview_dir}")
            except Exception as exc:
                checkpoint.fail("audio_previews", exc)
                print(f"미리듣기 생성 실패(프로젝트 준비는 계속): {exc}")

    edit_map = make_edit_map(clips, fps)
    edit_map["source_fingerprint"] = source_fp
    edit_map["instruction_fingerprint"] = canonical_hash(instruction_text)
    edit_map["source_duration_seconds"] = media.duration
    edit_map["source_is_vfr_heuristic"] = bool(media.video and media.video.get("is_vfr_heuristic"))
    if profile_record is not None:
        edit_map["client_profile"] = client_profiles.identity(profile_record)
    if cfr_conversion:
        edit_map["cfr_conversion"] = {
            "map_file": "03_ANALYSIS/cfr_time_map.json",
            "source_time_to_proxy_frame": cfr_conversion["source_time_to_proxy_frame"],
            "fps": cfr_conversion["fps"],
            "proxy_duration_seconds": cfr_conversion["proxy_duration_seconds"],
        }
    edit_map_path = project_dir / "04_ROUGHCUT" / "edit_map.json"
    cuts_path = project_dir / "04_ROUGHCUT" / "cuts.csv"
    snapshot_roughcut(project_dir, [Path(source), Path(media.path)])
    atomic_write_json(edit_map_path, edit_map)
    write_cuts_csv(cuts_path, clips, fps)
    xml_path = project_dir / "04_ROUGHCUT" / "roughcut.xml"
    xml_signature = canonical_hash(
        {
            "source": source_fp,
            "edits": [edit.to_dict() for edit in parsed.edits],
            "fps": fps.to_json(),
            "output_audio_global_stream_indexes": output_selected,
            "sequence_name": title,
            "format": "xmeml-v5-sequence-format-audio-links-v4",
        }
    )
    if not checkpoint.cached("xml_export", xml_signature, [xml_path]):
        checkpoint.start("xml_export", xml_signature, [xml_path])
        try:
            export_fcp7_xml(
                xml_path,
                media,
                clips,
                fps,
                sequence_name=title,
                enabled_audio_global_indexes=set(output_selected),
            )
            checkpoint.complete("xml_export", {"clip_count": len(clips), "file": str(xml_path)})
        except Exception as exc:
            checkpoint.fail("xml_export", exc)
            raise
    versioned_xml_path = create_version_snapshot(
        xml_path,
        project_dir,
        stage="ROUGHCUT",
    )

    if transcribe_selected:
        voice_tracks_path = project_dir / "05_AUDIO" / "voice_tracks.json"
        audio_outputs = [
            project_dir / "05_AUDIO" / f"voice_stream_{audio.audio_ordinal:02d}_global_{audio.global_index}.wav"
            for audio in media.audio_streams
            if audio.global_index in transcribe_selected
        ] + [project_dir / "05_AUDIO" / "roughcut_voice.wav", voice_tracks_path]
        audio_signature = canonical_hash(
            {
                "source": source_fp,
                "cuts": edit_map["clips"],
                "transcribe_global_stream_indexes": transcribe_selected,
                "sample_rate": args.sample_rate,
                "crossfade_ms": args.crossfade_ms,
                "ffmpeg": "pcm-s16le-v1",
            }
        )
        if not checkpoint.cached("audio_roughcut", audio_signature, audio_outputs):
            checkpoint.start("audio_roughcut", audio_signature, audio_outputs)
            try:
                paths = build_voice_roughcut(
                    media,
                    clips,
                    transcribe_selected,
                    project_dir / "05_AUDIO",
                    sample_rate=args.sample_rate,
                    crossfade_ms=args.crossfade_ms,
                )
                track_data = _json_read(project_dir / "03_ANALYSIS" / "tracks.json")
                atomic_write_json(
                    voice_tracks_path,
                    {
                        "schema_version": 1,
                        "transcribe_global_stream_indexes": transcribe_selected,
                        "output_global_stream_indexes": output_selected,
                        "selected_global_stream_indexes": transcribe_selected,
                        "outputs": [str(path.name) for path in paths],
                        "roughcut_voice_fingerprint": _audio_output_fingerprint(
                            project_dir / "05_AUDIO" / "roughcut_voice.wav"
                        ),
                        "track_signature": canonical_hash(track_data["audio_streams"]),
                        "source_fingerprint": track_data.get("source_fingerprint"),
                        "legacy_fallback_used": selection["legacy_fallback_used"],
                    },
                )
                checkpoint.complete("audio_roughcut", {"transcribe_global_stream_indexes": transcribe_selected, "outputs": len(paths)})
            except Exception as exc:
                checkpoint.fail("audio_roughcut", exc)
                raise
        else:
            # The WAV depends only on the transcribe streams and cuts, so it is
            # reused. The selection record beside it must still follow the
            # current output choice (R4: switching profiles changes outputs).
            recorded = _json_read(voice_tracks_path)
            current_fields = {
                "output_global_stream_indexes": output_selected,
                "legacy_fallback_used": selection["legacy_fallback_used"],
            }
            if any(recorded.get(key) != value for key, value in current_fields.items()):
                atomic_write_json(voice_tracks_path, {**recorded, **current_fields})
                stage_metadata = checkpoint.data.get("stages", {}).get("audio_roughcut", {}).get("metadata")
                # Re-record output fingerprints so the cache stays valid.
                checkpoint.complete("audio_roughcut", stage_metadata)
    else:
        checkpoint.data["stages"]["audio_roughcut"] = {
            "status": "needs_review",
            "signature": None,
            "outputs": [],
            "error": "보이스 오디오 스트림 미선택",
        }
        checkpoint.save()

    checkpoint.start("handoff", canonical_hash({"source": source_fp, "include_source": args.include_source}))
    manifest = finalize_handoff(
        project_dir,
        source,
        media,
        clips,
        fps,
        include_source=args.include_source,
        full_media_hash=args.hash_media,
    )
    checkpoint.complete("handoff", {"asset_count": len(manifest["assets"]), "validation_issue_count": len(manifest["validation"])})
    refresh_codex_handoff_report(project_dir)
    needs_review = any(issue["severity"] in {"error", "warning", "needs_review"} for issue in manifest["validation"])
    metadata = _json_read(project_dir / "project.json")
    metadata["progress_status"] = "prepared_needs_review" if needs_review or needs_previews else "prepared"
    metadata["audio_selection"] = selection
    metadata["next_step"] = (
        "미리듣기 후 전사 대상과 Premiere 출력 대상을 각각 선택"
        if needs_previews
        else "Premiere에서 생성 XML을 확인하고 실제 호환성 검수"
    )
    metadata["last_run_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(project_dir / "project.json", metadata)
    print(f"프로젝트: {project_dir}")
    print(f"타임라인: {len(clips)}개 컷, {edit_map['duration_seconds']}초, FPS {fps.value}")
    print(f"Premiere XML: {xml_path}")
    print(f"시간 스탬프 XML 버전: {versioned_xml_path}")
    print(f"전사 대상 오디오 스트림: {transcribe_selected}")
    print(f"Premiere 출력 오디오 스트림: {output_selected}")
    print("보이스 러프컷: " + (str(project_dir / "05_AUDIO" / "roughcut_voice.wav") if transcribe_selected else "미생성 — 트랙 미리듣기 후 vea select-audio 실행"))
    print(f"검증 상태: {'확인 필요' if needs_review else '자동 검사 통과'}")
    return 2 if needs_review else 0


def _load_project_media(project_dir: Path) -> tuple[MediaInfo, list[TimelineClip], FrameRate]:
    info_path = project_dir / "03_ANALYSIS" / "media_info.json"
    map_path = project_dir / "04_ROUGHCUT" / "edit_map.json"
    if not info_path.is_file() or not map_path.is_file():
        raise FileNotFoundError("미디어 분석 또는 edit_map.json이 없습니다. 먼저 vea prepare를 실행하세요.")
    info = _media_from_dict(_json_read(info_path))
    edit_map = _json_read(map_path)
    fps = FrameRate.parse(
        Fraction(edit_map["fps"]["numerator"], edit_map["fps"]["denominator"])
    )
    clips = _clips_from_map(edit_map)
    return info, clips, fps


def _command_audio(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    config = _load_config(args.config, root, getattr(args, "profile", None))
    project_settings = config.get("project", {})
    if args.sample_rate is None:
        args.sample_rate = int(project_settings.get("audio_sample_rate", 48000))
    if args.crossfade_ms is None:
        args.crossfade_ms = int(project_settings.get("audio_crossfade_ms", 5))
    args.hash_media = bool(args.hash_media or project_settings.get("hash_media", True))
    media, clips, fps = _load_project_media(root)
    transcribe_override = getattr(args, "transcribe_streams", None)
    legacy_streams = getattr(args, "streams", None)
    if transcribe_override is not None and legacy_streams is not None:
        raise ValueError("--streams와 --transcribe-streams를 함께 쓸 수 없습니다.")
    selection = _resolve_audio_selection(
        root,
        media,
        transcribe_override=transcribe_override if transcribe_override is not None else legacy_streams,
    )
    transcribe_selected = list(selection["transcribe_global_stream_indexes"])
    output_selected = list(selection["output_global_stream_indexes"])
    if not transcribe_selected:
        raise ValueError("보이스 스트림을 지정하거나 vea select-audio로 저장하세요.")
    timeline_seconds = sum(float(clip.source_out_seconds - clip.source_in_seconds) for clip in clips)
    _run_disk_preflight(
        root,
        "audio",
        estimate_prepare_space(
            duration_seconds=0,
            timeline_seconds=timeline_seconds,
            audio_stream_count=0,
            selected_audio_stream_count=len(transcribe_selected),
            sample_rate=args.sample_rate,
        ),
    )
    checkpoint = Checkpoint(root)
    outputs = build_voice_roughcut(
        media,
        clips,
        transcribe_selected,
        root / "05_AUDIO",
        sample_rate=args.sample_rate,
        crossfade_ms=args.crossfade_ms,
    )
    track_data = _json_read(root / "03_ANALYSIS" / "tracks.json")
    atomic_write_json(
        root / "05_AUDIO" / "voice_tracks.json",
        {
            "schema_version": 1,
            "transcribe_global_stream_indexes": transcribe_selected,
            "output_global_stream_indexes": output_selected,
            "selected_global_stream_indexes": transcribe_selected,
            "outputs": [item.name for item in outputs],
            "roughcut_voice_fingerprint": _audio_output_fingerprint(root / "05_AUDIO" / "roughcut_voice.wav"),
            "track_signature": canonical_hash(track_data["audio_streams"]),
            "source_fingerprint": track_data.get("source_fingerprint"),
            "legacy_fallback_used": selection["legacy_fallback_used"],
        },
    )
    _persist_audio_selection(root, selection)
    checkpoint.complete("audio_roughcut", {"transcribe_global_stream_indexes": transcribe_selected, "outputs": len(outputs)})
    manifest = finalize_handoff(root, media.path, media, clips, fps, full_media_hash=args.hash_media)
    print(f"전사 대상 {transcribe_selected}로 보이스 러프컷 생성: {root / '05_AUDIO' / 'roughcut_voice.wav'}")
    print(f"Premiere 출력 대상은 {output_selected}로 유지했습니다.")
    print(f"자동 검증 이슈: {len(manifest['validation'])}")
    return 0


def _command_handoff(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    config = _load_config(None, root)
    args.hash_media = bool(args.hash_media or config.get("project", {}).get("hash_media", True))
    media, clips, fps = _load_project_media(root)
    if args.include_source:
        _run_disk_preflight(
            root,
            "handoff",
            estimate_prepare_space(
                duration_seconds=0,
                timeline_seconds=0,
                audio_stream_count=0,
                selected_audio_stream_count=0,
                source_path=media.path,
                project_dir=root,
                source_size_bytes=media.size_bytes,
                include_source=True,
            ),
        )
    manifest = finalize_handoff(
        root,
        media.path,
        media,
        clips,
        fps,
        include_source=args.include_source,
        full_media_hash=args.hash_media,
    )
    checkpoint = Checkpoint(root)
    checkpoint.complete("handoff", {"asset_count": len(manifest["assets"])})
    refresh_codex_handoff_report(root)
    print(f"전달 패키지 검증 완료: {root}")
    print(f"manifest.json에 등록된 자산: {len(manifest['assets'])}")
    print(f"검증 항목: {len(manifest['validation'])}개")
    return 2 if any(item["severity"] == "error" for item in manifest["validation"]) else 0


def _command_verify(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    info_path = root / "03_ANALYSIS" / "media_info.json"
    map_path = root / "04_ROUGHCUT" / "edit_map.json"
    media = _media_from_dict(_json_read(info_path)) if info_path.is_file() else None
    clips: list[TimelineClip] | None = None
    fps: FrameRate | None = None
    if map_path.is_file():
        edit_map = _json_read(map_path)
        clips = _clips_from_map(edit_map)
        fps = FrameRate.parse(Fraction(edit_map["fps"]["numerator"], edit_map["fps"]["denominator"]))
    issues = validate_project(root, media=media, clips=clips, fps=fps)
    issues.extend(validate_manifest_assets(root))
    write_validation_report(
        root / "10_REPORTS" / "validation.md",
        issues,
        {"프로젝트": str(root), "Premiere 앱 검증": premiere_verification_status(root)},
    )
    refresh_codex_handoff_report(root)
    print(f"검증 결과: {root / '10_REPORTS' / 'validation.md'}")
    for issue in issues:
        print(f"- {issue.severity}: {issue.code} — {issue.message}")
    return 2 if any(issue.severity in {"error", "warning", "needs_review"} for issue in issues) else 0


def _command_relink(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    replacement = probe_media(args.source)
    previous_manifest = root / "manifest.json"
    include_source = False
    if previous_manifest.is_file():
        try:
            copied_to_project = _json_read(previous_manifest).get("source", {}).get("copied_to_project")
            include_source = bool(copied_to_project)
        except (AttributeError, TypeError, ValueError):
            include_source = False
    with relink_recovery(root, [Path(replacement.path)]):
        result = relink_project(root, replacement, confirm_structural_match=args.confirm_structural_match)
        versioned_xml_path = create_version_snapshot(
            root / "04_ROUGHCUT" / "roughcut.xml",
            root,
            stage="ROUGHCUT",
        )
        media, clips, fps = _load_project_media(root)
        manifest = finalize_handoff(
            root,
            replacement.path,
            media,
            clips,
            fps,
            include_source=include_source,
            full_media_hash=bool(result["source_fingerprint"].get("sha256")),
        )
        checkpoint = Checkpoint(root)
        checkpoint.complete("relink", {"match": result["match"], "asset_count": len(manifest["assets"])})
        refresh_codex_handoff_report(root)
        print(f"원본 경로를 갱신했습니다: {replacement.path}")
        print(f"파일 동일성 검사: {result['match']}")
        print(f"시간 스탬프 XML 버전: {versioned_xml_path}")
        print(
            f"Premiere XML 경로와 전달 manifest 갱신 완료. "
            f"Premiere 확인 상태: {premiere_verification_status(root)}"
        )
        return 2 if any(issue["severity"] in {"error", "warning", "needs_review"} for issue in manifest["validation"]) else 0

def _command_transcribe(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    config_result = _load_config_result(args.config, root, getattr(args, "profile", None))
    glossary_override = args.glossary
    active_profile = client_profiles.active_project_profile(root)
    if active_profile is not None and glossary_override is None:
        # R4: the project's client profile glossary wins over a configured
        # default. An explicit --glossary still wins over both.
        profile_glossary = client_profiles.project_glossary_path(root, active_profile)
        if profile_glossary is not None:
            glossary_override = str(profile_glossary)
            print(
                f"클라이언트 프로필 {active_profile['profile_id']}@{active_profile['version']}의 용어집을 사용합니다: "
                f"{client_profiles.PROJECT_GLOSSARY.as_posix()}"
            )
    settings = resolve_transcription_settings(
        config_result,
        {
            "model": args.model,
            "fallback_models": args.fallback_models,
            "device": args.device,
            "compute_type": args.compute_type,
            "language": args.language,
            "beam_size": args.beam_size,
            "chunk_seconds": args.chunk_seconds,
            "word_timestamps": args.word_timestamps,
            "glossary_file": glossary_override,
            "cpu_fallback": args.cpu_fallback,
            "backend": getattr(args, "backend", None),
        },
        select_device=select_transcription_device,
    )
    for line in _constraint_adjustment_lines(config_result):
        print(line)
    for message in settings.warnings:
        print(f"경고: {message}")
    if settings.errors:
        # Refuse before the disk preflight report or any model work.
        raise ValueError(" / ".join(settings.errors))
    if settings.device_note:
        print(settings.device_note)
    model = settings.model
    fallback_models = settings.fallback_models
    device = str(settings.device)
    compute_type = str(settings.compute_type)
    language = settings.language
    beam_size = settings.beam_size
    chunk_seconds = settings.chunk_seconds
    word_timestamps = settings.word_timestamps
    glossary = settings.glossary_file
    cpu_fallback = settings.cpu_fallback
    full_source = bool(getattr(args, "full_source", False))
    requested_stream_index = getattr(args, "audio_stream_index", None)
    if requested_stream_index is not None and not full_source:
        raise ValueError("--audio-stream-index는 --full-source와 함께 사용하세요.")
    if full_source:
        audio_path, audio_stream_index = _full_source_audio(root, requested_stream_index)
        output_stem = getattr(args, "transcript_name", None) or f"full_source_global_{audio_stream_index}"
    else:
        audio_path = getattr(args, "audio", None)
        audio_stream_index = None
        output_stem = getattr(args, "transcript_name", None)
    result = transcribe_project(
        root,
        audio_file=audio_path,
        model_name=model,
        fallback_models=fallback_models,
        device=device,
        compute_type=compute_type,
        language=language,
        beam_size=beam_size,
        chunk_seconds=chunk_seconds,
        word_timestamps=word_timestamps,
        glossary_file=glossary,
        cpu_fallback=cpu_fallback,
        allow_non_windows=args.allow_non_windows,
        output_stem=output_stem,
        audio_stream_index=audio_stream_index,
        backend=str(settings.backend),
    )
    project_metadata_path = root / "project.json"
    if project_metadata_path.is_file():
        project_metadata = _json_read(project_metadata_path)
        generated_files: list[str] = []
        for value in result.get("artifacts", {}).values():
            candidate = Path(str(value))
            if candidate.suffix.casefold() not in {".json", ".srt", ".vtt"}:
                continue
            try:
                generated_files.append(candidate.resolve().relative_to(root).as_posix())
            except ValueError:
                continue
        generated_at = datetime.now(timezone.utc).isoformat()
        project_metadata["latest_transcript"] = {"files": generated_files, "generated_at": generated_at}
        project_metadata["progress_status"] = "transcription_complete_review_pending"
        project_metadata["last_run_at"] = generated_at
        project_metadata["last_run_environment"] = {
            "operating_system": platform.system(),
            "architecture": platform.machine(),
            "python_version": sys.version.split()[0],
            "vea_version": __version__,
            "transcription_device": device,
            "compute_type": compute_type,
            "transcription_backend": result["metadata"]["backend"],
            "transcription_backend_version": result["metadata"]["backend_version"],
        }
        project_metadata["next_step"] = "전사 결과를 원음과 대조하고 사람 검수본을 확정"
        atomic_write_json(project_metadata_path, project_metadata)
    print(f"전사 구간: {result['segment_count']}개")
    for path in result["artifacts"].values():
        print(path)
    print(json.dumps(result["metadata"], ensure_ascii=False, indent=2))
    try:
        media, clips, fps = _load_project_media(root)
        finalize_handoff(root, media.path, media, clips, fps)
    except Exception as exc:
        print(f"전사 결과를 기존 전달 manifest에 반영하지 못했습니다: {exc}")
    return 0


def _command_subtitles(args: argparse.Namespace) -> int:
    source = Path(args.transcript_json).expanduser().resolve()
    data = _json_read(source)
    segments = [
        SubtitleSegment(
            start=float(item["start"]),
            end=float(item["end"]),
            text=str(item.get("text", "")),
            avg_logprob=item.get("avg_logprob"),
            no_speech_prob=item.get("no_speech_prob"),
            words=item.get("words"),
        )
        for item in data.get("segments", [])
    ]
    out = Path(args.output or source.with_name("transcript.srt"))
    guard_output_suffix(out, ".srt")
    guard_outputs([out, out.with_suffix(".validation.json")], [source, *transcript_sources(data, source.parent)], overwrite=args.overwrite)
    duration = float(data.get("duration_seconds", max((item.end for item in segments), default=0.0)))
    issues = validate_subtitles(segments, duration, max_chars=args.max_chars)
    write_srt(segments, out)
    atomic_write_json(out.with_suffix(".validation.json"), {"issues": issues, "count": len(segments), "duration": duration})
    print(f"SRT: {out}")
    print(f"자동 검토 항목: {len(issues)}")
    return 2 if any(issue["severity"] == "error" for issue in issues) else 0


def _command_glossary_revert(args: argparse.Namespace) -> int:
    source = Path(args.transcript_json).expanduser().resolve()
    data = _json_read(source)
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        raise ValueError("용어 교정 취소에는 segments가 있는 전사 JSON이 필요합니다.")
    raw_corrections = data.get("glossary_corrections")
    if not isinstance(raw_corrections, list) or not raw_corrections:
        raise ValueError("전사 JSON에 취소할 용어 교정 기록이 없습니다.")
    segments = [
        SubtitleSegment(
            start=float(item["start"]),
            end=float(item["end"]),
            text=str(item.get("text", "")),
            avg_logprob=item.get("avg_logprob"),
            no_speech_prob=item.get("no_speech_prob"),
            words=item.get("words"),
        )
        for item in data["segments"]
    ]
    reverted_segments, corrections = revert_glossary_corrections(
        segments,
        raw_corrections,
        list(args.correction_ids),
    )
    output_name = safe_transcript_name(args.output_name or f"{source.stem}_reverted")
    output_dir = source.parent
    metadata = data.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    else:
        metadata = dict(metadata)
    previous_reverted = data.get("glossary_reverted_ids", [])
    if not isinstance(previous_reverted, list):
        previous_reverted = []
    reverted_ids = sorted({str(value) for value in previous_reverted} | set(args.correction_ids))
    metadata["glossary_reverted_ids"] = reverted_ids

    report_dir = output_dir.parent / "10_REPORTS"
    targets = [
        output_dir / f"{output_name}.srt",
        output_dir / f"{output_name}.json",
        output_dir / f"{output_name}.txt",
        output_dir / f"{output_name}_review.md",
        report_dir / f"{output_name}_glossary_review.json",
        report_dir / f"{output_name}_glossary_review.md",
    ]
    protected = [source, *transcript_sources(data, source.parent)]
    guard_outputs(targets, protected, overwrite=False)
    duration = float(data.get("duration_seconds", max((item.end for item in segments), default=0.0)))
    project_root = output_dir.parent
    checkpoint = Checkpoint(project_root)
    source_fingerprint = file_fingerprint(source, full_hash=True)
    stage_signature = canonical_hash(
        {
            "source_fingerprint": source_fingerprint,
            "correction_ids": sorted(args.correction_ids),
            "output_name": output_name,
        }
    )
    stage_name = f"glossary_revert_{stage_signature[:12]}"
    checkpoint.start(stage_name, stage_signature, targets)
    try:
        artifacts = write_transcript_artifacts(
            output_dir,
            reverted_segments,
            duration,
            metadata,
            transcript_name=output_name,
            glossary_corrections=corrections,
            reverted_glossary_ids=reverted_ids,
        )
        checkpoint.complete(
            stage_name,
            {
                "source": str(source),
                "correction_ids": sorted(args.correction_ids),
                "outputs": [str(path) for path in artifacts.values()],
            },
        )
    except BaseException as exc:
        checkpoint.fail(stage_name, exc, status="failed")
        raise
    print("취소한 교정 ID: " + ", ".join(args.correction_ids))
    print("새 산출물:")
    for path in artifacts.values():
        print(path)
    return 0


def _command_silence_preview(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    source_srt = Path(args.input_srt).expanduser().resolve() if args.input_srt else (
        root / "07_TRANSCRIPTS" / "transcript_after_ai_review.srt"
    )
    audio = Path(args.audio).expanduser().resolve() if args.audio else root / "05_AUDIO" / "roughcut_voice.wav"
    output_srt = Path(args.output_srt).expanduser().resolve() if args.output_srt else (
        root / "07_TRANSCRIPTS" / "transcript_after_ai_review_silence_preview.srt"
    )
    report_json = Path(args.report_json).expanduser().resolve() if args.report_json else (
        root / "10_REPORTS" / "transcript_silence_preview.json"
    )
    report_md = Path(args.report_md).expanduser().resolve() if args.report_md else (
        root / "10_REPORTS" / "transcript_silence_preview.md"
    )
    targets = (output_srt, report_json, report_md)
    existing = [str(path) for path in targets if path.exists()]
    if existing and not args.overwrite:
        raise FileExistsError(
            "미리보기 결과가 이미 있습니다. 기존 파일을 보존하려면 다른 출력 경로를 지정하거나 "
            "의도적으로 교체할 때만 --overwrite를 사용하세요: " + ", ".join(existing)
        )

    source_segments = read_srt(source_srt)
    intervals = detect_silence_intervals(
        audio,
        threshold_db=args.threshold_db,
        min_duration=args.min_silence,
    )
    preview, summary = make_silence_tail_preview(source_segments, intervals, tail_seconds=args.tail_seconds)
    write_srt(preview, output_srt)

    interval_payload = [
        {"start": item.start, "end": item.end, "duration": item.duration}
        for item in intervals
    ]
    payload = {
        "version": 1,
        "method": "ffmpeg_silencedetect_srt_tail_preview",
        "project_dir": str(root),
        "input_srt": str(source_srt),
        "audio": str(audio),
        "output_srt": str(output_srt),
        "threshold_db": args.threshold_db,
        "min_silence_seconds": args.min_silence,
        "tail_seconds": args.tail_seconds,
        "silence_intervals": interval_payload,
        **summary,
        "human_review_status": "pending",
        "premiere_preview_import_status": "pending",
        "limitations": [
            "자동 무음 탐지는 낮은 음량의 발화도 무음으로 분류할 수 있습니다.",
            "단어 타임스탬프가 없는 구간 안쪽의 침묵은 문구를 안전하게 나눌 수 없어 그대로 두었습니다.",
            "이 미리보기는 원음 청취 검수본이 아니며 입력 SRT와 두 선택본은 변경하지 않았습니다.",
        ],
    }
    atomic_write_json(report_json, payload)

    lines = [
        "# 무음 기준 자막 종료 미리보기",
        "",
        "이 파일은 원음 청취 검수 전의 비교용 자막입니다. 입력 SRT와 AI 검수 전·후 선택본은 그대로 보존했습니다.",
        "",
        f"- 입력 SRT: `{source_srt}`",
        f"- 오디오: `{audio}`",
        f"- 무음 기준: {args.threshold_db:g} dBFS 이하, {args.min_silence:g}초 이상",
        f"- 무음 뒤 자막 유지 시간: {args.tail_seconds:g}초",
        f"- 탐지 무음 구간: {len(intervals)}개",
        f"- 종료 시각 변경: {summary['changed_cue_count']}개 자막",
        f"- 자동 변경 보류: {summary['unresolved_cue_count']}개 자막",
        "- Premiere 가져오기/표시 확인: 이 미리보기 파일 기준 미수행",
        "",
        "## 변경 내역",
        "",
    ]
    if summary["changes"]:
        for item in summary["changes"]:
            lines.append(
                f"- 자막 {item['cue']}: {format_srt_timestamp(item['old_end'])} → "
                f"{format_srt_timestamp(item['new_end'])} "
                f"(무음 시작 {format_srt_timestamp(item['silence_start'])}; {item['text']})"
            )
    else:
        lines.append("종료 시각 변경이 없습니다.")
    lines.extend(
        [
            "",
            "## 자동 변경 보류 항목",
            "",
        ]
    )
    if summary["unresolved"]:
        for item in summary["unresolved"]:
            lines.append(
                f"- 자막 {item['cue']} ({format_srt_timestamp(item['start'])}–"
                f"{format_srt_timestamp(item['end'])}): {item['reason']} — {item['text']}"
            )
    else:
        lines.append("없음")
    lines.extend(
        [
            "",
            "## 해석 주의",
            "",
            "- -50 dBFS 기준은 낮은 음량의 발화도 무음으로 볼 수 있으므로, 변경 구간은 원음으로 확인해야 합니다.",
            "- 음성이 자막 구간 안에서 다시 시작하면 자막을 자르지 않았습니다. 단어 타임스탬프 없이 한 문장 안의 공백에서 문구를 쪼개지 않았습니다.",
            "- 무음 안에 놓인 자막이나 다음 자막과 겹칠 변경은 자동 수정하지 않고 검토 목록에 남겼습니다.",
            "- 이 미리보기는 사람 청취 검수 완료본이 아닙니다.",
            "",
        ]
    )
    atomic_write_text(report_md, "\n".join(lines))
    print(f"미리보기 SRT: {output_srt}")
    print(f"검수 내역: {report_md}")
    print(f"탐지 무음 {len(intervals)}개, 변경 자막 {summary['changed_cue_count']}개, 보류 {summary['unresolved_cue_count']}개")
    return 0


def _resolve_project_input(root: Path, value: str | None, default: Path | None = None) -> Path:
    if value:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = root / path
        return path.resolve()
    if default is None:
        raise ValueError("입력 파일 경로를 지정하세요.")
    return default.resolve()


def _timecode_seconds(value: str, fps: Fraction) -> Fraction:
    import re

    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})([:;])(\d{2})", value.strip())
    if not match:
        raise ValueError(f"Premiere 시퀀스 길이 타임코드를 읽을 수 없습니다: {value}")
    hours, minutes, seconds, separator, frames = match.groups()
    nominal = round(float(fps))
    total_seconds = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
    frame_number = total_seconds * nominal + int(frames)
    if separator == ";":
        drop_count = 4 if nominal == 60 else 2 if nominal == 30 else 0
        elapsed_minutes = int(hours) * 60 + int(minutes)
        frame_number -= drop_count * (elapsed_minutes - elapsed_minutes // 10)
    return Fraction(frame_number, 1) / fps


def _fps_from_project(root: Path, manifest: dict[str, Any], edit_map: dict[str, Any], override: str | None) -> Fraction:
    if override:
        return FrameRate.parse(override).value
    for value in (manifest.get("timeline_fps"), edit_map.get("fps")):
        if isinstance(value, dict) and value.get("numerator") and value.get("denominator"):
            return Fraction(int(value["numerator"]), int(value["denominator"]))
    raise ValueError(f"프로젝트 시퀀스 FPS를 확인할 수 없습니다. --fps를 지정하세요: {root}")


def _update_silence_split_manifest(
    root: Path,
    *,
    plan_path: Path,
    candidate_json: Path,
    candidate_csv: Path,
    validation_path: Path,
    version_index: dict[str, Any],
) -> None:
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return
    manifest = _json_read(manifest_path)
    plan = _json_read(plan_path)
    premiere_result = plan.get("premiere_result")
    if not isinstance(premiere_result, dict):
        premiere_result = {}
    assets = manifest.get("assets", [])
    if not isinstance(assets, list):
        assets = []
    by_path = {
        str(item.get("path")): item
        for item in assets
        if isinstance(item, dict) and isinstance(item.get("path"), str)
    }
    targets = [plan_path, candidate_json, candidate_csv, validation_path, root / "project_versions.json"]
    result_path_value = premiere_result.get("report_path")
    if isinstance(result_path_value, str) and result_path_value:
        result_file = (root / result_path_value).resolve()
        try:
            result_file.relative_to(root.resolve())
        except ValueError:
            result_file = None
        if result_file is not None and result_file.is_file():
            targets.append(result_file)
    for path in targets:
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        fingerprint = file_fingerprint(path, full_hash=True)
        generated_at = (
            plan.get("generated_at")
            if path in {plan_path, candidate_json, candidate_csv, validation_path}
            else version_index.get("generated_at")
        )
        if isinstance(result_path_value, str) and relative == result_path_value:
            generated_at = plan.get("premiere_result", {}).get("saved_at")
        by_path[relative] = {
            **by_path.get(relative, {}),
            "path": relative,
            "size_bytes": fingerprint.get("size_bytes"),
            "sha256": fingerprint.get("sha256"),
            "generated_at": generated_at,
        }
    manifest["assets"] = sorted(by_path.values(), key=lambda item: str(item.get("path", "")).casefold())
    registered_pending_review = (
        premiere_result.get("registered") is True
        and premiere_result.get("validation_status") == "pending"
    )
    manifest["smart_silence_split"] = {
        "status": "review_pending" if registered_pending_review else plan.get("validation_status"),
        "analysis_status": plan.get("validation_status"),
        "validation_status": premiere_result.get("validation_status"),
        "plan_path": plan_path.relative_to(root).as_posix(),
        "candidate_json": candidate_json.relative_to(root).as_posix(),
        "candidate_csv": candidate_csv.relative_to(root).as_posix(),
        "result_path": premiere_result.get("report_path"),
        "review_project_path": premiere_result.get("registered_project_file") or premiere_result.get("review_project_path"),
        "review_sequence_name": premiere_result.get("review_sequence_name"),
        "generated_at": plan.get("generated_at"),
        "input_path": plan.get("input", {}).get("path"),
        "input_sha256": plan.get("input", {}).get("sha256"),
        "cue_count": plan.get("input", {}).get("cue_count"),
        "candidate_count": len(plan.get("analysis", {}).get("candidates", [])),
        "protected_candidate_count": len(plan.get("analysis", {}).get("protected_candidates", [])),
        "marker_count": premiere_result.get("marker_count", 0),
        "premiere_caption_item_count": premiere_result.get("premiere_caption_item_count"),
        "caption_count_matches_srt": premiere_result.get("caption_count_matches_srt"),
        "caption_count_delta": premiere_result.get("caption_count_delta"),
        "split_method": premiere_result.get("split_method"),
        "split_api_available": premiere_result.get("split_api_available"),
        "split_all_tracks_api_available": premiere_result.get("split_all_tracks_api_available"),
        "track_edit_api_availability": premiere_result.get("track_edit_api_availability"),
        "time_source": plan.get("analysis", {}).get("time_source"),
        "tail_added_seconds": plan.get("analysis", {}).get("tail_added_seconds", 0.0),
        "split_applied": bool(premiere_result.get("split_applied", False)),
        "split_status": premiere_result.get("split_status"),
        "candidate_split_count": premiere_result.get("candidate_split_count", 0),
        "cut_action_count": premiere_result.get("cut_action_count", 0),
        "auto_delete": False,
    }
    manifest["project_versions"] = {
        "index_path": "project_versions.json",
        "generated_at": version_index.get("generated_at"),
        "latest_working_version": version_index.get("latest_working_version"),
        "latest_verified_version": version_index.get("latest_verified_version"),
        "latest_export_version": version_index.get("latest_export_version"),
        "version_count": len(version_index.get("versions", [])),
    }
    atomic_write_json(manifest_path, manifest)
    refresh_codex_handoff_report(root)


def _hold_silence_split(root: Path, project_id: str | None, reason: str) -> None:
    plan_path = root / "10_REPORTS" / "silence_split_plan.json"
    plan = _json_read(plan_path) if plan_path.is_file() else {"schema_version": 1}
    plan.update(validation_status="needs_review", reviewed_input=False)
    plan.setdefault("analysis", {}).update(blocked=True, status="needs_review")
    atomic_write_json(plan_path, plan)
    manifest_path = root / "manifest.json"
    manifest = _json_read(manifest_path) if manifest_path.is_file() else {}
    manifest.setdefault("smart_silence_split", {}).update(
        status="needs_review", analysis_status="needs_review", validation_status="needs_review")
    atomic_write_json(manifest_path, manifest)
    Checkpoint(root, project_id=project_id).fail(
        "silence_split_analysis", ValueError(reason), status="needs_review")


def _command_silence_split(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    metadata_path = root / "project.json"
    if not metadata_path.is_file():
        raise FileNotFoundError(f"VEA project.json이 없습니다: {metadata_path}")
    project_meta = _json_read(metadata_path)
    config = _load_config(args.config, root, getattr(args, "profile", None))
    settings = {
        "enabled": True,
        "mode": "split",
        "subtitle_tail_seconds": 0.5,
        "min_silence_gap_seconds": 0.8,
        "auto_delete": False,
        "preserve_original_project": True,
        "preserve_original_sequence": True,
        "preserve_all_audio_tracks": True,
        "preserve_subtitles": True,
        "preserve_video_effects": True,
        "split_on_frame_boundaries": True,
        "create_review_sequence": True,
        "generate_validation_report": True,
        "generate_silence_candidate_list": True,
        **config.get("smart_silence_split", {}),
    }
    active_profile = client_profiles.active_project_profile(root)
    if active_profile is not None:
        # R4: the project's client profile silence thresholds replace the
        # configured defaults; explicit command options still win.
        profile_silence = active_profile["settings"]["silence"]
        # Same numeric type as the TOML defaults, so plan consumers see numbers.
        settings["min_silence_gap_seconds"] = float(profile_silence["min_silence_gap_seconds"])
        settings["subtitle_tail_seconds"] = float(profile_silence["subtitle_tail_seconds"])
        print(
            f"클라이언트 프로필 {active_profile['profile_id']}@{active_profile['version']}의 무음 기준을 사용합니다: "
            f"최소 간격 {profile_silence['min_silence_gap_seconds']}초, 자막 꼬리 {profile_silence['subtitle_tail_seconds']}초"
        )
    if args.min_gap is not None:
        settings["min_silence_gap_seconds"] = args.min_gap
    if args.subtitle_tail is not None:
        settings["subtitle_tail_seconds"] = args.subtitle_tail
    if not settings["enabled"]:
        raise ValueError("설정에서 smart_silence_split.enabled=false입니다.")
    if settings.get("auto_delete"):
        raise ValueError("Smart Silence Split은 구간을 자동 삭제하지 않습니다. auto_delete는 false여야 합니다.")
    if settings.get("mode") != "split":
        raise ValueError("smart_silence_split.mode는 현재 split만 지원합니다.")
    required_preservation = (
        "preserve_original_project",
        "preserve_original_sequence",
        "preserve_all_audio_tracks",
        "preserve_subtitles",
        "preserve_video_effects",
        "split_on_frame_boundaries",
        "create_review_sequence",
        "generate_validation_report",
        "generate_silence_candidate_list",
    )
    disabled = [key for key in required_preservation if settings.get(key) is not True]
    if disabled:
        raise ValueError("필수 보존·검증 설정은 true여야 합니다: " + ", ".join(disabled))

    reviewed_srt = root / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
    if not args.input_srt and not args.input_json and not reviewed_srt.is_file():
        _hold_silence_split(root, project_meta.get("project_id"), "reviewed transcript missing")
        # Never fall back to an unreviewed transcript silently: the split plan
        # must follow captions a person has checked against the original audio.
        print(
            "needs_review: 사람 검수를 마친 자막(07_TRANSCRIPTS/transcript_reviewed.srt)이 없어 "
            "Smart Silence 분할 계획을 보류했습니다. 검수본 저장 후 silence-split을 --overwrite로 재실행하세요. resume은 silence-split을 재개하지 않습니다. "
            "검수 전 자막을 의도적으로 쓰려면 --input-srt로 파일을 직접 지정하세요."
        )
        return 2

    edit_map_path = root / "04_ROUGHCUT" / "edit_map.json"
    manifest_path = root / "manifest.json"
    edit_map = _json_read(edit_map_path) if edit_map_path.is_file() else {}
    manifest = _json_read(manifest_path) if manifest_path.is_file() else {}
    fps = _fps_from_project(root, manifest, edit_map, args.fps)
    verification_path = root / "10_REPORTS" / "premiere_subtitle_verification.json"
    verification = _json_read(verification_path) if verification_path.is_file() else {}
    evidence_valid = _has_verified_premiere_subtitles(root, project_meta.get("project_id"))

    if args.premiere_project:
        premiere_project = _resolve_project_input(root, args.premiere_project)
        relative = verification.get("project_path")
        same_verified_path = bool(relative) and same_path(
            premiere_project,
            _resolve_project_input(root, str(relative)),
        )
        saved = verification.get("save_evidence") or {}
        current = file_fingerprint(premiere_project, full_hash=True) if premiere_project.is_file() else {}
        verification_matches = (
            evidence_valid
            and same_verified_path
            and current.get("size_bytes") == saved.get("size_bytes")
            and current.get("sha256") == saved.get("sha256")
        )
    else:
        relative = verification.get("project_path")
        if not evidence_valid or not relative:
            raise ValueError("Premiere 기준본 검증 리포트가 없습니다. --premiere-project와 --sequence-name을 지정하세요.")
        premiere_project = _resolve_project_input(root, relative)
        saved = verification.get("save_evidence") or {}
        current = file_fingerprint(premiere_project, full_hash=True) if premiere_project.is_file() else {}
        verification_matches = (
            premiere_project.is_file()
            and current.get("size_bytes") == saved.get("size_bytes")
            and current.get("sha256") == saved.get("sha256")
        )
        if not verification_matches:
            raise ValueError("Premiere 검증 리포트의 파일 해시가 현재 기준본과 다릅니다. 임의로 최신 파일을 선택하지 않았습니다.")
    if not premiere_project.is_file() or premiere_project.suffix.casefold() != ".prproj":
        raise FileNotFoundError(f"Premiere .prproj 기준본을 찾을 수 없습니다: {premiere_project}")
    try:
        premiere_project.relative_to(root)
    except ValueError as exc:
        raise ValueError("Premiere 기준 프로젝트는 VEA 프로젝트 폴더 안에 있어야 합니다.") from exc

    verified_reference = verification if verification_matches else {}
    sequence_name = args.sequence_name or verified_reference.get("sequence")
    if not sequence_name:
        raise ValueError("시퀀스 이름을 자동으로 확인하지 못했습니다. --sequence-name을 지정하세요.")
    caption_track = args.caption_track or (verified_reference.get("caption_track") or {}).get("name")

    if args.input_json:
        input_path = _resolve_project_input(root, args.input_json)
        cues = read_whisper_json(input_path)
        end_time_kind = "speech_end"
        cue_count = len(cues)
    else:
        input_path = _resolve_project_input(root, args.input_srt, reviewed_srt)
        cues = read_srt(input_path)
        end_time_kind = "subtitle_end"
        cue_count = len(cues)

    sequence_duration: Fraction | None = Fraction(args.sequence_duration) if args.sequence_duration else None
    if sequence_duration is None and verified_reference.get("sequence_duration"):
        sequence_duration = _timecode_seconds(str(verified_reference["sequence_duration"]), fps)
    if sequence_duration is None and edit_map:
        frames = edit_map.get("duration_frames")
        if frames is None:
            frames = max((int(clip.get("timeline_end_frame", 0)) for clip in edit_map.get("clips", [])), default=0)
        if frames:
            sequence_duration = Fraction(int(frames), 1) / fps

    instructions_path = root / "03_ANALYSIS" / "instructions.json"
    instructions_data = _json_read(instructions_path) if instructions_path.is_file() else None
    cut_frames: set[int] = set()
    for clip in edit_map.get("clips", []):
        for key in ("timeline_start_frame", "timeline_end_frame"):
            if clip.get(key) is not None:
                cut_frames.add(int(clip[key]))
    settings_signature = {
        "project_id": project_meta.get("project_id"),
        "verification": verification,
        "premiere_project": str(premiere_project),
        "premiere_project_sha256": file_fingerprint(premiere_project, full_hash=True)["sha256"],
        "sequence_name": sequence_name,
        "fps": f"{fps.numerator}/{fps.denominator}",
        "sequence_duration_seconds": str(sequence_duration) if sequence_duration is not None else None,
        "input_path": str(input_path),
        "input_fingerprint": file_fingerprint(input_path, full_hash=True),
        "end_time_kind": end_time_kind,
        "settings": settings,
        "premiere_split_api": "SequenceEditor.createRazorTrackAction@27.1+",
        "client_profile": client_profiles.identity(active_profile) if active_profile is not None else None,
        # R3: a changed request or rough cut changes which ranges are preserved.
        "instructions_fingerprint": file_fingerprint(instructions_path, full_hash=True) if instructions_path.is_file() else None,
        "edit_map_fingerprint": file_fingerprint(edit_map_path, full_hash=True) if edit_map_path.is_file() else None,
    }
    signature = canonical_hash(settings_signature)
    analysis = analyze_caption_gaps(
        cues,
        fps=fps,
        min_gap_seconds=Fraction(str(settings["min_silence_gap_seconds"])),
        subtitle_tail_seconds=Fraction(str(settings["subtitle_tail_seconds"])),
        end_time_kind=end_time_kind,
        sequence_duration_seconds=sequence_duration,
        existing_cut_frames=cut_frames,
        edit_map=edit_map,
    )
    analysis = apply_instruction_guards(analysis, edit_map=edit_map, instructions=instructions_data)
    if verification_matches and verified_reference.get("cue_count") is not None and int(verified_reference["cue_count"]) != cue_count:
        analysis.update(
            {
                "status": "needs_review",
                "blocked": True,
                "candidate_count": 0,
                "candidates": [],
            }
        )
        analysis.setdefault("issues", []).append(
            {
                "code": "verified_caption_count_mismatch",
                "message": f"검증된 C1 자막 {verified_reference['cue_count']}개와 입력 자막 {cue_count}개가 다릅니다.",
            }
        )

    generated_at = now_kst().isoformat(timespec="seconds")
    report_dir = root / "10_REPORTS"
    report_dir.mkdir(parents=True, exist_ok=True)
    candidates_json = report_dir / "silence_candidates.json"
    candidates_csv = report_dir / "silence_candidates.csv"
    plan_path = report_dir / "silence_split_plan.json"
    validation_path = report_dir / "silence_split_validation.md"
    outputs = [candidates_json, candidates_csv, plan_path, validation_path]
    checkpoint = Checkpoint(root, project_id=project_meta.get("project_id"))
    if analysis.get("blocked") and plan_path.is_file():
        _hold_silence_split(root, project_meta.get("project_id"), "silence analysis requires review")
        checkpoint = Checkpoint(root, project_id=project_meta.get("project_id"))
    if checkpoint.cached("silence_split_analysis", signature, outputs):
        index = refresh_project_versions(root)
        _update_silence_split_manifest(
            root,
            plan_path=plan_path,
            candidate_json=candidates_json,
            candidate_csv=candidates_csv,
            validation_path=validation_path,
            version_index=index,
        )
        print(f"무음 후보 분석은 기존 체크포인트에서 재사용했습니다: {candidates_json}")
        print(f"최신 작업 후보: {index.get('latest_working_version') or '없음'}")
        print(f"최신 검증본: {index.get('latest_verified_version') or '없음'}")
        return 0 if not analysis.get("blocked") else 2
    existing_outputs = [str(path) for path in outputs if path.exists()]
    if existing_outputs and not args.overwrite:
        raise FileExistsError(
            "Smart Silence Split 산출물이 이미 있습니다. 다른 프로젝트 사본을 쓰거나, 입력을 바꿔 갱신할 때만 "
            "--overwrite를 지정하세요: " + ", ".join(existing_outputs)
        )

    existing_boundaries = set(cut_frames)
    project_name = str(project_meta.get("title") or root.name)
    output_folder = root / "08_PREMIERE"
    suggested_filename = version_filename(project_name, "REVIEW", ".prproj", directory=output_folder)
    input_fp = file_fingerprint(input_path, full_hash=True)
    plan = {
        "schema_version": 1,
        "reviewed_input": input_path.resolve() == reviewed_srt.resolve() and reviewed_srt.is_file(),
        "validation_status": "needs_review" if analysis.get("blocked") else "analysis_ready",
        "project_id": project_meta.get("project_id"),
        "project_name": project_name,
        "project_dir": str(root),
        "generated_at": generated_at,
        "input": {
            "path": str(input_path),
            "sha256": input_fp.get("sha256"),
            "cue_count": cue_count,
            "end_time_kind": end_time_kind,
            "time_policy": analysis.get("time_source"),
            "tail_added_seconds": analysis.get("tail_added_seconds", 0.0),
        },
        "premiere_project": {
            "path": str(premiere_project),
            "relative_path": premiere_project.relative_to(root).as_posix(),
            "sha256": settings_signature["premiere_project_sha256"],
            "verified_reference": verification_matches,
            "sequence_name": sequence_name,
            "caption_track_name": caption_track,
            "verified_caption_count": verified_reference.get("cue_count") if verification_matches else None,
            "sequence_duration_seconds": float(sequence_duration) if sequence_duration is not None else None,
        },
        "fps": analysis["fps"],
        "settings": settings,
        "analysis": analysis,
        "candidate_json": str(candidates_json),
        "candidate_csv": str(candidates_csv),
        "suggested_output_folder": str(output_folder),
        "suggested_output_filename": suggested_filename,
        "actions": {
            "requested_mode": "split",
            "implemented_mode": "split_with_review_marker_fallback",
            "create_review_sequence": bool(settings.get("create_review_sequence", True)),
            "split_supported_by_documented_premiere_uxp_api": True,
            "split_api": {
                "method": "SequenceEditor.createRazorTrackAction",
                "minimum_premiere_version": "27.1.0",
                "runtime_feature_detection": True,
                "unsupported_host_behavior": "review_markers_only",
                "track_policy": "explicit_video_and_optional_audio_tracks; linked_items_follow_video",
            },
            "auto_delete": False,
            "preserve_original_project": True,
            "preserve_original_sequence": True,
            "preserve_all_audio_tracks": True,
            "preserve_subtitles": True,
            "preserve_video_effects": True,
            "reason": "Razor API는 Premiere 27.1+에서 사용할 수 있습니다. 패널이 런타임 지원 여부를 확인하며 미지원 버전에서는 검토 마커만 추가합니다.",
        },
        "validation_status": "analysis_ready" if not analysis.get("blocked") else "needs_review",
    }
    payload = {
        **analysis,
        "project_id": project_meta.get("project_id"),
        "project_name": project_name,
        "generated_at": generated_at,
        "input_file": str(input_path),
        "input_sha256": input_fp.get("sha256"),
        "end_time_kind": end_time_kind,
        "sequence_name": sequence_name,
        "caption_track_name": caption_track,
        "premiere_project": str(premiere_project),
        "premiere_project_verified_reference": verification_matches,
        "settings_signature": signature,
        "split_application_status": "not_applied",
        "auto_delete": False,
    }
    lines = [
        "# Smart Silence Split 검증 보고서",
        "",
        f"- VEA 프로젝트: `{root}` ({project_meta.get('project_id') or 'ID 미기록'})",
        f"- Premiere 기준본: `{premiere_project.relative_to(root).as_posix()}`",
        f"- 기준본 검증 일치: {'예' if verification_matches else '아니요'}",
        f"- 시퀀스: {sequence_name}",
        f"- 입력 자막: `{input_path.relative_to(root).as_posix() if input_path.is_relative_to(root) else input_path}` ({cue_count}개)",
        f"- 시간 해석: {analysis.get('time_source')}",
        f"- 추가 자막 여유: {analysis.get('tail_added_seconds', 0.0):g}초",
        f"- FPS: {fps.numerator}/{fps.denominator}",
        f"- 최소 후보 간격: {analysis.get('minimum_gap_seconds', float(settings['min_silence_gap_seconds'])):g}초",
        f"- 자막 사이 후보: {sum(1 for item in analysis.get('candidates', []) if item.get('candidate_type') == 'inter_caption')}개",
        f"- 시퀀스 시작/끝 검토 후보: {sum(1 for item in analysis.get('candidates', []) if item.get('candidate_type') != 'inter_caption')}개",
        "- 실제 클립 분할: 미수행",
        "- 자동 삭제: 하지 않음",
        "- Premiere UXP 공개 API 분할 지원: `SequenceEditor.createRazorTrackAction`은 Premiere 27.1+부터 제공됩니다.",
        "- 패널은 런타임에 API를 확인합니다. 미지원 버전에서는 마커 전용 REVIEW 사본으로 후퇴하며 임의 명령을 호출하지 않습니다.",
        "",
        "## 후보 목록",
        "",
    ]
    if analysis.get("candidates"):
        for item in analysis["candidates"]:
            lines.append(
                f"- {item['candidate_id']}: {item['sequence_start']}–{item['sequence_end']}초, "
                f"{item['duration_seconds']:.3f}초 ({item['validation_status']})"
            )
    else:
        lines.append("후보가 없거나 입력 검증 때문에 계산을 보류했습니다.")
    if analysis.get("protected_candidates"):
        lines.extend(["", "## 의뢰서 보존 구간으로 제외한 후보", ""])
        for item in analysis["protected_candidates"]:
            owners = ", ".join(str(value) for value in item.get("protected_by_orderings", []))
            lines.append(
                f"- {item['candidate_id']}: {item['sequence_start']}–{item['sequence_end']}초 "
                f"(보존 지시 {owners}, 분할하지 않음)"
            )
    if analysis.get("issues"):
        lines.extend(["", "## 확인 필요", ""])
        lines.extend(f"- {item.get('code', 'issue')}: {item.get('message', '')}" for item in analysis["issues"])
    lines.extend(
        [
            "",
            "## Premiere 처리 상태",
            "",
            f"- UXP 실행 계획: `{plan_path}`",
            f"- 제안 파일명: `{suggested_filename}`",
            "- Premiere에서 복제 시퀀스, 가능한 컷, 마커가 저장된 뒤 `vea project register`로 새 파일을 인덱스에 등록합니다.",
            "- 기존 .prproj, 시퀀스, 자막, 효과, 원본 영상·오디오는 변경하지 않았습니다.",
            "",
        ]
    )

    checkpoint.start("silence_split_analysis", signature, outputs)
    try:
        write_candidate_artifacts(payload, json_path=candidates_json, csv_path=candidates_csv)
        atomic_write_json(plan_path, plan)
        atomic_write_text(validation_path, "\n".join(lines), encoding="utf-8")
        checkpoint.complete(
            "silence_split_analysis",
            {
                "candidate_count": len(analysis.get("candidates", [])),
                "split_applied": False,
                "plan": str(plan_path.relative_to(root)),
            },
        )
    except Exception as exc:
        checkpoint.fail("silence_split_analysis", exc)
        raise

    index = refresh_project_versions(root)
    _update_silence_split_manifest(
        root,
        plan_path=plan_path,
        candidate_json=candidates_json,
        candidate_csv=candidates_csv,
        validation_path=validation_path,
        version_index=index,
    )
    print(f"무음 후보 JSON: {candidates_json}")
    print(f"무음 후보 CSV: {candidates_csv}")
    print(f"Premiere 검토 작업 계획: {plan_path}")
    print(f"검증 보고서: {validation_path}")
    print(
        f"후보 {len(analysis.get('candidates', []))}개 | "
        "분할 API 최소 Premiere 27.1 (실행 시 런타임 확인) | 분석 단계 분할 미적용 | 자동 삭제 안 함"
    )
    print(f"최신 작업 후보: {index.get('latest_working_version') or '없음'}")
    print(f"최신 검증본: {index.get('latest_verified_version') or '없음'}")
    return 2 if analysis.get("blocked") else 0


def _command_project_versions(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    action = args.project_action
    if action == "register":
        version_file = Path(args.file).expanduser()
        if not version_file.is_absolute():
            version_file = root / version_file
        record = register_project_version(
            root,
            version_file,
            stage=args.stage,
            source_version=args.source_version,
            validation_status=args.validation_status,
            notes=args.notes,
            set_current=args.set_current,
        )
        if version_file.suffix.casefold() == ".prproj":
            metadata_path = root / "project.json"
            if metadata_path.is_file():
                metadata = _json_read(metadata_path)
                metadata["latest_premiere_project"] = record["file_path"]
                metadata["progress_status"] = "premiere_review_pending"
                metadata["last_run_at"] = datetime.now(timezone.utc).isoformat()
                metadata["next_step"] = "Premiere에서 프로젝트를 열어 미디어·시퀀스·재생을 확인하고 검증 상태를 기록"
                atomic_write_json(metadata_path, metadata)
        silence_result = _attach_silence_review_result(root, version_file)
        print(f"프로젝트 버전을 등록했습니다: {record['file_path']} ({record['stage']}, {record['validation_status']})")
        if silence_result:
            if silence_result.get("split_applied"):
                print(
                    "Smart Silence Split 검토 결과 연결: "
                    f"마커 {silence_result['marker_count']}개, 완결 분할 후보 {silence_result.get('candidate_split_count', 0)}개"
                )
            else:
                print(
                    "Smart Silence Split 검토 결과 연결: "
                    f"마커 {silence_result['marker_count']}개, 분할 상태 {silence_result.get('split_status', 'unknown')}"
                )
            report_path_value = silence_result.get("report_path")
            review_path_value = silence_result.get("registered_project_file")
            if isinstance(report_path_value, str) and isinstance(review_path_value, str):
                report_file = root / report_path_value
                review_file = root / review_path_value
                checkpoint = Checkpoint(root, project_id=silence_result.get("project_id"))
                checkpoint.start(
                    "silence_split_review",
                    canonical_hash(
                        {
                            "result": file_fingerprint(report_file, full_hash=True),
                            "review_project": file_fingerprint(review_file, full_hash=True),
                        }
                    ),
                    [report_file, review_file],
                )
                checkpoint.complete(
                    "silence_split_review",
                    {
                        "status": silence_result.get("status"),
                        "result_path": report_path_value,
                        "review_project_path": review_path_value,
                        "review_sequence_name": silence_result.get("review_sequence_name"),
                        "candidate_count": silence_result.get("candidate_count"),
                        "marker_count": silence_result.get("marker_count"),
                        "split_applied": silence_result.get("split_applied"),
                        "split_status": silence_result.get("split_status"),
                        "caption_count_delta": silence_result.get("caption_count_delta"),
                        "validation_status": silence_result.get("validation_status"),
                    },
                )
            version_index = refresh_project_versions(root)
            _update_silence_split_manifest(
                root,
                plan_path=root / "10_REPORTS" / "silence_split_plan.json",
                candidate_json=root / "10_REPORTS" / "silence_candidates.json",
                candidate_csv=root / "10_REPORTS" / "silence_candidates.csv",
                validation_path=root / "10_REPORTS" / "silence_split_validation.md",
                version_index=version_index,
            )
        else:
            refresh_codex_handoff_report(root)
        return 0
    if action == "verify":
        results = verify_project_versions(root)
        failed = [item for item in results if item["status"] != "integrity_ok"]
        for item in results:
            print(f"{item['status']}: {item['file_path']} (Premiere 검증 상태: {item.get('validation_status', 'unknown')})")
        if not results:
            print("인덱스에 Premiere 프로젝트/XML 파일이 없습니다.")
        print("무결성 확인과 Premiere에서의 실제 호환성 검증은 별개입니다.")
        return 2 if failed else 0
    index = refresh_project_versions(root)
    if action == "versions":
        for item in sorted(index["versions"], key=lambda entry: entry.get("last_modified_at") or "", reverse=True):
            print(
                f"{item['last_modified_at'] or '시간 미상'} | {item['stage'] or 'UNKNOWN'} | "
                f"{item['validation_status']} | {item['file_path']}"
            )
        return 0
    if action == "latest":
        integrity_by_path = {
            item["file_path"]: item
            for item in verify_project_versions(root)
        }
        print(f"최신 작업 후보: {index.get('latest_working_version') or '없음'}")
        if index.get("latest_working_version"):
            match = next(item for item in index["versions"] if item["file_path"] == index["latest_working_version"])
            integrity = integrity_by_path.get(match["file_path"], {})
            print(
                f"  수정: {match.get('last_modified_at')} | Premiere 검증: {match.get('validation_status')}"
                f" | 파일 무결성: {integrity.get('status', 'unknown')}"
            )
            if integrity.get("status") != "integrity_ok":
                print(
                    f"  기록 크기/SHA-256: {match.get('file_size_bytes')} bytes / {match.get('file_hash')}"
                    f" | 현재 크기/SHA-256: {integrity.get('file_size_bytes', '확인 불가')} bytes / "
                    f"{integrity.get('file_hash', '확인 불가')}"
                )
        print(f"최신 자동 저장본: {index.get('latest_autosave_version') or '없음'}")
        if index.get("latest_autosave_version"):
            autosave_integrity = integrity_by_path.get(index["latest_autosave_version"], {})
            print(f"  파일 무결성: {autosave_integrity.get('status', 'unknown')}")
        print(f"최신 검증본: {index.get('latest_verified_version') or '없음'}")
        print(f"최신 내보내기: {index.get('latest_export_version') or '없음'}")
        if index.get("latest_verified_version"):
            match = next(item for item in index["versions"] if item["file_path"] == index["latest_verified_version"])
            integrity = integrity_by_path.get(match["file_path"], {})
            print(
                f"  수정: {match.get('last_modified_at')} | Premiere 검증: {match.get('validation_status')}"
                f" | 파일 무결성: {integrity.get('status', 'unknown')} | SHA-256: {match['file_hash']}"
            )
        return 0
    if action == "status":
        print(f"프로젝트: {index.get('project_name')} | ID: {index.get('project_id') or '미기록'}")
        print(f"상태: {index.get('status')}")
        print(f"생성 시각: {index.get('created_at') or '확인 불가'}")
        print(f"현재 작업본(명시 선택): {index.get('current_working_version') or '미선택'}")
        print(f"최신 작업 후보: {index.get('latest_working_version') or '없음'}")
        print(f"최신 검증본: {index.get('latest_verified_version') or '없음'}")
        print(f"최신 내보내기: {index.get('latest_export_version') or '없음'}")
        return 0
    if action == "open-latest":
        from .versioning import open_project_version

        relative = index.get("latest_verified_version") if args.verified else index.get("latest_working_version")
        if not relative:
            raise FileNotFoundError("열 프로젝트 버전을 찾지 못했습니다.")
        target = (root / relative).resolve()
        open_project_version(target)
        print(f"Premiere 프로젝트를 열도록 요청했습니다: {target}")
        return 0
    if action == "index":
        print(f"프로젝트 버전 인덱스: {root / 'project_versions.json'}")
        print(f"등록된 프로젝트 파일: {len(index['versions'])}개")
        return 0
    raise ValueError(f"지원하지 않는 프로젝트 버전 명령입니다: {action}")


def _attach_silence_review_result(root: Path, review_project: Path) -> dict[str, Any] | None:
    plan_path = root / "10_REPORTS" / "silence_split_plan.json"
    if not plan_path.is_file():
        return None
    plan = _json_read(plan_path)
    if plan.get("project_id") != (_json_read(root / "project.json").get("project_id")):
        return None
    if not review_project.is_file() or review_project.suffix.casefold() != ".prproj":
        return None
    expected_source = (plan.get("premiere_project") or {}).get("path")
    expected_count = len((plan.get("analysis") or {}).get("candidates") or [])
    if not isinstance(expected_source, str) or not expected_source:
        return None
    report_dir = root / "10_REPORTS"
    matches: list[dict[str, Any]] = []
    for result_path in report_dir.glob("silence_split_premiere_result_*.json"):
        try:
            result = _json_read(result_path)
        except (OSError, json.JSONDecodeError):
            continue
        if (
            result.get("schema_version") == 1
            and result.get("status") == "saved_pending_reopen_review"
            and result.get("project_id") == plan.get("project_id")
            and result.get("project_openable_check") is True
            and isinstance(result.get("split_applied"), bool)
            and result.get("actual_mode") in {"split_with_markers", "review_markers_only"}
            and isinstance(result.get("split_status"), str)
            and result.get("auto_delete") is False
            and result.get("candidate_count") == expected_count
            and result.get("marker_count") == expected_count
            and same_path(str(result.get("source_project_path", "")), str(expected_source or ""))
            and same_path(str(result.get("review_project_path", "")), str(review_project))
        ):
            result["report_path"] = result_path.relative_to(root).as_posix()
            matches.append(result)
    if len(matches) != 1:
        return None
    result = matches[0]
    result["registered"] = True
    result["registered_project_file"] = review_project.relative_to(root).as_posix()
    result["validation_status"] = "pending"
    plan["premiere_result"] = result
    actions = plan.setdefault("actions", {})
    actions["review_markers_added"] = result["marker_count"]
    actions["split_applied"] = bool(result.get("split_applied"))
    actions["split_status"] = result.get("split_status")
    actions["split_method"] = result.get("split_method")
    actions["cut_action_count"] = int(result.get("cut_action_count") or 0)
    actions["candidate_split_count"] = int(result.get("candidate_split_count") or 0)
    actions["target_tracks"] = result.get("target_tracks") or []
    atomic_write_json(plan_path, plan)
    return result


def _command_report(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    refresh_project_versions(root)
    checkpoint_path = root / "checkpoint.json"
    if checkpoint_path.exists():
        checkpoint = _json_read(checkpoint_path)
        print(f"프로젝트 ID: {checkpoint.get('project_id')}")
        print(f"현재 단계: {checkpoint.get('current_stage') or '없음'}")
        for name, stage in checkpoint.get("stages", {}).items():
            print(f"  {name}: {stage.get('status')} {stage.get('error') or ''}")
    for relative in (
        "04_ROUGHCUT/roughcut.xml",
        "04_ROUGHCUT/edit_map.json",
        "05_AUDIO/roughcut_voice.wav",
        "manifest.json",
        "07_TRANSCRIPTS/transcript.srt",
    ):
        print(f"{'있음' if (root / relative).exists() else '없음'}: {relative}")
    report = root / "10_REPORTS" / "validation.md"
    if report.exists():
        print(f"검증 리포트: {report}")
    codex_report = refresh_codex_handoff_report(root)
    print(f"Codex 전달 보고서: {codex_report}")
    return 0


def _command_export_timeline_ir(args: argparse.Namespace) -> int:
    if args.overwrite:
        raise TimelineExportError(
            "export-timeline-ir --overwrite는 지원 중단됐습니다. TimelineIR는 같은 이름을 교체하지 않으니 "
            "다른 이름이나 버전을 붙인 새 경로를 --output으로 지정하세요(예: 04_ROUGHCUT/timeline_ir_v2.json)."
        )
    target = export_timeline_ir(args.project_dir, args.output)
    print(f"TimelineIR v1: {target}")
    print("공통 계약 contracts-v1.schema.json#/$defs/TimelineIR 형식입니다. 원본 미디어와 러프컷 XML은 바꾸지 않았습니다.")
    return 0


def _command_premiere_video_only_xml(args: argparse.Namespace) -> int:
    output = export_video_only_source_xml(
        args.input_xml,
        args.output,
        source_file_id=args.source_file_id,
        overwrite=args.overwrite,
    )
    print(f"영상 전용 원본 XML: {output}")
    print("시퀀스 오디오는 검증된 오디오 전용 sidecar 참조를 유지했습니다.")
    return 0


def _command_premiere_handoff(args: argparse.Namespace) -> int:
    """R5: approve one plan, build the editable Premiere bundle, verify host observations."""
    root = Path(args.project_dir).expanduser().resolve()
    action = args.premiere_handoff_command
    if action in {"preview", "approve"}:
        options = {
            "subtitle": args.srt,
            "subtitle_timebase": args.srt_timebase,
            "checkpoints": args.checkpoint,
            "source_checkpoints": args.source_checkpoint,
            "sequence_name": args.sequence_name,
        }
        try:
            if action == "preview":
                plan, binding, notes = premiere_handoff.preview_plan(root, **options)
            else:
                approved = premiere_handoff.approve_plan(root, **options)
                plan, binding, notes = approved["plan"], approved["approval"]["binding"], []
        except premiere_handoff.HandoffError as exc:
            print(f"인계 계획 보류: {exc}")
            return 2
        fps = FrameRate.parse(Fraction(plan["fps"]["numerator"], plan["fps"]["denominator"]))
        print(f"계획 ID: {plan['plan_id']}")
        print(f"시퀀스: {plan['sequence_name']} ({len(plan['clips'])}개 컷, FPS {fps.value})")
        print(f"자막: {plan['subtitle']['path']} (시간 기준 {plan['subtitle']['timebase']})")
        print(f"Premiere 출력 오디오 스트림: {plan['output_audio_global_stream_indexes']}")
        for point in plan["checkpoints"]:
            print(f"- 검사점 {point['id']}: 출력 {premiere_handoff.frames_to_timecode(point['output_frame'], fps)}")
        for note in notes:
            print(f"- 확인 필요: {note}")
        if action == "preview":
            print(json.dumps(binding, ensure_ascii=False, indent=2))
            print("미리보기입니다. 확인 후 `vea premiere-handoff approve`로 승인하세요.")
            return 2 if notes else 0
        print(f"승인 ID: {approved['approval']['approval_id']}")
        print(f"승인 기록: {root / premiere_handoff.APPROVAL_FILE}")
        print("다음: `vea premiere-handoff build`로 XML·컷 이후 SRT·시간 대응표·누락 미디어 보고서를 만드세요.")
        return 0
    if action == "build":
        try:
            result = premiere_handoff.build_bundle(root)
        except premiere_handoff.ApprovalProblem as exc:
            print(f"인계 생성 거부 ({exc.code}): {exc}")
            if exc.changed_fields:
                print(f"바뀐 항목: {', '.join(exc.changed_fields)}")
            return 2
        except premiere_handoff.HandoffError as exc:
            print(f"인계 생성 보류: {exc}")
            return 2
        manifest = result["manifest"]
        folder = result["folder"]
        print(("기존 인계 묶음 확인(변경 없음): " if result["reused"] else "인계 묶음 생성: ") + str(folder))
        for name in premiere_handoff.BUNDLE_FILES.values():
            print(f"- {name}")
        print(f"자막 {manifest['cue_count']}개 (컷으로 제외 {manifest['dropped_cue_count']}개), 컷 {manifest['clip_count']}개")
        if result["status"] != "ready":
            media_check = result["media_check"]
            print(f"누락·변경 미디어 {media_check['missing_count']}건 — 인계 보류: {root / premiere_handoff.MEDIA_CHECK_REPORT}")
            for entry in media_check["entries"]:
                if entry["status"] != "present":
                    print(f"- {entry['status']}: {entry.get('name') or entry.get('path')}")
            print("기존 묶음은 그대로 두었습니다. 원본을 되돌리거나 `vea relink` 후 새로 승인·생성하세요.")
            return 2
        print("Premiere에서 XML과 SRT를 가져온 뒤 observation_template.json을 채워 `vea premiere-handoff verify`로 대조하세요.")
        return 0
    report = premiere_handoff.verify_observation(root, args.observation)
    print(f"Premiere 인계 대조: {report['status']}")
    for problem in report.get("problems", []) + report.get("identity_problems", []):
        print(f"- {problem}")
    for failure in (report.get("comparison") or {}).get("failures", []):
        print(f"- {failure}")
    print(f"결과: {root / premiere_handoff.REPORT_JSON}")
    return 0 if report["status"] == "verified" else 2


def _saved_hash_media_policy(root: Path, request: dict[str, Any]) -> bool | None:
    value = request.get("hash_media")
    if isinstance(value, bool):
        return value
    try:
        metadata = _json_read(root / "project.json")
    except (OSError, json.JSONDecodeError, AttributeError):
        return None
    source_fingerprint = metadata.get("source_fingerprint") if isinstance(metadata, dict) else None
    hash_mode = source_fingerprint.get("hash_mode") if isinstance(source_fingerprint, dict) else None
    if hash_mode in {"stat", "sha256"}:
        return hash_mode == "sha256"
    return None


def _command_resume(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    request_path = root / "02_INSTRUCTIONS" / "request.json"
    if not request_path.is_file():
        raise FileNotFoundError("재개할 요청 정보가 없습니다. vea prepare부터 실행하세요.")
    request = _json_read(request_path)
    resume_hash_media_policy = _saved_hash_media_policy(root, request)
    if args.transcribe:
        transcribe_args = argparse.Namespace(
            project_dir=str(root),
            audio=getattr(args, "audio", None),
            full_source=getattr(args, "full_source", False),
            audio_stream_index=getattr(args, "audio_stream_index", None),
            model=args.model,
            fallback_models=args.fallback_models,
            device=args.device,
            compute_type=args.compute_type,
            language=args.language,
            beam_size=args.beam_size,
            chunk_seconds=args.chunk_seconds,
            word_timestamps=args.word_timestamps,
            glossary=args.glossary,
            cpu_fallback=args.cpu_fallback,
            backend=getattr(args, "backend", None),
            transcript_name=args.transcript_name,
            allow_non_windows=args.allow_non_windows,
            config=args.config or (str(root / request["config_file"]) if request.get("config_file") else None),
            profile=getattr(args, "profile", None),
        )
        return _command_transcribe(transcribe_args)
    prepare_args = argparse.Namespace(
        source=request["source"],
        instructions=None,
        instructions_file=str(root / request["instruction_file"]),
        preserve_client_request=True,
        request_instruction_file=request["instruction_file"],
        project_dir=str(root),
        title=request.get("title"),
        fps=request.get("fps"),
        include_source=bool(request.get("include_source", False)),
        hash_media=bool(args.hash_media or request.get("hash_media", False)),
        resume_hash_media_policy=resume_hash_media_policy,
        sample_rate=args.sample_rate,
        crossfade_ms=args.crossfade_ms,
        audio_streams=None,
        config=args.config or (str(root / request["config_file"]) if request.get("config_file") else None),
        profile=getattr(args, "profile", None),
        search_root=None,
    )
    return _command_prepare(prepare_args)


def _command_roughcut(args: argparse.Namespace) -> int:
    root = Path(args.project_dir).expanduser().resolve()
    request = _json_read(root / "02_INSTRUCTIONS" / "request.json")
    prepare_args = argparse.Namespace(
        source=request["source"],
        instructions=None,
        instructions_file=str(root / request["instruction_file"]),
        preserve_client_request=True,
        request_instruction_file=request["instruction_file"],
        project_dir=str(root),
        search_root=None,
        title=request.get("title"),
        fps=request.get("fps"),
        include_source=bool(request.get("include_source", False)),
        hash_media=bool(args.hash_media or request.get("hash_media", False)),
        resume_hash_media_policy=_saved_hash_media_policy(root, request),
        sample_rate=None,
        crossfade_ms=None,
        audio_streams=None,
        config=(str(root / request["config_file"]) if request.get("config_file") else None),
        profile=getattr(args, "profile", None),
    )
    return _command_prepare(prepare_args)


def _doctor_backend_report(config_result: ConfigResult, override: Any) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Availability of every backend, and of the one requested (if any)."""
    backends = all_backend_availability()
    request = requested_backend(config_result, override)
    if request is None:
        return backends, None
    value, origin = request
    # Same shared value check as the transcription settings, then the name.
    problem = check_transcription_value("backend", value) or check_backend_name(value)
    if problem is not None:
        return backends, {
            "name": value if isinstance(value, str) else repr(value),
            "origin": origin,
            "available": False,
            "problem": f"transcription.backend={value!r}({origin})은 {problem.message}",
        }
    availability = backend_availability(value)
    return backends, {
        "name": value,
        "origin": origin,
        "available": bool(availability["installed"]),
        "problem": None if availability["installed"] else f"요청한 전사 backend {value}를 사용할 수 없습니다: 설치되지 않음",
    }


def _command_doctor(args: argparse.Namespace) -> int:
    config_result = _load_config_result(getattr(args, "config", None), profile=getattr(args, "profile", None))
    config = config_result.values
    environment = collect_environment(
        code_root=_code_root(),
        config=config,
        workspace_root=getattr(args, "video_workspace_root", None),
    )
    backends, requested = _doctor_backend_report(config_result, getattr(args, "backend", None))
    environment["transcription"]["backends"] = backends
    environment["transcription"]["requested_backend"] = requested
    # A requested backend that is missing fails the check; doctor never
    # suggests or switches to another backend on its own.
    exit_code = 2 if requested is not None and not requested["available"] else 0
    if getattr(args, "json", False):
        print(json.dumps(environment, ensure_ascii=True, indent=2))
        return exit_code
    print(f"VEA {__version__} | Python {sys.version.split()[0]} | OS {sys.platform}")
    for binary in ("ffmpeg", "ffprobe"):
        try:
            path = require_binary(binary)
            print(f"{binary}: {path}")
        except Exception as exc:
            print(f"{binary}: 없음 ({exc})")
    try:
        import faster_whisper

        print(f"faster-whisper: 설치됨 ({getattr(faster_whisper, '__version__', 'version unknown')})")
    except ImportError:
        print("faster-whisper: 미설치 (Windows/macOS 전사용 선택 의존성)")
    try:
        ctranslate2 = __import__("ctranslate2")
    except ImportError:
        print("CTranslate2: 미설치 (faster-whisper 전사 의존성)")
    except Exception as exc:
        print(f"CTranslate2: import 실패 ({type(exc).__name__}: {exc})")
    else:
        print(f"CTranslate2: {getattr(ctranslate2, '__version__', 'version unknown')}")
        try:
            cuda_count = int(ctranslate2.get_cuda_device_count())
            print(f"CUDA 장치 수: {cuda_count}")
            if cuda_count:
                compute_types = sorted(ctranslate2.get_supported_compute_types("cuda"))
                print(f"CUDA 지원 정밀도: {', '.join(compute_types)}")
        except Exception as exc:
            print(f"CUDA/CTranslate2 런타임 검사 실패: {type(exc).__name__}: {exc}")
    try:
        nvidia_smi = require_binary("nvidia-smi")
    except Exception:
        print("NVIDIA 드라이버 정보: nvidia-smi를 찾지 못했습니다.")
    else:
        try:
            result = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,driver_version,memory.total,memory.free",
                    "--format=csv,noheader",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                print("NVIDIA GPU (name, driver, VRAM total/free):")
                for line in result.stdout.splitlines():
                    print(f"  {line.strip()}")
            else:
                print(f"NVIDIA 드라이버 조회 실패: {result.stderr.strip() or result.returncode}")
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"NVIDIA 드라이버 조회 실패: {type(exc).__name__}: {exc}")
    print(f"CPU 논리 프로세서: {environment['cpu']['logical_processors'] or '확인 불가'}")
    memory_bytes = environment["memory"].get("total_bytes")
    print(f"RAM: {memory_bytes / (1024 ** 3):.1f} GiB" if memory_bytes else "RAM: 확인 불가")
    print(f"전사 권장 장치: {environment['transcription']['recommended_device']}")
    for item in backends:
        if item["installed"]:
            print(f"전사 backend {item['name']}: 사용 가능 ({item['version']})")
        else:
            print(f"전사 backend {item['name']}: 사용 불가 (설치되지 않음)")
    if requested is not None:
        if requested["available"]:
            print(f"요청한 전사 backend {requested['name']}: 사용 가능 ← {requested['origin']}")
        else:
            print(f"오류: {requested['problem']}. 다른 backend로 바꾸지 않습니다.")
    workspace = environment["video_workspace"]
    if workspace.get("status") == "resolved":
        print(f"영상 프로젝트 루트: {workspace['projects_root']}")
    else:
        print("영상 프로젝트 루트: 미연결 — 프로젝트 생성 시 현재 폴더로 대체하지 않습니다.")
    return exit_code


# ---------------------------------------------------------------------------
# R7 (AMO-11): self-service install, license, recovery, diagnostics, sample

# Commands that must work without a license so a user can install, check,
# activate and recover alone.
LICENSE_EXEMPT_COMMANDS = frozenset({"doctor", "config", "setup", "license", "recover", "diagnostics", "sample"})


def _language(args: argparse.Namespace) -> str:
    return recovery.resolve_language(getattr(args, "lang", None))


def _print_recovery(code: str, language: str, detail: str | None = None) -> None:
    for line in recovery.format_guidance(code, language, detail):
        print(line, file=sys.stderr)


def _setup_report(args: argparse.Namespace) -> dict[str, Any]:
    config_result = _load_config_result(getattr(args, "config", None), profile=getattr(args, "profile", None))
    return setup_check.run_checks(
        config=config_result.values,
        workspace_root=getattr(args, "video_workspace_root", None),
    )


def _command_setup_check(args: argparse.Namespace) -> int:
    language = _language(args)
    report = _setup_report(args)
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return setup_check.exit_code(report)
    label = {"pass": "통과", "warn": "경고", "fail": "실패", "skip": "건너뜀"}
    if language == "en":
        label = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    print(f"VEA {report['vea_version']} ({report['build_channel']}) setup check")
    for item in report["checks"]:
        print(f"[{label[item['status']]}] {item['id']}: {item['detail']}")
    for item in report["checks"]:
        if item["code"]:
            for line in recovery.format_guidance(item["code"], language):
                print(line)
    summary = {"pass": "모든 필수 검사 통과", "warn": "필수 검사 통과(일부 기능 제한)", "fail": "필수 검사 실패"}
    if language == "en":
        summary = {"pass": "All required checks passed", "warn": "Required checks passed (some features limited)", "fail": "Required checks failed"}
    print(summary[report["status"]])
    return setup_check.exit_code(report)


def _license_status_lines(status: licensing.LicenseStatus, language: str) -> list[str]:
    if status.valid:
        remaining = ""
        if status.days_remaining is not None:
            remaining = f", {status.days_remaining}일 남음" if language == "ko" else f", {status.days_remaining} days left"
        environment = "" if status.environment == "production" else f" [{status.environment}]"
        if language == "en":
            return [f"License: {status.edition}{environment} activated (offline re-verification){remaining}"]
        return [f"라이선스: {status.edition}{environment} 인증됨(오프라인 재확인){remaining}"]
    if not status.required and status.code == "LICENSE_MISSING":
        return ["License: not required for the public source build" if language == "en" else "라이선스: 공개 소스 빌드에서는 필요하지 않습니다"]
    return []


def _command_license(args: argparse.Namespace) -> int:
    language = _language(args)
    action = args.license_action
    if action == "machine-code":
        print(licensing.machine_code())
        return 0
    try:
        if action == "activate":
            status = licensing.activate(args.license_file)
        else:
            status = licensing.check_installed()
    except licensing.LicenseError as error:
        if getattr(args, "json", False):
            print(json.dumps({"state": "invalid", "valid": False, "code": error.code, "detail": error.detail}, ensure_ascii=True, indent=2))
        _print_recovery(error.code, language, error.detail)
        return recovery.CATALOG[error.code].exit_code
    if getattr(args, "json", False):
        print(json.dumps(status.to_dict(), ensure_ascii=True, indent=2))
    else:
        for line in _license_status_lines(status, language):
            print(line)
    if status.valid or (not status.required and status.code == "LICENSE_MISSING"):
        return 0
    if not getattr(args, "json", False):
        _print_recovery(status.code or "UNEXPECTED_ERROR", language, status.detail)
    return recovery.CATALOG.get(status.code or "", recovery.CATALOG["UNEXPECTED_ERROR"]).exit_code


def _command_recover(args: argparse.Namespace) -> int:
    language = _language(args)
    if args.list or not args.code:
        for code, entry in recovery.CATALOG.items():
            print(f"{code}\t{entry.severity}\t{entry.text[language]['title']}")
        return 0
    code = args.code.strip().upper()
    if code not in recovery.CATALOG:
        print(f"알 수 없는 오류 코드: {code}. `vea recover --list`로 목록을 봅니다." if language == "ko" else f"Unknown error code: {code}. See `vea recover --list`.", file=sys.stderr)
        return 2
    if getattr(args, "json", False):
        print(json.dumps(recovery.guidance(code, language), ensure_ascii=True, indent=2))
        return 0
    for line in recovery.format_guidance(code, language):
        print(line)
    return 0


def _command_diagnostics_export(args: argparse.Namespace) -> int:
    language = _language(args)
    report = _setup_report(args)
    status = licensing.check_installed(record=False)
    try:
        plan = diagnostics_export.plan_bundle(
            setup_report=report,
            license_status=status.to_dict(),
            project_dir=args.project_dir,
            include_transcripts=args.include_transcripts,
            include_paths=args.include_paths,
        )
    except diagnostics_export.DiagnosticsError as error:
        _print_recovery(error.code, language, error.detail)
        return recovery.CATALOG[error.code].exit_code
    preview = plan.preview()
    if language == "en":
        print("Diagnostics bundle preview (nothing is sent; a local file is created only with your consent)")
        print("Included:")
    else:
        print("진단 묶음 미리보기(어디에도 전송하지 않으며, 동의한 경우에만 로컬 파일을 만듭니다)")
        print("포함:")
    for item in preview["included"]:
        print(f"  - {item['name']} ({item['category']}, {item['bytes']} B)")
    print("Excluded:" if language == "en" else "제외:")
    for item in preview["excluded"]:
        count = "" if item["category"] == "identifying_paths" else f" ({item['files']})"
        print(f"  - {item['category']}: {item['reason']}{count}")
    method = "flag" if args.yes else None
    if method is None and diagnostics_export.is_interactive():
        prompt = "Create this diagnostics file? [y/N] " if language == "en" else "이 진단 파일을 만들까요? [y/N] "
        try:
            answer = input(prompt)
        except EOFError:
            answer = ""
        method = "prompt" if answer.strip().casefold() in {"y", "yes", "예", "네"} else None
    try:
        result = diagnostics_export.write_bundle(plan, args.output, consent_method=method)
    except diagnostics_export.DiagnosticsError as error:
        _print_recovery(error.code, language, error.detail)
        return recovery.CATALOG[error.code].exit_code
    print(f"{'Diagnostics file' if language == 'en' else '진단 파일'}: {result['output']} (sha256 {result['sha256']})")
    return 0


def _command_sample_create(args: argparse.Namespace) -> int:
    language = _language(args)
    folder = Path(args.folder).expanduser().resolve()
    try:
        manifest = sample_project.create_sample(folder)
    except sample_project.SampleError as error:
        _print_recovery(error.code, language, error.detail)
        return recovery.CATALOG[error.code].exit_code
    print(f"{'Sample project' if language == 'en' else '샘플 프로젝트'}: {folder}")
    print(f"{'Next' if language == 'en' else '다음 명령'}: cd \"{folder}\" && {manifest['next_commands'][0]}")
    if not args.run:
        return 0
    return main(sample_project.prepare_arguments(folder))


def _license_gate(args: argparse.Namespace) -> int | None:
    """Release builds check the activated license offline before processing."""
    if not distribution_build.REQUIRE_LICENSE or args.command in LICENSE_EXEMPT_COMMANDS:
        return None
    status = licensing.check_installed()
    if status.valid:
        return None
    _print_recovery(status.code or "UNEXPECTED_ERROR", recovery.resolve_language(None), status.detail)
    return recovery.CATALOG.get(status.code or "", recovery.CATALOG["UNEXPECTED_ERROR"]).exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vea", description="Cross-platform Video Editing Automation")
    parser.add_argument("--version", action="version", version=f"vea {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("doctor", help="로컬 실행 환경과 backend 선택 확인")
    command.add_argument("--config", help="TOML 설정 레이어 추가")
    command.add_argument("--video-workspace-root", help="명시적으로 확인할 영상 워크스페이스 루트")
    command.add_argument("--json", action="store_true", help="민감 인증정보 없이 환경 JSON 출력")
    command.add_argument(
        "--backend",
        help="사용 가능 여부를 확인할 전사 backend (없으면 종료 코드 2, 다른 backend로 바꾸지 않음)",
    )
    command.set_defaults(handler=_command_doctor)

    command = sub.add_parser("setup", help="설치 환경 검사와 오류별 복구 안내 (R7)")
    setup_sub = command.add_subparsers(dest="setup_action", required=True)
    child = setup_sub.add_parser("check", help="Python·FFmpeg·전사 엔진·작업 폴더·디스크·라이선스 검사 (실패 시 종료 코드 2)")
    child.add_argument("--config", help="TOML 설정 레이어 추가")
    child.add_argument("--video-workspace-root", help="명시적으로 확인할 영상 워크스페이스 루트")
    child.add_argument("--json", action="store_true", help="vea-setup-check-v1 JSON 출력")
    child.add_argument("--lang", choices=recovery.LANGUAGES, help="안내 언어 (기본: VEA_LANG, LANG, ko)")
    child.set_defaults(handler=_command_setup_check)

    command = sub.add_parser("license", help="라이선스 인증과 오프라인 재확인 (R7)")
    license_sub = command.add_subparsers(dest="license_action", required=True)
    child = license_sub.add_parser("activate", help="판매처가 발급한 라이선스 파일을 이 컴퓨터에 인증 (네트워크 사용 안 함)")
    child.add_argument("license_file")
    child.add_argument("--json", action="store_true")
    child.add_argument("--lang", choices=recovery.LANGUAGES)
    child.set_defaults(handler=_command_license)
    child = license_sub.add_parser("status", help="인증된 라이선스를 로컬 파일만으로 다시 확인")
    child.add_argument("--json", action="store_true")
    child.add_argument("--lang", choices=recovery.LANGUAGES)
    child.set_defaults(handler=_command_license)
    child = license_sub.add_parser("machine-code", help="구매 시 입력할 이 컴퓨터의 코드(하드웨어 정보는 해시로만 표시)")
    child.add_argument("--lang", choices=recovery.LANGUAGES)
    child.set_defaults(handler=_command_license)

    command = sub.add_parser("recover", help="오류 코드별 복구 안내 (한국어·영어)")
    command.add_argument("code", nargs="?", help="예: FFMPEG_MISSING")
    command.add_argument("--list", action="store_true", help="모든 오류 코드 목록")
    command.add_argument("--json", action="store_true")
    command.add_argument("--lang", choices=recovery.LANGUAGES)
    command.set_defaults(handler=_command_recover)

    command = sub.add_parser("diagnostics", help="사용자 동의 기반 진단 묶음 (원본·전사문·식별 경로 기본 제외)")
    diagnostics_sub = command.add_subparsers(dest="diagnostics_action", required=True)
    child = diagnostics_sub.add_parser("export", help="포함·제외 목록을 보여 주고 동의하면 로컬 ZIP 생성 (전송하지 않음)")
    child.add_argument("--output", required=True, help="만들 ZIP 파일 (기존 파일은 덮어쓰지 않음)")
    child.add_argument("--project-dir", help="상태 요약을 포함할 프로젝트 폴더")
    child.add_argument("--include-transcripts", action="store_true", help="전사문·자막을 포함(기본 제외)")
    child.add_argument("--include-paths", action="store_true", help="식별 경로·사용자·호스트 이름을 그대로 포함(기본 가림)")
    child.add_argument("--yes", action="store_true", help="표시된 내용으로 진단 파일 생성에 동의")
    child.add_argument("--config", help="TOML 설정 레이어 추가")
    child.add_argument("--video-workspace-root", help="명시적으로 확인할 영상 워크스페이스 루트")
    child.add_argument("--lang", choices=recovery.LANGUAGES)
    child.set_defaults(handler=_command_diagnostics_export)

    command = sub.add_parser("sample", help="처음 실행용 합성 샘플 프로젝트")
    sample_sub = command.add_subparsers(dest="sample_action", required=True)
    child = sample_sub.add_parser("create", help="새 폴더에 합성 원본·의뢰문·다음 명령 안내 생성")
    child.add_argument("folder")
    child.add_argument("--run", action="store_true", help="만든 뒤 바로 prepare 실행")
    child.add_argument("--lang", choices=recovery.LANGUAGES)
    child.set_defaults(handler=_command_sample_create)

    command = sub.add_parser("config", help="공통·OS·로컬·프로젝트 설정 레이어 검사")
    config_sub = command.add_subparsers(dest="config_action", required=True)
    child = config_sub.add_parser("status", help="적용된 레이어와 설정 섹션 표시 (--resolved: 최종 값과 출처)")
    child.add_argument("--config", help="명시적 작업 설정 파일")
    child.add_argument("--project-dir", help="프로젝트 폴더의 config.toml 레이어도 포함")
    child.add_argument(
        "--resolved",
        action="store_true",
        help="최종 전사 설정, 호스트 제약, 장치, compute type, backend를 값의 출처와 함께 표시 (오류가 있으면 종료 코드 2)",
    )
    child.add_argument("--json", action="store_true")
    child.set_defaults(handler=_command_config_status)

    command = sub.add_parser("workspace", help="영상 데이터 워크스페이스 검색 및 manifest 관리")
    workspace_sub = command.add_subparsers(dest="workspace_action", required=True)
    child = workspace_sub.add_parser("resolve", help="명시 경로·로컬 설정·저장장치 manifest 순서로 검색")
    child.add_argument("--root", help="가장 우선하는 명시적 워크스페이스 루트")
    child.add_argument("--config", help="명시적 TOML 설정 파일")
    child.add_argument("--json", action="store_true")
    child.set_defaults(handler=_command_workspace_resolve)
    child = workspace_sub.add_parser("init", help="기존 워크스페이스에 휴대 가능한 manifest 작성 미리보기")
    child.add_argument("root", help="이미 존재하는 저장장치 루트")
    child.add_argument("--workspace-id", default="work-ssd")
    child.add_argument("--projects-path", default="VideoProjects")
    child.add_argument("--apply", action="store_true", help="기본 dry-run 대신 새 manifest를 실제 작성")
    child.set_defaults(handler=_command_workspace_init)

    command = sub.add_parser("inspect", help="FFprobe로 원본과 모든 오디오 스트림 분석")
    command.add_argument("source")
    command.add_argument("--output")
    command.add_argument("--previews", help="미리듣기 파일 출력 폴더")
    command.set_defaults(handler=_command_inspect)

    command = sub.add_parser("cfr-proxy", help="VFR 원본을 CFR MP4로 변환하고 시간 매핑 기록")
    command.add_argument("source")
    command.add_argument("--project-dir", required=True, help="proxy와 매핑 지도를 저장할 VEA 프로젝트")
    command.add_argument("--fps", help="출력 FPS, 기본은 FFprobe 평균 FPS")
    command.set_defaults(handler=_command_cfr_proxy)

    command = sub.add_parser("benchmark", help="단일 스레드로 영상 샘플 디코딩 성능 측정")
    command.add_argument("source")
    command.add_argument("--project-dir", required=True, help="JSON 결과를 저장할 VEA 프로젝트")
    command.add_argument("--seconds", type=float, default=60.0, help="디코딩할 샘플 길이(초, 기본 60)")
    command.set_defaults(handler=_command_benchmark)

    command = sub.add_parser("tracks", help="오디오 후보 확인 및 미리듣기 생성")
    command.add_argument("source")
    command.add_argument("--preview-dir")
    command.add_argument("--positions", help="미리듣기 시작 시각(초), 기본은 영상 전체에서 균등 샘플")
    command.add_argument("--preview-seconds", type=float, default=12.0)
    command.set_defaults(handler=_command_tracks)

    command = sub.add_parser("parse", help="의뢰문을 구조화된 JSON으로 파싱")
    inputs = command.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--file")
    inputs.add_argument("--text")
    command.add_argument("--source")
    command.add_argument("--fps")
    command.add_argument("--duration", help="원본 길이(초)")
    command.add_argument("--output", default="instructions.json")
    command.set_defaults(handler=_command_parse)

    command = sub.add_parser("select-audio", help="청취 확인을 마친 보이스 스트림 저장")
    command.add_argument("project_dir")
    selection_group = command.add_mutually_exclusive_group()
    selection_group.add_argument("--streams", help="하위 호환: 전사와 Premiere 출력에 함께 쓸 전체 스트림 인덱스. 예: 1,2")
    selection_group.add_argument("--transcribe-streams", help="전사에 사용할 FFprobe 전체 스트림 인덱스. 예: 1")
    command.add_argument("--output-streams", help="Premiere 출력에 유지할 전체 스트림 인덱스. 예: 2,3")
    command.set_defaults(handler=_command_select_audio)

    def add_prepare_arguments(command: argparse.ArgumentParser) -> None:
        command.add_argument("--source", required=True)
        inputs = command.add_mutually_exclusive_group(required=True)
        inputs.add_argument("--instructions")
        inputs.add_argument("--instructions-file")
        command.add_argument("--project-dir")
        command.add_argument("--video-workspace-root", help="새 프로젝트를 저장할 외장 워크스페이스 루트")
        command.add_argument("--search-root", help="기존 프로젝트를 추가로 검색할 위치(새 프로젝트 저장 위치로 쓰지 않음)")
        command.add_argument("--title")
        command.add_argument("--fps")
        selection_group = command.add_mutually_exclusive_group()
        selection_group.add_argument(
            "--audio-streams",
            help="하위 호환: 전사와 Premiere 출력에 함께 쓸 오디오 전체 스트림 인덱스. 예: 1,2",
        )
        selection_group.add_argument("--transcribe-streams", help="전사에 사용할 오디오 전체 스트림 인덱스. 예: 1")
        command.add_argument("--output-streams", help="Premiere 출력에 유지할 오디오 전체 스트림 인덱스. 예: 2,3")
        command.add_argument("--sample-rate", type=int)
        command.add_argument("--crossfade-ms", type=int)
        command.add_argument("--include-source", action="store_true", help="원본 영상의 사본을 프로젝트에 포함")
        command.add_argument("--hash-media", action="store_true", help="대용량 원본 전체 SHA-256 계산 (기본 설정도 SHA-256)")
        command.add_argument("--config", help="TOML 설정 파일")
        command.add_argument(
            "--client-profile",
            help="적용할 클라이언트(채널) 프로필. 예: channel-a 또는 channel-a@3 (R4)",
        )
        command.add_argument("--client-profile-store", help="클라이언트 프로필 저장소 폴더(기본: 사용자 설정 폴더)")

    command = sub.add_parser("client-profile", help="채널별 클라이언트 프로필 저장·복제·버전·차이 확인 (R4)")
    profile_sub = command.add_subparsers(dest="client_profile_command", required=True)

    def add_store(child_parser: argparse.ArgumentParser) -> None:
        child_parser.add_argument("--store", help="클라이언트 프로필 저장소 폴더(기본: 사용자 설정 폴더)")
        child_parser.add_argument("--config", help="TOML 설정 파일([client_profiles].store_dir)")
        child_parser.add_argument("--json", action="store_true", help="JSON으로 출력")

    def add_settings(child_parser: argparse.ArgumentParser) -> None:
        child_parser.add_argument("--settings-json", help="설정 섹션을 담은 JSON 파일")
        child_parser.add_argument("--glossary", help="용어집 파일(텍스트·TSV·JSON). 내용을 프로필에 복사합니다")
        child_parser.add_argument("--track-rule-from", help="오디오 선택을 마친 VEA 프로젝트 폴더에서 트랙 선택 규칙 저장")
        child_parser.add_argument("--min-gap", help="무음 후보 최소 간격(초)")
        child_parser.add_argument("--subtitle-tail", help="자막 끝 뒤 여유(초)")
        child_parser.add_argument("--padding-before", help="유지 구간 앞 기본 여백(초)")
        child_parser.add_argument("--padding-after", help="유지 구간 뒤 기본 여백(초)")
        child_parser.add_argument("--recipe-id", help="연결할 Recipe ID(참조만 기록)")
        child_parser.add_argument("--recipe-version", help="연결할 Recipe 버전")
        child_parser.add_argument("--note", default="", help="버전 메모")

    child = profile_sub.add_parser("create", help="새 프로필 v1 저장")
    child.add_argument("profile_id")
    child.add_argument("--display-name", default="")
    add_store(child)
    add_settings(child)
    child.set_defaults(handler=_command_client_profile)
    child = profile_sub.add_parser("update", help="최신 버전에 변경을 적용해 새 버전 저장(기존 버전은 그대로)")
    child.add_argument("profile_id")
    add_store(child)
    add_settings(child)
    child.add_argument("--clear-track-rule", action="store_true", help="트랙 선택 규칙 제거")
    child.add_argument("--clear-glossary", action="store_true", help="용어집 비우기")
    child.add_argument("--clear-recipe", action="store_true", help="Recipe 참조 제거")
    child.set_defaults(handler=_command_client_profile)
    child = profile_sub.add_parser("clone", help="기존 프로필 버전을 새 프로필 v1로 복제")
    child.add_argument("source_ref", help="복제할 프로필. 예: channel-a 또는 channel-a@2")
    child.add_argument("profile_id", help="새 프로필 ID")
    child.add_argument("--display-name", default="")
    child.add_argument("--note", default="")
    add_store(child)
    child.set_defaults(handler=_command_client_profile)
    for action, help_text in (("show", "프로필 버전 내용 표시"), ("history", "프로필의 모든 버전 표시")):
        child = profile_sub.add_parser(action, help=help_text)
        child.add_argument("profile_ref")
        add_store(child)
        child.set_defaults(handler=_command_client_profile)
    child = profile_sub.add_parser("list", help="저장된 프로필 목록")
    add_store(child)
    child.set_defaults(handler=_command_client_profile)
    child = profile_sub.add_parser("diff", help="두 프로필 버전의 설정 차이")
    child.add_argument("left_ref")
    child.add_argument("right_ref")
    add_store(child)
    child.set_defaults(handler=_command_client_profile)
    child = profile_sub.add_parser("status", help="프로젝트에 적용된 프로필 스냅샷 확인")
    child.add_argument("project_dir")
    child.add_argument("--json", action="store_true", help="JSON으로 출력")
    child.set_defaults(handler=_command_client_profile)

    command = sub.add_parser("receive", help="외주 원본과 의뢰문 접수 후 준비")
    add_prepare_arguments(command)
    command.set_defaults(handler=_command_prepare)

    command = sub.add_parser("prepare", help="원본 분석부터 러프컷 및 전달 준비")
    add_prepare_arguments(command)
    command.set_defaults(handler=_command_prepare)

    command = sub.add_parser("roughcut", help="저장한 요청을 다시 파싱해 러프컷 갱신")
    command.add_argument("project_dir")
    command.add_argument("--hash-media", action="store_true")
    command.set_defaults(handler=_command_roughcut)

    command = sub.add_parser("audio", help="선택한 오디오 스트림으로 러프컷 음성 생성")
    command.add_argument("project_dir")
    transcribe_group = command.add_mutually_exclusive_group()
    transcribe_group.add_argument("--streams", help="하위 호환: 전사 오디오 전체 스트림 인덱스, 예: 1,2")
    transcribe_group.add_argument("--transcribe-streams", help="전사 오디오 전체 스트림 인덱스, 예: 1,2")
    command.add_argument("--sample-rate", type=int)
    command.add_argument("--crossfade-ms", type=int)
    command.add_argument("--hash-media", action="store_true")
    command.add_argument("--config", help="TOML 설정 파일")
    command.set_defaults(handler=_command_audio)

    command = sub.add_parser("handoff", help="전달 패키지 생성 및 검사")
    command.add_argument("project_dir")
    command.add_argument("--include-source", action="store_true")
    command.add_argument("--hash-media", action="store_true")
    command.set_defaults(handler=_command_handoff)

    command = sub.add_parser("verify", help="프로젝트 파일, XML, 음성 길이 검사")
    command.add_argument("project_dir")
    command.set_defaults(handler=_command_verify)

    command = sub.add_parser("relink", help="새 원본 경로 확인 후 프로젝트와 Premiere XML 갱신")
    command.add_argument("project_dir")
    command.add_argument("--source", required=True, help="재연결할 원본 파일")
    command.add_argument(
        "--confirm-structural-match",
        action="store_true",
        help="SHA-256이 없을 때, 기술 스트림 구성이 같다는 조건으로 원본을 연결(내용 동일성은 별도 확인 필요)",
    )
    command.set_defaults(handler=_command_relink)

    command = sub.add_parser("transcribe", help="faster-whisper 청크 전사 및 재개 (Windows CUDA/CPU, macOS CPU)")
    command.add_argument("project_dir")
    source_group = command.add_mutually_exclusive_group()
    source_group.add_argument("--audio", help="전사할 오디오 파일(기본: cut-aligned roughcut_voice.wav)")
    source_group.add_argument("--full-source", action="store_true", help="러프컷이 아닌 원본 전체의 오디오 스트림 전사")
    command.add_argument("--audio-stream-index", type=int, help="--full-source에 사용할 글로벌 오디오 스트림 인덱스")
    command.add_argument("--model")
    command.add_argument("--fallback-models")
    command.add_argument("--device")
    command.add_argument("--compute-type")
    command.add_argument("--language")
    command.add_argument("--beam-size", type=int)
    command.add_argument("--chunk-seconds", type=int)
    command.add_argument("--word-timestamps", action="store_true")
    command.add_argument("--glossary")
    command.add_argument("--transcript-name", help="오디오별 결과 파일/체크포인트 이름(기본: transcript 또는 입력 오디오 이름)")
    command.add_argument("--cpu-fallback", action="store_true")
    command.add_argument("--backend", help="전사 backend (기본: faster-whisper). 없으면 실패하며 다른 backend로 바꾸지 않음")
    command.add_argument("--config", help="TOML 설정 파일")
    command.add_argument("--allow-non-windows", action="store_true", help=argparse.SUPPRESS)
    command.set_defaults(handler=_command_transcribe)

    command = sub.add_parser("subtitles", help="전사 JSON에서 SRT를 다시 만들고 검증")
    command.add_argument("transcript_json")
    command.add_argument("--output")
    command.add_argument("--max-chars", type=int, default=80)
    command.add_argument("--overwrite", action="store_true", help="기존 SRT·검증 JSON 교체 허용 (입력 별칭 금지)")
    command.set_defaults(handler=_command_subtitles)

    command = sub.add_parser("glossary-revert", help="전사 JSON에서 지정한 용어 교정만 취소해 새 산출물 생성")
    command.add_argument("transcript_json", help="glossary_corrections가 포함된 전사 JSON")
    command.add_argument("--id", dest="correction_ids", action="append", required=True, help="취소할 교정 ID (반복 가능)")
    command.add_argument("--output-name", help="새 산출물 이름 (기본: <전사명>_reverted)")
    command.set_defaults(handler=_command_glossary_revert)

    command = sub.add_parser("silence-preview", help="무음 시작 0.5초 뒤에 끝나는 자막 미리보기 생성")
    command.add_argument("project_dir")
    command.add_argument("--input-srt", help="기본: 07_TRANSCRIPTS/transcript_after_ai_review.srt")
    command.add_argument("--audio", help="기본: 05_AUDIO/roughcut_voice.wav")
    command.add_argument("--output-srt", help="기본: 07_TRANSCRIPTS/transcript_after_ai_review_silence_preview.srt")
    command.add_argument("--report-json", help="기본: 10_REPORTS/transcript_silence_preview.json")
    command.add_argument("--report-md", help="기본: 10_REPORTS/transcript_silence_preview.md")
    command.add_argument("--threshold-db", type=float, default=-50.0)
    command.add_argument("--min-silence", type=float, default=0.5)
    command.add_argument("--tail-seconds", type=float, default=0.5)
    command.add_argument("--overwrite", action="store_true", help="기존 미리보기/리포트 결과를 교체")
    command.set_defaults(handler=_command_silence_preview)

    command = sub.add_parser("silence-split", help="자막 사이 공백 후보와 Premiere 검토 작업 계획 생성")
    command.add_argument("project_dir")
    source_group = command.add_mutually_exclusive_group()
    source_group.add_argument("--input-srt", help="기본: 사람 검수본 transcript_reviewed.srt만 사용(없으면 needs_review, 종료 코드 2)")
    source_group.add_argument("--input-json", help="원시 Whisper JSON; speech_end에 subtitle_tail_seconds를 한 번 적용")
    command.add_argument("--premiere-project", help="VEA 프로젝트 안의 Premiere .prproj 기준본")
    command.add_argument("--sequence-name", help="시퀀스 이름; 검증 리포트에서 가져오지 못하면 필수")
    command.add_argument("--caption-track", help="선택한 캡션 트랙 이름")
    command.add_argument("--fps", help="프로젝트 FPS 재정의. 예: 30000/1001")
    command.add_argument("--sequence-duration", help="시퀀스 길이(초), 실제 프로젝트 확인값")
    command.add_argument("--min-gap", type=float, help="후보 최소 간격(초); 기본 0.8")
    command.add_argument("--subtitle-tail", type=float, help="speech_end JSON에만 적용하는 자막 여유(초); 기본 0.5")
    command.add_argument("--config", help="TOML 설정 파일")
    command.add_argument("--overwrite", action="store_true", help="입력/설정 변경 시 기존 분석 산출물을 갱신")
    command.set_defaults(handler=_command_silence_split)

    command = sub.add_parser("project", help="Premiere 프로젝트 버전 인덱스 조회 및 무결성 검사")
    project_sub = command.add_subparsers(dest="project_action", required=True)
    for action, help_text in (
        ("latest", "최신 작업 후보와 검증본 조회"),
        ("versions", "프로젝트 파일 버전 목록 조회"),
        ("status", "프로젝트 버전 상태 조회"),
        ("verify", "인덱스에 기록된 파일 해시 확인"),
        ("index", "프로젝트 버전 인덱스 갱신"),
        ("open-latest", "최신 작업 후보 또는 검증본 열기"),
    ):
        child = project_sub.add_parser(action, help=help_text)
        child.add_argument("project_dir", nargs="?", default=".")
        if action == "open-latest":
            child.add_argument("--verified", action="store_true", help="최신 작업 후보 대신 최신 검증본 열기")
        child.set_defaults(handler=_command_project_versions)
    child = project_sub.add_parser("register", help="Premiere에서 저장한 프로젝트 버전 인덱스 등록")
    child.add_argument("project_dir", nargs="?", default=".")
    child.add_argument("--file", required=True, help="프로젝트 내부의 .prproj 또는 .xml 파일")
    child.add_argument("--stage", required=True, choices=sorted(PROJECT_STAGES))
    child.add_argument("--source-version", help="기준 프로젝트 버전 경로")
    child.add_argument("--validation-status", choices=("pending", "failed", "unknown"), default="pending")
    child.add_argument("--notes")
    child.add_argument("--set-current", action="store_true", help="현재 작업 버전으로 기록")
    child.set_defaults(handler=_command_project_versions)

    command = sub.add_parser("export-timeline-ir", help="러프컷 edit_map을 공통 TimelineIR v1 JSON으로 내보내기")
    command.add_argument("project_dir")
    command.add_argument("--output", help="새로 만들 경로. 기본값: PROJECT/04_ROUGHCUT/timeline_ir.json (이미 있으면 거부)")
    command.add_argument("--overwrite", action="store_true", help="지원 중단: 같은 이름은 교체하지 않습니다. 새 경로를 --output으로 지정하세요")
    command.set_defaults(handler=_command_export_timeline_ir)
    command = sub.add_parser("report", help="프로젝트 체크포인트와 결과 요약")
    command.add_argument("project_dir")
    command.set_defaults(handler=_command_report)

    command = sub.add_parser(
        "premiere-video-only-xml",
        help="분리 오디오 sidecar를 쓰는 Premiere XML에서 원본 영상의 오디오 참조 제거",
    )
    command.add_argument("input_xml", help="sidecar 오디오 트랙이 이미 구성된 xmeml XML")
    command.add_argument("--output", required=True, help="새로 만들 영상 전용 XML 경로")
    command.add_argument("--source-file-id", default="source-1", help="원본 영상 XML 파일 ID")
    command.add_argument("--overwrite", action="store_true", help="기존 XML 교체 허용 (입력·미디어 별칭 금지)")
    command.set_defaults(handler=_command_premiere_video_only_xml)

    command = sub.add_parser(
        "premiere-handoff",
        help="승인된 계획 하나로 Premiere XML·컷 이후 SRT·시간 대응표·누락 미디어 보고서 생성과 실기 대조 (R5)",
    )
    handoff_sub = command.add_subparsers(dest="premiere_handoff_command", required=True)
    for action, help_text in (
        ("preview", "승인 전 인계 계획과 결속 값 확인(파일을 쓰지 않음)"),
        ("approve", "현재 러프컷·자막·검사점으로 인계 계획을 고정하고 승인 기록 발급"),
    ):
        child = handoff_sub.add_parser(action, help=help_text)
        child.add_argument("project_dir")
        child.add_argument("--srt", help="자막 원본(프로젝트 안). 기본: 07_TRANSCRIPTS/transcript_reviewed.srt, 없으면 transcript.srt")
        child.add_argument(
            "--srt-timebase",
            choices=premiere_handoff.SUBTITLE_TIMEBASES,
            default="roughcut",
            help="자막 시간 기준: roughcut(러프컷 보이스 전사, 기본) 또는 source(원본 전체 전사)",
        )
        child.add_argument("--checkpoint", action="append", help="추가 검사점(출력 시간축). 예: 00:00:05:12 또는 5.4. 여러 번 지정")
        child.add_argument("--source-checkpoint", action="append", help="추가 검사점(원본 시간축, 잘린 구간이면 거부)")
        child.add_argument("--sequence-name", help="Premiere 시퀀스 이름(기본: 프로젝트 제목)")
        child.set_defaults(handler=_command_premiere_handoff)
    child = handoff_sub.add_parser("build", help="승인을 다시 대조한 뒤 06_HANDOFF/premiere/<승인 ID>/ 인계 묶음 생성")
    child.add_argument("project_dir")
    child.set_defaults(handler=_command_premiere_handoff)
    child = handoff_sub.add_parser("verify", help="실제 Premiere 관측 기록을 기대값과 대조(프레임 오차·트랙 순서·음소거 범위)")
    child.add_argument("project_dir")
    child.add_argument("--observation", required=True, help="premiere-handoff-observation-v1 JSON")
    child.set_defaults(handler=_command_premiere_handoff)

    command = sub.add_parser("resume", help="저장된 요청과 체크포인트에서 작업 재개")
    command.add_argument("project_dir")
    command.add_argument("--transcribe", action="store_true")
    source_group = command.add_mutually_exclusive_group()
    source_group.add_argument("--audio", help="--transcribe에서 사용할 오디오 파일(화자별 전사 재개 시 지정)")
    source_group.add_argument("--full-source", action="store_true", help="--transcribe에서 원본 전체의 오디오 스트림 전사")
    command.add_argument("--audio-stream-index", type=int, help="--full-source에 사용할 글로벌 오디오 스트림 인덱스")
    command.add_argument("--model")
    command.add_argument("--fallback-models")
    command.add_argument("--device")
    command.add_argument("--compute-type")
    command.add_argument("--language")
    command.add_argument("--beam-size", type=int)
    command.add_argument("--chunk-seconds", type=int)
    command.add_argument("--word-timestamps", action="store_true")
    command.add_argument("--glossary")
    command.add_argument("--transcript-name", help="오디오별 전사 결과 이름")
    command.add_argument("--cpu-fallback", action="store_true")
    command.add_argument("--backend", help="--transcribe에서 사용할 전사 backend (기본: faster-whisper)")
    command.add_argument("--allow-non-windows", action="store_true", help=argparse.SUPPRESS)
    command.add_argument("--hash-media", action="store_true")
    command.add_argument("--sample-rate", type=int)
    command.add_argument("--crossfade-ms", type=int)
    command.add_argument("--config", help="TOML 설정 파일")
    command.set_defaults(handler=_command_resume)
    def add_profile_option(command_parser: argparse.ArgumentParser) -> None:
        if "--profile" not in command_parser._option_string_actions:
            command_parser.add_argument(
                "--profile",
                choices=SUPPORTED_PROFILES,
                help="실행 프로필 (공통·OS 설정 뒤, 로컬·프로젝트·명시 설정 앞에 적용. 호스트 제약은 그 뒤에 다시 적용)",
            )
        for action in command_parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    add_profile_option(child)

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                add_profile_option(child)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        blocked = _license_gate(args)
        if blocked is not None:
            return blocked
        return int(args.handler(args))
    except KeyboardInterrupt:
        print("작업이 중단되었습니다. 완료된 체크포인트는 보존했습니다.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"vea: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = "FFMPEG_MISSING" if "ffmpeg를 찾을 수 없습니다" in str(exc) else (
            "FFPROBE_MISSING" if "ffprobe를 찾을 수 없습니다" in str(exc) else "UNEXPECTED_ERROR"
        )
        print(f"vea: 복구 안내 / recovery: vea recover {code}", file=sys.stderr)
        return 1
