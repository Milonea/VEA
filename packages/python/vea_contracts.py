"""Validation helpers for the language-neutral VEA contract bundle."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schemas" / "contracts-v1.schema.json"


class ContractValidationError(ValueError):
    """A contract failed schema or cross-field validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _relative_path_error(value: Any, field: str) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return f"{field} must be a non-empty relative path"
    normalized = value.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return f"{field} must not be absolute"
    if any(part == ".." for part in normalized.split("/")):
        return f"{field} must not escape its declared root"
    return None


def _unique(items: Any, key: str, field: str, errors: list[str]) -> None:
    if not isinstance(items, list):
        return
    values = [item.get(key) for item in items if isinstance(item, dict)]
    if len(values) != len(set(values)):
        errors.append(f"{field} contains duplicate {key} values")


def _semantic_errors(kind: str, value: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(value, dict):
        return errors

    if kind == "MediaAsset":
        error = _relative_path_error(value.get("relative_path"), "relative_path")
        if error:
            errors.append(error)
    elif kind == "AssetIndex":
        assets = value.get("assets", [])
        _unique(assets, "asset_id", "assets", errors)
        for index, asset in enumerate(assets if isinstance(assets, list) else []):
            if isinstance(asset, dict):
                error = _relative_path_error(asset.get("relative_path"), f"assets[{index}].relative_path")
                if error:
                    errors.append(error)
    elif kind == "ProjectManifest":
        error = _relative_path_error(value.get("asset_index"), "asset_index")
        if error:
            errors.append(error)
    elif kind == "TimelineIR":
        tracks = value.get("tracks", [])
        clips = value.get("clips", [])
        _unique(tracks, "track_id", "tracks", errors)
        _unique(clips, "clip_id", "clips", errors)
        track_ids = {item.get("track_id") for item in tracks if isinstance(item, dict)}
        for index, clip in enumerate(clips if isinstance(clips, list) else []):
            if not isinstance(clip, dict):
                continue
            if clip.get("track_id") not in track_ids:
                errors.append(f"clips[{index}].track_id is not declared in tracks")
            if clip.get("end_frame", 0) <= clip.get("start_frame", 0):
                errors.append(f"clips[{index}] must end after it starts")
            if clip.get("source_out_frame", 0) <= clip.get("source_in_frame", 0):
                errors.append(f"clips[{index}] source range must have positive duration")
    elif kind == "EditPlan":
        _unique(value.get("operations", []), "operation_id", "operations", errors)
    elif kind == "EditingRecipe":
        _unique(value.get("steps", []), "step_id", "steps", errors)
        for index, step in enumerate(value.get("steps", [])):
            if isinstance(step, dict) and step.get("duration_frames", 0) < 1:
                errors.append(f"steps[{index}].duration_frames must be positive")
    elif kind in {"Transcript", "Subtitle"}:
        field = "segments" if kind == "Transcript" else "cues"
        id_field = "segment_id" if kind == "Transcript" else "cue_id"
        entries = value.get(field, [])
        _unique(entries, id_field, field, errors)
        for index, entry in enumerate(entries if isinstance(entries, list) else []):
            if isinstance(entry, dict) and entry.get("end_frame", 0) <= entry.get("start_frame", 0):
                errors.append(f"{field}[{index}] must end after it starts")
    elif kind == "Checkpoint":
        completed = set(value.get("completed_step_ids", []))
        pending = set(value.get("pending_step_ids", []))
        if completed & pending:
            errors.append("completed and pending checkpoint steps must be disjoint")
    elif kind == "ExtensionManifest":
        for index, path in enumerate(value.get("asset_roots", [])):
            error = _relative_path_error(path, f"asset_roots[{index}]")
            if error:
                errors.append(error)
        for index, path in enumerate(value.get("schemas", [])):
            error = _relative_path_error(path, f"schemas[{index}]")
            if error:
                errors.append(error)
        _unique(value.get("capabilities", []), "capability_id", "capabilities", errors)
        _unique(value.get("actions", []), "action_id", "actions", errors)
    elif kind == "ApprovalRecord":
        if "approved_at" in value and not is_date_time(value["approved_at"]):
            errors.append("approved_at must be an RFC 3339 date-time")
        binding = value.get("binding")
        if isinstance(binding, dict) and value.get("binding_digest") != approval_binding_digest(binding):
            errors.append("binding_digest does not match the canonical binding")
    elif kind == "AgentResult":
        for index, path in enumerate(value.get("artifact_refs", [])):
            error = _relative_path_error(path, f"artifact_refs[{index}]")
            if error:
                errors.append(error)

    return errors


def validate_contract(kind: str, value: Any) -> None:
    """Raise ContractValidationError when schema or safety invariants fail."""
    schema = load_schema()
    if kind not in schema.get("$defs", {}):
        raise ContractValidationError([f"unknown contract type: {kind}"])
    Draft202012Validator.check_schema(schema)
    selected_schema = dict(schema)
    selected_schema["$ref"] = f"#/$defs/{kind}"
    validator = Draft202012Validator(selected_schema, format_checker=FormatChecker())
    schema_errors = [error.message for error in validator.iter_errors(value)]
    semantic_errors = _semantic_errors(kind, value) if not schema_errors else []
    errors = sorted(schema_errors + semantic_errors)
    if errors:
        raise ContractValidationError(errors)



APPROVAL_BINDING_FIELDS = ("plan_id", "project_id", "sequence_id", "input_fingerprint", "operation_fingerprint")


def canonical_json(value: Any) -> str:
    """Sorted keys, no whitespace, UTF-8 text; matches approval-binding.js canonicalJson."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_fingerprint(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def approval_binding_digest(binding: dict[str, Any]) -> str:
    """Digest of the four approval conditions; extra keys are part of the digest and fail validation."""
    return sha256_fingerprint(binding)


_DATE_TIME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|([+-])(\d{2}):(\d{2}))$")


def is_date_time(value: Any) -> bool:
    """RFC 3339 date-time from 0001-01-01 to 9999-12-31 with a real calendar date.

    Matches approval-binding.js isDateTime; shared vectors live in
    contracts/examples/approved-at-date-time-vectors.json.
    """
    if not isinstance(value, str):
        return False
    match = _DATE_TIME.match(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(part) for part in match.groups()[:6])
    if not 1 <= year <= 9999:
        return False
    try:
        offset = timedelta(0)
        if match.group(9):
            offset_hours, offset_minutes = int(match.group(10)), int(match.group(11))
            if offset_hours > 23 or offset_minutes > 59:
                return False
            offset = timedelta(hours=offset_hours, minutes=offset_minutes)
        datetime(year, month, day, hour, minute, second, tzinfo=timezone(offset))
    except ValueError:
        return False
    return True


def create_approval_record(binding: dict[str, Any], approval_id: str, approved_at: str | None = None) -> dict[str, Any]:
    """Build a record for a verifier-side store; the caller registers approval_id -> binding_digest."""
    validate_contract("ApprovalBinding", binding)
    record: dict[str, Any] = {
        "schema_version": 1,
        "approval_id": approval_id,
        "binding": {key: binding[key] for key in APPROVAL_BINDING_FIELDS},
        "binding_digest": approval_binding_digest(binding),
    }
    if approved_at is not None:
        record["approved_at"] = approved_at
    validate_contract("ApprovalRecord", record)
    return record


@dataclass(frozen=True)
class ApprovalCheck:
    ok: bool
    code: str
    message: str
    changed_fields: list[str] = field(default_factory=list)

    @property
    def reapproval_required(self) -> bool:
        return not self.ok


def verify_approval_record(
    record: Any,
    current_binding: dict[str, Any],
    issued_approvals: Mapping[str, str] | None,
) -> ApprovalCheck:
    """Compare an approval record with the binding recomputed right before apply.

    ``issued_approvals`` is the verifier-side store of approval_id -> binding_digest
    written when the trusted UI issued each approval. Codes match approval-binding.js:
    APPROVAL_VERIFIED, APPROVAL_RECORD_INVALID, APPROVAL_RECORD_TAMPERED,
    APPROVAL_PROVENANCE_UNAVAILABLE, APPROVAL_NOT_ISSUED and APPROVAL_STALE.
    """
    validate_contract("ApprovalBinding", current_binding)
    try:
        validate_contract("ApprovalRecord", record)
    except ContractValidationError as error:
        if error.errors == ["binding_digest does not match the canonical binding"]:
            return ApprovalCheck(False, "APPROVAL_RECORD_TAMPERED", "approval record digest does not match its binding")
        return ApprovalCheck(False, "APPROVAL_RECORD_INVALID", "approval record has an unsupported shape")
    if issued_approvals is None:
        return ApprovalCheck(False, "APPROVAL_PROVENANCE_UNAVAILABLE", "no verifier-side approval store was supplied")
    if issued_approvals.get(record["approval_id"]) != record["binding_digest"]:
        return ApprovalCheck(False, "APPROVAL_NOT_ISSUED", "approval record was not issued for this binding")
    approved = record["binding"]
    changed: list[str] = []
    if approved["plan_id"] != current_binding["plan_id"]:
        changed.append("plan_id")
    if (approved["project_id"], approved["sequence_id"]) != (current_binding["project_id"], current_binding["sequence_id"]):
        changed.append("target")
    for name in ("input_fingerprint", "operation_fingerprint"):
        if approved[name] != current_binding[name]:
            changed.append(name)
    if changed:
        return ApprovalCheck(False, "APPROVAL_STALE", "approved conditions changed: " + ", ".join(changed), changed)
    return ApprovalCheck(True, "APPROVAL_VERIFIED", "approval matches the current plan, target, inputs and operation")
