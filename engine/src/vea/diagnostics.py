"""Consent-based diagnostics export (R7, AMO-11).

``vea diagnostics export`` first shows what would be included and excluded,
and writes a local ZIP only after the user agrees (``--yes`` or an
interactive "y"). It never uploads anything: the user reviews the file and
sends it themselves.

Excluded by default:
- source media and editor project files: never included, no option;
- client request text (``02_INSTRUCTIONS`` in any letter case, parsed
  ``instructions.json``): never included;
- transcripts and subtitles: only with ``--include-transcripts``, and only
  ``.srt``/``.vtt``/``.json`` directly inside ``07_TRANSCRIPTS``;
- free-form error text: never included; the project summary keeps fixed
  stage names, statuses, timestamps and exception class names only;
- identifying paths, user name, host name: replaced with placeholders unless
  ``--include-paths``; e-mail addresses are always replaced.
"""

from __future__ import annotations

import builtins
import getpass
import hashlib
import io
import json
import os
import platform
import re
import socket
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import __version__
from .checkpoint import STAGE_STATUSES

SCHEMA = "vea-diagnostics-bundle-v1"
MANIFEST_NAME = "diagnostics.json"
MEDIA_SUFFIXES = {
    ".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".ts", ".wmv", ".flv",
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff",
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".psd", ".ai", ".heic",
    ".prproj", ".aep", ".mogrt",
}
TRANSCRIPT_SUFFIXES = {".srt", ".vtt", ".ass", ".ssa"}
TRANSCRIPT_DIRS = {"07_TRANSCRIPTS", "06_TRANSCRIPTS", "transcripts"}
CLIENT_REQUEST_DIRS = {"02_INSTRUCTIONS"}
_CLIENT_REQUEST_DIRS_FOLDED = {item.casefold() for item in CLIENT_REQUEST_DIRS}
_TRANSCRIPT_DIRS_FOLDED = {item.casefold() for item in TRANSCRIPT_DIRS}
# Parsed requests (03_ANALYSIS/instructions.json) and request copies hold client text too.
_CLIENT_REQUEST_NAMES = ("client_request", "instructions", "request.")
EXPORTABLE_TRANSCRIPT_DIR = "07_TRANSCRIPTS"
EXPORTABLE_TRANSCRIPT_SUFFIXES = {".srt", ".vtt", ".json"}
_ERROR_TYPE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]{0,63})(?::|$)")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
MAX_TRANSCRIPT_BYTES = 5 * 1024 * 1024
_ZIP_DATE = (2020, 1, 1, 0, 0, 0)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_WINDOWS_PATH = re.compile(r"(?i)\b[A-Z]:[\\/][^\s\"'<>|]*")
_UNC_PATH = re.compile(r"\\\\[^\s\"'<>|]+")
_POSIX_PATH = re.compile(r"(?<![\w:/<>.])/[^\s\"'<>/]+(?:/[^\s\"'<>/]*)*")
_FILE_URL = re.compile(r"file://[^\s\"'<>]+")


class DiagnosticsError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass
class BundlePlan:
    entries: dict[str, bytes] = field(default_factory=dict)
    categories: dict[str, str] = field(default_factory=dict)
    excluded: list[dict[str, Any]] = field(default_factory=list)
    options: dict[str, bool] = field(default_factory=dict)

    def preview(self) -> dict[str, Any]:
        return {
            "included": [
                {"name": name, "category": self.categories[name], "bytes": len(data)}
                for name, data in self.entries.items()
            ],
            "excluded": self.excluded,
            "options": self.options,
        }


# ---------------------------------------------------------------------------
# redaction


class Redactor:
    """Replace identifying strings; known values first, then any absolute path."""

    def __init__(self, *, include_paths: bool, extra_sensitive: Iterable[tuple[str, str]] = ()) -> None:
        self.include_paths = include_paths
        known: list[tuple[str, str]] = list(extra_sensitive)
        home = str(Path.home())
        if home and home not in {"/", "\\"}:
            known.append((home, "<HOME>"))
        for value, label in ((_safe_user(), "<USER>"), (_safe_host(), "<HOST>")):
            if value and len(value) >= 3:
                known.append((value, label))
        # Longest first so a project path inside the home folder keeps its own label.
        self.known = sorted({(value, label) for value, label in known if value}, key=lambda item: -len(item[0]))

    def text(self, value: str) -> str:
        result = _EMAIL.sub("<EMAIL>", value)
        if self.include_paths:
            return result
        for raw, label in self.known:
            result = result.replace(raw, label)
            if os.sep == "\\" or "\\" in raw:
                result = result.replace(raw.replace("\\", "/"), label)
        result = _FILE_URL.sub("<PATH>", result)
        result = _UNC_PATH.sub("<PATH>", result)
        result = _WINDOWS_PATH.sub("<PATH>", result)
        result = _POSIX_PATH.sub("<PATH>", result)
        return result

    def value(self, item: Any) -> Any:
        if isinstance(item, str):
            return self.text(item)
        if isinstance(item, Mapping):
            return {self.text(str(key)): self.value(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [self.value(child) for child in item]
        return item


def _safe_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


def _safe_host() -> str:
    try:
        return socket.gethostname().split(".")[0]  # name lookup only; no connection
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# project scan


def classify(relative: Path) -> str:
    """Category of a project file; the most private category wins.

    Folder names are compared case-insensitively so ``02_instructions`` on a
    case-insensitive volume is still a client request, and client requests
    are decided before any transcript rule.
    """
    suffix = relative.suffix.casefold()
    folders = [part.casefold() for part in relative.parts[:-1]]
    name = relative.name.casefold()
    if suffix in MEDIA_SUFFIXES:
        return "source_media"
    if any(folder in _CLIENT_REQUEST_DIRS_FOLDED for folder in folders) or name.startswith(_CLIENT_REQUEST_NAMES):
        return "client_request"
    if suffix in TRANSCRIPT_SUFFIXES or any(folder in _TRANSCRIPT_DIRS_FOLDED for folder in folders):
        return "transcript"
    if "transcript" in name or "whisper" in name or name.startswith("subtitle"):
        return "transcript"
    return "project_file"


def exportable_transcript(relative: Path) -> bool:
    """Only transcript formats directly inside the transcript folder can be shared."""
    return (
        classify(relative) == "transcript"
        and len(relative.parts) == 2
        and relative.parts[0].casefold() == EXPORTABLE_TRANSCRIPT_DIR.casefold()
        and relative.suffix.casefold() in EXPORTABLE_TRANSCRIPT_SUFFIXES
    )


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


# Allowlists: only values VEA itself writes are shared; anything else (a
# hand-edited or corrupted file, a name built from user text) is dropped or
# reported as "other", never copied.
KNOWN_STAGES = frozenset({
    "media_probe", "media_preflight", "audio_previews", "instruction_parse", "timeline",
    "xml_export", "audio_roughcut", "handoff", "relink", "silence_split_analysis",
    "vfr_conversion", "silence_split_review", "prepare_disk_preflight", "audio_disk_preflight", "handoff_disk_preflight",
})
# Stage names with a variable part: the variable part may come from user text,
# so it is replaced by a fixed label.
_STAGE_PATTERNS = (
    (re.compile(r"^transcribe_chunk_(\d{4})$"), "transcribe_chunk_{0}"),
    (re.compile(r"^transcribe_.+_chunk_(\d{4})$"), "transcribe_named_chunk_{0}"),
    (re.compile(r"^glossary_revert_[0-9a-f]{12}$"), "glossary_revert"),
)
KNOWN_ISSUE_CODES = frozenset({
    "instruction_ambiguity", "instruction_conflict", "invalid_instruction_json", "invalid_manifest",
    "invalid_manifest_asset", "invalid_manifest_assets", "invalid_project_json", "invalid_xml",
    "invalid_xml_root", "manifest_asset_hash_mismatch", "manifest_asset_hash_missing",
    "manifest_asset_missing", "manifest_asset_size_mismatch", "manifest_asset_unreadable",
    "manifest_missing", "manifest_path_escape", "missing_required_file", "no_resolved_ranges",
    "no_video_clips", "possible_vfr", "relink_content_not_verified", "voice_duration_mismatch",
    "voice_probe_failed", "voice_roughcut_not_generated", "voice_track_unselected", "xml_not_generated",
    # media preflight diagnostics copied into validation reports
    "audio_metadata_incomplete", "audio_preview_failed", "audio_track_empty", "audio_tracks_missing",
    "ffmpeg_missing", "frame_rate_missing", "video_decode_failed", "video_stream_missing",
})
ISSUE_SEVERITIES = frozenset({"error", "warning", "needs_review", "info"})
PROGRESS_STATUSES = frozenset({
    "initialized", "in_progress", "preparing", "prepared", "prepared_needs_review",
    "transcription_complete_review_pending", "premiere_review_pending",
})
KNOWN_ERROR_TYPES = frozenset(
    {name for name, value in vars(builtins).items() if isinstance(value, type) and issubclass(value, BaseException)}
    | {
        "AmbiguousWorkspaceError", "BackendUnavailableError", "ClientProfileError", "ConfigError",
        "DiagnosticsError", "HandoffError", "HardLinkUnsupportedError", "LicenseError", "MediaToolError",
        "RelinkError", "SampleError", "TimelineError", "TimelineExportError", "WorkspaceError",
        "WorkspaceNotFoundError", "CalledProcessError", "TimeoutExpired", "JSONDecodeError",
    }
)


def _allowed(value: Any, allowed: frozenset[str]) -> str | None:
    """Type-checked allowlist lookup: absent → None, anything unknown → "other"."""
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else "other"


def _stage_name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if value in KNOWN_STAGES:
        return value
    for pattern, label in _STAGE_PATTERNS:
        match = pattern.match(value)
        if match:
            return label.format(*match.groups())
    return None


def _timestamp(value: Any) -> str | None:
    return value if isinstance(value, str) and _TIMESTAMP.match(value) else None


def _error_type(value: Any) -> str | None:
    """Keep only a known exception class name from ``"TypeName: message"``."""
    if not value:
        return None
    match = _ERROR_TYPE.match(value) if isinstance(value, str) else None
    if match and match.group(1) in KNOWN_ERROR_TYPES:
        return match.group(1)
    return "other"


def _project_summary(project: Path, categories: Mapping[str, int]) -> dict[str, Any]:
    """Shareable project state: allowlisted stages, statuses and codes only.

    Checkpoint errors are stored as free exception text (paths, file names,
    quoted transcript or request text), so none of that text is copied: only
    a known exception class name survives. Malformed values (wrong types,
    unknown names) are dropped or reported as "other" so a damaged project
    still produces a bundle.
    """
    summary: dict[str, Any] = {"file_counts": dict(sorted(categories.items()))}
    checkpoint = _read_json(project / "checkpoint.json")
    if isinstance(checkpoint, Mapping):
        raw_stages = checkpoint.get("stages") if isinstance(checkpoint.get("stages"), Mapping) else {}
        stages: list[dict[str, Any]] = []
        unlisted = 0
        for key, stage in raw_stages.items():
            name = _stage_name(key)
            if name is None or not isinstance(stage, Mapping):
                unlisted += 1
                continue
            stages.append(
                {
                    "stage": name,
                    "status": _allowed(stage.get("status"), STAGE_STATUSES),
                    "started_at": _timestamp(stage.get("started_at")),
                    "finished_at": _timestamp(stage.get("finished_at")),
                    "error_type": _error_type(stage.get("error")),
                }
            )
        errors = checkpoint.get("errors") if isinstance(checkpoint.get("errors"), list) else []
        summary["checkpoint"] = {
            "version": checkpoint.get("version") if type(checkpoint.get("version")) is int else None,
            "current_stage": _stage_name(checkpoint.get("current_stage")),
            "stages": stages,
            "unlisted_stages": unlisted,
            "errors": [
                {
                    "stage": _stage_name(item.get("stage")),
                    "at": _timestamp(item.get("at")),
                    "error_type": _error_type(item.get("error")),
                }
                for item in errors[-20:]
                if isinstance(item, Mapping)
            ],
        }
    validation = _read_json(project / "10_REPORTS" / "validation.json")
    if isinstance(validation, Mapping):
        issues = validation.get("issues") if isinstance(validation.get("issues"), list) else []
        # Issue messages can quote transcript text; keep only severity and code.
        summary["validation_issues"] = [
            {
                "severity": _allowed(issue.get("severity"), ISSUE_SEVERITIES),
                "code": _allowed(issue.get("code"), KNOWN_ISSUE_CODES),
            }
            for issue in issues
            if isinstance(issue, Mapping)
        ]
    project_info = _read_json(project / "project.json")
    if isinstance(project_info, Mapping):
        integer = lambda value: value if type(value) is int else None  # noqa: E731
        summary["project"] = {
            "schema_version": integer(project_info.get("schema_version")),
            "project_structure_version": integer(project_info.get("project_structure_version")),
            "progress_status": _allowed(project_info.get("progress_status"), PROGRESS_STATUSES),
        }
    return summary


def _scan_project(project: Path) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    for root, directories, names in os.walk(project, followlinks=False):
        directories[:] = sorted(name for name in directories if not name.startswith("."))
        for name in sorted(names):
            path = Path(root) / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(project)
            files.append((relative, classify(relative)))
    return files


# ---------------------------------------------------------------------------
# bundle


def _environment_summary() -> dict[str, Any]:
    return {
        "vea_version": __version__,
        "python": platform.python_version(),
        "os": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "cpu_logical_processors": os.cpu_count(),
    }


def plan_bundle(
    *,
    setup_report: Mapping[str, Any],
    license_status: Mapping[str, Any],
    project_dir: str | Path | None = None,
    include_transcripts: bool = False,
    include_paths: bool = False,
    extra_sensitive: Iterable[str] = (),
) -> BundlePlan:
    project = Path(project_dir).expanduser().resolve() if project_dir else None
    sensitive = [(value, "<SENSITIVE>") for value in extra_sensitive if value]
    if project is not None:
        sensitive.append((str(project), "<PROJECT>"))
        info = _read_json(project / "project.json")
        if isinstance(info, Mapping) and isinstance(info.get("source_file"), str):
            sensitive.append((info["source_file"], "<SOURCE>"))
    redactor = Redactor(include_paths=include_paths, extra_sensitive=sensitive)
    plan = BundlePlan(options={"include_transcripts": include_transcripts, "include_paths": include_paths})

    def add(name: str, category: str, value: Any) -> None:
        plan.entries[name] = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
        plan.categories[name] = category

    add("environment.json", "environment", redactor.value(_environment_summary()))
    add("setup_check.json", "setup_check", redactor.value(dict(setup_report)))
    license_view = dict(license_status)
    if license_view.get("license_id"):
        license_view["license_id"] = "sha256:" + hashlib.sha256(str(license_view["license_id"]).encode("utf-8")).hexdigest()[:16]
    add("license_status.json", "license_status", redactor.value(license_view))

    excluded: dict[str, dict[str, Any]] = {
        "source_media": {"category": "source_media", "files": 0, "reason": "never_included"},
        "client_request": {"category": "client_request", "files": 0, "reason": "never_included"},
        "transcript": {
            "category": "transcript",
            "files": 0,
            "reason": "included_by_consent" if include_transcripts else "excluded_by_default",
        },
        "identifying_paths": {
            "category": "identifying_paths",
            "files": 0,
            "reason": "included_by_consent" if include_paths else "redacted_by_default",
        },
    }
    if project is not None:
        if not project.is_dir():
            raise DiagnosticsError("UNEXPECTED_ERROR", "프로젝트 폴더를 찾을 수 없습니다.")
        files = _scan_project(project)
        counts: dict[str, int] = {}
        for relative, category in files:
            counts[category] = counts.get(category, 0) + 1
        add("project/summary.json", "project_summary", _project_summary(project, counts))
        for relative, category in files:
            if category in {"source_media", "client_request"}:
                excluded[category]["files"] += 1
            elif category == "transcript":
                path = project / relative
                if (
                    not include_transcripts
                    or not exportable_transcript(relative)
                    or path.stat().st_size > MAX_TRANSCRIPT_BYTES
                ):
                    excluded["transcript"]["files"] += 1
                    continue
                if include_paths:
                    name = relative.as_posix()
                else:
                    digest = hashlib.sha256(relative.as_posix().encode("utf-8")).hexdigest()[:12]
                    name = f"{digest}{relative.suffix.casefold()}"
                text = path.read_bytes().decode("utf-8", errors="replace")
                plan.entries[f"project/transcripts/{name}"] = redactor.text(text).encode("utf-8")
                plan.categories[f"project/transcripts/{name}"] = "transcript"
    plan.excluded = list(excluded.values())
    return plan


def _build_zip(plan: BundlePlan, *, consent: Mapping[str, Any], created_at: datetime) -> bytes:
    contents = [
        {
            "name": name,
            "category": plan.categories[name],
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for name, data in plan.entries.items()
    ]
    manifest = {
        "schema": SCHEMA,
        "created_at": created_at.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "vea_version": __version__,
        "consent": dict(consent),
        "privacy": {
            "source_media": "never_included",
            "client_request": "never_included",
            "transcripts": "included_by_consent" if plan.options.get("include_transcripts") else "excluded_by_default",
            "identifying_paths": "included_by_consent" if plan.options.get("include_paths") else "redacted_by_default",
            "network": "not_used",
        },
        "contents": contents,
        "excluded": plan.excluded,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in [(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")] + list(plan.entries.items()):
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def _write_exclusive(target: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o600)
    except FileExistsError:
        raise DiagnosticsError("DIAGNOSTICS_OUTPUT_EXISTS", "같은 이름의 파일이 이미 있습니다.") from None
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        # Only the file this call created is removed; nothing else had that name.
        try:
            os.unlink(target)
        except OSError:
            pass
        raise


def write_bundle(
    plan: BundlePlan,
    output: str | Path,
    *,
    consent_method: str | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write the ZIP only with consent, and never over an existing file."""
    if consent_method not in {"flag", "prompt"}:
        raise DiagnosticsError("DIAGNOSTICS_CONSENT_REQUIRED", "사용자 동의 없이 진단 파일을 만들지 않습니다.")
    target = Path(output).expanduser()
    if target.exists() or target.is_symlink():
        raise DiagnosticsError("DIAGNOSTICS_OUTPUT_EXISTS", "같은 이름의 파일이 이미 있습니다.")
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    consent = {
        "granted": True,
        "method": consent_method,
        "granted_at": moment.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "options": dict(plan.options),
    }
    payload = _build_zip(plan, consent=consent, created_at=moment)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, target)  # fails instead of replacing an existing file
        except FileExistsError:
            raise DiagnosticsError("DIAGNOSTICS_OUTPUT_EXISTS", "같은 이름의 파일이 이미 있습니다.") from None
        except OSError:
            # No hard links (FAT/exFAT): reserve the name with an exclusive
            # create, which the OS refuses atomically if anything appeared there.
            _write_exclusive(target, payload)
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass
    return {
        "output": str(target),
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "consent": consent,
    }


def is_interactive() -> bool:
    return bool(getattr(sys.stdin, "isatty", lambda: False)())
