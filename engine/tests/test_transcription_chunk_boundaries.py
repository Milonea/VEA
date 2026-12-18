"""VAL-04 D-1 and D-4: chunk-end overrun and duplicate speech at chunk boundaries.

D-1: a completed chunk whose last segment ends past the chunk end (Whisper
timestamp overrun, 298-304 s in a 300 s chunk) was rejected as
``segment_time_invalid`` on resume and transcribed again. D-4: a sentence cut
by a chunk boundary was written twice, once whole by the previous chunk and
once in part by the next one. All tests use a scripted fake faster-whisper; no
model is downloaded or run.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from _transcription_fakes import register_default_roughcut, write_silent_wav
from vea import transcriber
from vea.transcriber import (
    chunk_result_problem,
    chunk_signature,
    decide_chunk_reuse,
    merge_chunk_boundary_segments,
)

CHUNK_SECONDS = 60
AUDIO_SECONDS = 120.0

# Chunk-relative (start, end, text). Chunk 0 finishes the boundary sentence
# and reports an end 4 s past the chunk; chunk 1 repeats the sentence's end.
SCRIPT: dict[int, list[tuple[float, float, str]]] = {
    0: [
        (50.0, 54.0, " 오늘은 새 게임을 시작합니다."),
        (55.0, 64.0, " 첫번째 스테이지는 숙송 마을에서 시작합니다."),
    ],
    1: [
        (0.0, 2.0, " 송 마을에서 시작합니다."),
        (3.0, 5.0, " 상점에서 장비를 삽니다."),
    ],
}


def _words(start: float, end: float, text: str) -> list[SimpleNamespace]:
    tokens = text.split()
    step = (end - start) / len(tokens)
    return [
        SimpleNamespace(start=start + step * i, end=start + step * (i + 1), word=f" {token}", probability=0.9)
        for i, token in enumerate(tokens)
    ]


class ScriptedWhisper:
    def __init__(self, *, interrupt_chunk: int | None = None) -> None:
        self.interrupt_chunk = interrupt_chunk
        self.transcribed: list[int] = []

    def install(self, monkeypatch: Any) -> "ScriptedWhisper":
        fake = self

        class WhisperModel:
            def __init__(self, name: str, device: str, compute_type: str, **_options: Any) -> None:
                pass

            def transcribe(self, path: str, **kwargs: Any):
                index = int(Path(path).stem.rsplit("_", 1)[-1])
                if index == fake.interrupt_chunk:
                    raise KeyboardInterrupt
                fake.transcribed.append(index)
                segments = [
                    SimpleNamespace(
                        start=start,
                        end=end,
                        text=text,
                        avg_logprob=-0.2,
                        no_speech_prob=0.01,
                        words=_words(start, end, text),
                    )
                    for start, end, text in SCRIPT[index]
                ]
                return iter(segments), SimpleNamespace(language=kwargs.get("language"), language_probability=0.9)

        module = types.ModuleType("faster_whisper")
        module.WhisperModel = WhisperModel  # type: ignore[attr-defined]
        module.__version__ = "1.1.1"  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "faster_whisper", module)
        return self


def _project(root: Path) -> Path:
    project = root / "project"
    write_silent_wav(project / "05_AUDIO" / "roughcut_voice.wav", AUDIO_SECONDS)
    register_default_roughcut(project)
    return project


def _run(project: Path) -> dict[str, Any]:
    return transcriber.transcribe_project(
        project,
        model_name="small",
        fallback_models=[],
        device="cpu",
        compute_type="int8",
        chunk_seconds=CHUNK_SECONDS,
        word_timestamps=True,
        allow_non_windows=True,
    )


def _transcript(project: Path) -> list[tuple[float, float, str]]:
    data = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))
    return [(item["start"], item["end"], item["text"]) for item in data["segments"]]


EXPECTED = [
    (50.0, 54.0, "오늘은 새 게임을 시작합니다."),
    (55.0, 62.0, "첫번째 스테이지는 숙송 마을에서 시작합니다."),
    (63.0, 65.0, "상점에서 장비를 삽니다."),
]


def _assert_expected(project: Path) -> None:
    actual = [(start, end, text.strip()) for start, end, text in _transcript(project)]
    assert actual == EXPECTED
    # No cue overlaps the next one, and the boundary sentence appears once.
    for (_, end, _), (start, _, _) in zip(actual, actual[1:]):
        assert end <= start
    srt = (project / "07_TRANSCRIPTS" / "transcript.srt").read_text(encoding="utf-8")
    assert srt.count("마을에서 시작합니다") == 1


# --------------------------------------------------------------------------
# End to end: first run, interrupted run, resume
# --------------------------------------------------------------------------


def test_first_run_clamps_overrun_and_merges_boundary_duplicate(tmp_path, monkeypatch) -> None:
    project = _project(tmp_path)
    fake = ScriptedWhisper().install(monkeypatch)
    result = _run(project)
    assert fake.transcribed == [0, 1]
    assert result["metadata"]["chunk_boundary_merge_count"] == 1
    _assert_expected(project)
    # The chunk file keeps what Whisper reported; only the merged output is clamped.
    stored = json.loads((project / "07_TRANSCRIPTS" / ".chunks" / "chunk_0000.json").read_text(encoding="utf-8"))
    assert stored["segments"][-1]["end"] == 64.0
    transcript = json.loads((project / "07_TRANSCRIPTS" / "transcript.json").read_text(encoding="utf-8"))
    assert all(word["end"] <= 62.0 for word in transcript["segments"][1]["words"])


def test_resume_reuses_completed_chunk_whose_segment_overran_chunk_end(tmp_path, monkeypatch) -> None:
    baseline = _project(tmp_path / "baseline")
    ScriptedWhisper().install(monkeypatch)
    _run(baseline)

    project = _project(tmp_path / "recovery")
    ScriptedWhisper(interrupt_chunk=1).install(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        _run(project)
    chunk_json = project / "07_TRANSCRIPTS" / ".chunks" / "chunk_0000.json"
    stored_bytes = chunk_json.read_bytes()

    fake = ScriptedWhisper().install(monkeypatch)
    result = _run(project)
    # Chunk 0 is reused, not transcribed again (D-1); only chunk 1 runs.
    assert fake.transcribed == [1]
    assert result["metadata"]["chunk_cache_hits"] == 1
    assert [item["source"] for item in result["metadata"]["chunk_backends"]] == ["checkpoint", "computed"]
    assert chunk_json.read_bytes() == stored_bytes
    _assert_expected(project)
    for name in ("transcript.srt", "transcript.txt"):
        assert (project / "07_TRANSCRIPTS" / name).read_bytes() == (baseline / "07_TRANSCRIPTS" / name).read_bytes()


# --------------------------------------------------------------------------
# D-1: the reuse check clamps boundary overrun and still rejects damage
# --------------------------------------------------------------------------

PAYLOAD = {"model": "small", "chunk_index": 0, "start": 300, "duration": 300.0}
REQUESTED = {"model": "small"}


def _result(*segments: dict[str, Any]) -> dict[str, Any]:
    return {"requested": REQUESTED, "segments": list(segments)}


def _segment(start: Any, end: Any, words: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"start": start, "end": end, "text": " 시청해 주셔서 감사합니다.", "words": words}


def test_overrun_written_by_older_core_is_reused(tmp_path) -> None:
    # A chunk file written before this fix keeps the raw 298-304 s segment.
    signature = chunk_signature(PAYLOAD, "faster-whisper", "1.1.1")
    stage = {
        "status": "completed",
        "signature": signature,
        "metadata": {"backend": "faster-whisper", "backend_version": "1.1.1", "segment_count": 1},
    }
    words = [{"start": 298.0, "end": 301.0, "word": " 시청해"}, {"start": 301.0, "end": 304.0, "word": " 감사"}]
    data = {
        **_result(_segment(298.0, 304.0, words)),
        "backend": "faster-whisper",
        "backend_version": "1.1.1",
        "chunk_signature": signature,
    }
    chunk_json = tmp_path / "chunk_0000.json"
    chunk_json.write_text(json.dumps(data), encoding="utf-8")
    reuse = decide_chunk_reuse(stage, chunk_json, PAYLOAD, "faster-whisper", "1.1.1", REQUESTED)
    assert reuse.reuse is True and reuse.source == "checkpoint"
    segment = reuse.segments[0]
    assert (segment["start"], segment["end"]) == (298.0, 304.0)
    merged, _ = merge_chunk_boundary_segments(
        [(300.0, 600.0, transcriber._offset_segments(reuse.segments, 300.0))]
    )
    assert (merged[0]["start"], merged[0]["end"]) == (598.0, 600.0)
    assert [(word["start"], word["end"]) for word in merged[0]["words"]] == [(598.0, 600.0), (600.0, 600.0)]


@pytest.mark.parametrize(
    ("label", "segment", "expected"),
    [
        ("micro_overrun", _segment(299.5, 300.2), None),
        ("hallucinated_overrun", _segment(298.0, 304.0), None),
        ("window_overrun", _segment(290.0, 330.0), None),
        ("beyond_window", _segment(290.0, 330.1), "segment_time_invalid"),
        ("start_after_chunk", _segment(300.1, 304.0), "segment_time_invalid"),
        ("negative_start", _segment(-1.0, 2.0), "segment_time_invalid"),
        ("negative_end", _segment(0.0, -1.0), "segment_time_invalid"),
        ("reversed", _segment(299.0, 298.0), "segment_time_order_invalid"),
        ("nan_end", _segment(298.0, float("nan")), "segment_time_invalid"),
        ("inf_end", _segment(298.0, float("inf")), "segment_time_invalid"),
        ("word_past_its_segment", _segment(298.0, 302.0, [{"start": 298.0, "end": 303.0}]),
         "segment_words_invalid"),
        # Inside the chunk but outside its own segment (review: 10-11 s / 12-13 s).
        ("word_after_its_segment_in_chunk", _segment(10.0, 11.0, [{"start": 12.0, "end": 13.0}]),
         "segment_words_invalid"),
        ("word_before_its_segment_in_chunk", _segment(10.0, 11.0, [{"start": 8.0, "end": 9.0}]),
         "segment_words_invalid"),
        ("word_inside_segment", _segment(10.0, 11.0, [{"start": 10.0, "end": 11.0}]), None),
        ("word_reversed", _segment(298.0, 302.0, [{"start": 301.0, "end": 299.0}]), "segment_words_invalid"),
    ],
)
def test_chunk_end_overrun_table(label, segment, expected) -> None:
    data = _result(json.loads(json.dumps(segment)))
    assert chunk_result_problem(data, chunk_start=300.0, chunk_duration=300.0) == expected


def test_word_outside_segment_is_rejected_without_chunk_range() -> None:
    data = _result(_segment(10.0, 11.0, [{"start": 12.0, "end": 13.0}]))
    assert chunk_result_problem(data) == "segment_words_invalid"


# --------------------------------------------------------------------------
# D-4: boundary duplicates
# --------------------------------------------------------------------------


def _seg(start: float, end: float, text: str, words: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {"start": start, "end": end, "text": text}
    if words:
        item["words"] = [
            {"start": w.start, "end": w.end, "word": w.word, "probability": w.probability}
            for w in _words(start, end, text)
        ]
    return item


def _texts(segments: list[dict[str, Any]]) -> list[str]:
    return [item["text"].strip() for item in segments]


def test_full_repeat_in_overrun_is_dropped_and_previous_extended() -> None:
    # VAL-04: 598-602 s whole sentence, then 600-602 s its end again.
    merged, changed = merge_chunk_boundary_segments(
        [
            (300.0, 600.0, [_seg(598.0, 602.0, " 첫번째 스테이지는 숙송 마을에서 시작합니다.")]),
            (600.0, 900.0, [_seg(600.0, 602.0, " 송 마을에서 시작합니다."), _seg(603.0, 605.0, " 다음.")]),
        ]
    )
    assert changed == 1
    assert _texts(merged) == ["첫번째 스테이지는 숙송 마을에서 시작합니다.", "다음."]
    assert (merged[0]["start"], merged[0]["end"]) == (598.0, 602.0)


def test_partial_repeat_in_overrun_is_trimmed_and_rest_kept() -> None:
    merged, changed = merge_chunk_boundary_segments(
        [
            (0.0, 300.0, [_seg(296.0, 302.0, " 오늘은 보스를 잡으러 갑니다")]),
            (300.0, 600.0, [_seg(300.0, 304.0, " 잡으러 갑니다 그리고 상점에 들릅니다.", words=True)]),
        ]
    )
    assert changed == 1
    assert _texts(merged) == ["오늘은 보스를 잡으러 갑니다", "그리고 상점에 들릅니다."]
    assert merged[0]["end"] == 300.0
    head = merged[1]
    assert [word["word"].strip() for word in head["words"]] == ["그리고", "상점에", "들릅니다."]
    assert head["start"] == head["words"][0]["start"] > 300.0
    assert merged[0]["end"] <= head["start"] <= head["end"]


@pytest.mark.parametrize(
    ("label", "previous", "head"),
    [
        # Review: a real repeat separated in time stays, even right at the boundary.
        ("repeat_without_overrun", _seg(298.0, 300.0, " 마을에서 시작합니다."),
         _seg(300.0, 302.0, " 마을에서 시작합니다.")),
        ("repeat_after_overrun", _seg(298.0, 301.0, " 마을에서 시작합니다."),
         _seg(301.5, 303.0, " 마을에서 시작합니다.")),
        ("repeat_far_from_boundary", _seg(280.0, 285.0, " 마을에서 시작합니다."),
         _seg(310.0, 312.0, " 마을에서 시작합니다.")),
        # Review: a near repeat with other words stays, even inside the overrun.
        ("other_words_in_overrun", _seg(298.0, 302.0, " 첫번째 스테이지는 숙송 마을에서 시작합니다."),
         _seg(300.0, 302.0, " 숙송 마을에서 출발합니다.")),
        ("one_letter_differs_in_overrun", _seg(298.0, 302.0, " 첫번째 스테이지는 숙송 마을에서 시작합니다."),
         _seg(300.0, 302.0, " 숙송 마을에서 시작함니다.")),
        ("unrelated_in_overrun", _seg(298.0, 302.0, " 안녕하세요."), _seg(300.0, 302.0, " 반갑습니다.")),
        ("short_repeat_is_speech", _seg(299.0, 300.5, " 네."), _seg(300.0, 300.5, " 네.")),
        ("short_partial", _seg(298.0, 302.0, " 가나다라마"), _seg(300.0, 302.0, " 마바사아자")),
        ("full_repeat_runs_past_overrun", _seg(298.0, 301.0, " 첫번째 스테이지는 숙송 마을에서 시작합니다."),
         _seg(300.0, 305.0, " 마을에서 시작합니다.")),
    ],
)
def test_boundary_without_enough_evidence_is_kept(label, previous, head) -> None:
    merged, changed = merge_chunk_boundary_segments([(0.0, 300.0, [previous]), (300.0, 600.0, [head])])
    assert changed == 0
    assert _texts(merged) == _texts([previous, head])
    assert merged[1] == head


def test_partial_repeat_whose_words_lie_after_overrun_is_kept() -> None:
    head = _seg(300.0, 310.0, " 잡으러 갑니다 그리고 상점에 들릅니다.", words=True)
    merged, changed = merge_chunk_boundary_segments(
        [(0.0, 300.0, [_seg(296.0, 300.5, " 오늘은 보스를 잡으러 갑니다")]), (300.0, 600.0, [head])]
    )
    # "잡으러 갑니다" spans 300-304 s, but the previous chunk heard only to 300.5 s.
    assert changed == 0
    assert merged[1] == head


def test_partial_repeat_without_word_times_is_kept() -> None:
    # Review (a): no word times, so the repeated part cannot be tied to the overrun.
    head = _seg(300.0, 304.0, " 잡으러 갑니다 그리고 상점에 들릅니다.")
    merged, changed = merge_chunk_boundary_segments(
        [(0.0, 300.0, [_seg(296.0, 302.0, " 오늘은 보스를 잡으러 갑니다")]), (300.0, 600.0, [head])]
    )
    assert changed == 0
    assert merged[1] == head
    assert "words" not in merged[1]


def test_partial_repeat_ending_inside_a_word_is_kept() -> None:
    # Review (b): the match "갑니다그리" ends inside the word "그리고".
    head = _seg(300.0, 304.0, " 갑니다 그리고 상점에 들릅니다.", words=True)
    merged, changed = merge_chunk_boundary_segments(
        [(0.0, 300.0, [_seg(296.0, 304.0, " 보스를 잡으러 갑니다 그리")]), (300.0, 600.0, [head])]
    )
    assert changed == 0
    assert merged[1] == head
    assert merged[1]["text"] == " 갑니다 그리고 상점에 들릅니다."
    assert [word["word"].strip() for word in merged[1]["words"]] == ["갑니다", "그리고", "상점에", "들릅니다."]


def test_partial_repeat_ending_inside_first_word_is_kept() -> None:
    # Match "잡으러" is only part of the first word "잡으러가다".
    head = _seg(300.0, 304.0, " 잡으러가다 간다.", words=True)
    merged, changed = merge_chunk_boundary_segments(
        [(0.0, 300.0, [_seg(296.0, 304.0, " 보스를 잡으러")]), (300.0, 600.0, [head])]
    )
    assert changed == 0
    assert merged[1] == head


def test_partial_repeat_cut_follows_length_changing_normalization() -> None:
    # Review: "Straße" casefolds to 7 letters "strasse" but is 6 characters.
    merged, changed = merge_chunk_boundary_segments(
        [
            (0.0, 300.0, [_seg(296.0, 302.0, " Wir fahren die Straße")]),
            (300.0, 600.0, [_seg(300.0, 304.0, " Straße weiter", words=True)]),
        ]
    )
    assert changed == 1
    head = merged[1]
    assert head["text"] == " weiter"
    assert [word["word"] for word in head["words"]] == [" weiter"]
    assert head["start"] == head["words"][0]["start"] == 302.0


@pytest.mark.parametrize(
    ("text", "count", "expected"),
    [
        (" Straße weiter", 7, " weiter"),
        (" Straße weiter", 6, " e weiter"),  # "ß" -> "ss" consumed whole
        (" Straße weiter", 5, None),  # would end inside "ß" -> "ss"
        (" ﬁne day", 2, " ne day"),  # ligature "ﬁ" normalizes to "fi"
        (" ﬁne day", 1, None),  # would end inside "ﬁ"
        (" 잡으러 갑니다", 3, " 갑니다"),
    ],
)
def test_drop_leading_key_chars_cut_is_exact_or_refused(text, count, expected) -> None:
    assert transcriber._drop_leading_key_chars(text, count) == expected


def test_empty_chunk_and_single_chunk_pass_through() -> None:
    only = [_seg(0.0, 1.0, " 하나")]
    assert merge_chunk_boundary_segments([(0.0, 60.0, only)]) == (only, 0)
    assert merge_chunk_boundary_segments([(0.0, 60.0, only), (60.0, 120.0, [])]) == (only, 0)
    assert merge_chunk_boundary_segments([]) == ([], 0)
