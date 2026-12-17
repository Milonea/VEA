import json
import subprocess

import pytest

from vea.media import AudioStream, MediaInfo, preflight_media_streams, probe_media


@pytest.mark.parametrize(
    ("average_rate", "expected_vfr"),
    [("0/0", True), ("25/1", True), ("30/1", False)],
)
def test_probe_uses_average_and_real_rate_consistently(tmp_path, monkeypatch, average_rate, expected_vfr):
    source = tmp_path / "probe.mkv"
    source.write_bytes(b"synthetic")
    payload = {
        "format": {"duration": "1.0", "format_name": "matroska"},
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "mpeg4",
                "width": 160,
                "height": 90,
                "pix_fmt": "yuv420p",
                "time_base": "1/1000",
                "r_frame_rate": "30/1",
                "avg_frame_rate": average_rate,
                "start_time": "0",
                "duration": "1.0",
            }
        ],
    }
    monkeypatch.setattr("vea.media.require_binary", lambda _name: "ffprobe")
    monkeypatch.setattr(
        "vea.media.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["ffprobe"], returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )

    media = probe_media(source)
    assert media.video["is_vfr_heuristic"] is expected_vfr
    assert media.video["frame_rate"] == {"0/0": "30", "25/1": "25", "30/1": "30"}[average_rate]


def test_probe_media_can_restrict_protocols_for_offline_transcription(tmp_path, monkeypatch):
    source = tmp_path / "probe.wav"
    source.write_bytes(b"synthetic")
    commands = []
    monkeypatch.setattr("vea.media.require_binary", lambda _name: "ffprobe")

    def run(command, **_kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(
            args=command,
            returncode=0,
            stdout=json.dumps({"format": {"duration": "1", "format_name": "wav"}, "streams": []}),
            stderr="",
        )

    monkeypatch.setattr("vea.media.subprocess.run", run)

    probe_media(source, protocol_whitelist="file,pipe")

    assert commands[0][1:3] == ["-protocol_whitelist", "file,pipe"]
    assert commands[0].index("-protocol_whitelist") < commands[0].index(str(source))


def _audio_media() -> MediaInfo:
    return MediaInfo(
        path="synthetic.mkv",
        duration=1.0,
        format_name="matroska",
        size_bytes=100,
        video={
            "global_index": 0,
            "codec": "h264",
            "frame_rate": "30",
            "is_vfr_heuristic": True,
        },
        audio_streams=[
            AudioStream(
                audio_ordinal=0,
                global_index=1,
                codec="private_codec",
                channels=2,
                channel_layout="stereo",
                sample_rate=48000,
                language="kor",
                title="Mic",
                start_time=0.0,
                duration=1.0,
                is_default=True,
                candidate="voice_candidate",
            )
        ],
        all_stream_count=2,
    )


def test_preflight_classifies_unsupported_audio_codec_and_recovery(monkeypatch):
    media = _audio_media()
    monkeypatch.setattr("vea.media.require_binary", lambda _name: "ffmpeg")
    monkeypatch.setattr(
        "vea.media.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["ffmpeg"],
            returncode=1,
            stdout=b"",
            stderr=b"Unknown decoder 'private_codec'\nError while opening decoder",
        ),
    )

    diagnostics = preflight_media_streams(media)
    audio_error = next(item for item in diagnostics if item.get("stream_index") == 1)
    assert audio_error["code"] == "audio_codec_unsupported"
    assert "재인코딩" in audio_error["message"]
    assert "vea tracks" in audio_error["message"]
    assert any(item["code"] == "possible_vfr" for item in diagnostics)


def test_preflight_reports_audio_stream_without_decoded_samples(monkeypatch):
    media = _audio_media()
    monkeypatch.setattr("vea.media.require_binary", lambda _name: "ffmpeg")
    monkeypatch.setattr(
        "vea.media.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=0, stdout=b"", stderr=b""
        ),
    )

    diagnostics = preflight_media_streams(media)
    audio_error = next(item for item in diagnostics if item.get("stream_index") == 1)
    assert audio_error["code"] == "audio_track_empty"
    assert "OBS" in audio_error["message"]
