"""Transcription backend boundary.

``transcribe_project`` owns everything that does not depend on the speech
recognition library: chunking, checkpoints, progress records, subtitle
output and the order in which fallbacks are tried. A backend owns model
loading, device and compute type rules, inference and its capability report.

faster-whisper is the only backend today. Adding another backend means adding
an adapter here and its name to :data:`IMPLEMENTED_TRANSCRIPTION_BACKENDS`;
a requested backend that is missing is an error, never silently replaced.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import re
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

DEFAULT_TRANSCRIPTION_BACKEND = "faster-whisper"
# Checkpoints written before PCC-02 carry no backend; they were all produced
# by faster-whisper, the only backend VEA ever executed.
LEGACY_CHECKPOINT_BACKEND = "faster-whisper"
UNKNOWN_BACKEND_VERSION = "unknown"

# A backend library version as recorded in checkpoints and metadata: a short
# PEP 440-like token such as ``1.1.1``, ``1.2.0rc1`` or ``1.2.1+cu121``, or
# ``unknown`` when the library does not report one.
_VERSION_PATTERN = re.compile(r"[0-9][0-9A-Za-z.+!_-]{0,63}")


class BackendUnavailableError(RuntimeError):
    """The requested backend is not installed or cannot be imported."""


@contextmanager
def _offline_model_loading() -> Iterator[None]:
    """Make model resolution explicitly offline for the duration of loading."""
    policy = {
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    previous = {key: os.environ.get(key) for key in policy}
    os.environ.update(policy)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@dataclass(frozen=True)
class BackendProblem:
    """Why a backend name or version cannot be used."""

    code: str
    message: str


def check_backend_name(value: Any) -> BackendProblem | None:
    """Validate a backend name without converting it."""
    if not isinstance(value, str):
        return BackendProblem("invalid_type", "문자열이어야 합니다")
    if not value.strip():
        return BackendProblem("empty_value", "비어 있습니다")
    if value not in IMPLEMENTED_TRANSCRIPTION_BACKENDS:
        return BackendProblem(
            "unsupported_backend",
            f"지원하지 않는 전사 backend입니다 (구현됨: {', '.join(IMPLEMENTED_TRANSCRIPTION_BACKENDS)})",
        )
    return None


def check_backend_version(value: Any) -> BackendProblem | None:
    """Validate a recorded backend library version."""
    if not isinstance(value, str):
        return BackendProblem("invalid_type", "문자열이어야 합니다")
    if value == UNKNOWN_BACKEND_VERSION or _VERSION_PATTERN.fullmatch(value):
        return None
    return BackendProblem("invalid_version", "버전 형식(예: 1.1.1)이 아닙니다")


class TranscriptionBackend(Protocol):
    """What the common transcription layer needs from a backend.

    ``transcribe`` returns ``(segments, info)``. Each segment has ``start``,
    ``end`` and ``text`` and may have ``avg_logprob``, ``no_speech_prob`` and
    ``words`` (objects with ``start``, ``end``, ``word``, ``probability``).
    ``info`` may have ``language`` and ``language_probability``.
    """

    name: str
    version: str

    def primary_compute_type(self, device: str, compute_type: str) -> str: ...

    def alternate_compute_types(self, device: str, primary: str) -> list[str]: ...

    def cpu_fallback_compute_type(self) -> str: ...

    def load_model(self, name: str, device: str, compute_type: str) -> Any: ...

    def transcribe(
        self,
        model: Any,
        audio_path: str,
        *,
        language: str,
        beam_size: int,
        word_timestamps: bool,
        initial_prompt: str | None,
    ) -> tuple[Iterable[Any], Any]: ...


def _module_version(module: Any, distribution: str) -> str:
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        try:
            version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            version = None
    if not isinstance(version, str) or check_backend_version(version) is not None:
        return UNKNOWN_BACKEND_VERSION
    return version


class FasterWhisperBackend:
    """faster-whisper (CTranslate2) adapter. Behaviour matches VEA before PCC-02."""

    name = "faster-whisper"
    module_name = "faster_whisper"
    distribution = "faster-whisper"

    def __init__(self) -> None:
        try:
            module = __import__(self.module_name)
            whisper_model = module.WhisperModel
        except (ImportError, AttributeError) as exc:
            raise BackendUnavailableError(
                "faster-whisper가 설치되지 않았습니다. 현재 OS의 VEA 설치 스크립트를 실행하세요."
            ) from exc
        self._whisper_model = whisper_model
        self.version = _module_version(module, self.distribution)

    def primary_compute_type(self, device: str, compute_type: str) -> str:
        # int8_float16 is CUDA-specific. If CPU was explicitly selected, prefer
        # the supported low-memory CPU mode instead of failing during model load.
        return "int8" if device == "cpu" and compute_type == "int8_float16" else compute_type

    def alternate_compute_types(self, device: str, primary: str) -> list[str]:
        if device == "cuda":
            return [value for value in ("int8", "float16", "int8_float16") if value != primary]
        return [value for value in ("int8", "int8_float32", "float32") if value != primary]

    def cpu_fallback_compute_type(self) -> str:
        return "int8"

    def load_model(self, name: str, device: str, compute_type: str) -> Any:
        # faster-whisper 1.2.1 accepts local_files_only and resolves model IDs
        # from its local Hugging Face cache. Never fall back to a download.
        with _offline_model_loading():
            try:
                return self._whisper_model(
                    name,
                    device=device,
                    compute_type=compute_type,
                    local_files_only=True,
                )
            except TypeError as exc:
                if "local_files_only" in str(exc):
                    raise BackendUnavailableError(
                        "설치된 faster-whisper가 오프라인 모델 로딩(local_files_only)을 지원하지 않습니다. "
                        "지원 버전 1.2.1을 설치하세요. 외부 모델 다운로드는 허용하지 않습니다."
                    ) from exc
                if "LocalEntryNotFoundError" in type(exc).__name__ or "not found in cache" in str(exc).casefold():
                    raise RuntimeError(
                        f"Whisper 모델 {name!r}이 로컬 캐시에 없습니다. 네트워크를 연결해 모델을 미리 설치한 뒤 다시 실행하세요. "
                        "전사 중 외부 다운로드는 차단되어 있습니다."
                    ) from exc
                raise
            except Exception as exc:
                if "LocalEntryNotFoundError" in type(exc).__name__ or "not found in cache" in str(exc).casefold():
                    raise RuntimeError(
                        f"Whisper 모델 {name!r}이 로컬 캐시에 없습니다. 네트워크를 연결해 모델을 미리 설치한 뒤 다시 실행하세요. "
                        "전사 중 외부 다운로드는 차단되어 있습니다."
                    ) from exc
                raise

    def transcribe(
        self,
        model: Any,
        audio_path: str,
        *,
        language: str,
        beam_size: int,
        word_timestamps: bool,
        initial_prompt: str | None,
    ) -> tuple[Iterator[Any], Any]:
        kwargs: dict[str, Any] = {
            "language": language,
            "beam_size": beam_size,
            "word_timestamps": word_timestamps,
            "condition_on_previous_text": True,
        }
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        return model.transcribe(audio_path, **kwargs)


_BACKEND_CLASSES: dict[str, type] = {"faster-whisper": FasterWhisperBackend}
IMPLEMENTED_TRANSCRIPTION_BACKENDS: tuple[str, ...] = tuple(_BACKEND_CLASSES)


def open_backend(name: Any) -> TranscriptionBackend:
    """Return the requested backend or raise; never substitute another one.

    ``ValueError`` (or ``TypeError`` for a non-string) means the name is not a
    supported backend. :class:`BackendUnavailableError` means it is supported
    but not installed on this host.
    """
    problem = check_backend_name(name)
    if problem is not None:
        error = TypeError if problem.code == "invalid_type" else ValueError
        raise error(f"전사 backend {name!r}: {problem.message}")
    return _BACKEND_CLASSES[name]()


def backend_availability(name: str) -> dict[str, Any]:
    """Report whether one backend can run here without importing it or a model."""
    cls = _BACKEND_CLASSES[name]
    module = sys.modules.get(cls.module_name)
    if module is not None:
        installed = True
    else:
        try:
            installed = importlib.util.find_spec(cls.module_name) is not None
        except (ImportError, ValueError):
            installed = False
    version: str | None = None
    if installed:
        version = _module_version(module, cls.distribution)
    return {"name": name, "installed": installed, "version": version}


def all_backend_availability() -> list[dict[str, Any]]:
    return [backend_availability(name) for name in IMPLEMENTED_TRANSCRIPTION_BACKENDS]
