from __future__ import annotations

import json
import os
import socket
import urllib.request
from pathlib import Path

from _transcription_fakes import FakeWhisperFactory, register_default_roughcut, write_silent_wav
from vea import cli, transcriber
from vea.config import load_config
from vea.glossary import apply_glossary_corrections, load_glossary, revert_glossary_corrections
from vea.runtime_settings import resolve_transcription_settings
from vea.subtitles import SubtitleSegment


def test_json_glossary_corrections_keep_prompt_terms_and_rule_provenance(tmp_path: Path) -> None:
    glossary_path = tmp_path / "glossary.json"
    glossary_path.write_text(
        json.dumps(
            {
                "terms": ["서리한"],
                "corrections": [
                    {"before": "서리한", "after": "서리한검", "term": "아이템 이름", "rule": "게임 아이템 표기"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    glossary = load_glossary(glossary_path)
    segments = [SubtitleSegment(start=1.25, end=2.5, text="서리한을 획득했다")]

    corrections = apply_glossary_corrections(segments, glossary["corrections"], source_identity="synthetic-sha")

    assert glossary["prompt"] == "서리한, 서리한검"
    assert segments[0].text == "서리한검을 획득했다"
    assert len(corrections) == 1
    assert corrections[0]["id"].startswith("gls-")
    assert corrections[0]["start"] == 1.25
    assert corrections[0]["end"] == 2.5
    assert corrections[0]["before"] == "서리한을 획득했다"
    assert corrections[0]["after"] == "서리한검을 획득했다"
    assert corrections[0]["term"] == "아이템 이름"
    assert corrections[0]["rule"] == "게임 아이템 표기"


def test_individual_revert_changes_only_selected_correction() -> None:
    segments = [SubtitleSegment(start=0.5, end=1.5, text="서리한검 대화")]
    corrections = [
        {
            "id": "gls-one",
            "sequence": 0,
            "segment_index": 0,
            "before": "서리한 대사",
            "after": "서리한검 대사",
            "before_term": "서리한",
            "after_term": "서리한검",
            "before_occurrence": 0,
            "after_occurrence": 0,
            "status": "applied",
        },
        {
            "id": "gls-two",
            "sequence": 1,
            "segment_index": 0,
            "before": "서리한검 대사",
            "after": "서리한검 대화",
            "before_term": "대사",
            "after_term": "대화",
            "before_occurrence": 0,
            "after_occurrence": 0,
            "status": "applied",
        },
    ]

    result, updated = revert_glossary_corrections(segments, corrections, ["gls-one"])

    assert result[0].text == "서리한 대화"
    assert segments[0].text == "서리한검 대화"
    assert [item["status"] for item in updated] == ["reverted", "applied"]


def test_overlapping_correction_can_be_reverted_sequentially() -> None:
    segments = [SubtitleSegment(start=0.0, end=1.0, text="XKQ")]
    corrections = apply_glossary_corrections(
        segments,
        [
            {"before": "K", "after": "abc", "term": "첫째", "rule": "첫째 규칙"},
            {"before": "Xab", "after": "Z", "term": "둘째", "rule": "둘째 규칙"},
        ],
        source_identity="overlapping-sequential",
    )
    assert segments[0].text == "ZcQ"

    after_second, journal = revert_glossary_corrections(segments, corrections, [corrections[1]["id"]])
    assert after_second[0].text == "XabcQ"
    assert [item["status"] for item in journal] == ["applied", "reverted"]

    after_first, journal = revert_glossary_corrections(after_second, journal, [corrections[0]["id"]])
    assert after_first[0].text == "XKQ"
    assert [item["status"] for item in journal] == ["reverted", "reverted"]


def test_overlapping_corrections_can_be_reverted_together() -> None:
    segments = [SubtitleSegment(start=0.0, end=1.0, text="XKQ")]
    corrections = apply_glossary_corrections(
        segments,
        [
            {"before": "K", "after": "abc", "term": "첫째", "rule": "첫째 규칙"},
            {"before": "Xab", "after": "Z", "term": "둘째", "rule": "둘째 규칙"},
        ],
        source_identity="overlapping-simultaneous",
    )

    result, updated = revert_glossary_corrections(
        segments,
        corrections,
        [corrections[0]["id"], corrections[1]["id"]],
    )

    assert result[0].text == "XKQ"
    assert segments[0].text == "ZcQ"
    assert [item["status"] for item in updated] == ["reverted", "reverted"]


def test_revert_tracks_original_locations_when_terms_repeat_after_exclusion() -> None:
    segments = [SubtitleSegment(start=0.0, end=1.0, text="A B")]
    corrections = apply_glossary_corrections(
        segments,
        [
            {"before": "A", "after": "X", "term": "첫째", "rule": "첫째 규칙"},
            {"before": "B", "after": "A", "term": "둘째", "rule": "둘째 규칙"},
            {"before": "A", "after": "C", "term": "셋째", "rule": "셋째 규칙"},
        ],
        source_identity="repeated-term-after-exclusion",
    )
    assert segments[0].text == "X C"

    result, updated = revert_glossary_corrections(segments, corrections, [corrections[0]["id"]])

    assert result[0].text == "A C"
    assert segments[0].text == "X C"
    assert [item["status"] for item in updated] == ["reverted", "applied", "applied"]


def test_individual_revert_targets_the_correct_duplicate_term() -> None:
    segments = [SubtitleSegment(start=0.0, end=1.0, text="단어, 단어")]
    corrections = apply_glossary_corrections(
        segments,
        [{"before": "단어", "after": "용어", "term": "검수", "rule": "표기"}],
        source_identity="duplicate-terms",
    )

    result, _ = revert_glossary_corrections(segments, corrections, [corrections[0]["id"]])

    assert segments[0].text == "용어, 용어"
    assert result[0].text == "용어, 단어"


def test_offline_cpu_fallback_transcribes_with_network_blocked(tmp_path, monkeypatch, capsys) -> None:
    project = tmp_path / "offline-project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", 2.0)
    register_default_roughcut(project)
    factory = FakeWhisperFactory(
        fail_load=[("small", "cuda", None), ("tiny", "cuda", None)],
        with_words=False,
    ).install(monkeypatch)
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")

    def deny_network(*_args, **_kwargs):
        raise AssertionError("오프라인 전사 중 네트워크 호출이 발생했습니다")

    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(urllib.request, "urlopen", deny_network)
    actual_probe = transcriber.probe_media
    probe_calls = []

    def offline_probe(path, *args, **kwargs):
        probe_calls.append(kwargs.get("protocol_whitelist"))
        return actual_probe(path, *args, **kwargs)

    monkeypatch.setattr(transcriber, "probe_media", offline_probe)

    result = transcriber.transcribe_project(
        project,
        model_name="small",
        fallback_models=["tiny"],
        device="cuda",
        compute_type="int8_float16",
        cpu_fallback=True,
        allow_non_windows=True,
    )

    assert result["metadata"]["device"] == "cpu"
    assert Path(result["artifacts"]["srt"]).is_file()
    load_calls = [call for call in factory.calls if call[0] == "load"]
    assert load_calls[-1][0:4] == ("load", "small", "cpu", "int8")
    assert factory.load_options and all(item.get("local_files_only") is True for item in factory.load_options)
    assert probe_calls == ["file,pipe"]
    assert all(
        item == {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }
        for item in factory.load_environment
    )
    assert "로컬 CPU 전사로 전환합니다" in capsys.readouterr().out
    assert os.environ["HF_HUB_OFFLINE"] == "0"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "0"


def test_default_configuration_enables_cpu_fallback(tmp_path: Path) -> None:
    config = load_config(system="Linux", local_config_path=tmp_path / "missing-local.toml")
    resolved = resolve_transcription_settings(config, select_device=lambda _requested: ("cuda", None))

    assert resolved.cpu_fallback is True


def test_transcribe_reports_glossary_and_cli_reverts_one_id_to_new_artifacts(tmp_path, monkeypatch) -> None:
    project = tmp_path / "glossary-project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", 2.0)
    register_default_roughcut(project)
    glossary_path = tmp_path / "terms.json"
    glossary_path.write_text(
        json.dumps(
            {
                "corrections": [
                    {"before": "합성", "after": "합성어", "term": "용어 1", "rule": "표기 1"},
                    {"before": "문장", "after": "대사", "term": "용어 2", "rule": "표기 2"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    FakeWhisperFactory(with_words=False).install(monkeypatch)

    result = transcriber.transcribe_project(
        project,
        model_name="small",
        fallback_models=["tiny"],
        device="cpu",
        compute_type="int8",
        glossary_file=glossary_path,
        allow_non_windows=True,
    )

    source_json = Path(result["artifacts"]["json"])
    source_srt = Path(result["artifacts"]["srt"])
    source_txt = Path(result["artifacts"]["text"])
    original_bytes = {path: path.read_bytes() for path in (source_json, source_srt, source_txt)}
    transcript = json.loads(source_json.read_text(encoding="utf-8"))
    corrections = transcript["glossary_corrections"]
    correction_id = corrections[0]["id"]
    report_json = project / "10_REPORTS" / "transcript_glossary_review.json"
    report_markdown = project / "10_REPORTS" / "transcript_glossary_review.md"
    assert report_json.is_file()
    assert report_markdown.is_file()
    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["corrections"][0]["id"] == correction_id
    assert "원문 (before)" in report_markdown.read_text(encoding="utf-8")

    assert cli.main(["glossary-revert", str(source_json), "--id", correction_id]) == 0

    reverted = json.loads((project / "07_TRANSCRIPTS" / "transcript_reverted.json").read_text(encoding="utf-8"))
    assert reverted["glossary_reverted_ids"] == [correction_id]
    original_text = transcript["segments"][corrections[0]["segment_index"]]["text"]
    reverted_text = reverted["segments"][corrections[0]["segment_index"]]["text"]
    assert original_text != reverted_text
    assert "대사" in reverted_text
    assert "합성어" not in reverted_text
    assert all(path.read_bytes() == contents for path, contents in original_bytes.items())
    assert (project / "07_TRANSCRIPTS" / "transcript_reverted.srt").is_file()
    assert (project / "07_TRANSCRIPTS" / "transcript_reverted.txt").is_file()
    checkpoint = json.loads((project / "checkpoint.json").read_text(encoding="utf-8"))
    revert_stages = [
        value for key, value in checkpoint["stages"].items() if key.startswith("glossary_revert_")
    ]
    assert len(revert_stages) == 1
    assert revert_stages[0]["status"] == "completed"
    assert len(revert_stages[0]["output_fingerprints"]) == 6
