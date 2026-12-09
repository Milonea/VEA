"""Resolve the transcription settings VEA will actually request.

``vea transcribe`` and ``vea config status --resolved`` both call
:func:`resolve_transcription_settings`, so the status command reports the same
backend, model, device, compute type and chunk length the transcriber
receives. Whether that backend is installed is reported, never assumed; the
library version that really ran, and any model fallback, are recorded only in
the transcription metadata after a run.
"""

from __future__ import annotations

# Kept so callers and tests that patch ``runtime_settings.importlib.util``
# keep working; backend detection itself lives in ``transcription_backends``.
import importlib.util  # noqa: F401
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .config import (
    TRANSCRIPTION_KEYS,
    ConfigResult,
    check_transcription_value,
    model_size_rank,
)
from .environment import select_transcription_device
from .transcription_backends import (
    DEFAULT_TRANSCRIPTION_BACKEND,
    IMPLEMENTED_TRANSCRIPTION_BACKENDS,
    all_backend_availability,
    backend_availability,
    check_backend_name,
)

_BUILTIN_DEFAULTS: dict[str, Any] = {
    "backend": DEFAULT_TRANSCRIPTION_BACKEND,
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
    # ``None`` when the configured backend name is invalid (see ``errors``).
    backend: str | None = DEFAULT_TRANSCRIPTION_BACKEND
    origins: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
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


def transcription_backend_status(name: str | None = DEFAULT_TRANSCRIPTION_BACKEND) -> dict[str, Any]:
    """Report the requested backend without loading it or any model.

    ``name`` is the resolved backend; ``None`` (an invalid name) reports it as
    not installed instead of describing some other backend.
    """
    if name is not None and check_backend_name(name) is None:
        availability = backend_availability(name)
    else:
        availability = {"name": name, "installed": False, "version": None}
    return {
        "name": availability["name"],
        "installed": availability["installed"],
        "version": availability["version"],
        "implemented_backends": list(IMPLEMENTED_TRANSCRIPTION_BACKENDS),
        "available_backends": all_backend_availability(),
        "note": "실제로 사용한 backend 버전, 모델, 장치는 전사 뒤 메타데이터에만 확정 기록됩니다.",
    }


def requested_backend(config: ConfigResult, override: Any = None) -> tuple[Any, str] | None:
    """Return ``(value, origin)`` when a backend was explicitly requested.

    The built-in default is not a request: ``vea doctor`` only fails for a
    backend someone asked for on the command line or in a config layer.
    """
    if override is not None:
        return override, "cli"
    section = config.values.get("transcription")
    if isinstance(section, Mapping) and "backend" in section:
        return section["backend"], config.origins.get("transcription.backend", "config")
    return None


def _diagnostic(severity: str, code: str, key: str | None, message: str) -> dict[str, Any]:
    return {"severity": severity, "code": code, "key": key, "message": message}


def resolve_transcription_settings(
    config: ConfigResult,
    overrides: Mapping[str, Any] | None = None,
    *,
    select_device: Callable[[str | None], tuple[str, str | None]] = select_transcription_device,
) -> ResolvedTranscription:
    """Merge command-line overrides onto the layered config and validate them.

    ``overrides`` uses the ``[transcription]`` key names. ``None`` and ``False``
    mean "not given" (argparse defaults); any other value, including ``0``, is
    validated like a config value instead of being silently ignored.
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
    given = {key: value for key, value in (overrides or {}).items() if value is not None and value is not False}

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

    def checked(key: str) -> tuple[Any, bool]:
        """Return ``(value, ok)``; every field goes through the shared check."""
        value = pick(key)
        if key == "fallback_models" and origins[key] == "cli" and isinstance(value, str):
            value = [item.strip() for item in value.split(",") if item.strip()]
        if key == "glossary_file" and value is None:
            return None, True
        problem = check_transcription_value(key, value)
        if problem is not None:
            error(
                problem.code,
                f"transcription.{key}",
                f"transcription.{key}={value!r}({origins[key]})은 {problem.message}",
            )
            return None, False
        return value, True

    backend_value, backend_ok = checked("backend")
    backend: str | None = backend_value if backend_ok else None
    if backend_ok:
        problem = check_backend_name(backend_value)
        if problem is not None:
            backend = None
            error(
                problem.code,
                "transcription.backend",
                f"transcription.backend={backend_value!r}({origins['backend']})은 {problem.message}. "
                "다른 backend로 바꾸어 실행하지 않습니다",
            )
    model_value, model_ok = checked("model")
    model = model_value.strip() if model_ok else ""
    if model_ok and not model:
        error("empty_value", "transcription.model", "transcription.model이 비어 있습니다")
    fallback_value, fallback_ok = checked("fallback_models")
    fallback_models = list(fallback_value) if fallback_ok else []
    # Empty device/compute_type/language strings keep their historical meaning
    # (auto, auto, ko).
    device_value, device_ok = checked("device")
    requested_device = (device_value or "auto") if device_ok else "auto"
    compute_value, compute_ok = checked("compute_type")
    requested_compute = (compute_value or "auto") if compute_ok else "auto"
    language_value, language_ok = checked("language")
    language = (language_value or "ko") if language_ok else "ko"
    beam_value, beam_ok = checked("beam_size")
    beam_size = beam_value if beam_ok else 0
    chunk_value, chunk_ok = checked("chunk_seconds")
    chunk_seconds = chunk_value if chunk_ok else 0
    word_value, _ = checked("word_timestamps")
    word_timestamps = bool(word_value)
    glossary, _ = checked("glossary_file")
    cpu_value, _ = checked("cpu_fallback")
    cpu_fallback = bool(cpu_value)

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
            if limit is not None and origins[key] == "cli" and value > limit:
                warn(
                    "exceeds_host_constraint",
                    f"transcription.{key}",
                    f"--{key.replace('_', '-')} {value}은 호스트 제약 {constraint.name}({limit_key}={limit})을 넘지만 "
                    "명령줄에서 직접 지정했으므로 그대로 사용합니다",
                )

    device: str | None
    device_note: str | None = None
    if not device_ok:
        device = None
    else:
        try:
            device, device_note = select_device(requested_device)
        except ValueError as exc:
            device = None
            error("unsupported_device", "transcription.device", str(exc))

    compute_type: str | None
    effective_compute: str | None
    if device is None or not compute_ok:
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
        backend=backend,
        origins=origins,
        warnings=warnings,
        errors=errors,
        diagnostics=diagnostics,
    )


def transcription_value_diagnostics(config: ConfigResult) -> list[dict[str, Any]]:
    """Check merged ``[transcription]`` values only: no device probe, no CLI.

    Plain ``vea config status`` uses this to report malformed values on stderr
    while keeping its historical JSON on stdout.
    """
    diagnostics = [_diagnostic("warning", "host_constraint", None, message) for message in config.warnings]
    section = config.values.get("transcription")
    if section is None:
        return diagnostics
    if not isinstance(section, Mapping):
        source = config.origins.get("transcription", "unknown")
        diagnostics.append(
            _diagnostic("error", "invalid_section", "transcription", f"transcription({source})은 TOML 표여야 합니다: {section!r}")
        )
        return diagnostics
    for key in sorted(section):
        if key not in TRANSCRIPTION_KEYS:
            continue
        problem = check_transcription_value(key, section[key])
        if problem is not None:
            source = config.origins.get(f"transcription.{key}", "unknown")
            diagnostics.append(
                _diagnostic(
                    "error",
                    problem.code,
                    f"transcription.{key}",
                    f"transcription.{key}={section[key]!r}({source})은 {problem.message}",
                )
            )
    return diagnostics
