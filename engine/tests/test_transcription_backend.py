"""PCC-02: transcription backend boundary, checkpoint compatibility and CLI.

All tests use a fake faster-whisper module; no model is downloaded or run.
The golden files under ``fixtures/transcription_golden`` were produced by the
code before the backend split (origin/main 25fb9e5) with the same fakes.
"""

from __future__ import annotations

import json
import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from _transcription_fakes import (
    SCENARIOS,
    FakeWhisperFactory,
    normalized_transcript_outputs,
    register_default_roughcut,
    run_scenario,
    write_silent_wav,
)
from vea import cli, transcriber
from vea.checkpoint import canonical_hash
from vea.transcription_backends import (
    IMPLEMENTED_TRANSCRIPTION_BACKENDS,
    BackendUnavailableError,
    FasterWhisperBackend,
    all_backend_availability,
    check_backend_name,
    check_backend_version,
    open_backend,
)
from vea.transcriber import ChunkReuse, chunk_signature, decide_chunk_reuse

GOLDEN = Path(__file__).parent / "fixtures" / "transcription_golden"


def _calls(factory: FakeWhisperFactory) -> list[list]:
    return [
        list(call[:4]) + ([call[4], [list(item) for item in call[5]]] if len(call) > 4 else [])
        for call in factory.calls
    ]


# --------------------------------------------------------------------------
# Output is unchanged byte for byte
# --------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_outputs_match_pre_split_golden_byte_for_byte(tmp_path, monkeypatch, scenario) -> None:
    _, factory, project = run_scenario(tmp_path, monkeypatch, scenario, transcriber.transcribe_project)
    golden = json.loads((GOLDEN / f"{scenario}.json").read_text(encoding="utf-8"))
    actual = normalized_transcript_outputs(project)
    # SRT, text and review files: exact bytes.
    output_dir = project / "07_TRANSCRIPTS"
    assert (output_dir / "transcript.srt").read_bytes() == golden["srt"].encode("utf-8")
    assert (output_dir / "transcript.txt").read_bytes() == golden["text"].encode("utf-8")
    assert (output_dir / "transcript_review.md").read_bytes() == golden["review"].encode("utf-8")
    # JSON outputs: equal after removing run-specific values and PCC-02 keys.
    assert actual["json"] == golden["json"]
    assert actual["chunks"] == golden["chunks"]
    assert actual["progress_events"] == golden["progress_events"]
    # Same model loads, inference calls and arguments, in the same order.
    assert _calls(factory) == golden["calls"]


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("win32", "Windows runtime"),
        ("darwin", "macOS CPU runtime; MLX execution is not implemented"),
        ("linux", "non-production runtime; manual validation required"),
    ],
)
def test_hardware_check_by_platform(tmp_path, monkeypatch, platform, expected) -> None:
    monkeypatch.setattr(
        transcriber, "sys", SimpleNamespace(platform=platform, stdout=sys.stdout, stderr=sys.stderr)
    )
    result, _, _ = run_scenario(tmp_path, monkeypatch, "single_chunk", transcriber.transcribe_project)
    assert result["metadata"]["hardware_check"] == expected


def test_metadata_records_backend_that_ran(tmp_path, monkeypatch) -> None:
    result, _, project = run_scenario(tmp_path, monkeypatch, "cpu_two_chunks_words", transcriber.transcribe_project)
    metadata = result["metadata"]
    assert metadata["backend"] == "faster-whisper"
    assert metadata["backend_version"] == "1.1.1"
    assert metadata["chunk_backends"] == [
        {"chunk_index": 0, "backend": "faster-whisper", "backend_version": "1.1.1", "source": "computed"},
        {"chunk_index": 1, "backend": "faster-whisper", "backend_version": "1.1.1", "source": "computed"},
    ]
    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    stage = checkpoint["stages"]["transcribe_chunk_0000"]["metadata"]
    assert (stage["backend"], stage["backend_version"]) == ("faster-whisper", "1.1.1")
    chunk = json.loads((project / "07_TRANSCRIPTS" / ".chunks" / "chunk_0000.json").read_text(encoding="utf-8"))
    assert (chunk["backend"], chunk["backend_version"]) == ("faster-whisper", "1.1.1")


@pytest.mark.parametrize(
    ("module_version", "expected"),
    [
        ("1.1.1", "1.1.1"),
        ("1.2.0rc1", "1.2.0rc1"),
        ("1.2.1+cu121", "1.2.1+cu121"),
        (None, "unknown"),  # attribute missing, distribution not installed
        ("", "unknown"),
        ("v1", "unknown"),  # bad format is never written into a signature
        ("1 2", "unknown"),
    ],
)
def test_backend_version_is_normalized_before_signing(monkeypatch, module_version, expected) -> None:
    FakeWhisperFactory(version=module_version).install(monkeypatch)
    monkeypatch.setattr(
        "vea.transcription_backends.importlib.metadata.version",
        lambda _name: (_ for _ in ()).throw(__import__("importlib.metadata").metadata.PackageNotFoundError()),
    )
    assert FasterWhisperBackend().version == expected


# --------------------------------------------------------------------------
# Backend names: invalid input
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("faster-whisper", None),
        ("mlx-whisper", "unsupported_backend"),
        ("whisper.cpp", "unsupported_backend"),
        ("Faster-Whisper", "unsupported_backend"),
        ("faster_whisper", "unsupported_backend"),
        (" faster-whisper", "unsupported_backend"),
        ("", "empty_value"),
        ("   ", "empty_value"),
        (None, "invalid_type"),
        (1, "invalid_type"),
        (True, "invalid_type"),
        (float("nan"), "invalid_type"),
        (["faster-whisper"], "invalid_type"),
        ({"name": "faster-whisper"}, "invalid_type"),
    ],
)
def test_backend_name_table(value, code) -> None:
    problem = check_backend_name(value)
    assert (problem.code if problem else None) == code


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("mlx-whisper", ValueError),
        ("", ValueError),
        (None, TypeError),
        (5, TypeError),
    ],
)
def test_transcribe_project_refuses_bad_backend_before_any_work(tmp_path, monkeypatch, value, error) -> None:
    factory = FakeWhisperFactory().install(monkeypatch)
    project = tmp_path / "project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", 2.0)
    with pytest.raises(error):
        transcriber.transcribe_project(project, device="cpu", compute_type="int8", allow_non_windows=True, backend=value)
    assert factory.calls == []
    assert not (project / "10_REPORTS").exists()
    assert not (project / "checkpoint.json").exists()


def test_missing_backend_fails_and_is_not_replaced(tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import raises ImportError
    project = tmp_path / "project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", 2.0)
    register_default_roughcut(project)
    with pytest.raises(BackendUnavailableError, match="faster-whisper가 설치되지 않았습니다"):
        transcriber.transcribe_project(project, device="cpu", compute_type="int8", allow_non_windows=True)
    # Still a RuntimeError, as before PCC-02, so the CLI exit code stays 1.
    assert issubclass(BackendUnavailableError, RuntimeError)
    assert not (project / "10_REPORTS").exists()


def test_open_backend_requires_module_with_whisper_model(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(__version__="1.0.0"))
    with pytest.raises(BackendUnavailableError):
        open_backend("faster-whisper")


# --------------------------------------------------------------------------
# Checkpoint signature compatibility
# --------------------------------------------------------------------------

PAYLOAD = {"model": "small", "chunk_index": 0, "start": 0, "duration": 60.0}
REQUESTED = {"model": "small"}
LEGACY_SIGNATURE = canonical_hash(PAYLOAD)


def _chunk_result(stage) -> dict:
    """A well-formed chunk result matching the stage's backend record."""
    data = {"requested": REQUESTED, "segments": [VALID_SEGMENT]}
    metadata = stage.get("metadata") if isinstance(stage, dict) else None
    if isinstance(metadata, dict):
        for key in ("backend", "backend_version"):
            if key in metadata:
                data[key] = metadata[key]
        if "backend" in metadata and "backend_version" in metadata and "signature" in stage:
            data["chunk_signature"] = stage["signature"]
    return data


def _stage(signature, metadata=None, status="completed"):
    stage = {"status": status, "signature": signature}
    if metadata is not None:
        stage["metadata"] = metadata
    return stage


def _signed(backend="faster-whisper", version="1.1.1", **metadata):
    return _stage(
        chunk_signature(PAYLOAD, backend, version),
        {"backend": backend, "backend_version": version, **metadata},
    )


@pytest.mark.parametrize(
    ("field", "value", "expected_problem"),
    [
        ("beam_size", 10**400, None),
        ("beam_size", 0, "requested_beam_size_invalid"),
        ("beam_size", True, "requested_beam_size_invalid"),
        ("beam_size", 5.0, "requested_beam_size_invalid"),
        ("beam_size", "5", "requested_beam_size_invalid"),
        ("chunk_seconds", 10**400, None),
        ("chunk_seconds", 59, "requested_chunk_seconds_invalid"),
        ("chunk_seconds", True, "requested_chunk_seconds_invalid"),
        ("chunk_seconds", 600.0, "requested_chunk_seconds_invalid"),
        ("chunk_seconds", "600", "requested_chunk_seconds_invalid"),
        ("audio_stream_index", 10**400, None),
        ("audio_stream_index", -1, "requested_audio_stream_index_invalid"),
        ("audio_stream_index", True, "requested_audio_stream_index_invalid"),
        ("audio_stream_index", 1.0, "requested_audio_stream_index_invalid"),
        ("source.size_bytes", 10**400, None),
        ("source.size_bytes", -1, "requested_source_size_bytes_invalid"),
        ("source.size_bytes", True, "requested_source_size_bytes_invalid"),
        ("source.size_bytes", 1.0, "requested_source_size_bytes_invalid"),
        ("source.mtime_ns", 10**400, None),
        ("source.mtime_ns", -1, "requested_source_mtime_ns_invalid"),
        ("source.mtime_ns", False, "requested_source_mtime_ns_invalid"),
        ("source.mtime_ns", 1.0, "requested_source_mtime_ns_invalid"),
    ],
)
def test_cached_request_integer_fields_follow_integer_rules(field, value, expected_problem) -> None:
    requested = {
        "beam_size": 5,
        "chunk_seconds": 600,
        "audio_stream_index": None,
        "source": {"size_bytes": 64_000, "mtime_ns": 1_796_906_487_087_305_360},
    }
    if field.startswith("source."):
        requested["source"][field.split(".", 1)[1]] = value
    else:
        requested[field] = value
    assert transcriber._cached_requested_numbers_problem(requested) == expected_problem


@pytest.mark.parametrize(
    ("metadata_field", "value", "expected_chunk_index", "expected_problem"),
    [
        ("chunk_index", 1, 1, None),
        ("chunk_index", 10**400, 10**400, None),
        ("chunk_index", 10**400, 1, "chunk_index_invalid"),
        ("chunk_index", True, 1, "chunk_index_invalid"),
        ("chunk_index", 1.0, 1, "chunk_index_invalid"),
        ("segment_count", 10**400, 1, None),
        ("segment_count", -1, 1, "segment_count_invalid"),
        ("segment_count", True, 1, "segment_count_invalid"),
        ("segment_count", 1.0, 1, "segment_count_invalid"),
    ],
)
def test_checkpoint_integer_metadata_rules(metadata_field, value, expected_chunk_index, expected_problem) -> None:
    stage = {"metadata": {metadata_field: value}}
    assert transcriber._stage_numeric_metadata_problem(stage, expected_chunk_index) == expected_problem


@pytest.mark.parametrize(
    ("label", "stage", "outputs", "current_backend", "current_version", "expected"),
    [
        # Boundary: new signature, same version.
        ("new_same_version", _signed(), True, "faster-whisper", "1.1.1",
         ChunkReuse(True, "checkpoint", "faster-whisper", "1.1.1")),
        ("new_same_unknown_version", _signed(version="unknown"), True, "faster-whisper", "unknown",
         ChunkReuse(True, "checkpoint", "faster-whisper", "unknown")),
        # Boundary: new signature, other version -> reuse, stored version kept.
        ("new_upgraded_version", _signed(version="1.0.3"), True, "faster-whisper", "1.1.1",
         ChunkReuse(True, "checkpoint_backend_version_changed", "faster-whisper", "1.0.3")),
        ("new_downgraded_version", _signed(version="1.2.0"), True, "faster-whisper", "1.1.1",
         ChunkReuse(True, "checkpoint_backend_version_changed", "faster-whisper", "1.2.0")),
        ("new_version_was_unknown", _signed(version="unknown"), True, "faster-whisper", "1.1.1",
         ChunkReuse(True, "checkpoint_backend_version_changed", "faster-whisper", "unknown")),
        # Boundary: legacy signature (no backend) is faster-whisper output.
        ("legacy_no_metadata", _stage(LEGACY_SIGNATURE), True, "faster-whisper", "1.1.1",
         ChunkReuse(True, "legacy_checkpoint", "faster-whisper", None)),
        ("legacy_old_metadata", _stage(LEGACY_SIGNATURE, {"chunk_index": 0, "model": "small", "device": "cpu",
                                                          "segment_count": 2}),
         True, "faster-whisper", "unknown", ChunkReuse(True, "legacy_checkpoint", "faster-whisper", None)),
        # Partially complete or unusable records are transcribed again.
        ("running", _stage(LEGACY_SIGNATURE, status="running"), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "not_completed")),
        ("failed", _signed() | {"status": "failed"}, True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "not_completed")),
        ("no_stage", None, True, "faster-whisper", "1.1.1", ChunkReuse(False, "not_completed")),
        ("stage_not_dict", ["completed"], True, "faster-whisper", "1.1.1", ChunkReuse(False, "not_completed")),
        ("output_missing", _signed(), False, "faster-whisper", "1.1.1", ChunkReuse(False, "outputs_missing")),
        ("legacy_output_missing", _stage(LEGACY_SIGNATURE), False, "faster-whisper", "1.1.1",
         ChunkReuse(False, "outputs_missing")),
        # Signature fields: missing.
        ("missing_signature", {"status": "completed", "metadata": {"backend": "faster-whisper",
                                                                   "backend_version": "1.1.1"}},
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "signature_mismatch")),
        ("missing_backend", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.0.0"),
                                   {"backend_version": "1.0.0"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "backend_record_missing")),
        ("missing_version", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.0.0"),
                                   {"backend": "faster-whisper"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "backend_record_missing")),
        ("metadata_not_dict", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.0.0"), "faster-whisper"),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "backend_record_missing")),
        # Signature matches the current backend and version, but the stored
        # record is broken: the record is checked first, never skipped.
        ("current_sig_version_null", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.1.1"),
                                            {"backend": "faster-whisper", "backend_version": None}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "recorded_backend_version_invalid_type")),
        ("current_sig_record_missing", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.1.1")),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "backend_record_missing")),
        ("current_sig_backend_renamed", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.1.1"),
                                               {"backend": "mlx-whisper", "backend_version": "1.1.1"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "recorded_backend_unsupported_backend")),
        ("current_sig_version_edited", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.1.1"),
                                              {"backend": "faster-whisper", "backend_version": "1.0.0"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "signature_mismatch")),
        # Signature fields: type errors.
        ("backend_not_str", _signed(backend=7), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_invalid_type")),
        ("backend_null", _signed(backend=None), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_invalid_type")),
        ("backend_empty", _signed(backend=""), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_empty_value")),
        ("version_not_str", _signed(version=1.1), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_type")),
        ("version_null", _signed(version=None), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_type")),
        ("version_huge_int", _signed(version=10**400), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_type")),
        ("signature_not_str", _stage(12345, {"backend": "faster-whisper", "backend_version": "1.0.0"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "signature_mismatch")),
        # Signature fields: unknown backend.
        ("unknown_backend", _signed(backend="mlx-whisper"), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_unsupported_backend")),
        # Signature fields: bad version format.
        ("version_bad_format", _signed(version="latest"), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_version")),
        ("version_empty", _signed(version=""), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_version")),
        ("version_too_long", _signed(version="1" * 65), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "recorded_backend_version_invalid_version")),
        # Record edited after signing: the signature no longer proves it.
        ("tampered_version", _stage(chunk_signature(PAYLOAD, "faster-whisper", "1.0.0"),
                                    {"backend": "faster-whisper", "backend_version": "1.0.1"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "signature_mismatch")),
        # Request changed (model, language, ... are in the payload).
        ("other_request", _stage(canonical_hash({**PAYLOAD, "model": "medium"})), True, "faster-whisper", "1.1.1",
         ChunkReuse(False, "backend_record_missing")),
        ("other_request_signed", _stage(chunk_signature({**PAYLOAD, "model": "medium"}, "faster-whisper", "1.1.1"),
                                        {"backend": "faster-whisper", "backend_version": "1.1.1"}),
         True, "faster-whisper", "1.1.1", ChunkReuse(False, "signature_mismatch")),
    ],
)
def test_chunk_reuse_table(tmp_path, label, stage, outputs, current_backend, current_version, expected) -> None:
    chunk_json = tmp_path / "chunk_0000.json"
    if outputs:
        chunk_json.write_text(json.dumps(_chunk_result(stage)), encoding="utf-8")
    assert decide_chunk_reuse(stage, chunk_json, PAYLOAD, current_backend, current_version, REQUESTED) == expected


def test_legacy_and_other_backend_checkpoints_are_not_taken_for_another_backend(tmp_path) -> None:
    # Only reachable once a second backend exists; the rule is fixed now.
    chunk_json = tmp_path / "chunk_0000.json"
    chunk_json.write_text(json.dumps(_chunk_result(_signed())), encoding="utf-8")
    assert decide_chunk_reuse(_stage(LEGACY_SIGNATURE), chunk_json, PAYLOAD, "mlx-whisper", "0.4.0") == ChunkReuse(
        False, "legacy_checkpoint_other_backend"
    )
    assert decide_chunk_reuse(_signed(), chunk_json, PAYLOAD, "mlx-whisper", "0.4.0") == ChunkReuse(
        False, "backend_changed"
    )


VALID_SEGMENT = {
    "start": 0.5, "end": 2.25, "text": " 합성", "avg_logprob": -0.125, "no_speech_prob": 0.0625,
    "words": [{"start": 0.5, "end": 1.0, "word": " 합성", "probability": 0.9}],
}


def _with_segment(**changes):
    segment = {**VALID_SEGMENT, **changes}
    return {key: value for key, value in segment.items() if value is not _DROP}


_DROP = object()


# Stored chunk result shape. Signature and stage record are valid in every
# row; only the result file differs.
@pytest.mark.parametrize(
    ("label", "content", "expected"),
    [
        ("valid", {"segments": [VALID_SEGMENT]}, "checkpoint"),
        ("valid_no_words", {"segments": [_with_segment(words=None)]}, "checkpoint"),
        ("valid_empty", {"segments": []}, "checkpoint"),
        ("truncated", '{"requested": {"model": "small"}, "segments": [{"start": 0.5, "end"', "chunk_result_unreadable"),
        ("empty_file", "", "chunk_result_unreadable"),
        ("not_utf8", b"\xff\xfe\x00", "chunk_result_unreadable"),
        ("array", [], "chunk_result_not_object"),
        ("segments_missing", {"segments": _DROP}, "chunk_result_segments_invalid"),
        ("segments_not_list", {"segments": {"0": VALID_SEGMENT}}, "chunk_result_segments_invalid"),
        ("segment_not_object", {"segments": ["text"]}, "chunk_result_segment_not_object"),
        ("start_missing", {"segments": [_with_segment(start=_DROP)]}, "chunk_result_segment_time_invalid"),
        ("start_numeric_str", {"segments": [_with_segment(start="0.5")]}, "checkpoint"),
        ("start_str", {"segments": [_with_segment(start="not-a-number")]}, "chunk_result_segment_time_invalid"),
        ("start_bool", {"segments": [_with_segment(start=True)]}, "chunk_result_segment_time_invalid"),
        ("start_huge_int", {"segments": [_with_segment(start=10**400)]}, "chunk_result_segment_time_invalid"),
        ("start_large_finite", {"segments": [_with_segment(start=1e308)]}, "chunk_result_segment_time_invalid"),
        ("start_negative", {"segments": [_with_segment(start=-1)]}, "chunk_result_segment_time_invalid"),
        ("start_after_end", {"segments": [_with_segment(start=3.0, end=2.25)]},
         "chunk_result_segment_time_order_invalid"),
        ("start_out_of_range", {"segments": [_with_segment(start=60.3, end=60.4)]},
         "chunk_result_segment_time_invalid"),
        ("end_null", {"segments": [_with_segment(end=None)]}, "chunk_result_segment_time_invalid"),
        ("end_nan", {"segments": [_with_segment(end=float("nan"))]}, "chunk_result_segment_time_invalid"),
        ("end_inf", {"segments": [_with_segment(end=float("inf"))]}, "chunk_result_segment_time_invalid"),
        ("text_missing", {"segments": [_with_segment(text=_DROP)]}, "chunk_result_segment_text_invalid"),
        ("text_int", {"segments": [_with_segment(text=3)]}, "chunk_result_segment_text_invalid"),
        ("logprob_str", {"segments": [_with_segment(avg_logprob="low")]}, "chunk_result_segment_avg_logprob_invalid"),
        ("words_not_list", {"segments": [_with_segment(words="a b")]}, "chunk_result_segment_words_invalid"),
        ("word_start_str", {"segments": [_with_segment(words=[{"start": "not-a-number", "end": 1.0}])]},
         "chunk_result_segment_words_invalid"),
        ("word_start_huge_int", {"segments": [_with_segment(words=[{"start": 10**400, "end": 1.0}])]},
         "chunk_result_segment_words_invalid"),
        ("word_end_out_of_range", {"segments": [_with_segment(words=[{"start": 0.5, "end": 60.3}])]},
         "chunk_result_segment_words_invalid"),
        ("word_start_after_end", {"segments": [_with_segment(words=[{"start": 1.1, "end": 1.0}])]},
         "chunk_result_segment_words_invalid"),
        ("word_probability_out_of_range", {"segments": [_with_segment(words=[{
            "start": 0.5, "end": 1.0, "word": " 합성", "probability": 1.01
        }])]}, "chunk_result_segment_word_probability_invalid"),
        ("language_probability_out_of_range", {"language_probability": 1.01},
         "chunk_result_language_probability_invalid"),
        ("no_speech_probability_out_of_range", {"segments": [_with_segment(no_speech_prob=-1)]},
         "chunk_result_segment_no_speech_prob_invalid"),
        ("requested_missing", {"requested": _DROP}, "chunk_result_requested_invalid"),
        ("requested_other", {"requested": {"model": "medium"}}, "chunk_result_request_mismatch"),
        ("backend_renamed", {"backend": "mlx-whisper"}, "chunk_result_backend_mismatch"),
        ("backend_missing", {"backend": _DROP}, "chunk_result_backend_mismatch"),
        ("version_null", {"backend_version": None}, "chunk_result_backend_mismatch"),
        ("version_other", {"backend_version": "1.0.0"}, "chunk_result_backend_mismatch"),
    ],
)
def test_chunk_result_table(tmp_path, label, content, expected) -> None:
    chunk_json = tmp_path / "chunk_0000.json"
    if isinstance(content, dict):
        data = {**_chunk_result(_signed()), **content}
        data = {key: value for key, value in data.items() if value is not _DROP}
        chunk_json.write_text(json.dumps(data), encoding="utf-8")
    elif isinstance(content, bytes):
        chunk_json.write_bytes(content)
    elif isinstance(content, str):
        chunk_json.write_text(content, encoding="utf-8")
    else:
        chunk_json.write_text(json.dumps(content), encoding="utf-8")
    result = decide_chunk_reuse(_signed(), chunk_json, PAYLOAD, "faster-whisper", "1.1.1", REQUESTED)
    assert result.source == expected
    assert result.reuse is (expected == "checkpoint")


@pytest.mark.parametrize(
    ("chunk_backend", "expected"),
    [
        (_DROP, "legacy_checkpoint"),
        ("faster-whisper", "legacy_checkpoint"),
        ("mlx-whisper", "chunk_result_backend_mismatch"),
    ],
)
def test_legacy_chunk_result_must_not_name_another_backend(tmp_path, chunk_backend, expected) -> None:
    chunk_json = tmp_path / "chunk_0000.json"
    data = {"requested": REQUESTED, "segments": [VALID_SEGMENT]}
    if chunk_backend is not _DROP:
        data["backend"] = chunk_backend
    chunk_json.write_text(json.dumps(data), encoding="utf-8")
    assert decide_chunk_reuse(_stage(LEGACY_SIGNATURE), chunk_json, PAYLOAD, "faster-whisper", "1.1.1",
                              REQUESTED).source == expected


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("1.1.1", None),
        ("unknown", None),
        ("1.2.0rc1", None),
        ("1.2.1+cu121", None),
        ("1!2.0", None),
        ("", "invalid_version"),
        ("v1.0", "invalid_version"),
        ("1.0 beta", "invalid_version"),
        ("1/2", "invalid_version"),
        ("1" * 65, "invalid_version"),
        (None, "invalid_type"),
        (1, "invalid_type"),
        (1.1, "invalid_type"),
        (float("inf"), "invalid_type"),
        (["1.1.1"], "invalid_type"),
    ],
)
def test_backend_version_format_table(value, code) -> None:
    problem = check_backend_version(value)
    assert (problem.code if problem else None) == code


def _make_legacy(project: Path) -> None:
    """Rewrite a finished run into exactly what pre-PCC-02 code left behind."""
    checkpoint_path = project / "checkpoint.json"
    data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    for name, stage in data["stages"].items():
        if not name.startswith("transcribe_chunk_"):
            continue
        chunk_json = Path(stage["outputs"][0])
        chunk = json.loads(chunk_json.read_text(encoding="utf-8"))
        chunk.pop("backend")
        chunk.pop("backend_version")
        chunk.pop("chunk_signature", None)
        chunk_json.write_text(json.dumps(chunk, ensure_ascii=False, indent=2), encoding="utf-8")
        stage["metadata"].pop("backend")
        stage["metadata"].pop("backend_version")
        stage.pop("output_fingerprints", None)
        stage.pop("target", None)
        index = stage["metadata"]["chunk_index"]
        # Old signature formula: requested + chunk position, no backend.
        start = index * chunk["requested"]["chunk_seconds"]
        transcript = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))
        remaining = transcript["duration_seconds"] - start
        seconds = chunk["requested"]["chunk_seconds"]
        duration = remaining if seconds >= remaining else float(seconds)
        stage["signature"] = canonical_hash(
            {**chunk["requested"], "chunk_index": index, "start": start, "duration": duration}
        )
    checkpoint_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _rerun(
    project: Path,
    monkeypatch,
    scenario: str,
    version: str | None = "1.1.1",
    chunk_seconds: int | None = None,
):
    factory = FakeWhisperFactory(version=version, **SCENARIOS[scenario]["factory"]).install(monkeypatch)
    kwargs = dict(SCENARIOS[scenario]["kwargs"])
    if chunk_seconds is not None:
        kwargs["chunk_seconds"] = chunk_seconds
    glossary = kwargs.pop("glossary", None)
    if glossary:
        kwargs["glossary_file"] = project.parent / "glossary.txt"
    result = transcriber.transcribe_project(project, allow_non_windows=True, **kwargs)
    return result, factory


def test_legacy_checkpoint_is_reused_without_transcribing_again(tmp_path, monkeypatch) -> None:
    scenario = "cpu_two_chunks_words"
    _, _, project = run_scenario(tmp_path, monkeypatch, scenario, transcriber.transcribe_project)
    before = (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes()
    _make_legacy(project)
    result, factory = _rerun(project, monkeypatch, scenario)
    assert factory.calls == []  # no model load, no inference
    assert result["metadata"]["chunk_cache_hits"] == result["metadata"]["chunk_count"]
    assert {item["source"] for item in result["metadata"]["chunk_backends"]} == {"legacy_checkpoint"}
    assert {item["backend"] for item in result["metadata"]["chunk_backends"]} == {"faster-whisper"}
    assert (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes() == before


@pytest.mark.parametrize("legacy", [False, True], ids=["new_format", "old_format"])
def test_large_chunk_seconds_checkpoint_is_reused_without_float_conversion(tmp_path, monkeypatch, legacy) -> None:
    scenario = "cpu_two_chunks_words"
    chunk_seconds = 10**400
    _, first_factory, project = run_scenario(
        tmp_path, monkeypatch, scenario, transcriber.transcribe_project, chunk_seconds=chunk_seconds
    )
    assert [call[0] for call in first_factory.calls] == ["load", "transcribe"]
    before = (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes()
    if legacy:
        _make_legacy(project)

    result, factory = _rerun(project, monkeypatch, scenario, chunk_seconds=chunk_seconds)

    assert factory.calls == []
    assert result["metadata"]["chunk_cache_hits"] == 1
    assert result["metadata"]["chunk_backends"][0]["source"] == (
        "legacy_checkpoint" if legacy else "checkpoint"
    )
    assert (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes() == before


def test_version_change_reuses_chunks_and_records_stored_version(tmp_path, monkeypatch, capsys) -> None:
    _, _, project = run_scenario(tmp_path, monkeypatch, "cpu_two_chunks_words", transcriber.transcribe_project)
    result, factory = _rerun(project, monkeypatch, "cpu_two_chunks_words", version="1.2.0")
    assert factory.calls == []
    assert result["metadata"]["backend_version"] == "1.2.0"
    assert [(item["backend_version"], item["source"]) for item in result["metadata"]["chunk_backends"]] == [
        ("1.1.1", "checkpoint_backend_version_changed"),
        ("1.1.1", "checkpoint_backend_version_changed"),
    ]
    assert "1.1.1로 만든 결과를 재사용합니다" in capsys.readouterr().out


def test_same_version_rerun_is_plain_cache_hit(tmp_path, monkeypatch) -> None:
    scenario = "cpu_two_chunks_words"
    _, _, project = run_scenario(tmp_path, monkeypatch, scenario, transcriber.transcribe_project)
    result, factory = _rerun(project, monkeypatch, scenario)
    assert factory.calls == []
    assert result["metadata"]["chunk_backends"] == [
        {"chunk_index": 0, "backend": "faster-whisper", "backend_version": "1.1.1", "source": "checkpoint"},
        {"chunk_index": 1, "backend": "faster-whisper", "backend_version": "1.1.1", "source": "checkpoint"},
    ]


def test_chunk_output_hash_mismatch_retranscribes_instead_of_reusing(tmp_path, monkeypatch) -> None:
    _, _, project = run_scenario(tmp_path, monkeypatch, "single_chunk", transcriber.transcribe_project)
    chunk_path = project / "07_TRANSCRIPTS" / ".chunks" / "chunk_0000.json"
    chunk = json.loads(chunk_path.read_text(encoding="utf-8"))
    chunk["segments"][0]["text"] = "tampered result"
    chunk_path.write_text(json.dumps(chunk, ensure_ascii=False), encoding="utf-8")

    result, factory = _rerun(project, monkeypatch, "single_chunk")
    assert [call[0] for call in factory.calls] == ["load", "transcribe"]
    assert result["metadata"]["chunk_backends"][0]["source"] == "computed"
    stage = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"]["transcribe_chunk_0000"]
    assert stage["output_fingerprints"][0]["sha256"]


def test_interrupted_transcription_resumes_completed_chunk_without_duplicate_segments(tmp_path, monkeypatch) -> None:
    scenario = "cpu_two_chunks_words"
    _, _, baseline = run_scenario(tmp_path / "baseline", monkeypatch, scenario, transcriber.transcribe_project)

    project = tmp_path / "recovery" / "project"
    audio = project / "05_AUDIO" / "roughcut_voice.wav"
    write_silent_wav(audio, SCENARIOS[scenario]["audio_seconds"])
    original_audio_sha256 = hashlib.sha256(audio.read_bytes()).hexdigest()
    register_default_roughcut(project)
    kwargs = dict(SCENARIOS[scenario]["kwargs"])
    glossary = kwargs.pop("glossary", None)
    if glossary:
        glossary_path = tmp_path / "recovery" / "glossary.txt"
        glossary_path.write_text("\n".join(glossary) + "\n", encoding="utf-8")
        kwargs["glossary_file"] = glossary_path
    factory = FakeWhisperFactory(**SCENARIOS[scenario]["factory"]).install(monkeypatch)
    module = sys.modules["faster_whisper"]
    real_transcribe = module.WhisperModel.transcribe
    inference_calls = 0

    def interrupt_second_chunk(self, path, **kwargs):
        nonlocal inference_calls
        inference_calls += 1
        if inference_calls == 2:
            raise KeyboardInterrupt
        return real_transcribe(self, path, **kwargs)

    monkeypatch.setattr(module.WhisperModel, "transcribe", interrupt_second_chunk)
    with pytest.raises(KeyboardInterrupt):
        transcriber.transcribe_project(
            project,
            allow_non_windows=True,
            **kwargs,
        )

    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    assert checkpoint["stages"]["transcribe_chunk_0000"]["status"] == "completed"
    assert checkpoint["stages"]["transcribe_chunk_0001"]["status"] == "failed"
    monkeypatch.setattr(module.WhisperModel, "transcribe", real_transcribe)

    result = transcriber.transcribe_project(
        project,
        allow_non_windows=True,
        **kwargs,
    )
    assert result["metadata"]["chunk_cache_hits"] == 1
    assert [item["source"] for item in result["metadata"]["chunk_backends"]] == ["checkpoint", "computed"]
    for filename in ("transcript.srt", "transcript.txt", "transcript_review.md"):
        assert (project / "07_TRANSCRIPTS" / filename).read_bytes() == (baseline / "07_TRANSCRIPTS" / filename).read_bytes()
    transcript = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))
    assert len(transcript["segments"]) == 4
    assert hashlib.sha256(audio.read_bytes()).hexdigest() == original_audio_sha256


def test_partially_completed_legacy_checkpoint_resumes_only_missing_chunk(tmp_path, monkeypatch) -> None:
    _, _, project = run_scenario(tmp_path, monkeypatch, "cpu_two_chunks_words", transcriber.transcribe_project)
    golden_srt = (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes()
    _make_legacy(project)
    checkpoint_path = project / "checkpoint.json"
    data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    data["stages"]["transcribe_chunk_0001"]["status"] = "running"  # interrupted mid-chunk
    checkpoint_path.write_text(json.dumps(data), encoding="utf-8")
    result, factory = _rerun(project, monkeypatch, "cpu_two_chunks_words")
    assert [call[0] for call in factory.calls] == ["load", "transcribe"]
    assert factory.calls[1][4] == "chunk_0001.wav"
    assert [(item["chunk_index"], item["source"]) for item in result["metadata"]["chunk_backends"]] == [
        (0, "legacy_checkpoint"),
        (1, "computed"),
    ]
    assert (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes() == golden_srt
    stage = json.loads(checkpoint_path.read_text(encoding="utf-8"))["stages"]["transcribe_chunk_0001"]
    assert stage["status"] == "completed"
    assert stage["metadata"]["backend"] == "faster-whisper"
    assert stage["signature"] == chunk_signature(
        {**result["metadata"]["requested"], "chunk_index": 1, "start": 60, "duration": 30.0},
        "faster-whisper",
        "1.1.1",
    )


@pytest.mark.parametrize("field", ["backend", "backend_version"])
@pytest.mark.parametrize("bad", ["mlx-whisper", "", None, 3])
def test_corrupt_backend_record_transcribes_chunk_again(tmp_path, monkeypatch, field, bad) -> None:
    _, _, project = run_scenario(tmp_path, monkeypatch, "single_chunk", transcriber.transcribe_project)
    checkpoint_path = project / "checkpoint.json"
    data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    data["stages"]["transcribe_chunk_0000"]["metadata"][field] = bad
    # Make the stored signature disagree with the current one, as after an upgrade.
    data["stages"]["transcribe_chunk_0000"]["signature"] = "stale"
    checkpoint_path.write_text(json.dumps(data), encoding="utf-8")
    result, factory = _rerun(project, monkeypatch, "single_chunk")
    assert [call[0] for call in factory.calls] == ["load", "transcribe"]
    assert result["metadata"]["chunk_backends"][0]["source"] == "computed"


# --------------------------------------------------------------------------
# Availability report and doctor
# --------------------------------------------------------------------------


def test_backend_availability_reports_every_implemented_backend(monkeypatch) -> None:
    FakeWhisperFactory(version="1.1.1").install(monkeypatch)
    report = all_backend_availability()
    assert [item["name"] for item in report] == list(IMPLEMENTED_TRANSCRIPTION_BACKENDS)
    assert report[0] == {"name": "faster-whisper", "installed": True, "version": "1.1.1"}


def test_backend_availability_without_module(monkeypatch) -> None:
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    monkeypatch.setattr("vea.transcription_backends.importlib.util.find_spec", lambda _name: None)
    assert all_backend_availability()[0] == {"name": "faster-whisper", "installed": False, "version": None}


def _quiet_doctor(monkeypatch) -> None:
    monkeypatch.setattr(cli, "require_binary", lambda name: f"/fake/{name}")
    monkeypatch.setattr(
        cli.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="", stderr="none")
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", None)


@pytest.mark.parametrize(
    ("installed", "argv", "exit_code", "needle"),
    [
        # Nothing requested: report only, exit code unchanged (0).
        (True, [], 0, "faster-whisper: 사용 가능"),
        (False, [], 0, "faster-whisper: 사용 불가"),
        # Requested and installed.
        (True, ["--backend", "faster-whisper"], 0, "요청한 전사 backend faster-whisper: 사용 가능"),
        # Requested but missing, unknown or empty: fail, never switch.
        (False, ["--backend", "faster-whisper"], 2, "요청한 전사 backend faster-whisper를 사용할 수 없습니다"),
        (True, ["--backend", "mlx-whisper"], 2, "지원하지 않는 전사 backend"),
        (True, ["--backend", ""], 2, "비어 있습니다"),
    ],
)
def test_doctor_backend_table(monkeypatch, capsys, installed, argv, exit_code, needle) -> None:
    _quiet_doctor(monkeypatch)
    if installed:
        FakeWhisperFactory(version="1.1.1").install(monkeypatch)
    else:
        monkeypatch.setitem(sys.modules, "faster_whisper", None)
        monkeypatch.setattr("vea.transcription_backends.importlib.util.find_spec", lambda _name: None)
    assert cli.main(["doctor", *argv]) == exit_code
    captured = capsys.readouterr()
    assert needle in captured.out + captured.err


@pytest.mark.parametrize(
    ("installed", "argv", "exit_code", "requested", "available"),
    [
        (True, [], 0, None, None),
        (False, [], 0, None, None),
        (True, ["--backend", "faster-whisper"], 0, "faster-whisper", True),
        (False, ["--backend", "faster-whisper"], 2, "faster-whisper", False),
        (True, ["--backend", "mlx-whisper"], 2, "mlx-whisper", False),
    ],
)
def test_doctor_json_backend_table(monkeypatch, capsys, installed, argv, exit_code, requested, available) -> None:
    _quiet_doctor(monkeypatch)
    if installed:
        FakeWhisperFactory(version="1.1.1").install(monkeypatch)
    else:
        monkeypatch.setitem(sys.modules, "faster_whisper", None)
        monkeypatch.setattr("vea.transcription_backends.importlib.util.find_spec", lambda _name: None)
    assert cli.main(["doctor", "--json", *argv]) == exit_code
    report = json.loads(capsys.readouterr().out)
    backends = report["transcription"]["backends"]
    assert [item["name"] for item in backends] == ["faster-whisper"]
    assert backends[0]["installed"] is installed
    request = report["transcription"]["requested_backend"]
    if requested is None:
        assert request is None
    else:
        assert (request["name"], request["origin"], request["available"]) == (requested, "cli", available)
        assert (request["problem"] is None) is available
    # Keys that existed before PCC-02 are still there.
    for key in ("faster_whisper_installed", "ctranslate2_installed", "cuda_available", "recommended_device"):
        assert key in report["transcription"]


def test_doctor_uses_backend_requested_in_config(tmp_path, monkeypatch, capsys) -> None:
    _quiet_doctor(monkeypatch)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    monkeypatch.setattr("vea.transcription_backends.importlib.util.find_spec", lambda _name: None)
    config = tmp_path / "vea.toml"
    config.write_text('[transcription]\nbackend = "faster-whisper"\n', encoding="utf-8")
    assert cli.main(["doctor", "--config", str(config)]) == 2
    assert "요청한 전사 backend faster-whisper를 사용할 수 없습니다" in capsys.readouterr().out


# --------------------------------------------------------------------------
# CLI compatibility: transcribe, resume --transcribe, config status, exit codes
# --------------------------------------------------------------------------

GIB = 1024**3


@pytest.fixture
def mac_host(monkeypatch, tmp_path):
    import vea.config as config_module

    monkeypatch.setattr(config_module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(config_module, "_detect_total_memory_bytes", lambda: 8 * GIB)
    monkeypatch.setenv("VEA_CONFIG_FILE", str(tmp_path / "absent-local.toml"))
    monkeypatch.delenv("VEA_PROFILE", raising=False)
    monkeypatch.setattr(cli, "select_transcription_device", lambda value: ("cpu", None))
    monkeypatch.setattr(transcriber, "sys", SimpleNamespace(platform="darwin"))
    return FakeWhisperFactory(version="1.1.1", with_words=False).install(monkeypatch)


def _project(tmp_path: Path, with_request: bool = False) -> Path:
    project = tmp_path / "project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", 2.0)
    register_default_roughcut(project)
    if with_request:
        (project / "02_INSTRUCTIONS").mkdir(parents=True)
        (project / "02_INSTRUCTIONS" / "request.json").write_text("{}", encoding="utf-8")
    return project


# Every pre-PCC-02 transcribe argument, unchanged.
LEGACY_ARGS = [
    "--model", "small", "--fallback-models", "base,tiny", "--device", "cpu", "--compute-type", "int8",
    "--language", "ko", "--beam-size", "3", "--chunk-seconds", "60", "--word-timestamps", "--cpu-fallback",
]


@pytest.mark.parametrize(
    ("command", "extra", "exit_code", "loads", "backend"),
    [
        # Old arguments, no backend given: faster-whisper as before.
        ("transcribe", [], 0, [("load", "small", "cpu", "int8")], "faster-whisper"),
        ("resume", [], 0, [("load", "small", "cpu", "int8")], "faster-whisper"),
        # Explicit backend.
        ("transcribe", ["--backend", "faster-whisper"], 0, [("load", "small", "cpu", "int8")], "faster-whisper"),
        ("resume", ["--backend", "faster-whisper"], 0, [("load", "small", "cpu", "int8")], "faster-whisper"),
        # Unknown or empty backend: exit 1 before any work, no substitution.
        ("transcribe", ["--backend", "mlx-whisper"], 1, [], None),
        ("resume", ["--backend", "mlx-whisper"], 1, [], None),
        ("transcribe", ["--backend", ""], 1, [], None),
        ("transcribe", ["--backend", "   "], 1, [], None),
    ],
)
def test_cli_transcribe_and_resume_table(mac_host, tmp_path, capsys, command, extra, exit_code, loads, backend) -> None:
    project = _project(tmp_path, with_request=command == "resume")
    argv = [command, str(project)] + (["--transcribe"] if command == "resume" else []) + LEGACY_ARGS + extra
    assert cli.main(argv) == exit_code
    assert [call[:4] for call in mac_host.calls if call[0] == "load"] == loads
    if exit_code:
        assert "transcription.backend" in capsys.readouterr().err
        assert not (project / "10_REPORTS" / "transcription-disk-preflight.json").exists()
        return
    metadata = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))["metadata"]
    assert (metadata["backend"], metadata["backend_version"]) == (backend, "1.1.1")
    assert metadata["requested"]["beam_size"] == 3
    assert metadata["requested"]["word_timestamps"] is True


def test_cli_missing_backend_exits_1_without_switching(mac_host, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    project = _project(tmp_path)
    assert cli.main(["transcribe", str(project), "--backend", "faster-whisper"]) == 1
    assert "faster-whisper가 설치되지 않았습니다" in capsys.readouterr().err


def test_cli_interrupt_keeps_exit_130_and_checkpoint(mac_host, tmp_path, monkeypatch) -> None:
    project = _project(tmp_path)

    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    module = mac_host.module()
    module.WhisperModel.transcribe = interrupt
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    assert cli.main(["transcribe", str(project)]) == 130
    stage = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"]["transcribe_chunk_0000"]
    assert stage["status"] == "failed"


# Backend values from a config layer go through the PCC-01 shared check
# (type first, no coercion), then the backend name check.
@pytest.mark.parametrize(
    ("toml_value", "code"),
    [
        ('"faster-whisper"', None),
        ('"mlx-whisper"', "unsupported_backend"),
        ('""', "empty_value"),
        ('" "', "empty_value"),
        ("inf", "invalid_type"),
        ("-inf", "invalid_type"),
        ("nan", "invalid_type"),
        ("9223372036854775807", "invalid_type"),
        ("1", "invalid_type"),
        ("true", "invalid_type"),
        ('["faster-whisper"]', "invalid_type"),
        ('{ name = "faster-whisper" }', "invalid_type"),
    ],
)
def test_config_backend_value_table(mac_host, tmp_path, capsys, toml_value, code) -> None:
    config = tmp_path / "task.toml"
    config.write_text(f"[transcription]\nbackend = {toml_value}\n", encoding="utf-8")
    status = cli.main(["config", "status", "--resolved", "--json", "--config", str(config)])
    report = json.loads(capsys.readouterr().out)
    errors = [item for item in report["diagnostics"] if item["key"] == "transcription.backend"]
    if code is None:
        assert status == 0 and errors == []
        assert report["transcription"]["backend"] == "faster-whisper"
        assert report["transcription"]["origins"]["backend"] == "explicit:task.toml"
        assert report["backend"]["name"] == "faster-whisper"
    else:
        assert status == 2
        assert [item["code"] for item in errors] == [code]
        assert report["transcription"]["backend"] is None
        # Never reported as some other, working backend.
        assert report["backend"]["name"] is None and report["backend"]["installed"] is False
    # The same value makes transcribe fail before the disk preflight (exit 1).
    project = _project(tmp_path)
    assert cli.main(["transcribe", str(project), "--config", str(config)]) == (0 if code is None else 1)
    assert (project / "10_REPORTS" / "transcription-disk-preflight.json").exists() is (code is None)
    capsys.readouterr()


def test_config_status_json_keys_are_kept(mac_host, capsys) -> None:
    assert cli.main(["config", "status", "--json"]) == 0
    assert set(json.loads(capsys.readouterr().out)) == {"status", "sources", "sections"}
    assert cli.main(["config", "status", "--resolved", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report) >= {
        "status", "sources", "sections", "profile", "host", "host_constraints", "transcription", "backend",
        "warnings", "errors", "diagnostics",
    }
    assert set(report["transcription"]) >= {
        "model", "fallback_models", "requested_device", "device", "requested_compute_type", "compute_type",
        "effective_compute_type", "language", "beam_size", "chunk_seconds", "word_timestamps", "glossary_file",
        "cpu_fallback", "origins",
    }
    assert set(report["backend"]) >= {"name", "installed", "implemented_backends", "note"}
    assert report["transcription"]["backend"] == "faster-whisper"
    assert report["transcription"]["origins"]["backend"] == "builtin_default"


def test_resolved_backend_matches_metadata_backend(mac_host, tmp_path, capsys) -> None:
    """``config status --resolved`` and the transcript agree on the backend."""
    assert cli.main(["config", "status", "--resolved", "--json"]) == 0
    resolved = json.loads(capsys.readouterr().out)
    project = _project(tmp_path)
    assert cli.main(["transcribe", str(project)]) == 0
    capsys.readouterr()
    metadata = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))["metadata"]
    assert metadata["backend"] == resolved["transcription"]["backend"] == resolved["backend"]["name"]
    assert metadata["backend_version"] == resolved["backend"]["version"]


def test_resolved_text_output_shows_backend(mac_host, capsys) -> None:
    assert cli.main(["config", "status", "--resolved"]) == 0
    output = capsys.readouterr().out
    assert "backend = 'faster-whisper' ← builtin_default" in output
    assert "전사 backend: faster-whisper (설치됨, 1.1.1)" in output


# --------------------------------------------------------------------------
# Review regression: signature untouched, only the stored record or result of
# the second chunk is damaged. Chunk 0 is reused; chunk 1 alone runs again.
# --------------------------------------------------------------------------


def _damage_stage(field, value):
    def apply(project: Path) -> None:
        path = project / "checkpoint.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["stages"]["transcribe_chunk_0001"]["metadata"][field] = value
        path.write_text(json.dumps(data), encoding="utf-8")

    return apply


def _damage_chunk(edit):
    def apply(project: Path) -> None:
        path = project / "07_TRANSCRIPTS" / ".chunks" / "chunk_0001.json"
        text = path.read_text(encoding="utf-8")
        if callable(edit):
            data = json.loads(text)
            edit(data)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        else:
            path.write_text(text[: len(text) // 2], encoding="utf-8")  # truncated

    return apply


def _swap_second_chunk_with_first(project: Path) -> None:
    output = project / "07_TRANSCRIPTS" / ".chunks"
    (output / "chunk_0001.json").write_bytes((output / "chunk_0000.json").read_bytes())


DAMAGE = {
    "stage_version_null": _damage_stage("backend_version", None),
    "stage_backend_renamed": _damage_stage("backend", "mlx-whisper"),
    "stage_backend_null": _damage_stage("backend", None),
    "stage_chunk_index_huge_int": _damage_stage("chunk_index", 10**400),
    "stage_chunk_index_bool": _damage_stage("chunk_index", True),
    "stage_chunk_index_negative": _damage_stage("chunk_index", -1),
    "stage_chunk_index_out_of_range": _damage_stage("chunk_index", 2),
    "stage_segment_count_large_finite": _damage_stage("segment_count", 1e308),
    "stage_segment_count_huge_int": _damage_stage("segment_count", 10**400),
    "chunk_truncated": _damage_chunk("truncate"),
    "chunk_result_swapped": _swap_second_chunk_with_first,
    "chunk_identity_missing": _damage_chunk(lambda data: data.pop("chunk_signature", None)),
    "chunk_segments_missing": _damage_chunk(lambda data: data.pop("segments")),
    "chunk_requested_missing": _damage_chunk(lambda data: data.pop("requested")),
    "chunk_start_huge_int": _damage_chunk(lambda data: data["segments"][0].update(start=10**400)),
    "chunk_start_large_finite": _damage_chunk(lambda data: data["segments"][0].update(start=1e308)),
    "chunk_start_negative": _damage_chunk(lambda data: data["segments"][0].update(start=-1)),
    "chunk_time_out_of_range": _damage_chunk(lambda data: data["segments"][0].update(start=30.5, end=30.6)),
    "chunk_start_after_end": _damage_chunk(lambda data: data["segments"][0].update(start=2.5, end=2.25)),
    "chunk_start_str": _damage_chunk(lambda data: data["segments"][0].update(start="not-a-number")),
    "chunk_start_bool": _damage_chunk(lambda data: data["segments"][0].update(start=True)),
    "chunk_start_nan": _damage_chunk(lambda data: data["segments"][0].update(start=float("nan"))),
    "chunk_word_start_huge_int": _damage_chunk(lambda data: data["segments"][0]["words"][0].update(start=10**400)),
    "chunk_word_end_out_of_range": _damage_chunk(lambda data: data["segments"][0]["words"][0].update(end=30.3)),
    "chunk_probability_out_of_range": _damage_chunk(
        lambda data: data["segments"][0].update(no_speech_prob=1.01)
    ),
    "chunk_language_probability_nan": _damage_chunk(lambda data: data.update(language_probability=float("nan"))),
    "chunk_requested_beam_size_bool": _damage_chunk(lambda data: data["requested"].update(beam_size=True)),
    "chunk_requested_chunk_seconds_negative": _damage_chunk(
        lambda data: data["requested"].update(chunk_seconds=-1)
    ),
    "chunk_requested_source_size_huge_int": _damage_chunk(
        lambda data: data["requested"]["source"].update(size_bytes=10**400)
    ),
    "chunk_text_int": _damage_chunk(lambda data: data["segments"][0].update(text=1)),
    "chunk_words_not_list": _damage_chunk(lambda data: data["segments"][0].update(words="a")),
    "chunk_backend_renamed": _damage_chunk(lambda data: data.update(backend="mlx-whisper")),
    "chunk_version_null": _damage_chunk(lambda data: data.update(backend_version=None)),
    "chunk_version_other": _damage_chunk(lambda data: data.update(backend_version="1.0.0")),
}


# Legacy (pre-PCC-02) stages and results carry no backend record, so only
# result damage applies to them; naming another backend still counts.
LEGACY_DAMAGE = sorted(
    name
    for name in DAMAGE
    if name.startswith("chunk_")
    and "version" not in name
    and name not in {"chunk_result_swapped", "chunk_identity_missing"}
)
DAMAGE_CASES = [(name, False) for name in sorted(DAMAGE)] + [(name, True) for name in LEGACY_DAMAGE]


@pytest.mark.parametrize(
    ("damage", "legacy"),
    DAMAGE_CASES,
    ids=[f"{name}-{'legacy' if legacy else 'new'}" for name, legacy in DAMAGE_CASES],
)
def test_damaged_second_chunk_is_transcribed_again_alone(tmp_path, monkeypatch, damage, legacy) -> None:
    _, _, project = run_scenario(tmp_path, monkeypatch, "cpu_two_chunks_words", transcriber.transcribe_project)
    golden_srt = (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes()
    if legacy:
        _make_legacy(project)
    signatures = {
        name: stage["signature"]
        for name, stage in json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"].items()
    }
    DAMAGE[damage](project)
    assert {
        name: stage["signature"]
        for name, stage in json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"].items()
    } == signatures

    result, factory = _rerun(project, monkeypatch, "cpu_two_chunks_words")

    assert [call[0] for call in factory.calls] == ["load", "transcribe"]
    assert factory.calls[1][4] == "chunk_0001.wav"
    assert result["metadata"]["chunk_cache_hits"] == 1
    assert [(item["chunk_index"], item["source"]) for item in result["metadata"]["chunk_backends"]] == [
        (0, "legacy_checkpoint" if legacy else "checkpoint"),
        (1, "computed"),
    ]
    assert (project / "07_TRANSCRIPTS" / "transcript.srt").read_bytes() == golden_srt
    stage = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))["stages"]["transcribe_chunk_0001"]
    assert (stage["metadata"]["backend"], stage["metadata"]["backend_version"]) == ("faster-whisper", "1.1.1")
