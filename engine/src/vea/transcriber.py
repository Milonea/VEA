from __future__ import annotations

import gc
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

from .checkpoint import Checkpoint, atomic_write_json, canonical_hash, file_fingerprint
from .config import check_transcription_value
from .disk_space import disk_space_message, disk_space_report, estimate_transcription_scratch
from .glossary import apply_glossary_corrections, load_glossary
from .media import OFFLINE_MEDIA_PROTOCOL_WHITELIST, MediaToolError, probe_media, require_binary
from .subtitles import SubtitleSegment, safe_transcript_name, write_transcript_artifacts
from .transcription_backends import (
    DEFAULT_TRANSCRIPTION_BACKEND,
    LEGACY_CHECKPOINT_BACKEND,
    TranscriptionBackend,
    check_backend_name,
    check_backend_version,
    open_backend,
)


OOM_MARKERS = (
    "out of memory",
    "cuda_error_out_of_memory",
    "cudnn_status_alloc_failed",
    "cublas_status_alloc_failed",
    "memory allocation",
)

# Keep cached chunk times within the same endpoint allowance used by subtitles.
_CHUNK_TIMESTAMP_TOLERANCE_SECONDS = 0.05
# Whisper decodes padded 30-second windows, so the last segment of a chunk can
# report an end past the audio it was given (VAL-04 D-1: 298-304 s in a 300 s
# chunk, both in speech cut at the boundary and in hallucinated silence). An end
# up to one window past the chunk is boundary overrun: the stored result is
# reused, and the merge step clamps it to the chunk end. A time further out,
# negative, non-finite or reversed is damage.
_CHUNK_END_OVERRUN_LIMIT_SECONDS = 30.0
# VAL-04 D-4: a sentence cut by a chunk boundary is heard by both chunks. Text
# is removed only when the previous chunk's last segment really ran past the
# boundary and the next chunk's first segment lies in that overrun.
_BOUNDARY_MIN_PARTIAL_CHARS = 3
_BOUNDARY_MIN_FULL_CHARS = 2
_BOUNDARY_TIME_SLACK_SECONDS = 0.5


def _looks_like_oom(error: BaseException) -> bool:
    message = str(error).casefold()
    return any(marker in message for marker in OOM_MARKERS)


def _transcribe_indexes(record: dict[str, Any]) -> list[int] | None:
    indexes = record.get("transcribe_global_stream_indexes")
    if indexes is None:
        indexes = record.get("selected_global_stream_indexes")
    if not isinstance(indexes, list):
        return None
    try:
        return [int(value) for value in indexes]
    except (TypeError, ValueError):
        return None


def _default_roughcut_selection_error(detail: str) -> ValueError:
    return ValueError(
        f"기본 전사 입력의 현재 전사 선택과 러프컷 WAV 생성 기록이 일치하지 않습니다 ({detail}). "
        "`vea select-audio PROJECT --transcribe-streams INDEX --output-streams INDEX`로 전사 대상을 다시 고르고, "
        "`vea audio PROJECT` 또는 `vea resume PROJECT`로 러프컷 WAV를 다시 생성한 뒤 전사하세요."
    )


def validate_default_roughcut_selection(project_dir: str | Path, audio_file: str | Path | None = None) -> None:
    """Fail closed when the default roughcut WAV does not match current selection metadata."""
    root = Path(project_dir).expanduser().resolve()
    audio = Path(audio_file).expanduser().resolve() if audio_file else root / "05_AUDIO" / "roughcut_voice.wav"
    selection_path = root / "03_ANALYSIS" / "voice_selection.json"
    tracks_path = root / "03_ANALYSIS" / "tracks.json"
    voice_tracks_path = root / "05_AUDIO" / "voice_tracks.json"
    project_metadata_path = root / "project.json"
    try:
        selection_record_present = False
        if selection_path.is_file():
            selection = json.loads(selection_path.read_text(encoding="utf-8"))
            selection_record_present = True
        elif project_metadata_path.is_file():
            project_metadata = json.loads(project_metadata_path.read_text(encoding="utf-8"))
            if not isinstance(project_metadata, dict):
                raise TypeError("project.json is not an object")
            selection_record_present = "audio_selection" in project_metadata
            selection = project_metadata.get("audio_selection")
        else:
            selection = None
        tracks = json.loads(tracks_path.read_text(encoding="utf-8"))
        voice_tracks = json.loads(voice_tracks_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, AttributeError, TypeError) as exc:
        raise _default_roughcut_selection_error("선택·트랙·WAV 생성 기록을 읽을 수 없음") from exc
    if not selection_record_present:
        # Older prepare --audio-streams projects saved the selected voice only
        # in voice_tracks.json; use it as current selection if no newer record exists.
        selection = voice_tracks
    if not isinstance(selection, dict) or not isinstance(tracks, dict) or not isinstance(voice_tracks, dict):
        raise _default_roughcut_selection_error("필수 선택 또는 WAV 생성 기록이 없음")

    selected_indexes = _transcribe_indexes(selection)
    generated_indexes = _transcribe_indexes(voice_tracks)
    if not selected_indexes:
        raise ValueError(
            "전사 대상 오디오 스트림이 비어 있습니다. `vea select-audio PROJECT --transcribe-streams INDEX --output-streams INDEX`로 "
            "전사 대상을 다시 고른 뒤 `vea audio PROJECT` 또는 `vea resume PROJECT`로 러프컷 WAV를 생성하세요."
        )
    if not generated_indexes:
        raise _default_roughcut_selection_error("WAV 생성 기록에 전사 스트림이 없음")

    audio_streams = tracks.get("audio_streams")
    source_fingerprint = tracks.get("source_fingerprint")
    if not isinstance(audio_streams, list) or not isinstance(source_fingerprint, dict):
        raise _default_roughcut_selection_error("현재 트랙 인벤토리가 불완전함")
    current_track_signature = canonical_hash(audio_streams)
    for name, record in (("선택", selection), ("WAV 생성 기록", voice_tracks)):
        if record.get("track_signature") != current_track_signature:
            raise _default_roughcut_selection_error(f"{name}의 트랙 구성이 현재 원본과 다름")
        if record.get("source_fingerprint") != source_fingerprint:
            raise _default_roughcut_selection_error(f"{name}의 원본 지문이 현재 원본과 다름")
    if selected_indexes != generated_indexes:
        raise _default_roughcut_selection_error(
            f"현재 전사 스트림 {selected_indexes}와 WAV 생성 스트림 {generated_indexes}가 다름"
        )

    outputs = voice_tracks.get("outputs")
    if not isinstance(outputs, list) or audio.name not in {Path(str(value)).name for value in outputs}:
        raise _default_roughcut_selection_error("WAV 생성 기록에 roughcut_voice.wav 출력이 없음")
    recorded_fingerprint = voice_tracks.get("roughcut_voice_fingerprint")
    if isinstance(recorded_fingerprint, dict):
        actual_fingerprint = file_fingerprint(audio, full_hash="sha256" in recorded_fingerprint)
        for key in ("size_bytes", "mtime_ns", "sha256"):
            if key in recorded_fingerprint and recorded_fingerprint.get(key) != actual_fingerprint.get(key):
                raise _default_roughcut_selection_error("roughcut_voice.wav가 생성 후 변경됨")


def _gpu_memory_used_mb() -> float | None:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    result = subprocess.run(
        [nvidia_smi, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if result.returncode:
        return None
    values: list[float] = []
    for line in result.stdout.splitlines():
        try:
            values.append(float(line.strip()))
        except ValueError:
            continue
    return max(values) if values else None


def _process_peak_ram_mb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            process = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
                return counters.PeakWorkingSetSize / (1024 * 1024)
            return None
        import resource

        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports bytes; Linux and the BSDs typically report KiB.
        return value / (1024 * 1024) if sys.platform == "darwin" else value / 1024
    except (ImportError, AttributeError, OSError):
        return None


class ResourceSampler:
    def __init__(self, interval: float = 1.0):
        self.interval = interval
        self.peak_vram_mb: float | None = None
        self.peak_ram_mb: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _sample(self) -> None:
        while not self._stop.is_set():
            vram = _gpu_memory_used_mb()
            ram = _process_peak_ram_mb()
            if vram is not None:
                self.peak_vram_mb = max(self.peak_vram_mb or 0, vram)
            if ram is not None:
                self.peak_ram_mb = max(self.peak_ram_mb or 0, ram)
            self._stop.wait(self.interval)

    def __enter__(self) -> "ResourceSampler":
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)


class ChunkProgress:
    """Persist chunk-level model, inference, and segment progress as JSONL."""

    def __init__(
        self,
        path: Path,
        requested: dict[str, Any],
        chunk_index: int,
        chunk_start: float,
        chunk_duration: float,
        heartbeat_seconds: float = 30.0,
    ) -> None:
        self.path = path
        self.requested = {
            key: requested.get(key)
            for key in (
                "model",
                "fallback_models",
                "device",
                "compute_type",
                "cpu_fallback",
                "language",
                "beam_size",
                "chunk_seconds",
                "word_timestamps",
                "audio_stream_index",
            )
        }
        self.chunk_index = chunk_index
        self.chunk_start = chunk_start
        self.chunk_duration = chunk_duration
        self.started = time.perf_counter()
        self.heartbeat_seconds = heartbeat_seconds
        self.phase = "chunk_setup"
        self.actual: dict[str, str] | None = None
        self.candidate: dict[str, str] | None = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._model_load_started: float | None = None
        self._model_load_current = 0.0
        self._model_load_total = 0.0
        self._inference_started: float | None = None
        self._inference_total = 0.0
        self._attempt_number = 0
        self._audio_processed = 0.0
        self._segment_count = 0
        self._has_segment = False
        self._decoded_until: float | None = None
        self._last_segment_start: float | None = None
        self._last_segment_end: float | None = None
        self._closed = False
        self._write("chunk_started")
        self._thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._thread.start()

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_seconds):
            self._write("heartbeat")

    def _write(self, event: str, terminal_status: str | None = None, message: str | None = None) -> None:
        now = time.perf_counter()
        with self._lock:
            inference_elapsed = self._inference_total
            if self._inference_started is not None:
                inference_elapsed += now - self._inference_started
            model_load_current = self._model_load_current
            model_load_active = 0.0
            if self._model_load_started is not None:
                model_load_active = now - self._model_load_started
                model_load_current = model_load_active
            model_load_total = self._model_load_total + model_load_active
            decoded_until = self._decoded_until
            audio_processed = self._audio_processed
            if decoded_until is not None:
                audio_processed = decoded_until
            wall_elapsed = now - self.started
            rtf = wall_elapsed / audio_processed if audio_processed > 0 else None
            inference_rtf = inference_elapsed / audio_processed if audio_processed > 0 else None
            payload = {
                "schema_version": 1,
                "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "event": event,
                "phase": self.phase,
                "chunk_index": self.chunk_index,
                "chunk_range_seconds": {
                    "start": self.chunk_start,
                    "end": self.chunk_start + self.chunk_duration,
                },
                "chunk_duration_seconds": self.chunk_duration,
                "requested": self.requested,
                "actual": self.actual,
                "model_load_candidate": self.candidate,
                "model_load_current_seconds": model_load_current,
                "model_load_total_seconds": model_load_total,
                "wall_elapsed_seconds": wall_elapsed,
                "inference_elapsed_seconds": inference_elapsed,
                "audio_processed_seconds": audio_processed,
                "decoded_until_seconds": decoded_until,
                "last_segment_start_seconds": self._last_segment_start,
                "last_segment_end_seconds": self._last_segment_end,
                "rtf": rtf,
                "inference_rtf": inference_rtf,
                "attempt_number": self._attempt_number,
                "segments_yielded": self._segment_count,
                "terminal_status": terminal_status or ("running" if not self._closed else "unknown"),
                "message": message,
            }
            if decoded_until is None:
                if self.phase == "model_load":
                    payload["progress_note"] = "모델 로드 중; 세그먼트 0; 진행률·RTF 계산 불가."
                elif self.phase == "inference":
                    payload["progress_note"] = "모델 호출/세그먼트 iterator 대기, segment 0; 진행률·RTF 계산 불가."
                else:
                    payload["progress_note"] = f"{self.phase}; segment 0; 진행률·RTF 계산 불가."
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                line = json.dumps(payload, ensure_ascii=False)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
                print(line, flush=True)
            except OSError as exc:
                print(f"전사 진행 로그를 기록하지 못했습니다: {self.path} ({exc})", file=sys.stderr, flush=True)

    def model_load_started(self, model: str, device: str, compute_type: str) -> None:
        with self._lock:
            self.phase = "model_load"
            self.candidate = {"model": model, "device": device, "compute_type": compute_type}
            self.actual = None
            self._model_load_current = 0.0
            self._model_load_started = time.perf_counter()
        self._write("model_load_started")

    def model_load_finished(self, model: str, device: str, compute_type: str) -> None:
        with self._lock:
            now = time.perf_counter()
            elapsed = now - self._model_load_started if self._model_load_started is not None else 0.0
            self._model_load_total += elapsed
            self._model_load_current = elapsed
            self._model_load_started = None
            self.actual = {"model": model, "device": device, "compute_type": compute_type}
            self.candidate = None
            self.phase = "model_loaded"
        self._write("model_load_completed")

    def model_load_failed(self, error: BaseException) -> None:
        with self._lock:
            now = time.perf_counter()
            elapsed = now - self._model_load_started if self._model_load_started is not None else 0.0
            self._model_load_total += elapsed
            self._model_load_current = elapsed
            self._model_load_started = None
            self.actual = None
            self.phase = "model_load_failed"
        self._write("model_load_failed", message=f"{type(error).__name__}: {error}")

    def inference_started(self, model: str, device: str, compute_type: str) -> None:
        with self._lock:
            self.phase = "inference"
            self.actual = {"model": model, "device": device, "compute_type": compute_type}
            self._attempt_number += 1
            self._inference_started = time.perf_counter()
            self._audio_processed = 0.0
            self._segment_count = 0
            self._has_segment = False
            self._decoded_until = None
            self._last_segment_start = None
            self._last_segment_end = None
        self._write("inference_started")

    def segment_yielded(self, segment: Any) -> None:
        end = max(0.0, min(float(segment.end), self.chunk_duration))
        start = max(0.0, min(float(segment.start), self.chunk_duration))
        with self._lock:
            self._audio_processed = max(self._audio_processed, end)
            self._segment_count += 1
            self._has_segment = True
            self._decoded_until = self._audio_processed
            self._last_segment_start = start
            self._last_segment_end = end
            self.phase = "inference"
        self._write("segment_yielded")

    def inference_attempt_failed(self, error: BaseException) -> None:
        with self._lock:
            if self._inference_started is not None:
                self._inference_total += time.perf_counter() - self._inference_started
                self._inference_started = None
            self.phase = "inference_attempt_failed"
        self._write("inference_attempt_failed", message=f"{type(error).__name__}: {error}")

    def finish(self, status: str, error: BaseException | None = None) -> None:
        if self._closed:
            return
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        with self._lock:
            if self._inference_started is not None:
                self._inference_total += time.perf_counter() - self._inference_started
                self._inference_started = None
            if status == "completed":
                self._decoded_until = self.chunk_duration
                self._audio_processed = self.chunk_duration
            self.phase = status
            self._closed = True
        self._write(
            f"chunk_{status}",
            terminal_status=status,
            message=f"{type(error).__name__}: {error}" if error is not None else None,
        )


def _split_chunk(
    audio: Path,
    destination: Path,
    start: float,
    duration: float,
    ffmpeg: str,
    audio_stream_index: int | None = None,
) -> None:
    target = destination.with_name(f".{destination.name}.part.wav")
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:.6f}",
        "-threads",
        "1",
        "-protocol_whitelist",
        OFFLINE_MEDIA_PROTOCOL_WHITELIST,
        "-i",
        str(audio),
        "-t",
        f"{duration:.6f}",
        "-map",
        f"0:{audio_stream_index}" if audio_stream_index is not None else "0:a:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        target.unlink(missing_ok=True)
        raise MediaToolError(f"전사 청크 생성 실패: {result.stderr.strip()}")
    os.replace(target, destination)


def _segment_to_dict(segment: Any) -> dict[str, Any]:
    words = getattr(segment, "words", None)
    word_data = None
    if words:
        word_data = [
            {
                "start": getattr(word, "start", None),
                "end": getattr(word, "end", None),
                "word": getattr(word, "word", ""),
                "probability": getattr(word, "probability", None),
            }
            for word in words
        ]
    return {
        "start": float(segment.start),
        "end": float(segment.end),
        "text": str(segment.text),
        "avg_logprob": getattr(segment, "avg_logprob", None),
        "no_speech_prob": getattr(segment, "no_speech_prob", None),
        "words": word_data,
    }


def _offset_segments(segments: list[dict[str, Any]], offset: float) -> list[dict[str, Any]]:
    result = []
    for item in segments:
        adjusted = dict(item)
        adjusted["start"] += offset
        adjusted["end"] += offset
        if adjusted.get("words"):
            adjusted["words"] = [
                {**word, "start": word["start"] + offset, "end": word["end"] + offset}
                for word in adjusted["words"]
            ]
        result.append(adjusted)
    return result


def _load_cached_segments(path: Path, offset: float) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return _offset_segments(data["segments"], offset)


def _checked_float(
    value: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    """Convert an untrusted floating-point field and check finiteness and range."""
    # bool is an int subclass, but is never a meaningful timestamp/count.
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    if minimum is not None and number < minimum:
        return None
    if maximum is not None and number > maximum:
        return None
    return number


def _checked_integer(value: Any, *, minimum: int = 0, maximum: int | None = None) -> int | None:
    """Check an integer field without converting it, preserving arbitrary-size ints."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < minimum or (maximum is not None and value > maximum):
        return None
    return value


def _cached_requested_numbers_problem(requested: dict[str, Any]) -> str | None:
    """Validate numeric request fields before comparing a cached request."""
    for key in ("beam_size", "chunk_seconds"):
        if key not in requested:
            continue
        if check_transcription_value(key, requested[key]) is not None:
            return f"requested_{key}_invalid"
    if "audio_stream_index" in requested and requested["audio_stream_index"] is not None:
        if _checked_integer(requested["audio_stream_index"], minimum=0) is None:
            return "requested_audio_stream_index_invalid"
    source = requested.get("source")
    if isinstance(source, dict):
        for key in ("size_bytes", "mtime_ns"):
            if key in source and _checked_integer(source[key], minimum=0) is None:
                return f"requested_source_{key}_invalid"
    return None


def _cached_chunk_time(
    value: Any,
    chunk_start: float,
    chunk_duration: float,
    *,
    overrun: float = _CHUNK_TIMESTAMP_TOLERANCE_SECONDS,
) -> float | None:
    """Return a checked chunk-relative time, bounded by the absolute chunk range.

    The time may run ``overrun`` seconds past the chunk end (and the endpoint
    tolerance before its start); it is not clamped here.
    """
    tolerance = _CHUNK_TIMESTAMP_TOLERANCE_SECONDS
    relative = _checked_float(value, minimum=-tolerance, maximum=chunk_duration + overrun)
    if relative is None:
        return None
    absolute = _checked_float(
        chunk_start + relative,
        minimum=chunk_start - tolerance,
        maximum=chunk_start + chunk_duration + overrun,
    )
    return relative if absolute is not None else None


def _stage_numeric_metadata_problem(stage: dict[str, Any], expected_chunk_index: int) -> str | None:
    metadata = stage.get("metadata")
    if not isinstance(metadata, dict):
        return None
    if "chunk_index" in metadata:
        index = _checked_integer(metadata["chunk_index"], minimum=0, maximum=expected_chunk_index)
        if index != expected_chunk_index:
            return "chunk_index_invalid"
    if "segment_count" in metadata:
        if _checked_integer(metadata["segment_count"], minimum=0) is None:
            return "segment_count_invalid"
    return None


def chunk_result_problem(data: Any, *, chunk_start: float = 0.0, chunk_duration: float | None = None) -> str | None:
    """Check the shape of a stored chunk result before any of it is used.

    Returns ``None`` when every key the merge step reads is present with a
    usable type, otherwise a short reason code. With ``chunk_duration`` a
    segment end may overrun the chunk by up to
    ``_CHUNK_END_OVERRUN_LIMIT_SECONDS`` (D-1); times are kept as stored and
    clamped later by the merge step. Word times must lie inside their own
    segment's stored start and end.
    """
    if not isinstance(data, dict):
        return "not_object"
    requested = data.get("requested")
    if not isinstance(requested, dict):
        return "requested_invalid"
    numeric_problem = _cached_requested_numbers_problem(requested)
    if numeric_problem is not None:
        return numeric_problem
    segments = data.get("segments")
    if not isinstance(segments, list):
        return "segments_invalid"
    if chunk_duration is not None:
        checked_start = _checked_float(chunk_start, minimum=0)
        checked_duration = _checked_float(chunk_duration, minimum=0)
        if checked_start is None or checked_duration is None:
            return "chunk_range_invalid"
        chunk_start = checked_start
        chunk_duration = checked_duration
        if _checked_float(chunk_start + chunk_duration, minimum=chunk_start) is None:
            return "chunk_range_invalid"

    language_probability = data.get("language_probability")
    if language_probability is not None:
        probability = _checked_float(language_probability, minimum=0, maximum=1)
        if probability is None:
            return "language_probability_invalid"
        data["language_probability"] = probability
    for segment in segments:
        if not isinstance(segment, dict):
            return "segment_not_object"
        if chunk_duration is None:
            segment_start = _checked_float(segment.get("start"))
            segment_end = _checked_float(segment.get("end"))
        else:
            # The start must lie in the chunk; only the end may overrun it.
            segment_start = _cached_chunk_time(segment.get("start"), chunk_start, chunk_duration)
            segment_end = _cached_chunk_time(
                segment.get("end"), chunk_start, chunk_duration, overrun=_CHUNK_END_OVERRUN_LIMIT_SECONDS
            )
        if segment_start is None or segment_end is None:
            return "segment_time_invalid"
        if segment_start > segment_end:
            return "segment_time_order_invalid"
        segment["start"] = segment_start
        segment["end"] = segment_end
        if not isinstance(segment.get("text"), str):
            return "segment_text_invalid"
        for key, minimum, maximum in (
            ("avg_logprob", None, None),
            ("no_speech_prob", 0, 1),
        ):
            if segment.get(key) is not None:
                number = _checked_float(segment[key], minimum=minimum, maximum=maximum)
                if number is None:
                    return f"segment_{key}_invalid"
                segment[key] = number
        words = segment.get("words")
        if words is None:
            continue
        if not isinstance(words, list):
            return "segment_words_invalid"
        for word in words:
            if not isinstance(word, dict):
                return "segment_words_invalid"
            if chunk_duration is None:
                word_start = _checked_float(word.get("start"))
                word_end = _checked_float(word.get("end"))
            else:
                word_start = _cached_chunk_time(
                    word.get("start"), chunk_start, chunk_duration, overrun=_CHUNK_END_OVERRUN_LIMIT_SECONDS
                )
                word_end = _cached_chunk_time(
                    word.get("end"), chunk_start, chunk_duration, overrun=_CHUNK_END_OVERRUN_LIMIT_SECONDS
                )
            if word_start is None or word_end is None or word_start > word_end:
                return "segment_words_invalid"
            # A word belongs to its segment: check it against the segment's
            # stored times, not only the chunk.
            if (
                word_start < segment_start - _CHUNK_TIMESTAMP_TOLERANCE_SECONDS
                or word_end > segment_end + _CHUNK_TIMESTAMP_TOLERANCE_SECONDS
            ):
                return "segment_words_invalid"
            word["start"] = word_start
            word["end"] = word_end
            if word.get("probability") is not None:
                probability = _checked_float(word["probability"], minimum=0, maximum=1)
                if probability is None:
                    return "segment_word_probability_invalid"
                word["probability"] = probability
    return None


def _boundary_text_key(text: str) -> str:
    """Letters and digits only, case-folded: what two hearings of a phrase share."""
    return "".join(
        char for char in unicodedata.normalize("NFKC", text).casefold() if unicodedata.category(char)[0] in "LN"
    )


def _suffix_prefix_overlap(left: str, right: str) -> int:
    for size in range(min(len(left), len(right)), 0, -1):
        if left.endswith(right[:size]):
            return size
    return 0


def _drop_leading_key_chars(text: str, count: int) -> str | None:
    """Remove the original characters that normalize to the first ``count`` key letters.

    Normalization can change length (``ß`` casefolds to ``ss``), so the cut is
    placed by counting each original character's normalized length, and kept
    only if the removed part normalizes to exactly ``count`` letters and the
    rest to exactly the remaining key. Otherwise None: nothing is removed.
    """
    key = _boundary_text_key(text)
    seen = 0
    index = len(text)
    for position, char in enumerate(text):
        if seen >= count:
            index = position
            break
        seen += len(_boundary_text_key(char))
    if seen != count:
        return None
    removed, rest = text[:index], text[index:]
    if _boundary_text_key(removed) != key[:count] or _boundary_text_key(rest) != key[count:]:
        return None
    while rest and not _boundary_text_key(rest[0]):
        rest = rest[1:]
    return (" " if text.startswith(" ") else "") + rest


def _trim_boundary_head(
    segment: dict[str, Any], count: int, not_before: float, heard_until: float
) -> dict[str, Any] | None:
    """Remove the first ``count`` letters of ``segment``, or return None.

    The repeated prefix is cut only when it is exactly a run of whole words
    with times, and every one of those words ends inside the time the previous
    chunk already heard (up to ``heard_until``). Without word times, or when
    the match ends inside a word, nothing is removed.
    """
    words = segment.get("words")
    if not isinstance(words, list) or not words:
        return None
    head_key = _boundary_text_key(str(segment.get("text", "")))
    removed_key = ""
    removed = 0
    for word in words:
        if len(removed_key) >= count:
            break
        if not isinstance(word, dict):
            return None
        try:
            word_end = float(word["end"])
        except (KeyError, TypeError, ValueError):
            return None
        if word_end > heard_until + _BOUNDARY_TIME_SLACK_SECONDS:
            return None
        removed_key += _boundary_text_key(str(word.get("word", "")))
        removed += 1
    # The removed words must spell exactly the matched prefix: whole words only.
    if len(removed_key) != count or removed_key != head_key[:count]:
        return None
    kept = words[removed:]
    trimmed = dict(segment)
    text = _drop_leading_key_chars(str(segment.get("text", "")), count)
    if text is None:
        return None
    trimmed["text"] = text
    trimmed["words"] = kept or None
    if kept:
        trimmed["start"] = max(float(trimmed["start"]), float(kept[0]["start"]))
    trimmed["start"] = min(max(float(trimmed["start"]), not_before), float(trimmed["end"]))
    return trimmed


def _clamp_segment_to_chunk(segment: dict[str, Any], chunk_start: float, chunk_end: float) -> dict[str, Any]:
    """D-1: keep segment and word times inside the chunk that produced them."""

    def clamp(value: Any) -> float:
        return min(max(float(value), chunk_start), chunk_end)

    clamped = {**segment, "start": clamp(segment["start"]), "end": clamp(segment["end"])}
    words = segment.get("words")
    if isinstance(words, list):
        clamped["words"] = [{**word, "start": clamp(word["start"]), "end": clamp(word["end"])} for word in words]
    return clamped


def merge_chunk_boundary_segments(
    chunks: list[tuple[float, float, list[dict[str, Any]]]],
) -> tuple[list[dict[str, Any]], int]:
    """Join per-chunk segments without overrun or boundary duplicates.

    ``chunks`` holds ``(chunk_start, chunk_end, segments)`` with absolute,
    unclamped segment times. Every segment is clamped to its chunk (D-1);
    pass ``math.inf`` as the last chunk's end to keep its times as reported.

    VAL-04 D-4: when a chunk boundary falls inside speech, the previous chunk's
    last segment runs past the boundary and the next chunk's first segment
    repeats what it heard there. Text is removed only with both kinds of
    evidence; anything else is kept as is:

    - time: the previous segment's stored end is past the boundary and the
      next segment starts inside that overrun (it was heard twice);
    - text: the next segment's letters and digits are exactly the end of the
      previous segment's. A full repeat (ending within the overrun) is dropped
      and the previous segment extended to its end; a repeated beginning of at
      least ``_BOUNDARY_MIN_PARTIAL_CHARS`` letters is cut off, the rest kept.

    Repeated speech separated in time, and a near repeat with other words,
    are both kept. Returns the merged segments and the number of boundaries
    changed.
    """
    tolerance = _CHUNK_TIMESTAMP_TOLERANCE_SECONDS
    merged: list[dict[str, Any]] = []
    changed = 0
    previous_raw_end: float | None = None
    for chunk_start, chunk_end, segments in chunks:
        raw = list(segments)
        clamped = [_clamp_segment_to_chunk(item, chunk_start, chunk_end) for item in raw]
        if merged and clamped and previous_raw_end is not None:
            previous = merged[-1]
            head = raw[0]
            heard_twice = previous_raw_end > chunk_start + tolerance and float(head["start"]) < previous_raw_end
            previous_key = _boundary_text_key(str(previous.get("text", "")))
            head_key = _boundary_text_key(str(head.get("text", "")))
            if heard_twice and previous_key and head_key:
                overlap = _suffix_prefix_overlap(previous_key, head_key)
                if (
                    overlap == len(head_key)
                    and overlap >= _BOUNDARY_MIN_FULL_CHARS
                    and float(head["end"]) <= previous_raw_end + _BOUNDARY_TIME_SLACK_SECONDS
                ):
                    merged[-1] = {**previous, "end": max(float(previous["end"]), clamped[0]["end"])}
                    clamped = clamped[1:]
                    changed += 1
                elif _BOUNDARY_MIN_PARTIAL_CHARS <= overlap < len(head_key):
                    trimmed = _trim_boundary_head(clamped[0], overlap, float(previous["end"]), previous_raw_end)
                    if trimmed is not None:
                        clamped[0] = trimmed
                        changed += 1
        previous_raw_end = float(raw[-1]["end"]) if raw else None
        merged.extend(clamped)
    return merged, changed


@dataclass(frozen=True)
class ChunkReuse:
    """Whether a completed chunk checkpoint may be reused, and whose output it is.

    ``source`` is ``checkpoint`` (same backend and version),
    ``legacy_checkpoint`` (written before PCC-02, no backend recorded; taken
    as faster-whisper output), ``checkpoint_backend_version_changed`` (same
    backend and request, other library version) or, when ``reuse`` is false,
    the reason the chunk has to be transcribed again. ``segments`` holds the
    validated stored segments (chunk-relative times) when ``reuse`` is true.
    """

    reuse: bool
    source: str
    backend: str | None = None
    backend_version: str | None = None
    segments: list[dict[str, Any]] | None = field(default=None, compare=False, repr=False)


def chunk_signature(payload: dict[str, Any], backend: str, backend_version: str) -> str:
    """Signature of one chunk request. ``payload`` is the pre-PCC-02 content."""
    return canonical_hash({**payload, "backend": backend, "backend_version": backend_version})


def _stage_backend_record(stage: dict[str, Any]) -> tuple[str, str] | str:
    """The backend name and version a new-style stage recorded, or a reason."""
    recorded = stage.get("metadata")
    if not isinstance(recorded, dict) or "backend" not in recorded or "backend_version" not in recorded:
        return "backend_record_missing"
    problem = check_backend_name(recorded["backend"])
    if problem is not None:
        return f"recorded_backend_{problem.code}"
    problem = check_backend_version(recorded["backend_version"])
    if problem is not None:
        return f"recorded_backend_version_{problem.code}"
    return recorded["backend"], recorded["backend_version"]


def decide_chunk_reuse(
    stage: Any,
    chunk_json: Path,
    payload: dict[str, Any],
    backend: str,
    backend_version: str,
    requested: dict[str, Any] | None = None,
) -> ChunkReuse:
    """Decide whether a stored chunk can be reused instead of transcribed again.

    Nothing stored is trusted because a signature matches: the stage's backend
    record and the chunk result file are validated first, and the signature is
    recomputed from the validated record. Compatibility rules (A-D3):

    1. Signature equal to the pre-PCC-02 signature (no backend in it): the
       chunk came from faster-whisper, the only backend VEA ran before, so it
       is reused while the current backend is faster-whisper. Completed
       transcription is never run again just because VEA was upgraded.
    2. Otherwise the stage must record a valid backend name and version, the
       backend must be the current one, and the signature recomputed from that
       record must equal the stored one. Same version: ``checkpoint``. Other
       version: ``checkpoint_backend_version_changed``, reused because rule 1
       already reuses chunks of unknown version and everything that shapes the
       text (model, compute type, language, beam size, glossary, audio) is
       still in the signature.
    3. The chunk result must parse, have the shape the merge step reads, carry
       the same request, and (new style) name the same backend and version as
       the stage. A legacy result must not name another backend.
    4. Anything else is transcribed again, for that chunk only. A bad record
       never stops the run and is never trusted.
    """
    if not isinstance(stage, dict) or stage.get("status") != "completed":
        return ChunkReuse(False, "not_completed")
    if not chunk_json.is_file():
        return ChunkReuse(False, "outputs_missing")
    expected_output = str(chunk_json.expanduser().resolve())
    stage_outputs = stage.get("outputs")
    if stage_outputs is not None and (not isinstance(stage_outputs, list) or expected_output not in stage_outputs):
        return ChunkReuse(False, "output_target_mismatch")
    target = stage.get("target")
    if isinstance(target, dict) and target.get("project_dir") != str(chunk_json.parents[2].resolve()):
        return ChunkReuse(False, "project_target_mismatch")
    # New checkpoints bind chunk reuse to the exact bytes written. Old PCC-02
    # records predate this field and still receive the structural validation
    # below, preserving their compatibility path.
    if "output_fingerprints" in stage:
        output_fingerprints = stage.get("output_fingerprints")
        if not isinstance(output_fingerprints, list) or len(output_fingerprints) != 1:
            return ChunkReuse(False, "output_integrity_record_invalid")
        recorded_output = output_fingerprints[0]
        if not isinstance(recorded_output, dict) or recorded_output.get("path") != expected_output:
            return ChunkReuse(False, "output_integrity_target_mismatch")
        try:
            actual_output = file_fingerprint(chunk_json, full_hash=True)
        except OSError:
            return ChunkReuse(False, "outputs_missing")
        if (
            recorded_output.get("size_bytes") != actual_output.get("size_bytes")
            or recorded_output.get("sha256") != actual_output.get("sha256")
        ):
            return ChunkReuse(False, "output_integrity_mismatch")
    chunk_index = _checked_integer(payload.get("chunk_index"), minimum=0)
    chunk_start = _checked_float(payload.get("start"), minimum=0)
    chunk_duration = _checked_float(payload.get("duration"), minimum=0)
    if chunk_index is None or chunk_start is None or chunk_duration is None:
        return ChunkReuse(False, "chunk_range_invalid")
    if _checked_float(chunk_start + chunk_duration, minimum=chunk_start) is None:
        return ChunkReuse(False, "chunk_range_invalid")
    metadata_problem = _stage_numeric_metadata_problem(stage, chunk_index)
    if metadata_problem is not None:
        return ChunkReuse(False, f"stage_{metadata_problem}")
    signature = stage.get("signature")
    if not isinstance(signature, str):
        return ChunkReuse(False, "signature_mismatch")
    if signature == canonical_hash(payload):
        if backend != LEGACY_CHECKPOINT_BACKEND:
            return ChunkReuse(False, "legacy_checkpoint_other_backend")
        source, used_backend, used_version = "legacy_checkpoint", LEGACY_CHECKPOINT_BACKEND, None
    else:
        record = _stage_backend_record(stage)
        if isinstance(record, str):
            return ChunkReuse(False, record)
        used_backend, used_version = record
        if used_backend != backend:
            return ChunkReuse(False, "backend_changed")
        if signature != chunk_signature(payload, used_backend, used_version):
            return ChunkReuse(False, "signature_mismatch")
        source = "checkpoint" if used_version == backend_version else "checkpoint_backend_version_changed"
    try:
        data = json.loads(chunk_json.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return ChunkReuse(False, "chunk_result_unreadable")
    problem = chunk_result_problem(data, chunk_start=chunk_start, chunk_duration=chunk_duration)
    if problem is not None:
        return ChunkReuse(False, f"chunk_result_{problem}")
    if requested is not None and data["requested"] != json.loads(json.dumps(requested)):
        return ChunkReuse(False, "chunk_result_request_mismatch")
    if used_version is None:
        # Pre-PCC-02 results carry no backend; one that names another is not legacy.
        if data.get("backend", LEGACY_CHECKPOINT_BACKEND) != LEGACY_CHECKPOINT_BACKEND:
            return ChunkReuse(False, "chunk_result_backend_mismatch")
    elif data.get("backend") != used_backend or data.get("backend_version") != used_version:
        return ChunkReuse(False, "chunk_result_backend_mismatch")
    elif data.get("chunk_signature") != signature:
        return ChunkReuse(False, "chunk_result_identity_mismatch")
    elif isinstance(stage.get("metadata"), dict) and "segment_count" in stage["metadata"]:
        segment_count = _checked_integer(
            stage["metadata"]["segment_count"], minimum=0, maximum=len(data["segments"])
        )
        if segment_count != len(data["segments"]):
            return ChunkReuse(False, "stage_segment_count_mismatch")
    return ChunkReuse(True, source, used_backend, used_version, segments=data["segments"])


def transcribe_project(
    project_dir: str | Path,
    audio_file: str | Path | None = None,
    model_name: str = "large-v3",
    fallback_models: list[str] | None = None,
    device: str = "cuda",
    compute_type: str = "int8_float16",
    language: str = "ko",
    beam_size: int = 5,
    chunk_seconds: int = 600,
    word_timestamps: bool = False,
    glossary_file: str | Path | None = None,
    cpu_fallback: bool = False,
    allow_non_windows: bool = False,
    output_stem: str | None = None,
    audio_stream_index: int | None = None,
    backend: str = DEFAULT_TRANSCRIPTION_BACKEND,
) -> dict[str, Any]:
    """Transcribe in resumable chunks on supported Windows and macOS hosts.

    This function is the backend-independent layer: chunking, checkpoints,
    progress records, subtitle output and the fallback order. Model loading,
    devices, compute types and inference belong to ``backend``.
    """
    if sys.platform not in {"win32", "darwin"} and not allow_non_windows:
        raise RuntimeError(
            "VEA 전사는 Windows 또는 macOS에서 실행하도록 설정되어 있습니다. "
            "다른 OS는 --allow-non-windows로 테스트/수동 진단할 때만 허용합니다."
        )
    # Keep invalid backend errors ahead of project-file checks, but validate
    # default project selection before importing an optional backend package.
    if check_backend_name(backend) is not None:
        open_backend(backend)
    root = Path(project_dir).expanduser().resolve()
    default_audio = root / "05_AUDIO" / "roughcut_voice.wav"
    audio = Path(audio_file).expanduser().resolve() if audio_file else default_audio
    if not audio.is_file():
        raise FileNotFoundError(f"전사할 오디오가 없습니다: {audio}")
    if audio == default_audio:
        validate_default_roughcut_selection(root, audio)
    # Raises if the selected backend is supported but not installed; never
    # substitute another backend.
    engine: TranscriptionBackend = open_backend(backend)
    transcript_name = safe_transcript_name(output_stem or (Path(audio_file).stem if audio_file else "transcript"))
    ffmpeg = require_binary("ffmpeg")
    info = probe_media(audio, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST)
    if info.duration <= 0:
        raise ValueError("오디오 길이가 0초입니다.")
    available_stream_indexes = {stream.global_index for stream in info.audio_streams}
    if audio_stream_index is not None and audio_stream_index not in available_stream_indexes:
        raise ValueError(
            f"전사할 오디오 전체 스트림 인덱스 {audio_stream_index}를 찾지 못했습니다. "
            f"사용 가능한 인덱스: {sorted(available_stream_indexes)}"
        )
    scratch = estimate_transcription_scratch(info.duration, chunk_seconds)
    disk_report = disk_space_report(root, scratch)
    disk_report_path = root / "10_REPORTS" / "transcription-disk-preflight.json"
    disk_report_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(disk_report_path, disk_report)
    print(disk_space_message(disk_report))
    if not disk_report["sufficient"]:
        raise RuntimeError(
            "전사 청크를 저장할 공간이 부족합니다. 다른 볼륨을 선택하거나 공간을 확보한 뒤 다시 실행하세요."
        )
    output_dir = root / "07_TRANSCRIPTS"
    chunk_dir = output_dir / ".chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    progress_path = output_dir / "transcription_progress.jsonl"
    checkpoint = Checkpoint(root)
    source_fp = file_fingerprint(audio, full_hash=True)
    glossary_data = load_glossary(glossary_file)
    glossary = str(glossary_data["prompt"])
    requested = {
        "source": source_fp,
        "audio_stream_index": audio_stream_index,
        "model": model_name,
        "fallback_models": fallback_models or ["large-v3-turbo", "medium"],
        "device": device,
        "compute_type": compute_type,
        "cpu_fallback": cpu_fallback,
        "language": language,
        "beam_size": beam_size,
        "chunk_seconds": chunk_seconds,
        "word_timestamps": word_timestamps,
        "glossary": glossary,
    }
    if chunk_seconds < 60:
        raise ValueError("chunk_seconds는 60초 이상이어야 합니다.")
    # chunk_seconds has no upper bound; compare before dividing so an int too
    # large for a float (possible from the command line) cannot overflow.
    chunk_count = 1 if chunk_seconds >= info.duration else max(1, math.ceil(info.duration / chunk_seconds))
    requested_models = list(dict.fromkeys([model_name, *(fallback_models or ["large-v3-turbo", "medium"])]))
    model_instance = None
    actual_model = None
    actual_device = device
    primary_compute = engine.primary_compute_type(device, compute_type)
    actual_compute = primary_compute
    chunk_results: list[tuple[float, float, list[dict[str, Any]]]] = []
    chunk_cache_hits = 0
    started = time.perf_counter()
    attempts: list[dict[str, str]] = []
    chunk_backends: list[dict[str, Any]] = []
    cpu_compute = engine.cpu_fallback_compute_type()
    cpu_fallback_notified = False

    def notify_cpu_fallback() -> None:
        nonlocal cpu_fallback_notified
        if not cpu_fallback_notified:
            print("CUDA 전사를 완료할 수 없어 로컬 CPU 전사로 전환합니다. 외부 모델 다운로드와 업로드는 차단되어 있습니다.")
            cpu_fallback_notified = True

    def model_plan(selected_device: str) -> list[tuple[str, str]]:
        primary = primary_compute if selected_device == device else cpu_compute
        alternatives = engine.alternate_compute_types(selected_device, primary)
        # Preserve the preferred precision while stepping down model size
        # first; try alternate supported compute types only after all configured
        # models have failed with the preferred type.
        return [
            *((name, primary) for name in requested_models),
            *((name, alternate) for alternate in alternatives for name in requested_models),
        ]

    with ResourceSampler() as sampler:
        for index in range(chunk_count):
            start = index * chunk_seconds
            remaining = info.duration - start
            duration = remaining if chunk_seconds >= remaining else float(chunk_seconds)
            chunk_suffix = f"_{transcript_name}" if transcript_name != "transcript" else ""
            chunk_path = chunk_dir / f"chunk{chunk_suffix}_{index:04d}.wav"
            chunk_json = chunk_dir / f"chunk{chunk_suffix}_{index:04d}.json"
            # Clamp only where the next chunk takes over; the last chunk keeps
            # times as the backend reported them, as before D-1.
            merge_end = float(start + duration) if index < chunk_count - 1 else math.inf
            signature_payload = {**requested, "chunk_index": index, "start": start, "duration": duration}
            signature = chunk_signature(signature_payload, engine.name, engine.version)
            stage_prefix = "transcribe" if transcript_name == "transcript" else f"transcribe_{transcript_name}"
            stage_name = f"{stage_prefix}_chunk_{index:04d}"
            reuse = decide_chunk_reuse(
                checkpoint.data.get("stages", {}).get(stage_name),
                chunk_json,
                signature_payload,
                engine.name,
                engine.version,
                requested,
            )
            if reuse.reuse and reuse.segments is not None:
                chunk_results.append((float(start), merge_end, _offset_segments(reuse.segments, start)))
                chunk_cache_hits += 1
                chunk_backends.append(
                    {
                        "chunk_index": index,
                        "backend": reuse.backend,
                        "backend_version": reuse.backend_version,
                        "source": reuse.source,
                    }
                )
                if reuse.source == "checkpoint_backend_version_changed":
                    print(
                        f"경고: 전사 청크 {index}는 {reuse.backend} {reuse.backend_version}로 만든 결과를 재사용합니다 "
                        f"(현재 {engine.version}). 다시 전사하려면 해당 청크 결과를 지우고 재실행하세요."
                    )
                continue
            _split_chunk(audio, chunk_path, start, duration, ffmpeg, audio_stream_index)
            progress = ChunkProgress(progress_path, requested, index, start, duration)
            chunk_segments: list[dict[str, Any]] | None = None
            # Continue below the model that actually succeeded on the previous
            # chunk. If that model fails on a later chunk, do not retry the same
            # known-bad primary model before trying the remaining fallbacks.
            active_plan = model_plan(actual_device)
            active_pair = (actual_model, actual_compute)
            active_rank = active_plan.index(active_pair) if actual_model and active_pair in active_plan else -1
            model_names = active_plan[active_rank + 1 :] if active_rank >= 0 else active_plan.copy()
            while chunk_segments is None:
                if model_instance is None:
                    if not model_names:
                        if device == "cuda" and cpu_fallback and actual_device != "cpu":
                            notify_cpu_fallback()
                            actual_device = "cpu"
                            actual_compute = cpu_compute
                            model_names = model_plan(actual_device)
                            continue
                        details = "; ".join(
                            f"{item['model']}({item['device']}/{item['compute_type']}): {item['error']}"
                            for item in attempts
                        )
                        error = RuntimeError(
                            "사용 가능한 Whisper 모델 후보가 모두 실패했습니다. "
                            f"시도 기록: {details or '기록 없음'}"
                        )
                        progress.finish("failed", error)
                        raise error
                    candidate, candidate_compute = model_names.pop(0)
                    actual_compute = candidate_compute
                    progress.model_load_started(candidate, actual_device, actual_compute)
                    try:
                        model_instance = engine.load_model(candidate, actual_device, actual_compute)
                        actual_model = candidate
                        progress.model_load_finished(candidate, actual_device, actual_compute)
                    except KeyboardInterrupt as exc:
                        progress.model_load_failed(exc)
                        checkpoint.fail(stage_name, exc)
                        progress.finish("interrupted", exc)
                        raise
                    except Exception as exc:
                        progress.model_load_failed(exc)
                        attempts.append(
                            {
                                "model": candidate,
                                "device": actual_device,
                                "compute_type": actual_compute,
                                "failure_type": "out_of_memory" if _looks_like_oom(exc) else "runtime_or_compatibility",
                                "error": str(exc),
                            }
                        )
                        # CUDA/cuDNN/CTranslate2 compatibility errors are not
                        # always reported as OOM. Try the configured smaller
                        # models for any load failure before stopping.
                        if model_names:
                            gc.collect()
                            continue
                        if device == "cuda" and cpu_fallback and actual_device != "cpu":
                            notify_cpu_fallback()
                            actual_device = "cpu"
                            actual_compute = cpu_compute
                            model_names = model_plan(actual_device)
                            continue
                        error = RuntimeError(
                            f"Whisper 모델 {candidate} 로드 실패 ({actual_device}/{actual_compute}): {exc}"
                        )
                        progress.finish("failed", error)
                        raise error from exc
                checkpoint.start(stage_name, signature, [chunk_json])
                try:
                    progress.inference_started(actual_model or model_name, actual_device, actual_compute)
                    generated, transcription_info = engine.transcribe(
                        model_instance,
                        str(chunk_path),
                        language=language,
                        beam_size=beam_size,
                        word_timestamps=word_timestamps,
                        initial_prompt=glossary or None,
                    )
                    chunk_segments = []
                    for segment in generated:
                        progress.segment_yielded(segment)
                        chunk_segments.append(_segment_to_dict(segment))
                    atomic_write_json(
                        chunk_json,
                        {
                            "requested": requested,
                            "backend": engine.name,
                            "backend_version": engine.version,
                            "chunk_signature": signature,
                            "model": actual_model,
                            "device": actual_device,
                            "compute_type": actual_compute,
                            "language": getattr(transcription_info, "language", language),
                            "language_probability": getattr(transcription_info, "language_probability", None),
                            "segments": chunk_segments,
                        },
                    )
                    checkpoint.complete(
                        stage_name,
                        {
                            "chunk_index": index,
                            "model": actual_model,
                            "device": actual_device,
                            "segment_count": len(chunk_segments),
                            "backend": engine.name,
                            "backend_version": engine.version,
                        },
                    )
                    chunk_backends.append(
                        {
                            "chunk_index": index,
                            "backend": engine.name,
                            "backend_version": engine.version,
                            "source": "computed",
                        }
                    )
                    progress.finish("completed")
                except KeyboardInterrupt as exc:
                    checkpoint.fail(stage_name, exc)
                    progress.finish("interrupted", exc)
                    raise
                except Exception as exc:
                    progress.inference_attempt_failed(exc)
                    checkpoint.fail(stage_name, exc)
                    if model_names:
                        attempts.append(
                            {
                                "model": actual_model or "unknown",
                                "device": actual_device,
                                "compute_type": actual_compute,
                                "failure_type": "out_of_memory" if _looks_like_oom(exc) else "runtime_or_compatibility",
                                "error": str(exc),
                            }
                        )
                        del model_instance
                        model_instance = None
                        actual_model = None
                        gc.collect()
                        continue
                    if device == "cuda" and cpu_fallback and actual_device != "cpu":
                        notify_cpu_fallback()
                        attempts.append(
                            {
                                "model": actual_model or "unknown",
                                "device": actual_device,
                                "compute_type": actual_compute,
                                "failure_type": "out_of_memory" if _looks_like_oom(exc) else "runtime_or_compatibility",
                                "error": str(exc),
                            }
                        )
                        del model_instance
                        model_instance = None
                        actual_model = None
                        actual_device = "cpu"
                        actual_compute = cpu_compute
                        model_names = model_plan(actual_device)
                        gc.collect()
                        continue
                    attempts.append(
                        {
                            "model": actual_model or "unknown",
                            "device": actual_device,
                            "compute_type": actual_compute,
                            "failure_type": "out_of_memory" if _looks_like_oom(exc) else "runtime_or_compatibility",
                            "error": str(exc),
                        }
                    )
                    error = RuntimeError(
                        "Whisper 전사 단계가 실패했습니다. "
                        f"{actual_model or 'unknown'} ({actual_device}/{actual_compute}): {exc}"
                    )
                    progress.finish("failed", error)
                    raise error from exc
            chunk_results.append((float(start), merge_end, _load_cached_segments(chunk_json, start)))
            chunk_path.unlink(missing_ok=True)

    segments_all, boundary_merges = merge_chunk_boundary_segments(chunk_results)
    final_segments = [
        SubtitleSegment(
            start=float(item["start"]),
            end=float(item["end"]),
            text=str(item.get("text", "")),
            avg_logprob=item.get("avg_logprob"),
            no_speech_prob=item.get("no_speech_prob"),
            words=item.get("words"),
        )
        for item in sorted(segments_all, key=lambda item: (item["start"], item["end"]))
    ]
    source_identity = str(source_fp.get("sha256") or canonical_hash(source_fp))
    glossary_corrections = apply_glossary_corrections(
        final_segments,
        glossary_data["corrections"],
        source_identity=source_identity,
    )
    edit_map_path = root / "04_ROUGHCUT" / "edit_map.json"
    boundaries: list[float] = []
    if edit_map_path.is_file():
        try:
            edit_map = json.loads(edit_map_path.read_text(encoding="utf-8"))
            from fractions import Fraction

            fps = Fraction(edit_map["fps"]["numerator"], edit_map["fps"]["denominator"])
            boundaries = [
                int(clip["timeline_end_frame"]) / float(fps)
                for clip in edit_map.get("clips", [])[:-1]
            ]
        except (OSError, ValueError, KeyError, TypeError):
            boundaries = []
    elapsed = time.perf_counter() - started
    metadata = {
        "requested": requested,
        "backend": engine.name,
        "backend_version": engine.version,
        "chunk_backends": chunk_backends,
        "model": actual_model or model_name,
        "device": actual_device,
        "compute_type": actual_compute,
        "duration_seconds": info.duration,
        "elapsed_seconds": elapsed,
        "chunk_count": chunk_count,
        "chunk_cache_hits": chunk_cache_hits,
        "attempts": attempts,
        "peak_ram_mb": sampler.peak_ram_mb,
        "peak_vram_mb": sampler.peak_vram_mb,
        "progress_log": str(progress_path),
        "hardware_check": (
            "Windows runtime"
            if sys.platform == "win32"
            else "macOS CPU runtime; MLX execution is not implemented"
            if sys.platform == "darwin"
            else "non-production runtime; manual validation required"
        ),
    }
    if boundary_merges:
        metadata["chunk_boundary_merge_count"] = boundary_merges
    if glossary_corrections:
        metadata["glossary_correction_count"] = len(glossary_corrections)
        metadata["glossary_correction_rule_count"] = len(glossary_data["corrections"])
    artifacts = write_transcript_artifacts(
        output_dir,
        final_segments,
        info.duration,
        metadata,
        boundaries,
        transcript_name=transcript_name,
        glossary_corrections=glossary_corrections if glossary_corrections else None,
    )
    checkpoint.data["transcription"] = {
        "status": "completed",
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "metadata": metadata,
        "outputs": {key: str(path) for key, path in artifacts.items()},
    }
    checkpoint.save()
    return {"artifacts": artifacts, "metadata": metadata, "segment_count": len(final_segments)}
