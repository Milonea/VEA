"""R3 (AMO-13): client instructions versus automatic cuts.

Explicit preservation wins over silence removal, and contradictory
instructions or invalid time ranges block execution until reviewed.
"""

from __future__ import annotations

import json
from fractions import Fraction

import pytest

from vea.instruction_parser import BLOCKING_VALIDATION_STATUSES, blocking_edits, parse_instructions
from vea.models import EditDecision, FrameRate, InstructionSet
from vea.silence_split import analyze_caption_gaps, apply_instruction_guards
from vea.timeline import TimelineError, build_timeline, make_edit_map
from vea.validation import validate_project


def _summary(text: str, duration: int = 120) -> list[tuple[str, bool, str]]:
    result = parse_instructions(text, duration=duration)
    return [(edit.action, edit.preserve, edit.validation_status) for edit in result.edits]


# --- parser: explicit preservation ------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "00:00:10~00:00:20 삭제하지 말고 그대로 보존",
        "00:00:10~00:00:20 무음 포함 유지",
        "00:00:10~00:00:20 자르지 마세요",
        "00:00:10~00:00:20 컷 금지",
        "00:00:10~00:00:20 do not cut, preserve as is",
    ],
)
def test_negated_delete_and_preserve_words_become_protected_keep(text):
    assert _summary(text) == [("keep", True, "valid")]


def test_plain_keep_is_not_protected_from_automatic_cuts():
    assert _summary("00:00:10~00:00:20 유지") == [("keep", False, "valid")]


def test_delete_word_inside_another_noun_is_not_negated():
    # "삭제 마커" is not "삭제하지 마": the range stays a plain delete.
    assert _summary("00:00:10~00:00:20 삭제 마커 확인") == [("delete", False, "valid")]


# --- parser: conflicting instructions -----------------------------------------


def test_keep_and_delete_in_one_instruction_is_a_blocking_conflict():
    result = parse_instructions("00:00:10~00:00:20 유지하되 삭제", duration=120)
    edit = result.edits[0]
    assert (edit.action, edit.validation_status) == ("unknown", "conflict")
    assert blocking_edits(result.edits) == [edit]
    assert result.validation_status == "needs_review"
    assert any("의도를 확정할 수 없습니다" in issue for issue in result.issues)


def test_multi_range_line_reads_each_clause_verb_separately():
    assert _summary("00:00:10~00:00:20 유지, 00:00:30~00:00:40 삭제") == [
        ("keep", False, "valid"),
        ("delete", False, "valid"),
    ]
    # A shared leading verb still applies to every listed range.
    assert _summary("삭제: 00:00:10~00:00:20, 00:00:30~00:00:40") == [
        ("delete", False, "valid"),
        ("delete", False, "valid"),
    ]


def test_overlapping_keep_and_delete_ranges_conflict_even_when_not_adjacent():
    result = parse_instructions(
        "00:00:00~00:01:00 유지\n00:00:10~00:00:20 삭제\n00:00:30~00:00:40 삭제",
        duration=120,
    )
    assert [edit.validation_status for edit in result.edits] == ["conflict", "conflict", "conflict"]
    assert sum("서로 충돌" in issue for issue in result.issues) == 2


def test_preserve_versus_delete_overlap_names_the_preservation():
    result = parse_instructions("00:00:10~00:00:20 그대로 보존\n00:00:15~00:00:25 삭제", duration=120)
    assert [edit.validation_status for edit in result.edits] == ["conflict", "conflict"]
    assert any("보존 구간과 삭제 구간" in issue for issue in result.issues)


def test_cut_point_inside_preserved_range_conflicts():
    result = parse_instructions("00:00:10~00:00:20 그대로 보존\n00:00:15 여기서 컷", duration=120)
    assert [edit.validation_status for edit in result.edits] == ["conflict", "conflict"]
    outside = parse_instructions("00:00:10~00:00:20 그대로 보존\n00:00:30 여기서 컷", duration=120)
    assert blocking_edits(outside.edits) == []


def test_structured_preserve_action_field_and_conflict():
    result = parse_instructions(
        json.dumps(
            {
                "edits": [
                    {"source_in": 1, "source_out": 2, "action": "preserve"},
                    {"source_in": 3, "source_out": 4, "action": "keep", "preserve": True},
                    {"source_in": 5, "source_out": 6, "action": "delete", "preserve": "yes"},
                    {"source_in": 7, "source_out": 8, "action": "keep", "preserve": "maybe"},
                ]
            }
        ),
        duration=10,
    )
    assert [(edit.action, edit.preserve, edit.validation_status) for edit in result.edits] == [
        ("keep", True, "valid"),
        ("keep", True, "valid"),
        ("delete", False, "conflict"),
        ("keep", False, "conflict"),
    ]
    assert len(blocking_edits(result.edits)) == 2

    csv_result = parse_instructions("source_in,source_out,action,preserve\n1,2,keep,true\n", duration=10)
    assert csv_result.edits[0].preserve is True


@pytest.mark.parametrize(
    "text,status",
    [
        ("00:00:20~00:00:10 유지", "invalid"),
        ("00:01:50~00:02:10 유지", "out_of_range"),
        ("00:00:10~00:00:20 유지\n00:00:15~00:00:25 유지", "overlap"),
    ],
)
def test_invalid_time_ranges_are_blocking(text, status):
    result = parse_instructions(text, duration=120)
    assert status in BLOCKING_VALIDATION_STATUSES
    assert any(edit.validation_status == status for edit in blocking_edits(result.edits))


def test_preserve_round_trips_through_instruction_json():
    result = parse_instructions("00:00:10~00:00:20 그대로 보존", duration=120)
    restored = InstructionSet.from_dict(json.loads(json.dumps(result.to_dict())))
    assert restored.edits[0].preserve is True
    assert EditDecision.from_dict({"source_in": "1", "source_out": "2", "action": "keep"}).preserve is False


# --- timeline -----------------------------------------------------------------


def test_preserve_flag_reaches_edit_map_clips(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    fps = FrameRate.parse(30)
    result = parse_instructions(
        "00:00:01~00:00:02 유지\n00:00:03~00:00:05 그대로 보존", source_file=str(source), fps=fps, duration=10
    )
    edit_map = make_edit_map(build_timeline(result.edits, source, Fraction(10), fps), fps)
    assert [clip["preserve"] for clip in edit_map["clips"]] == [False, True]


def test_timeline_refuses_delete_or_cut_inside_preserved_range_even_if_marked_valid(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    fps = FrameRate.parse(30)
    keep = EditDecision(str(source), Fraction(1), Fraction(5), "keep", 1, preserve=True, validation_status="valid")
    delete = EditDecision(str(source), Fraction(2), Fraction(3), "delete", 2, validation_status="valid")
    with pytest.raises(TimelineError, match="보존 지시 1"):
        build_timeline([keep, delete], source, Fraction(10), fps)
    cut = EditDecision(str(source), Fraction(3), None, "cut_at", 2, validation_status="valid")
    with pytest.raises(TimelineError, match="컷 지점"):
        build_timeline([keep, cut], source, Fraction(10), fps)


# --- silence candidates -------------------------------------------------------


def _edit_map(*, preserve_second: bool = True) -> dict:
    return {
        "fps": {"numerator": 30, "denominator": 1},
        "duration_frames": 300,
        "clips": [
            {"source_file": "s.mkv", "source_in_frame": 0, "source_out_frame": 150, "timeline_start_frame": 0,
             "timeline_end_frame": 150, "ordering": 1, "preserve": False},
            {"source_file": "s.mkv", "source_in_frame": 300, "source_out_frame": 450, "timeline_start_frame": 150,
             "timeline_end_frame": 300, "ordering": 2, "preserve": preserve_second},
        ],
    }


def _analysis(edit_map: dict) -> dict:
    cues = [
        {"start": 0, "end": 1, "text": "하나"},
        {"start": 3, "end": 4, "text": "둘"},  # gap 1–3 s: inside plain clip 1
        {"start": 6, "end": 7, "text": "셋"},  # gap 4–6 s: crosses into preserved clip 2
        {"start": 9, "end": 10, "text": "넷"},  # gap 7–9 s: inside preserved clip 2
    ]
    return analyze_caption_gaps(cues, fps=Fraction(30), sequence_duration_seconds=Fraction(10), edit_map=edit_map)


def _instructions(*, preserve: bool = True, status: str = "valid", preserve_first: bool = False) -> dict:
    return {
        "edits": [
            {"ordering": 1, "action": "keep", "source_in": "0", "source_out": "5", "preserve": preserve_first,
             "validation_status": "valid"},
            {"ordering": 2, "action": "keep", "source_in": "10", "source_out": "15", "preserve": preserve,
             "validation_status": status},
        ]
    }


def test_preserved_clip_wins_over_silence_split_candidates():
    edit_map = _edit_map()
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=_instructions())
    assert analysis["blocked"] is False
    assert [item["candidate_id"] for item in analysis["candidates"]] == ["SILENCE_001"]
    assert analysis["candidate_count"] == 1
    protected = analysis["protected_candidates"]
    assert [item["candidate_id"] for item in protected] == ["SILENCE_002", "SILENCE_003"]
    assert all(item["validation_status"] == "protected_by_instruction" for item in protected)
    assert all(item["split_api_required"] is False and item["protected_by_orderings"] == [2] for item in protected)
    assert any(issue["code"] == "instruction_preserve_applied" for issue in analysis["issues"])


def test_no_preservation_leaves_candidates_unchanged():
    edit_map = _edit_map(preserve_second=False)
    analysis = apply_instruction_guards(
        _analysis(edit_map), edit_map=edit_map, instructions=_instructions(preserve=False)
    )
    assert analysis["candidate_count"] == 3
    assert analysis["protected_candidates"] == []


def test_unresolved_instruction_conflict_blocks_silence_plan():
    edit_map = _edit_map()
    analysis = apply_instruction_guards(
        _analysis(edit_map), edit_map=edit_map, instructions=_instructions(status="conflict")
    )
    assert analysis["blocked"] is True and analysis["candidates"] == []
    assert analysis["issues"][-1]["code"] == "instruction_conflict_unresolved"


def test_stale_edit_map_without_preserve_flags_blocks_silence_plan():
    stale = _edit_map(preserve_second=False)
    for clip in stale["clips"]:
        del clip["preserve"]
    analysis = apply_instruction_guards(_analysis(stale), edit_map=stale, instructions=_instructions())
    assert analysis["blocked"] is True
    assert analysis["issues"][-1]["code"] == "preserve_ranges_missing_from_edit_map"


# --- project validation ---------------------------------------------------------


def test_validate_project_reports_blocking_instruction_conflicts(tmp_path):
    (tmp_path / "03_ANALYSIS").mkdir()
    parsed = parse_instructions("00:00:10~00:00:20 그대로 보존\n00:00:15~00:00:25 삭제", duration=120)
    (tmp_path / "03_ANALYSIS" / "instructions.json").write_text(json.dumps(parsed.to_dict()), encoding="utf-8")
    codes = {issue.code for issue in validate_project(tmp_path)}
    assert "instruction_conflict" in codes


# --- review follow-ups (PR #34 HOLD items) ----------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "00:00:10~00:00:20 유지\n00:00:10~00:00:20 보존",
        "00:00:10~00:00:20 보존\n00:00:10~00:00:20 유지",
    ],
)
def test_duplicate_plain_keep_does_not_hide_explicit_preservation(tmp_path, text):
    source = tmp_path / "source.mkv"
    source.touch()
    fps = FrameRate.parse(30)
    result = parse_instructions(text, source_file=str(source), fps=fps, duration=60)
    assert [edit.validation_status for edit in result.edits] == ["valid", "duplicate"]
    assert result.edits[0].preserve is True
    assert blocking_edits(result.edits) == []
    clips = build_timeline(result.edits, source, Fraction(60), fps)
    assert [clip.preserve for clip in clips] == [True]


def test_duplicate_range_with_different_padding_is_blocking():
    result = parse_instructions("00:00:10~00:00:20 유지\n00:00:10~00:00:20 보존, 앞뒤 1초 여유", duration=60)
    assert [edit.validation_status for edit in result.edits] == ["overlap", "overlap"]


def test_edit_map_preserving_only_some_instruction_ranges_blocks_plan():
    edit_map = _edit_map()
    edit_map["clips"][0]["preserve"] = False  # instruction 1 preserved, clip 1 not
    instructions = _instructions(preserve_first=True)
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=instructions)
    assert analysis["blocked"] is True and analysis["candidates"] == []
    assert analysis["issues"][-1]["code"] == "preserve_ranges_mismatch_edit_map"
    assert "지시 1 누락" in analysis["issues"][-1]["message"]


def test_edit_map_preserve_clip_with_different_source_range_blocks_plan():
    edit_map = _edit_map()
    # Same length as the sequence span, but shifted from the instruction's
    # 10–15 s (frames 300–450).
    edit_map["clips"][1]["source_in_frame"] = 270
    edit_map["clips"][1]["source_out_frame"] = 420
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=_instructions())
    assert analysis["blocked"] is True
    assert analysis["issues"][-1]["code"] == "preserve_ranges_mismatch_edit_map"


def test_edit_map_preserve_clip_without_instruction_blocks_plan():
    edit_map = _edit_map()
    edit_map["clips"][0]["preserve"] = True
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=_instructions())
    assert analysis["blocked"] is True
    assert "클립 1에 대응 지시 없음" in analysis["issues"][-1]["message"]


@pytest.mark.parametrize(
    "bad_row",
    [
        {"source_in": 3, "source_out": "bad", "action": "preserve"},
        {"source_in": 3, "action": "preserve"},
        {"source_in": "??", "source_out": 4, "action": "keep"},
        {"source_in": 3, "source_out": 4, "action": "boss_fight"},
    ],
)
def test_unreadable_or_incomplete_structured_rows_block_with_valid_rows_present(bad_row):
    result = parse_instructions(
        json.dumps({"edits": [{"source_in": 1, "source_out": 2, "action": "keep"}, bad_row]}),
        duration=10,
    )
    assert result.edits[0].validation_status == "valid"
    blocked = blocking_edits(result.edits)
    assert len(blocked) == 1 and blocked[0].validation_status == "invalid"
    assert result.validation_status == "needs_review"


def test_cut_point_on_same_line_as_preserved_range_conflicts():
    result = parse_instructions("00:00:10~00:00:20 보존, 00:00:15 여기서 컷", duration=60)
    assert [(edit.action, edit.validation_status) for edit in result.edits] == [
        ("keep", "conflict"),
        ("cut_at", "conflict"),
    ]
    assert result.edits[1].source_in == 15
    assert any("보존 지시 1의 구간 안" in issue for issue in result.issues)


def test_cut_point_on_same_line_outside_range_is_kept_as_its_own_instruction():
    result = parse_instructions("00:00:10~00:00:20 유지, 00:00:30 여기서 컷", duration=60)
    assert [(edit.action, edit.validation_status) for edit in result.edits] == [
        ("keep", "valid"),
        ("cut_at", "valid"),
    ]
    # A stray reference timecode without a cut verb is still ignored.
    plain = parse_instructions("00:00:10~00:00:20 유지 (참고 00:00:30)", duration=60)
    assert [edit.action for edit in plain.edits] == ["keep"]


# --- review follow-ups, round 2 ------------------------------------------------


def test_preserved_clip_with_shortened_sequence_span_blocks_plan():
    edit_map = _edit_map()
    instructions = {
        "edits": [
            {"ordering": 1, "action": "keep", "source_in": "0", "source_out": "5", "validation_status": "valid"},
            {"ordering": 2, "action": "keep", "source_in": "3", "source_out": "5", "preserve": True,
             "validation_status": "valid"},
        ]
    }
    # Source span 90–150 matches the instruction, but the sequence end was
    # cut from 150 to 110, so the 120–130 candidate would escape the guard.
    edit_map["clips"] = [
        {"source_file": "s.mkv", "source_in_frame": 0, "source_out_frame": 90, "timeline_start_frame": 0,
         "timeline_end_frame": 90, "ordering": 1, "preserve": False},
        {"source_file": "s.mkv", "source_in_frame": 90, "source_out_frame": 150, "timeline_start_frame": 90,
         "timeline_end_frame": 110, "ordering": 2, "preserve": True},
    ]
    cues = [{"start": 0, "end": 4, "text": "하나"}, {"start": Fraction(13, 3), "end": 5, "text": "둘"}]
    analysis = analyze_caption_gaps(cues, fps=Fraction(30), min_gap_seconds=Fraction(1, 10),
                                    sequence_duration_seconds=Fraction(5), edit_map=edit_map)
    assert any(item["start_frame"] == 120 and item["end_frame"] == 130 for item in analysis["candidates"])
    analysis = apply_instruction_guards(analysis, edit_map=edit_map, instructions=instructions)
    assert analysis["blocked"] is True and analysis["candidates"] == []
    assert analysis["issues"][-1]["code"] == "preserved_clip_range_mismatch"


@pytest.mark.parametrize("field,value", [("source_in_frame", 450), ("timeline_end_frame", 150), ("timeline_start_frame", -1)])
def test_preserved_clip_with_empty_or_inverted_range_blocks_plan(field, value):
    edit_map = _edit_map()
    edit_map["clips"][1][field] = value
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=_instructions())
    assert analysis["blocked"] is True and analysis["candidates"] == []


@pytest.mark.parametrize("missing", [None, ""])
def test_preserved_clip_without_source_file_blocks_named_instruction(missing):
    edit_map = _edit_map()
    edit_map["clips"][1]["source_file"] = missing
    instructions = _instructions()
    for edit in instructions["edits"]:
        edit["source_file"] = "s.mkv"
    analysis = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=instructions)
    assert analysis["blocked"] is True and analysis["candidates"] == []
    assert analysis["issues"][-1]["code"] == "preserve_ranges_mismatch_edit_map"

    # Control: the same clip with its source restored is accepted.
    edit_map["clips"][1]["source_file"] = "s.mkv"
    accepted = apply_instruction_guards(_analysis(edit_map), edit_map=edit_map, instructions=instructions)
    assert accepted["blocked"] is False
