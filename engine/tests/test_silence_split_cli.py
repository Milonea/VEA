from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from vea.cli import build_parser
from vea.cli import _attach_silence_review_result
from vea.cli import _update_silence_split_manifest


def _project(tmp_path: Path, *, reviewed: bool = True) -> tuple[Path, Path, Path]:
    project = tmp_path / "VEA"
    premiere = project / "08_PREMIERE" / "verified.prproj"
    premiere.parent.mkdir(parents=True)
    premiere.write_bytes(b"verified Premiere fixture")
    (project / "project.json").write_text(
        json.dumps({"project_id": "test-1", "title": "Fixture Project"}),
        encoding="utf-8",
    )
    (project / "manifest.json").write_text(
        json.dumps({"timeline_fps": {"numerator": 30, "denominator": 1}}),
        encoding="utf-8",
    )
    (project / "04_ROUGHCUT").mkdir()
    (project / "04_ROUGHCUT" / "edit_map.json").write_text(
        json.dumps({"fps": {"numerator": 30, "denominator": 1}, "duration_frames": 90, "clips": []}),
        encoding="utf-8",
    )
    srt_text = (
        "1\n00:00:00,000 --> 00:00:01,000\n첫 문장\n\n"
        "2\n00:00:02,000 --> 00:00:02,500\n다음 문장\n"
    )
    (project / "07_TRANSCRIPTS").mkdir()
    (project / "07_TRANSCRIPTS" / "transcript.srt").write_text(srt_text, encoding="utf-8")
    transcript = project / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
    if reviewed:
        transcript.write_text(srt_text, encoding="utf-8")
    report_dir = project / "10_REPORTS"
    report_dir.mkdir()
    report = {
        "status": "verified",
        "project_id": "test-1",
        "source_immutability": {
            "unchanged": True, "path": "08_PREMIERE/verified.prproj",
            "sha256": hashlib.sha256(premiere.read_bytes()).hexdigest(),
            "size_bytes": premiere.stat().st_size,
        },
        "observed_samples": [{"point": point, "caption_visible": True, "video_visible": True}
                             for point in ("start", "middle", "end", "cut_boundary")],
        "mac_original_project": {"opened_or_saved_during_validation": False},
        "project_path": "08_PREMIERE/verified.prproj",
        "sequence": "Verified Sequence",
        "sequence_duration": "00:00:03:00",
        "cue_count": 2,
        "caption_track": {"name": "C1", "type": "Subtitle"},
        "save_evidence": {
            "saved": True, "title_has_unsaved_marker": False,
            "sha256": hashlib.sha256(premiere.read_bytes()).hexdigest(),
            "size_bytes": premiere.stat().st_size,
        },
    }
    (report_dir / "premiere_subtitle_verification.json").write_text(json.dumps(report), encoding="utf-8")
    return project, premiere, transcript


def _run(project: Path, *extra: str) -> int:
    args = build_parser().parse_args(["silence-split", str(project), *extra])
    return args.handler(args)


def test_existing_plan_is_held_and_requires_regeneration(tmp_path):
    project, _, transcript = _project(tmp_path)
    assert _run(project) == 0
    transcript.unlink()
    assert _run(project) == 2
    plan_path = project / "10_REPORTS" / "silence_split_plan.json"
    assert json.loads(plan_path.read_text(encoding="utf-8"))["analysis"]["blocked"] is True
    assert json.loads((project / "manifest.json").read_text(encoding="utf-8"))["smart_silence_split"]["validation_status"] == "needs_review"
    assert json.loads((project / "manifest.json").read_text(encoding="utf-8"))["smart_silence_split"]["analysis_status"] == "needs_review"
    assert json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"]["silence_split_analysis"]["status"] == "needs_review"
    transcript.write_bytes((project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes())
    with pytest.raises(FileExistsError):
        _run(project)
    assert _run(project, "--overwrite") == 0
    assert json.loads(plan_path.read_text(encoding="utf-8"))["reviewed_input"] is True


def test_verification_cue_change_invalidates_cache(tmp_path):
    project, _, _ = _project(tmp_path)
    assert _run(project) == 0
    path = project / "10_REPORTS" / "premiere_subtitle_verification.json"
    evidence = json.loads(path.read_text(encoding="utf-8"))
    evidence["cue_count"] = 3
    path.write_text(json.dumps(evidence), encoding="utf-8")
    with pytest.raises(FileExistsError):
        _run(project)
    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    assert plan["validation_status"] == "needs_review"
    assert plan["analysis"]["blocked"] is True
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["smart_silence_split"]["analysis_status"] == "needs_review"
    assert manifest["smart_silence_split"]["validation_status"] == "needs_review"
    assert json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"]["silence_split_analysis"]["status"] == "needs_review"
    assert _run(project, "--overwrite") == 2


@pytest.mark.parametrize("field,value", [("cue_count", "2"), ("sequence_duration", 3)])
def test_legacy_numbers_require_migration(tmp_path, field, value):
    project, _, _ = _project(tmp_path)
    path = project / "10_REPORTS" / "premiere_subtitle_verification.json"
    evidence = json.loads(path.read_text(encoding="utf-8"))
    evidence[field] = value
    path.write_text(json.dumps(evidence), encoding="utf-8")
    with pytest.raises(ValueError):
        _run(project)


def test_silence_split_uses_hash_matched_verification_and_reviewed_srt(tmp_path, capsys):
    project, premiere, transcript = _project(tmp_path)

    result = _run(project)

    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    candidates = json.loads((project / "10_REPORTS" / "silence_candidates.json").read_text(encoding="utf-8"))
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    assert result == 0
    assert plan["premiere_project"]["path"] == str(premiere.resolve())
    assert plan["premiere_project"]["verified_reference"] is True
    assert plan["premiere_project"]["sequence_name"] == "Verified Sequence"
    assert plan["premiere_project"]["caption_track_name"] == "C1"
    assert plan["input"]["path"] == str(transcript.resolve())
    assert plan["input"]["end_time_kind"] == "subtitle_end"
    assert plan["input"]["tail_added_seconds"] == 0.0
    assert candidates["candidate_count"] == 1
    assert candidates["candidates"][0]["split_applied"] is False
    assert plan["actions"]["auto_delete"] is False
    assert manifest["smart_silence_split"]["candidate_count"] == 1
    assert manifest["smart_silence_split"]["split_applied"] is False
    manifest_assets = {item["path"]: item for item in manifest["assets"]}
    assert manifest_assets["10_REPORTS/silence_split_plan.json"]["generated_at"] == plan["generated_at"]
    assert "후보 1개" in capsys.readouterr().out


def test_silence_split_stops_with_needs_review_without_reviewed_srt(tmp_path, capsys):
    project, _, transcript = _project(tmp_path, reviewed=False)

    result = _run(project)

    assert result == 2
    assert not transcript.exists()
    assert "needs_review" in capsys.readouterr().out
    assert json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))["validation_status"] == "needs_review"
    assert not (project / "10_REPORTS" / "silence_candidates.json").exists()


def test_silence_split_accepts_explicit_input_srt_without_reviewed_copy(tmp_path):
    project, _, _ = _project(tmp_path, reviewed=False)

    result = _run(project, "--input-srt", "07_TRANSCRIPTS/transcript.srt")

    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    assert result == 0
    assert plan["input"]["path"] == str((project / "07_TRANSCRIPTS" / "transcript.srt").resolve())


def test_explicit_unverified_project_does_not_inherit_sequence_or_caption_evidence(tmp_path):
    project, _, _ = _project(tmp_path)
    other = project / "08_PREMIERE" / "newer_working.prproj"
    other.write_bytes(b"newer but unverified")

    _run(
        project,
        "--premiere-project",
        "08_PREMIERE/newer_working.prproj",
        "--sequence-name",
        "Manual Sequence",
        "--caption-track",
        "Captions",
        "--sequence-duration",
        "3",
    )

    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    assert plan["premiere_project"]["verified_reference"] is False
    assert plan["premiere_project"]["verified_caption_count"] is None
    assert plan["premiere_project"]["sequence_name"] == "Manual Sequence"
    assert plan["premiere_project"]["caption_track_name"] == "Captions"


def test_safety_settings_cannot_disable_preservation_or_validation(tmp_path):
    project, _, _ = _project(tmp_path)
    config = tmp_path / "unsafe.toml"
    config.write_text("[smart_silence_split]\npreserve_subtitles = false\n", encoding="utf-8")

    with pytest.raises(ValueError, match="필수 보존·검증 설정"):
        _run(project, "--config", str(config))


def test_project_register_result_requires_matching_saved_copy_and_keeps_split_unapplied(tmp_path):
    project, premiere, _ = _project(tmp_path)
    review = project / "08_PREMIERE" / "Fixture_Project_REVIEW_20261119_191213_KST.prproj"
    review.write_bytes(b"review copy")
    plan = {
        "project_id": "test-1",
        "premiere_project": {"path": str(premiere.resolve()), "relative_path": "08_PREMIERE/verified.prproj"},
        "analysis": {"candidates": [{"candidate_id": "SILENCE_001"}]},
        "actions": {"auto_delete": False},
    }
    plan_path = project / "10_REPORTS" / "silence_split_plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    result = {
        "schema_version": 1,
        "status": "saved_pending_reopen_review",
        "project_id": "test-1",
        "source_project_path": str(premiere.resolve()),
        "review_project_path": str(review.resolve()),
        "candidate_count": 1,
        "marker_count": 1,
        "actual_mode": "review_markers_only",
        "split_api_available": False,
        "split_all_tracks_api_available": False,
        "track_edit_api_availability": {
            "cloneTrackItem": True,
            "videoTrackItem": {
                "createSetStartAction": True,
                "createSetEndAction": True,
                "createSetInPointAction": True,
                "createSetOutPointAction": True,
            },
            "audioTrackItem": {
                "createSetStartAction": True,
                "createSetEndAction": True,
                "createSetInPointAction": True,
                "createSetOutPointAction": True,
            },
        },
        "split_status": "not_supported",
        "split_applied": False,
        "cut_action_count": 0,
        "candidate_split_count": 0,
        "target_tracks": [],
        "auto_delete": False,
        "project_openable_check": True,
    }
    (project / "10_REPORTS" / "silence_split_premiere_result_20261119_191213_KST.json").write_text(
        json.dumps(result),
        encoding="utf-8",
    )

    attached = _attach_silence_review_result(project, review)

    updated = json.loads(plan_path.read_text(encoding="utf-8"))
    assert attached["registered"] is True
    assert attached["validation_status"] == "pending"
    assert updated["actions"]["review_markers_added"] == 1
    assert updated["actions"]["split_applied"] is False
    assert updated["actions"]["split_status"] == "not_supported"
    assert updated["actions"]["candidate_split_count"] == 0
    assert updated["premiere_result"]["auto_delete"] is False
    assert updated["premiere_result"]["split_api_available"] is False
    assert updated["premiere_result"]["split_all_tracks_api_available"] is False
    assert updated["premiere_result"]["track_edit_api_availability"]["cloneTrackItem"] is True
    assert updated["premiere_result"]["track_edit_api_availability"]["videoTrackItem"]["createSetEndAction"] is True

    candidate_json = project / "10_REPORTS" / "silence_candidates.json"
    candidate_csv = project / "10_REPORTS" / "silence_candidates.csv"
    validation_path = project / "10_REPORTS" / "silence_split_validation.md"
    candidate_json.write_text("{}", encoding="utf-8")
    candidate_csv.write_text("candidate_id\nSILENCE_001\n", encoding="utf-8")
    validation_path.write_text("# Validation\n", encoding="utf-8")
    version_index = {
        "generated_at": "2026-11-20T00:00:00+09:00",
        "latest_working_version": "08_PREMIERE/Fixture_Project_REVIEW_20261119_191213_KST.prproj",
        "latest_verified_version": "08_PREMIERE/verified.prproj",
        "latest_export_version": None,
        "versions": [],
    }
    (project / "project_versions.json").write_text(json.dumps(version_index), encoding="utf-8")

    _update_silence_split_manifest(
        project,
        plan_path=plan_path,
        candidate_json=candidate_json,
        candidate_csv=candidate_csv,
        validation_path=validation_path,
        version_index=version_index,
    )

    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["smart_silence_split"]["split_api_available"] is False
    assert manifest["smart_silence_split"]["split_all_tracks_api_available"] is False
    assert manifest["smart_silence_split"]["track_edit_api_availability"]["audioTrackItem"]["createSetOutPointAction"] is True


def _write_preserving_roughcut(project: Path, *, status: str = "valid") -> None:
    # Clip 2 (sequence 1.5–3 s) is an explicit client preservation; the caption
    # gap 1.0–2.0 s crosses into it.
    (project / "04_ROUGHCUT" / "edit_map.json").write_text(
        json.dumps(
            {
                "fps": {"numerator": 30, "denominator": 1},
                "duration_frames": 90,
                "clips": [
                    {"source_file": "s.mkv", "source_in_frame": 0, "source_out_frame": 45,
                     "timeline_start_frame": 0, "timeline_end_frame": 45, "ordering": 1, "preserve": False},
                    {"source_file": "s.mkv", "source_in_frame": 90, "source_out_frame": 135,
                     "timeline_start_frame": 45, "timeline_end_frame": 90, "ordering": 2, "preserve": True},
                ],
            }
        ),
        encoding="utf-8",
    )
    (project / "03_ANALYSIS").mkdir(exist_ok=True)
    (project / "03_ANALYSIS" / "instructions.json").write_text(
        json.dumps(
            {
                "edits": [
                    {"ordering": 1, "action": "keep", "source_in": "0", "source_out": "1.5", "validation_status": "valid"},
                    {"ordering": 2, "action": "keep", "source_in": "3", "source_out": "4.5", "preserve": True,
                     "validation_status": status},
                ]
            }
        ),
        encoding="utf-8",
    )


def test_silence_split_keeps_preserved_instruction_range_out_of_split_plan(tmp_path):
    project, _, _ = _project(tmp_path)
    _write_preserving_roughcut(project)

    assert _run(project) == 0

    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    assert plan["analysis"]["candidates"] == []
    protected = plan["analysis"]["protected_candidates"]
    assert [item["protected_by_orderings"] for item in protected] == [[2]]
    assert protected[0]["split_api_required"] is False
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["smart_silence_split"]["protected_candidate_count"] == 1
    report = (project / "10_REPORTS" / "silence_split_validation.md").read_text(encoding="utf-8")
    assert "의뢰서 보존 구간으로 제외한 후보" in report


def test_silence_split_is_blocked_while_instructions_conflict(tmp_path):
    project, _, _ = _project(tmp_path)
    _write_preserving_roughcut(project, status="conflict")

    assert _run(project) == 2

    plan = json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))
    assert plan["validation_status"] == "needs_review"
    assert plan["analysis"]["blocked"] is True
    assert plan["analysis"]["candidates"] == []
    assert plan["analysis"]["issues"][-1]["code"] == "instruction_conflict_unresolved"


def test_changed_instructions_invalidate_silence_split_cache(tmp_path):
    project, _, _ = _project(tmp_path)
    assert _run(project) == 0
    _write_preserving_roughcut(project)
    # The cached analysis must not be reused once preservation changes.
    with pytest.raises(FileExistsError):
        _run(project)
    assert _run(project, "--overwrite") == 0
