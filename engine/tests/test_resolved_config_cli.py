"""`vea config status --resolved` and the transcribe settings it mirrors.

Host facts, CTranslate2 device detection and faster-whisper are all synthetic.
No model is downloaded.
"""

from __future__ import annotations

import json
import sys
import types
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import vea.config as config_module
from vea import cli, transcriber
from _transcription_fakes import register_default_roughcut

GIB = 1024**3


@pytest.fixture
def mac_8gb(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config_module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(config_module, "_detect_total_memory_bytes", lambda: 8 * GIB)
    monkeypatch.setenv("VEA_CONFIG_FILE", str(tmp_path / "absent-local.toml"))
    monkeypatch.delenv("VEA_PROFILE", raising=False)
    # A Mac has no CUDA: CTranslate2 reports no device, so `auto` becomes CPU.
    monkeypatch.setattr(cli, "select_transcription_device", lambda value: _cpu_only(value))


def _cpu_only(value: str | None) -> tuple[str, str | None]:
    requested = (value or "auto").casefold()
    if requested in {"auto", "cpu"}:
        return "cpu", None
    if requested == "mlx":
        raise ValueError("MLX는 감지 기능만 제공하며 현재 VEA 전사 실행 backend로 구현되지 않았습니다.")
    raise ValueError(f"CUDA 장치를 확인하지 못했습니다: {value}")


def _status_json(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict]:
    code = cli.main(["config", "status", "--resolved", "--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_resolved_status_reports_constrained_production_settings(mac_8gb, capsys):
    code, report = _status_json(capsys, "--profile", "production")

    assert code == 0
    assert report["status"] == "valid"
    assert report["profile"] == "production"
    assert report["host"] == {"config": "macos", "total_memory_bytes": 8 * GIB}
    transcription = report["transcription"]
    assert transcription["model"] == "medium"
    assert transcription["requested_device"] == "auto"
    assert transcription["device"] == "cpu"
    assert transcription["compute_type"] == "int8"
    assert transcription["origins"]["model"] == "constraint:macos-low-memory"
    assert transcription["origins"]["device"] == "profile:production"
    (constraint,) = [item for item in report["host_constraints"] if item["active"]]
    assert constraint["name"] == "macos-low-memory"
    assert report["backend"]["name"] == "faster-whisper"
    assert report["backend"]["implemented_backends"] == ["faster-whisper"]


def test_resolved_status_does_not_claim_a_missing_backend(mac_8gb, capsys, monkeypatch):
    import vea.runtime_settings as runtime_settings

    monkeypatch.setattr(runtime_settings.importlib.util, "find_spec", lambda _name: None)
    _, report = _status_json(capsys)

    assert report["backend"]["installed"] is False
    assert any("faster-whisper가 설치되지 않아" in item for item in report["warnings"])


def test_resolved_status_surfaces_unsupported_settings(mac_8gb, capsys, tmp_path: Path):
    explicit = tmp_path / "task.toml"
    explicit.write_text(
        "[transcription]\ndevice = 'mlx'\nchunk_seconds = 30\nbeam_szie = 2\n",
        encoding="utf-8",
    )

    code, report = _status_json(capsys, "--config", str(explicit))

    assert code == 2
    assert report["status"] == "invalid"
    assert report["transcription"]["device"] is None
    assert any("MLX" in item for item in report["errors"])
    assert any("chunk_seconds=30" in item for item in report["errors"])
    assert any("beam_szie" in item and "적용되지 않습니다" in item for item in report["warnings"])


def test_plain_config_status_json_shape_is_unchanged(mac_8gb, capsys):
    assert cli.main(["config", "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"status", "sources", "sections"}


def test_resolved_text_output_lists_values_and_origins(mac_8gb, capsys):
    assert cli.main(["config", "status", "--resolved", "--profile", "production"]) == 0
    output = capsys.readouterr().out
    assert "transcription.model: 'large-v3' → 'medium' (profile:production 값을 낮춤)" in output
    assert "device = auto → cpu ← profile:production" in output


def _write_audio(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16_000)
        output.writeframes(b"\0\0" * 16_000)
    if path.name == "roughcut_voice.wav":
        register_default_roughcut(path.parent.parent)


@pytest.fixture
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    loads: list[tuple[str, str, str]] = []

    class FakeWhisperModel:
        def __init__(self, name: str, *, device: str, compute_type: str, **_options: object):
            loads.append((name, device, compute_type))

        def transcribe(self, _path: str, **_kwargs: object):
            segment = SimpleNamespace(start=0.0, end=0.8, text="synthetic", avg_logprob=-0.1, no_speech_prob=0.0)
            return iter([segment]), SimpleNamespace(language="ko", language_probability=0.99)

    monkeypatch.setattr(transcriber, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeWhisperModel))
    return loads


def test_transcribe_with_production_profile_loads_the_constrained_model(mac_8gb, fake_whisper, tmp_path, capsys):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    assert cli.main(["transcribe", str(project), "--profile", "production"]) == 0

    assert fake_whisper == [("medium", "cpu", "int8")]
    output = capsys.readouterr().out
    assert "호스트 제약 macos-low-memory 적용: transcription.model 'large-v3' → 'medium'" in output


def test_transcribe_with_validation_profile_is_accepted(mac_8gb, fake_whisper, tmp_path):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    # Before the fix this raised "chunk_seconds는 60초 이상이어야 합니다."
    assert cli.main(["transcribe", str(project), "--profile", "validation"]) == 0
    assert fake_whisper == [("tiny", "cpu", "int8")]


def test_transcriber_itself_still_rejects_short_chunks_after_disk_preflight(mac_8gb, fake_whisper, tmp_path):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    with pytest.raises(ValueError, match="60초 이상"):
        transcriber.transcribe_project(project, model_name="tiny", device="cpu", compute_type="int8", chunk_seconds=30)
    # This is the ordering the audit described: the report exists, then it fails.
    assert (project / "10_REPORTS" / "transcription-disk-preflight.json").is_file()


def test_transcribe_rejects_short_chunks_before_disk_preflight(mac_8gb, fake_whisper, tmp_path, capsys):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    assert cli.main(["transcribe", str(project), "--chunk-seconds", "30"]) == 1
    assert "chunk_seconds=30" in capsys.readouterr().err
    assert not (project / "10_REPORTS" / "transcription-disk-preflight.json").exists()
    assert fake_whisper == []


def test_explicit_cli_model_above_the_limit_is_used_and_reported(mac_8gb, fake_whisper, tmp_path, capsys):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    assert cli.main(["transcribe", str(project), "--model", "large-v3"]) == 0

    assert fake_whisper[0] == ("large-v3", "cpu", "int8")
    assert "--model large-v3은 호스트 제약 macos-low-memory" in capsys.readouterr().out


# --- Review follow-ups: malformed values and explicit fallback models -------------------


def _errors(report: dict) -> list[dict]:
    return [item for item in report["diagnostics"] if item["severity"] == "error"]


def test_non_table_transcription_section_is_an_error_not_unconstrained_defaults(mac_8gb, capsys, tmp_path):
    explicit = tmp_path / "task.toml"
    explicit.write_text("transcription = false\n", encoding="utf-8")

    code, report = _status_json(capsys, "--config", str(explicit))

    assert code == 2
    assert report["status"] == "invalid"
    (error,) = _errors(report)
    assert error["code"] == "invalid_section"
    assert error["key"] == "transcription"
    assert "explicit:task.toml" in error["message"]
    # The constraint could not run, and that is said out loud too.
    assert any("호스트 제약 macos-low-memory을 적용하지 못했습니다" in item for item in report["warnings"])


def test_transcribe_with_non_table_section_fails_before_disk_preflight(mac_8gb, fake_whisper, tmp_path, capsys):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")
    explicit = tmp_path / "task.toml"
    explicit.write_text("transcription = false\n", encoding="utf-8")

    assert cli.main(["transcribe", str(project), "--config", str(explicit)]) == 1

    assert "TOML 표" in capsys.readouterr().err
    assert not (project / "10_REPORTS" / "transcription-disk-preflight.json").exists()
    assert fake_whisper == []


def test_non_list_fallback_models_keeps_plain_status_json_and_is_diagnosed(mac_8gb, capsys, tmp_path):
    explicit = tmp_path / "task.toml"
    explicit.write_text("[transcription]\nfallback_models = true\n", encoding="utf-8")

    # Compatibility: plain status still returns its JSON (it crashed with TypeError at 7b21f1e).
    assert cli.main(["config", "status", "--json", "--config", str(explicit)]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert plain["status"] == "valid"
    assert set(plain) == {"status", "sources", "sections"}

    code, report = _status_json(capsys, "--config", str(explicit))
    assert code == 2
    (error,) = _errors(report)
    assert error == {
        "severity": "error",
        "code": "invalid_type",
        "key": "transcription.fallback_models",
        "message": error["message"],
    }
    assert "explicit:task.toml" in error["message"]


def test_transcribe_with_non_list_fallback_models_fails_before_disk_preflight(mac_8gb, fake_whisper, tmp_path):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")
    explicit = tmp_path / "task.toml"
    explicit.write_text("[transcription]\nfallback_models = true\n", encoding="utf-8")

    assert cli.main(["transcribe", str(project), "--config", str(explicit)]) == 1
    assert not (project / "10_REPORTS" / "transcription-disk-preflight.json").exists()


def test_explicit_cli_fallback_model_above_the_limit_is_used_and_reported(mac_8gb, fake_whisper, tmp_path, capsys):
    project = tmp_path / "project"
    _write_audio(project / "05_AUDIO" / "roughcut_voice.wav")

    assert cli.main(["transcribe", str(project), "--fallback-models", "large-v3"]) == 0

    output = capsys.readouterr().out
    assert "--fallback-models의 large-v3은 호스트 제약 macos-low-memory(max_model=medium)" in output
    # The primary model is fine and loads first, so the fallback list is kept as given.
    assert fake_whisper[0] == ("medium", "cpu", "int8")


def test_resolver_keeps_explicit_fallback_and_reports_it_structured(mac_8gb):
    from vea.runtime_settings import resolve_transcription_settings

    result = config_module.load_config(system="Darwin", host_memory_bytes=8 * GIB)
    settings = resolve_transcription_settings(
        result, {"fallback_models": "small,large-v3"}, select_device=_cpu_only
    )

    assert settings.fallback_models == ["small", "large-v3"]
    assert settings.errors == []
    (warning,) = [item for item in settings.diagnostics if item["code"] == "exceeds_host_constraint"]
    assert warning["key"] == "transcription.fallback_models"
    assert "large-v3" in warning["message"] and "small," not in warning["message"]
