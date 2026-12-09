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


def _int_value(name: str, value: Any, errors: list[str]) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        errors.append(f"transcription.{name}은 정수여야 합니다: {value!r}")
        return 0


def resolve_transcription_settings(
    config: ConfigResult,
    overrides: Mapping[str, Any] | None = None,
    *,
    select_device: Callable[[str | None], tuple[str, str | None]] = select_transcription_device,
) -> ResolvedTranscription:
    """Merge command-line overrides onto the layered config and validate them.

    ``overrides`` uses the ``[transcription]`` key names. Falsy override values
    mean "not given", matching the historical ``args.x or config`` behavior.
    Problems are collected into ``errors`` and ``warnings`` instead of being
    dropped, so a caller can refuse to start or show them to a person.
    """
    options_raw = config.values.get("transcription", {})
    options: Mapping[str, Any] = options_raw if isinstance(options_raw, Mapping) else {}
    given = {key: value for key, value in (overrides or {}).items() if value}
    warnings: list[str] = list(config.warnings)
    errors: list[str] = []
    origins: dict[str, str] = {}

    for key in sorted(set(options) - TRANSCRIPTION_KEYS):
        source = config.origins.get(f"transcription.{key}", "unknown")
        warnings.append(f"transcription.{key}({source})은 VEA가 읽지 않는 키라 적용되지 않습니다")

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

    model = str(pick("model") or "")
    if not model:
        errors.append("transcription.model이 비어 있습니다")
    fallback_raw = pick("fallback_models")
    if isinstance(fallback_raw, str):
        fallback_models = [item.strip() for item in fallback_raw.split(",") if item.strip()]
        if origins["fallback_models"] != "cli":
            errors.append("transcription.fallback_models는 TOML 목록이어야 합니다")
    else:
        fallback_models = [str(item) for item in (fallback_raw or [])]
    requested_device = str(pick("device") or "auto")
    requested_compute = str(pick("compute_type") or "auto")
    language = str(pick("language") or "ko")
    beam_size = _int_value("beam_size", pick("beam_size"), errors)
    chunk_seconds = _int_value("chunk_seconds", pick("chunk_seconds"), errors)
    word_timestamps = bool(pick("word_timestamps"))
    glossary = pick("glossary_file")
    cpu_fallback = bool(pick("cpu_fallback"))

    if beam_size < 1 and not any("beam_size" in item for item in errors):
        errors.append(f"transcription.beam_size는 1 이상이어야 합니다: {beam_size}")
    if chunk_seconds < MIN_TRANSCRIPTION_CHUNK_SECONDS and not any("chunk_seconds" in item for item in errors):
        errors.append(
            f"transcription.chunk_seconds={chunk_seconds}({origins['chunk_seconds']})는 "
            f"전사 단계가 거부합니다. {MIN_TRANSCRIPTION_CHUNK_SECONDS}초 이상이어야 합니다"
        )

    # Command-line values are explicit choices: keep them, but say when they
    # exceed an active host constraint.
    for constraint in config.active_constraints:
        limits = constraint.limits
        max_rank = model_size_rank(limits.get("max_model")) if limits.get("max_model") else None
        if max_rank is not None and origins["model"] == "cli":
            rank = model_size_rank(model)
            if rank is not None and rank > max_rank:
                warnings.append(
                    f"--model {model}은 호스트 제약 {constraint.name}(max_model={limits['max_model']})을 넘지만 "
                    "명령줄에서 직접 지정했으므로 그대로 사용합니다"
                )
        for key, value, limit_key in (
            ("beam_size", beam_size, "max_beam_size"),
            ("chunk_seconds", chunk_seconds, "max_chunk_seconds"),
        ):
            limit = limits.get(limit_key)
            if limit is not None and origins[key] == "cli" and value > int(limit):
                warnings.append(
                    f"--{key.replace('_', '-')} {value}은 호스트 제약 {constraint.name}({limit_key}={limit})을 넘지만 "
                    "명령줄에서 직접 지정했으므로 그대로 사용합니다"
                )

    device: str | None
    device_note: str | None = None
    try:
        device, device_note = select_device(requested_device)
    except ValueError as exc:
        device = None
        errors.append(str(exc))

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
            warnings.append(
                f"compute_type={compute_type}은 CUDA 전용이라 CPU 전사에서는 {effective_compute}로 실행됩니다"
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
    )
