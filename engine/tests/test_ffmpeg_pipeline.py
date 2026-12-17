import hashlib
import json
import os
import shutil
import subprocess
import sys
import types
import wave
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from vea.audio import build_voice_roughcut
from vea.benchmark import benchmark_media
from vea.cfr import create_cfr_proxy
from vea import cli, transcriber
from vea.cli import main
from vea.media import preview_sample_positions, probe_media
from vea.models import FrameRate, TimelineClip
from vea.package import finalize_handoff
from vea.premiere import export_fcp7_xml
from vea.project import initialize_project
from vea.timecode import frames_to_seconds


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="FFmpeg/FFprobe가 필요합니다.")


@pytest.fixture
def synthetic_media(tmp_path):
    source = tmp_path / "한글 이름 [synthetic].mkv"
    command = [
        FFMPEG,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x90:rate=30:duration=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=3",
        "-itsoffset",
        "0.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=880:sample_rate=48000:duration=3",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-map",
        "2:a:0",
        "-t",
        "3",
        "-c:v",
        "mpeg4",
        "-q:v",
        "8",
        "-c:a",
        "pcm_s16le",
        "-metadata:s:a:0",
        "title=Mic",
        "-metadata:s:a:1",
        "title=Game",
        str(source),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 합성 소스 생성 실패: {result.stderr}")
    return source


def _clips(source: Path) -> list[TimelineClip]:
    fps = FrameRate.parse(30)
    return [
        TimelineClip(
            source_file=str(source),
            source_in_frame=0,
            source_out_frame=30,
            timeline_start_frame=0,
            timeline_end_frame=30,
            source_in_seconds=Fraction(0),
            source_out_seconds=Fraction(1),
            label="first",
            ordering=1,
        ),
        TimelineClip(
            source_file=str(source),
            source_in_frame=45,
            source_out_frame=60,
            timeline_start_frame=30,
            timeline_end_frame=45,
            source_in_seconds=Fraction(3, 2),
            source_out_seconds=Fraction(2),
            label="second",
            ordering=2,
        ),
    ]


def test_probe_finds_named_delayed_audio_streams(synthetic_media):
    media = probe_media(synthetic_media)
    assert media.video is not None
    assert [item.audio_ordinal for item in media.audio_streams] == [0, 1]
    assert media.audio_streams[0].global_index != media.audio_streams[0].audio_ordinal
    assert media.audio_streams[0].candidate == "voice_candidate"
    assert media.audio_streams[0].title == "Mic"
    assert media.audio_streams[0].channels == 1
    assert media.audio_streams[0].sample_rate == 48000
    assert media.audio_streams[1].candidate == "game_or_mix_candidate"
    assert media.audio_streams[1].title == "Game"
    assert media.audio_streams[1].start_time >= 0.45


def test_inspect_displays_fps_track_names_and_channels(synthetic_media, capsys):
    assert main(["inspect", str(synthetic_media)]) == 0
    output = capsys.readouterr().out
    assert "FPS 30" in output
    assert "VFR 의심 False" in output
    assert "이름=Mic" in output and "이름=Game" in output
    assert "1ch" in output


def test_full_source_transcription_selects_saved_global_audio_stream(
    synthetic_media, tmp_path, monkeypatch
):
    project = tmp_path / "full source project"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:03 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "2",
        ]
    ) == 0
    selection = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert selection["transcribe_global_stream_indexes"] == [2]
    assert selection["output_global_stream_indexes"] == [2]
    assert selection["legacy_fallback_used"] is True
    original_probe = cli.probe_media
    probe_protocols = []

    def offline_probe(path, *args, **kwargs):
        probe_protocols.append(kwargs.get("protocol_whitelist"))
        return original_probe(path, *args, **kwargs)

    monkeypatch.setattr(cli, "probe_media", offline_probe)
    assert cli._full_source_audio(project, None) == (synthetic_media.resolve(), 2)
    assert probe_protocols == ["file,pipe"]

    measured_frequencies: list[float] = []

    class FakeWhisperModel:
        def __init__(self, _name: str, **_kwargs: object):
            pass

        def transcribe(self, path: str, **_kwargs: object):
            with wave.open(path, "rb") as audio:
                sample_rate = audio.getframerate()
                audio.readframes(sample_rate)  # Ignore the source stream's initial offset.
                samples = audio.readframes(sample_rate)
            values = [int.from_bytes(samples[index : index + 2], "little", signed=True) for index in range(0, len(samples), 2)]
            crossings = sum(left <= 0 < right for left, right in zip(values, values[1:]))
            measured_frequencies.append(float(crossings))
            segment = SimpleNamespace(start=0.0, end=0.8, text="선택 스트림", avg_logprob=-0.1, no_speech_prob=0.0)
            return iter([segment]), SimpleNamespace(language="ko", language_probability=0.99)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeWhisperModel))
    assert main(
        [
            "transcribe",
            str(project),
            "--full-source",
            "--audio-stream-index",
            "2",
            "--model",
            "small",
            "--fallback-models",
            "medium",
            "--device",
            "cpu",
            "--compute-type",
            "int8",
            "--allow-non-windows",
        ]
    ) == 0

    assert measured_frequencies == pytest.approx([880.0], abs=3.0)
    assert (project / "07_TRANSCRIPTS" / "full_source_global_2.srt").is_file()
    chunk = json.loads(
        (project / "07_TRANSCRIPTS" / ".chunks" / "chunk_full_source_global_2_0000.json").read_text(
            encoding="utf-8"
        )
    )
    assert chunk["requested"]["audio_stream_index"] == 2


def test_transcribe_and_premiere_output_audio_choices_are_independent(synthetic_media, tmp_path):
    project = tmp_path / "separate audio choices"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:03 유지",
            "--project-dir",
            str(project),
        ]
    ) == 2
    assert main(
        [
            "select-audio",
            str(project),
            "--transcribe-streams",
            "1",
            "--output-streams",
            "2",
        ]
    ) == 0
    assert main(["resume", str(project)]) == 0

    selection = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert selection["transcribe_global_stream_indexes"] == [1]
    assert selection["output_global_stream_indexes"] == [2]
    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert metadata["audio_selection"]["transcribe_global_stream_indexes"] == [1]
    assert metadata["audio_selection"]["output_global_stream_indexes"] == [2]

    voice_tracks = json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8"))
    assert voice_tracks["transcribe_global_stream_indexes"] == [1]
    assert voice_tracks["output_global_stream_indexes"] == [2]
    assert (project / "05_AUDIO" / "voice_stream_00_global_1.wav").is_file()
    assert not (project / "05_AUDIO" / "voice_stream_01_global_2.wav").exists()

    xml_root = ET.parse(project / "04_ROUGHCUT" / "roughcut.xml").getroot()
    audio_tracks = xml_root.findall("./sequence/media/audio/track")
    assert [track.findtext("enabled") for track in audio_tracks] == ["FALSE", "TRUE"]


def test_prepare_blocks_selected_unsupported_audio_before_instruction_analysis(
    synthetic_media, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(
        "vea.cli.preflight_media_streams",
        lambda media: media.diagnostics.append(
            {
                "code": "audio_codec_unsupported",
                "severity": "error",
                "message": "오디오 스트림 1을 AAC 또는 PCM WAV로 재인코딩하세요.",
                "stream_index": 1,
            }
        ) or media.diagnostics,
    )
    project = tmp_path / "unsupported selected audio"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:03 유지",
            "--project-dir",
            str(project),
            "--transcribe-streams",
            "1",
            "--output-streams",
            "2",
        ]
    ) == 2
    assert not (project / "03_ANALYSIS" / "instructions.json").exists()
    assert "재인코딩하세요" in capsys.readouterr().out
    report = json.loads((project / "10_REPORTS" / "validation.json").read_text(encoding="utf-8"))
    assert any(issue["code"] == "audio_codec_unsupported" for issue in report["issues"])


def test_full_source_requires_stream_when_multiple_voice_tracks_are_selected(synthetic_media, tmp_path):
    project = tmp_path / "multiple full source project"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:03 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1,2",
        ]
    ) == 0
    with pytest.raises(ValueError, match="선택된 보이스가 여러 개"):
        cli._full_source_audio(project, None)
    assert cli._full_source_audio(project, 2) == (synthetic_media.resolve(), 2)


def test_preview_samples_cover_short_and_two_hour_recordings():
    assert preview_sample_positions(3.0, 12.0) == (0.0,)
    assert preview_sample_positions(7200.0, 12.0) == (0.0, 3594.0, 6828.6)


def test_vfr_source_is_blocked_until_cfr_proxy_and_map_exist(synthetic_media, tmp_path, monkeypatch):
    real_probe = probe_media

    def mark_source_as_vfr(source):
        media = real_probe(source)
        if Path(source).resolve() == synthetic_media.resolve():
            media.video["is_vfr_heuristic"] = True
        return media

    monkeypatch.setattr("vea.cli.probe_media", mark_source_as_vfr)
    project = tmp_path / "vfr project"
    status = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
        ]
    )
    assert status == 2
    assert not (project / "04_ROUGHCUT" / "roughcut.xml").exists()
    assert "possible_vfr" in (project / "10_REPORTS" / "validation.json").read_text(encoding="utf-8")

    assert main(
        ["cfr-proxy", str(synthetic_media), "--project-dir", str(project), "--fps", "30"]
    ) == 0
    proxy = project / "01_SOURCE" / f"{synthetic_media.stem}_cfr_30-1.mp4"
    converted = probe_media(proxy)
    assert not converted.video["is_vfr_heuristic"]
    assert converted.video["frame_rate"] == "30"
    project_metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert project_metadata["source_file"] == str(proxy.resolve())

    prepare_status = main(
        [
            "prepare",
            "--source",
            str(proxy),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
        ]
    )
    assert prepare_status == 2  # No audio stream was present to select.
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    assert edit_map["cfr_conversion"]["source_time_to_proxy_frame"]["formula"].startswith("round_fraction")
    assert (project / "03_ANALYSIS" / "cfr_time_map.json").is_file()


def test_cfr_proxy_preserves_all_audio_streams(synthetic_media, tmp_path):
    result = create_cfr_proxy(synthetic_media, tmp_path / "cfr-proxy.mp4", fps=30)
    proxy = probe_media(result["proxy"])
    assert len(proxy.audio_streams) == 2
    assert [stream.audio_ordinal for stream in proxy.audio_streams] == [0, 1]
    assert result["mapping"]["audio_policy"].startswith("all source audio streams mapped")


def test_cfr_proxy_command_writes_into_project_source_folder(synthetic_media, tmp_path):
    project = tmp_path / "proxy project"
    assert main(
        ["cfr-proxy", str(synthetic_media), "--project-dir", str(project), "--fps", "30"]
    ) == 0
    proxy = project / "01_SOURCE" / f"{synthetic_media.stem}_cfr_30-1.mp4"
    assert proxy.is_file()
    assert Path(str(proxy) + ".vea-cfr-map.json").is_file()


def test_relink_updates_cfr_map_proxy_reference(synthetic_media, tmp_path):
    project = tmp_path / "cfr relink project"
    proxy = project / "01_SOURCE" / "cfr.mp4"
    create_cfr_proxy(synthetic_media, proxy, fps=30)
    assert main(
        [
            "prepare",
            "--source",
            str(proxy),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
            "--include-source",
            "--hash-media",
        ]
    ) == 0
    replacement_dir = tmp_path / "moved"
    replacement_dir.mkdir()
    replacement = replacement_dir / proxy.name
    shutil.copy2(proxy, replacement)

    # Same layout, different bytes: rejecting the SHA must not rewrite anything.
    bad = tmp_path / "different-bytes.mkv"
    bad.write_bytes(synthetic_media.read_bytes() + b"different content")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
              for p in project.rglob("*") if p.is_file()}
    assert main(["relink", str(project), "--source", str(bad)]) == 1
    for path, state in before.items():
        assert (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode) == state

    assert main(["relink", str(project), "--source", str(replacement)]) == 0
    mapping = json.loads((project / "03_ANALYSIS" / "cfr_time_map.json").read_text(encoding="utf-8"))
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    assert mapping["proxy_path"] == str(replacement.resolve())
    assert manifest["source_conversion"]["proxy_path"] == str(replacement.resolve())


def test_benchmark_decodes_bounded_sample_with_one_thread(synthetic_media):
    result = benchmark_media(synthetic_media, sample_seconds=1.0)
    assert result["sample_duration_seconds"] == 1.0
    assert result["decoded_frames"] > 0
    assert result["ffmpeg_threads"] == 1
    assert result["output"] == "discarded via null muxer"


def test_benchmark_command_writes_only_to_project_report_folder(synthetic_media, tmp_path):
    project = tmp_path / "benchmark project"
    status = main(
        [
            "benchmark",
            str(synthetic_media),
            "--project-dir",
            str(project),
            "--seconds",
            "1",
        ]
    )
    report = project / "10_REPORTS" / "benchmark.json"
    assert status == 0
    assert report.is_file()
    assert json.loads(report.read_text(encoding="utf-8"))["ffmpeg_threads"] == 1


def test_prepare_disk_preflight_stops_before_generating_media(synthetic_media, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "vea.cli.disk_space_report",
        lambda _path, components: {
            "checked_path": str(tmp_path),
            "available_bytes": 100,
            "components_bytes": components,
            "estimated_required_bytes": 1000,
            "safety_reserve_bytes": 512 * 1024**2,
            "minimum_free_bytes": 512 * 1024**2 + 1000,
            "sufficient": False,
        },
    )
    project = tmp_path / "low-space project"
    status = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
        ]
    )
    assert status == 1
    assert (project / "10_REPORTS" / "prepare-disk-preflight.json").is_file()
    assert not list((project / "05_AUDIO" / "previews").glob("*.wav"))
    assert not (project / "04_ROUGHCUT" / "roughcut.xml").exists()


def test_voice_roughcut_respects_stream_and_frame_boundaries(synthetic_media, tmp_path):
    media = probe_media(synthetic_media)
    delayed = media.audio_streams[1]
    outputs = build_voice_roughcut(media, _clips(Path(media.path)), [delayed.global_index], tmp_path / "audio")
    assert len(outputs) == 2
    mix = tmp_path / "audio" / "roughcut_voice.wav"
    with wave.open(str(mix), "rb") as wav:
        assert wav.getframerate() == 48000
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 72000
        raw = wav.readframes(wav.getnframes())
    samples = memoryview(raw).cast("h")
    first_quarter = samples[:12000]
    next_quarter = samples[24000:36000]
    assert max(map(abs, first_quarter)) < 100
    assert max(map(abs, next_quarter)) > 1000


def test_range_audio_mute_applies_to_voice_stems_and_editable_xml(synthetic_media, tmp_path):
    media = probe_media(synthetic_media)
    clip = _clips(Path(media.path))[0]
    clip.mute_audio = True
    outputs = build_voice_roughcut(media, [clip], [media.audio_streams[0].global_index], tmp_path / "muted")
    with wave.open(str(outputs[-1]), "rb") as wav:
        samples = memoryview(wav.readframes(wav.getnframes())).cast("h")
    assert max(map(abs, samples)) == 0

    path = export_fcp7_xml(tmp_path / "muted.xml", media, [clip], FrameRate.parse(30))
    root = ET.parse(path).getroot()
    video_clip = root.find(".//sequence/media/video/track/clipitem")
    audio_clip = root.find(".//sequence/media/audio/track/clipitem")
    assert video_clip is not None and video_clip.findtext("enabled") == "TRUE"
    assert audio_clip is not None and audio_clip.findtext("enabled") == "FALSE"


def test_xmeml_has_independent_video_and_audio_clips(synthetic_media, tmp_path):
    media = probe_media(synthetic_media)
    fps = FrameRate.parse(30)
    path = export_fcp7_xml(tmp_path / "roughcut.xml", media, _clips(Path(media.path)), fps)
    from xml.etree import ElementTree as ET

    root = ET.parse(path).getroot()
    assert root.tag == "xmeml"
    assert len(root.findall(".//sequence/media/video/track/clipitem")) == 2
    assert len(root.findall(".//sequence/media/audio/track")) == 2
    assert len(root.findall(".//sequence/media/audio/track/clipitem")) == 4
    assert root.findtext(".//sequence/duration") == "45"


def test_prepare_blocks_conflicting_instructions_until_reviewed(synthetic_media, tmp_path, capsys):
    project = tmp_path / "conflict project"
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:02 무음 포함 그대로 보존\n00:00:01~00:00:02 삭제\n00:00:02~00:00:03 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    )
    assert code == 2
    # The valid third range must not silently become a partial rough cut.
    assert not (project / "04_ROUGHCUT" / "edit_map.json").exists()
    assert not (project / "04_ROUGHCUT" / "roughcut.xml").exists()
    instructions = json.loads((project / "03_ANALYSIS" / "instructions.json").read_text(encoding="utf-8"))
    assert [edit["validation_status"] for edit in instructions["edits"]] == ["conflict", "conflict", "valid"]
    assert instructions["edits"][0]["preserve"] is True
    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["stages"]["timeline"]["status"] == "needs_review"
    assert "instruction_conflict" in (project / "10_REPORTS" / "validation.md").read_text(encoding="utf-8")
    assert "러프컷 생성을 막았습니다" in capsys.readouterr().out


@pytest.mark.parametrize("bad_row", [{"source_in": 1, "source_out": "bad", "action": "preserve"}, {"source_in": 1, "action": "preserve"}])
def test_prepare_blocks_unreadable_structured_row_next_to_valid_rows(synthetic_media, tmp_path, bad_row):
    project = tmp_path / "structured project"
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            json.dumps({"edits": [{"source_in": 0, "source_out": 1, "action": "keep"}, bad_row]}),
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    )
    assert code == 2
    assert not (project / "04_ROUGHCUT" / "edit_map.json").exists()
    assert not (project / "04_ROUGHCUT" / "roughcut.xml").exists()
    instructions = json.loads((project / "03_ANALYSIS" / "instructions.json").read_text(encoding="utf-8"))
    assert [edit["validation_status"] for edit in instructions["edits"]] == ["valid", "invalid"]


def test_prepare_records_preserved_ranges_in_edit_map(synthetic_media, tmp_path):
    project = tmp_path / "preserve project"
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지\n00:00:01~00:00:02 자르지 말고 그대로 보존",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    )
    assert code == 0
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    assert [clip["preserve"] for clip in edit_map["clips"]] == [False, True]


def test_prepare_builds_manifest_edit_map_audio_and_checkpoint(synthetic_media, tmp_path):
    project = tmp_path / "video project"
    external_config = tmp_path / "local-config.toml"
    external_config.write_text('[project]\nsequence_fps = "30"\nhash_media = true\n', encoding="utf-8")
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지\n00:00:01~00:00:02 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
            "--config",
            str(external_config),
        ]
    )
    assert code == 0
    assert (project / "04_ROUGHCUT" / "roughcut.xml").is_file()
    assert (project / "04_ROUGHCUT" / "edit_map.json").is_file()
    assert (project / "05_AUDIO" / "roughcut_voice.wav").is_file()
    assert (project / "manifest.json").is_file()
    assert (project / "checkpoint.json").is_file()
    assert (project / "validation.md").is_file()
    codex_report = project / "10_REPORTS" / "codex_handoff.md"
    assert codex_report.is_file()
    report_text = codex_report.read_text(encoding="utf-8")
    assert "작업 기록의 검색·생성·수정은 VEA 프로그램이 아니라 담당 에이전트" in report_text
    assert "Codex" not in report_text
    assert "Notion" not in report_text
    request = json.loads((project / "02_INSTRUCTIONS" / "request.json").read_text(encoding="utf-8"))
    assert request["config_file"] == "config.toml"
    assert request["hash_media"] is True
    source_fingerprint = json.loads((project / "project.json").read_text(encoding="utf-8"))["source_fingerprint"]
    assert source_fingerprint["hash_mode"] == "sha256"
    assert len(source_fingerprint["sha256"]) == 64
    assert (project / "config.toml").is_file()
    assert any(item["path"] == "config.toml" for item in json.loads((project / "manifest.json").read_text(encoding="utf-8"))["assets"])
    assert any(item["path"] == "10_REPORTS/codex_handoff.md" for item in json.loads((project / "manifest.json").read_text(encoding="utf-8"))["assets"])

    media = probe_media(synthetic_media)
    synthetic_media.unlink()
    manifest = finalize_handoff(project, media.path, media, _clips(Path(media.path)), FrameRate.parse(30))
    assert manifest["source"]["path"] == str(media.path)
    assert all(item["path"] != "checkpoint.json" for item in manifest["assets"])


def test_default_prepare_uses_sha256_input_fingerprints(synthetic_media, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_load_config", lambda *_args, **_kwargs: {"project": {}, "audio": {}})
    project = tmp_path / "default hash project"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    ) == 0
    request = json.loads((project / "02_INSTRUCTIONS" / "request.json").read_text(encoding="utf-8"))
    source_fingerprint = json.loads((project / "project.json").read_text(encoding="utf-8"))["source_fingerprint"]
    assert request["hash_media"] is True
    assert source_fingerprint["hash_mode"] == "sha256"
    assert len(source_fingerprint["sha256"]) == 64


def test_resume_preserves_legacy_stat_fingerprint_policy(synthetic_media, tmp_path):
    project = tmp_path / "legacy stat project"
    config = tmp_path / "legacy config.toml"
    config.write_text('[project]\nsequence_fps = "30"\nhash_media = false\n', encoding="utf-8")
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
            "--config",
            str(config),
        ]
    ) == 0

    request_path = project / "02_INSTRUCTIONS" / "request.json"
    request = json.loads(request_path.read_text(encoding="utf-8"))
    assert request["hash_media"] is False
    fingerprint_before = json.loads((project / "project.json").read_text(encoding="utf-8"))["source_fingerprint"]
    assert fingerprint_before["hash_mode"] == "stat"
    selection_before = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))

    # Simulate an older saved configuration that had no hash_media option and
    # therefore acquires today's hash-enabled default when it is loaded.
    (project / "config.toml").write_text('[project]\nsequence_fps = "30"\n', encoding="utf-8")
    assert main(["resume", str(project)]) == 0

    fingerprint_after = json.loads((project / "project.json").read_text(encoding="utf-8"))["source_fingerprint"]
    tracks = json.loads((project / "03_ANALYSIS" / "tracks.json").read_text(encoding="utf-8"))
    selection_after = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert fingerprint_after == fingerprint_before
    assert tracks["source_fingerprint"] == fingerprint_before
    assert selection_after == selection_before


@pytest.mark.parametrize("damage", ["missing", "corrupted"])
def test_resume_rebuilds_voice_tracks_record_for_default_transcription(
    synthetic_media, tmp_path, damage
):
    project = tmp_path / f"voice tracks {damage} project"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    ) == 0

    voice_tracks_path = project / "05_AUDIO" / "voice_tracks.json"
    if damage == "missing":
        voice_tracks_path.unlink()
    else:
        voice_tracks_path.write_text('{"damaged": true}\n', encoding="utf-8")

    assert main(["resume", str(project)]) == 0
    assert voice_tracks_path.is_file()
    transcriber.validate_default_roughcut_selection(project)
    audio_stage = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"][
        "audio_roughcut"
    ]
    assert str(voice_tracks_path.resolve()) in audio_stage["outputs"]
    assert any(item["path"] == str(voice_tracks_path.resolve()) for item in audio_stage["output_fingerprints"])


def test_transcribe_refuses_stale_roughcut_when_transcribe_selection_is_cleared(
    synthetic_media, tmp_path, capsys
):
    project = tmp_path / "cleared voice selection project"
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
        ]
    ) == 0
    stale_wav = project / "05_AUDIO" / "roughcut_voice.wav"
    assert stale_wav.is_file()

    assert main(
        [
            "select-audio",
            str(project),
            "--transcribe-streams",
            "",
            "--output-streams",
            "2",
        ]
    ) == 0
    assert main(["resume", str(project)]) == 0
    # Prepare records the empty current selection but leaves old files for review.
    assert stale_wav.is_file()
    voice_tracks = json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8"))
    assert voice_tracks["transcribe_global_stream_indexes"] == [1]

    assert main(["transcribe", str(project), "--allow-non-windows"]) == 1
    assert "전사 대상 오디오 스트림이 비어 있습니다" in capsys.readouterr().err


@pytest.mark.parametrize("manual_fps", [None, "30"], ids=["no_manual_fps", "manual_fps"])
def test_prepare_handles_missing_probe_fps_with_validation_or_manual_recovery(
    synthetic_media, tmp_path, monkeypatch, manual_fps
):
    original_probe = cli.probe_media

    def probe_without_frame_rate(path):
        media = original_probe(path)
        assert media.video is not None
        media.video["frame_rate"] = None
        return media

    monkeypatch.setattr(cli, "probe_media", probe_without_frame_rate)
    project = tmp_path / ("missing fps " + (manual_fps or "report"))
    argv = [
        "prepare",
        "--source",
        str(synthetic_media),
        "--instructions",
        "00:00:00~00:00:01 유지",
        "--project-dir",
        str(project),
    ]
    if manual_fps is not None:
        argv.extend(["--fps", manual_fps, "--audio-streams", "1"])

    code = main(argv)
    if manual_fps is None:
        assert code == 2
        report = json.loads((project / "10_REPORTS" / "validation.json").read_text(encoding="utf-8"))
        (issue,) = [item for item in report["issues"] if item["code"] == "frame_rate_missing"]
        assert "--fps" in issue["message"]
        assert "CFR" in issue["message"]
        assert not (project / "03_ANALYSIS" / "instructions.json").exists()
    else:
        assert code == 0
        edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
        assert edit_map["fps"] == {"numerator": 30, "denominator": 1}
        assert (project / "05_AUDIO" / "roughcut_voice.wav").is_file()


def test_prepare_reuses_valid_probe_and_parse_checkpoints(synthetic_media, tmp_path, monkeypatch):
    project = tmp_path / "cached project"
    probe_calls = 0
    parse_calls = 0
    real_probe = cli.probe_media
    real_parse = cli.parse_instructions

    def counted_probe(*args, **kwargs):
        nonlocal probe_calls
        probe_calls += 1
        return real_probe(*args, **kwargs)

    def counted_parse(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(cli, "probe_media", counted_probe)
    monkeypatch.setattr(cli, "parse_instructions", counted_parse)

    def prepare(instructions):
        return main(
            [
                "prepare",
                "--source",
                str(synthetic_media),
                "--instructions",
                instructions,
                "--project-dir",
                str(project),
                "--audio-streams",
                "1",
            ]
        )

    initial_instructions = "00:00:00~00:00:01 유지\n00:00:01~00:00:02 유지"
    assert prepare(initial_instructions) == 0
    assert (probe_calls, parse_calls) == (1, 1)

    assert prepare(initial_instructions) == 0
    assert (probe_calls, parse_calls) == (1, 1)

    # A present but malformed analysis artifact must invalidate the cache.
    (project / "03_ANALYSIS" / "media_info.json").write_text("{bad json", encoding="utf-8")
    assert prepare(initial_instructions) == 0
    assert (probe_calls, parse_calls) == (2, 1)

    # A syntactically valid but wrong-shaped stream report is invalid too.
    (project / "03_ANALYSIS" / "tracks.json").write_text("[]", encoding="utf-8")
    assert prepare(initial_instructions) == 0
    assert (probe_calls, parse_calls) == (3, 1)

    # Source metadata changes invalidate the probe, while the unchanged parse
    # inputs remain reusable.
    stat = synthetic_media.stat()
    os.utime(synthetic_media, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert prepare(initial_instructions) == 0
    assert (probe_calls, parse_calls) == (4, 2)

    assert prepare("00:00:00~00:00:00.500 유지") == 0
    assert (probe_calls, parse_calls) == (4, 3)


@pytest.mark.parametrize("failure_stage", ["analysis", "output"])
def test_prepare_interruption_resumes_without_duplicate_cuts_or_source_mutation(
    synthetic_media, tmp_path, monkeypatch, failure_stage
):
    source_sha256 = hashlib.sha256(synthetic_media.read_bytes()).hexdigest()
    baseline = tmp_path / "baseline project"
    recovery = tmp_path / f"recovery project {failure_stage}"
    instructions = "00:00:00~00:00:01 유지\n00:00:01~00:00:02 유지"

    def prepare(project):
        return main(
            [
                "prepare",
                "--source",
                str(synthetic_media),
                "--instructions",
                instructions,
                "--project-dir",
                str(project),
                "--audio-streams",
                "1",
            ]
        )

    assert prepare(baseline) == 0
    if failure_stage == "analysis":
        real_parse = cli.parse_instructions
        interrupted = False

        def interrupt_parse(*args, **kwargs):
            nonlocal interrupted
            if not interrupted:
                interrupted = True
                raise KeyboardInterrupt
            return real_parse(*args, **kwargs)

        monkeypatch.setattr(cli, "parse_instructions", interrupt_parse)
        assert prepare(recovery) == 130
        assert (recovery / "03_ANALYSIS" / "voice_selection.json").is_file()
    else:
        real_export = cli.export_fcp7_xml
        interrupted = False

        def interrupt_export(*args, **kwargs):
            nonlocal interrupted
            result = real_export(*args, **kwargs)
            if not interrupted:
                interrupted = True
                raise KeyboardInterrupt
            return result

        monkeypatch.setattr(cli, "export_fcp7_xml", interrupt_export)
        assert prepare(recovery) == 130
        assert (recovery / "04_ROUGHCUT" / "roughcut.xml").is_file()

    assert main(["resume", str(recovery)]) == 0
    baseline_map = json.loads((baseline / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    recovered_map = json.loads((recovery / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    assert recovered_map["clips"] == baseline_map["clips"]
    baseline_xml = (baseline / "04_ROUGHCUT" / "roughcut.xml").read_bytes()
    recovered_xml = (recovery / "04_ROUGHCUT" / "roughcut.xml").read_bytes()
    assert recovered_xml == baseline_xml
    xml_root = ET.fromstring(recovered_xml)
    video_clips = xml_root.findall("./sequence/media/video/track/clipitem")
    clip_ids = [item.get("id") for item in video_clips]
    assert len(video_clips) == len(recovered_map["clips"]) == 2
    assert len(set(clip_ids)) == len(clip_ids)
    assert len(list((recovery / "04_ROUGHCUT").glob("roughcut.xml"))) == 1
    assert hashlib.sha256(synthetic_media.read_bytes()).hexdigest() == source_sha256


def test_receive_reuses_unique_existing_project_and_refuses_ambiguous_matches(synthetic_media, tmp_path):
    project = tmp_path / "existing client project"
    initialize_project(project, "existing client", synthetic_media)
    instruction_file = tmp_path / "client request.txt"
    instruction_file.write_text("00:00:00~00:00:01 유지", encoding="utf-8")
    args = [
        "receive",
        "--source",
        str(synthetic_media),
        "--instructions-file",
        str(instruction_file),
        "--search-root",
        str(tmp_path),
        "--audio-streams",
        "1",
    ]

    assert main(args) == 0
    assert (project / "04_ROUGHCUT" / "roughcut.xml").is_file()
    request_path = project / "02_INSTRUCTIONS" / "request.json"
    original_request = request_path.read_bytes()

    duplicate = tmp_path / "second project for same source"
    initialize_project(duplicate, "duplicate", synthetic_media)
    assert main(args) == 1
    assert request_path.read_bytes() == original_request
    assert not (duplicate / "02_INSTRUCTIONS" / "request.json").exists()


def test_two_hour_multitrack_source_prepares_three_sparse_cuts(tmp_path):
    source = tmp_path / "two hour source.mp4"
    command = [
        FFMPEG,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x90:rate=1:duration=7200",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=mono:sample_rate=8000:duration=7200",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=8000:duration=7200",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-map",
        "2:a:0",
        "-c:v",
        "mpeg4",
        "-q:v",
        "15",
        "-r",
        "1",
        "-fps_mode",
        "cfr",
        "-c:a",
        "aac",
        "-b:a",
        "12k",
        "-t",
        "7200",
        "-shortest",
        "-video_track_timescale",
        "90000",
        str(source),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 2시간 합성 소스 생성 실패: {result.stderr}")

    source_stat = source.stat()
    media = probe_media(source)
    assert media.duration == pytest.approx(7200, abs=0.1)
    assert media.video is not None and not media.video["is_vfr_heuristic"]
    assert [stream.global_index for stream in media.audio_streams] == [1, 2]

    project = tmp_path / "two hour project"
    assert main(
        [
            "prepare",
            "--source",
            str(source),
            "--instructions",
            "00:00:10~00:00:20 유지\n00:59:50~01:00:10 유지\n01:59:30~01:59:50 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "2",
        ]
    ) == 0
    assert main(["verify", str(project)]) == 0

    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    assert len(edit_map["clips"]) == 3
    assert edit_map["source_duration_seconds"] == pytest.approx(7200, abs=0.1)
    assert checkpoint["stages"]["audio_roughcut"]["status"] == "completed"
    assert checkpoint["stages"]["handoff"]["status"] == "completed"
    with wave.open(str(project / "05_AUDIO" / "roughcut_voice.wav"), "rb") as output:
        assert output.getframerate() == 48000
        assert output.getnframes() / output.getframerate() == pytest.approx(50.0, abs=0.01)
    assert source.is_file()
    assert (source.stat().st_size, source.stat().st_mtime_ns) == (source_stat.st_size, source_stat.st_mtime_ns)


def test_prepare_creates_spread_audio_previews_when_tracks_need_review(synthetic_media, tmp_path):
    project = tmp_path / "unselected project"
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
        ]
    )
    assert code == 2
    previews = list((project / "05_AUDIO" / "previews").glob("*.wav"))
    assert len(previews) == 2
    handoff = (project / "10_REPORTS" / "codex_handoff.md").read_text(encoding="utf-8")
    assert "vea select-audio PROJECT --transcribe-streams INDEX --output-streams INDEX" in handoff
    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["stages"]["audio_previews"]["status"] == "completed"


def test_relink_updates_project_references_and_premiere_xml_for_matching_source(synthetic_media, tmp_path):
    project = tmp_path / "relink project"
    prepared = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
            "--hash-media",
        ]
    )
    assert prepared == 0
    replacement = tmp_path / "replacement-name.mkv"
    shutil.copy2(synthetic_media, replacement)

    assert main(["relink", str(project), "--source", str(replacement)]) == 0
    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
    xml = ET.parse(project / "04_ROUGHCUT" / "roughcut.xml").getroot()

    assert metadata["source_file"] == str(replacement.resolve())
    assert edit_map["clips"][0]["source_file"] == str(replacement.resolve())
    assert xml.findtext(".//file/pathurl") == replacement.resolve().as_uri()
    assert manifest["relinking"]["status"] == "sha256_verified"
    assert main(["verify", str(project)]) == 0


def test_relink_requires_confirmation_without_saved_content_hash(synthetic_media, tmp_path):
    project = tmp_path / "structural relink project"
    fast_config = tmp_path / "fast fingerprint.toml"
    fast_config.write_text("[project]\nhash_media = false\n", encoding="utf-8")
    assert main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(project),
            "--audio-streams",
            "1",
            "--config",
            str(fast_config),
        ]
    ) == 0
    replacement = tmp_path / "replacement.mkv"
    shutil.copy2(synthetic_media, replacement)

    assert main(["relink", str(project), "--source", str(replacement)]) == 1
    original_path = json.loads((project / "project.json").read_text(encoding="utf-8"))["source_file"]
    assert original_path == str(synthetic_media.resolve())

    assert main(["relink", str(project), "--source", str(replacement), "--confirm-structural-match"]) == 2
    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert metadata["source_relink"]["match"] == "technical_signature_only_user_confirmed"
    assert main(["verify", str(project)]) == 2


@pytest.mark.parametrize("failure_stage", ["metadata", "xml", "csv", "copy", "handoff", "checkpoint", "report", "rollback", "backup", "post_replace_interrupt"])
def test_relink_recovers_all_outputs(synthetic_media, tmp_path, monkeypatch, capsys, failure_stage):
    from vea import relink, relink_recovery
    project = tmp_path / "recovery"
    assert main(["prepare", "--source", str(synthetic_media), "--instructions",
                 "00:00:00~00:00:01 유지", "--project-dir", str(project),
                 "--audio-streams", "1", "--hash-media", "--include-source"]) == 0
    replacement = tmp_path / "new-name.mkv"
    shutil.copy2(synthetic_media, replacement)
    before = {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}
    source_bytes = synthetic_media.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("injected failure")

    if failure_stage == "post_replace_interrupt":
        original_replace = os.replace
        interrupted = False
        def replace_then_interrupt(source, target):
            nonlocal interrupted
            result = original_replace(source, target)
            if Path(target) == project / "project.json" and not interrupted:
                interrupted = True
                raise KeyboardInterrupt()
            return result
        monkeypatch.setattr(os, "replace", replace_then_interrupt)
    elif failure_stage == "backup":
        monkeypatch.setattr(relink_recovery.shutil, "copy2", fail)
    elif failure_stage == "metadata":
        original = relink.atomic_write_json
        def fail_midway(path, value):
            if Path(path).name == "tracks.json":
                fail()
            original(path, value)
        monkeypatch.setattr(relink, "atomic_write_json", fail_midway)
    elif failure_stage == "xml":
        monkeypatch.setattr(relink, "_atomic_write_bytes", fail)
    elif failure_stage == "csv":
        monkeypatch.setattr(relink, "write_cuts_csv", fail)
    elif failure_stage == "copy":
        from vea import package
        def partial_copy(source, project_dir, enabled):
            target = Path(project_dir) / "01_SOURCE" / f".{Path(source).name}.copying"
            from vea.write_tracking import prepare_write
            prepare_write(target)
            target.write_bytes(b"partial copy")
            fail()
        monkeypatch.setattr(package, "maybe_copy_source", partial_copy)
    elif failure_stage == "handoff":
        original = cli.finalize_handoff
        def fail_after_handoff(*args, **kwargs):
            original(*args, **kwargs)
            fail()
        monkeypatch.setattr(cli, "finalize_handoff", fail_after_handoff)
    elif failure_stage == "checkpoint":
        monkeypatch.setattr(cli.Checkpoint, "complete", fail)
    else:
        monkeypatch.setattr(cli, "refresh_codex_handoff_report", fail)
        if failure_stage == "rollback":
            monkeypatch.setattr(relink_recovery, "atomic_write_bytes", fail)
    expected_code = 130 if failure_stage == "post_replace_interrupt" else 1
    assert main(["relink", str(project), "--source", str(replacement)]) == expected_code
    output = capsys.readouterr()
    if failure_stage == "rollback":
        assert "RELINK_ROLLBACK_FAILED" in output.err
    else:
        after = {p.relative_to(project): p.read_bytes() for p in project.rglob("*")
                 if p.is_file() and "relink_backups" not in p.parts}
        assert after == before
        if failure_stage != "backup":
            assert "RELINK_ROLLED_BACK" in output.err
    assert synthetic_media.read_bytes() == source_bytes
    assert replacement.read_bytes() == source_bytes
    backups = list((project / "relink_backups").glob("before-relink-*"))
    assert len(backups) == 1
    if failure_stage != "backup":
        assert (backups[0] / "project.json").read_bytes() == before[Path("project.json")]


def test_prepare_rejects_sequence_fps_that_differs_from_source(synthetic_media, tmp_path):
    config = tmp_path / "mismatched-fps.toml"
    config.write_text('[project]\nsequence_fps = "25"\n', encoding="utf-8")
    code = main(
        [
            "prepare",
            "--source",
            str(synthetic_media),
            "--instructions",
            "00:00:00~00:00:01 유지",
            "--project-dir",
            str(tmp_path / "mismatched-project"),
            "--config",
            str(config),
        ]
    )
    assert code == 1
    assert not (tmp_path / "mismatched-project" / "04_ROUGHCUT" / "roughcut.xml").exists()


@pytest.mark.parametrize("command", ["prepare", "receive", "roughcut", "resume"])
def test_regeneration_snapshots_pair_before_writes(synthetic_media, tmp_path, monkeypatch, command):
    project = tmp_path / "project"
    prepare = ["prepare", "--source", str(synthetic_media), "--instructions", "00:00:00~00:00:01 유지", "--project-dir", str(project), "--audio-streams", "1"]
    assert main(prepare) == 0
    paths = [project / "04_ROUGHCUT" / name for name in ("edit_map.json", "cuts.csv")]
    before = [path.read_bytes() for path in paths]
    argv = [command] + prepare[1:] if command in {"prepare", "receive"} else [command, str(project)]
    assert main(argv) == 0
    snapshot = next((project / "04_ROUGHCUT" / "snapshots").iterdir())
    assert [(snapshot / path.name).read_bytes() for path in paths] == before
    copies = 0
    real_copy = shutil.copy2

    def fail_second(source, target):
        nonlocal copies
        copies += 1
        if copies == 2:
            raise OSError("injected snapshot failure")
        return real_copy(source, target)

    for path in paths:
        path.write_bytes(b"previous distinct artifact")
    before = [path.read_bytes() for path in paths]
    monkeypatch.setattr("vea.output_guard.shutil.copy2", fail_second)
    assert main(argv) == 1
    assert [path.read_bytes() for path in paths] == before
    assert len(list((project / "04_ROUGHCUT" / "snapshots").iterdir())) == 1


def _clip_ranges(project: Path) -> list[tuple[int, int, int, int, int]]:
    edit_map = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))
    return [
        (
            clip["ordering"],
            clip["source_in_frame"],
            clip["source_out_frame"],
            clip["timeline_start_frame"],
            clip["timeline_end_frame"],
        )
        for clip in edit_map["clips"]
    ]


def test_client_profiles_switch_a_b_a_without_leak_and_reproduce_ranges(synthetic_media, tmp_path, capsys):
    """R4: A → B → A on the same source keeps settings apart and repeats A exactly."""
    store = tmp_path / "profile store"
    reference = tmp_path / "reference project"
    instructions = "00:00:00.5~00:00:01 유지\n00:00:01.5~00:00:02.5 유지"
    # Review the tracks once, then save the reviewed choice as channel A's rule.
    assert main(["prepare", "--source", str(synthetic_media), "--instructions", instructions, "--project-dir", str(reference)]) == 2
    assert main(["select-audio", str(reference), "--transcribe-streams", "1", "--output-streams", "1"]) == 0
    assert main(
        [
            "client-profile", "create", "channel-a", "--store", str(store),
            "--track-rule-from", str(reference),
            "--padding-before", "0.2", "--padding-after", "0.2", "--min-gap", "1.2",
        ]
    ) == 0
    rule_a = json.loads((store / "channel-a" / "v0001.json").read_text(encoding="utf-8"))["settings"]["audio_track_rule"]
    assert main(["client-profile", "clone", "channel-a", "channel-b", "--store", str(store)]) == 0
    settings_b = tmp_path / "b.json"
    settings_b.write_text(
        json.dumps(
            {
                "audio_track_rule": {**rule_a, "transcribe_stream_indexes": [2], "output_stream_indexes": [2]},
                "cut_padding": {"before_seconds": "0", "after_seconds": "0"},
                "glossary": {"terms": ["채널B"], "corrections": []},
            }
        ),
        encoding="utf-8",
    )
    assert main(["client-profile", "update", "channel-b", "--store", str(store), "--settings-json", str(settings_b)]) == 0

    project = tmp_path / "shared project"

    def run(profile: str) -> dict:
        code = main(
            [
                "prepare", "--source", str(synthetic_media), "--instructions", instructions,
                "--project-dir", str(project), "--client-profile", profile, "--client-profile-store", str(store),
            ]
        )
        assert code == 0
        return {
            "ranges": _clip_ranges(project),
            "selection": json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8")),
            "snapshot": json.loads((project / "02_INSTRUCTIONS" / "client_profile.json").read_text(encoding="utf-8")),
            "request": json.loads((project / "02_INSTRUCTIONS" / "request.json").read_text(encoding="utf-8")),
            "voice_tracks": json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8")),
        }

    first_a = run("channel-a")
    b = run("channel-b")
    second_a = run("channel-a")

    # A pads each kept range by 0.2s (6 frames); B has no padding.
    assert first_a["ranges"] == [(1, 9, 36, 0, 27), (2, 39, 81, 27, 69)]
    assert b["ranges"] == [(1, 15, 30, 0, 15), (2, 45, 75, 15, 45)]
    # Same input, version and settings: identical output ranges and order.
    assert second_a["ranges"] == first_a["ranges"]
    assert first_a["selection"]["transcribe_global_stream_indexes"] == [1]
    assert b["selection"]["transcribe_global_stream_indexes"] == [2]
    assert b["selection"]["output_global_stream_indexes"] == [2]
    assert second_a["selection"]["transcribe_global_stream_indexes"] == [1]
    assert second_a["selection"]["output_global_stream_indexes"] == [1]
    assert second_a["voice_tracks"]["transcribe_global_stream_indexes"] == [1]
    assert second_a["snapshot"] == first_a["snapshot"]
    assert second_a["request"]["client_profile"] == first_a["request"]["client_profile"]
    # No B value survives in the second A run.
    leaked = json.dumps(
        {key: second_a[key] for key in ("snapshot", "request", "selection")}, ensure_ascii=False, sort_keys=True
    )
    assert b["snapshot"]["content_hash"] not in leaked
    assert "채널B" not in leaked
    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert metadata["client_profile"]["profile_id"] == "channel-a"
    assert metadata["client_profile"]["track_rule"] == "applied"
    capsys.readouterr()
    assert main(["client-profile", "status", str(project), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["profile_id"] == "channel-a"

    # roughcut reuses the project snapshot, not a newer store version.
    assert main(["client-profile", "update", "channel-a", "--store", str(store), "--padding-after", "0.5"]) == 0
    assert main(["roughcut", str(project)]) == 0
    assert _clip_ranges(project) == first_a["ranges"]

    # A plain prepare without --client-profile applies no profile at all.
    assert main(["prepare", "--source", str(synthetic_media), "--instructions", instructions, "--project-dir", str(project)]) == 2
    request = json.loads((project / "02_INSTRUCTIONS" / "request.json").read_text(encoding="utf-8"))
    assert "client_profile" not in request
    assert "client_profile" not in json.loads((project / "project.json").read_text(encoding="utf-8"))
    selection = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert selection["transcribe_global_stream_indexes"] == []
    assert "selected_from" not in selection


def test_client_profile_track_rule_requires_reselection_for_new_track_layout(synthetic_media, tmp_path, capsys):
    store = tmp_path / "store"
    reference = tmp_path / "reference"
    instructions = "00:00:00~00:00:01 유지"
    assert main(["prepare", "--source", str(synthetic_media), "--instructions", instructions, "--project-dir", str(reference)]) == 2
    assert main(["select-audio", str(reference), "--transcribe-streams", "1", "--output-streams", "1,2"]) == 0
    assert main(["client-profile", "create", "channel-a", "--store", str(store), "--track-rule-from", str(reference)]) == 0

    single_track = tmp_path / "single track.mkv"
    result = subprocess.run(
        [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-map", "0:v:0", "-map", "1:a:0", "-t", "2", "-c:v", "mpeg4", "-q:v", "8", "-c:a", "pcm_s16le",
            str(single_track),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"현재 FFmpeg 빌드에서 합성 소스 생성 실패: {result.stderr}")
    project = tmp_path / "new layout"
    capsys.readouterr()
    code = main(
        [
            "prepare", "--source", str(single_track), "--instructions", instructions, "--project-dir", str(project),
            "--client-profile", "channel-a", "--client-profile-store", str(store),
        ]
    )
    output = capsys.readouterr().out
    assert code == 2
    assert "트랙을 다시 선택하세요" in output
    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert metadata["client_profile"]["track_rule"] == "track_layout_mismatch"
    assert not (project / "03_ANALYSIS" / "voice_selection.json").exists()
    # After a person reselects, the same profile still drives padding/silence.
    assert main(["select-audio", str(project), "--transcribe-streams", "1", "--output-streams", "1"]) == 0
    assert main(["resume", str(project)]) == 0
    assert json.loads((project / "02_INSTRUCTIONS" / "request.json").read_text(encoding="utf-8"))["client_profile"]["profile_id"] == "channel-a"


def _profiles_with_rules(synthetic_media, tmp_path, rules: dict[str, tuple[list[int], list[int]]]) -> Path:
    """Create one client profile per rule on the synthetic source's track layout."""
    store = tmp_path / "rule store"
    reference = tmp_path / "rule reference"
    assert main(
        ["prepare", "--source", str(synthetic_media), "--instructions", "00:00:00~00:00:01 유지", "--project-dir", str(reference)]
    ) == 2
    assert main(["select-audio", str(reference), "--transcribe-streams", "1", "--output-streams", "1"]) == 0
    signature = json.loads((reference / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))["track_signature"]
    for name, (transcribe, output) in rules.items():
        settings = tmp_path / f"{name}.json"
        settings.write_text(
            json.dumps(
                {
                    "audio_track_rule": {
                        "track_signature": signature,
                        "transcribe_stream_indexes": transcribe,
                        "output_stream_indexes": output,
                    }
                }
            ),
            encoding="utf-8",
        )
        assert main(["client-profile", "create", name, "--store", str(store), "--settings-json", str(settings)]) == 0
    return store


def _prepare_with_profile(source: Path, project: Path, store: Path, profile: str, *extra: str) -> dict:
    assert main(
        [
            "prepare", "--source", str(source), "--instructions", "00:00:00~00:00:01 유지",
            "--project-dir", str(project), "--client-profile", profile, "--client-profile-store", str(store), *extra,
        ]
    ) == 0
    selection = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    voice_tracks = json.loads((project / "05_AUDIO" / "voice_tracks.json").read_text(encoding="utf-8"))
    return {
        "selection": (selection["transcribe_global_stream_indexes"], selection["output_global_stream_indexes"]),
        "sources": selection.get("selected_from_by_side"),
        "voice_tracks": (voice_tracks["transcribe_global_stream_indexes"], voice_tracks["output_global_stream_indexes"]),
    }


def test_explicit_transcribe_choice_keeps_profile_origin_of_output_side(synthetic_media, tmp_path):
    """R4 review: overriding one side must not turn the other side's profile value into a lasting choice."""
    store = _profiles_with_rules(synthetic_media, tmp_path, {"channel-a": ([1], [1]), "channel-b": ([2], [2])})
    project = tmp_path / "one side override"

    assert _prepare_with_profile(synthetic_media, project, store, "channel-a")["selection"] == ([1], [1])
    overridden = _prepare_with_profile(synthetic_media, project, store, "channel-a", "--transcribe-streams", "2")
    assert overridden["selection"] == ([2], [1])
    assert overridden["sources"]["transcribe"] is None
    assert overridden["sources"]["output"]["profile_id"] == "channel-a"

    switched = _prepare_with_profile(synthetic_media, project, store, "channel-b")
    # The person's transcribe choice stays; A's output value is not reused under B.
    assert switched["selection"] == ([2], [2])
    assert switched["voice_tracks"] == ([2], [2])
    assert switched["sources"]["output"]["profile_id"] == "channel-b"

    back = _prepare_with_profile(synthetic_media, project, store, "channel-a")
    assert back["selection"] == ([2], [1])
    assert back["voice_tracks"] == ([2], [1])
    assert back["sources"]["output"]["profile_id"] == "channel-a"

    # Without a profile, no profile-derived side survives.
    assert main(
        ["prepare", "--source", str(synthetic_media), "--instructions", "00:00:00~00:00:01 유지", "--project-dir", str(project)]
    ) == 0
    selection = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert (selection["transcribe_global_stream_indexes"], selection["output_global_stream_indexes"]) == ([2], [])
    assert "selected_from_by_side" not in selection


def test_output_only_profile_switch_updates_voice_tracks_record(synthetic_media, tmp_path):
    """R4 review: same transcribe streams and cuts, different output streams (A → B → A)."""
    store = _profiles_with_rules(synthetic_media, tmp_path, {"channel-a": ([1], [1]), "channel-b": ([1], [2])})
    project = tmp_path / "output only switch"
    wav = project / "05_AUDIO" / "roughcut_voice.wav"

    first_a = _prepare_with_profile(synthetic_media, project, store, "channel-a")
    wav_fingerprint = hashlib.sha256(wav.read_bytes()).hexdigest()
    b = _prepare_with_profile(synthetic_media, project, store, "channel-b")
    second_a = _prepare_with_profile(synthetic_media, project, store, "channel-a")

    assert first_a["selection"] == first_a["voice_tracks"] == ([1], [1])
    assert b["selection"] == b["voice_tracks"] == ([1], [2])
    assert second_a["selection"] == second_a["voice_tracks"] == ([1], [1])
    # The WAV was reused (same transcribe stream and cuts) and the cache still verifies.
    assert hashlib.sha256(wav.read_bytes()).hexdigest() == wav_fingerprint
    checkpoint = cli.Checkpoint(project)
    stage = checkpoint.data["stages"]["audio_roughcut"]
    assert checkpoint.cached("audio_roughcut", stage["signature"], stage["outputs"])
    xml_root = ET.parse(project / "04_ROUGHCUT" / "roughcut.xml").getroot()
    assert [track.findtext("enabled") for track in xml_root.findall("./sequence/media/audio/track")] == ["TRUE", "FALSE"]


def test_undecided_output_side_returns_to_active_profile_rule_after_ruleless_profile(synthetic_media, tmp_path):
    """R4 review: A → B(no track rule) → A keeps the manual transcribe choice and restores only A's output rule."""
    store = _profiles_with_rules(synthetic_media, tmp_path, {"channel-a": ([1], [1])})
    assert main(["client-profile", "create", "channel-b", "--store", str(store)]) == 0
    project = tmp_path / "ruleless switch"

    overridden = _prepare_with_profile(synthetic_media, project, store, "channel-a", "--transcribe-streams", "2")
    assert overridden["selection"] == ([2], [1])

    ruleless = _prepare_with_profile(synthetic_media, project, store, "channel-b")
    assert ruleless["selection"] == ([2], [])
    saved = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert saved["unresolved_sides"] == ["output"]

    back = _prepare_with_profile(synthetic_media, project, store, "channel-a")
    assert back["selection"] == ([2], [1])
    assert back["voice_tracks"] == ([2], [1])
    assert back["sources"]["transcribe"] is None
    assert back["sources"]["output"]["profile_id"] == "channel-a"
    saved = json.loads((project / "03_ANALYSIS" / "voice_selection.json").read_text(encoding="utf-8"))
    assert "unresolved_sides" not in saved


def test_output_side_emptied_on_purpose_is_not_refilled_by_profile(synthetic_media, tmp_path):
    store = _profiles_with_rules(synthetic_media, tmp_path, {"channel-a": ([1], [1])})
    assert main(["client-profile", "create", "channel-b", "--store", str(store)]) == 0
    project = tmp_path / "intentional empty"
    chosen = _prepare_with_profile(
        synthetic_media, project, store, "channel-a", "--transcribe-streams", "2", "--output-streams", ""
    )
    assert chosen["selection"] == ([2], [])
    assert _prepare_with_profile(synthetic_media, project, store, "channel-b")["selection"] == ([2], [])
    assert _prepare_with_profile(synthetic_media, project, store, "channel-a")["selection"] == ([2], [])
