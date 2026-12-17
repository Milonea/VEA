"""R7 (AMO-11): environment check, per-error recovery guidance, install guide contract."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from _r7_helpers import T0, clock, issue, keyring, machine, release_build, write  # noqa: F401
from vea import cli, diagnostics, licensing, recovery, sample_project, setup_check
from vea.cli import build_parser, main

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SOURCE = REPOSITORY_ROOT / "engine" / "src" / "vea"
GUIDES = {"ko": REPOSITORY_ROOT / "docs" / "INSTALL.ko.md", "en": REPOSITORY_ROOT / "docs" / "INSTALL.en.md"}
SETUP_SCHEMA = REPOSITORY_ROOT / "contracts" / "schemas" / "vea-setup-check-v1.schema.json"


def _runner(returncode=0, stdout="ffmpeg version 7.1 test\n"):
    def run(command, **_kwargs):
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    return run


def _checks(tmp_path, **overrides):
    options = dict(
        config={},
        workspace_root=None,
        license_folder=tmp_path / "license",
        keyring=keyring(),
        now=T0,
        which=lambda name: f"/fake/bin/{name}",
        runner=_runner(),
        python_version=(3, 12),
        module_available=lambda name: True,
    )
    options.update(overrides)
    return setup_check.run_checks(**options)


def _by_id(report):
    return {item["id"]: item for item in report["checks"]}


# ---------------------------------------------------------------------------
# setup check


def test_setup_check_reports_every_check_in_fixed_order(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    report = _checks(tmp_path, workspace_root=workspace)
    assert [item["id"] for item in report["checks"]] == list(setup_check.CHECK_IDS)
    assert report["status"] == "pass" and report["recovery_codes"] == []
    assert setup_check.exit_code(report) == 0


@pytest.mark.parametrize(
    "overrides, check_id, status, code",
    [
        (dict(python_version=(3, 10)), "python_version", "fail", "PYTHON_VERSION_UNSUPPORTED"),
        (dict(which=lambda name: None if name == "ffmpeg" else f"/x/{name}"), "ffmpeg", "fail", "FFMPEG_MISSING"),
        (dict(which=lambda name: None if name == "ffprobe" else f"/x/{name}"), "ffprobe", "fail", "FFPROBE_MISSING"),
        (dict(runner=_runner(returncode=1)), "ffmpeg_runs", "fail", "FFMPEG_NOT_RUNNABLE"),
        (dict(module_available=lambda name: False), "transcriber", "warn", "TRANSCRIBER_NOT_INSTALLED"),
    ],
)
def test_each_environment_problem_has_its_recovery_code(tmp_path, overrides, check_id, status, code):
    report = _checks(tmp_path, **overrides)
    item = _by_id(report)[check_id]
    assert (item["status"], item["code"]) == (status, code)
    assert code in report["recovery_codes"]
    assert setup_check.exit_code(report) == (2 if status == "fail" else 0)


def test_ffmpeg_that_cannot_start_is_reported_and_missing_ffmpeg_skips_run_probe(tmp_path):
    def broken(*_args, **_kwargs):
        raise PermissionError("blocked")

    assert _by_id(_checks(tmp_path, runner=broken))["ffmpeg_runs"]["code"] == "FFMPEG_NOT_RUNNABLE"
    report = _checks(tmp_path, which=lambda name: None)
    assert _by_id(report)["ffmpeg_runs"]["status"] == "skip"


def test_unwritable_license_folder_is_a_failure(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    report = _checks(tmp_path, license_folder=blocker / "license")
    assert _by_id(report)["license_folder_writable"]["code"] == "WRITE_PERMISSION_DENIED"
    assert report["status"] == "fail"


def test_workspace_and_disk_warnings(tmp_path, monkeypatch):
    report = _checks(tmp_path, workspace_root=tmp_path / "missing-ws")
    assert _by_id(report)["workspace"]["code"] == "WORKSPACE_UNRESOLVED"
    monkeypatch.setattr(setup_check.shutil, "disk_usage", lambda _path: SimpleNamespace(free=1024**3, total=0, used=0))
    item = _by_id(_checks(tmp_path))["disk_space"]
    assert (item["status"], item["code"]) == ("warn", "DISK_SPACE_LOW")


def test_license_check_depends_on_build_policy(tmp_path, release_build, machine):
    report = _checks(tmp_path, license_folder=release_build)
    assert (_by_id(report)["license"]["status"], _by_id(report)["license"]["code"]) == ("fail", "LICENSE_MISSING")
    licensing.activate(write(tmp_path / "l.json", issue()), home=release_build, keyring=keyring(), now=T0)
    item = _by_id(_checks(tmp_path, license_folder=release_build))["license"]
    assert item["status"] == "pass" and "14" in item["detail"]
    expired = _checks(tmp_path, license_folder=release_build, now=T0.replace(year=2027))
    assert _by_id(expired)["license"]["code"] == "LICENSE_EXPIRED"


def test_source_build_does_not_require_a_license(tmp_path):
    item = _by_id(_checks(tmp_path))["license"]
    assert item["status"] == "pass" and item["code"] is None


def test_setup_check_json_matches_contract_and_cli_exit_codes(tmp_path, monkeypatch, capsys):
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SETUP_SCHEMA.read_text(encoding="utf-8")))
    monkeypatch.setenv(licensing.LICENSE_HOME_ENV, str(tmp_path / "license"))
    monkeypatch.setattr(setup_check.shutil, "which", lambda name: None)
    assert main(["setup", "check", "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    validator.validate(report)
    assert {"FFMPEG_MISSING", "FFPROBE_MISSING"} <= set(report["recovery_codes"])
    for overrides in ({}, dict(python_version=(3, 9), module_available=lambda name: False, runner=_runner(1))):
        validator.validate(_checks(tmp_path, **overrides))

    assert main(["setup", "check", "--lang", "en"]) == 2
    out = capsys.readouterr().out
    assert "[FAIL] ffmpeg" in out and "Error FFMPEG_MISSING" in out and "brew install ffmpeg" in out
    assert "Required checks failed" in out


def test_setup_report_holds_no_absolute_paths(tmp_path, monkeypatch):
    monkeypatch.setenv(licensing.LICENSE_HOME_ENV, str(tmp_path / "license"))
    report = setup_check.run_checks(config={}, workspace_root=tmp_path)
    text = json.dumps(report, ensure_ascii=False)
    assert str(tmp_path) not in text and str(Path.home()) not in text


# ---------------------------------------------------------------------------
# recovery catalog


def _emitted_codes() -> set[str]:
    codes: set[str] = set()
    for module in ("licensing.py", "sample_project.py", "diagnostics.py", "setup_check.py"):
        source = (ENGINE_SOURCE / module).read_text(encoding="utf-8")
        codes.update(re.findall(r"Error\(\s*\"([A-Z][A-Z0-9_]+)\"", source))
        codes.update(re.findall(r"\"(?:fail|warn)\"[^\n]*?\"([A-Z][A-Z0-9_]{3,})\"\)", source))
    return codes


def test_every_emitted_code_has_bilingual_recovery_steps():
    emitted = _emitted_codes()
    assert {"LICENSE_EXPIRED", "FFMPEG_MISSING", "DIAGNOSTICS_CONSENT_REQUIRED", "SAMPLE_TARGET_NOT_EMPTY", "DISK_SPACE_LOW"} <= emitted
    assert emitted <= set(recovery.CATALOG)
    for code, entry in recovery.CATALOG.items():
        assert entry.severity in {"error", "warning"}
        for language in recovery.LANGUAGES:
            text = entry.text[language]
            assert text["title"] and text["cause"] and text["steps"], (code, language)
        # Korean text is Korean and English text has no Hangul.
        assert re.search(r"[가-힣]", entry.text["ko"]["title"])
        assert not re.search(r"[가-힣]", json.dumps(entry.text["en"], ensure_ascii=False)), code


def test_license_errors_exit_3_environment_errors_exit_2():
    for code, entry in recovery.CATALOG.items():
        if code.startswith("LICENSE_"):
            assert entry.exit_code == 3
        elif entry.severity == "warning":
            assert entry.exit_code == 0


def test_recover_command_outputs_and_language_resolution(capsys, monkeypatch):
    assert main(["recover", "LICENSE_EXPIRED"]) == 0
    out = capsys.readouterr().out
    assert "라이선스가 만료되었습니다" in out and "vea license activate" in out and "INSTALL.ko.md#license_expired" in out
    assert main(["recover", "license_expired", "--lang", "en", "--json"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert item["language"] == "en" and item["guide"].endswith("INSTALL.en.md#license_expired")
    assert main(["recover", "NOPE"]) == 2
    assert main(["recover", "--list"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == len(recovery.CATALOG)
    assert recovery.resolve_language(None, {"VEA_LANG": "en_US"}) == "en"
    assert recovery.resolve_language(None, {"LANG": "ko_KR.UTF-8"}) == "ko"
    assert recovery.resolve_language(None, {"LANG": "fr_FR"}) == "ko"
    assert recovery.resolve_language("en", {"VEA_LANG": "ko"}) == "en"


def test_unexpected_errors_point_to_recovery(monkeypatch, capsys, tmp_path):
    def boom(_args):
        raise RuntimeError("ffmpeg를 찾을 수 없습니다. FFmpeg 공식 배포본을 설치하고 PATH를 확인하세요.")

    monkeypatch.setattr(cli, "_command_report", boom)
    parser_main = cli.main
    assert parser_main(["report", str(tmp_path)]) == 1
    assert "vea recover FFMPEG_MISSING" in capsys.readouterr().err

    def other(_args):
        raise RuntimeError("something else")

    monkeypatch.setattr(cli, "_command_report", other)
    assert parser_main(["report", str(tmp_path)]) == 1
    assert "vea recover UNEXPECTED_ERROR" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# install guides (Korean / English) contract


def _guide(language: str) -> str:
    return GUIDES[language].read_text(encoding="utf-8")


def test_guides_have_the_same_steps_in_the_same_order():
    steps = {language: re.findall(r"<!-- step: ([a-z-]+) -->", _guide(language)) for language in GUIDES}
    assert steps["ko"] == steps["en"]
    assert steps["ko"] == ["requirements", "install", "setup-check", "license", "sample", "first-project", "diagnostics", "troubleshooting"]


def test_guides_document_every_recovery_code_with_the_same_steps():
    for language in GUIDES:
        text = _guide(language)
        for code, entry in recovery.CATALOG.items():
            assert f"### {code}\n" in text, (language, code)
            section = text.split(f"### {code}\n", 1)[1].split("\n### ", 1)[0]
            for step in entry.text[language]["steps"]:
                assert step in section, (language, code, step)


def test_every_vea_command_in_the_guides_parses():
    parser = build_parser()
    commands = set()
    sources = [_guide(language) for language in GUIDES]
    sources += [json.dumps(entry.text, ensure_ascii=False) for entry in recovery.CATALOG.values()]
    sources += [json.dumps(recovery.SUPPORT_ESCALATION, ensure_ascii=False)]
    for text in sources:
        commands.update(re.findall(r"`(vea [^`]+)`", text))
        for block in re.findall(r"```sh\n(.*?)```", text, flags=re.S):
            commands.update(line.strip() for line in block.splitlines() if line.strip().startswith("vea "))
    assert len(commands) >= 15
    for command in sorted(commands):
        command = re.sub(r"<[^<>]+>", "x", command)
        tokens = command.split()[1:]
        if tokens == ["--version"]:
            continue
        # Prose may name a command without its required argument ("run `vea license activate` again").
        for candidate in (tokens, tokens + ["x.json"]):
            try:
                parser.parse_args(candidate)
                break
            except SystemExit:
                continue
        else:
            pytest.fail(f"guide command does not parse: {command}")


def test_guides_state_the_privacy_defaults_and_offline_activation():
    ko, en = _guide("ko"), _guide("en")
    for phrase in ("원본 영상", "의뢰문", "전사문", "절대 경로", "네트워크를 쓰지 않습니다", "판매자 승인 단계는 없습니다"):
        assert phrase in ko
    for phrase in ("source video", "client requests", "transcripts", "absolute paths", "does not use the network", "no seller approval step"):
        assert phrase in en
    assert "[English](INSTALL.en.md)" in ko and "[한국어](INSTALL.ko.md)" in en


def test_installers_run_the_setup_check():
    mac = (REPOSITORY_ROOT / "engine" / "scripts" / "install-macos.sh").read_text(encoding="utf-8")
    assert ".venv-macos/bin/vea setup check" in mac
    windows = (REPOSITORY_ROOT / "engine" / "scripts" / "install-windows.ps1").read_text(encoding="utf-8-sig")
    assert "& $VeaExe setup check --json" in windows  # ASCII JSON for CP949 consoles


def test_sample_readme_and_manifest_commands_parse():
    parser = build_parser()
    parser.parse_args(sample_project.prepare_arguments(Path("sample")))
    for command in ("vea report project", "vea verify project"):
        parser.parse_args(command.split()[1:])
    assert diagnostics.SCHEMA == "vea-diagnostics-bundle-v1"
