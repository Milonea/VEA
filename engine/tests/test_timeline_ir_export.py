from __future__ import annotations

import errno
import io
import json
import os
import sys
from pathlib import Path

import pytest

from vea.cli import main
from vea.timeline_ir import TimelineExportError, build_timeline_ir

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "packages" / "python"))
vea_contracts = pytest.importorskip("vea_contracts")


def _project(tmp_path: Path, clips: list[dict], audio_streams: int = 2) -> Path:
    root = tmp_path / "project"
    (root / "04_ROUGHCUT").mkdir(parents=True)
    (root / "03_ANALYSIS").mkdir()
    (root / "project.json").write_text(json.dumps({"project_id": "synthetic-project"}), encoding="utf-8")
    (root / "03_ANALYSIS" / "media_info.json").write_text(
        json.dumps(
            {
                "audio_streams": [
                    {"audio_ordinal": ordinal, "global_index": ordinal + 1} for ordinal in range(audio_streams)
                ]
            }
        ),
        encoding="utf-8",
    )
    edit_map = {
        "version": 1,
        "fps": {"numerator": 30000, "denominator": 1001},
        "duration_frames": clips[-1]["timeline_end_frame"] if clips else 0,
        "clips": clips,
        "source_fingerprint": {"path": "/local/only/source.mov", "size_bytes": 10, "mtime_ns": 5, "hash_mode": "stat"},
    }
    (root / "04_ROUGHCUT" / "edit_map.json").write_text(json.dumps(edit_map), encoding="utf-8")
    return root


def _clip(start, end, source_in, ordering, mute=False):
    return {
        "timeline_start_frame": start,
        "timeline_end_frame": end,
        "source_in_frame": source_in,
        "source_out_frame": source_in + (end - start),
        "ordering": ordering,
        "label": f"cut {ordering}",
        "mute_audio": mute,
    }


def test_export_is_a_valid_shared_timeline_ir(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1), _clip(30, 75, 90, 2, mute=True)])
    assert main(["export-timeline-ir", str(root)]) == 0
    document = json.loads((root / "04_ROUGHCUT" / "timeline_ir.json").read_text(encoding="utf-8"))
    vea_contracts.validate_contract("TimelineIR", document)
    assert document["frame_rate"] == {"numerator": 30000, "denominator": 1001}
    assert [track["track_id"] for track in document["tracks"]] == ["video-1", "audio-1", "audio-2"]
    assert len(document["clips"]) == 6
    second_video = next(clip for clip in document["clips"] if clip["clip_id"] == "clip-0002-v1")
    assert (second_video["start_frame"], second_video["end_frame"]) == (30, 75)
    assert (second_video["source_in_frame"], second_video["source_out_frame"]) == (90, 135)
    muted = next(clip for clip in document["clips"] if clip["clip_id"] == "clip-0002-a2")
    assert muted["metadata"]["enabled"] is False
    assert "path" not in document["metadata"]["source_fingerprint"]
    assert "/local/only" not in json.dumps(document)


def test_export_refuses_to_overwrite_without_flag(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = root / "04_ROUGHCUT" / "timeline_ir.json"
    target.write_text("keep", encoding="utf-8")
    assert main(["export-timeline-ir", str(root)]) == 1
    assert target.read_text(encoding="utf-8") == "keep"
    # --overwrite replaces only an earlier TimelineIR export, never other files.
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_text(encoding="utf-8") == "keep"
    target.unlink()
    assert main(["export-timeline-ir", str(root)]) == 0
    assert main(["export-timeline-ir", str(root)]) == 1
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 0
    vea_contracts.validate_contract("TimelineIR", json.loads(target.read_text(encoding="utf-8")))


def _resume_files(root: Path) -> dict[str, Path]:
    """Add the originals and resume state a prepared CFR project keeps."""
    instructions = root / "02_INSTRUCTIONS"
    instructions.mkdir()
    (instructions / "request.json").write_text(json.dumps({"instructions": "00:00:00~00:00:01 유지"}), encoding="utf-8")
    source_dir = root / "01_SOURCE"
    source_dir.mkdir()
    proxy = source_dir / "synthetic_cfr_30-1.mp4"
    proxy.write_bytes(b"synthetic proxy bytes")
    original = root.parent / "synthetic original.json"
    original.write_text("{}", encoding="utf-8")
    sidecar = source_dir / "synthetic_cfr_30-1.mp4.vea-cfr-map.json"
    sidecar.write_text(json.dumps({"schema_version": 1, "source_path": str(original)}), encoding="utf-8")
    (root / "03_ANALYSIS" / "cfr_time_map.json").write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    metadata = json.loads((root / "project.json").read_text(encoding="utf-8"))
    metadata["source_file"] = str(proxy)
    (root / "project.json").write_text(json.dumps(metadata), encoding="utf-8")
    return {
        "request": instructions / "request.json",
        "project": root / "project.json",
        "media_info": root / "03_ANALYSIS" / "media_info.json",
        "cfr_time_map": root / "03_ANALYSIS" / "cfr_time_map.json",
        "edit_map": root / "04_ROUGHCUT" / "edit_map.json",
        "sidecar": sidecar,
        "original": original,
    }


@pytest.mark.parametrize("protected", ["request", "project", "media_info", "cfr_time_map", "edit_map", "sidecar", "original"])
@pytest.mark.parametrize("alias", ["direct", "dotdot", "symlink_dir", "symlink_file", "hardlink", "case"])
def test_export_never_replaces_originals_or_resume_files(tmp_path, protected, alias):
    from test_output_guard import symlink_or_skip

    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    files = _resume_files(root)
    target_file = files[protected]
    snapshot = {name: path.read_bytes() for name, path in files.items()}
    outside = tmp_path / "outside"
    outside.mkdir()
    if alias == "direct":
        target = target_file
    elif alias == "dotdot":
        roughcut = root / "04_ROUGHCUT"
        target = roughcut / os.path.relpath(target_file, roughcut)  # e.g. 04_ROUGHCUT/../02_INSTRUCTIONS/request.json
    elif alias == "symlink_dir":
        link = outside / "linked dir"
        symlink_or_skip(link, target_file.parent)
        target = link / target_file.name
    elif alias == "symlink_file":
        target = outside / "linked.json"
        symlink_or_skip(target, target_file)
    elif alias == "hardlink":
        target = outside / "hardlinked.json"
        os.link(target_file, target)
    else:
        target = target_file.with_name(target_file.name.upper())
    assert main(["export-timeline-ir", str(root), "--output", str(target), "--overwrite"]) == 1
    assert {name: path.read_bytes() for name, path in files.items()} == snapshot


@pytest.mark.parametrize(
    "relative",
    ["03_ANALYSIS/voice_selection.json", "02_INSTRUCTIONS/new.json", "timeline_ir.json", "04_ROUGHCUT/snapshots/x.json"],
)
def test_export_writes_no_new_file_outside_roughcut_in_the_project(tmp_path, relative):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    (root / "04_ROUGHCUT" / "snapshots").mkdir()
    (root / "02_INSTRUCTIONS").mkdir()
    target = root / relative
    assert main(["export-timeline-ir", str(root), "--output", str(target)]) == 1
    assert not target.exists()


def test_export_may_write_a_new_json_outside_the_project(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = tmp_path / "exports" / "timeline.json"
    target.parent.mkdir()
    assert main(["export-timeline-ir", str(root), "--output", str(target)]) == 0
    vea_contracts.validate_contract("TimelineIR", json.loads(target.read_text(encoding="utf-8")))


def test_export_never_writes_over_its_inputs(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    edit_map = root / "04_ROUGHCUT" / "edit_map.json"
    before = edit_map.read_bytes()
    assert main(["export-timeline-ir", str(root), "--output", str(edit_map), "--overwrite"]) == 1
    assert edit_map.read_bytes() == before


def _race_after_check(monkeypatch, racer):
    """Run ``racer`` after the destination check and before the commit."""
    import vea.timeline_ir as timeline_ir

    real_build = timeline_ir.build_timeline_ir

    def build_then_race(project):
        document = real_build(project)
        racer()
        return document

    monkeypatch.setattr(timeline_ir, "build_timeline_ir", build_then_race)


def _race_right_after_guard_outputs(monkeypatch, racer):
    """Run ``racer`` the moment ``guard_outputs`` has passed."""
    import vea.timeline_ir as timeline_ir

    real_guard = timeline_ir.guard_outputs

    def guard_then_race(*args, **kwargs):
        real_guard(*args, **kwargs)
        racer()

    monkeypatch.setattr(timeline_ir, "guard_outputs", guard_then_race)


def _race_before_placing(monkeypatch, racer, target: Path):
    """Run ``racer`` once, just before the first placement at ``target``."""
    import vea.timeline_ir as timeline_ir

    real_place = timeline_ir._place_no_clobber
    pending = [racer]

    def race_then_place(source, destination):
        if pending and Path(destination) == target:
            pending.pop()()
        return real_place(source, destination)

    monkeypatch.setattr(timeline_ir, "_place_no_clobber", race_then_place)


def _without_hard_links(monkeypatch) -> None:
    """A volume such as FAT/exFAT: every hard link attempt is refused."""

    def no_link(*_args, **_kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_link)


class _PatchedOs:
    """``os`` as vea.timeline_ir sees it, with some functions replaced."""

    def __init__(self, **overrides):
        self.__dict__.update(overrides)

    def __getattr__(self, attribute):
        return getattr(os, attribute)


def _fail_fsync(*_args, **_kwargs):
    raise OSError(errno.EIO, "fsync failed")


def _fdopen_failing_writes(fd, mode="r", *args, **kwargs):
    if "w" in mode:
        return _FailingHandle(io.FileIO(fd, "w"))
    return os.fdopen(fd, mode, *args, **kwargs)


class _FailingHandle(io.BufferedWriter):
    def write(self, _data):
        raise OSError(errno.ENOSPC, "No space left on device")


def _leftovers(directory: Path) -> list[Path]:
    return sorted(path for path in directory.iterdir() if path.name.startswith("."))


def _exported(root: Path) -> Path:
    assert main(["export-timeline-ir", str(root)]) == 0
    return root / "04_ROUGHCUT" / "timeline_ir.json"


def _other_valid_export(target: Path) -> bytes:
    """A different, still valid TimelineIR export from another writer."""
    document = json.loads(target.read_text(encoding="utf-8"))
    document["metadata"]["other_writer"] = True
    return json.dumps(document).encode("utf-8")


def _assert_kept_aside(err: str, target: Path, expected: bytes) -> None:
    """The file taken off ``target`` is kept, and the error names its absolute path."""
    (work,) = _leftovers(target.parent)
    kept = (work / "previous.json").resolve()
    assert sorted(path.name for path in work.iterdir()) == ["previous.json"]
    assert kept.read_bytes() == expected
    assert str(kept) in err and "원인:" in err


def test_export_never_replaces_a_file_created_after_the_check(tmp_path, monkeypatch):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = root / "04_ROUGHCUT" / "timeline_ir.json"
    _race_after_check(monkeypatch, lambda: target.write_bytes(b"other writer"))
    assert main(["export-timeline-ir", str(root)]) == 1
    assert target.read_bytes() == b"other writer"
    assert _leftovers(target.parent) == []


@pytest.mark.parametrize("flags", [[], ["--overwrite"]], ids=["default", "overwrite-empty-at-check"])
def test_new_file_export_never_replaces_a_valid_export_created_after_guarding(tmp_path, monkeypatch, flags):
    # A destination that was empty at check time is a new-file export, with or
    # without --overwrite: even a valid TimelineIR appearing there is kept.
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    racer = _other_valid_export(target)
    target.unlink()
    _race_right_after_guard_outputs(monkeypatch, lambda: target.write_bytes(racer))
    assert main(["export-timeline-ir", str(root), *flags]) == 1
    assert target.read_bytes() == racer
    assert _leftovers(target.parent) == []


@pytest.mark.parametrize("flags", [[], ["--overwrite"]], ids=["default", "overwrite-empty-at-check"])
def test_new_file_export_never_replaces_a_file_created_just_before_publishing(tmp_path, monkeypatch, flags):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = root / "04_ROUGHCUT" / "timeline_ir.json"
    _race_before_placing(monkeypatch, lambda: target.write_bytes(b"other writer"), target)
    assert main(["export-timeline-ir", str(root), *flags]) == 1
    assert target.read_bytes() == b"other writer"
    assert _leftovers(target.parent) == []


def test_overwrite_keeps_a_previous_export_changed_after_the_check(tmp_path, monkeypatch):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    changed = _other_valid_export(target)
    _race_after_check(monkeypatch, lambda: target.write_bytes(changed))
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_bytes() == changed
    assert _leftovers(target.parent) == []


def test_overwrite_refuses_a_different_file_with_the_same_bytes(tmp_path, monkeypatch):
    # Same bytes but another file (new inode) is not the file that was checked.
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    previous = target.read_bytes()
    swapped = {}

    def swap_for_identical_copy():
        target.unlink()
        target.write_bytes(previous)
        swapped["inode"] = os.stat(target).st_ino

    _race_after_check(monkeypatch, swap_for_identical_copy)
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_bytes() == previous
    assert os.stat(target).st_ino == swapped["inode"]
    assert _leftovers(target.parent) == []


def test_overwrite_keeps_a_file_that_replaced_the_previous_export(tmp_path, monkeypatch):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)

    def replace_with_other_file():
        target.unlink()
        target.write_bytes(b"not an export")

    _race_after_check(monkeypatch, replace_with_other_file)
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_bytes() == b"not an export"
    assert _leftovers(target.parent) == []


def test_restore_never_replaces_a_file_created_before_putting_back(tmp_path, monkeypatch, capsys):
    # The previous export changed after the check, so it must go back; but a
    # third writer takes the name first. Both files are kept.
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    changed = _other_valid_export(target)
    _race_after_check(monkeypatch, lambda: target.write_bytes(changed))
    _race_before_placing(monkeypatch, lambda: target.write_bytes(b"third writer"), target)
    capsys.readouterr()
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_bytes() == b"third writer"
    _assert_kept_aside(capsys.readouterr().err, target, changed)


def test_overwrite_keeps_both_files_when_the_name_is_taken_mid_replace(tmp_path, monkeypatch, capsys):
    # The previous export is unchanged and moved aside, then another writer
    # takes the empty name before the new export lands.
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    previous = target.read_bytes()
    _race_before_placing(monkeypatch, lambda: target.write_bytes(b"other writer"), target)
    capsys.readouterr()
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert target.read_bytes() == b"other writer"
    _assert_kept_aside(capsys.readouterr().err, target, previous)


def test_overwrite_keeps_the_previous_file_when_putting_back_fails(tmp_path, monkeypatch, capsys):
    # Publishing and putting back both fail for a reason other than a racer.
    import vea.timeline_ir as timeline_ir

    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    previous = target.read_bytes()
    real_place = timeline_ir._place_no_clobber

    def place(source, destination):
        if Path(destination) == target:
            raise OSError(errno.EIO, "Input/output error")
        return real_place(source, destination)

    monkeypatch.setattr(timeline_ir, "_place_no_clobber", place)
    capsys.readouterr()
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 1
    assert not target.exists()
    err = capsys.readouterr().err
    _assert_kept_aside(err, target, previous)
    assert "Input/output error" in err


@pytest.mark.parametrize("existing", [False, True], ids=["new-file", "overwrite"])
def test_volume_without_hard_links_is_refused_untouched(tmp_path, monkeypatch, capsys, existing):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = root / "04_ROUGHCUT" / "timeline_ir.json"
    if existing:
        _exported(root)
        before = (target.read_bytes(), os.stat(target).st_ino)
    _without_hard_links(monkeypatch)
    capsys.readouterr()
    assert main(["export-timeline-ir", str(root), *(["--overwrite"] if existing else [])]) == 1
    err = capsys.readouterr().err
    assert "하드 링크" in err and "--output" in err
    if existing:
        assert (target.read_bytes(), os.stat(target).st_ino) == before
    else:
        assert not target.exists()
    assert _leftovers(target.parent) == []


@pytest.mark.parametrize("existing", [False, True], ids=["new-file", "overwrite"])
@pytest.mark.parametrize("failure", ["write", "fsync"])
def test_failed_work_file_write_leaves_the_destination_untouched(tmp_path, monkeypatch, existing, failure):
    import vea.timeline_ir as timeline_ir

    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = root / "04_ROUGHCUT" / "timeline_ir.json"
    before = None
    if existing:
        _exported(root)
        before = (target.read_bytes(), os.stat(target).st_ino)
    override = {"fsync": _fail_fsync} if failure == "fsync" else {"fdopen": _fdopen_failing_writes}
    monkeypatch.setattr(timeline_ir, "os", _PatchedOs(**override))
    assert main(["export-timeline-ir", str(root), *(["--overwrite"] if existing else [])]) == 1
    if existing:
        assert (target.read_bytes(), os.stat(target).st_ino) == before
    else:
        assert not target.exists()
    assert _leftovers(target.parent) == []


def test_overwrite_still_replaces_an_unchanged_previous_export(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    target = _exported(root)
    target.write_bytes(target.read_bytes() + b"\n")  # still an earlier export
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 0
    vea_contracts.validate_contract("TimelineIR", json.loads(target.read_text(encoding="utf-8")))
    assert not target.read_bytes().endswith(b"\n\n")
    assert _leftovers(target.parent) == []


@pytest.mark.parametrize(
    "clips",
    [
        [_clip(0, 30, 0, 1), _clip(20, 40, 100, 2)],  # overlapping timeline ranges
        [{**_clip(0, 30, 0, 1), "source_out_frame": 10}],  # length mismatch
        [{**_clip(0, 30, 0, 1), "timeline_start_frame": 1.5}],  # non-integer frame
    ],
)
def test_export_rejects_inconsistent_edit_maps(tmp_path, clips):
    root = _project(tmp_path, clips)
    with pytest.raises(TimelineExportError):
        build_timeline_ir(root)


def test_export_requires_a_prepared_rough_cut(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(TimelineExportError, match="edit_map.json"):
        build_timeline_ir(tmp_path / "empty")


def test_prepared_synthetic_project_exports_a_valid_timeline(tmp_path):
    from test_ffmpeg_pipeline import FFMPEG, FFPROBE

    if not FFMPEG or not FFPROBE:
        pytest.skip("FFmpeg/FFprobe가 필요합니다.")
    import subprocess

    source = tmp_path / "synthetic.mkv"
    result = subprocess.run(
        [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-map", "0:v:0", "-map", "1:a:0", "-t", "3",
            "-c:v", "mpeg4", "-q:v", "8", "-c:a", "pcm_s16le", str(source),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 합성 소스 생성 실패: {result.stderr}")
    project = tmp_path / "prepared"
    assert main(
        [
            "prepare", "--source", str(source),
            "--instructions", "00:00:00~00:00:01 유지\n00:00:02~00:00:03 유지",
            "--project-dir", str(project), "--audio-streams", "1",
        ]
    ) == 0
    assert main(["export-timeline-ir", str(project)]) == 0
    document = json.loads((project / "04_ROUGHCUT" / "timeline_ir.json").read_text(encoding="utf-8"))
    vea_contracts.validate_contract("TimelineIR", document)
    video = [clip for clip in document["clips"] if clip["track_id"] == "video-1"]
    assert [(clip["start_frame"], clip["end_frame"]) for clip in video] == [(0, 25), (25, 50)]
    assert [clip["source_in_frame"] for clip in video] == [0, 50]
