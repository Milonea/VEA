"""Resolve the transcription settings VEA will actually request.

``vea transcribe`` and ``vea config status --resolved`` both call
:func:`resolve_transcription_settings`, so the status command reports the same
model, device, compute type and chunk length the transcriber receives. The
backend that really ran, and any model fallback, are still recorded only in the
transcription metadata after a run; this module never claims them in advance.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .config import (
    MIN_TRANSCRIPTION_CHUNK_SECONDS,
    TRANSCRIPTION_KEYS,
    ConfigResult,
    model_size_rank,
)
from .environment import select_transcription_device

# faster-whisper is the only transcription backend VEA executes today. MLX is
# detected by ``vea doctor`` but rejected as a device by
# ``select_transcription_device``.
IMPLEMENTED_TRANSCRIPTION_BACKENDS: tuple[str, ...] = ("faster-whisper",)

_BUILTIN_DEFAULTS: dict[str, Any] = {
    "model": "large-v3",
    "fallback_models": ["large-v3-turbo", "medium"],
    "device": "auto",
    "compute_type": "auto",
    "language": "ko",
    "beam_size": 5,
    "chunk_seconds": 600,
    "word_timestamps": False,
    "glossary_file": None,
    "cpu_fallback": False,
}


@dataclass
class ResolvedTranscription:
    """Values handed to ``transcribe_project`` plus where each one came from."""

    model: str
    fallback_models: list[str]
    requested_device: str
    device: str | None
    device_note: str | None
    requested_compute_type: str
    compute_type: str | None
    # ``transcribe_project`` swaps the CUDA-only int8_float16 for int8 on CPU.
    effective_compute_type: str | None
    language: str
    beam_size: int
    chunk_seconds: int
    word_timestamps: bool
    glossary_file: str | None
    cpu_fallback: bool
    origins: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "fallback_models": list(self.fallback_models),
            "requested_device": self.requested_device,
            "device": self.device,
            "requested_compute_type": self.requested_compute_type,
            "compute_type": self.compute_type,
            "effective_compute_type": self.effective_compute_type,
            "language": self.language,
            "beam_size": self.beam_size,
            "chunk_seconds": self.chunk_seconds,
            "word_timestamps": self.word_timestamps,
            "glossary_file": self.glossary_file,
            "cpu_fallback": self.cpu_fallback,
            "origins": dict(self.origins),
        }


def transcription_backend_status() -> dict[str, Any]:
    """Report the only executable backend without loading it or any model."""
    try:
        installed = importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        installed = False
    return {
        "name": "faster-whisper",
        "installed": installed,
        "implemented_backends": list(IMPLEMENTED_TRANSCRIPTION_BACKENDS),
        "note": "실제로 사용한 backend, 모델, 장치는 전사 뒤 메타데이터에만 확정 기록됩니다.",
    }


def _diagnostic(severity: str, code: str, key: str | None, message: str) -> dict[str, Any]:
    return {"severity": severity, "code": code, "key": key, "message": message}


def resolve_transcription_settings(
    config: ConfigResult,
    overrides: Mapping[str, Any] | None = None,
    *,
    select_device: Callable[[str | None], tuple[str, str | None]] = select_transcription_device,
) -> ResolvedTranscription:
    """Merge command-line overrides onto the layered config and validate them.

    ``overrides`` uses the ``[transcription]`` key names. Falsy override values
    mean "not given", matching the historical ``args.x or config`` behavior.
    Problems are collected into ``errors`` and ``warnings`` (plain messages)
    and ``diagnostics`` (severity, code, key, message) instead of being
    dropped, so a caller can refuse to start or show them to a person.
    """
    warnings: list[str] = []
    errors: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    origins: dict[str, str] = {}

    def warn(code: str, key: str | None, message: str) -> None:
        warnings.append(message)
        diagnostics.append(_diagnostic("warning", code, key, message))

    def error(code: str, key: str | None, message: str) -> None:
        errors.append(message)
        diagnostics.append(_diagnostic("error", code, key, message))

    for message in config.warnings:
        warn("host_constraint", None, message)

    options_raw = config.values.get("transcription", {})
    if isinstance(options_raw, Mapping):
        options: Mapping[str, Any] = options_raw
    else:
        options = {}
        source = config.origins.get("transcription", "unknown")
        error(
            "invalid_section",
            "transcription",
            f"transcription({source})은 TOML 표([transcription])여야 합니다: {options_raw!r}. "
            "이 상태로는 설정도 호스트 제약도 적용할 수 없습니다",
        )
    given = {key: value for key, value in (overrides or {}).items() if value}

    for key in sorted(set(options) - TRANSCRIPTION_KEYS):
        source = config.origins.get(f"transcription.{key}", "unknown")
        warn("unknown_key", f"transcription.{key}", f"transcription.{key}({source})은 VEA가 읽지 않는 키라 적용되지 않습니다")

    def pick(key: str) -> Any:
        if key in given:
            origins[key] = "cli"
            return given[key]
        if key in options:
            origins[key] = config.origins.get(f"transcription.{key}", "config")
            return options[key]
        origins[key] = "builtin_default"
        default = _BUILTIN_DEFAULTS[key]
        return list(default) if isinstance(default, list) else default

    def invalid_type(key: str, expected: str, value: Any) -> None:
        error(
            "invalid_type",
            f"transcription.{key}",
            f"transcription.{key}({origins[key]})은 {expected}이어야 합니다: {value!r}",
        )

    def int_value(key: str) -> int:
        value = pick(key)
        if isinstance(value, bool):
            invalid_type(key, "정수", value)
            return 0
        try:
            return int(value)
        except (TypeError, ValueError):
            invalid_type(key, "정수", value)
            return 0

    model_raw = pick("model")
    if not isinstance(model_raw, str):
        invalid_type("model", "문자열", model_raw)
        model = ""
    else:
        model = model_raw.strip()
        if not model:
            error("empty_value", "transcription.model", "transcription.model이 비어 있습니다")
    fallback_raw = pick("fallback_models")
    if isinstance(fallback_raw, str) and origins["fallback_models"] == "cli":
        fallback_models = [item.strip() for item in fallback_raw.split(",") if item.strip()]
    elif isinstance(fallback_raw, list) and all(isinstance(item, str) for item in fallback_raw):
        fallback_models = list(fallback_raw)
    else:
        invalid_type("fallback_models", "문자열 목록", fallback_raw)
        fallback_models = []
    requested_device = str(pick("device") or "auto")
    requested_compute = str(pick("compute_type") or "auto")
    language = str(pick("language") or "ko")
    beam_size = int_value("beam_size")
    chunk_seconds = int_value("chunk_seconds")
    word_timestamps = bool(pick("word_timestamps"))
    glossary = pick("glossary_file")
    cpu_fallback = bool(pick("cpu_fallback"))

    invalid_keys = {item["key"] for item in diagnostics if item["severity"] == "error"}
    if beam_size < 1 and "transcription.beam_size" not in invalid_keys:
        error("out_of_range", "transcription.beam_size", f"transcription.beam_size는 1 이상이어야 합니다: {beam_size}")
    if chunk_seconds < MIN_TRANSCRIPTION_CHUNK_SECONDS and "transcription.chunk_seconds" not in invalid_keys:
        error(
            "out_of_range",
            "transcription.chunk_seconds",
            f"transcription.chunk_seconds={chunk_seconds}({origins['chunk_seconds']})는 "
            f"전사 단계가 거부합니다. {MIN_TRANSCRIPTION_CHUNK_SECONDS}초 이상이어야 합니다",
        )

    # Command-line values are explicit choices: keep them, but say when they
    # exceed an active host constraint.
    for constraint in config.active_constraints:
        limits = constraint.limits
        max_rank = model_size_rank(limits.get("max_model")) if limits.get("max_model") else None
        if max_rank is not None and origins["model"] == "cli":
            rank = model_size_rank(model)
            if rank is not None and rank > max_rank:
                warn(
                    "exceeds_host_constraint",
                    "transcription.model",
                    f"--model {model}은 호스트 제약 {constraint.name}(max_model={limits['max_model']})을 넘지만 "
                    "명령줄에서 직접 지정했으므로 그대로 사용합니다",
                )
        if max_rank is not None and origins["fallback_models"] == "cli":
            over = [item for item in fallback_models if (model_size_rank(item) or 0) > max_rank]
            if over:
                warn(
                    "exceeds_host_constraint",
                    "transcription.fallback_models",
                    f"--fallback-models의 {', '.join(over)}은 호스트 제약 {constraint.name}"
                    f"(max_model={limits['max_model']})을 넘지만 명령줄에서 직접 지정했으므로 그대로 사용합니다",
                )
        for key, value, limit_key in (
            ("beam_size", beam_size, "max_beam_size"),
            ("chunk_seconds", chunk_seconds, "max_chunk_seconds"),
        ):
            limit = limits.get(limit_key)
            if limit is not None and origins[key] == "cli" and value > int(limit):
                warn(
                    "exceeds_host_constraint",
                    f"transcription.{key}",
                    f"--{key.replace('_', '-')} {value}은 호스트 제약 {constraint.name}({limit_key}={limit})을 넘지만 "
                    "명령줄에서 직접 지정했으므로 그대로 사용합니다",
                )

    device: str | None
    device_note: str | None = None
    try:
        device, device_note = select_device(requested_device)
    except ValueError as exc:
        device = None
        error("unsupported_device", "transcription.device", str(exc))

    compute_type: str | None
    effective_compute: str | None
    if device is None:
        compute_type = effective_compute = None
    else:
        compute_type = requested_compute
        if compute_type.casefold() in {"", "auto", "automatic"}:
            compute_type = "int8_float16" if device == "cuda" else "int8"
        effective_compute = "int8" if device == "cpu" and compute_type == "int8_float16" else compute_type
        if effective_compute != compute_type:
            warn(
                "compute_type_substituted",
                "transcription.compute_type",
                f"compute_type={compute_type}은 CUDA 전용이라 CPU 전사에서는 {effective_compute}로 실행됩니다",
            )

    return ResolvedTranscription(
        model=model,
        fallback_models=fallback_models,
        requested_device=requested_device,
        device=device,
        device_note=device_note,
        requested_compute_type=requested_compute,
        compute_type=compute_type,
        effective_compute_type=effective_compute,
        language=language,
        beam_size=beam_size,
        chunk_seconds=chunk_seconds,
        word_timestamps=word_timestamps,
        glossary_file=str(glossary) if glossary else None,
        cpu_fallback=cpu_fallback,
        origins=origins,
        warnings=warnings,
        errors=errors,
        diagnostics=diagnostics,
    )
