from __future__ import annotations

import json
import os
import shutil
import subprocess
from fractions import Fraction

import pytest

from vea.cfr import choose_default_cfr_rate, create_cfr_proxy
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
    assert "이전 보이스 선택을 이어서 쓰지 않았습니다" in capsys.readouterr().out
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


def _same_size_and_mtime_variant(original, target):
    """Copy ``original`` to ``target`` with one byte changed, keeping size and mtime."""
    data = bytearray(original.read_bytes())
    data[-64] ^= 0xFF
    target.write_bytes(bytes(data))
    stat = original.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert target.stat().st_size == stat.st_size
    assert target.stat().st_mtime_ns == stat.st_mtime_ns


def test_pending_voice_choice_needs_the_same_original_path(vfr_media, tmp_path, capsys):
    # A pending record whose size and mtime match a different original at
    # another path (here copied into a second project) must not carry over.
    first = tmp_path / "first project"
    assert _prepare(vfr_media, first, "--audio-streams", "2") == 2
    other = tmp_path / "other original.mp4"
    _same_size_and_mtime_variant(vfr_media, other)
    second = tmp_path / "second project"
    (second / PENDING_VOICE_SELECTION).parent.mkdir(parents=True)
    shutil.copy2(first / PENDING_VOICE_SELECTION, second / PENDING_VOICE_SELECTION)

    assert main(["cfr-proxy", str(other), "--project-dir", str(second)]) == 0
    proxy = second / "01_SOURCE" / f"{other.stem}_cfr_source-fps.mp4"
    capsys.readouterr()
    assert _prepare(proxy, second) == 2
    output = capsys.readouterr().out
    assert "원본 경로가 보이스를 고른 원본 경로와 다릅니다" in output
    assert "이어서 사용합니다" not in output
    assert not (second / "05_AUDIO" / "voice_tracks.json").exists()


def test_pending_voice_choice_needs_the_same_original_content(vfr_media, tmp_path, capsys):
    project = tmp_path / "same path other content"
    assert _prepare(vfr_media, project, "--audio-streams", "2") == 2
    # Replace the original in place with different bytes but identical size
    # and mtime, then convert it: only the content hash can tell them apart.
    original_bytes = vfr_media.read_bytes()
    variant = tmp_path / "variant.bin"
    _same_size_and_mtime_variant(vfr_media, variant)
    stat = vfr_media.stat()
    vfr_media.write_bytes(variant.read_bytes())
    os.utime(vfr_media, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert vfr_media.read_bytes() != original_bytes

    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_source-fps.mp4"
    capsys.readouterr()
    assert _prepare(proxy, project) == 2
    assert "원본 내용이 보이스를 고른 원본과 다릅니다" in capsys.readouterr().out
    assert not (project / "05_AUDIO" / "voice_tracks.json").exists()


def test_pending_record_keeps_a_full_content_hash(vfr_media, tmp_path):
    import hashlib

    project = tmp_path / "hash recorded"
    assert _prepare(vfr_media, project, "--audio-streams", "1") == 2
    pending = json.loads((project / PENDING_VOICE_SELECTION).read_text(encoding="utf-8"))
    assert pending["source_fingerprint"]["sha256"] == hashlib.sha256(vfr_media.read_bytes()).hexdigest()
    assert pending["source_path"] == str(vfr_media.resolve())


def _swap_in_place(target, replacement_bytes):
    """Overwrite ``target`` with ``replacement_bytes`` keeping its size and mtime."""
    stat = target.stat()
    target.write_bytes(replacement_bytes)
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_pending_voice_choice_is_rejected_when_the_original_is_restored_after_conversion(
    vfr_media, tmp_path, capsys
):
    # Choose the voice on original A, convert a same-size, same-mtime variant B
    # at the same path, then put A back. The current file matches the pending
    # hash, but the proxy was made from B: the conversion hash must block it.
    project = tmp_path / "restored original"
    assert _prepare(vfr_media, project, "--audio-streams", "2") == 2
    original_bytes = vfr_media.read_bytes()
    variant = tmp_path / "variant.bin"
    _same_size_and_mtime_variant(vfr_media, variant)
    _swap_in_place(vfr_media, variant.read_bytes())

    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_source-fps.mp4"
    _swap_in_place(vfr_media, original_bytes)
    assert vfr_media.read_bytes() == original_bytes

    capsys.readouterr()
    assert _prepare(proxy, project) == 2
    output = capsys.readouterr().out
    assert "CFR proxy를 만든 원본 내용이 보이스를 고른 원본과 다릅니다" in output
    assert "이어서 사용합니다" not in output
    assert not (project / "05_AUDIO" / "voice_tracks.json").exists()


def test_cfr_sidecar_records_the_conversion_hash(vfr_media, tmp_path):
    import hashlib

    output = tmp_path / "out" / "proxy.mp4"
    result = create_cfr_proxy(vfr_media, output_path=output)
    fingerprint = result["mapping"]["source_fingerprint"]
    assert fingerprint["hash_mode"] == "sha256"
    assert fingerprint["sha256"] == hashlib.sha256(vfr_media.read_bytes()).hexdigest()


def test_pending_voice_choice_needs_a_conversion_hash(vfr_media, tmp_path, capsys):
    # A sidecar written before the conversion hash was recorded cannot prove
    # which bytes were converted, so the voice must be chosen again.
    project = tmp_path / "legacy sidecar"
    assert _prepare(vfr_media, project, "--audio-streams", "2") == 2
    assert main(["cfr-proxy", str(vfr_media), "--project-dir", str(project)]) == 0
    proxy = project / "01_SOURCE" / f"{vfr_media.stem}_cfr_source-fps.mp4"
    sidecar = proxy.parent / (proxy.name + ".vea-cfr-map.json")
    mapping = json.loads(sidecar.read_text(encoding="utf-8"))
    mapping["source_fingerprint"].pop("sha256")
    mapping["source_fingerprint"]["hash_mode"] = "stat"
    sidecar.write_text(json.dumps(mapping), encoding="utf-8")

    capsys.readouterr()
    assert _prepare(proxy, project) == 2
    output = capsys.readouterr().out
    assert "변환에 쓴 원본 콘텐츠 해시가 없습니다" in output
    assert not (project / "05_AUDIO" / "voice_tracks.json").exists()
