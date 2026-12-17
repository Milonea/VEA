"""Local glossary prompting, transcript correction, and review artifacts.

Glossaries may be plain text prompt terms, tab-separated ``before``/``after``
rules, or JSON with ``terms`` and ``corrections`` arrays. Correction records
are attached to the transcript so a person can inspect and selectively undo
them without changing the source audio or the original transcript artifact.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .checkpoint import atomic_write_json, atomic_write_text
from .subtitles import SubtitleSegment
from .timecode import format_srt_timestamp


def _clean_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"용어집 {field}는 비어 있지 않은 문자열이어야 합니다.")
    return value.strip()


def _correction_rule(value: Any, index: int) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(f"용어집 corrections[{index}]는 객체여야 합니다.")
    before = _clean_string(value.get("before"), field=f"corrections[{index}].before")
    after = _clean_string(value.get("after"), field=f"corrections[{index}].after")
    if before == after:
        raise ValueError(f"용어집 corrections[{index}]의 before와 after가 같습니다.")
    term_value = value.get("term", before)
    rule_value = value.get("rule", f"{before} → {after}")
    return {
        "before": before,
        "after": after,
        "term": _clean_string(term_value, field=f"corrections[{index}].term"),
        "rule": _clean_string(rule_value, field=f"corrections[{index}].rule"),
    }


def load_glossary(path: str | Path | None) -> dict[str, Any]:
    """Read a glossary without network access and normalize its prompt/rules."""
    if path is None:
        return {"terms": [], "corrections": [], "prompt": ""}
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"용어집 파일을 찾을 수 없습니다: {source}")

    terms: list[str] = []
    corrections: list[dict[str, str]] = []
    if source.suffix.casefold() == ".json":
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"JSON 용어집을 읽을 수 없습니다: {source}") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON 용어집은 terms와 corrections를 담은 객체여야 합니다.")
        raw_terms = payload.get("terms", [])
        raw_corrections = payload.get("corrections", [])
        if not isinstance(raw_terms, list) or not isinstance(raw_corrections, list):
            raise ValueError("JSON 용어집의 terms와 corrections는 배열이어야 합니다.")
        terms = [_clean_string(item, field=f"terms[{index}]") for index, item in enumerate(raw_terms)]
        corrections = [_correction_rule(item, index) for index, item in enumerate(raw_corrections)]
    else:
        try:
            lines = source.read_text(encoding="utf-8-sig").splitlines()
        except OSError as exc:
            raise ValueError(f"용어집을 읽을 수 없습니다: {source}") from exc
        for line_number, raw_line in enumerate(lines, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "\t" in line or "=>" in line:
                separator = "\t" if "\t" in line else "=>"
                parts = [part.strip() for part in line.split(separator)]
                if len(parts) not in {2, 3}:
                    raise ValueError(f"용어집 {line_number}행은 before<TAB>after[<TAB>term] 형식이어야 합니다.")
                before, after = parts[:2]
                term = parts[2] if len(parts) == 3 else before
                corrections.append(
                    _correction_rule(
                        {"before": before, "after": after, "term": term},
                        line_number,
                    )
                )
            else:
                terms.append(line)

    # Canonical terms are useful both as Whisper's local initial prompt and as
    # the correction target vocabulary. Keep plain-text legacy prompts intact.
    prompt_terms = list(dict.fromkeys([*terms, *(rule["after"] for rule in corrections)]))
    return {"terms": terms, "corrections": corrections, "prompt": ", ".join(prompt_terms)}


def _occurrence_index(text: str, token: str, character_offset: int) -> int:
    count = 0
    offset = 0
    while True:
        found = text.find(token, offset)
        if found < 0 or found >= character_offset:
            return count
        count += 1
        offset = found + max(1, len(token))


def apply_glossary_corrections(
    segments: list[SubtitleSegment],
    rules: list[dict[str, str]],
    *,
    source_identity: str,
) -> list[dict[str, Any]]:
    """Apply exact literal rules and return auditable, stable correction IDs."""
    corrections: list[dict[str, Any]] = []
    sequence = 0
    for rule_index, rule in enumerate(rules):
        before_term = rule["before"]
        after_term = rule["after"]
        for segment_index, segment in enumerate(segments):
            matches = list(re.finditer(re.escape(before_term), segment.text))
            text = segment.text
            # Work right-to-left so each saved occurrence index remains stable
            # while this rule's other matches in the same segment are changed.
            for occurrence, match in reversed(list(enumerate(matches))):
                start, end = match.span()
                before_text = text
                text = text[:start] + after_term + text[end:]
                identity = {
                    "source": source_identity,
                    "rule_index": rule_index,
                    "segment_index": segment_index,
                    "sequence": sequence,
                    "start": segment.start,
                    "end": segment.end,
                    "before": before_term,
                    "after": after_term,
                }
                correction_id = "gls-" + hashlib.sha256(
                    json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()[:16]
                after_occurrence = _occurrence_index(text, after_term, start)
                corrections.append(
                    {
                        "id": correction_id,
                        "sequence": sequence,
                        "segment_index": segment_index,
                        "cue": segment_index + 1,
                        "start": segment.start,
                        "end": segment.end,
                        "term": rule["term"],
                        "rule": rule["rule"],
                        "before": before_text,
                        "after": text,
                        "before_term": before_term,
                        "after_term": after_term,
                        "before_start": start,
                        "before_end": end,
                        "before_occurrence": occurrence,
                        "after_occurrence": after_occurrence,
                        "status": "applied",
                    }
                )
                sequence += 1
            segment.text = text
    return corrections


def revert_glossary_corrections(
    segments: list[SubtitleSegment],
    corrections: list[dict[str, Any]],
    correction_ids: list[str],
) -> tuple[list[SubtitleSegment], list[dict[str, Any]]]:
    """Rebuild text from the pre-glossary sentence and replay non-cancelled edits.

    Replaying the correction journal avoids moving stale character offsets when
    a later rule replaces text that overlaps an earlier correction. A later
    correction whose input no longer exists after an earlier edit is excluded
    from the rebuilt transcript and marked ``not_reapplied``.
    """
    if not correction_ids:
        raise ValueError("취소할 교정 ID를 하나 이상 지정하세요.")
    if len(set(correction_ids)) != len(correction_ids):
        raise ValueError("같은 교정 ID를 두 번 지정할 수 없습니다.")
    working_corrections = [dict(item) for item in corrections if isinstance(item, dict)]
    entries = {str(item.get("id")): item for item in working_corrections}
    unknown = [value for value in correction_ids if value not in entries]
    if unknown:
        raise ValueError("전사 JSON에서 교정 ID를 찾을 수 없습니다: " + ", ".join(unknown))
    already_reverted = [value for value in correction_ids if entries[value].get("status", "applied") != "applied"]
    if already_reverted:
        raise ValueError("이미 적용되지 않은 교정 ID입니다: " + ", ".join(already_reverted))

    copied = [SubtitleSegment(**segment.to_dict()) for segment in segments]
    selected = set(correction_ids)
    by_segment: dict[int, list[dict[str, Any]]] = {}
    for item in working_corrections:
        try:
            segment_index = int(item["segment_index"])
            int(item.get("sequence", 0))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("교정 기록이 손상되어 취소할 수 없습니다.") from exc
        if segment_index < 0 or segment_index >= len(copied):
            raise ValueError("교정 기록의 문장 위치가 유효하지 않아 취소할 수 없습니다.")
        by_segment.setdefault(segment_index, []).append(item)

    def replay(
        source_text: str,
        records: list[dict[str, Any]],
        *,
        excluded: set[str],
        strict: bool,
    ) -> tuple[str, dict[str, str]]:
        text = source_text
        original_text = source_text
        # Map each character in the original correction timeline to its current
        # position in the rebuilt text. Removed corrections leave unmapped
        # replacement characters, so later rules cannot drift onto a different
        # identical term after an earlier edit is excluded.
        original_to_current: list[int | None] = list(range(len(source_text)))
        statuses: dict[str, str] = {}
        for record in sorted(records, key=lambda item: int(item.get("sequence", 0))):
            record_id = str(record["id"])
            status = str(record.get("status", "applied"))
            try:
                before_term = str(record["before_term"])
                after_term = str(record["after_term"])
                record_before = record["before"]
                if not isinstance(record_before, str) or record_before != original_text:
                    raise ValueError("교정 기록의 변경 전 문장이 순서와 일치하지 않습니다.")
                raw_start = record.get("before_start")
                if isinstance(raw_start, int) and not isinstance(raw_start, bool):
                    start = raw_start
                elif raw_start is None:
                    occurrence = int(record["before_occurrence"])
                    matches = list(re.finditer(re.escape(before_term), original_text))
                    if occurrence < 0 or occurrence >= len(matches):
                        raise ValueError("교정 기록의 원문 위치가 유효하지 않습니다.")
                    start = matches[occurrence].start()
                else:
                    raise ValueError("교정 기록의 원문 위치가 유효하지 않습니다.")
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("교정 기록에 원문 위치 정보가 없어 취소할 수 없습니다.") from exc
            if not before_term or start < 0 or start + len(before_term) > len(original_text):
                raise ValueError("교정 기록의 원문 위치가 유효하지 않아 취소할 수 없습니다.")
            end = start + len(before_term)
            if original_text[start:end] != before_term:
                raise ValueError(f"교정 {record_id}의 기록된 원문 범위가 일치하지 않습니다.")
            raw_end = record.get("before_end")
            if raw_end is not None and (
                not isinstance(raw_end, int) or isinstance(raw_end, bool) or raw_end != end
            ):
                raise ValueError(f"교정 {record_id}의 기록된 종료 위치가 일치하지 않습니다.")

            apply_record = status == "applied" and record_id not in excluded
            target_start: int | None = None
            if apply_record:
                mapped = original_to_current[start:end]
                if mapped and all(position is not None for position in mapped):
                    positions = [int(position) for position in mapped]
                    if positions == list(range(positions[0], positions[0] + len(positions))):
                        candidate = positions[0]
                        if text[candidate : candidate + len(before_term)] == before_term:
                            target_start = candidate
                if target_start is None:
                    if strict:
                        raise ValueError(f"교정 {record_id}의 대상 위치를 현재 문장에서 안전하게 재현할 수 없습니다.")
                    statuses[record_id] = "not_reapplied"
                    apply_record = False

            if apply_record and target_start is not None:
                text = text[:target_start] + after_term + text[target_start + len(before_term) :]
                statuses[record_id] = "applied"
                current_delta = len(after_term) - len(before_term)
                replacement_map: list[int | None] = list(
                    range(target_start, target_start + len(after_term))
                )
            else:
                if record_id in excluded:
                    statuses[record_id] = "reverted"
                elif status != "applied":
                    statuses[record_id] = status
                current_delta = 0
                replacement_map = [None] * len(after_term)

            suffix = original_to_current[end:]
            if current_delta:
                suffix = [position + current_delta if position is not None else None for position in suffix]
            original_to_current = original_to_current[:start] + replacement_map + suffix
            original_text = original_text[:start] + after_term + original_text[end:]
            if record.get("after") != original_text:
                raise ValueError(f"교정 {record_id}의 변경 후 기록이 재현되지 않습니다.")
        return text, statuses

    # Reconstruct and compare the current transcript first. If a person edited
    # a generated transcript by hand, refuse to replace their text silently.
    for segment_index, records in by_segment.items():
        first = min(records, key=lambda item: int(item.get("sequence", 0)))
        source_text = first.get("before")
        if not isinstance(source_text, str):
            raise ValueError("교정 기록에 변경 전 원문이 없어 안전하게 재생성할 수 없습니다.")
        current_text, _ = replay(source_text, records, excluded=set(), strict=True)
        if copied[segment_index].text != current_text:
            raise ValueError("전사 문장이 교정 기록과 달라졌습니다. 수동 변경 내용을 먼저 별도 저장하세요.")
        updated_text, statuses = replay(source_text, records, excluded=selected, strict=False)
        copied[segment_index].text = updated_text
        for record in records:
            record["status"] = statuses.get(str(record["id"]), str(record.get("status", "applied")))
            record.pop("output_start", None)
            record.pop("blocked_by", None)
    return copied, working_corrections


def write_glossary_review(
    output_dir: str | Path,
    transcript_name: str,
    corrections: list[dict[str, Any]],
    *,
    reverted_ids: list[str] | None = None,
) -> dict[str, Path]:
    """Write machine-readable and human-readable correction review reports."""
    root = Path(output_dir).expanduser().resolve()
    report_dir = root.parent / "10_REPORTS"
    safe_name = re.sub(r"[^\w.-]+", "_", Path(transcript_name).name, flags=re.UNICODE).strip("._")[:80] or "transcript"
    json_path = report_dir / f"{safe_name}_glossary_review.json"
    markdown_path = report_dir / f"{safe_name}_glossary_review.md"
    reverted = sorted(set(reverted_ids or []))
    ordered_corrections = sorted(
        corrections,
        key=lambda item: (
            float(item.get("start", 0.0)),
            float(item.get("end", 0.0)),
            int(item.get("cue", 0)),
            int(item.get("sequence", 0)),
        ),
    )
    payload = {
        "version": 1,
        "transcript": f"{safe_name}.json",
        "corrections": ordered_corrections,
        "reverted_ids": reverted,
    }
    atomic_write_json(json_path, payload)

    lines = [
        "# 용어 교정 검토",
        "",
        f"- 교정 건수: {len(corrections)}",
        f"- 개별 취소 건수: {len(reverted)}",
        "",
        "| ID | 시간 | 용어/규칙 | 원문 (before) | 교정문 (after) | 상태 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in ordered_corrections:
        start = format_srt_timestamp(float(item["start"]))
        end = format_srt_timestamp(float(item["end"]))
        term = str(item.get("term", ""))
        rule = str(item.get("rule", ""))
        before = str(item.get("before", "")).replace("\n", "<br>").replace("|", "\\|")
        after = str(item.get("after", "")).replace("\n", "<br>").replace("|", "\\|")
        status = str(item.get("status", "applied"))
        lines.append(
            f"| `{item['id']}` | {start}–{end} | {term}<br>{rule} | {before} | {after} | {status} |"
        )
    if not ordered_corrections:
        lines.append("| — | — | — | 적용된 교정 없음 | — | — |")
    atomic_write_text(markdown_path, "\n".join(lines) + "\n")
    return {"glossary_review_json": json_path, "glossary_review_markdown": markdown_path}
