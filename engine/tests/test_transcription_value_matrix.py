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
from vea.config import TRANSCRIPTION_INT_MINIMUMS, check_transcription_value
from vea.disk_space import estimate_transcription_scratch

GIB = 1024**3
HUGE = "9223372036854775807"  # Largest TOML integer.
# Values above the 2026 draft's caps (beam_size 20, chunk_seconds 3600). main
# always passed them to the engine, so they stay accepted with no upper bound;
# only an active host constraint adds a warning.
ABOVE_OLD_CAP = {"beam_size": "21", "chunk_seconds": "3601"}
HOST_LIMIT_KEY = {"beam_size": "max_beam_size", "chunk_seconds": "max_chunk_seconds"}


def _numeric_cases() -> list[tuple[str, str, str]]:
    cases: list[tuple[str, str, str]] = []
    for field, low in TRANSCRIPTION_INT_MINIMUMS.items():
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
ACCEPTED = [(field, literal) for field in TRANSCRIPTION_INT_MINIMUMS for literal in (ABOVE_OLD_CAP[field], HUGE)]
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
    "flag,value", [("--chunk-seconds", "0"), ("--chunk-seconds", "-60"), ("--beam-size", "0"), ("--beam-size", "-1")]
)
def test_cli_zero_or_below_minimum_numbers_are_rejected_not_ignored(host, tmp_path, capsys, flag, value):
    project = tmp_path / "project"
    project.mkdir()
    # Before, 0 was treated as "not given" and the config value was used silently.
    assert cli.main(["transcribe", str(project), flag, value]) == 1
    key = flag.removeprefix("--").replace("-", "_")
    assert f"transcription.{key}={value}(cli)" in capsys.readouterr().err
    assert not (project / "10_REPORTS").exists()


@pytest.mark.parametrize("field", list(TRANSCRIPTION_INT_MINIMUMS))
def test_minimum_is_inclusive_and_there_is_no_upper_bound(field):
    low = TRANSCRIPTION_INT_MINIMUMS[field]
    assert check_transcription_value(field, low) is None
    assert check_transcription_value(field, low - 1).code == "out_of_range"
    for value in (int(ABOVE_OLD_CAP[field]), int(HUGE), 10**400):
        assert check_transcription_value(field, value) is None


def _assert_host_warning(host: str, field: str, text: str) -> None:
    mentions = f"transcription.{field}=" in text and HOST_LIMIT_KEY[field] in text
    assert mentions is (host == "constrained-8gib"), text


@pytest.mark.parametrize("field,literal", ACCEPTED, ids=[f"{f}={v}" for f, v in ACCEPTED])
def test_plain_status_accepts_large_values(host, tmp_path, capsys, field, literal):
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["config", "status", "--json", "--config", str(explicit)]) == 0

    captured = capsys.readouterr()
    assert set(json.loads(captured.out)) == {"status", "sources", "sections"}
    assert "오류[" not in captured.err
    _assert_host_warning(host, field, captured.err)


@pytest.mark.parametrize("field,literal", ACCEPTED, ids=[f"{f}={v}" for f, v in ACCEPTED])
def test_resolved_status_keeps_large_values(host, tmp_path, capsys, field, literal):
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["config", "status", "--resolved", "--json", "--config", str(explicit)]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "valid"
    assert [item for item in report["diagnostics"] if item["severity"] == "error"] == []
    assert report["transcription"][field] == int(literal)
    assert report["transcription"]["origins"][field] == "explicit:task.toml"
    # Host constraint warnings carry no key; match them by message.
    warnings = [item for item in report["diagnostics"] if f"transcription.{field}=" in item["message"]]
    assert all(item["severity"] == "warning" for item in warnings)
    _assert_host_warning(host, field, json.dumps(warnings, ensure_ascii=False))


def _capture_engine_call(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    def fake_transcribe(root, **kwargs):
        calls.append(kwargs)
        return {"segment_count": 0, "artifacts": {}, "metadata": {}}

    monkeypatch.setattr(cli, "transcribe_project", fake_transcribe)
    return calls


@pytest.mark.parametrize("field,literal", ACCEPTED, ids=[f"{f}={v}" for f, v in ACCEPTED])
def test_transcribe_passes_large_toml_values_to_the_engine(host, tmp_path, capsys, monkeypatch, field, literal):
    project = tmp_path / "project"
    project.mkdir()
    calls = _capture_engine_call(monkeypatch)
    explicit = _explicit(tmp_path, field, literal)

    assert cli.main(["transcribe", str(project), "--device", "cpu", "--config", str(explicit)]) == 0

    assert len(calls) == 1 and calls[0][field] == int(literal)
    _assert_host_warning(host, field, capsys.readouterr().out)


def test_transcribe_passes_large_cli_values_to_the_engine(host, tmp_path, capsys, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    calls = _capture_engine_call(monkeypatch)

    argv = ["transcribe", str(project), "--device", "cpu", "--chunk-seconds", "3601", "--beam-size", "21"]
    assert cli.main(argv) == 0

    assert len(calls) == 1
    assert (calls[0]["chunk_seconds"], calls[0]["beam_size"]) == (3601, 21)
    out = capsys.readouterr().out
    for flag, limit_key in (("--chunk-seconds 3601", "max_chunk_seconds"), ("--beam-size 21", "max_beam_size")):
        warned = f"경고: {flag}" in out and limit_key in out
        assert warned is (host == "constrained-8gib"), out


@pytest.mark.parametrize("chunk_seconds", [3601, int(HUGE), 10**400])
def test_scratch_estimate_does_not_overflow_on_large_chunks(chunk_seconds):
    estimate = estimate_transcription_scratch(120.0, chunk_seconds)
    assert estimate == estimate_transcription_scratch(120.0, 120)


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
