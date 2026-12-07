from __future__ import annotations

import json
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
    assert main(["export-timeline-ir", str(root), "--overwrite"]) == 0
    vea_contracts.validate_contract("TimelineIR", json.loads(target.read_text(encoding="utf-8")))


def test_export_never_writes_over_its_inputs(tmp_path):
    root = _project(tmp_path, [_clip(0, 30, 0, 1)])
    edit_map = root / "04_ROUGHCUT" / "edit_map.json"
    before = edit_map.read_bytes()
    assert main(["export-timeline-ir", str(root), "--output", str(edit_map), "--overwrite"]) == 1
    assert edit_map.read_bytes() == before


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
