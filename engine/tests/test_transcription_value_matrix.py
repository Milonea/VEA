"""Every malformed ``[transcription]`` value takes one diagnostic path.

Table: field × value × (low-memory constrained host, unconstrained host) ×
(plain ``config status --json``, ``config status --resolved --json``,
``transcribe``). Host facts, device probing and faster-whisper are synthetic;
no model is loaded or downloaded.
"""

from __future__ import annotations

import json
import sys
import types
import wave
from pathlib import Path

import pytest

import vea.config as config_module
from vea import cli, transcriber
from vea.config import TRANSCRIPTION_INT_BOUNDS, check_transcription_value

GIB = 1024**3
HUGE = "9223372036854775807"  # Largest TOML integer.


def _numeric_cases() -> list[tuple[str, str, str]]:
    cases: list[tuple[str, str, str]] = []
    for field, (low, high) in TRANSCRIPTION_INT_BOUNDS.items():
        for literal, code in (
            ("inf", "invalid_type"),
            ("-inf", "invalid_type"),
            ("nan", "invalid_type"),
            ("true", "invalid_type"),
            ("false", "invalid_type"),
            (f'"{low}"', "invalid_type"),  # numeric string
            (f"{low}.0", "invalid_type"),  # float, even when integral
            ("0", "out_of_range"),
            ("-1", "out_of_range"),
            (str(high + 1), "out_of_range"),
            (HUGE, "out_of_range"),
        ):
            cases.append((field, literal, code))
    return cases


# Same class of hole in non-numeric fields: wrong TOML types used to be
# coerced with str()/bool() (device = false silently became "auto",
# word_timestamps = "false" became True).
OTHER_CASES: list[tuple[str, str, str]] = [
    ("model", "5", "invalid_type"),
    ("model", "true", "invalid_type"),
    ("fallback_models", '"small"', "invalid_type"),
    ("fallback_models", "[1]", "invalid_type"),
    ("device", "false", "invalid_type"),
    ("device", "1", "invalid_type"),
    ("compute_type", "8", "invalid_type"),
    ("language", "true", "invalid_type"),
    ("glossary_file", "1", "invalid_type"),
    ("word_timestamps", '"false"', "invalid_type"),
    ("word_timestamps", "1", "invalid_type"),
    ("cpu_fallback", '"yes"', "invalid_type"),
    ("cpu_fallback", "0", "invalid_type"),
]

CASES = _numeric_cases() + OTHER_CASES
HOSTS = {"constrained-8gib": 8 * GIB, "unconstrained-32gib": 32 * GIB}


def _cpu_only(value: str | None) -> tuple[str, str | None]:
    if (value or "auto").casefold() in {"auto", "cpu"}:
        return "cpu", None
    raise ValueError(f"지원하지 않는 전사 장치입니다: {value}")


@pytest.fixture(params=list(HOSTS), ids=list(HOSTS))
def host(request, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    monkeypatch.setattr(config_module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(config_module, "_detect_total_memory_bytes", lambda: HOSTS[request.param])
    monkeypatch.setenv("VEA_CONFIG_FILE", str(tmp_path / "absent-local.toml"))
    monkeypatch.delenv("VEA_PROFILE", raising=False)
    monkeypatch.setattr(cli, "select_transcription_device", _cpu_only)
    return request.param


def _explicit(tmp_path: Path, field: str, literal: str) -> Path:
    path = tmp_path / "task.toml"
    path.write_text(f"[transcription]\n{field} = {literal}\n", encoding="utf-8")
    return path


def _ids(case: tuple[str, str, str]) -> str:
    return f"{case[0]}={case[1]}"


def test_constraint_is_active_only_on_the_constrained_host(host):
    result = config_module.load_config()
    assert bool(result.active_constraints) is (host == "constrained-8gib")


@pytest.mark.parametrize("field,literal,code", CASES, ids=[_ids(item) for item in CASES])
def test_plain_status_json_keeps_shape_and_reports_on_stderr(host, tmp_path, capsys, field, literal, code):
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["config", "status", "--json", "--config", str(explicit)]) == 0

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert set(report) == {"status", "sources", "sections"}
    assert f"오류[{code}]: transcription.{field}=" in captured.err


@pytest.mark.parametrize("field,literal,code", CASES, ids=[_ids(item) for item in CASES])
def test_resolved_status_reports_structured_error(host, tmp_path, capsys, field, literal, code):
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["config", "status", "--resolved", "--json", "--config", str(explicit)]) == 2

    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "invalid"
    errors = [item for item in report["diagnostics"] if item["severity"] == "error"]
    assert [(item["code"], item["key"]) for item in errors] == [(code, f"transcription.{field}")]
    assert "explicit:task.toml" in errors[0]["message"]


@pytest.mark.parametrize("field,literal,code", CASES, ids=[_ids(item) for item in CASES])
def test_transcribe_stops_before_disk_preflight(host, tmp_path, capsys, monkeypatch, field, literal, code):
    project = tmp_path / "project"
    audio = project / "05_AUDIO" / "roughcut_voice.wav"
    audio.parent.mkdir(parents=True)
    with wave.open(str(audio), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16_000)
        output.writeframes(b"\0\0" * 16_000)
    loads: list[str] = []
    monkeypatch.setattr(transcriber, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=lambda name, **_kwargs: loads.append(name)),
    )
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["transcribe", str(project), "--config", str(explicit)]) == 1

    assert f"transcription.{field}=" in capsys.readouterr().err
    assert not (project / "10_REPORTS" / "transcription-disk-preflight.json").exists()
    assert loads == []


@pytest.mark.parametrize(
    "flag,value", [("--chunk-seconds", "0"), ("--chunk-seconds", "-60"), ("--beam-size", "0"), ("--beam-size", "21")]
)
def test_cli_zero_or_out_of_range_numbers_are_rejected_not_ignored(host, tmp_path, capsys, flag, value):
    project = tmp_path / "project"
    project.mkdir()
    # Before, 0 was treated as "not given" and the config value was used silently.
    assert cli.main(["transcribe", str(project), flag, value]) == 1
    key = flag.removeprefix("--").replace("-", "_")
    assert f"transcription.{key}={value}(cli)" in capsys.readouterr().err
    assert not (project / "10_REPORTS").exists()


@pytest.mark.parametrize("field", list(TRANSCRIPTION_INT_BOUNDS))
def test_bounds_are_inclusive(field):
    low, high = TRANSCRIPTION_INT_BOUNDS[field]
    assert check_transcription_value(field, low) is None
    assert check_transcription_value(field, high) is None
    assert check_transcription_value(field, low - 1).code == "out_of_range"
    assert check_transcription_value(field, high + 1).code == "out_of_range"


def test_every_profile_and_host_default_passes_the_shared_check(tmp_path):
    for system in ("Darwin", "Windows", "Linux"):
        for profile in (None, *config_module.SUPPORTED_PROFILES):
            for memory in HOSTS.values():
                result = config_module.load_config(
                    system=system, profile=profile, local_config_path=tmp_path / "absent.toml", host_memory_bytes=memory
                )
                for key, value in result.values["transcription"].items():
                    assert check_transcription_value(key, value) is None, (system, profile, key, value)


@pytest.mark.parametrize("literal", ["inf", "-inf", "nan", "true", '"300"', "0"])
def test_constraint_file_limits_use_the_same_check(tmp_path, literal):
    constraints = tmp_path / "config" / "constraints"
    constraints.mkdir(parents=True)
    (constraints / "bad.toml").write_text(f"[transcription]\nmax_chunk_seconds = {literal}\n", encoding="utf-8")

    with pytest.raises(config_module.ConfigError, match="max_chunk_seconds"):
        config_module.load_config(config_dir=tmp_path / "config", system="Darwin", host_memory_bytes=8 * GIB)
