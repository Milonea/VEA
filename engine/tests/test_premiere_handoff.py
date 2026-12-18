"""R5 (AMO-15): editable Premiere handoff from one approved plan."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

from vea import premiere_handoff as handoff
from vea.cli import main
from vea.models import FrameRate, TimelineClip
from vea.subtitles import SubtitleSegment, read_srt

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schemas" / "premiere-handoff-observation-v1.schema.json"
EXAMPLE_PATH = REPOSITORY_ROOT / "contracts" / "examples" / "premiere-handoff-observation-v1.json"
FPS = FrameRate.parse("30")

# Source: 120 frames (4 s). Kept: 0-30, 60-90 (audio muted), 96-120.
CLIPS = [
    (0, 30, False),
    (60, 90, True),
    (96, 120, False),
]
ROUGHCUT_SRT = """1
00:00:00,000 --> 00:00:00,800
첫 문장

2
00:00:01,000 --> 00:00:01,800
둘째 문장

3
00:00:02,100 --> 00:00:02,700
마지막 문장
"""


def _clip_dicts(source: Path, clips=CLIPS) -> list[dict]:
    items, cursor = [], 0
    for ordering, (start, end, muted) in enumerate(clips, 1):
        length = end - start
        items.append(
            {
                "source_file": str(source),
                "source_in_frame": start,
                "source_out_frame": end,
                "timeline_start_frame": cursor,
                "timeline_end_frame": cursor + length,
                "source_in_seconds": str(Fraction(start, 30)),
                "source_out_seconds": str(Fraction(end, 30)),
                "label": f"구간 {ordering}",
                "notes": "",
                "ordering": ordering,
                "mute_audio": muted,
                "preserve": False,
            }
        )
        cursor += length
    return items


def _stream(ordinal: int, global_index: int, title: str) -> dict:
    return {
        "audio_ordinal": ordinal,
        "global_index": global_index,
        "codec": "pcm_s16le",
        "channels": 1,
        "channel_layout": "mono",
        "sample_rate": 48000,
        "language": None,
        "title": title,
        "start_time": 0.0,
        "duration": 4.0,
        "is_default": ordinal == 0,
        "candidate": "voice" if ordinal == 0 else "unknown",
    }


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "VEA 프로젝트"
    for folder in ("02_INSTRUCTIONS", "03_ANALYSIS", "04_ROUGHCUT", "06_HANDOFF", "07_TRANSCRIPTS", "10_REPORTS"):
        (root / folder).mkdir(parents=True)
    source = tmp_path / "원본 [synthetic].mkv"
    source.write_bytes(b"synthetic media bytes" * 64)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    stat = source.stat()
    fingerprint = {
        "path": str(source.resolve()),
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "hash_mode": "sha256",
        "sha256": digest,
    }
    (root / "project.json").write_text(
        json.dumps(
            {
                "project_id": "r5test0001",
                "title": "R5 합성 시퀀스",
                "audio_selection": {"transcribe_global_stream_indexes": [1], "output_global_stream_indexes": [1]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    media = {
        "path": str(source.resolve()),
        "duration": 4.0,
        "format_name": "matroska",
        "size_bytes": stat.st_size,
        "video": {"width": 160, "height": 90, "frame_rate": "30", "global_index": 0},
        "audio_streams": [_stream(0, 1, "Mic"), _stream(1, 2, "Game")],
        "all_stream_count": 3,
        "diagnostics": [],
    }
    (root / "03_ANALYSIS" / "media_info.json").write_text(json.dumps(media, ensure_ascii=False), encoding="utf-8")
    edit_map = {
        "version": 1,
        "fps": {"numerator": 30, "denominator": 1},
        "clips": _clip_dicts(source.resolve()),
        "source_fingerprint": fingerprint,
    }
    (root / "04_ROUGHCUT" / "edit_map.json").write_text(json.dumps(edit_map, ensure_ascii=False), encoding="utf-8")
    (root / "07_TRANSCRIPTS" / "transcript_reviewed.srt").write_text(ROUGHCUT_SRT, encoding="utf-8")
    return root


def _bundle(project: Path, **approve_options) -> tuple[Path, dict]:
    handoff.approve_plan(project, **approve_options)
    result = handoff.build_bundle(project)
    return result["folder"], result["manifest"]


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _observation_from_expected(folder: Path) -> dict:
    """An observation that matches the expected checks exactly."""
    expected = _load(folder / "expected_checks.json")
    observation = _load(folder / "observation_template.json")
    observation["environment"].update(premiere_version="Premiere Pro (test double)", os="test-os", machine="ci")
    for point, seen in zip(expected["checkpoints"], observation["checkpoints"]):
        assert seen["id"] == point["id"]
        seen["video_source_frame"] = point["video"]["source_frame"]
        seen["audio_source_frame"] = point["audio"]["source_frame"]
        if point["subtitle"]:
            seen["subtitle_start_frame"] = point["subtitle"]["output_start_frame"]
            seen["subtitle_end_frame"] = point["subtitle"]["output_end_frame"]
    observation["mute_ranges"] = [
        {"track": item["track"], "start_frame": item["start_frame"], "end_frame": item["end_frame"]}
        for item in expected["mute_ranges"]
    ]
    observation["reproduction"] = ["vea premiere-handoff build PROJECT", "Premiere에서 XML·SRT 가져오기"]
    observation["evidence"] = [{"label": "검사점 화면", "link": "evidence://r5/test"}]
    return observation


# ---------------------------------------------------------------------------
# approval


def test_approval_record_matches_shared_contract_and_ledger(project):
    sys.path.insert(0, str(REPOSITORY_ROOT / "packages" / "python"))
    import vea_contracts

    result = handoff.approve_plan(project, approved_at="2026-12-18T09:00:00Z")
    record = result["approval"]
    vea_contracts.validate_contract("ApprovalRecord", record)
    assert record["binding_digest"] == vea_contracts.approval_binding_digest(record["binding"])
    ledger = _load(project / handoff.LEDGER_FILE)["issued"]
    issued = {key: value["binding_digest"] for key, value in ledger.items()}
    check = vea_contracts.verify_approval_record(record, handoff.binding_for(result["plan"]), issued)
    assert check.code == "APPROVAL_VERIFIED"
    plan = _load(project / handoff.PLAN_FILE)
    assert plan["plan_id"] == record["binding"]["plan_id"] == handoff.plan_id_for(plan)
    assert plan["subtitle"]["path"] == "07_TRANSCRIPTS/transcript_reviewed.srt"


def test_same_state_gives_same_plan_id(project):
    first = handoff.preview_plan(project)[0]
    second = handoff.preview_plan(project)[0]
    assert first["plan_id"] == second["plan_id"]
    assert handoff.binding_for(first) == handoff.binding_for(second)


def test_approve_refuses_without_subtitles(project):
    (project / "07_TRANSCRIPTS" / "transcript_reviewed.srt").unlink()
    with pytest.raises(handoff.HandoffError, match="자막"):
        handoff.approve_plan(project)
    with pytest.raises(handoff.HandoffError, match="자막 파일이 없습니다"):
        handoff.approve_plan(project, subtitle="07_TRANSCRIPTS/없음.srt")
    assert not (project / handoff.APPROVAL_FILE).exists()


def test_approve_refuses_subtitle_outside_project(project, tmp_path):
    outside = tmp_path / "outside.srt"
    outside.write_text(ROUGHCUT_SRT, encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="프로젝트 폴더 안"):
        handoff.approve_plan(project, subtitle=str(outside))


def test_approve_refuses_hand_edited_discontinuous_timeline(project):
    path = project / "04_ROUGHCUT" / "edit_map.json"
    edit_map = _load(path)
    edit_map["clips"][1]["timeline_start_frame"] += 2
    path.write_text(json.dumps(edit_map), encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="이어지지 않거나"):
        handoff.approve_plan(project)


def test_build_requires_approval(project):
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_REQUIRED"


@pytest.mark.parametrize(
    ("mutate", "changed"),
    [
        ("edit_map", ["plan_id", "operation_fingerprint"]),
        ("subtitle", ["plan_id", "input_fingerprint"]),
        ("output_audio", ["plan_id", "operation_fingerprint"]),
        ("title_only", []),
    ],
)
def test_build_refuses_stale_approval_and_writes_nothing(project, mutate, changed):
    handoff.approve_plan(project)
    if mutate == "edit_map":
        path = project / "04_ROUGHCUT" / "edit_map.json"
        edit_map = _load(path)
        edit_map["clips"][2]["mute_audio"] = True
        path.write_text(json.dumps(edit_map), encoding="utf-8")
    elif mutate == "subtitle":
        path = project / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
        path.write_text(ROUGHCUT_SRT.replace("둘째", "두 번째"), encoding="utf-8")
    elif mutate == "output_audio":
        path = project / "project.json"
        metadata = _load(path)
        metadata["audio_selection"]["output_global_stream_indexes"] = [1, 2]
        path.write_text(json.dumps(metadata), encoding="utf-8")
    else:
        # The frozen plan keeps the approved sequence name, so a new project
        # title alone does not invalidate the approval.
        path = project / "project.json"
        metadata = _load(path)
        metadata["title"] = "다른 제목"
        path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    if not changed:
        assert handoff.build_bundle(project)["manifest"]["sequence_name"] == "R5 합성 시퀀스"
        return
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_STALE"
    assert caught.value.changed_fields == changed
    assert not (project / handoff.BUNDLE_ROOT).exists()


def test_build_refuses_tampered_record_plan_and_unissued_approval(project):
    handoff.approve_plan(project)
    approval_path = project / handoff.APPROVAL_FILE
    original = approval_path.read_text(encoding="utf-8")

    record = json.loads(original)
    record["binding"]["sequence_id"] = "vea-xmeml:다른 시퀀스"
    approval_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_RECORD_TAMPERED"

    record = json.loads(original)
    record["unexpected"] = True
    approval_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_RECORD_INVALID"

    approval_path.write_text(original, encoding="utf-8")
    ledger_path = project / handoff.LEDGER_FILE
    ledger_original = ledger_path.read_text(encoding="utf-8")
    ledger_path.write_text(json.dumps({"schema_version": 1, "issued": {}}), encoding="utf-8")
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_NOT_ISSUED"

    ledger_path.write_text(ledger_original, encoding="utf-8")
    plan_path = project / handoff.PLAN_FILE
    plan = _load(plan_path)
    plan["clips"][0]["source_out_frame"] = 31
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_RECORD_TAMPERED"
    assert not (project / handoff.BUNDLE_ROOT).exists()


def test_reapproval_after_change_builds_new_bundle_without_touching_old(project):
    first, first_manifest = _bundle(project)
    first_hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in first.iterdir()}
    path = project / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
    path.write_text(ROUGHCUT_SRT.replace("첫 문장", "첫 문장 수정"), encoding="utf-8")
    second, second_manifest = _bundle(project)
    assert second != first
    assert second_manifest["plan_id"] != first_manifest["plan_id"]
    assert {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in first.iterdir()} == first_hashes


def test_build_with_replaced_approval_expectation_writes_nothing(project):
    stale = handoff.approve_plan(project)["approval"]
    current = handoff.approve_plan(project)["approval"]
    plan_id = current["binding"]["plan_id"]
    for kwargs, changed in (
        ({"expected_approval_id": stale["approval_id"]}, ["approval_id"]),
        ({"expected_plan_id": "other-plan"}, ["plan_id"]),
        ({"expected_approval_id": "x", "expected_plan_id": "y"}, ["approval_id", "plan_id"]),
    ):
        with pytest.raises(handoff.ApprovalMismatch) as caught:
            handoff.build_bundle(project, **kwargs)
        assert caught.value.code == "APPROVAL_MISMATCH" and caught.value.changed_fields == changed
        assert caught.value.current == {"approval_id": current["approval_id"], "plan_id": plan_id}
        assert not (project / handoff.BUNDLE_ROOT).exists()
    result = handoff.build_bundle(project, expected_approval_id=current["approval_id"], expected_plan_id=plan_id)
    assert result["manifest"]["approval_id"] == current["approval_id"]
    with pytest.raises(handoff.ApprovalMismatch):
        handoff.build_bundle(project, expected_approval_id=stale["approval_id"])  # also refused on reuse
    assert [path.name for path in (project / handoff.BUNDLE_ROOT).iterdir()] == [current["approval_id"]]


# ---------------------------------------------------------------------------
# bundle contents


def test_bundle_holds_xml_srt_time_map_and_missing_media_report_from_one_plan(project):
    folder, manifest = _bundle(project)
    assert folder == project / handoff.BUNDLE_ROOT / manifest["approval_id"]
    assert manifest["status"] == "ready"
    assert set(manifest["files"]) == set(handoff.BUNDLE_FILES.values())
    for name, record in manifest["files"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == record["sha256"]
    plan = _load(project / handoff.PLAN_FILE)
    assert manifest["plan_id"] == plan["plan_id"]

    time_map = _load(folder / "time_map.json")
    assert time_map["plan_id"] == plan["plan_id"]
    assert [
        (s["source_in_frame"], s["source_out_frame"], s["output_start_frame"], s["output_end_frame"])
        for s in time_map["segments"]
    ] == [(0, 30, 0, 30), (60, 90, 30, 60), (96, 120, 60, 84)]
    assert time_map["segments"][1]["output_start_timecode"] == "00:00:01:00"
    assert time_map["segments"][2]["source_in_timecode"] == "00:00:03:06"
    assert time_map["removed_source_ranges"] == [
        {"source_in_frame": 30, "source_out_frame": 60},
        {"source_in_frame": 90, "source_out_frame": 96},
    ]
    assert time_map["sequence_duration_frames"] == 84

    missing = _load(folder / "missing_media.json")
    assert missing["status"] == "complete"
    assert [entry["status"] for entry in missing["entries"]] == ["present", "present"]

    cues = read_srt(folder / "roughcut_cut.srt")
    assert [cue.text for cue in cues] == ["첫 문장", "둘째 문장", "마지막 문장"]
    assert [(cue.start, cue.end) for cue in cues] == [(0.0, 0.8), (1.0, 1.8), (2.1, 2.7)]


def test_bundle_xml_follows_plan_track_order_mute_and_enabled_tracks(project):
    folder, _ = _bundle(project)
    root = ET.parse(folder / "roughcut.xml").getroot()
    sequence = root.find("./sequence")
    assert sequence.findtext("name") == "R5 합성 시퀀스"
    assert sequence.findtext("duration") == "84"
    video_items = sequence.findall("./media/video/track/clipitem")
    assert [(int(i.findtext("start")), int(i.findtext("end")), int(i.findtext("in")), int(i.findtext("out"))) for i in video_items] == [
        (0, 30, 0, 30),
        (30, 60, 60, 90),
        (60, 84, 96, 120),
    ]
    audio_tracks = sequence.findall("./media/audio/track")
    assert [track.findtext("enabled") for track in audio_tracks] == ["TRUE", "FALSE"]
    assert [
        [item.findtext("sourcetrack/trackindex") for item in track.findall("clipitem")] for track in audio_tracks
    ] == [["1", "1", "1"], ["2", "2", "2"]]
    assert [item.findtext("enabled") for item in audio_tracks[0].findall("clipitem")] == ["TRUE", "FALSE", "TRUE"]

    expected = _load(folder / "expected_checks.json")
    assert [(t["track"], t.get("source_audio_ordinal"), t.get("enabled")) for t in expected["track_order"]] == [
        ("V1", None, None),
        ("A1", 0, True),
        ("A2", 1, False),
    ]
    assert expected["mute_ranges"] == [
        {"track": "A1", "start_frame": 30, "end_frame": 60, "reason": "clip_muted"},
        {"track": "A2", "start_frame": 0, "end_frame": 84, "reason": "track_disabled"},
    ]
    assert expected["tolerance_frames"] == 1


def test_expected_checkpoints_cover_first_middle_last_and_designated(project):
    folder, _ = _bundle(project, checkpoints=["00:00:02:00"], source_checkpoints=["3.5"])
    points = {point["id"]: point for point in _load(folder / "expected_checks.json")["checkpoints"]}
    assert list(points) == ["cut-first", "cut-middle", "cut-last", "output-1", "source-1"]
    assert (points["cut-first"]["output_frame"], points["cut-first"]["video"]["source_frame"]) == (0, 0)
    assert (points["cut-middle"]["output_frame"], points["cut-middle"]["video"]["source_frame"]) == (30, 60)
    assert (points["cut-last"]["output_frame"], points["cut-last"]["video"]["source_frame"]) == (60, 96)
    assert points["cut-middle"]["audio"] == {"source_frame": 60, "muted": True}
    # 00:00:02:00 on the output is frame 60 → third clip, source frame 96.
    assert points["output-1"]["output_frame"] == 60
    # Source 3.5 s = frame 105 → output 60 + 9.
    assert (points["source-1"]["output_frame"], points["source-1"]["video"]["source_frame"]) == (69, 105)
    assert points["cut-first"]["subtitle"]["output_start_frame"] == 0
    assert points["cut-first"]["subtitle"]["relation"] == "active"
    # Frame 60 (2.0 s) is between cue 2 (ends 54) and cue 3 (starts 63).
    assert points["cut-last"]["subtitle"] == {
        "cue_index": 3,
        "text": "마지막 문장",
        "output_start_frame": 63,
        "output_end_frame": 81,
        "relation": "next",
    }


def test_source_checkpoint_in_removed_range_is_rejected(project):
    with pytest.raises(handoff.HandoffError, match="잘린 구간"):
        handoff.approve_plan(project, source_checkpoints=["1.5"])
    with pytest.raises(handoff.HandoffError, match="시퀀스 길이"):
        handoff.approve_plan(project, checkpoints=["00:00:03:00"])


def test_source_timebase_subtitles_are_moved_split_and_dropped(project):
    srt = project / "07_TRANSCRIPTS" / "full_source.srt"
    srt.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n컷을 넘는 문장\n\n"
        "2\n00:00:01,200 --> 00:00:01,800\n잘린 구간 문장\n\n"
        "3\n00:00:02,500 --> 00:00:03,500\n두 컷에 걸친 문장\n",
        encoding="utf-8",
    )
    folder, manifest = _bundle(project, subtitle="07_TRANSCRIPTS/full_source.srt", subtitle_timebase="source")
    cues = read_srt(folder / "roughcut_cut.srt")
    assert [(cue.text, cue.start, cue.end) for cue in cues] == [
        ("컷을 넘는 문장", 0.5, 1.0),
        ("두 컷에 걸친 문장", 1.5, 2.0),
        ("두 컷에 걸친 문장", 2.0, 2.3),
    ]
    subtitles = _load(folder / "time_map.json")["subtitles"]
    assert [cue["split_at_cut"] for cue in subtitles["cues"]] == [False, True, True]
    assert [cue["clip_index"] for cue in subtitles["cues"]] == [1, 2, 3]
    assert [(item["input_index"], item["reason"]) for item in subtitles["dropped"]] == [(2, "outside_kept_ranges")]
    assert manifest["dropped_cue_count"] == 1


def test_map_subtitles_uses_exact_frames_for_ntsc_rates():
    fps = FrameRate.parse("30000/1001")
    clip = TimelineClip(
        source_file="/media/source.mov",
        source_in_frame=1000,
        source_out_frame=1300,
        timeline_start_frame=0,
        timeline_end_frame=300,
        source_in_seconds=Fraction(1000) / fps.value,
        source_out_seconds=Fraction(1300) / fps.value,
    )
    start = float(Fraction(1100) / fps.value)
    cues, dropped = handoff.map_subtitles([SubtitleSegment(start, start + 2.0, "x")], [clip], fps, "source")
    assert not dropped
    assert cues[0]["output_start_frame"] == 100
    # The SRT keeps millisecond precision, well inside one frame.
    assert abs(float(Fraction(cues[0]["output_start_seconds"])) * float(fps.value) - 100) < 0.05


def test_missing_and_changed_source_are_reported_without_blocking_editable_bundle(project, capsys):
    plan_source = Path(_load(project / "03_ANALYSIS" / "media_info.json")["path"])
    plan_source.write_bytes(b"different size")
    folder, manifest = _bundle(project)
    assert manifest["status"] == "needs_relink"
    missing = _load(folder / "missing_media.json")
    assert missing["status"] == "missing_media"
    assert missing["entries"][0]["status"] == "changed"
    assert (folder / "roughcut.xml").is_file()

    plan_source.unlink()
    (project / handoff.APPROVAL_FILE).unlink()
    assert main(["premiere-handoff", "approve", str(project)]) == 0
    assert main(["premiere-handoff", "build", str(project)]) == 2
    approval_id = _load(project / handoff.APPROVAL_FILE)["approval_id"]
    missing = _load(project / handoff.BUNDLE_ROOT / approval_id / "missing_media.json")
    assert missing["entries"][0]["status"] == "missing"
    assert missing["entries"][0]["name"] == plan_source.name
    assert "누락·변경 미디어 1건" in capsys.readouterr().out


def test_rebuild_reuses_intact_bundle_and_never_overwrites_a_changed_one(project):
    folder, manifest = _bundle(project)
    again = handoff.build_bundle(project)
    assert again["reused"] is True and again["manifest"] == manifest
    (folder / "roughcut_cut.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n바뀜\n", encoding="utf-8")
    changed = (folder / "roughcut_cut.srt").read_bytes()
    with pytest.raises(handoff.HandoffError, match="덮어쓰지 않았습니다"):
        handoff.build_bundle(project)
    assert (folder / "roughcut_cut.srt").read_bytes() == changed


def test_same_approved_plan_reproduces_identical_outputs(project):
    folder_a, manifest_a = _bundle(project)
    folder_b, manifest_b = _bundle(project)
    assert folder_a != folder_b
    assert manifest_a["plan_id"] == manifest_b["plan_id"]
    for name in ("roughcut.xml", "roughcut_cut.srt", "expected_checks.json"):
        assert (folder_a / name).read_bytes() == (folder_b / name).read_bytes()
    map_a, map_b = _load(folder_a / "time_map.json"), _load(folder_b / "time_map.json")
    map_a.pop("approval_id"), map_b.pop("approval_id")
    assert map_a == map_b


# ---------------------------------------------------------------------------
# verification


def test_matching_observation_verifies(project):
    folder, _ = _bundle(project, checkpoints=["2.5"])
    observation_path = project / "observation.json"
    observation_path.write_text(json.dumps(_observation_from_expected(folder), ensure_ascii=False), encoding="utf-8")
    report = handoff.verify_observation(project, observation_path)
    assert report["status"] == "verified", report
    assert report["comparison"]["track_order"]["passed"] is True
    assert report["comparison"]["mute_ranges"]["passed"] is True
    assert all(item["passed"] for item in report["comparison"]["checkpoints"])
    saved = _load(project / handoff.REPORT_JSON)
    assert saved["environment"]["premiere_version"] == "Premiere Pro (test double)"
    assert saved["reproduction"] and saved["evidence"]
    markdown = (project / handoff.REPORT_MD).read_text(encoding="utf-8")
    assert "| cut-middle |" in markdown and "재현 절차" in markdown


@pytest.mark.parametrize("delta", [-1, 1])
def test_one_frame_error_is_within_tolerance(project, delta):
    folder, _ = _bundle(project)
    observation = _observation_from_expected(folder)
    for point in observation["checkpoints"]:
        point["video_source_frame"] += delta if point["video_source_frame"] > 0 or delta > 0 else 0
        point["audio_source_frame"] += 1
        if point["subtitle_start_frame"] is not None:
            point["subtitle_start_frame"] += 1
            point["subtitle_end_frame"] = max(point["subtitle_end_frame"] + delta, 0)
    observation["mute_ranges"][0]["end_frame"] += delta
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    assert handoff.verify_observation(project, path)["status"] == "verified"


@pytest.mark.parametrize("field", ["video_source_frame", "audio_source_frame", "subtitle_start_frame", "subtitle_end_frame"])
def test_two_frame_error_fails_each_kind(project, field):
    folder, _ = _bundle(project)
    observation = _observation_from_expected(folder)
    observation["checkpoints"][1][field] += 2
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] == "failed"
    middle = report["comparison"]["checkpoints"][1]
    assert middle["id"] == "cut-middle" and middle["passed"] is False
    kind = {"video_source_frame": "video", "audio_source_frame": "audio"}.get(field, "subtitle")
    assert middle["frame_error"][kind] == 2


def _failing(project, mutate) -> dict:
    folder, _ = _bundle(project)
    observation = _observation_from_expected(folder)
    mutate(observation)
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] != "verified"
    return report


def test_swapped_audio_track_order_fails(project):
    def swap(observation):
        tracks = observation["track_order"]
        tracks[1]["source_audio_ordinal"], tracks[2]["source_audio_ordinal"] = 1, 0

    report = _failing(project, swap)
    assert report["comparison"]["track_order"]["passed"] is False


def test_enabled_disabled_track_mismatch_fails(project):
    report = _failing(project, lambda o: o["track_order"][2].update(enabled=True))
    assert report["comparison"]["track_order"]["passed"] is False


def test_missing_or_extra_mute_range_fails(project):
    report = _failing(project, lambda o: o["mute_ranges"].pop(0))
    assert report["comparison"]["mute_ranges"]["passed"] is False
    report = _failing(project, lambda o: o["mute_ranges"].append({"track": "A1", "start_frame": 70, "end_frame": 80}))
    assert any("예상 밖 음소거" in failure for failure in report["comparison"]["failures"])


def test_missing_checkpoint_or_unexpected_subtitle_fails(project):
    report = _failing(project, lambda o: o["checkpoints"].pop())
    assert "관측값 없음" in report["comparison"]["failures"][0]


def test_subtitle_seen_where_none_expected_fails(project):
    (project / "07_TRANSCRIPTS" / "transcript_reviewed.srt").write_text(
        "1\n00:00:00,000 --> 00:00:00,500\n앞 문장만\n", encoding="utf-8"
    )
    folder, _ = _bundle(project)
    observation = _observation_from_expected(folder)
    last = observation["checkpoints"][2]
    assert last["subtitle_start_frame"] is None
    last.update(subtitle_start_frame=60, subtitle_end_frame=70)
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] == "failed"
    assert "자막이 없어야 하는데 관측됨" in report["comparison"]["checkpoints"][2]["problems"]


@pytest.mark.parametrize("field", ["xml_sha256", "srt_sha256", "source_identifier"])
def test_imported_inputs_must_be_the_bundle_files(project, field):
    replacement = "0" * 64 if field != "source_identifier" else "sha256:" + "0" * 64
    report = _failing(project, lambda o: o["input"].update({field: replacement}))
    assert report["status"] == "failed" and report["identity_problems"]


def test_observation_for_a_changed_bundle_is_rejected(project):
    folder, _ = _bundle(project)
    observation = _observation_from_expected(folder)
    (folder / "expected_checks.json").write_text("{}", encoding="utf-8")
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] == "invalid_observation"


def test_incomplete_template_is_not_verified(project):
    folder, _ = _bundle(project)
    report = handoff.verify_observation(project, folder / "observation_template.json")
    assert report["status"] == "invalid_observation"
    joined = " ".join(report["problems"])
    assert "environment.premiere_version" in joined and "reproduction" in joined and "evidence" in joined


def test_cli_preview_approve_build_verify(project, capsys):
    assert main(["premiere-handoff", "preview", str(project), "--checkpoint", "2.5"]) == 0
    assert not (project / handoff.APPROVAL_FILE).exists()
    assert main(["premiere-handoff", "verify", str(project), "--observation", str(project / "none.json")]) == 1
    assert main(["premiere-handoff", "build", str(project)]) == 2
    assert "APPROVAL_REQUIRED" in capsys.readouterr().out
    assert main(["premiere-handoff", "approve", str(project), "--checkpoint", "2.5"]) == 0
    assert main(["premiere-handoff", "build", str(project)]) == 0
    folder = project / handoff.BUNDLE_ROOT / _load(project / handoff.APPROVAL_FILE)["approval_id"]
    observation = project / "observation.json"
    observation.write_text(json.dumps(_observation_from_expected(folder)), encoding="utf-8")
    assert main(["premiere-handoff", "verify", str(project), "--observation", str(observation)]) == 0
    output = capsys.readouterr().out
    assert "Premiere 인계 대조: verified" in output
    path = project / "04_ROUGHCUT" / "edit_map.json"
    edit_map = _load(path)
    edit_map["clips"][0]["label"] = "바뀐 이름"
    path.write_text(json.dumps(edit_map, ensure_ascii=False), encoding="utf-8")
    assert main(["premiere-handoff", "build", str(project)]) == 2
    assert "APPROVAL_STALE" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# observation contract


def _example() -> dict:
    return _load(EXAMPLE_PATH)


INVALID_OBSERVATIONS = {
    **{f"missing_{key}": (lambda key: lambda o: o.pop(key))(key) for key in handoff.OBSERVATION_FIELDS},
    "schema_version_2": lambda o: o.update(schema_version=2),
    "bad_approval_id": lambda o: o.update(approval_id="has space"),
    "bad_digest": lambda o: o.update(binding_digest="sha256:XYZ"),
    "blank_premiere_version": lambda o: o["environment"].update(premiere_version=" "),
    "missing_os": lambda o: o["environment"].pop("os"),
    "uppercase_xml_hash": lambda o: o["input"].update(xml_sha256="A" * 64),
    "no_checkpoints": lambda o: o.update(checkpoints=[]),
    "negative_frame": lambda o: o["checkpoints"][0].update(video_source_frame=-1),
    "text_frame": lambda o: o["checkpoints"][0].update(audio_source_frame="10"),
    "bool_frame": lambda o: o["checkpoints"][0].update(video_source_frame=True),
    "missing_subtitle_key": lambda o: o["checkpoints"][0].pop("subtitle_end_frame"),
    "audio_track_without_ordinal": lambda o: o["track_order"][1].pop("source_audio_ordinal"),
    "unknown_track_source": lambda o: o["track_order"][0].update(source="caption"),
    "mute_without_track": lambda o: o["mute_ranges"][0].pop("track"),
    "empty_reproduction": lambda o: o.update(reproduction=[]),
    "blank_step": lambda o: o.update(reproduction=[" "]),
    "evidence_without_link": lambda o: o["evidence"][0].pop("link"),
}


def test_example_observation_is_valid_for_engine_and_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = _load(SCHEMA_PATH)
    jsonschema.Draft202012Validator.check_schema(schema)
    assert tuple(schema["required"]) == handoff.OBSERVATION_FIELDS
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(_example())) == []
    assert handoff.validate_observation(_example()) == []


@pytest.mark.parametrize("name", sorted(INVALID_OBSERVATIONS))
def test_invalid_observations_fail_engine_and_schema(name):
    jsonschema = pytest.importorskip("jsonschema")
    observation = copy.deepcopy(_example())
    INVALID_OBSERVATIONS[name](observation)
    assert handoff.validate_observation(observation), name
    assert list(jsonschema.Draft202012Validator(_load(SCHEMA_PATH)).iter_errors(observation)), name


def test_integer_valued_numbers_agree_with_schema():
    jsonschema = pytest.importorskip("jsonschema")
    observation = _example()
    observation["checkpoints"][0]["video_source_frame"] = 0.0
    observation["mute_ranges"][0]["end_frame"] = 60.0
    assert handoff.validate_observation(observation) == []
    jsonschema.Draft202012Validator(_load(SCHEMA_PATH)).validate(observation)


# ---------------------------------------------------------------------------
# integration with a real prepare run (FFmpeg synthetic source)


def _synthetic_source(tmp_path: Path) -> Path:
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/FFprobe가 필요합니다.")
    source = tmp_path / "합성 원본 [r5].mkv"
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=4",
        "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-t", "4",
        "-c:v", "mpeg4", "-q:v", "8", "-c:a", "pcm_s16le",
        "-metadata:s:a:0", "title=Mic", "-metadata:s:a:1", "title=Game",
        str(source),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 합성 소스 생성 실패: {result.stderr}")
    return source


def test_prepare_then_handoff_round_trip_keeps_source_and_roughcut(tmp_path):
    source = _synthetic_source(tmp_path)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    project = tmp_path / "r5 project"
    code = main(
        [
            "prepare",
            "--source", str(source),
            "--instructions", "00:00:00~00:00:01 유지\n00:00:02~00:00:03 유지\n00:00:03.2~00:00:04 유지",
            "--project-dir", str(project),
            "--transcribe-streams", "1",
            "--output-streams", "1",
        ]
    )
    assert code in (0, 2)
    roughcut_xml = project / "04_ROUGHCUT" / "roughcut.xml"
    roughcut_bytes = roughcut_xml.read_bytes()
    (project / "07_TRANSCRIPTS" / "transcript_reviewed.srt").write_text(ROUGHCUT_SRT, encoding="utf-8")

    assert main(["premiere-handoff", "approve", str(project), "--source-checkpoint", "3.5"]) == 0
    assert main(["premiere-handoff", "build", str(project)]) == 0
    approval_id = _load(project / handoff.APPROVAL_FILE)["approval_id"]
    folder = project / handoff.BUNDLE_ROOT / approval_id

    # One plan: the bundle XML is the same sequence prepare wrote.
    assert (folder / "roughcut.xml").read_bytes() == roughcut_bytes
    time_map = _load(folder / "time_map.json")
    assert [
        (s["source_in_frame"], s["source_out_frame"], s["output_start_frame"], s["output_end_frame"])
        for s in time_map["segments"]
    ] == [(0, 30, 0, 30), (60, 90, 30, 60), (96, 120, 60, 84)]
    missing = _load(folder / "missing_media.json")
    assert missing["status"] == "complete"
    expected = _load(folder / "expected_checks.json")
    assert [t["track"] for t in expected["track_order"]] == ["V1", "A1", "A2"]
    assert expected["mute_ranges"] == [{"track": "A2", "start_frame": 0, "end_frame": 84, "reason": "track_disabled"}]

    observation = project / "observation.json"
    observation.write_text(json.dumps(_observation_from_expected(folder)), encoding="utf-8")
    assert main(["premiere-handoff", "verify", str(project), "--observation", str(observation)]) == 0

    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
    assert roughcut_xml.read_bytes() == roughcut_bytes


# ---------------------------------------------------------------------------
# review fixes: bundle provenance, live source check, order-independent mute matching


def _hashes(folder: Path) -> dict[str, str]:
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())}


def test_bundle_from_another_approval_is_not_reused_or_verified(project):
    import shutil

    folder_b, _ = _bundle(project)
    approval_a = handoff.approve_plan(project)["approval"]["approval_id"]
    folder_a = project / handoff.BUNDLE_ROOT / approval_a
    shutil.copytree(folder_b, folder_a)
    before = _hashes(folder_a)
    with pytest.raises(handoff.HandoffError, match="생성 기록과 다릅니다"):
        handoff.build_bundle(project)
    assert _hashes(folder_a) == before

    observation = _observation_from_expected(folder_b)
    observation["approval_id"] = approval_a
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] == "invalid_observation"
    assert "묶음 기록이 없습니다" in report["problems"][0]


def test_built_bundle_replaced_by_another_approval_bundle_is_rejected(project):
    import shutil

    folder_b, _ = _bundle(project)
    folder_a, manifest_a = _bundle(project)
    observation = _observation_from_expected(folder_a)
    shutil.rmtree(folder_a)
    shutil.copytree(folder_b, folder_a)
    with pytest.raises(handoff.HandoffError, match="생성 기록과 다릅니다"):
        handoff.build_bundle(project)
    path = project / "observation.json"
    path.write_text(json.dumps(observation), encoding="utf-8")
    report = handoff.verify_observation(project, path)
    assert report["status"] == "invalid_observation"
    assert manifest_a["approval_id"] in report["problems"][0]


def test_consistently_rewritten_bundle_is_rejected_by_ledger_hash(project):
    folder, _ = _bundle(project)
    srt = folder / "roughcut_cut.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n바꿔치기\n", encoding="utf-8")
    manifest_path = folder / handoff.BUNDLE_MANIFEST
    manifest = _load(manifest_path)
    manifest["files"]["roughcut_cut.srt"] = {
        "sha256": hashlib.sha256(srt.read_bytes()).hexdigest(),
        "size_bytes": srt.stat().st_size,
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="원장에 기록된 생성 기록과 다릅니다"):
        handoff.build_bundle(project)
    with pytest.raises(handoff.HandoffError, match="원장에 기록된"):
        handoff.load_bundle(project, manifest["approval_id"])


def test_same_size_and_mtime_content_change_is_not_ready(project, capsys):
    import os

    source = Path(_load(project / "03_ANALYSIS" / "media_info.json")["path"])
    stat = source.stat()
    data = bytearray(source.read_bytes())
    data[0] ^= 0xFF
    source.write_bytes(bytes(data))
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert source.stat().st_size == stat.st_size and source.stat().st_mtime_ns == stat.st_mtime_ns
    assert main(["premiere-handoff", "approve", str(project)]) == 0
    assert main(["premiere-handoff", "build", str(project)]) == 2
    approval_id = _load(project / handoff.APPROVAL_FILE)["approval_id"]
    bundle = project / handoff.BUNDLE_ROOT / approval_id
    assert _load(bundle / handoff.BUNDLE_MANIFEST)["status"] == "needs_relink"
    assert _load(bundle / "missing_media.json")["entries"][0]["status"] == "changed"
    assert "인계 보류" in capsys.readouterr().out


@pytest.mark.parametrize("change", ["delete", "same_size_content"])
def test_reuse_rechecks_current_source_and_keeps_bundle(project, change, capsys):
    import os

    folder, manifest = _bundle(project)
    assert manifest["status"] == "ready"
    before = _hashes(folder)
    source = Path(_load(project / "03_ANALYSIS" / "media_info.json")["path"])
    if change == "delete":
        source.unlink()
    else:
        stat = source.stat()
        data = bytearray(source.read_bytes())
        data[-1] ^= 0xFF
        source.write_bytes(bytes(data))
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    result = handoff.build_bundle(project)
    assert result["reused"] is True
    assert result["status"] == "needs_relink"
    assert result["media_check"]["entries"][0]["status"] == ("missing" if change == "delete" else "changed")
    assert _load(project / handoff.MEDIA_CHECK_REPORT)["status"] == "missing_media"
    assert main(["premiere-handoff", "build", str(project)]) == 2
    assert "기존 묶음은 그대로 두었습니다" in capsys.readouterr().out
    assert _hashes(folder) == before


def _mute_expected(ranges):
    return {
        "tolerance_frames": 1,
        "checkpoints": [],
        "track_order": [{"track": "V1", "source": "video"}],
        "mute_ranges": [{"track": track, "start_frame": start, "end_frame": end, "reason": "clip_muted"} for track, start, end in ranges],
    }


def _mute_observation(ranges):
    return {
        "checkpoints": [],
        "track_order": [{"track": "V1", "source": "video"}],
        "mute_ranges": [{"track": track, "start_frame": start, "end_frame": end} for track, start, end in ranges],
    }


@pytest.mark.parametrize(
    ("expected", "observed", "passed"),
    [
        # A greedy first-fit pairs 0–1 with 1–2 and then cannot place 2–3.
        ([("A1", 0, 1), ("A1", 2, 3)], [("A1", 1, 2), ("A1", 0, 1)], True),
        ([("A1", 0, 1), ("A1", 2, 3), ("A2", 0, 84)], [("A2", 0, 85), ("A1", 1, 2), ("A1", 0, 1)], True),
        ([("A1", 0, 1), ("A1", 2, 3)], [("A1", 1, 2), ("A1", 1, 2)], True),
        ([("A1", 0, 1), ("A1", 4, 5)], [("A1", 1, 2), ("A1", 0, 1)], False),
        ([("A1", 0, 1), ("A1", 2, 3)], [("A2", 1, 2), ("A1", 0, 1)], False),
        ([("A1", 0, 1)], [("A1", 0, 1), ("A1", 0, 2)], False),
    ],
)
def test_mute_range_verdict_does_not_depend_on_array_order(expected, observed, passed):
    verdicts = set()
    for exp in (expected, list(reversed(expected))):
        for obs in (observed, list(reversed(observed))):
            comparison = handoff.compare_observation(_mute_expected(exp), _mute_observation(obs))
            verdicts.add(comparison["mute_ranges"]["passed"])
            assert comparison["passed"] is comparison["mute_ranges"]["passed"]
    assert verdicts == {passed}


# ---------------------------------------------------------------------------
# review fixes: serialized ledger updates, retry after a failed ledger write, subtitle TOCTOU


def test_approve_during_build_does_not_lose_issued_approval(project, monkeypatch):
    import threading
    import time

    approval_a = handoff.approve_plan(project)["approval"]["approval_id"]
    original_lock = handoff._ledger_lock
    main_thread = threading.current_thread()
    state = {"started": False, "approve_done": threading.Event(), "result": None}

    def run_approve():
        state["result"] = handoff.approve_plan(project)["approval"]["approval_id"]
        state["approve_done"].set()

    worker = threading.Thread(target=run_approve)

    from contextlib import contextmanager

    @contextmanager
    def interleaving_lock(root, timeout=None):
        with original_lock(root, timeout):
            if threading.current_thread() is main_thread and not state["started"]:
                # build holds the lock and is about to read-modify-write the
                # ledger; approve B starts now and must wait for it.
                state["started"] = True
                worker.start()
                assert not state["approve_done"].wait(0.3)
            yield

    monkeypatch.setattr(handoff, "_ledger_lock", interleaving_lock)
    result = handoff.build_bundle(project)
    worker.join(10)
    assert state["approve_done"].is_set()
    approval_b = state["result"]
    issued = _load(project / handoff.LEDGER_FILE)["issued"]
    assert {approval_a, approval_b} <= set(issued)
    assert issued[approval_a]["bundle"]["manifest_sha256"]
    assert result["folder"].name == approval_a
    # B is the current approval and was not lost from the ledger.
    assert handoff.build_bundle(project)["folder"].name == approval_b


def test_concurrent_approvals_all_stay_in_ledger(project):
    import threading

    results: list[str] = []
    errors: list[BaseException] = []

    def run():
        try:
            results.append(handoff.approve_plan(project)["approval"]["approval_id"])
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not errors
    assert set(results) <= set(_load(project / handoff.LEDGER_FILE)["issued"])
    assert len(results) == 6


def _fail_ledger_write_once(monkeypatch, state_to_fail: str):
    original = handoff._record_bundle_state
    calls = {"failed": False}

    def flaky(root, approval_id, manifest_sha256, state):
        if state == state_to_fail and not calls["failed"]:
            calls["failed"] = True
            raise OSError("일시적인 원장 쓰기 실패(테스트)")
        return original(root, approval_id, manifest_sha256, state)

    monkeypatch.setattr(handoff, "_record_bundle_state", flaky)
    return calls


def test_ledger_write_failure_right_after_publish_allows_retry(project, monkeypatch):
    approval_id = handoff.approve_plan(project)["approval"]["approval_id"]
    calls = _fail_ledger_write_once(monkeypatch, "published")
    first = handoff.build_bundle(project)
    assert calls["failed"] and first["reused"] is False
    entry = _load(project / handoff.LEDGER_FILE)["issued"][approval_id]["bundle"]
    assert entry["state"] == "pending"
    retry = handoff.build_bundle(project)
    assert retry["reused"] is True and retry["status"] == "ready"
    assert retry["manifest"] == first["manifest"]
    assert _load(project / handoff.LEDGER_FILE)["issued"][approval_id]["bundle"]["state"] == "published"
    observation = project / "observation.json"
    observation.write_text(json.dumps(_observation_from_expected(first["folder"])), encoding="utf-8")
    assert handoff.verify_observation(project, observation)["status"] == "verified"


def test_ledger_write_failure_before_publish_leaves_nothing_and_retry_builds(project, monkeypatch):
    approval_id = handoff.approve_plan(project)["approval"]["approval_id"]
    _fail_ledger_write_once(monkeypatch, "pending")
    with pytest.raises(OSError, match="일시적인"):
        handoff.build_bundle(project)
    bundle_root = project / handoff.BUNDLE_ROOT
    assert not (bundle_root / approval_id).exists()
    assert not [path for path in bundle_root.iterdir() if path.name.startswith(".")]
    retry = handoff.build_bundle(project)
    assert retry["reused"] is False and retry["status"] == "ready"


def test_rename_failure_after_pending_record_allows_retry(project, monkeypatch):
    approval_id = handoff.approve_plan(project)["approval"]["approval_id"]
    original_rename = handoff.os.rename
    calls = {"n": 0}

    def flaky_rename(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("일시적인 공개 실패(테스트)")
        return original_rename(src, dst)

    monkeypatch.setattr(handoff.os, "rename", flaky_rename)
    with pytest.raises(OSError, match="공개 실패"):
        handoff.build_bundle(project)
    assert not (project / handoff.BUNDLE_ROOT / approval_id).exists()
    retry = handoff.build_bundle(project)
    assert retry["reused"] is False
    assert _load(project / handoff.LEDGER_FILE)["issued"][approval_id]["bundle"]["state"] == "published"


def test_subtitle_swapped_after_approval_check_and_restored_never_reaches_output(project, monkeypatch):
    approval_id = handoff.approve_plan(project)["approval"]["approval_id"]
    subtitle = project / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
    original_bytes = subtitle.read_bytes()
    original_check = handoff.check_approval
    original_report = handoff._missing_media_report

    def check_then_swap(root):
        result = original_check(root)
        subtitle.write_text(ROUGHCUT_SRT.replace("둘째 문장", "끼어든 문장"), encoding="utf-8")
        return result

    def restore_then_report(xml_path, plan, root):
        subtitle.write_bytes(original_bytes)
        return original_report(xml_path, plan, root)

    monkeypatch.setattr(handoff, "check_approval", check_then_swap)
    monkeypatch.setattr(handoff, "_missing_media_report", restore_then_report)
    with pytest.raises(handoff.ApprovalProblem) as caught:
        handoff.build_bundle(project)
    assert caught.value.code == "APPROVAL_STALE"
    assert caught.value.changed_fields == ["input_fingerprint"]
    assert not (project / handoff.BUNDLE_ROOT / approval_id).exists()

    # With the original file in place the same approval builds, from the approved bytes.
    subtitle.write_bytes(original_bytes)
    monkeypatch.setattr(handoff, "check_approval", original_check)
    monkeypatch.setattr(handoff, "_missing_media_report", original_report)
    result = handoff.build_bundle(project)
    text = (result["folder"] / "roughcut_cut.srt").read_text(encoding="utf-8-sig")
    assert "끼어든 문장" not in text and "둘째 문장" in text


def test_subtitle_bytes_are_parsed_once_from_the_checked_copy(project, monkeypatch):
    handoff.approve_plan(project)
    subtitle = project / "07_TRANSCRIPTS" / "transcript_reviewed.srt"
    original_bytes = subtitle.read_bytes()
    real_read_bytes = Path.read_bytes

    def read_then_swap(self):
        data = real_read_bytes(self)
        if self == subtitle:
            # The file changes right after the single read; output must still
            # come from the checked bytes.
            subtitle.write_text(ROUGHCUT_SRT.replace("첫 문장", "끼어든 문장"), encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", read_then_swap)
    result = handoff.build_bundle(project)
    monkeypatch.setattr(Path, "read_bytes", real_read_bytes)
    text = (result["folder"] / "roughcut_cut.srt").read_text(encoding="utf-8-sig")
    assert "끼어든 문장" not in text and "첫 문장" in text
    # The live media check notices the changed file, so the run is not ready.
    assert result["status"] == "needs_relink"
    assert [e["status"] for e in result["media_check"]["entries"] if e["role"] == "subtitle_input"] == ["changed"]
    subtitle.write_bytes(original_bytes)
