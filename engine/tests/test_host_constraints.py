"""Profiles express intent; host constraints express what the machine can afford.

Host facts (OS name, total memory) are always synthetic here. No model is
downloaded and no transcription is run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import vea.config as config_module
from vea.config import load_config

GIB = 1024**3


@pytest.fixture
def no_local_config(tmp_path: Path) -> Path:
    # Keep a developer's real machine-local config out of these assertions.
    return tmp_path / "absent-local.toml"


def _darwin(memory_bytes: int | None, monkeypatch: pytest.MonkeyPatch, **kwargs):
    monkeypatch.setattr(config_module, "_detect_total_memory_bytes", lambda: memory_bytes, raising=False)
    return load_config(system="Darwin", **kwargs)


def test_production_profile_does_not_override_8gb_mac_low_memory_limits(monkeypatch, no_local_config):
    result = _darwin(8 * GIB, monkeypatch, profile="production", local_config_path=no_local_config)

    transcription = result.values["transcription"]
    # Before the fix this resolved to large-v3 / beam 5 / 600 s chunks, which
    # becomes large-v3 on CPU int8 on an 8 GB Mac.
    assert transcription["model"] == "medium"
    assert "large-v3" not in transcription["fallback_models"]
    assert "large-v3-turbo" not in transcription["fallback_models"]
    assert transcription["beam_size"] <= 3
    assert transcription["chunk_seconds"] <= 300


def test_production_profile_keeps_large_models_on_16gb_mac(monkeypatch, no_local_config):
    result = _darwin(16 * GIB, monkeypatch, profile="production", local_config_path=no_local_config)

    assert result.values["transcription"]["model"] == "large-v3"
    assert result.values["transcription"]["chunk_seconds"] == 600
    assert result.origins["transcription.model"] == "profile:production"
    assert [item.active for item in result.host_constraints] == [False]


def test_unknown_mac_memory_applies_low_memory_limits_with_a_warning(monkeypatch, no_local_config):
    result = _darwin(None, monkeypatch, profile="production", local_config_path=no_local_config)

    assert result.values["transcription"]["model"] == "medium"
    assert any("메모리를 확인하지 못해" in item for item in result.warnings)


def test_low_memory_mac_constraint_does_not_touch_windows(no_local_config):
    result = load_config(
        system="Windows", profile="production", local_config_path=no_local_config, host_memory_bytes=8 * GIB
    )

    assert result.values["transcription"]["model"] == "large-v3"
    assert result.active_constraints == ()


def test_adjustments_record_the_replaced_profile_value(no_local_config):
    result = load_config(
        system="Darwin", profile="production", local_config_path=no_local_config, host_memory_bytes=8 * GIB
    )

    (constraint,) = result.active_constraints
    adjustments = {item["key"]: item for item in constraint.adjustments}
    assert adjustments["transcription.model"] == {
        "key": "transcription.model",
        "before": "large-v3",
        "after": "medium",
        "replaced_origin": "profile:production",
    }
    assert result.origins["transcription.model"] == "constraint:macos-low-memory"
    # Values the constraint does not cover keep their real origin.
    assert result.origins["transcription.device"] == "profile:production"


def test_explicit_user_choice_above_the_limit_is_kept_and_reported(tmp_path: Path):
    local = tmp_path / "local.toml"
    local.write_text("[transcription]\nmodel = 'large-v3'\n", encoding="utf-8")

    result = load_config(system="Darwin", local_config_path=local, host_memory_bytes=8 * GIB)

    assert result.values["transcription"]["model"] == "large-v3"
    assert result.origins["transcription.model"] == "local:local.toml"
    assert any("transcription.model" in item and "그대로 둡니다" in item for item in result.warnings)


def test_default_mac_settings_are_already_within_the_low_memory_limits(no_local_config):
    result = load_config(system="Darwin", local_config_path=no_local_config, host_memory_bytes=8 * GIB)

    (constraint,) = result.active_constraints
    assert constraint.adjustments == ()
    assert result.values["transcription"]["model"] == "medium"
    assert result.values["transcription"]["fallback_models"] == ["small"]


def test_constraint_file_with_unknown_keys_is_rejected(tmp_path: Path):
    constraints = tmp_path / "config" / "constraints"
    constraints.mkdir(parents=True)
    (constraints / "typo.toml").write_text("[transcription]\nmax_modle = 'small'\n", encoding="utf-8")

    with pytest.raises(config_module.ConfigError, match="max_modle"):
        load_config(config_dir=tmp_path / "config", system="Darwin", host_memory_bytes=8 * GIB)


@pytest.mark.parametrize("system", ["Darwin", "Windows", "Linux"])
def test_every_profile_chunk_is_accepted_by_the_transcriber(system: str, no_local_config):
    for profile in config_module.SUPPORTED_PROFILES:
        result = load_config(
            system=system, profile=profile, local_config_path=no_local_config, host_memory_bytes=64 * GIB
        )
        # Before the fix the validation profile requested 30 s chunks, which
        # transcribe_project rejects after writing its disk preflight report.
        assert result.values["transcription"]["chunk_seconds"] >= config_module.MIN_TRANSCRIPTION_CHUNK_SECONDS, profile


def test_cli_profile_choices_come_from_the_single_profile_list():
    from vea.cli import build_parser

    parser = build_parser()
    for profile in config_module.SUPPORTED_PROFILES:
        assert (config_module.repository_config_dir() / "profiles" / f"{profile}.toml").is_file()
        assert parser.parse_args(["config", "status", "--profile", profile]).profile == profile
    with pytest.raises(SystemExit):
        parser.parse_args(["config", "status", "--profile", "macos-production"])


@pytest.mark.parametrize(
    "body",
    ["transcription = false\n", "[transcription]\nfallback_models = true\n", "[transcription]\nmodel = 5\n"],
)
def test_constraint_never_walks_malformed_values(tmp_path: Path, body: str):
    explicit = tmp_path / "task.toml"
    explicit.write_text(body, encoding="utf-8")

    # Must not raise (TypeError at 7b21f1e for fallback_models = true).
    result = load_config(
        system="Darwin", explicit_path=explicit, local_config_path=tmp_path / "absent.toml", host_memory_bytes=8 * GIB
    )

    (constraint,) = result.active_constraints
    assert constraint.adjustments == ()
    assert any("확인하지 못했습니다" in item or "적용하지 못했습니다" in item for item in result.warnings)
