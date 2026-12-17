from __future__ import annotations

import csv
import io
import json
import re
from contextvars import ContextVar
from fractions import Fraction
from typing import Any

from .models import EditDecision, FrameRate, InstructionSet
from .timecode import parse_timecode

_TIME_TOKEN = re.compile(r"(?<![\d:])(?:\d{1,3}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3}|[:;]\d{1,2})?(?![\d:])")
_RANGE_SEP = re.compile(r"(?:~|〜|～|–|—|\bto\b|\buntil\b|부터|까지)", re.IGNORECASE)
_CLAUSE_SEP = re.compile(r"[,;/，、；]")
_MEDIA_SUFFIX = re.compile(r"\.(?:mkv|mp4|mov|mxf|webm|avi)\b", re.IGNORECASE)

_KEEP_WORDS = ("유지", "사용", "포함", "살려", "보존", "keep", "use", "include", "retain")
_DELETE_WORDS = ("삭제", "제거", "제외", "빼", "자르", "remove", "delete", "omit", "exclude")
_CUT_WORDS = ("해당 시각에서 컷", "여기서 컷", "cut at", "split at")
_GLOBAL_KEEP = re.compile(r"(?:순서대로\s*)?(?:붙여|이어\s*붙여|연결해|모아\s*붙여|편집점.*사용|구간.*사용)", re.IGNORECASE)
_PADDING_NUMBER = r"(\d+(?:[.,]\d+)?)\s*(?:초|seconds?|secs?|s)"
_SYMMETRIC_PADDING = (
    re.compile(rf"(?:앞뒤|양쪽|전후)\s*{_PADDING_NUMBER}\s*(?:여유|패딩|추가)?", re.IGNORECASE),
    re.compile(rf"{_PADDING_NUMBER}\s*(?:앞뒤|양쪽|전후)\s*(?:여유|패딩|추가)?", re.IGNORECASE),
)
_BEFORE_PADDING = re.compile(rf"(?:앞|전)\s*{_PADDING_NUMBER}\s*(?:여유|패딩|추가)?", re.IGNORECASE)
_AFTER_PADDING = re.compile(rf"(?:뒤|후)\s*{_PADDING_NUMBER}\s*(?:여유|패딩|추가)?", re.IGNORECASE)
_AUDIO_MUTE_WORDS = ("음소거", "소리 끄", "오디오 끄", "mute audio", "mute sound", "mute")


# R3: an explicit "do not cut" request is a preservation instruction, not a
# deletion. Strip these phrases before looking for delete verbs so that
# "삭제하지 말고 유지" is not read as "삭제".
_NEGATED_DELETE = re.compile(
    r"(?:삭제|제거|제외|빼|자르|잘라|컷)\s*(?:하지|되지|지)?\s*(?:말|마(?:세요|십시오|라)?(?![가-힣])|않|금지|불가)"
    r"|(?:삭제|제거|제외|컷)\s*(?:없이|금지|불가)"
    r"|\b(?:do\s+not|don't|never|no)\s+(?:remove|delete|omit|exclude|cut|trim|split)\b",
    re.IGNORECASE,
)
_PRESERVE_WORDS = ("보존", "그대로", "원본 유지", "무음 포함", "무음도 유지", "무음 유지", "preserve", "protect", "as is", "as-is")
_CONFLICT_ISSUE = "유지(보존)와 삭제 지시가 함께 있어 의도를 확정할 수 없습니다. 검토 전까지 실행을 막습니다."


def _intent(text: str) -> tuple[str, bool, bool]:
    """Return the stripped lowercase text, an explicit-preserve flag, and a negation flag."""
    lower = text.casefold()
    negated = bool(_NEGATED_DELETE.search(lower))
    stripped = _NEGATED_DELETE.sub(" ", lower)
    preserve = negated or any(word in stripped for word in _PRESERVE_WORDS)
    return stripped, preserve, negated


def _action(text: str, has_range: bool) -> tuple[str, str]:
    action, interpretation, _preserve, _conflict = _classify(text, has_range)
    return action, interpretation


def _classify(text: str, has_range: bool) -> tuple[str, str, bool, bool]:
    """Classify one instruction context: (action, interpretation, preserve, conflict)."""
    lower, preserve, _negated = _intent(text)
    deletes = any(word in lower for word in _DELETE_WORDS)
    keep_words = tuple(word for word in _KEEP_WORDS if word != "사용")
    explicit_use = re.search(r"(?<![가-힣])사용(?:해|하세요|해주세요|하십시오)?(?![가-힣])", lower)
    keeps = preserve or any(word in lower for word in keep_words) or bool(explicit_use)
    if deletes and keeps:
        # R3: keep/preserve and delete in the same instruction contradict each
        # other. Never pick one silently.
        return "unknown", "needs_review", False, True
    if deletes:
        return "delete", "interpreted", False, False
    if any(word in lower for word in _CUT_WORDS) and not preserve:
        return ("cut_at" if not has_range else "unknown"), ("interpreted" if not has_range else "needs_review"), False, False
    if keeps:
        return "keep", "interpreted", preserve, False
    return "unknown", "needs_review", False, False


def _fraction_time(value: Any, fps: FrameRate | None) -> Fraction:
    if value is None or value == "":
        raise ValueError("Missing time value")
    return parse_timecode(value, fps)


def _padding_seconds(value: Any, fps: FrameRate | None) -> Fraction:
    if value is None or value == "":
        return Fraction(0)
    if isinstance(value, (int, float, Fraction)):
        return Fraction(str(value))
    raw = str(value).strip()
    if ":" in raw or ";" in raw:
        return parse_timecode(raw, fps)
    return Fraction(raw.replace(",", "."))


def _line_padding(line: str) -> tuple[Fraction, Fraction]:
    for pattern in _SYMMETRIC_PADDING:
        match = pattern.search(line)
        if match:
            seconds = Fraction(match.group(1).replace(",", "."))
            return seconds, seconds
    before = _BEFORE_PADDING.search(line)
    after = _AFTER_PADDING.search(line)
    return (
        Fraction(before.group(1).replace(",", ".")) if before else Fraction(0),
        Fraction(after.group(1).replace(",", ".")) if after else Fraction(0),
    )


def _line_has_padding(line: str) -> bool:
    return any(pattern.search(line) for pattern in (*_SYMMETRIC_PADDING, _BEFORE_PADDING, _AFTER_PADDING))


_PADDING_KEYS = ("padding_before_seconds", "padding_before", "padding_after_seconds", "padding_after", "padding")

# R4: default padding from the active client profile, set only for the
# duration of one ``parse_instructions`` call.
_DEFAULT_PADDING: ContextVar[tuple[Fraction, Fraction] | None] = ContextVar("vea_default_padding", default=None)


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().casefold()
    if normalized in {"true", "yes", "1", "on", "mute", "muted"}:
        return True
    if normalized in {"false", "no", "0", "off", "keep", "unmuted", ""}:
        return False
    raise ValueError(f"음소거 여부를 해석할 수 없습니다: {value!r}")


def _mutes_audio(line: str) -> bool:
    lower = line.casefold()
    if any(phrase in lower for phrase in ("음소거 하지", "음소거하지", "소리 끄지", "소리끄지")):
        return False
    if re.search(r"\b(?:unmute|do not mute|don't mute|not muted)\b", lower):
        return False
    return any(word in lower for word in _AUDIO_MUTE_WORDS)


def _from_structured(
    rows: list[dict[str, Any]],
    original: str,
    source_file: str | None,
    fps: FrameRate | None,
    duration: Fraction | None,
) -> InstructionSet:
    result = InstructionSet(source_file=source_file, original_text=original, fps=fps.to_json() if fps else None)
    for order, row in enumerate(rows, 1):
        line = str(row.get("original_instruction") or row.get("instruction") or "")
        row_source = row.get("source_file") or source_file
        action = str(row.get("action") or "").casefold().replace(" ", "_")
        preserve = False
        if action in ("preserve", "protect", "keep_as_is"):
            action, preserve = "keep", True
        elif action in ("use", "include", "retain"):
            action = "keep"
        elif action in ("remove", "omit", "exclude"):
            action = "delete"
        conflict = False
        preserve_value = row.get("preserve", row.get("protected"))
        if preserve_value is not None and preserve_value != "":
            try:
                if _bool_value(preserve_value):
                    preserve = True
            except ValueError:
                result.issues.append(f"행 {order}: preserve 값을 해석하지 못했습니다: {preserve_value!r}")
                conflict = True
        if preserve and action in {"delete", "cut_at"}:
            # R3: "preserve" and "delete/cut" on the same row contradict.
            result.issues.append(f"행 {order}: {_CONFLICT_ISSUE}")
            conflict = True
        try:
            start = _fraction_time(row.get("source_in", row.get("in")), fps)
            end_value = row.get("source_out", row.get("out"))
            end = _fraction_time(end_value, fps) if end_value is not None and end_value != "" else None
            padding = row.get("padding") if isinstance(row.get("padding"), dict) else {}
            padding_before = _padding_seconds(
                row.get("padding_before_seconds", row.get("padding_before", padding.get("before_seconds", 0))), fps
            )
            padding_after = _padding_seconds(
                row.get("padding_after_seconds", row.get("padding_after", padding.get("after_seconds", 0))), fps
            )
            audio_action = str(row.get("audio_action") or "").casefold().replace(" ", "_")
            if audio_action in {"mute", "muted", "silence"}:
                mute_audio = True
            elif audio_action in {"keep", "retain", "preserve"}:
                mute_audio = False
            elif not audio_action:
                mute_audio = _bool_value(row.get("mute_audio", False))
            else:
                raise ValueError(f"지원하지 않는 audio_action: {audio_action}")
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            # R3: keep the unreadable row as a blocking instruction instead of
            # dropping it, so the remaining rows cannot run on their own.
            result.issues.append(f"행 {order}: 시간값을 해석하지 못했습니다: {exc}. 검토 전까지 실행을 막습니다.")
            result.edits.append(
                EditDecision(
                    source_file=str(row_source) if row_source else None,
                    source_in=Fraction(0),
                    source_out=None,
                    action=action or "unknown",
                    ordering=order,
                    label=str(row.get("label") or ""),
                    notes=str(row.get("notes") or ""),
                    original_instruction=line or json.dumps(row, ensure_ascii=False, default=str),
                    interpretation_status="needs_review",
                    validation_status="invalid",
                )
            )
            continue
        interpretation = "interpreted" if action in {"keep", "delete", "cut_at"} else "needs_review"
        invalid = False
        if action not in {"keep", "delete", "cut_at"}:
            invalid = True
            result.issues.append(f"행 {order}: action이 keep/delete/cut_at 중 하나가 아닙니다. 검토 전까지 실행을 막습니다.")
        if end is None and action != "cut_at":
            interpretation = "needs_review"
            invalid = True
            result.issues.append(f"행 {order}: 종료 시각이 없어 구간을 확정하지 않았습니다. 검토 전까지 실행을 막습니다.")
        ordering_value = row.get("ordering", row.get("order", order))
        if ordering_value is None or ordering_value == "":
            ordering_value = order
        try:
            ordering = int(ordering_value)
        except (TypeError, ValueError):
            ordering = 0
            result.issues.append(f"행 {order}: ordering은 정수여야 합니다.")
        edit = EditDecision(
            source_file=str(row_source) if row_source else None,
            source_in=start,
            source_out=end,
            action=action or "unknown",
            ordering=ordering,
            label=str(row.get("label") or ""),
            notes=str(row.get("notes") or ""),
            original_instruction=line or json.dumps(row, ensure_ascii=False),
            padding_before=padding_before,
            padding_after=padding_after,
            mute_audio=mute_audio,
            interpretation_status="needs_review" if conflict or invalid else interpretation,
            validation_status="conflict" if conflict else ("invalid" if invalid else "pending"),
            preserve=preserve and action == "keep" and not conflict,
            padding_explicit=any(row.get(key) not in (None, "") for key in _PADDING_KEYS),
        )
        result.edits.append(edit)
    _validate(result, duration)
    return result


def _parse_json(
    value: Any,
    original: str,
    source_file: str | None,
    fps: FrameRate | None,
    duration: Fraction | None,
) -> InstructionSet:
    if isinstance(value, dict):
        rows = value.get("edits", value.get("segments", value.get("cuts")))
        if rows is None:
            rows = [value]
    elif isinstance(value, list):
        rows = value
    else:
        raise ValueError("JSON instruction must be an object or array")
    if not isinstance(rows, list):
        raise ValueError("JSON edits/segments/cuts must be an array")
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("Each JSON edit must be an object")
    return _from_structured(rows, original, source_file, fps, duration)


def _parse_csv(
    original: str,
    source_file: str | None,
    fps: FrameRate | None,
    duration: Fraction | None,
) -> InstructionSet:
    rows = list(csv.DictReader(io.StringIO(original)))
    if not rows or not ({"source_in", "in"} & set(rows[0])):
        raise ValueError("CSV needs a source_in or in column")
    return _from_structured(rows, original, source_file, fps, duration)


def _parse_text(
    original: str,
    source_file: str | None,
    fps: FrameRate | None,
    duration: Fraction | None,
) -> InstructionSet:
    result = InstructionSet(source_file=source_file, original_text=original, fps=fps.to_json() if fps else None)
    # A clear top-level request such as "위 구간을 순서대로 붙여" applies to
    # otherwise unlabeled ranges. Per-line keep/delete actions still take precedence.
    global_keep = bool(_GLOBAL_KEEP.search(original))
    for line_number, raw_line in enumerate(original.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        numbered = re.match(r"^(\d+)[.)]\s+", line)
        explicit_order = int(numbered.group(1)) if numbered else None
        matches = list(_TIME_TOKEN.finditer(line))
        if not matches:
            continue
        range_match = _RANGE_SEP.search(line)
        adjacent_pair = (
            len(matches) == 2
            and not line[matches[0].end() : matches[1].start()].strip()
        )
        if len(matches) >= 2 and (range_match or adjacent_pair):
            # A line may contain several ranges; parse each adjacent pair only when a range separator
            # is directly between the timestamps.
            pairs: list[tuple[re.Match[str], re.Match[str]]] = []
            for left, right in zip(matches, matches[1:]):
                between = line[left.end() : right.start()]
                if _RANGE_SEP.search(between):
                    pairs.append((left, right))
            if not pairs:
                pairs = [(matches[0], matches[1])]
            for pair_index, (left, right) in enumerate(pairs):
                start_text, end_text = left.group(), right.group()
                # Bound each range's context by its neighbours so that
                # "A 유지, B 삭제" does not read B's verb into A (R3).
                # Neighbouring timecodes include lone cut points on the same line.
                previous_tokens = [token for token in matches if token.end() <= left.start()]
                next_tokens = [token for token in matches if token.start() >= right.end()]
                lower_bound = pairs[pair_index - 1][1].end() if pair_index else 0
                upper_bound = pairs[pair_index + 1][0].start() if pair_index + 1 < len(pairs) else len(line)
                if previous_tokens:
                    before = list(_CLAUSE_SEP.finditer(line, previous_tokens[-1].end(), left.start()))
                    if before:
                        lower_bound = max(lower_bound, before[-1].end())
                if next_tokens:
                    after = _CLAUSE_SEP.search(line, right.end(), next_tokens[0].start())
                    if after:
                        upper_bound = min(upper_bound, after.start())
                context = line[max(lower_bound, left.start() - 40) : min(upper_bound, right.end() + 80)]
                action, interpretation, preserve, conflict = _classify(context, has_range=True)
                if len(pairs) > 1 and action == "unknown" and not conflict:
                    # "삭제: A, B" applies the shared verb to every range,
                    # unless the line as a whole is contradictory.
                    action, interpretation, preserve, conflict = _classify(line, has_range=True)
                mute_audio = _mutes_audio(context)
                if action == "unknown" and mute_audio and not conflict:
                    # A clear range-scoped audio mute instruction retains the
                    # video segment and disables its audio in the timeline.
                    action, interpretation = "keep", "interpreted"
                if action == "unknown" and global_keep and not conflict:
                    action, interpretation = "keep", "interpreted"
                label = line[right.end() :].strip(" \t-–—:：,，.。")
                label = re.sub(
                    r"^(?:유지|사용|포함|삭제|제거|제외|keep|use|include|delete|remove)(?:\s|$)",
                    "",
                    label,
                    flags=re.I,
                ).strip()
                try:
                    start, end = parse_timecode(start_text, fps), parse_timecode(end_text, fps)
                except ValueError as exc:
                    result.issues.append(f"줄 {line_number}: {exc}")
                    continue
                if conflict:
                    result.issues.append(f"줄 {line_number}: {_CONFLICT_ISSUE}")
                elif action == "unknown":
                    result.issues.append(f"줄 {line_number}: 구간의 유지/삭제 의도가 불명확합니다. 임의 적용하지 않았습니다.")
                padding_before, padding_after = _line_padding(line)
                result.edits.append(
                    EditDecision(
                        source_file=source_file,
                        source_in=start,
                        source_out=end,
                        action=action,
                        ordering=(explicit_order + pair_index) if explicit_order is not None else len(result.edits) + 1,
                        label=label,
                        notes="",
                        original_instruction=raw_line,
                        padding_before=padding_before,
                        padding_after=padding_after,
                        mute_audio=mute_audio,
                        interpretation_status=interpretation,
                        validation_status="conflict" if conflict else "pending",
                        preserve=preserve,
                        padding_explicit=_line_has_padding(line),
                    )
                )
            # R3: a single cut point written on the same line as a range
            # ("00:10~00:20 보존, 00:15 여기서 컷") is its own instruction.
            paired = {id(token) for pair in pairs for token in pair}
            for token in matches:
                if id(token) in paired:
                    continue
                before = list(_CLAUSE_SEP.finditer(line, 0, token.start()))
                clause_start = before[-1].end() if before else 0
                after = _CLAUSE_SEP.search(line, token.end())
                clause_end = after.start() if after else len(line)
                clause = line[clause_start:clause_end]
                cut_action, cut_interpretation, _preserve, _conflict = _classify(clause, has_range=False)
                if cut_action != "cut_at":
                    continue
                try:
                    at = parse_timecode(token.group(), fps)
                except ValueError as exc:
                    result.issues.append(f"줄 {line_number}: {exc}")
                    continue
                result.edits.append(
                    EditDecision(
                        source_file=source_file,
                        source_in=at,
                        source_out=None,
                        action="cut_at",
                        ordering=len(result.edits) + 1,
                        label="",
                        notes=clause.strip(),
                        original_instruction=raw_line,
                        interpretation_status=cut_interpretation,
                    )
                )
        else:
            token = matches[0].group()
            action, interpretation = _action(line, has_range=False)
            try:
                at = parse_timecode(token, fps)
            except ValueError as exc:
                result.issues.append(f"줄 {line_number}: {exc}")
                continue
            if action != "cut_at":
                action = "unknown"
                interpretation = "needs_review"
                result.issues.append(f"줄 {line_number}: 단일 타임코드만 있어 구간으로 확장하지 않았습니다.")
            result.edits.append(
                EditDecision(
                    source_file=source_file,
                    source_in=at,
                    source_out=None,
                    action=action,
                    ordering=len(result.edits) + 1,
                    label="",
                    notes=line,
                    original_instruction=raw_line,
                    interpretation_status=interpretation,
                )
            )
    _validate(result, duration)
    return result


BLOCKING_VALIDATION_STATUSES = frozenset({"conflict", "invalid", "invalid_order", "invalid_padding", "out_of_range", "overlap"})


def blocking_edits(edits: list[EditDecision]) -> list[EditDecision]:
    """Edits whose conflict or invalid time range must stop execution until reviewed (R3)."""
    return [edit for edit in edits if edit.validation_status in BLOCKING_VALIDATION_STATUSES]


def _apply_default_padding(
    result: InstructionSet,
    default: tuple[Fraction, Fraction],
    duration: Fraction | None,
) -> None:
    """Give keep ranges without explicit padding the client profile default.

    The default never makes a valid request invalid: it is clamped to the
    source bounds, stops at cut points and other ranges, and shares the gap
    between two padded keep ranges equally. Explicit instruction padding is
    left untouched, so R3 still blocks explicit padding that leaves the source.
    The rule depends only on the parsed edits, so it is deterministic.
    """
    before_default, after_default = default
    if before_default <= 0 and after_default <= 0:
        return
    ranges = [
        edit
        for edit in result.edits
        if edit.source_out is not None
        and edit.source_out > edit.source_in
        and edit.validation_status not in {"conflict", "invalid"}
        and edit.padding_before >= 0
        and edit.padding_after >= 0
    ]
    # A copy of the same range (for example "유지 앞뒤 0초" followed by
    # "보존") takes the padding the person wrote for that range, so the
    # default never makes R3 duplicates disagree. Copies whose explicit
    # paddings already differ are left alone and R3 still blocks them.
    explicit_by_key: dict[tuple[Any, ...], set[tuple[Fraction, Fraction]]] = {}
    for edit in ranges:
        if edit.padding_explicit:
            key = (edit.source_in, edit.source_out, edit.action, edit.source_file)
            explicit_by_key.setdefault(key, set()).add((edit.padding_before, edit.padding_after))
    for edit in ranges:
        if edit.padding_explicit:
            continue
        explicit = explicit_by_key.get((edit.source_in, edit.source_out, edit.action, edit.source_file))
        if explicit is None:
            continue
        if len(explicit) == 1:
            edit.padding_before, edit.padding_after = next(iter(explicit))
        edit.padding_explicit = True
    eligible = [edit for edit in ranges if edit.action == "keep" and not edit.padding_explicit]
    eligible_ids = {id(edit) for edit in eligible}
    for edit in eligible:
        assert edit.source_out is not None
        room_before = edit.source_in
        room_after = (duration - edit.source_out) if duration is not None else after_default
        for other in result.edits:
            if other is edit or other.source_file != edit.source_file:
                continue
            if other.action == "cut_at" and other.source_out is None:
                if other.source_in <= edit.source_in:
                    room_before = min(room_before, edit.source_in - other.source_in)
                elif other.source_in >= edit.source_out:
                    room_after = min(room_after, other.source_in - edit.source_out)
                continue
            if not any(other is item for item in ranges):
                continue
            assert other.source_out is not None
            shared = id(other) in eligible_ids
            other_start = other.source_in - (0 if shared else other.padding_before)
            other_end = other.source_out + (0 if shared else other.padding_after)
            divisor = 2 if shared else 1
            if other_end <= edit.source_in:
                room_before = min(room_before, (edit.source_in - other_end) / divisor)
            elif other_start >= edit.source_out:
                room_after = min(room_after, (other_start - edit.source_out) / divisor)
        edit.padding_before = max(Fraction(0), min(before_default, room_before))
        edit.padding_after = max(Fraction(0), min(after_default, room_after))
        edit.padding_source = "client_profile"


def _validate(result: InstructionSet, duration: Fraction | None) -> None:
    default_padding = _DEFAULT_PADDING.get()
    if default_padding is not None:
        _apply_default_padding(result, default_padding, duration)
    valid_ranges: list[EditDecision] = []
    seen: dict[tuple[Fraction, Fraction | None, str, str | None], EditDecision] = {}
    seen_orderings: set[int] = set()
    needs_review = False
    cut_points: list[EditDecision] = []
    for edit in result.edits:
        if edit.validation_status in {"conflict", "invalid"}:
            # Set by the parser: one instruction both keeps and deletes, or a
            # structured row could not be read.
            needs_review = True
            continue
        if edit.interpretation_status == "needs_review" or edit.action == "unknown":
            needs_review = True
        if edit.ordering <= 0 or edit.ordering in seen_orderings:
            edit.validation_status = "invalid_order"
            result.issues.append(f"지시 {edit.ordering}: 순서 번호가 0 이하이거나 중복됩니다.")
            needs_review = True
            continue
        seen_orderings.add(edit.ordering)
        if edit.action == "cut_at":
            if duration is not None and edit.source_in > duration:
                edit.validation_status = "out_of_range"
                result.issues.append(f"지시 {edit.ordering}: 컷 지점이 원본 길이를 초과합니다.")
                needs_review = True
            else:
                edit.validation_status = "valid"
                cut_points.append(edit)
            continue
        if edit.source_out is None:
            edit.validation_status = "needs_review"
            needs_review = True
            continue
        if edit.source_out <= edit.source_in:
            edit.validation_status = "invalid"
            result.issues.append(f"지시 {edit.ordering}: 종료 시각이 시작 시각보다 늦어야 합니다.")
            needs_review = True
            continue
        if edit.padding_before < 0 or edit.padding_after < 0:
            edit.validation_status = "invalid_padding"
            result.issues.append(f"지시 {edit.ordering}: 앞뒤 여유는 음수일 수 없습니다.")
            needs_review = True
            continue
        effective_start = edit.source_in - edit.padding_before
        effective_end = edit.source_out + edit.padding_after
        if effective_start < 0 or (duration is not None and effective_end > duration):
            edit.validation_status = "out_of_range"
            result.issues.append(f"지시 {edit.ordering}: 편집 구간이 원본 길이를 초과하거나 앞뒤 여유가 원본 범위를 벗어납니다.")
            needs_review = True
            continue
        key = (edit.source_in, edit.source_out, edit.action, edit.source_file)
        if key in seen:
            first = seen[key]
            if (first.padding_before, first.padding_after) != (edit.padding_before, edit.padding_after):
                # Same range with different padding: the effective ranges
                # disagree, so neither copy may silently win.
                edit.validation_status = first.validation_status = "overlap"
                result.issues.append(f"지시 {first.ordering}과 {edit.ordering}: 같은 구간의 앞뒤 여유가 서로 달라 겹치는 구간입니다.")
                needs_review = True
                continue
            if edit.preserve:
                # R3: the explicit preservation must survive regardless of
                # which duplicate comes first.
                first.preserve = True
            edit.validation_status = "duplicate"
            result.issues.append(f"지시 {edit.ordering}: 중복 구간입니다.")
            needs_review = True
            continue
        seen[key] = edit
        edit.validation_status = "valid"
        valid_ranges.append(edit)
    ordered = sorted(valid_ranges, key=lambda item: (item.source_file or "", item.source_in, item.source_out or Fraction(0)))

    def effective(edit: EditDecision) -> tuple[Fraction, Fraction]:
        return edit.source_in - edit.padding_before, (edit.source_out or edit.source_in) + edit.padding_after

    # Compare every pair, not only neighbours: one long range can overlap
    # several later ranges.
    for index, previous in enumerate(ordered):
        for current in ordered[index + 1 :]:
            if previous.source_file != current.source_file:
                continue
            previous_start, previous_end = effective(previous)
            current_start, current_end = effective(current)
            if not (current_start < previous_end and previous_start < current_end):
                continue
            needs_review = True
            if {previous.action, current.action} == {"keep", "delete"}:
                # R3: keep/preserve versus delete on the same source time is a
                # contradiction. Block instead of letting either side win.
                previous.validation_status = current.validation_status = "conflict"
                kept = previous if previous.action == "keep" else current
                kind = "보존" if kept.preserve else "유지"
                result.issues.append(
                    f"지시 {previous.ordering}과 {current.ordering}: {kind} 구간과 삭제 구간이 겹쳐 서로 충돌합니다. 검토 전까지 실행을 막습니다."
                )
                continue
            for edit in (previous, current):
                if edit.validation_status != "conflict":
                    edit.validation_status = "overlap"
            result.issues.append(f"지시 {previous.ordering}과 {current.ordering}: 앞뒤 여유를 포함한 구간도 겹치는 구간입니다.")
    for cut in cut_points:
        for kept in ordered:
            if not kept.preserve or kept.action != "keep" or kept.source_file != cut.source_file:
                continue
            start, end = effective(kept)
            if start < cut.source_in < end:
                cut.validation_status = kept.validation_status = "conflict"
                result.issues.append(
                    f"지시 {cut.ordering}: 컷 지점이 보존 지시 {kept.ordering}의 구간 안에 있어 충돌합니다. 검토 전까지 실행을 막습니다."
                )
                needs_review = True
    result.interpretation_status = "needs_review" if needs_review else "interpreted"
    result.validation_status = "needs_review" if needs_review else "valid"


def parse_instructions(
    text: str,
    source_file: str | None = None,
    fps: FrameRate | None = None,
    duration: Fraction | None = None,
    default_padding: tuple[Fraction, Fraction] | None = None,
) -> InstructionSet:
    """Parse JSON, CSV, or conservative line-oriented natural-language instructions.

    ``default_padding`` (before, after) comes from the active client profile
    (R4) and applies only to keep ranges without explicit padding.
    """
    token = _DEFAULT_PADDING.set(
        (Fraction(default_padding[0]), Fraction(default_padding[1])) if default_padding is not None else None
    )
    try:
        return _parse_instructions(text, source_file, fps, duration)
    finally:
        _DEFAULT_PADDING.reset(token)


def _parse_instructions(
    text: str,
    source_file: str | None,
    fps: FrameRate | None,
    duration: Fraction | None,
) -> InstructionSet:
    stripped = text.strip()
    if not stripped:
        raise ValueError("Instruction text is empty")
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON instructions: {exc}") from exc
        return _parse_json(value, text, source_file, fps, duration)
    first_line = next((line for line in stripped.splitlines() if line.strip()), "")
    if "," in first_line and ("source_in" in first_line.casefold() or "start" in first_line.casefold()):
        return _parse_csv(text, source_file, fps, duration)
    return _parse_text(text, source_file, fps, duration)
