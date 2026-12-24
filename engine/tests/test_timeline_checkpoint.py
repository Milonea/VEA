import json
import os
from fractions import Fraction
from types import SimpleNamespace

import pytest

from vea import checkpoint
from vea.checkpoint import Checkpoint, atomic_write_text, canonical_hash, file_fingerprint
from vea.instruction_parser import parse_instructions
from vea.models import FrameRate
from vea.timecode import seconds_to_frames
from vea.timeline import TimelineError, build_timeline


def test_timeline_preserves_order_and_uses_integer_frames(tmp_path):
    source = tmp_path / "원본 파일.mkv"
    source.touch()
    parsed = parse_instructions(
        "00:00:02~00:00:03 유지\n00:00:00~00:00:01 유지",
        source_file=str(source),
        fps=FrameRate.parse("30000/1001"),
        duration=10,
    )
    clips = build_timeline(parsed.edits, source, Fraction(10), FrameRate.parse("30000/1001"))
    assert [clip.ordering for clip in clips] == [1, 2]
    assert [clip.timeline_start_frame for clip in clips] == [0, 30]
    assert clips[0].source_in_frame == seconds_to_frames(Fraction(2), FrameRate.parse("30000/1001"))


def test_explicit_reorder_controls_timeline_sequence(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    parsed = parse_instructions(
        '{"edits":['
        '{"source_in":"00:00:05","source_out":"00:00:06","action":"keep","ordering":2,"label":"second"},'
        '{"source_in":"00:00:01","source_out":"00:00:02","action":"keep","ordering":1,"label":"first"}'
        ']}',
        source_file=str(source),
        duration=10,
    )
    clips = build_timeline(parsed.edits, source, Fraction(10), FrameRate.parse(30))
    assert [clip.label for clip in clips] == ["first", "second"]
    assert [clip.timeline_start_frame for clip in clips] == [0, 30]


def test_ambiguous_overlapping_ranges_are_skipped_while_clear_ranges_continue(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    parsed = parse_instructions(
        "00:00:01~00:00:04 유지\n00:00:03~00:00:05 유지\n00:00:07~00:00:08 유지",
        source_file=str(source),
        duration=10,
    )
    clips = build_timeline(parsed.edits, source, Fraction(10), FrameRate.parse(30))
    assert len(clips) == 1
    assert clips[0].source_in_seconds == 7


def test_delete_ranges_build_complement(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    parsed = parse_instructions(
        '{"edits":[{"source_in":"00:00:02","source_out":"00:00:04","action":"delete"}]}',
        source_file=str(source),
        duration=10,
    )
    clips = build_timeline(parsed.edits, source, Fraction(10), FrameRate.parse(30))
    assert [(clip.source_in_seconds, clip.source_out_seconds) for clip in clips] == [(Fraction(0), Fraction(2)), (Fraction(4), Fraction(10))]


def test_edit_range_outside_source_fails(tmp_path):
    source = tmp_path / "source.mkv"
    source.touch()
    parsed = parse_instructions(
        '{"edits":[{"source_in":8,"source_out":12,"action":"keep"}]}',
        source_file=str(source),
        duration=10,
    )
    with pytest.raises(TimelineError):
        build_timeline(parsed.edits, source, Fraction(10), FrameRate.parse(30))


def test_checkpoint_cache_checks_signature_and_output(tmp_path):
    checkpoint = Checkpoint(tmp_path, "p1")
    output = tmp_path / "result.json"
    output.write_text("{}", encoding="utf-8")
    signature = canonical_hash({"input": 1})
    checkpoint.start("parse", signature, [output])
    checkpoint.complete("parse")
    assert checkpoint.cached("parse", signature, [output])
    assert not checkpoint.cached("parse", "changed", [output])
    output.unlink()
    assert not checkpoint.cached("parse", signature, [output])


def test_checkpoint_cache_rejects_modified_output_bytes_even_when_file_exists(tmp_path):
    checkpoint = Checkpoint(tmp_path, "p1")
    output = tmp_path / "result.json"
    output.write_text('{"value":1}', encoding="utf-8")
    signature = canonical_hash({"plan": 1})
    checkpoint.start("parse", signature, [output])
    checkpoint.complete("parse")
    assert checkpoint.cached("parse", signature, [output])

    output.write_text('{"value":2}', encoding="utf-8")
    assert not checkpoint.cached("parse", signature, [output])


def test_checkpoint_cache_rejects_legacy_or_other_target_completion(tmp_path):
    checkpoint = Checkpoint(tmp_path, "p1")
    output = tmp_path / "result.json"
    output.write_text("result", encoding="utf-8")
    signature = canonical_hash({"plan": 1})
    checkpoint.start("parse", signature, [output])
    checkpoint.complete("parse")

    stage = checkpoint.data["stages"]["parse"]
    stage.pop("output_fingerprints")
    assert not checkpoint.cached("parse", signature, [output])
    checkpoint.complete("parse")
    stage["target"]["project_dir"] = str(tmp_path / "other")
    assert not checkpoint.cached("parse", signature, [output])


def test_file_fingerprint_stat_and_hash(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"source")
    stat = file_fingerprint(source, full_hash=False)
    full = file_fingerprint(source, full_hash=True)
    default = file_fingerprint(source)
    assert stat["hash_mode"] == "stat"
    assert full["sha256"] and full["size_bytes"] == 6
    assert default["hash_mode"] == "sha256" and default["sha256"] == full["sha256"]


def _changed_stat(stat, field):
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_birthtime_ns")
    values = {name: getattr(stat, name, 0) for name in fields}
    values[field] += 1
    return SimpleNamespace(**values)


@pytest.mark.parametrize("platform", ["nt", "posix"])
@pytest.mark.parametrize("field", ["st_ctime_ns", "st_ino", "st_dev", "st_size", "st_mtime_ns"])
def test_fingerprint_compares_handle_with_path(tmp_path, monkeypatch, platform, field):
    source = tmp_path / "source.bin"
    source.write_bytes(b"source")
    handle_stat = _changed_stat(source.stat(), field)
    monkeypatch.setattr(checkpoint, "os", SimpleNamespace(name=platform, fstat=lambda fd: handle_stat))

    if platform == "nt" and field == "st_ctime_ns":
        assert file_fingerprint(source)["size_bytes"] == 6
    else:
        with pytest.raises(OSError, match="SHA-256"):
            file_fingerprint(source)


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_fingerprint_rejects_change_between_handle_reads(tmp_path, monkeypatch, platform):
    source = tmp_path / "source.bin"
    source.write_bytes(b"source")
    stat = source.stat()
    snapshots = iter((_changed_stat(stat, "st_ctime_ns"), stat))
    monkeypatch.setattr(checkpoint, "os", SimpleNamespace(name=platform, fstat=lambda fd: next(snapshots)))
    with pytest.raises(OSError, match="SHA-256"):
        file_fingerprint(source)


def test_full_fingerprint_detects_content_change_with_same_size_and_mtime(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"before")
    before_stat = source.stat()
    before = file_fingerprint(source, full_hash=True)
    source.write_bytes(b"after!")
    os.utime(source, ns=(before_stat.st_atime_ns, before_stat.st_mtime_ns))
    after = file_fingerprint(source, full_hash=True)
    assert before["size_bytes"] == after["size_bytes"]
    assert before["mtime_ns"] == after["mtime_ns"]
    assert before["sha256"] != after["sha256"]


def test_changed_input_content_invalidates_a_checkpoint_signature(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"before")
    source_stat = source.stat()
    output = tmp_path / "result.json"
    output.write_text("complete", encoding="utf-8")
    checkpoint = Checkpoint(tmp_path, "p1")
    signature = canonical_hash({"source": file_fingerprint(source)})
    checkpoint.start("analysis", signature, [output])
    checkpoint.complete("analysis")

    source.write_bytes(b"after!")
    os.utime(source, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
    changed_signature = canonical_hash({"source": file_fingerprint(source)})
    assert changed_signature != signature
    assert not checkpoint.cached("analysis", changed_signature, [output])


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_checkpoint_retries_windows_reader_conflict(tmp_path, monkeypatch, winerror):
    target = tmp_path / "checkpoint.json"
    target.write_bytes(b"old")
    replace = os.replace
    attempts = []

    def busy_once(source, destination):
        attempts.append(source)
        assert target.read_bytes() == b"old"
        if len(attempts) == 1:
            error = PermissionError("reader busy")
            error.winerror = winerror
            raise error
        replace(source, destination)

    monkeypatch.setattr(os, "replace", busy_once)
    atomic_write_text(target, "new")
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert target.read_bytes() == b"new"


def test_checkpoint_stops_retrying_and_preserves_previous_file(tmp_path, monkeypatch):
    target = tmp_path / "checkpoint.json"
    target.write_bytes(b"old")
    delays = []

    def busy(source, destination):
        error = PermissionError("reader busy")
        error.winerror = 5
        raise error

    monkeypatch.setattr(os, "replace", busy)
    monkeypatch.setattr(checkpoint.time, "sleep", delays.append)
    with pytest.raises(PermissionError, match="reader busy"):
        atomic_write_text(target, "new")
    assert 0 < sum(delays) < 1
    assert target.read_bytes() == b"old"
    assert list(tmp_path.glob(".checkpoint.json.*.tmp")) == []


def test_atomic_text_write_keeps_previous_file_when_replace_fails(tmp_path, monkeypatch):
    target = tmp_path / "validation.md"
    target.write_text("previous valid report", encoding="utf-8")

    def fail_replace(_source, _target):
        raise PermissionError("simulated replace failure")

    monkeypatch.setattr("vea.checkpoint.os.replace", fail_replace)
    with pytest.raises(PermissionError, match="simulated replace failure"):
        atomic_write_text(target, "new report")

    assert target.read_text(encoding="utf-8") == "previous valid report"
    assert list(tmp_path.glob(".validation.md.*.tmp")) == []


def test_corrupt_checkpoint_is_preserved(tmp_path):
    path = tmp_path / "checkpoint.json"
    path.write_text("{bad json", encoding="utf-8")
    Checkpoint(tmp_path, "p2")
    assert (tmp_path / "checkpoint.corrupt.json").read_text(encoding="utf-8") == "{bad json"
    assert json.loads(path.read_text(encoding="utf-8"))["project_id"] == "p2"
