"""Layered, cross-platform VEA configuration loading."""

from __future__ import annotations

import os
import platform
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Single source of truth for the selectable run profiles. The CLI reads this
# tuple for its ``--profile`` choices.
SUPPORTED_PROFILES: tuple[str, ...] = ("development", "lightweight", "production", "validation")

# ``transcribe_project`` rejects shorter chunks. Configuration resolution
# reports the same limit before any disk preflight or model work starts.
MIN_TRANSCRIPTION_CHUNK_SECONDS = 60

TRANSCRIPTION_KEYS: frozenset[str] = frozenset(
    {
        "model",
        "fallback_models",
        "device",
        "compute_type",
        "language",
        "beam_size",
        "chunk_seconds",
        "word_timestamps",
        "cpu_fallback",
        "glossary_file",
    }
)

# Accepted integer range for every numeric transcription field. Values are
# never coerced: floats (including inf, -inf, nan), booleans and numeric
# strings are type errors, and anything outside the range is out of range.
#
# beam_size 1..20: 0 or less has no meaning for beam search. faster-whisper
#   defaults to 5 and each extra beam adds decoder state and time roughly
#   linearly, with no measurable accuracy gain far beyond 10. 20 leaves room for
#   experiments while catching typos such as 500.
# chunk_seconds 60..3600: transcribe_project rejects chunks under 60 s. Each
#   chunk is cut to a 16 kHz mono WAV and decoded whole in memory (3600 s is
#   about 115 MB int16, 230 MB float32), and a failed chunk is redone from its
#   start, so one hour is the largest chunk that keeps memory and resume cost
#   bounded. Production uses 600.
TRANSCRIPTION_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "beam_size": (1, 20),
    "chunk_seconds": (MIN_TRANSCRIPTION_CHUNK_SECONDS, 3600),
}
TRANSCRIPTION_STRING_KEYS: frozenset[str] = frozenset({"model", "device", "compute_type", "language", "glossary_file"})
TRANSCRIPTION_BOOL_KEYS: frozenset[str] = frozenset({"word_timestamps", "cpu_fallback"})
TRANSCRIPTION_STRING_LIST_KEYS: frozenset[str] = frozenset({"fallback_models"})

# Relative memory footprint of known Whisper model names. Unknown names (for
# example a local model directory) cannot be ranked; they are reported rather
# than silently accepted or replaced.
_MODEL_SIZE_RANK: dict[str, int] = {
    "tiny": 1,
    "tiny.en": 1,
    "base": 2,
    "base.en": 2,
    "small": 3,
    "small.en": 3,
    "distil-small.en": 3,
    "medium": 4,
    "medium.en": 4,
    "distil-medium.en": 4,
    "turbo": 5,
    "large-v3-turbo": 5,
    "distil-large-v2": 5,
    "distil-large-v3": 5,
    "large": 6,
    "large-v1": 6,
    "large-v2": 6,
    "large-v3": 6,
}

_BASE_LAYER_NAMES = frozenset({"common", "windows", "macos", "linux"})
_CONSTRAINT_LIMIT_KEYS = frozenset({"max_model", "fallback_model", "max_beam_size", "max_chunk_seconds"})
_CONSTRAINT_MATCH_KEYS = frozenset({"hosts", "below_total_memory_gib", "apply_when_memory_unknown"})


class ConfigError(ValueError):
    """Raised when a configured TOML layer cannot be loaded safely."""


@dataclass(frozen=True)
class FieldProblem:
    """Why a ``[transcription]`` value cannot be used. ``code`` is
    ``invalid_type`` or ``out_of_range``; ``message`` names the expectation."""

    code: str
    message: str


def check_transcription_value(key: str, value: Any) -> FieldProblem | None:
    """Validate one ``[transcription]`` value without converting it.

    The host constraint step and the transcription resolver both call this, so
    a value is either usable everywhere or reported everywhere. Unknown keys
    return ``None``; the resolver reports those separately.
    """
    if key in TRANSCRIPTION_INT_BOUNDS:
        low, high = TRANSCRIPTION_INT_BOUNDS[key]
        # bool is a subclass of int, and float covers inf, -inf and nan.
        if isinstance(value, bool) or not isinstance(value, int):
            return FieldProblem("invalid_type", f"{low}~{high} 범위의 정수여야 합니다")
        if not low <= value <= high:
            return FieldProblem("out_of_range", f"{low}~{high} 범위의 정수여야 합니다")
        return None
    if key in TRANSCRIPTION_STRING_KEYS:
        return None if isinstance(value, str) else FieldProblem("invalid_type", "문자열이어야 합니다")
    if key in TRANSCRIPTION_BOOL_KEYS:
        return None if isinstance(value, bool) else FieldProblem("invalid_type", "true 또는 false여야 합니다")
    if key in TRANSCRIPTION_STRING_LIST_KEYS:
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return None
        return FieldProblem("invalid_type", "문자열 목록이어야 합니다")
    return None


@dataclass(frozen=True)
class HostConstraint:
    """A host limit applied after every configuration layer has merged.

    ``adjustments`` lists values that were lowered because they came from the
    repository defaults or a profile. ``warnings`` lists values above the limit
    that a person set explicitly (local, project, explicit or task layer).
    Those are kept and reported, never silently replaced.
    """

    name: str
    active: bool
    reason: str
    limits: dict[str, Any]
    adjustments: tuple[dict[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "active": self.active,
            "reason": self.reason,
            "limits": dict(self.limits),
            "adjustments": [dict(item) for item in self.adjustments],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class ConfigResult:
    values: dict[str, Any]
    sources: tuple[str, ...]
    # ``section.key`` → label of the layer (or host constraint) that supplied
    # the final value.
    origins: dict[str, str] = field(default_factory=dict)
    host: dict[str, Any] = field(default_factory=dict)
    host_constraints: tuple[HostConstraint, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def active_constraints(self) -> tuple[HostConstraint, ...]:
        return tuple(item for item in self.host_constraints if item.active)


def host_config_name(system: str | None = None) -> str:
    name = (system or platform.system()).casefold()
    if name == "windows":
        return "windows"
    if name == "darwin":
        return "macos"
    if name == "linux":
        return "linux"
    return "common"


def repository_config_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "config"


def default_local_config_path(
    *,
    system: str | None = None,
    environment: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    env = os.environ if environment is None else environment
    name = (system or platform.system()).casefold()
    user_home = Path(home).expanduser() if home is not None else Path.home()
    if name == "windows":
        base = env.get("LOCALAPPDATA") or str(user_home / "AppData" / "Local")
        return Path(base) / "VEA" / "config.toml"
    if name == "darwin":
        return user_home / "Library" / "Application Support" / "VEA" / "config.toml"
    base = env.get("XDG_CONFIG_HOME") or str(user_home / ".config")
    return Path(base) / "vea" / "config.toml"


def _record_origins(value: Any, label: str, origins: dict[str, str], prefix: str) -> None:
    if isinstance(value, Mapping):
        for child, item in value.items():
            _record_origins(item, label, origins, f"{prefix}.{child}")
    else:
        origins[prefix] = label


def _merge(
    target: dict[str, Any],
    layer: Mapping[str, Any],
    origins: dict[str, str] | None = None,
    label: str = "",
    prefix: str = "",
) -> None:
    for key, value in layer.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        current = target.get(key)
        if isinstance(current, dict) and isinstance(value, Mapping):
            _merge(current, value, origins, label, dotted)
        elif isinstance(value, Mapping):
            target[key] = {str(child): item for child, item in value.items()}
            if origins is not None:
                _record_origins(value, label, origins, dotted)
        else:
            target[key] = value
            if origins is not None:
                origins[dotted] = label


def _read_layer(path: Path, *, required: bool) -> dict[str, Any] | None:
    if not path.is_file():
        if required:
            raise ConfigError(f"설정 파일을 찾을 수 없습니다: {path}")
        return None
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"설정 파일을 읽지 못했습니다: {path}: {exc}") from exc
    return value


def model_size_rank(name: Any) -> int | None:
    """Return the relative size of a known Whisper model name, else ``None``."""
    return _MODEL_SIZE_RANK.get(str(name).strip().casefold())


def _detect_total_memory_bytes() -> int | None:
    # Imported lazily: environment.py pulls in workspace discovery, which the
    # plain configuration loader does not otherwise need.
    from .environment import _memory_total_bytes

    return _memory_total_bytes()


def _is_default_or_profile_layer(label: str | None) -> bool:
    return label is None or label in _BASE_LAYER_NAMES or label.startswith("profile:")


def _constraint_applies(match: Mapping[str, Any], host: str, memory_bytes: int | None) -> tuple[bool, str]:
    hosts = [str(item) for item in match.get("hosts", [])]
    if hosts and host not in hosts:
        return False, f"호스트 {host}는 적용 대상({', '.join(hosts)})이 아닙니다"
    threshold_gib = match.get("below_total_memory_gib")
    if threshold_gib is None:
        return True, f"호스트 {host}"
    if memory_bytes is None:
        if bool(match.get("apply_when_memory_unknown", False)):
            return True, "전체 메모리를 확인하지 못해 안전 쪽으로 적용했습니다"
        return False, "전체 메모리를 확인하지 못했고 이 제약은 그때 적용하지 않습니다"
    gib = memory_bytes / 1024**3
    if memory_bytes < float(threshold_gib) * 1024**3:
        return True, f"전체 메모리 {gib:.1f} GiB < {float(threshold_gib):g} GiB"
    return False, f"전체 메모리 {gib:.1f} GiB ≥ {float(threshold_gib):g} GiB"


def _apply_transcription_limits(
    name: str,
    limits: Mapping[str, Any],
    values: dict[str, Any],
    origins: dict[str, str],
) -> tuple[list[dict[str, Any]], list[str]]:
    section = values.get("transcription")
    if section is None:
        return [], []
    if not isinstance(section, dict):
        # Never guess at a malformed section. Report it; the resolver turns the
        # same condition into an error before any transcription work starts.
        return [], [
            f"transcription 섹션이 TOML 표가 아니라({type(section).__name__}, {origins.get('transcription')}) "
            f"호스트 제약 {name}을 적용하지 못했습니다"
        ]
    adjustments: list[dict[str, Any]] = []
    warnings: list[str] = []
    constraint_label = f"constraint:{name}"

    def lower(key: str, after: Any) -> None:
        dotted = f"transcription.{key}"
        adjustments.append(
            {"key": dotted, "before": section.get(key), "after": after, "replaced_origin": origins.get(dotted)}
        )
        section[key] = after
        origins[dotted] = constraint_label

    def keep_with_warning(key: str, limit_text: str) -> None:
        dotted = f"transcription.{key}"
        warnings.append(
            f"{dotted}={section.get(key)!r} 값은 호스트 제약 {name}({limit_text})을 넘지만 "
            f"{origins.get(dotted)} 레이어에서 직접 지정했으므로 그대로 둡니다"
        )

    max_model = limits.get("max_model")
    if max_model is not None:
        max_rank = model_size_rank(max_model)
        if max_rank is None:
            raise ConfigError(f"호스트 제약 {name}의 max_model을 알 수 없습니다: {max_model}")

        def within(item: Any) -> bool:
            rank = model_size_rank(item)
            return rank is not None and rank <= max_rank

        model = section.get("model")
        raw_fallbacks = section.get("fallback_models", [])
        # Only valid values are compared; any other shape is left untouched
        # and reported by the resolver through the same check.
        fallbacks_valid = check_transcription_value("fallback_models", raw_fallbacks) is None
        fallbacks = list(raw_fallbacks) if fallbacks_valid else []
        if model is not None and check_transcription_value("model", model) is not None:
            warnings.append(
                f"transcription.model={model!r}이 문자열이 아니라 호스트 제약 {name}(max_model={max_model})을 "
                "확인하지 못했습니다"
            )
            model = None
        if model is not None and model_size_rank(model) is None:
            warnings.append(
                f"transcription.model={model!r}의 크기를 알 수 없어 호스트 제약 {name}"
                f"(max_model={max_model})을 확인하지 못했습니다"
            )
        elif model is not None and not within(model):
            if _is_default_or_profile_layer(origins.get("transcription.model")):
                candidates = [item for item in fallbacks if within(item)]
                lower("model", candidates[0] if candidates else str(max_model))
            else:
                keep_with_warning("model", f"max_model={max_model}")
        if "fallback_models" in section and not fallbacks_valid:
            warnings.append(
                f"transcription.fallback_models={raw_fallbacks!r}이 문자열 목록이 아니라 호스트 제약 {name}"
                f"(max_model={max_model})을 확인하지 못했습니다"
            )
        elif "fallback_models" in section:
            allowed = [item for item in fallbacks if within(item)]
            if _is_default_or_profile_layer(origins.get("transcription.fallback_models")):
                allowed = [item for item in allowed if item != section.get("model")]
                replacement = limits.get("fallback_model")
                if not allowed and replacement and replacement != section.get("model") and within(replacement):
                    allowed = [str(replacement)]
                if allowed != fallbacks:
                    lower("fallback_models", allowed)
            elif allowed != fallbacks:
                keep_with_warning("fallback_models", f"max_model={max_model}")

    for key, limit_key in (("beam_size", "max_beam_size"), ("chunk_seconds", "max_chunk_seconds")):
        limit = limits.get(limit_key)
        if limit is None or key not in section:
            continue
        current = section[key]
        problem = check_transcription_value(key, current)
        if problem is not None:
            # Never compare or convert a malformed value (inf, nan, bool, text...).
            warnings.append(
                f"transcription.{key}={current!r}({origins.get(f'transcription.{key}')})이 {problem.message}. "
                f"호스트 제약 {name}({limit_key}={limit})을 확인하지 못했습니다"
            )
            continue
        if current <= limit:
            continue
        if _is_default_or_profile_layer(origins.get(f"transcription.{key}")):
            lower(key, limit)
        else:
            keep_with_warning(key, f"{limit_key}={limit}")
    return adjustments, warnings


def _load_host_constraints(
    directory: Path,
    host: str,
    memory_bytes: int | None,
    values: dict[str, Any],
    origins: dict[str, str],
) -> list[HostConstraint]:
    results: list[HostConstraint] = []
    for path in sorted((directory / "constraints").glob("*.toml")):
        parsed = _read_layer(path, required=True) or {}
        unknown_sections = sorted(set(parsed) - {"match", "transcription"})
        if unknown_sections:
            raise ConfigError(f"호스트 제약 {path.name}에 지원하지 않는 섹션이 있습니다: {', '.join(unknown_sections)}")
        match = parsed.get("match", {})
        limits = dict(parsed.get("transcription", {}))
        unknown_keys = sorted((set(match) - _CONSTRAINT_MATCH_KEYS) | (set(limits) - _CONSTRAINT_LIMIT_KEYS))
        if unknown_keys:
            raise ConfigError(f"호스트 제약 {path.name}에 지원하지 않는 키가 있습니다: {', '.join(unknown_keys)}")
        for limit_key, field_key in (
            ("max_model", "model"),
            ("fallback_model", "model"),
            ("max_beam_size", "beam_size"),
            ("max_chunk_seconds", "chunk_seconds"),
        ):
            if limit_key in limits:
                problem = check_transcription_value(field_key, limits[limit_key])
                if problem is not None:
                    raise ConfigError(
                        f"호스트 제약 {path.name}의 {limit_key}={limits[limit_key]!r}: {problem.message}"
                    )
        name = path.stem
        active, reason = _constraint_applies(match, host, memory_bytes)
        if not active:
            results.append(HostConstraint(name=name, active=False, reason=reason, limits=limits))
            continue
        adjustments, warnings = _apply_transcription_limits(name, limits, values, origins)
        if memory_bytes is None:
            warnings.insert(0, f"전체 메모리를 확인하지 못해 호스트 제약 {name}을 안전 쪽으로 적용했습니다")
        results.append(
            HostConstraint(
                name=name,
                active=True,
                reason=reason,
                limits=limits,
                adjustments=tuple(adjustments),
                warnings=tuple(warnings),
            )
        )
    return results


def load_config(
    *,
    project_config_path: str | Path | None = None,
    explicit_path: str | Path | None = None,
    local_config_path: str | Path | None = None,
    task_overrides: Mapping[str, Any] | None = None,
    config_dir: str | Path | None = None,
    system: str | None = None,
    profile: str | None = None,
    host_memory_bytes: int | None = None,
) -> ConfigResult:
    """Merge common → host → profile → local → project → explicit → task overrides.

    Host constraints in ``<config_dir>/constraints/*.toml`` run after the
    merge. A profile states a purpose, not what the machine can afford, so a
    constraint lowers values that came from repository defaults or a profile.
    Values above the limit that a person set explicitly (local, project,
    explicit or task layer) are kept and reported as warnings.
    ``host_memory_bytes`` supplies synthetic host facts for tests. When it is
    omitted the real total memory is detected, only if constraints exist.
    """
    directory = Path(config_dir) if config_dir is not None else repository_config_dir()
    host = host_config_name(system)
    selected_profile = profile or os.environ.get("VEA_PROFILE")
    if selected_profile and selected_profile not in SUPPORTED_PROFILES:
        raise ConfigError(f"지원하지 않는 실행 프로필입니다: {selected_profile}")
    layers: list[tuple[str, Path, bool]] = [
        ("common", directory / "common.toml", False),
        (host, directory / f"{host}.toml", False),
    ]
    if selected_profile:
        layers.append((f"profile:{selected_profile}", directory / "profiles" / f"{selected_profile}.toml", True))

    configured_local = local_config_path
    if configured_local is None:
        configured_local = os.environ.get("VEA_CONFIG_FILE") or default_local_config_path(system=system)
    layers.append(("local", Path(configured_local).expanduser(), False))
    if project_config_path is not None:
        layers.append(("project", Path(project_config_path).expanduser(), False))
    if explicit_path is not None:
        layers.append(("explicit", Path(explicit_path).expanduser(), True))

    merged: dict[str, Any] = {}
    origins: dict[str, str] = {}
    sources: list[str] = []
    seen: set[Path] = set()
    for label, raw_path, required in layers:
        path = raw_path.resolve()
        if path in seen:
            continue
        seen.add(path)
        parsed = _read_layer(path, required=required)
        if parsed is None:
            continue
        source_label = label if label in _BASE_LAYER_NAMES or label.startswith("profile:") else f"{label}:{path.name}"
        _merge(merged, parsed, origins, source_label)
        sources.append(source_label)

    if task_overrides:
        _merge(merged, task_overrides, origins, "task_overrides")
        sources.append("task_overrides")

    constraints: list[HostConstraint] = []
    memory_bytes = host_memory_bytes
    if (directory / "constraints").is_dir():
        if memory_bytes is None:
            memory_bytes = _detect_total_memory_bytes()
        constraints = _load_host_constraints(directory, host, memory_bytes, merged, origins)
    return ConfigResult(
        values=merged,
        sources=tuple(sources),
        origins=origins,
        host={"config": host, "total_memory_bytes": memory_bytes},
        host_constraints=tuple(constraints),
        warnings=tuple(message for item in constraints for message in item.warnings),
    )
