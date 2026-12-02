from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from vea.package import _has_verified_premiere_subtitles, premiere_verification_status
from vea.premiere_verification import REQUIRED_FIELDS, validate_premiere_subtitle_verification

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schemas" / "premiere-subtitle-verification-v1.schema.json"
EXAMPLE_PATH = REPOSITORY_ROOT / "contracts" / "examples" / "premiere-subtitle-verification-v1.json"


def _example() -> dict:
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _without(key: str):
    def mutate(value: dict) -> None:
        del value[key]

    return mutate


def _set(path: tuple, new_value):
    def mutate(value: dict) -> None:
        target = value
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = new_value

    return mutate


INVALID_MUTATIONS = {
    **{f"missing_{key}": _without(key) for key in REQUIRED_FIELDS},
    "status_pending": _set(("status",), "pending"),
    "empty_project_id": _set(("project_id",), ""),
    "caption_track_not_subtitle": _set(("caption_track", "type"), "Caption"),
    "zero_cues": _set(("cue_count",), 0),
    "cue_count_text": _set(("cue_count",), "120"),
    "cue_count_bool": _set(("cue_count",), True),
    "not_saved": _set(("save_evidence", "saved"), False),
    "unsaved_title": _set(("save_evidence", "title_has_unsaved_marker"), True),
    "uppercase_hash": _set(("save_evidence", "sha256"), "A" * 64),
    "negative_size": _set(("save_evidence", "size_bytes"), -1),
    "source_changed": _set(("source_immutability", "unchanged"), False),
    "source_without_path": _set(("source_immutability", "path"), ""),
    "missing_cut_boundary": _set(("observed_samples",), [
        {"point": "start", "caption_visible": True, "video_visible": True},
        {"point": "middle", "caption_visible": True, "video_visible": True},
        {"point": "end", "caption_visible": True, "video_visible": True},
    ]),
    "caption_hidden_at_end": _set(("observed_samples", 2, "caption_visible"), False),
    "original_opened": _set(("mac_original_project", "opened_or_saved_during_validation"), True),
    "bad_timecode": _set(("sequence_duration",), "10 minutes"),
    "numeric_duration": _set(("sequence_duration",), 3),
    "fractional_cues": _set(("cue_count",), 2.5),
    "fractional_size": _set(("save_evidence", "size_bytes"), 2.5),
    "hash_newline": _set(("save_evidence", "sha256"), "a" * 64 + "\n"),
    "duration_newline": _set(("sequence_duration",), "00:00:03:00\n"),
    "array_point": _set(("observed_samples", 0, "point"), []),
}


def _invalid_cases():
    for name, mutate in INVALID_MUTATIONS.items():
        value = _example()
        mutate(value)
        yield pytest.param(value, id=name)


def test_example_is_valid():
    assert validate_premiere_subtitle_verification(_example()) == []


def test_non_object_is_rejected():
    assert validate_premiere_subtitle_verification([]) == ["evidence must be a JSON object"]
    assert validate_premiere_subtitle_verification({})


@pytest.mark.parametrize("evidence", list(_invalid_cases()))
def test_invalid_evidence_is_rejected(evidence):
    assert validate_premiere_subtitle_verification(evidence)


def test_required_fields_match_schema():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert tuple(schema["required"]) == REQUIRED_FIELDS


def test_stdlib_validator_agrees_with_json_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    assert list(validator.iter_errors(_example())) == []
    for case in _invalid_cases():
        evidence = case.values[0]
        assert list(validator.iter_errors(evidence)), case.id


def test_integer_valued_json_numbers_agree_with_schema():
    import jsonschema
    evidence = _example()
    evidence["cue_count"] = 2.0
    evidence["save_evidence"]["size_bytes"] = 12.0
    evidence["source_immutability"]["size_bytes"] = 0.0
    assert validate_premiere_subtitle_verification(evidence) == []
    jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text())).validate(evidence)


def test_large_json_integers_do_not_overflow():
    import jsonschema
    evidence = _example()
    evidence["cue_count"] = 10 ** 400
    evidence["save_evidence"]["size_bytes"] = 10 ** 400
    assert validate_premiere_subtitle_verification(evidence) == []
    jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text())).validate(evidence)
    evidence["cue_count"] = -(10 ** 400)
    assert validate_premiere_subtitle_verification(evidence)


def _project_with_evidence(tmp_path: Path) -> tuple[Path, dict]:
    project = tmp_path / "VEA"
    premiere_dir = project / "08_PREMIERE"
    premiere_dir.mkdir(parents=True)
    (project / "10_REPORTS").mkdir()
    (project / "project.json").write_text(json.dumps({"project_id": "test-1"}), encoding="utf-8")
    validation_copy = premiere_dir / "validation.prproj"
    original = premiere_dir / "original.prproj"
    validation_copy.write_bytes(b"fake validation copy")
    original.write_bytes(b"fake original")
    evidence = _example()
    evidence["project_id"] = "test-1"
    evidence["project_path"] = "08_PREMIERE/validation.prproj"
    evidence["save_evidence"]["sha256"] = hashlib.sha256(validation_copy.read_bytes()).hexdigest()
    evidence["save_evidence"]["size_bytes"] = validation_copy.stat().st_size
    evidence["source_immutability"]["path"] = "08_PREMIERE/original.prproj"
    evidence["source_immutability"]["sha256"] = hashlib.sha256(original.read_bytes()).hexdigest()
    evidence["source_immutability"]["size_bytes"] = original.stat().st_size
    return project, evidence


def _write(project: Path, evidence: dict) -> None:
    path = project / "10_REPORTS" / "premiere_subtitle_verification.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")


def test_package_accepts_schema_valid_evidence_matching_files(tmp_path):
    project, evidence = _project_with_evidence(tmp_path)
    _write(project, evidence)

    assert _has_verified_premiere_subtitles(project, "test-1") is True
    assert premiere_verification_status(project) != "미수행"


@pytest.mark.parametrize(
    "mutate",
    [
        _set(("project_id",), "other-project"),
        _set(("save_evidence", "sha256"), "0" * 64),
        _set(("source_immutability", "size_bytes"), 1),
        _set(("project_path",), "../outside.prproj"),
        _set(("cue_count",), "3"),
        _without("mac_original_project"),
    ],
    ids=["project_id", "save_hash", "source_size", "escapes_project", "schema_cue_count", "schema_missing_field"],
)
def test_package_rejects_mismatched_or_schema_invalid_evidence(tmp_path, mutate):
    project, evidence = _project_with_evidence(tmp_path)
    broken = copy.deepcopy(evidence)
    mutate(broken)
    _write(project, broken)

    assert _has_verified_premiere_subtitles(project, "test-1") is False
    assert premiere_verification_status(project) == "미수행"
