"""Per-client (channel) editing profiles with immutable versions (R4).

A client profile bundles the settings that differ between channels: the
glossary, the audio track selection rule, the Smart Silence thresholds and the
default padding around kept ranges. Profiles live outside the repository in a
store directory. Every change writes a new immutable version file
(``<store>/<profile_id>/v0001.json``) whose ``content_hash`` covers the
settings, so a run can name exactly which settings it used.

A project never reads the store after ``prepare``: the chosen version is
copied to ``02_INSTRUCTIONS/client_profile.json`` and ``request.json`` points
at it by hash. Later commands (``transcribe``, ``silence-split``, ``resume``)
read only that project snapshot. Switching channels A → B → A therefore cannot
carry B's settings into A, and the same input, transcript, version and
settings produce the same output ranges and order.
"""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

from .checkpoint import atomic_write_json, canonical_hash
from .config import default_local_config_path
from .glossary import _clean_string, _correction_rule

PROFILE_SCHEMA_VERSION = 1
PROFILE_KIND = "vea.client_profile"
PROJECT_SNAPSHOT = Path("02_INSTRUCTIONS") / "client_profile.json"
PROJECT_GLOSSARY = Path("02_INSTRUCTIONS") / "client_profile_glossary.json"

_PROFILE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_VERSION_FILE = re.compile(r"^v(\d{4,})\.json$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SETTINGS_KEYS = frozenset({"glossary", "audio_track_rule", "silence", "cut_padding", "recipe"})

DEFAULT_SETTINGS: dict[str, Any] = {
    "glossary": {"terms": [], "corrections": []},
    "audio_track_rule": None,
    "silence": {"min_silence_gap_seconds": "0.8", "subtitle_tail_seconds": "0.5"},
    "cut_padding": {"before_seconds": "0", "after_seconds": "0"},
    "recipe": None,
}


class ClientProfileError(ValueError):
    """A client profile cannot be stored, read or applied safely."""


def _seconds(value: Any, field: str, *, positive: bool = False) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ClientProfileError(f"{field}는 초 단위 숫자여야 합니다: {value!r}")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ClientProfileError(f"{field}는 초 단위 숫자여야 합니다: {value!r}") from exc
    if not number.is_finite():
        raise ClientProfileError(f"{field}는 유한한 숫자여야 합니다: {value!r}")
    if number < 0 or (positive and number == 0):
        raise ClientProfileError(f"{field}는 {'0보다 커야' if positive else '0 이상이어야'} 합니다: {value!r}")
    text = format(number.normalize(), "f")
    return "0" if text in {"-0", "0"} else text


def _stream_list(value: Any, field: str) -> list[int]:
    if not isinstance(value, list) or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in value):
        raise ClientProfileError(f"{field}는 0 이상의 정수 목록이어야 합니다.")
    if len(set(value)) != len(value):
        raise ClientProfileError(f"{field}에 중복된 스트림 인덱스가 있습니다.")
    return list(value)


def _object(value: Any, field: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ClientProfileError(f"{field}는 객체여야 합니다.")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ClientProfileError(f"{field}에 지원하지 않는 키가 있습니다: {', '.join(unknown)}")
    return value


def normalize_settings(raw: Any) -> dict[str, Any]:
    """Validate profile settings and return their canonical form.

    Missing sections take the repository defaults, so two profiles with the
    same effective settings get the same ``content_hash``.
    """
    data = _object(raw, "settings", set(_SETTINGS_KEYS))
    result: dict[str, Any] = {}

    glossary = _object(data.get("glossary", DEFAULT_SETTINGS["glossary"]), "glossary", {"terms", "corrections"})
    terms = glossary.get("terms", [])
    corrections = glossary.get("corrections", [])
    if not isinstance(terms, list) or not isinstance(corrections, list):
        raise ClientProfileError("glossary의 terms와 corrections는 배열이어야 합니다.")
    try:
        result["glossary"] = {
            "terms": [_clean_string(item, field=f"terms[{index}]") for index, item in enumerate(terms)],
            "corrections": [_correction_rule(item, index) for index, item in enumerate(corrections)],
        }
    except ValueError as exc:
        raise ClientProfileError(str(exc)) from exc

    rule = data.get("audio_track_rule")
    if rule is None:
        result["audio_track_rule"] = None
    else:
        rule = _object(rule, "audio_track_rule", {"track_signature", "transcribe_stream_indexes", "output_stream_indexes", "track_layout"})
        signature = rule.get("track_signature")
        if not isinstance(signature, str) or not _SHA256.match(signature):
            raise ClientProfileError("audio_track_rule.track_signature는 SHA-256 16진수 문자열이어야 합니다.")
        transcribe = _stream_list(rule.get("transcribe_stream_indexes", []), "audio_track_rule.transcribe_stream_indexes")
        output = _stream_list(rule.get("output_stream_indexes", []), "audio_track_rule.output_stream_indexes")
        if not transcribe and not output:
            raise ClientProfileError("audio_track_rule에 전사 또는 출력 스트림이 하나 이상 있어야 합니다.")
        layout = rule.get("track_layout", [])
        if not isinstance(layout, list) or not all(isinstance(item, dict) for item in layout):
            raise ClientProfileError("audio_track_rule.track_layout은 객체 목록이어야 합니다.")
        result["audio_track_rule"] = {
            "track_signature": signature,
            "transcribe_stream_indexes": transcribe,
            "output_stream_indexes": output,
            "track_layout": copy.deepcopy(layout),
        }

    silence = _object(
        data.get("silence", DEFAULT_SETTINGS["silence"]),
        "silence",
        {"min_silence_gap_seconds", "subtitle_tail_seconds"},
    )
    result["silence"] = {
        "min_silence_gap_seconds": _seconds(
            silence.get("min_silence_gap_seconds", DEFAULT_SETTINGS["silence"]["min_silence_gap_seconds"]),
            "silence.min_silence_gap_seconds",
            positive=True,
        ),
        "subtitle_tail_seconds": _seconds(
            silence.get("subtitle_tail_seconds", DEFAULT_SETTINGS["silence"]["subtitle_tail_seconds"]),
            "silence.subtitle_tail_seconds",
        ),
    }

    padding = _object(data.get("cut_padding", DEFAULT_SETTINGS["cut_padding"]), "cut_padding", {"before_seconds", "after_seconds"})
    result["cut_padding"] = {
        "before_seconds": _seconds(padding.get("before_seconds", "0"), "cut_padding.before_seconds"),
        "after_seconds": _seconds(padding.get("after_seconds", "0"), "cut_padding.after_seconds"),
    }

    recipe = data.get("recipe")
    if recipe is None:
        result["recipe"] = None
    else:
        recipe = _object(recipe, "recipe", {"recipe_id", "recipe_version"})
        for key in ("recipe_id", "recipe_version"):
            if not isinstance(recipe.get(key), str) or not recipe[key].strip():
                raise ClientProfileError(f"recipe.{key}는 비어 있지 않은 문자열이어야 합니다.")
        # A reference only: the Recipe planner runs elsewhere and the profile
        # records which Recipe version the channel uses.
        result["recipe"] = {"recipe_id": recipe["recipe_id"].strip(), "recipe_version": recipe["recipe_version"].strip()}
    return result


def settings_hash(settings: dict[str, Any]) -> str:
    return canonical_hash(normalize_settings(settings))


def validate_profile_id(profile_id: str) -> str:
    if not isinstance(profile_id, str) or not _PROFILE_ID.match(profile_id):
        raise ClientProfileError(
            f"프로필 ID는 소문자·숫자로 시작하고 소문자·숫자·.·_·-만 쓸 수 있습니다(최대 64자): {profile_id!r}"
        )
    return profile_id


def parse_ref(ref: str) -> tuple[str, int | None]:
    """``channel-a`` (latest) or ``channel-a@3`` (exact version)."""
    if not isinstance(ref, str) or not ref:
        raise ClientProfileError("프로필 참조가 비어 있습니다.")
    profile_id, separator, version_text = ref.partition("@")
    validate_profile_id(profile_id)
    if not separator:
        return profile_id, None
    if not version_text.isdigit() or int(version_text) < 1:
        raise ClientProfileError(f"프로필 버전은 1 이상의 정수여야 합니다: {ref!r}")
    return profile_id, int(version_text)


def default_store_dir(config: dict[str, Any] | None = None) -> Path:
    """Store order: ``[client_profiles].store_dir`` → ``VEA_CLIENT_PROFILE_DIR`` → user config folder."""
    configured = ((config or {}).get("client_profiles") or {}).get("store_dir")
    if isinstance(configured, str) and configured.strip():
        return Path(configured).expanduser()
    env = os.environ.get("VEA_CLIENT_PROFILE_DIR")
    if env:
        return Path(env).expanduser()
    return default_local_config_path().parent / "client_profiles"


def _versions(store: Path, profile_id: str) -> list[int]:
    folder = store / profile_id
    if not folder.is_dir():
        return []
    found = []
    for item in folder.iterdir():
        match = _VERSION_FILE.match(item.name)
        if match:
            found.append(int(match.group(1)))
    return sorted(found)


def _version_path(store: Path, profile_id: str, version: int) -> Path:
    return store / profile_id / f"v{version:04d}.json"


def verify_record(record: Any, *, expected_id: str | None = None, expected_version: int | None = None) -> dict[str, Any]:
    """Check a stored or snapshotted profile record and its content hash."""
    if not isinstance(record, dict) or record.get("kind") != PROFILE_KIND:
        raise ClientProfileError("클라이언트 프로필 기록이 아닙니다.")
    if record.get("schema_version") != PROFILE_SCHEMA_VERSION:
        raise ClientProfileError(f"지원하지 않는 클라이언트 프로필 schema_version입니다: {record.get('schema_version')!r}")
    profile_id = validate_profile_id(record.get("profile_id"))
    version = record.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ClientProfileError("클라이언트 프로필 version은 1 이상의 정수여야 합니다.")
    if expected_id is not None and profile_id != expected_id:
        raise ClientProfileError(f"프로필 ID가 파일 위치와 다릅니다: {profile_id} ≠ {expected_id}")
    if expected_version is not None and version != expected_version:
        raise ClientProfileError(f"프로필 버전이 파일 이름과 다릅니다: {version} ≠ {expected_version}")
    normalized = normalize_settings(record.get("settings"))
    if normalized != record.get("settings") or canonical_hash(normalized) != record.get("content_hash"):
        raise ClientProfileError(
            f"클라이언트 프로필 {profile_id}@{version}의 내용 해시가 맞지 않습니다. 파일이 수정되었거나 손상되었습니다."
        )
    return record


def load_profile(store: str | Path, ref: str) -> dict[str, Any]:
    store_path = Path(store).expanduser()
    profile_id, version = parse_ref(ref)
    versions = _versions(store_path, profile_id)
    if not versions:
        raise ClientProfileError(f"클라이언트 프로필을 찾을 수 없습니다: {profile_id} (저장소: {store_path})")
    chosen = versions[-1] if version is None else version
    if chosen not in versions:
        raise ClientProfileError(f"클라이언트 프로필 {profile_id}에 버전 {chosen}이 없습니다. 있는 버전: {versions}")
    path = _version_path(store_path, profile_id, chosen)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ClientProfileError(f"클라이언트 프로필을 읽지 못했습니다: {path}: {exc}") from exc
    return verify_record(record, expected_id=profile_id, expected_version=chosen)


def _write_new_version(store: Path, record: dict[str, Any]) -> Path:
    path = _version_path(store, record["profile_id"], record["version"])
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        # Exclusive create: an existing version is never overwritten.
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise ClientProfileError(f"이미 있는 프로필 버전은 덮어쓰지 않습니다: {path}") from exc
    return path


def _record(
    profile_id: str,
    version: int,
    settings: dict[str, Any],
    *,
    display_name: str,
    note: str,
    parent: dict[str, Any] | None,
    cloned_from: dict[str, Any] | None,
    created_at: str | None,
) -> dict[str, Any]:
    normalized = normalize_settings(settings)
    return {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "kind": PROFILE_KIND,
        "profile_id": profile_id,
        "version": version,
        "display_name": display_name,
        "note": note,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parent": parent,
        "cloned_from": cloned_from,
        "settings": normalized,
        "content_hash": canonical_hash(normalized),
    }


def identity(record: dict[str, Any]) -> dict[str, Any]:
    return {"profile_id": record["profile_id"], "version": record["version"], "content_hash": record["content_hash"]}


def create_profile(
    store: str | Path,
    profile_id: str,
    settings: dict[str, Any] | None = None,
    *,
    display_name: str = "",
    note: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    store_path = Path(store).expanduser()
    validate_profile_id(profile_id)
    if _versions(store_path, profile_id):
        raise ClientProfileError(f"이미 있는 프로필입니다: {profile_id}. 바꾸려면 update로 새 버전을 만드세요.")
    record = _record(
        profile_id,
        1,
        settings or {},
        display_name=display_name or profile_id,
        note=note,
        parent=None,
        cloned_from=None,
        created_at=created_at,
    )
    _write_new_version(store_path, record)
    return record


def update_profile(
    store: str | Path,
    profile_id: str,
    changes: dict[str, Any],
    *,
    note: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    """Write a new version from the latest one with ``changes`` applied per section."""
    store_path = Path(store).expanduser()
    latest = load_profile(store_path, profile_id)
    settings = copy.deepcopy(latest["settings"])
    unknown = sorted(set(changes) - _SETTINGS_KEYS)
    if unknown:
        raise ClientProfileError(f"지원하지 않는 설정 섹션입니다: {', '.join(unknown)}")
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(settings.get(key), dict) and key in {"silence", "cut_padding"}:
            settings[key] = {**settings[key], **value}
        else:
            settings[key] = copy.deepcopy(value)
    normalized = normalize_settings(settings)
    if canonical_hash(normalized) == latest["content_hash"]:
        raise ClientProfileError(f"{profile_id}@{latest['version']}와 설정이 같아 새 버전을 만들지 않았습니다.")
    record = _record(
        profile_id,
        latest["version"] + 1,
        normalized,
        display_name=latest.get("display_name") or profile_id,
        note=note,
        parent=identity(latest),
        cloned_from=None,
        created_at=created_at,
    )
    _write_new_version(store_path, record)
    return record


def clone_profile(
    store: str | Path,
    source_ref: str,
    new_profile_id: str,
    *,
    display_name: str = "",
    note: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    store_path = Path(store).expanduser()
    source = load_profile(store_path, source_ref)
    validate_profile_id(new_profile_id)
    if _versions(store_path, new_profile_id):
        raise ClientProfileError(f"이미 있는 프로필입니다: {new_profile_id}")
    record = _record(
        new_profile_id,
        1,
        copy.deepcopy(source["settings"]),
        display_name=display_name or new_profile_id,
        note=note,
        parent=None,
        cloned_from=identity(source),
        created_at=created_at,
    )
    _write_new_version(store_path, record)
    return record


def list_profiles(store: str | Path) -> list[dict[str, Any]]:
    store_path = Path(store).expanduser()
    if not store_path.is_dir():
        return []
    rows = []
    for folder in sorted(item for item in store_path.iterdir() if item.is_dir()):
        if not _PROFILE_ID.match(folder.name):
            continue
        versions = _versions(store_path, folder.name)
        if versions:
            rows.append({"profile_id": folder.name, "latest_version": versions[-1], "versions": versions})
    return rows


def history(store: str | Path, profile_id: str) -> list[dict[str, Any]]:
    store_path = Path(store).expanduser()
    return [load_profile(store_path, f"{profile_id}@{version}") for version in _versions(store_path, validate_profile_id(profile_id))]


def _flatten(value: Any, prefix: str, out: dict[str, Any]) -> None:
    if isinstance(value, dict) and value:
        for key in sorted(value):
            _flatten(value[key], f"{prefix}.{key}" if prefix else str(key), out)
    else:
        out[prefix] = value


def diff_settings(left: dict[str, Any], right: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-key differences between two settings objects, sorted by key."""
    a: dict[str, Any] = {}
    b: dict[str, Any] = {}
    _flatten(normalize_settings(left), "", a)
    _flatten(normalize_settings(right), "", b)
    return [
        {"key": key, "left": a.get(key), "right": b.get(key)}
        for key in sorted(set(a) | set(b))
        if a.get(key) != b.get(key)
    ]


def track_rule_from_project(project_dir: str | Path) -> dict[str, Any]:
    """Capture the reviewed audio selection of a project as a track rule."""
    root = Path(project_dir).expanduser().resolve()
    selection_path = root / "03_ANALYSIS" / "voice_selection.json"
    tracks_path = root / "03_ANALYSIS" / "tracks.json"
    if not selection_path.is_file() or not tracks_path.is_file():
        raise ClientProfileError(
            "프로젝트에 확인을 마친 오디오 선택(03_ANALYSIS/voice_selection.json)과 tracks.json이 없습니다. "
            "먼저 vea select-audio로 트랙을 선택하세요."
        )
    selection = json.loads(selection_path.read_text(encoding="utf-8"))
    tracks = json.loads(tracks_path.read_text(encoding="utf-8"))
    signature = canonical_hash(tracks.get("audio_streams", []))
    if selection.get("track_signature") != signature:
        raise ClientProfileError("저장된 오디오 선택이 현재 트랙 구성과 다릅니다. 트랙을 다시 선택한 뒤 저장하세요.")
    transcribe = selection.get("transcribe_global_stream_indexes")
    output = selection.get("output_global_stream_indexes")
    if transcribe is None and output is None:
        transcribe = output = selection.get("selected_global_stream_indexes", [])
    layout = [
        {
            key: stream.get(key)
            for key in ("global_index", "audio_ordinal", "codec", "channels", "sample_rate", "title", "language")
            if key in stream
        }
        for stream in tracks.get("audio_streams", [])
    ]
    return {
        "track_signature": signature,
        "transcribe_stream_indexes": [int(value) for value in transcribe or []],
        "output_stream_indexes": [int(value) for value in output or []],
        "track_layout": layout,
    }


def glossary_from_file(path: str | Path) -> dict[str, Any]:
    from .glossary import load_glossary

    data = load_glossary(path)
    return {"terms": list(data["terms"]), "corrections": [dict(item) for item in data["corrections"]]}


# --- Project snapshot -------------------------------------------------------


def write_project_snapshot(root: Path, record: dict[str, Any]) -> dict[str, Any]:
    """Copy one verified profile version into the project and return its identity."""
    verify_record(record)
    atomic_write_json(root / PROJECT_SNAPSHOT, record)
    glossary = record["settings"]["glossary"]
    if glossary["terms"] or glossary["corrections"]:
        atomic_write_json(root / PROJECT_GLOSSARY, glossary)
    return identity(record)


def active_project_profile(root: str | Path) -> dict[str, Any] | None:
    """Return the profile snapshot that ``request.json`` names, else ``None``.

    The snapshot counts only when ``request.json`` points at it by hash. A
    later ``prepare`` without a profile clears the pointer, so a stale
    snapshot from an earlier channel is never applied.
    """
    project = Path(root)
    request_path = project / "02_INSTRUCTIONS" / "request.json"
    if not request_path.is_file():
        return None
    pointer = json.loads(request_path.read_text(encoding="utf-8")).get("client_profile")
    if not pointer:
        return None
    snapshot_path = project / PROJECT_SNAPSHOT
    if not snapshot_path.is_file():
        raise ClientProfileError(
            f"request.json이 클라이언트 프로필 {pointer.get('profile_id')}@{pointer.get('version')}을 가리키지만 "
            f"프로젝트 스냅샷({PROJECT_SNAPSHOT.as_posix()})이 없습니다. --client-profile로 prepare를 다시 실행하세요."
        )
    record = verify_record(json.loads(snapshot_path.read_text(encoding="utf-8")))
    if identity(record) != {key: pointer.get(key) for key in ("profile_id", "version", "content_hash")}:
        raise ClientProfileError(
            "프로젝트의 클라이언트 프로필 스냅샷이 request.json 기록과 다릅니다. --client-profile로 prepare를 다시 실행하세요."
        )
    return record


def project_glossary_path(root: str | Path, record: dict[str, Any]) -> Path | None:
    glossary = record["settings"]["glossary"]
    if not (glossary["terms"] or glossary["corrections"]):
        return None
    path = Path(root) / PROJECT_GLOSSARY
    if not path.is_file() or json.loads(path.read_text(encoding="utf-8")) != glossary:
        # Rebuild from the verified snapshot rather than trusting a stale copy.
        atomic_write_json(path, glossary)
    return path


def padding_seconds(record: dict[str, Any] | None) -> tuple[Fraction, Fraction] | None:
    if record is None:
        return None
    padding = record["settings"]["cut_padding"]
    return Fraction(padding["before_seconds"]), Fraction(padding["after_seconds"])
