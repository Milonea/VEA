"""Structural validation for 10_REPORTS/premiere_subtitle_verification.json.

The language-neutral schema lives in
``contracts/schemas/premiere-subtitle-verification-v1.schema.json``. The engine
has no runtime dependencies, so this module checks the same rules with the
standard library; ``engine/tests/test_premiere_verification.py`` keeps the two
in step. Checks that need the project folder (project_id match, paths inside
the project, hashes of the files on disk) stay in ``package.py``.
"""

from __future__ import annotations

import re
import math
from typing import Any

VERIFICATION_FILE = "10_REPORTS/premiere_subtitle_verification.json"
REQUIRED_FIELDS = (
    "status",
    "project_id",
    "project_path",
    "caption_track",
    "cue_count",
    "save_evidence",
    "source_immutability",
    "observed_samples",
    "mac_original_project",
)
REQUIRED_SAMPLE_POINTS = ("start", "middle", "end", "cut_boundary")

_SHA256 = re.compile(r"[0-9a-f]{64}")
_TIMECODE = re.compile(r"\d+:\d{2}:\d{2}[:;]\d{2}")


def _is_int(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value) and value.is_integer()


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and len(value) > 0


def _check_file_evidence(value: Any, field: str, flags: dict[str, bool], extra: tuple[str, ...]) -> list[str]:
    if not isinstance(value, dict):
        return [f"{field} must be an object"]
    errors = []
    for key, expected in flags.items():
        if value.get(key) is not expected:
            errors.append(f"{field}.{key} must be {str(expected).lower()}")
    for key in extra:
        if not _non_empty_str(value.get(key)):
            errors.append(f"{field}.{key} must be a non-empty string")
    sha256 = value.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        errors.append(f"{field}.sha256 must be 64 lowercase hex characters")
    size = value.get("size_bytes")
    if not _is_int(size) or size < 0:
        errors.append(f"{field}.size_bytes must be a non-negative integer")
    return errors


def validate_premiere_subtitle_verification(evidence: Any) -> list[str]:
    """Return schema errors; an empty list means the evidence is well formed."""
    if not isinstance(evidence, dict):
        return ["evidence must be a JSON object"]
    errors = [f"missing required field: {key}" for key in REQUIRED_FIELDS if key not in evidence]

    if "status" in evidence and evidence["status"] != "verified":
        errors.append("status must be 'verified'")
    for key in ("project_id", "project_path"):
        if key in evidence and not _non_empty_str(evidence[key]):
            errors.append(f"{key} must be a non-empty string")
    if "sequence" in evidence and not _non_empty_str(evidence["sequence"]):
        errors.append("sequence must be a non-empty string")
    if "sequence_duration" in evidence:
        duration = evidence["sequence_duration"]
        if not isinstance(duration, str) or not _TIMECODE.fullmatch(duration):
            errors.append("sequence_duration must look like HH:MM:SS:FF")

    if "caption_track" in evidence:
        track = evidence["caption_track"]
        if not isinstance(track, dict):
            errors.append("caption_track must be an object")
        else:
            if track.get("type") != "Subtitle":
                errors.append("caption_track.type must be 'Subtitle'")
            if "name" in track and not _non_empty_str(track["name"]):
                errors.append("caption_track.name must be a non-empty string")

    if "cue_count" in evidence:
        cue_count = evidence["cue_count"]
        if not _is_int(cue_count) or cue_count < 1:
            errors.append("cue_count must be an integer of at least 1")

    if "save_evidence" in evidence:
        errors += _check_file_evidence(
            evidence["save_evidence"],
            "save_evidence",
            {"saved": True, "title_has_unsaved_marker": False},
            (),
        )
    if "source_immutability" in evidence:
        errors += _check_file_evidence(
            evidence["source_immutability"],
            "source_immutability",
            {"unchanged": True},
            ("path",),
        )

    if "observed_samples" in evidence:
        samples = evidence["observed_samples"]
        if not isinstance(samples, list):
            errors.append("observed_samples must be an array")
        else:
            visible_points = set()
            for index, sample in enumerate(samples):
                if not isinstance(sample, dict):
                    errors.append(f"observed_samples[{index}] must be an object")
                    continue
                if not _non_empty_str(sample.get("point")):
                    errors.append(f"observed_samples[{index}].point must be a non-empty string")
                for key in ("caption_visible", "video_visible"):
                    if not isinstance(sample.get(key), bool):
                        errors.append(f"observed_samples[{index}].{key} must be a boolean")
                if (_non_empty_str(sample.get("point"))
                        and sample.get("caption_visible") is True and sample.get("video_visible") is True):
                    visible_points.add(sample.get("point"))
            missing = [point for point in REQUIRED_SAMPLE_POINTS if point not in visible_points]
            if missing:
                errors.append(
                    "observed_samples must show caption and video visible at: " + ", ".join(missing)
                )

    if "mac_original_project" in evidence:
        original = evidence["mac_original_project"]
        if not isinstance(original, dict) or original.get("opened_or_saved_during_validation") is not False:
            errors.append("mac_original_project.opened_or_saved_during_validation must be false")

    return errors
