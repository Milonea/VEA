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
    # still useful: stage status, exception class only, validation codes
    stages = {item["stage"]: item for item in summary["checkpoint"]["stages"]}
    # "transcribe" alone is not a stage VEA writes, so it is not shared by name
    assert set(stages) == {"media_probe"} and summary["checkpoint"]["unlisted_stages"] == 1
    assert summary["checkpoint"]["errors"] == [{"stage": None, "at": None, "error_type": "OSError"}]
    assert summary["validation_issues"] == [{"severity": "warning", "code": "other"}]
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
    assert main(["diagnostics", "export", "--output", str(output2), "--project-dir", str(project["root"]), "--yes", "--include-paths", "--include-transcripts"]) == 0
    data = _all_bytes(output2)
    # --include-paths keeps real transcript file names; the project summary never carries free text
    assert b"project/transcripts/07_TRANSCRIPTS/transcript_reviewed.srt" in data
    assert str(project["source"]).encode() not in data
    assert MEDIA_MARKER not in data and REQUEST_MARKER.encode() not in data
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


# ---------------------------------------------------------------------------
# review HOLD 1: only fixed stage/status/error-code fields leave the machine


def test_free_form_errors_and_spaced_external_paths_never_reach_the_default_zip(tmp_path, project):
    external = "/Volumes/Ext SSD/Secret Client Show/raw take 03.mov"
    windows = "E:" + "\\Client Work\\Show Name\\cut 1.mp4"
    checkpoint = json.loads((project["root"] / "checkpoint.json").read_text(encoding="utf-8"))
    checkpoint["stages"]["transcribe_chunk_0001"] = {"status": "failed", "error": None}
    checkpoint["stages"]["transcribe_chunk_0001"]["error"] = (
        f"RuntimeError: {external} 처리 실패 — '{TRANSCRIPT_MARKER}' / 의뢰: {REQUEST_MARKER} ({windows})"
    )
    checkpoint["stages"]["Secret Client stage"] = {"status": "failed", "error": "ValueError: x"}
    checkpoint["current_stage"] = f"{external}"
    checkpoint["errors"].append({"stage": "Show Name", "at": "2026-12-01T00:00:00Z", "error": f"{external}: no type"})
    (project["root"] / "checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf-8")
    validation = {"issues": [{"severity": f"see {external}", "code": f"bad code {REQUEST_MARKER}"}]}
    (project["root"] / "10_REPORTS" / "validation.json").write_text(json.dumps(validation), encoding="utf-8")

    code, output = _export(tmp_path, project, "--yes")
    assert code == 0
    extracted = tmp_path / "extracted"
    with zipfile.ZipFile(output) as archive:
        archive.extractall(extracted)
    text = "\n".join(path.read_text(encoding="utf-8") for path in sorted(extracted.rglob("*")) if path.is_file())
    for fragment in (
        "Ext SSD", "Secret Client", "raw take", "Client Work", "Show Name", "cut 1",
        TRANSCRIPT_MARKER, REQUEST_MARKER, "처리 실패", "no type", "bad code",
    ):
        assert fragment not in text, fragment
    summary = json.loads((extracted / "project" / "summary.json").read_text(encoding="utf-8"))
    stages = {item["stage"]: item for item in summary["checkpoint"]["stages"]}
    assert stages["transcribe_chunk_0001"]["error_type"] == "RuntimeError"
    assert "Secret Client stage" not in stages and summary["checkpoint"]["current_stage"] is None
    assert summary["checkpoint"]["errors"][-1] == {"stage": None, "at": "2026-12-01T00:00:00Z", "error_type": "other"}
    assert summary["validation_issues"] == [{"severity": "other", "code": "other"}]
    # every string value in the summary is a fixed token, timestamp or count key
    def strings(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from strings(child)
        elif isinstance(value, list):
            for child in value:
                yield from strings(child)
        elif isinstance(value, str):
            yield value
    assert all(" " not in item and "/" not in item and "\\" not in item for item in strings(summary))


# ---------------------------------------------------------------------------
# review HOLD 2: client requests stay out even with --include-transcripts


def test_include_transcripts_never_exports_client_requests_or_unlisted_files(tmp_path, project):
    root = project["root"]
    extras = {
        "02_instructions/notes.srt": "REQ-LOWER-SRT",
        "02_Instructions/transcript_request.json": "REQ-MIXED-JSON",
        "sub/02_INSTRUCTIONS/whisper.vtt": "REQ-NESTED-VTT",
        "03_ANALYSIS/instructions.json": "REQ-PARSED",
        "04_ROUGHCUT/roughcut_cut.srt": "SRT-OUTSIDE-TRANSCRIPTS",
        "07_TRANSCRIPTS/notes.txt": "TXT-IN-TRANSCRIPTS",
        "07_TRANSCRIPTS/nested/deep.srt": "NESTED-TRANSCRIPT",
        "07_transcripts/lower.srt": "LOWER-TRANSCRIPT-DIR-OK",
    }
    for relative, marker in extras.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(marker, encoding="utf-8")

    code, output = _export(tmp_path, project, "--yes", "--include-transcripts")
    assert code == 0
    data = _all_bytes(output)
    for marker in ("REQ-LOWER-SRT", "REQ-MIXED-JSON", "REQ-NESTED-VTT", "REQ-PARSED", REQUEST_MARKER,
                   "SRT-OUTSIDE-TRANSCRIPTS", "TXT-IN-TRANSCRIPTS", "NESTED-TRANSCRIPT"):
        assert marker.encode() not in data, marker
    assert TRANSCRIPT_MARKER.encode() in data
    with zipfile.ZipFile(output) as archive:
        manifest = json.loads(archive.read("diagnostics.json"))
    excluded = {item["category"]: item["files"] for item in manifest["excluded"]}
    assert excluded["client_request"] == 5
    # 07_TRANSCRIPTS/transcript_reviewed.srt is shared; the folder name matches case-insensitively
    shared = [item["name"] for item in manifest["contents"] if item["category"] == "transcript"]
    assert len(shared) == 2


@pytest.mark.parametrize(
    "relative, category",
    [
        ("02_instructions/a.srt", "client_request"),
        ("02_Instructions/transcript.json", "client_request"),
        ("x/02_INSTRUCTIONS/whisper.vtt", "client_request"),
        ("03_ANALYSIS/instructions.json", "client_request"),
        ("02_INSTRUCTIONS/request.json", "client_request"),
        ("07_transcripts/a.json", "transcript"),
        ("02_instructions/a.mp4", "source_media"),
    ],
)
def test_classification_is_case_insensitive_and_request_first(relative, category):
    assert diagnostics.classify(Path(relative)) == category


def test_exportable_transcripts_are_limited_to_format_and_folder():
    assert diagnostics.exportable_transcript(Path("07_TRANSCRIPTS/a.srt"))
    assert diagnostics.exportable_transcript(Path("07_transcripts/b.json"))
    assert not diagnostics.exportable_transcript(Path("07_TRANSCRIPTS/a.txt"))
    assert not diagnostics.exportable_transcript(Path("07_TRANSCRIPTS/x/a.srt"))
    assert not diagnostics.exportable_transcript(Path("04_ROUGHCUT/a.srt"))
    assert not diagnostics.exportable_transcript(Path("02_instructions/a.srt"))


# ---------------------------------------------------------------------------
# review HOLD 4: no overwrite on volumes without hard links


def _plan():
    return diagnostics.plan_bundle(setup_report={}, license_status={"state": "missing"})


def test_fallback_without_hard_links_refuses_a_name_created_after_the_check(tmp_path, monkeypatch):
    target = tmp_path / "race.zip"

    def link_unsupported_after_race(_src, dst):
        Path(dst).write_bytes(b"someone else's file")  # appears right after the existence check
        raise OSError(1, "Operation not permitted (no hard links)")

    monkeypatch.setattr(diagnostics.os, "link", link_unsupported_after_race)
    with pytest.raises(diagnostics.DiagnosticsError) as error:
        diagnostics.write_bundle(_plan(), target, consent_method="flag")
    assert error.value.code == "DIAGNOSTICS_OUTPUT_EXISTS"
    assert target.read_bytes() == b"someone else's file"
    assert [path.name for path in tmp_path.iterdir()] == ["race.zip"]  # temp file removed


def test_fallback_without_hard_links_writes_a_new_file_exclusively(tmp_path, monkeypatch):
    def no_links(_src, _dst):
        raise OSError(1, "Operation not permitted (no hard links)")

    monkeypatch.setattr(diagnostics.os, "link", no_links)
    target = tmp_path / "fat.zip"
    result = diagnostics.write_bundle(_plan(), target, consent_method="flag")
    with zipfile.ZipFile(target) as archive:
        assert "diagnostics.json" in archive.namelist()
    assert result["bytes"] == target.stat().st_size
    assert [path.name for path in tmp_path.iterdir()] == ["fat.zip"]


def test_fallback_write_failure_removes_only_its_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics.os, "link", lambda _s, _d: (_ for _ in ()).throw(OSError(1, "no links")))
    real_fdopen = diagnostics.os.fdopen
    calls = {"count": 0}

    def fdopen(fd, *args, **kwargs):
        calls["count"] += 1
        handle = real_fdopen(fd, *args, **kwargs)
        if calls["count"] == 2:  # the exclusive target, not the temp file
            handle.close()
            raise OSError(28, "No space left on device (simulated)")
        return handle

    monkeypatch.setattr(diagnostics.os, "fdopen", fdopen)
    target = tmp_path / "full.zip"
    with pytest.raises(OSError):
        diagnostics.write_bundle(_plan(), target, consent_method="flag")
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# review HOLD (2nd): damaged checkpoints and unlisted names


def test_damaged_checkpoint_values_do_not_stop_the_export(tmp_path, project):
    root = project["root"]
    checkpoint = {
        "version": "1",
        "current_stage": ["media_probe"],
        "stages": {
            "media_probe": {"status": [], "started_at": 5, "finished_at": {"x": 1}, "error": ["boom"]},
            "xml_export": {"status": {"a": 1}, "error": 42},
            "audio_roughcut": "not a mapping",
            "AcmeClient2026": {"status": "completed"},
            "ProjectX7": {"status": "failed", "error": "AcmeClient2026Error: leaked"},
            "transcribe_AcmeClient2026_chunk_0003": {"status": "completed", "error": None},
            "glossary_revert_0123456789ab": {"status": "skipped"},
        },
        "errors": {"not": "a list"},
    }
    (root / "checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf-8")
    (root / "10_REPORTS" / "validation.json").write_text(
        json.dumps({"issues": [{"severity": [], "code": {"x": 1}}, {"severity": "error", "code": "AcmeClient2026"}, "junk"]}),
        encoding="utf-8",
    )
    (root / "project.json").write_text(json.dumps({"schema_version": True, "progress_status": ["prepared"]}), encoding="utf-8")

    code, output = _export(tmp_path, project, "--yes")
    assert code == 0
    data = _all_bytes(output)
    for marker in (b"AcmeClient2026", b"ProjectX7", b"leaked", b"boom"):
        assert marker not in data, marker
    with zipfile.ZipFile(output) as archive:
        summary = json.loads(archive.read("project/summary.json"))
    stages = {item["stage"]: item for item in summary["checkpoint"]["stages"]}
    assert set(stages) == {"media_probe", "xml_export", "transcribe_named_chunk_0003", "glossary_revert"}
    assert stages["media_probe"] == {"stage": "media_probe", "status": "other", "started_at": None, "finished_at": None, "error_type": "other"}
    assert stages["xml_export"]["status"] == "other" and stages["xml_export"]["error_type"] == "other"
    assert stages["glossary_revert"]["status"] == "skipped"
    assert summary["checkpoint"]["unlisted_stages"] == 3
    assert summary["checkpoint"]["version"] is None and summary["checkpoint"]["current_stage"] is None
    assert summary["checkpoint"]["errors"] == []
    assert summary["validation_issues"] == [{"severity": "other", "code": "other"}, {"severity": "error", "code": "other"}]
    assert summary["project"] == {"schema_version": None, "project_structure_version": None, "progress_status": "other"}


def test_allowlists_cover_what_vea_writes():
    import re as _re

    source_root = REPOSITORY_ROOT / "engine" / "src" / "vea"
    written_stages, written_codes = set(), set()
    for module in source_root.glob("*.py"):
        text = module.read_text(encoding="utf-8")
        written_stages.update(_re.findall(r'checkpoint\.(?:start|complete|fail)\(\s*"([a-z_]+)"', text))
        written_codes.update(_re.findall(r'ValidationIssue\(\s*"[a-z_]+",\s*"([a-z_]+)"', text, _re.S))
    written_stages.update(f"{name}_disk_preflight" for name in ("prepare", "audio", "handoff"))
    assert written_stages and written_stages <= diagnostics.KNOWN_STAGES
    assert written_codes and written_codes <= diagnostics.KNOWN_ISSUE_CODES
    for name in ("transcribe_chunk_0007", "transcribe_custom_name_chunk_0007", "glossary_revert_0123456789ab"):
        assert diagnostics._stage_name(name) is not None
    assert diagnostics._stage_name("transcribe_chunk_7") is None
    assert diagnostics._error_type("MediaToolError: x") == "MediaToolError"
    assert diagnostics._error_type("AcmeClient: x") == "other"
