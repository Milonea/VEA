"""R4 client (channel) profiles: storage, versions, clone, diff and parsing."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest

from vea import client_profile as profiles
from vea.cli import main
from vea.instruction_parser import blocking_edits, parse_instructions
from vea.models import FrameRate

SIGNATURE = "a" * 64
FIXED_TIME = "2026-12-18T00:00:00+00:00"


def _settings(**overrides):
    settings = {
        "glossary": {"terms": ["블루 아카이브"], "corrections": [{"before": "블루아카", "after": "블루 아카이브"}]},
        "audio_track_rule": {
            "track_signature": SIGNATURE,
            "transcribe_stream_indexes": [1],
            "output_stream_indexes": [1, 2],
        },
        "silence": {"min_silence_gap_seconds": 1.2, "subtitle_tail_seconds": "0.3"},
        "cut_padding": {"before_seconds": "0.25", "after_seconds": 0.5},
        "recipe": {"recipe_id": "intro-outro", "recipe_version": "2"},
    }
    settings.update(overrides)
    return settings


def test_create_normalizes_settings_and_hashes_content(tmp_path):
    record = profiles.create_profile(tmp_path, "channel-a", _settings(), created_at=FIXED_TIME)
    assert record["version"] == 1
    assert record["settings"]["silence"] == {"min_silence_gap_seconds": "1.2", "subtitle_tail_seconds": "0.3"}
    assert record["settings"]["cut_padding"] == {"before_seconds": "0.25", "after_seconds": "0.5"}
    assert record["settings"]["glossary"]["corrections"][0]["rule"] == "블루아카 → 블루 아카이브"
    stored = json.loads((tmp_path / "channel-a" / "v0001.json").read_text(encoding="utf-8"))
    assert stored == record
    assert profiles.load_profile(tmp_path, "channel-a") == record
    # Same effective settings in another spelling hash the same.
    same = profiles.normalize_settings(_settings(silence={"min_silence_gap_seconds": "1.20", "subtitle_tail_seconds": 0.3}))
    assert profiles.settings_hash(same) == record["content_hash"]


def test_missing_sections_take_defaults(tmp_path):
    record = profiles.create_profile(tmp_path, "blank", {})
    assert record["settings"] == profiles.normalize_settings(profiles.DEFAULT_SETTINGS)
    assert record["settings"]["audio_track_rule"] is None


def test_update_writes_new_version_and_keeps_old_ones(tmp_path):
    first = profiles.create_profile(tmp_path, "channel-a", _settings())
    second = profiles.update_profile(tmp_path, "channel-a", {"cut_padding": {"after_seconds": "1"}}, note="여백 늘림")
    assert second["version"] == 2
    assert second["parent"] == profiles.identity(first)
    # Partial section update keeps the other key.
    assert second["settings"]["cut_padding"] == {"before_seconds": "0.25", "after_seconds": "1"}
    assert profiles.load_profile(tmp_path, "channel-a@1") == first
    assert profiles.load_profile(tmp_path, "channel-a")["version"] == 2
    assert [item["version"] for item in profiles.history(tmp_path, "channel-a")] == [1, 2]
    with pytest.raises(profiles.ClientProfileError, match="설정이 같아"):
        profiles.update_profile(tmp_path, "channel-a", {"cut_padding": {"after_seconds": "1.0"}})


def test_existing_profile_and_version_are_never_overwritten(tmp_path):
    profiles.create_profile(tmp_path, "channel-a", _settings())
    before = (tmp_path / "channel-a" / "v0001.json").read_bytes()
    with pytest.raises(profiles.ClientProfileError, match="이미 있는 프로필"):
        profiles.create_profile(tmp_path, "channel-a", {})
    record = profiles.load_profile(tmp_path, "channel-a")
    with pytest.raises(profiles.ClientProfileError, match="덮어쓰지 않습니다"):
        profiles._write_new_version(tmp_path, record)
    assert (tmp_path / "channel-a" / "v0001.json").read_bytes() == before


def test_clone_copies_settings_and_records_origin(tmp_path):
    source = profiles.create_profile(tmp_path, "channel-a", _settings())
    profiles.update_profile(tmp_path, "channel-a", {"silence": {"min_silence_gap_seconds": "2"}})
    clone = profiles.clone_profile(tmp_path, "channel-a@1", "channel-b")
    assert clone["version"] == 1
    assert clone["settings"] == source["settings"]
    assert clone["content_hash"] == source["content_hash"]
    assert clone["cloned_from"] == profiles.identity(source)
    # Changing the clone never changes the source.
    profiles.update_profile(tmp_path, "channel-b", {"glossary": {"terms": [], "corrections": []}})
    assert profiles.load_profile(tmp_path, "channel-a@1") == source
    with pytest.raises(profiles.ClientProfileError, match="이미 있는 프로필"):
        profiles.clone_profile(tmp_path, "channel-a", "channel-b")


def test_tampered_version_is_rejected(tmp_path):
    profiles.create_profile(tmp_path, "channel-a", _settings())
    path = tmp_path / "channel-a" / "v0001.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["settings"]["cut_padding"]["after_seconds"] = "9"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(profiles.ClientProfileError, match="해시"):
        profiles.load_profile(tmp_path, "channel-a")


def test_renamed_version_file_is_rejected(tmp_path):
    profiles.create_profile(tmp_path, "channel-a", _settings())
    (tmp_path / "channel-a" / "v0001.json").rename(tmp_path / "channel-a" / "v0002.json")
    with pytest.raises(profiles.ClientProfileError, match="파일 이름"):
        profiles.load_profile(tmp_path, "channel-a")


@pytest.mark.parametrize(
    "settings,message",
    [
        ({"cut_padding": {"before_seconds": "-0.1"}}, "0 이상"),
        ({"cut_padding": {"before_seconds": True}}, "초 단위"),
        ({"cut_padding": {"after_seconds": "nan"}}, "유한한"),
        ({"silence": {"min_silence_gap_seconds": 0}}, "0보다 커야"),
        ({"silence": {"min_silence_gap_seconds": "abc"}}, "초 단위"),
        ({"audio_track_rule": {"track_signature": "short", "transcribe_stream_indexes": [1]}}, "SHA-256"),
        ({"audio_track_rule": {"track_signature": SIGNATURE}}, "하나 이상"),
        ({"audio_track_rule": {"track_signature": SIGNATURE, "transcribe_stream_indexes": [1, 1]}}, "중복"),
        ({"audio_track_rule": {"track_signature": SIGNATURE, "transcribe_stream_indexes": [True]}}, "정수"),
        ({"glossary": {"terms": [""]}}, "비어 있지 않은"),
        ({"recipe": {"recipe_id": "x"}}, "recipe_version"),
        ({"unknown": 1}, "지원하지 않는 키"),
        ({"silence": {"min_gap": 1}}, "지원하지 않는 키"),
    ],
)
def test_invalid_settings_are_rejected(settings, message):
    with pytest.raises(profiles.ClientProfileError, match=message):
        profiles.normalize_settings(settings)


@pytest.mark.parametrize("ref", ["Channel", "", "-a", "a/b", "a@0", "a@x", "../a"])
def test_invalid_profile_refs_are_rejected(ref):
    with pytest.raises(profiles.ClientProfileError):
        profiles.parse_ref(ref)


def test_diff_lists_changed_keys_only():
    left = profiles.normalize_settings(_settings())
    right = profiles.normalize_settings(_settings(cut_padding={"before_seconds": "0.25", "after_seconds": "0"}))
    assert profiles.diff_settings(left, right) == [{"key": "cut_padding.after_seconds", "left": "0.5", "right": "0"}]
    assert profiles.diff_settings(left, left) == []


def test_store_dir_follows_config_then_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("VEA_CLIENT_PROFILE_DIR", str(tmp_path / "env"))
    assert profiles.default_store_dir({}) == tmp_path / "env"
    assert profiles.default_store_dir({"client_profiles": {"store_dir": str(tmp_path / "cfg")}}) == tmp_path / "cfg"
    monkeypatch.delenv("VEA_CLIENT_PROFILE_DIR")
    assert profiles.default_store_dir({}).name == "client_profiles"


def test_project_snapshot_counts_only_when_request_points_at_it(tmp_path):
    record = profiles.create_profile(tmp_path / "store", "channel-a", _settings())
    project = tmp_path / "project"
    (project / "02_INSTRUCTIONS").mkdir(parents=True)
    pointer = profiles.write_project_snapshot(project, record)
    request = project / "02_INSTRUCTIONS" / "request.json"
    request.write_text(json.dumps({"source": "x"}), encoding="utf-8")
    assert profiles.active_project_profile(project) is None
    request.write_text(json.dumps({"client_profile": pointer}), encoding="utf-8")
    assert profiles.active_project_profile(project) == record
    glossary = profiles.project_glossary_path(project, record)
    assert json.loads(glossary.read_text(encoding="utf-8")) == record["settings"]["glossary"]
    request.write_text(json.dumps({"client_profile": {**pointer, "version": 2}}), encoding="utf-8")
    with pytest.raises(profiles.ClientProfileError, match="request.json 기록과 다릅니다"):
        profiles.active_project_profile(project)


# --- default padding in the instruction parser ------------------------------

FPS = FrameRate.parse(30)


def _parse(text: str, padding=(Fraction(1, 2), Fraction(1, 2)), duration=Fraction(60)):
    return parse_instructions(text, source_file="src.mp4", fps=FPS, duration=duration, default_padding=padding)


def _ranges(result):
    return [
        (edit.action, edit.source_in - edit.padding_before, edit.source_out + edit.padding_after, edit.padding_source)
        for edit in result.edits
        if edit.source_out is not None
    ]


def test_default_padding_applies_to_keep_ranges_and_clamps_to_source():
    result = _parse("00:00:00~00:00:05 유지\n00:00:20~00:00:30 유지\n00:00:58~00:01:00 유지")
    assert not blocking_edits(result.edits)
    assert _ranges(result) == [
        ("keep", Fraction(0), Fraction(11, 2), "client_profile"),
        ("keep", Fraction(39, 2), Fraction(61, 2), "client_profile"),
        ("keep", Fraction(115, 2), Fraction(60), "client_profile"),
    ]
    assert result.edits[0].to_dict()["padding_source"] == "client_profile"


def test_default_padding_shares_gap_between_keeps_and_never_creates_overlap():
    result = _parse("00:00:00~00:00:10 유지\n00:00:10~00:00:20 유지\n00:00:20.5~00:00:30 유지")
    assert not blocking_edits(result.edits)
    assert _ranges(result) == [
        ("keep", Fraction(0), Fraction(10), "client_profile"),
        ("keep", Fraction(10), Fraction(81, 4), "client_profile"),
        ("keep", Fraction(81, 4), Fraction(61, 2), "client_profile"),
    ]


def test_default_padding_stops_at_delete_ranges_and_cut_points():
    result = _parse("00:00:10~00:00:20 유지\n00:00:20.2~00:00:25 삭제\n00:00:09.9 여기서 컷")
    assert not blocking_edits(result.edits)
    keep = result.edits[0]
    assert keep.padding_before == Fraction(1, 10)
    assert keep.padding_after == Fraction(1, 5)
    delete = result.edits[1]
    assert (delete.padding_before, delete.padding_after, delete.padding_source) == (0, 0, "instruction")


def test_explicit_instruction_padding_wins_over_profile_default():
    result = _parse("00:00:10~00:00:20 유지 앞뒤 2초 여유\n00:00:30~00:00:40 유지")
    assert (result.edits[0].padding_before, result.edits[0].padding_after) == (2, 2)
    assert result.edits[0].padding_source == "instruction"
    assert result.edits[1].padding_source == "client_profile"
    structured = _parse(json.dumps({"edits": [{"action": "keep", "source_in": 10, "source_out": 20, "padding_after_seconds": 0}]}))
    assert (structured.edits[0].padding_before, structured.edits[0].padding_after) == (0, 0)


def test_explicit_out_of_range_padding_is_still_blocked():
    result = _parse("00:00:00~00:00:10 유지 앞 1초 여유")
    assert [edit.validation_status for edit in result.edits] == ["out_of_range"]


def test_without_profile_padding_parse_output_is_unchanged():
    text = "00:00:00~00:00:05 유지\n00:00:20~00:00:30 유지"
    plain = parse_instructions(text, source_file="src.mp4", fps=FPS, duration=Fraction(60))
    zero = _parse(text, padding=(Fraction(0), Fraction(0)))
    assert plain.to_dict() == zero.to_dict()
    assert all("padding_source" not in edit for edit in plain.to_dict()["edits"])


def test_default_padding_is_deterministic():
    text = "00:00:03~00:00:08 유지\n00:00:01~00:00:02 유지\n00:00:09~00:00:12 유지"
    first = _parse(text).to_dict()
    for _ in range(5):
        assert _parse(text).to_dict() == first
    # Order of output follows the instruction ordering, not the padding.
    assert [edit["ordering"] for edit in first["edits"]] == [1, 2, 3]


# --- CLI --------------------------------------------------------------------


def test_cli_create_update_clone_diff_and_history(tmp_path, capsys):
    store = tmp_path / "store"
    glossary = tmp_path / "glossary.txt"
    glossary.write_text("블루 아카이브\n블루아카\t블루 아카이브\n", encoding="utf-8")
    assert main(["client-profile", "create", "channel-a", "--store", str(store), "--glossary", str(glossary), "--min-gap", "1.5", "--padding-before", "0.2"]) == 0
    assert main(["client-profile", "update", "channel-a", "--store", str(store), "--padding-after", "0.4", "--note", "뒤 여백"]) == 0
    assert main(["client-profile", "clone", "channel-a@1", "channel-b", "--store", str(store)]) == 0
    assert main(["client-profile", "update", "channel-b", "--store", str(store), "--clear-glossary", "--subtitle-tail", "0.2"]) == 0
    capsys.readouterr()
    assert main(["client-profile", "diff", "channel-a@2", "channel-b", "--store", str(store), "--json"]) == 0
    diff = json.loads(capsys.readouterr().out)
    assert {item["key"] for item in diff["differences"]} == {
        "cut_padding.after_seconds",
        "glossary.corrections",
        "glossary.terms",
        "silence.subtitle_tail_seconds",
    }
    assert main(["client-profile", "list", "--store", str(store), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"latest_version": 2, "profile_id": "channel-a", "versions": [1, 2]},
        {"latest_version": 2, "profile_id": "channel-b", "versions": [1, 2]},
    ]
    assert main(["client-profile", "show", "channel-a@1", "--store", str(store), "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["settings"]["glossary"]["terms"] == ["블루 아카이브"]
    assert shown["settings"]["silence"]["min_silence_gap_seconds"] == "1.5"
    assert main(["client-profile", "history", "channel-a", "--store", str(store)]) == 0
    assert "channel-a@2" in capsys.readouterr().out


def test_cli_update_without_changes_is_an_error(tmp_path):
    store = tmp_path / "store"
    assert main(["client-profile", "create", "channel-a", "--store", str(store)]) == 0
    assert main(["client-profile", "update", "channel-a", "--store", str(store)]) != 0
    assert sorted(path.name for path in (store / "channel-a").iterdir()) == ["v0001.json"]


def test_track_rule_from_project_requires_reviewed_selection(tmp_path):
    project = tmp_path / "project"
    (project / "03_ANALYSIS").mkdir(parents=True)
    with pytest.raises(profiles.ClientProfileError, match="select-audio"):
        profiles.track_rule_from_project(project)
    streams = [{"global_index": 1, "audio_ordinal": 0, "codec": "pcm_s16le", "channels": 1, "title": "Mic"}]
    (project / "03_ANALYSIS" / "tracks.json").write_text(json.dumps({"audio_streams": streams}), encoding="utf-8")
    selection = {
        "track_signature": profiles.canonical_hash(streams),
        "transcribe_global_stream_indexes": [1],
        "output_global_stream_indexes": [1],
    }
    (project / "03_ANALYSIS" / "voice_selection.json").write_text(json.dumps(selection), encoding="utf-8")
    rule = profiles.track_rule_from_project(project)
    assert rule["track_signature"] == profiles.canonical_hash(streams)
    assert rule["transcribe_stream_indexes"] == [1]
    assert rule["track_layout"][0]["title"] == "Mic"


# --- later commands read only the project snapshot --------------------------


def _activate(project: Path, record: dict) -> None:
    (project / "02_INSTRUCTIONS").mkdir(parents=True, exist_ok=True)
    pointer = profiles.write_project_snapshot(project, record)
    request = project / "02_INSTRUCTIONS" / "request.json"
    data = json.loads(request.read_text(encoding="utf-8")) if request.is_file() else {}
    data["client_profile"] = pointer
    request.write_text(json.dumps(data), encoding="utf-8")


def _silence_plan(project: Path) -> dict:
    return json.loads((project / "10_REPORTS" / "silence_split_plan.json").read_text(encoding="utf-8"))


def test_silence_split_uses_project_profile_thresholds_and_switches_without_leak(tmp_path):
    from test_silence_split_cli import _project, _run

    store = tmp_path / "store"
    strict = profiles.create_profile(store, "channel-a", {"silence": {"min_silence_gap_seconds": "1.5"}})
    loose = profiles.create_profile(store, "channel-b", {"silence": {"min_silence_gap_seconds": "0.9"}})
    project, _, _ = _project(tmp_path)

    _activate(project, strict)
    assert _run(project) == 0
    first_a = _silence_plan(project)
    assert first_a["analysis"]["candidate_count"] == 0
    assert first_a["settings"]["min_silence_gap_seconds"] == 1.5

    _activate(project, loose)
    with pytest.raises(FileExistsError):
        _run(project)  # A profile change invalidates the cached plan.
    assert _run(project, "--overwrite") == 0
    assert _silence_plan(project)["analysis"]["candidate_count"] == 1
    assert _silence_plan(project)["settings"]["min_silence_gap_seconds"] == 0.9

    _activate(project, strict)
    assert _run(project, "--overwrite") == 0
    second_a = _silence_plan(project)
    assert second_a["analysis"] == first_a["analysis"]
    assert second_a["settings"] == first_a["settings"]
    # An explicit command option still wins over the profile.
    assert _run(project, "--overwrite", "--min-gap", "0.9") == 0
    assert _silence_plan(project)["analysis"]["candidate_count"] == 1


def test_transcribe_uses_profile_glossary_unless_explicit(tmp_path, monkeypatch):
    from vea import cli

    store = tmp_path / "store"
    with_glossary = profiles.create_profile(store, "channel-a", _settings())
    without_glossary = profiles.create_profile(store, "channel-b", {})
    project = tmp_path / "project"
    captured: list = []

    class Stop(Exception):
        pass

    def fake_resolve(_config, overrides, **_kwargs):
        captured.append(overrides["glossary_file"])
        raise Stop

    monkeypatch.setattr(cli, "resolve_transcription_settings", fake_resolve)

    def run(*extra: str) -> None:
        args = cli.build_parser().parse_args(["transcribe", str(project), *extra])
        with pytest.raises(Stop):
            args.handler(args)

    _activate(project, with_glossary)
    run()
    glossary_path = Path(captured[-1])
    assert glossary_path == project / profiles.PROJECT_GLOSSARY
    assert json.loads(glossary_path.read_text(encoding="utf-8")) == with_glossary["settings"]["glossary"]
    run("--glossary", "explicit.txt")
    assert captured[-1] == "explicit.txt"
    _activate(project, without_glossary)
    run()
    assert captured[-1] is None  # B has no glossary: A's file is not reused.
    _activate(project, with_glossary)
    run()
    assert Path(captured[-1]) == glossary_path


def test_default_padding_keeps_r3_duplicate_preserve_with_explicit_zero_padding():
    """R4 review: "유지 앞뒤 0초" + "보존" on the same range stays a merged preserve under a profile."""
    text = "00:00:01~00:00:02 유지 앞뒤 0초\n00:00:01~00:00:02 보존"
    plain = parse_instructions(text, source_file="src.mp4", fps=FPS, duration=Fraction(60))
    profiled = _parse(text, padding=(Fraction(1, 5), Fraction(1, 5)))
    assert not blocking_edits(plain.edits)
    assert not blocking_edits(profiled.edits)
    assert profiled.to_dict() == plain.to_dict()
    first = profiled.edits[0]
    assert (first.padding_before, first.padding_after, first.preserve) == (0, 0, True)
    assert [edit.validation_status for edit in profiled.edits] == ["valid", "duplicate"]


def test_default_padding_still_blocks_conflicting_explicit_duplicate_padding():
    text = "00:00:01~00:00:02 유지 앞뒤 0초\n00:00:01~00:00:02 유지 앞뒤 0.5초\n00:00:01~00:00:02 보존"
    plain = parse_instructions(text, source_file="src.mp4", fps=FPS, duration=Fraction(60))
    profiled = _parse(text, padding=(Fraction(1, 5), Fraction(1, 5)))
    assert [edit.validation_status for edit in plain.edits][:2] == ["overlap", "overlap"]
    assert [edit.validation_status for edit in profiled.edits][:2] == ["overlap", "overlap"]
    assert blocking_edits(profiled.edits)
