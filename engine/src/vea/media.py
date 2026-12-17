from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from .models import FrameRate
from .paths import normalize_path

VOICE_HINTS = ("mic", "microphone", "voice", "discord", "chat", "보이스", "마이크", "음성")
GAME_HINTS = ("game", "desktop", "mix", "게임", "데스크톱", "믹스")
OFFLINE_MEDIA_PROTOCOL_WHITELIST = "file,pipe"


class MediaToolError(RuntimeError):
    pass


def require_binary(name: str) -> str:
    binary = shutil.which(name)
    if not binary:
        raise MediaToolError(f"{name}를 찾을 수 없습니다. FFmpeg 공식 배포본을 설치하고 PATH를 확인하세요.")
    return binary


@dataclass
class AudioStream:
    audio_ordinal: int
    global_index: int
    codec: str
    channels: int | None
    channel_layout: str | None
    sample_rate: int | None
    language: str | None
    title: str | None
    start_time: float
    duration: float | None
    is_default: bool
    candidate: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MediaInfo:
    path: str
    duration: float
    format_name: str
    size_bytes: int
    video: dict[str, Any] | None
    audio_streams: list[AudioStream]
    all_stream_count: int
    diagnostics: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "duration": self.duration,
            "format_name": self.format_name,
            "size_bytes": self.size_bytes,
            "video": self.video,
            "audio_streams": [stream.to_dict() for stream in self.audio_streams],
            "all_stream_count": self.all_stream_count,
            "diagnostics": self.diagnostics,
        }


def _float_or(value: Any, fallback: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _rate(value: Any) -> Fraction | None:
    if not value or value == "0/0":
        return None
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None


def _classify(title: str | None) -> str:
    if not title:
        return "unclassified"
    lowered = title.casefold()
    if any(key in lowered for key in VOICE_HINTS):
        return "voice_candidate"
    if any(key in lowered for key in GAME_HINTS):
        return "game_or_mix_candidate"
    return "unclassified"


def preview_sample_positions(duration: float, preview_seconds: float = 12.0) -> tuple[float, ...]:
    """Choose three short samples spread across short or long recordings."""
    if duration <= 0 or preview_seconds <= 0:
        return ()
    latest_start = max(0.0, duration - preview_seconds)
    return tuple(sorted({round(latest_start * fraction, 3) for fraction in (0.0, 0.5, 0.95)}))


def audio_preview_paths(
    media: MediaInfo,
    output_dir: str | Path,
    sample_positions: tuple[float, ...] | None = None,
    preview_seconds: float = 12.0,
) -> list[Path]:
    positions = sample_positions if sample_positions is not None else preview_sample_positions(media.duration, preview_seconds)
    out = Path(output_dir)
    return [
        out / f"audio_{stream.audio_ordinal:02d}_global_{stream.global_index}_at_{int(position):05d}.wav"
        for stream in media.audio_streams
        for position in positions
        if position < media.duration
    ]


def probe_media(
    path: str | Path,
    ffprobe: str = "ffprobe",
    *,
    protocol_whitelist: str | None = None,
) -> MediaInfo:
    source = Path(normalize_path(path))
    if not source.is_file():
        raise FileNotFoundError(f"미디어 원본을 찾을 수 없습니다: {source}")
    binary = require_binary(ffprobe)
    command = [
        binary,
    ]
    if protocol_whitelist is not None:
        command.extend(["-protocol_whitelist", protocol_whitelist])
    command.extend([
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(source),
    ])
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise MediaToolError(f"FFprobe 분석 실패: {result.stderr.strip() or '알 수 없는 오류'}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise MediaToolError("FFprobe가 유효한 JSON을 반환하지 않았습니다.") from exc

    fmt = data.get("format", {})
    duration = _float_or(fmt.get("duration"))
    if duration is None:
        durations = [_float_or(stream.get("duration")) for stream in data.get("streams", [])]
        duration = max((value for value in durations if value is not None), default=0.0)
    streams = data.get("streams", [])
    video_raw = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    video = None
    if video_raw:
        real_rate = _rate(video_raw.get("r_frame_rate"))
        avg_rate = _rate(video_raw.get("avg_frame_rate"))
        chosen_rate = avg_rate or real_rate
        video = {
            "global_index": int(video_raw.get("index", 0)),
            "codec": video_raw.get("codec_name"),
            "width": video_raw.get("width"),
            "height": video_raw.get("height"),
            "pixel_format": video_raw.get("pix_fmt"),
            "time_base": video_raw.get("time_base"),
            "r_frame_rate": str(real_rate) if real_rate else None,
            "avg_frame_rate": str(avg_rate) if avg_rate else None,
            "frame_rate": str(chosen_rate) if chosen_rate else None,
            "start_time": _float_or(video_raw.get("start_time"), 0.0) or 0.0,
            "duration": _float_or(video_raw.get("duration"), duration),
            "is_vfr_heuristic": bool(real_rate and (avg_rate is None or real_rate != avg_rate)),
        }
    audio_streams: list[AudioStream] = []
    for stream in streams:
        if stream.get("codec_type") != "audio":
            continue
        tags = stream.get("tags") or {}
        disposition = stream.get("disposition") or {}
        title = tags.get("title") or tags.get("handler_name")
        audio_streams.append(
            AudioStream(
                audio_ordinal=len(audio_streams),
                global_index=int(stream.get("index", -1)),
                codec=str(stream.get("codec_name") or "unknown"),
                channels=int(stream["channels"]) if stream.get("channels") is not None else None,
                channel_layout=stream.get("channel_layout"),
                sample_rate=int(stream["sample_rate"]) if stream.get("sample_rate") else None,
                language=tags.get("language"),
                title=title,
                start_time=_float_or(stream.get("start_time"), 0.0) or 0.0,
                duration=_float_or(stream.get("duration")),
                is_default=bool(disposition.get("default", 0)),
                candidate=_classify(title),
            )
        )
    return MediaInfo(
        path=str(source),
        duration=duration,
        format_name=str(fmt.get("format_name") or ""),
        size_bytes=source.stat().st_size,
        video=video,
        audio_streams=audio_streams,
        all_stream_count=len(streams),
    )


def preflight_media_streams(media: MediaInfo, ffmpeg: str = "ffmpeg") -> list[dict[str, Any]]:
    """Check stream metadata and decode small samples before a project is analyzed."""
    diagnostics: list[dict[str, Any]] = []
    if not media.video:
        diagnostics.append(
            {
                "code": "video_stream_missing",
                "severity": "error",
                "message": "영상 스트림을 찾지 못했습니다. OBS 녹화 설정에서 영상 인코더와 컨테이너를 확인한 뒤 다시 내보내세요.",
            }
        )
    elif not media.video.get("frame_rate"):
        diagnostics.append(
            {
                "code": "frame_rate_missing",
                "severity": "error",
                "message": "FFprobe에서 FPS를 확인하지 못했습니다. 원본을 CFR 영상으로 다시 인코딩하거나 확인된 시퀀스 FPS를 `--fps`로 지정하세요.",
            }
        )
    elif media.video.get("is_vfr_heuristic"):
        diagnostics.append(
            {
                "code": "possible_vfr",
                "severity": "warning",
                "message": "r_frame_rate와 avg_frame_rate가 달라 VFR일 가능성이 있습니다. 프레임 단위 XML을 만들기 전에 `vea cfr-proxy`로 CFR 변환본을 준비하세요.",
            }
        )
    if not media.audio_streams:
        diagnostics.append(
            {
                "code": "audio_tracks_missing",
                "severity": "warning",
                "message": "오디오 스트림이 없습니다. 오디오가 필요하면 OBS 다중 트랙 녹화를 켜거나 원본을 오디오 포함 파일로 다시 mux/내보내세요.",
            }
        )

    try:
        binary = require_binary(ffmpeg)
    except MediaToolError as exc:
        if media.video or media.audio_streams:
            diagnostics.append(
                {
                    "code": "ffmpeg_missing",
                    "severity": "error",
                    "message": f"{exc} 미디어 샘플 디코딩을 확인할 수 없습니다.",
                }
            )
        media.diagnostics = diagnostics
        return diagnostics

    if media.video:
        video_index = int(media.video.get("global_index", 0))
        command = [
            binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", media.path,
            "-map", f"0:{video_index}", "-frames:v", "1", "-f", "null", "-",
        ]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            reason = detail[-1] if detail else "디코더가 샘플 프레임을 반환하지 않았습니다."
            diagnostics.append(
                {
                    "code": "video_decode_failed",
                    "severity": "error",
                    "message": (
                        f"영상 스트림 {video_index} ({media.video.get('codec') or '코덱 미상'}) 샘플을 디코딩하지 못했습니다: {reason} "
                        "H.264/AAC MP4 또는 ProRes MOV로 재인코딩한 사본을 준비하세요."
                    ),
                    "stream_index": video_index,
                }
            )

    for stream in media.audio_streams:
        prefix = f"오디오 스트림 {stream.global_index}"
        if not stream.channels or not stream.sample_rate:
            diagnostics.append(
                {
                    "code": "audio_metadata_incomplete",
                    "severity": "error",
                    "message": (
                        f"{prefix} ({stream.title or '이름 없음'})의 채널 수 또는 샘플레이트가 비어 있습니다. "
                        "OBS 오디오 트랙 설정을 확인하고 WAV 또는 AAC로 다시 내보낸 뒤 트랙을 다시 선택하세요."
                    ),
                    "stream_index": stream.global_index,
                }
            )
            continue
        if stream.duration is not None and stream.duration <= 0:
            diagnostics.append(
                {
                    "code": "audio_track_empty",
                    "severity": "error",
                    "message": (
                        f"{prefix} ({stream.title or '이름 없음'}) 길이가 0초입니다. OBS에서 해당 트랙 녹음이 켜져 있는지 확인하고 "
                        "정상 오디오가 포함된 사본으로 교체하세요."
                    ),
                    "stream_index": stream.global_index,
                }
            )
            continue
        start = max(0.0, stream.start_time)
        command = [
            binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", media.path,
            "-map", f"0:{stream.global_index}", "-ss", f"{start:.6f}", "-t", "0.25", "-vn", "-sn", "-dn",
            "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
        ]
        result = subprocess.run(command, capture_output=True, text=False)
        if result.returncode:
            error_text = result.stderr.decode("utf-8", errors="replace").strip()
            detail = error_text.splitlines()
            reason = detail[-1] if detail else "FFmpeg가 샘플을 디코딩하지 못했습니다."
            unsupported = any(
                marker in error_text.casefold()
                for marker in ("decoder not found", "unknown decoder", "unsupported codec", "not currently supported")
            )
            code = "audio_codec_unsupported" if unsupported else "audio_decode_failed"
            recovery = (
                "지원되는 AAC 또는 PCM WAV로 재인코딩하세요."
                if unsupported
                else "원본 트랙이 손상되지 않았는지 확인하고, 재생 가능한 오디오를 WAV/ AAC로 다시 내보내세요."
            )
            diagnostics.append(
                {
                    "code": code,
                    "severity": "error",
                    "message": (
                        f"{prefix} ({stream.title or '이름 없음'}, {stream.codec}) 샘플 디코딩 실패: {reason} {recovery} "
                        "복구 후 `vea tracks`에서 미리 듣고 사용할 트랙을 다시 선택하세요."
                    ),
                    "stream_index": stream.global_index,
                }
            )
        elif not result.stdout:
            diagnostics.append(
                {
                    "code": "audio_track_empty",
                    "severity": "error",
                    "message": (
                        f"{prefix} ({stream.title or '이름 없음'})에서 디코딩된 샘플이 없습니다. OBS 트랙 녹음 여부를 확인하고 "
                        "정상 오디오가 포함된 사본으로 교체하세요."
                    ),
                    "stream_index": stream.global_index,
                }
            )

    media.diagnostics = diagnostics
    return diagnostics


def make_audio_previews(
    media: MediaInfo,
    output_dir: str | Path,
    ffmpeg: str = "ffmpeg",
    sample_positions: tuple[float, ...] | None = None,
    preview_seconds: float = 12.0,
) -> list[Path]:
    binary = require_binary(ffmpeg)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []
    if sample_positions is None:
        sample_positions = preview_sample_positions(media.duration, preview_seconds)
    failed_indexes = {
        int(item["stream_index"])
        for item in media.diagnostics
        if item.get("severity") == "error" and isinstance(item.get("stream_index"), int)
    }
    for stream in media.audio_streams:
        if stream.global_index in failed_indexes:
            continue
        for position in sample_positions:
            if position >= media.duration:
                continue
            name = f"audio_{stream.audio_ordinal:02d}_global_{stream.global_index}_at_{int(position):05d}.wav"
            target = out / name
            temporary = target.with_name(f".{target.stem}.part.wav")
            command = [
                binary,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                str(position),
                "-threads",
                "1",
                "-i",
                media.path,
                "-t",
                str(min(preview_seconds, media.duration - position)),
                "-map",
                f"0:{stream.global_index}",
                "-vn",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-c:a",
                "pcm_s16le",
                str(temporary),
            ]
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.returncode:
                temporary.unlink(missing_ok=True)
                media.diagnostics.append(
                    {
                        "code": "audio_preview_failed",
                        "severity": "error",
                        "message": (
                            f"오디오 스트림 {stream.global_index} ({stream.title or '이름 없음'}) 미리듣기 생성 실패: "
                            f"{result.stderr.strip()} 지원되는 AAC 또는 PCM WAV로 다시 내보낸 뒤 트랙을 다시 선택하세요."
                        ),
                        "stream_index": stream.global_index,
                    }
                )
                failed_indexes.add(stream.global_index)
                continue
            temporary.replace(target)
            generated.append(target)
    return generated
