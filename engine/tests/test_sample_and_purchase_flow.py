"""R7 (AMO-11): sample project and the simulated trial → purchase → offline re-run flow."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from _r7_helpers import T0, clock, machine, offline  # noqa: F401
from vea import distribution_build, licensing, sample_project
from vea.cli import main

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_SCHEMA = REPOSITORY_ROOT / "contracts" / "schemas" / "vea-sample-project-v1.schema.json"


def _require_ffmpeg():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg/FFprobe가 필요합니다.")


def _load_simulator():
    spec = importlib.util.spec_from_file_location("license_store_simulator", REPOSITORY_ROOT / "tools" / "license_store_simulator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# sample project


def test_sample_refuses_non_empty_folder_and_missing_ffmpeg(tmp_path, monkeypatch, capsys):
    target = tmp_path / "used"
    target.mkdir()
    (target / "keep.txt").write_text("mine", encoding="utf-8")
    assert main(["sample", "create", str(target)]) == 2
    assert "SAMPLE_TARGET_NOT_EMPTY" in capsys.readouterr().err
    assert [path.name for path in target.iterdir()] == ["keep.txt"]

    monkeypatch.setattr(sample_project.shutil, "which", lambda name: None)
    with pytest.raises(sample_project.SampleError) as error:
        sample_project.create_sample(tmp_path / "new", which=lambda name: None)
    assert error.value.code == "FFMPEG_MISSING"
    assert not (tmp_path / "new").exists()


def test_sample_manifest_matches_contract_and_files(tmp_path):
    _require_ffmpeg()
    jsonschema = pytest.importorskip("jsonschema")
    folder = tmp_path / "sample"
    manifest = sample_project.create_sample(folder)
    jsonschema.Draft202012Validator(json.loads(SAMPLE_SCHEMA.read_text(encoding="utf-8"))).validate(manifest)
    assert json.loads((folder / sample_project.MANIFEST_NAME).read_text(encoding="utf-8")) == manifest
    for item in manifest["files"]:
        assert hashlib.sha256((folder / item["name"]).read_bytes()).hexdigest() == item["sha256"]
    readme = (folder / sample_project.README_NAME).read_text(encoding="utf-8")
    assert "[한국어]" in readme and "[English]" in readme and manifest["next_commands"][0] in readme
    # Commands are relative so the README works wherever the folder is.
    assert str(tmp_path) not in json.dumps(manifest) and str(tmp_path) not in readme


def test_sample_run_produces_the_expected_rough_cut(tmp_path, capsys):
    _require_ffmpeg()
    folder = tmp_path / "첫 샘플"
    assert main(["sample", "create", str(folder), "--run"]) == 0
    project = folder / sample_project.PROJECT_NAME
    for relative in ("04_ROUGHCUT/roughcut.xml", "04_ROUGHCUT/edit_map.json", "10_REPORTS/validation.md"):
        assert (project / relative).is_file(), relative
    clips = json.loads((project / "04_ROUGHCUT" / "edit_map.json").read_text(encoding="utf-8"))["clips"]
    assert [(clip["source_in_frame"], clip["source_out_frame"]) for clip in clips] == sample_project.EXPECTED_SEGMENTS
    source_hash = json.loads((folder / sample_project.MANIFEST_NAME).read_text(encoding="utf-8"))["files"][0]["sha256"]
    assert hashlib.sha256((folder / sample_project.SOURCE_NAME).read_bytes()).hexdigest() == source_hash
    assert main(["verify", str(project)]) == 0


# ---------------------------------------------------------------------------
# simulated purchase: no seller step, offline after activation


@pytest.fixture
def sandbox_release(tmp_path, monkeypatch):
    """License-required build that accepts the local sandbox store (simulator)."""
    monkeypatch.setattr(distribution_build, "REQUIRE_LICENSE", True)
    monkeypatch.setattr(distribution_build, "ALLOW_SANDBOX_KEYRING", True)
    monkeypatch.setattr(distribution_build, "TRUSTED_LICENSE_KEYS", {})
    simulator = _load_simulator()
    store = tmp_path / "store"
    assert simulator.main(["init", "--dir", str(store)]) == 0
    monkeypatch.setenv(licensing.SANDBOX_KEYRING_ENV, str(store / simulator.KEYRING_FILE))
    monkeypatch.setenv(licensing.LICENSE_HOME_ENV, str(tmp_path / "license-home"))
    return simulator, store


def _buy(simulator, store, tmp_path, name, *args):
    output = tmp_path / f"{name}.json"
    assert simulator.main(["issue", "--dir", str(store), "--output", str(output), *args]) == 0
    return output


def test_trial_to_purchase_to_offline_rerun_without_seller_step(tmp_path, sandbox_release, machine, clock, offline, capsys, monkeypatch):
    _require_ffmpeg()
    simulator, store = sandbox_release
    # The simulator stamps licenses with the real time; align the controlled clock to it.
    from datetime import datetime, timezone

    clock.moment = datetime.now(timezone.utc)
    sample = tmp_path / "sample"
    assert main(["sample", "create", str(sample)]) == 0
    prepare = sample_project.prepare_arguments(sample)
    capsys.readouterr()

    # 1. before any license: processing stops with the recovery steps
    assert main(prepare) == 3
    assert "LICENSE_MISSING" in capsys.readouterr().err

    # 2. trial sign-up → license e-mailed automatically → activate → run
    trial = _buy(simulator, store, tmp_path, "trial", "--edition", "trial", "--days", "14")
    assert main(["license", "activate", str(trial)]) == 0
    assert main(prepare) == 0
    capsys.readouterr()

    # 3. trial expires: blocked with purchase guidance, project untouched
    project = sample / sample_project.PROJECT_NAME
    xml_hash = hashlib.sha256((project / "04_ROUGHCUT" / "roughcut.xml").read_bytes()).hexdigest()
    clock.advance(days=15)
    assert main(["roughcut", str(project)]) == 3
    err = capsys.readouterr().err
    assert "LICENSE_EXPIRED" in err and "vea license activate" in err
    assert hashlib.sha256((project / "04_ROUGHCUT" / "roughcut.xml").read_bytes()).hexdigest() == xml_hash

    # 4. purchase bound to this machine's code → activate (local signature check only)
    assert main(["license", "machine-code"]) == 0
    code = capsys.readouterr().out.strip()
    purchased = _buy(simulator, store, tmp_path, "purchased", "--edition", "standard", "--machine-code", code, "--max-version", "0.9")
    assert main(["license", "activate", str(purchased)]) == 0
    assert main(["roughcut", str(project)]) == 0

    # 5. a year later, still offline (network calls fail the test): re-run works
    clock.advance(days=365)
    purchased.unlink()
    capsys.readouterr()
    assert main(["license", "status", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert (status["state"], status["edition"], status["environment"]) == ("valid", "standard", "sandbox")
    assert main(["roughcut", str(project)]) == 0

    # 6. an old trial cannot replace the purchase; setup check stays green on the license
    assert main(["license", "activate", str(trial)]) == 3
    assert "LICENSE_" in capsys.readouterr().err
    capsys.readouterr()
    assert main(["setup", "check", "--json"]) in (0, 2)
    report = json.loads(capsys.readouterr().out)
    assert next(item for item in report["checks"] if item["id"] == "license")["status"] == "pass"


def test_purchase_for_another_machine_is_refused(tmp_path, sandbox_release, machine, capsys):
    simulator, store = sandbox_release
    purchased = _buy(simulator, store, tmp_path, "p", "--edition", "standard", "--machine-code", "f" * 32)
    assert main(["license", "activate", str(purchased)]) == 3
    assert "LICENSE_MACHINE_MISMATCH" in capsys.readouterr().err


def test_simulator_never_overwrites_and_keeps_seed_out_of_keyring(tmp_path, sandbox_release):
    simulator, store = sandbox_release
    keyring_text = (store / simulator.KEYRING_FILE).read_text(encoding="utf-8")
    seed = (store / simulator.SEED_FILE).read_bytes()
    assert seed.hex() not in keyring_text and len(seed) == 32
    assert simulator.main(["init", "--dir", str(store)]) == 2
    output = _buy(simulator, store, tmp_path, "t", "--edition", "trial")
    assert simulator.main(["issue", "--dir", str(store), "--output", str(output), "--edition", "trial"]) == 2
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["payload"]["environment"] == "sandbox"
    assert document["payload"]["expires_at"] is not None


def test_offline_guard_really_blocks_network(offline):
    import socket

    with pytest.raises(AssertionError):
        socket.create_connection(("example.invalid", 443), timeout=1)
    assert T0 + timedelta(days=1) > T0
