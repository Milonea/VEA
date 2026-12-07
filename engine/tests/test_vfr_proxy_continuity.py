from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction

import pytest

from vea.cfr import choose_default_cfr_rate
from vea.cli import PENDING_VOICE_SELECTION, main
from vea.media import probe_media


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@pytest.mark.parametrize(
    ("average", "nominal", "expected", "rule"),
    [
        ("1590/89", "30/1", Fraction(30), "standard_r_frame_rate"),
        ("2997/100", "30/1", Fraction(30000, 1001), "average_near_standard"),
        ("1590/89", "1000/1", Fraction(24000, 1001), "next_standard_at_or_above_average"),
        ("75/1", None, Fraction(60), "next_standard_at_or_above_average"),
        (None, "25/1", Fraction(25), "standard_r_frame_rate"),
    ],
)
def test_default_cfr_rate_is_a_standard_sequence_rate(average, nominal, expected, rule):
    rate, selection = choose_default_cfr_rate({"avg_frame_rate": average, "r_frame_rate": nominal})
    assert rate.value == expected
    assert selection["mode"] == "auto"
    assert selection["rule"] == rule


def test_default_cfr_rate_requires_some_rate():
    with pytest.raises(ValueError, match="--fps"):
        choose_default_cfr_rate({"avg_frame_rate": None, "r_frame_rate": "0/0"})


@pytest.fixture
def vfr_media(tmp_path):
    if not FFMPEG or not FFPROBE:
        pytest.skip("FFmpeg/FFprobe가 필요합니다.")
    source = tmp_path / "synthetic vfr.mp4"
    command = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=3",
        "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
        # Keep every frame for the first second, then every fourth frame, with
        # the original timestamps: a real variable-frame-rate stream.
        "-vf", "select='lt(n\\,30)+not(mod(n\\,4))'", "-fps_mode", "vfr",
        "-c:v", "mpeg4", "-q:v", "8", "-c:a", "aac", "-t", "3",
        str(source),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 합성 VFR 소스 생성 실패: {result.stderr}")
    media = probe_media(source)
    if not media.video or not media.video.get("is_vfr_heuristic"):
        pytest.skip("현재 FFmpeg 빌드가 VFR로 판정되는 합성 소스를 만들지 않았습니다.")
    return source


def _prepare(source, project, *extra):
    return main(
        [
            "prepare",
            "--source", str(source),
            "--instructions", "00:00:00~00:00:02 유지",
            "--project-dir", str(project),
            *extra,
        ]
    )


def test_voice_choice_and_standard_fps_survive_the_cfr_proxy_step(vfr_media, tmp_path):
    project = tmp_path / "vfr project"
    assert _prepare(vfr_media, project, "--audio-streams", "2") == 2
    pending = json.loads((project / PENDING_VOICE_SELECTION).read_text(encoding="utf-8"))
    assert pending["selected_global_stream_indexes"] == [2]
    assert pending["selected_audio_ordinals"] == [1]

    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_source-fps.mp4"
    mapping = json.loads((proxy.parent / (proxy.name + ".vea-cfr-map.json")).read_text(encoding="utf-8"))
    assert mapping["fps"] == {"numerator": 30, "denominator": 1}
    assert mapping["fps_selection"]["mode"] == "auto"

    assert _prepare(proxy, project) == 0
    voice = json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8"))
    assert voice["selected_global_stream_indexes"] == [2]
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    assert edit_map["fps"] == {"numerator": 30, "denominator": 1}


def test_explicit_fps_is_recorded_as_explicit(vfr_media, tmp_path):
    project = tmp_path / "explicit fps"
    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project), "--fps", "25"]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_25-1.mp4"
    mapping = json.loads((proxy.parent / (proxy.name + ".vea-cfr-map.json")).read_text(encoding="utf-8"))
    assert mapping["fps"] == {"numerator": 25, "denominator": 1}
    assert mapping["fps_selection"] == {"mode": "explicit", "rule": "user_fps"}


def test_pending_voice_choice_is_not_applied_to_a_different_original(vfr_media, tmp_path, capsys):
    project = tmp_path / "changed original"
    assert _prepare(vfr_media, project, "--audio-streams", "2") == 2
    pending_path = project / PENDING_VOICE_SELECTION
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    pending["source_fingerprint"]["size_bytes"] += 1
    pending_path.write_text(json.dumps(pending), encoding="utf-8")

    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_source-fps.mp4"
    capsys.readouterr()
    assert _prepare(proxy, project) == 2  # Voice must be chosen again.
    assert "이전 선택을 이어서 쓰지 않았습니다" in capsys.readouterr().out
    assert not (project / "05_AUDIO" / "voice_tracks.json").exists()


def test_invalid_audio_stream_on_vfr_original_is_rejected(vfr_media, tmp_path):
    project = tmp_path / "bad stream"
    assert _prepare(vfr_media, project, "--audio-streams", "7") == 1
    assert not (project / PENDING_VOICE_SELECTION).exists()


def test_cfr_proxy_reuses_the_sequence_fps_from_the_project_request(vfr_media, tmp_path, capsys):
    project = tmp_path / "requested fps"
    assert _prepare(vfr_media, project, "--fps", "25", "--audio-streams", "1") == 2
    guidance = capsys.readouterr().out
    assert f"01_SOURCE/{vfr_media.stem}_cfr_25-1.mp4" in guidance

    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_25-1.mp4"
    mapping = json.loads((proxy.parent / (proxy.name + ".vea-cfr-map.json")).read_text(encoding="utf-8"))
    assert mapping["fps"] == {"numerator": 25, "denominator": 1}
    assert mapping["fps_selection"] == {"mode": "explicit", "rule": "project_request_fps"}

    assert main(["resume", str(project)]) == 0
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    assert edit_map["fps"] == {"numerator": 25, "denominator": 1}
    voice = json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8"))
    assert voice["selected_global_stream_indexes"] == [1]
