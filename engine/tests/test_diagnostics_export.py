"""R7 (AMO-11): consent-based diagnostics export that excludes private data by default."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from _r7_helpers import offline  # noqa: F401
from vea import diagnostics, licensing
from vea.cli import main

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = REPOSITORY_ROOT / "contracts" / "schemas" / "vea-diagnostics-bundle-v1.schema.json"

MEDIA_MARKER = b"MEDIA-BYTES-7f3a"
TRANSCRIPT_MARKER = "TRANSCRIPT-SENTENCE-91c2"
REQUEST_MARKER = "CLIENT-REQUEST-55d0"
EMAIL = "editor.person@example.com"


@pytest.fixture
def project(tmp_path):
    """A project whose files and error messages carry private markers."""
    root = tmp_path / "Client Name Project"
    source = tmp_path / "raw footage" / "client_interview.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(MEDIA_MARKER)
    for relative, content in {
        "01_SOURCE/client_interview.mp4": MEDIA_MARKER,
        "05_AUDIO/roughcut_voice.wav": MEDIA_MARKER,
        "02_INSTRUCTIONS/client_request.txt": REQUEST_MARKER.encode(),
        "07_TRANSCRIPTS/transcript_reviewed.srt": f"1\n00:00:00,000 --> 00:00:01,000\n{TRANSCRIPT_MARKER}\n".encode(),
        "03_ANALYSIS/whisper_segments.json": json.dumps({"text": TRANSCRIPT_MARKER}).encode(),
    }.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (root / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_structure_version": 1, "progress_status": "prepared", "source_file": str(source), "title": "Client Name"}),
        encoding="utf-8",
    )
    home_file = str(Path.home() / "Movies" / "other.mov")
    (root / "checkpoint.json").write_text(
        json.dumps(
            {
                "version": 1,
                "current_stage": "transcribe",
                "stages": {
                    "media_probe": {"status": "completed", "started_at": "a", "finished_at": "b", "error": None},
                    "transcribe": {
                        "status": "failed",
                        "started_at": "c",
                        "finished_at": None,
                        "error": f"FileNotFoundError: {source} (contact {EMAIL}; also {home_file})",
                    },
                },
                "errors": [{"stage": "transcribe", "at": "c", "error": f"OSError: {root / '05_AUDIO' / 'x.wav'}"}],
            }
        ),
        encoding="utf-8",
    )
    (root / "10_REPORTS").mkdir()
    (root / "10_REPORTS" / "validation.json").write_text(
        json.dumps({"issues": [{"severity": "warning", "code": "subtitle_gap", "message": f"'{TRANSCRIPT_MARKER}' 뒤 공백"}]}),
        encoding="utf-8",
    )
    return {"root": root, "source": source}


def _all_bytes(path: Path) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return b"\n".join(archive.read(name) for name in archive.namelist()) + b"\n".join(
            name.encode() for name in archive.namelist()
        )


def _export(tmp_path, project, *extra):
    output = tmp_path / "out" / "diag.zip"
    code = main(["diagnostics", "export", "--output", str(output), "--project-dir", str(project["root"]), *extra])
    return code, output


@pytest.fixture(autouse=True)
def _license_home(tmp_path, monkeypatch):
    monkeypatch.setenv(licensing.LICENSE_HOME_ENV, str(tmp_path / "license"))


def test_without_consent_only_a_preview_is_shown_and_nothing_is_written(tmp_path, project, capsys):
    code, output = _export(tmp_path, project)
    assert code == 2 and not output.exists() and not output.parent.exists()
    captured = capsys.readouterr()
    assert "DIAGNOSTICS_CONSENT_REQUIRED" in captured.err
    assert "source_media: never_included (2)" in captured.out
    assert "transcript: excluded_by_default (2)" in captured.out
    assert "client_request: never_included (1)" in captured.out


def test_default_bundle_excludes_media_requests_transcripts_and_identifying_paths(tmp_path, project, offline):
    code, output = _export(tmp_path, project, "--yes")
    assert code == 0
    data = _all_bytes(output)
    for forbidden in (
        MEDIA_MARKER,
        TRANSCRIPT_MARKER.encode(),
        REQUEST_MARKER.encode(),
        EMAIL.encode(),
        str(project["root"]).encode(),
        str(project["source"]).encode(),
        str(Path.home()).encode(),
        b"client_interview",
        b"Client Name",
        str(tmp_path).encode(),
    ):
        assert forbidden not in data, forbidden
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("diagnostics.json"))
        summary = json.loads(archive.read("project/summary.json"))
    assert names == ["diagnostics.json", "environment.json", "setup_check.json", "license_status.json", "project/summary.json"]
    assert manifest["consent"]["method"] == "flag"
    assert manifest["privacy"] == {
        "source_media": "never_included",
        "client_request": "never_included",
        "transcripts": "excluded_by_default",
        "identifying_paths": "redacted_by_default",
        "network": "not_used",
    }
    # still useful: stage status, error type and placeholders, validation codes
    stage = summary["checkpoint"]["stages"]["transcribe"]
    assert stage["status"] == "failed" and stage["error"].startswith("FileNotFoundError: <SOURCE>")
    assert "<EMAIL>" in stage["error"] and "<HOME>" in stage["error"]
    assert summary["checkpoint"]["errors"][0]["error"] == "OSError: <PROJECT>/05_AUDIO/x.wav"
    assert summary["validation_issues"] == [{"severity": "warning", "code": "subtitle_gap"}]
    assert summary["file_counts"] == {"client_request": 1, "project_file": 3, "source_media": 2, "transcript": 2}


def test_manifest_matches_contract_and_hashes(tmp_path, project):
    jsonschema = pytest.importorskip("jsonschema")
    import hashlib

    _, output = _export(tmp_path, project, "--yes", "--include-transcripts")
    with zipfile.ZipFile(output) as archive:
        manifest = json.loads(archive.read("diagnostics.json"))
        for item in manifest["contents"]:
            assert hashlib.sha256(archive.read(item["name"])).hexdigest() == item["sha256"]
    jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8"))).validate(manifest)


def test_transcripts_and_paths_only_by_explicit_option(tmp_path, project):
    code, output = _export(tmp_path, project, "--yes", "--include-transcripts")
    assert code == 0
    data = _all_bytes(output)
    assert TRANSCRIPT_MARKER.encode() in data
    assert MEDIA_MARKER not in data and REQUEST_MARKER.encode() not in data
    assert str(project["root"]).encode() not in data and b"transcript_reviewed" not in data
    with zipfile.ZipFile(output) as archive:
        manifest = json.loads(archive.read("diagnostics.json"))
    assert manifest["privacy"]["transcripts"] == "included_by_consent"
    assert manifest["consent"]["options"] == {"include_transcripts": True, "include_paths": False}

    output2 = tmp_path / "with-paths.zip"
    assert main(["diagnostics", "export", "--output", str(output2), "--project-dir", str(project["root"]), "--yes", "--include-paths"]) == 0
    data = _all_bytes(output2)
    assert str(project["source"]).encode() in data
    assert TRANSCRIPT_MARKER.encode() not in data and MEDIA_MARKER not in data
    assert EMAIL.encode() not in data  # e-mail addresses are masked even with --include-paths


def test_interactive_prompt_records_consent_and_refusal_writes_nothing(tmp_path, project, monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    code, output = _export(tmp_path, project)
    assert code == 2 and not output.exists()
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    code, output = _export(tmp_path, project)
    assert code == 0
    with zipfile.ZipFile(output) as archive:
        assert json.loads(archive.read("diagnostics.json"))["consent"]["method"] == "prompt"


def test_existing_output_is_never_overwritten(tmp_path, project, capsys):
    output = tmp_path / "out" / "diag.zip"
    output.parent.mkdir()
    output.write_bytes(b"keep me")
    code, _ = _export(tmp_path, project, "--yes")
    assert code == 2 and output.read_bytes() == b"keep me"
    assert "DIAGNOSTICS_OUTPUT_EXISTS" in capsys.readouterr().err
    assert [path.name for path in output.parent.iterdir()] == ["diag.zip"]


def test_bundle_without_project_and_with_license_status(tmp_path):
    output = tmp_path / "plain.zip"
    assert main(["diagnostics", "export", "--output", str(output), "--yes"]) == 0
    with zipfile.ZipFile(output) as archive:
        assert "project/summary.json" not in archive.namelist()
        status = json.loads(archive.read("license_status.json"))
    assert status["state"] == "missing"


def test_license_id_is_hashed_in_bundle():
    plan = diagnostics.plan_bundle(setup_report={}, license_status={"license_id": "standard-abcdef", "state": "valid"})
    text = plan.entries["license_status.json"].decode()
    assert "standard-abcdef" not in text and "sha256:" in text


def test_redactor_handles_windows_unc_and_file_urls():
    redactor = diagnostics.Redactor(include_paths=False)
    windows_home = "C:\\" + "Users" + "\\someone\\Videos\\a.mp4"
    text = redactor.text(windows_home + r" \\server\share\b.mov file:///Volumes/SSD/c.mov /tmp/d.wav ok 1/2")
    assert "someone" not in text and "server" not in text and "SSD" not in text and "/tmp" not in text
    assert text.endswith("ok 1/2")


def test_classification():
    assert diagnostics.classify(Path("01_SOURCE/a.MOV")) == "source_media"
    assert diagnostics.classify(Path("02_INSTRUCTIONS/request.json")) == "client_request"
    assert diagnostics.classify(Path("07_TRANSCRIPTS/x.json")) == "transcript"
    assert diagnostics.classify(Path("04_ROUGHCUT/roughcut.srt")) == "transcript"
    assert diagnostics.classify(Path("04_ROUGHCUT/edit_map.json")) == "project_file"
