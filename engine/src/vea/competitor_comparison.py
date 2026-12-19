"""BETA-04 주요 경쟁 제품 실측 비교의 집계와 비교 보고서 생성.

AMO-16(``vea.comparison_benchmark``)이 PRD의 네 비교 축(시간·반복 설정·한국어·복구)에
대해 제품 합격과 경쟁 우위를 판정한다면, 이 모듈은 같은 증거 규칙과 제품 목록을 그대로
쓰면서 같은 원본·같은 시나리오에서 잰 결과 품질을 경쟁 제품별로 나란히 비교한다.

비교 차원:

- ``time``: 편집 소요 시간(편집자 개입 + 결과를 맞추기 위한 재작업·보완 시간)
- ``cut_accuracy``: 정답 컷 구간 대비 오탐(false positive)·미탐(false negative),
  정밀도·재현율·F1, 명시된 유지 구간 누락
- ``subtitle_quality``: 자막 문자 오류율(CER)과 검사점 시간 오차(프레임)
- ``offline``: 네트워크를 끈 상태에서 끝까지 동작했는지와 외부 전송 감지 여부

이 모듈은 숫자를 만들어 내지 않는다. 증거가 빠졌거나 비교할 수 없는 기록은 제외하고,
같은 원본 짝이 모자라면 ``unmeasured``(미측정)로 남긴다. ``sample`` 명령이 만드는
합성 샘플은 도구 확인용이며 실측값이 아니다. 프로토콜은
``docs/benchmark/beta-04-경쟁-비교-프로토콜.md``에 있다.

실행::

    python -m vea.competitor_comparison validate <기록.json>
    python -m vea.competitor_comparison summarize <기록.json> [--json]
    python -m vea.competitor_comparison report <기록.json> --output <보고서.md|.html|.json> [--format ...]
    python -m vea.competitor_comparison sample [--output <합성샘플.json>]

종료 코드: 0 정상, 2 입력 오류(파일 형식, 스키마, 중복 기록, 기존 보고서 파일 등).
"""

from __future__ import annotations

import argparse
import html
import json
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from .comparison_benchmark import (
    ENVIRONMENT_FIELDS,
    PRODUCT_NAMES,
    TIME_MIN_PAIRS,
    VEA,
    BenchmarkInputError,
    _check_evidence,
    _number,
    write_new_text,
)

INPUT_SCHEMA = "vea-beta04-competitor-comparison"
REPORT_SCHEMA = "vea-beta04-competitor-report"
SCHEMA_VERSION = 1

ADVANTAGE = "advantage"
PARITY = "parity"
DISADVANTAGE = "disadvantage"
MIXED = "mixed"
UNMEASURED = "unmeasured"
OUTCOMES = (ADVANTAGE, PARITY, DISADVANTAGE, MIXED, UNMEASURED)
OUTCOME_LABELS = {
    ADVANTAGE: "우위",
    PARITY: "동등",
    DISADVANTAGE: "열위",
    MIXED: "혼재",
    UNMEASURED: "미측정",
}

# 기준선(Premiere Pro 수동 편집)은 AMO-16과 같이 경쟁 제품이 아니라 기존 작업 흐름이다.
BASELINE_PRODUCTS = ("premiere",)
COMPARED_PRODUCTS = tuple(name for name in PRODUCT_NAMES if name != VEA)

# PRD 4장 출시 판정의 대표 시나리오. 기록마다 하나를 고른다.
SCENARIOS = {
    "monologue_10m": "10분 독백",
    "gameplay_30m": "30분 게임",
    "multitrack_1h": "1시간 다중 트랙",
    "vfr_3h": "3시간 이상 VFR",
    "instruction_conflict": "지시 충돌",
    "revision_rerender": "수정 재출력",
    "other": "기타",
}

DIMENSIONS = ("time", "cut_accuracy", "subtitle_quality", "offline")
DIMENSION_NAMES = {
    "time": "편집 소요 시간",
    "cut_accuracy": "컷 정확도(오탐·미탐)",
    "subtitle_quality": "자막 품질",
    "offline": "로컬 오프라인 동작",
}
# 기록에서 각 차원의 측정값을 담는 객체 이름.
DIMENSION_GROUPS = {
    "time": "time",
    "cut_accuracy": "cuts",
    "subtitle_quality": "subtitles",
    "offline": "offline",
}

# 우위·열위를 판정하는 최소 같은 원본 짝 수. 시간은 AMO-16과 같은 20건을 쓴다.
MIN_PAIRS = {
    "time": TIME_MIN_PAIRS,
    "cut_accuracy": 10,
    "subtitle_quality": 10,
    "offline": 1,
}
# PRD R5: 자막 검사점 시간 오차 허용치(프레임).
SUBTITLE_MAX_TIMING_ERROR_FRAMES = 1.0

TIME_FIELDS = ("editor_intervention_seconds", "machine_wait_seconds", "total_elapsed_seconds", "rework_seconds")
CUT_FIELDS = (
    "reference_cut_ranges",
    "true_positive_cuts",
    "false_positive_cuts",
    "false_negative_cuts",
    "required_keep_ranges_total",
    "required_keep_ranges_missed",
)
SUBTITLE_INTEGER_FIELDS = ("reference_characters", "character_errors", "timing_checkpoints")
OFFLINE_FIELDS = ("network_disabled", "completed", "uploads_detected")


class ComparisonInputError(BenchmarkInputError):
    """비교 기록 파일 자체를 읽거나 해석할 수 없을 때."""


@dataclass
class Run:
    index: int
    product: str
    source_id: str
    scenario: str
    data: dict[str, Any]
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Collected:
    runs: list[Run] = field(default_factory=list)
    excluded_runs: list[dict[str, Any]] = field(default_factory=list)
    excluded_measurements: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 입력 검사


def _check_numbers(group: dict[str, Any], names: Iterable[str], *, integer: bool) -> list[str]:
    reasons = []
    for name in names:
        number = _number(group.get(name))
        if number is None:
            reasons.append(f"측정값 누락 또는 숫자 아님: {name}")
        elif number < 0:
            reasons.append(f"음수 측정값: {name}")
        elif integer and not number.is_integer():
            reasons.append(f"정수여야 하는 측정값: {name}")
    return reasons


def _check_time(group: dict[str, Any]) -> list[str]:
    reasons = _check_numbers(group, TIME_FIELDS, integer=False)
    if reasons:
        return reasons
    if group["editor_intervention_seconds"] > group["total_elapsed_seconds"]:
        reasons.append("편집자 개입 시간이 총 경과 시간보다 큼")
    if group["machine_wait_seconds"] > group["total_elapsed_seconds"]:
        reasons.append("기계 대기 시간이 총 경과 시간보다 큼")
    return reasons


def _check_cuts(group: dict[str, Any]) -> list[str]:
    reasons = _check_numbers(group, CUT_FIELDS, integer=True)
    if reasons:
        return reasons
    if group["true_positive_cuts"] + group["false_negative_cuts"] != group["reference_cut_ranges"]:
        reasons.append("true_positive_cuts + false_negative_cuts가 reference_cut_ranges와 다름")
    if group["required_keep_ranges_missed"] > group["required_keep_ranges_total"]:
        reasons.append("누락 유지 구간 수가 전체 유지 구간 수보다 큼")
    return reasons


def _check_subtitles(group: dict[str, Any]) -> list[str]:
    reasons = _check_numbers(group, SUBTITLE_INTEGER_FIELDS, integer=True)
    reasons += _check_numbers(group, ("max_timing_error_frames",), integer=False)
    if reasons:
        return reasons
    if group["reference_characters"] <= 0:
        reasons.append("정답 자막 문자 수가 0")
    if group["timing_checkpoints"] <= 0:
        reasons.append("시간 검사점 수가 0")
    return reasons


def _check_offline(group: dict[str, Any]) -> list[str]:
    reasons = [f"{name}은 true 또는 false(불리언)여야 함" for name in OFFLINE_FIELDS if not isinstance(group.get(name), bool)]
    if not reasons and group["network_disabled"] is not True:
        reasons.append("네트워크를 끈 상태의 측정이 아니라 오프라인 동작 기록이 아님")
    return reasons


GROUP_CHECKS: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    "time": _check_time,
    "cut_accuracy": _check_cuts,
    "subtitle_quality": _check_subtitles,
    "offline": _check_offline,
}


def _check_document(document: Any) -> list[Any]:
    if not isinstance(document, dict):
        raise ComparisonInputError("비교 기록 최상위는 객체여야 합니다.")
    if document.get("schema") != INPUT_SCHEMA:
        raise ComparisonInputError(f"schema는 {INPUT_SCHEMA!r}이어야 합니다.")
    if document.get("schema_version") != SCHEMA_VERSION:
        raise ComparisonInputError(f"schema_version은 {SCHEMA_VERSION}이어야 합니다.")
    session = document.get("session", {})
    if not isinstance(session, dict):
        raise ComparisonInputError("session은 객체여야 합니다.")
    if "synthetic" in session and not isinstance(session["synthetic"], bool):
        raise ComparisonInputError("session.synthetic은 true 또는 false(불리언)여야 합니다.")
    runs = document.get("runs")
    if not isinstance(runs, list):
        raise ComparisonInputError("runs 배열이 필요합니다.")
    return runs


def collect(document: Any) -> Collected:
    """기록을 검사해 채택·제외로 나눈다. 형식 오류와 중복 기록은 ComparisonInputError."""
    raw_runs = _check_document(document)
    result = Collected()
    seen: dict[tuple[str, str], int] = {}
    for index, raw in enumerate(raw_runs):
        if not isinstance(raw, dict):
            raise ComparisonInputError(f"runs[{index}]는 객체여야 합니다.")
        product = raw.get("product")
        product_key = product.strip().casefold() if isinstance(product, str) else ""
        source_id = raw.get("source_id").strip() if isinstance(raw.get("source_id"), str) else ""
        reasons: list[str] = []
        comparable = raw.get("comparable")
        if not isinstance(comparable, bool):
            reasons.append("comparable은 true 또는 false(불리언)여야 함")
        elif comparable is False:
            note = raw.get("not_comparable_reason")
            reasons.append(
                "비교 불가로 기록됨: " + (note.strip() if isinstance(note, str) and note.strip() else "사유 미기재")
            )
        else:
            reasons.extend(_check_evidence(raw))
            if product_key and product_key not in PRODUCT_NAMES:
                reasons.append(f"알 수 없는 제품: {product}")
            scenario = raw.get("scenario")
            if not isinstance(scenario, str) or scenario.strip() not in SCENARIOS:
                reasons.append(f"scenario는 {', '.join(SCENARIOS)} 중 하나여야 함")
        if reasons:
            result.excluded_runs.append(
                {"index": index, "product": product_key or None, "source_id": source_id or None, "reasons": reasons}
            )
            continue
        key = (product_key, source_id)
        if key in seen:
            raise ComparisonInputError(
                f"runs[{index}]: 같은 제품({product_key})·원본({source_id})의 기록이 runs[{seen[key]}]에 이미 있습니다. "
                "재측정이면 이전 기록에 comparable: false와 사유를 남기세요."
            )
        seen[key] = index
        run = Run(index, product_key, source_id, raw["scenario"].strip(), raw)
        for dimension in DIMENSIONS:
            name = DIMENSION_GROUPS[dimension]
            group = raw.get(name)
            if group is None:
                continue
            group_reasons = (
                [f"{name}은 객체여야 함"] if not isinstance(group, dict) else GROUP_CHECKS[dimension](group)
            )
            if group_reasons:
                result.excluded_measurements.append(
                    {
                        "index": index,
                        "product": product_key,
                        "source_id": source_id,
                        "dimension": dimension,
                        "reasons": group_reasons,
                    }
                )
                continue
            run.groups[dimension] = group
        result.runs.append(run)
    return result


def load_measurements(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ComparisonInputError(f"비교 기록 파일이 없습니다: {Path(path).name}") from error
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ComparisonInputError(f"비교 기록을 읽을 수 없습니다: {type(error).__name__}: {error}") from error


# ---------------------------------------------------------------------------
# 짝 만들기와 차원별 비교


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _median(values: list[float]) -> float | None:
    return _round(statistics.median(values), 3) if values else None


def _pairs(runs: list[Run], competitor: str, reasons: list[str]) -> list[tuple[Run, Run]]:
    """같은 원본·같은 시나리오·같은 환경의 VEA/경쟁 제품 짝."""
    vea_runs = {run.source_id: run for run in runs if run.product == VEA}
    other_runs = {run.source_id: run for run in runs if run.product == competitor}
    pairs = []
    for source_id in sorted(set(vea_runs) & set(other_runs)):
        vea_run, other = vea_runs[source_id], other_runs[source_id]
        if vea_run.scenario != other.scenario:
            reasons.append(f"{source_id}: 시나리오가 달라 비교 불가 ({vea_run.scenario} / {other.scenario})")
            continue
        differing = [
            name
            for name in ENVIRONMENT_FIELDS
            if vea_run.data[name].strip().casefold() != other.data[name].strip().casefold()
        ]
        if differing:
            reasons.append(f"{source_id}: 측정 환경이 달라 비교 불가 ({', '.join(differing)})")
            continue
        pairs.append((vea_run, other))
    return pairs


# 같은 원본 짝이라면 같아야 하는 정답 기준. 다르면 그 짝은 해당 차원에서 뺀다.
REFERENCE_FIELDS = {
    "cut_accuracy": ("reference_cut_ranges", "required_keep_ranges_total"),
    "subtitle_quality": ("reference_characters", "timing_checkpoints"),
}


def _with_dimension(
    pairs: list[tuple[Run, Run]], dimension: str, reasons: list[str]
) -> list[tuple[Run, Run]]:
    """두 기록 모두 이 차원을 쟀고 정답 기준이 같은 짝만 남긴다."""
    usable = []
    for vea_run, other in pairs:
        if dimension not in vea_run.groups or dimension not in other.groups:
            continue
        differing = [
            name
            for name in REFERENCE_FIELDS.get(dimension, ())
            if vea_run.groups[dimension][name] != other.groups[dimension][name]
        ]
        if differing:
            reasons.append(f"{vea_run.source_id}: 정답 기준이 달라 {DIMENSION_NAMES[dimension]} 비교에서 제외 ({', '.join(differing)})")
            continue
        usable.append((vea_run, other))
    return usable


def _not_enough(dimension: str, count: int, reasons: list[str]) -> bool:
    if count < MIN_PAIRS[dimension]:
        reasons.append(f"같은 원본 짝 {count}건 (필요 {MIN_PAIRS[dimension]}건 이상)")
        return True
    return False


def _sign_outcome(vea_better: bool, equal: bool) -> str:
    if equal:
        return PARITY
    return ADVANTAGE if vea_better else DISADVANTAGE


def _vea_keep_missed(pairs: list[tuple[Run, Run]]) -> list[str]:
    return sorted(
        v.source_id
        for v, _ in pairs
        if "cut_accuracy" in v.groups and v.groups["cut_accuracy"]["required_keep_ranges_missed"] > 0
    )


def _compare_time(pairs: list[tuple[Run, Run]], reasons: list[str]) -> dict[str, Any]:
    def effective(run: Run) -> float:
        group = run.groups["time"]
        return group["editor_intervention_seconds"] + group["rework_seconds"]

    usable = []
    for vea_run, other in _with_dimension(pairs, "time", reasons):
        if effective(other) <= 0:
            reasons.append(f"{other.source_id}: 경쟁 제품 편집 소요 시간이 0이라 절감률을 계산할 수 없어 제외")
            continue
        usable.append((vea_run, other))
    reductions = [1 - effective(v) / effective(o) for v, o in usable]
    median_reduction = statistics.median(reductions) if reductions else None
    missed = _vea_keep_missed(usable)
    if _not_enough("time", len(usable), reasons):
        outcome = UNMEASURED
    elif missed:
        outcome = DISADVANTAGE
        reasons.append(f"VEA가 명시된 유지 구간을 누락해 시간 우위를 주장하지 않음: {', '.join(missed)}")
    else:
        outcome = _sign_outcome(median_reduction > 0, median_reduction == 0)

    def medians(side: int) -> dict[str, Any]:
        runs = [pair[side] for pair in usable]
        values = {name: _median([run.groups["time"][name] for run in runs]) for name in TIME_FIELDS}
        values["effective_seconds"] = _median([effective(run) for run in runs])
        return values

    return {
        "outcome": outcome,
        "pairs": len(usable),
        "median_reduction": _round(median_reduction),
        "vea": medians(0),
        "competitor": medians(1),
    }


def _cut_raw(runs: list[Run]) -> dict[str, Any]:
    """반올림하지 않은 합계와 정밀도·재현율·F1. 판정은 이 값으로 한다."""
    totals = {name: sum(int(run.groups["cut_accuracy"][name]) for run in runs) for name in CUT_FIELDS}
    tp, fp, fn = totals["true_positive_cuts"], totals["false_positive_cuts"], totals["false_negative_cuts"]
    # 예측한 컷이 없으면 오탐도 없으므로 정밀도 1로 본다(재현율이 그만큼 낮아진다).
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else None
    f1 = None
    if recall is not None:
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {**totals, "precision": precision, "recall": recall, "f1": f1}


def _cut_display(raw: dict[str, Any]) -> dict[str, Any]:
    return {**raw, **{name: _round(raw[name]) for name in ("precision", "recall", "f1")}}


def _compare_cuts(pairs: list[tuple[Run, Run]], reasons: list[str]) -> dict[str, Any]:
    usable = _with_dimension(pairs, "cut_accuracy", reasons)
    vea = _cut_raw([v for v, _ in usable])
    other = _cut_raw([o for _, o in usable])
    missed = _vea_keep_missed(usable)
    if _not_enough("cut_accuracy", len(usable), reasons):
        outcome = UNMEASURED
    elif vea["reference_cut_ranges"] == 0:
        outcome = UNMEASURED
        reasons.append("짝의 정답 컷 구간 합계가 0이라 정확도를 비교할 수 없음")
    elif missed:
        outcome = DISADVANTAGE
        reasons.append(f"VEA가 명시된 유지 구간을 누락해 컷 우위를 주장하지 않음: {', '.join(missed)}")
    else:
        outcome = _sign_outcome(vea["f1"] > other["f1"], vea["f1"] == other["f1"])
        if outcome != PARITY:
            reasons.append(f"F1 VEA {vea['f1']:.3f} / 경쟁 제품 {other['f1']:.3f}")
    return {"outcome": outcome, "pairs": len(usable), "vea": _cut_display(vea), "competitor": _cut_display(other)}


def _subtitle_raw(runs: list[Run]) -> dict[str, Any]:
    """반올림하지 않은 자막 값. 판정은 이 값으로 한다."""
    timing = [run.groups["subtitle_quality"]["max_timing_error_frames"] for run in runs]
    return {
        "reference_characters": sum(int(run.groups["subtitle_quality"]["reference_characters"]) for run in runs),
        "character_errors": sum(int(run.groups["subtitle_quality"]["character_errors"]) for run in runs),
        "timing_checkpoints": sum(int(run.groups["subtitle_quality"]["timing_checkpoints"]) for run in runs),
        "max_timing_error_frames": max(timing) if timing else None,
        "median_timing_error_frames": statistics.median(timing) if timing else None,
    }


def _subtitle_display(raw: dict[str, Any]) -> dict[str, Any]:
    characters = raw["reference_characters"]
    return {
        "reference_characters": characters,
        "character_errors": raw["character_errors"],
        "character_error_rate": _round(raw["character_errors"] / characters) if characters else None,
        "timing_checkpoints": raw["timing_checkpoints"],
        "max_timing_error_frames": _round(raw["max_timing_error_frames"], 3),
        "median_timing_error_frames": _round(raw["median_timing_error_frames"], 3),
    }


def _cmp(a: float, b: float) -> int:
    """-1은 a가 작고(VEA 오류가 적어 나음), 1은 a가 크다."""
    return (a > b) - (a < b)


def _compare_subtitles(pairs: list[tuple[Run, Run]], reasons: list[str]) -> dict[str, Any]:
    usable = _with_dimension(pairs, "subtitle_quality", reasons)
    vea = _subtitle_raw([v for v, _ in usable])
    other = _subtitle_raw([o for _, o in usable])
    if _not_enough("subtitle_quality", len(usable), reasons):
        outcome = UNMEASURED
    elif vea["max_timing_error_frames"] > SUBTITLE_MAX_TIMING_ERROR_FRAMES:
        outcome = DISADVANTAGE
        reasons.append(
            f"VEA 자막 시간 오차 최대 {vea['max_timing_error_frames']:g}프레임 "
            f"(허용 {SUBTITLE_MAX_TIMING_ERROR_FRAMES:g}프레임)이라 자막 우위를 주장하지 않음"
        )
    else:
        # 오류율은 정수 교차곱으로 비교해 나눗셈·반올림 오차 없이 판정한다.
        cer = _cmp(
            vea["character_errors"] * other["reference_characters"],
            other["character_errors"] * vea["reference_characters"],
        )
        timing = _cmp(vea["max_timing_error_frames"], other["max_timing_error_frames"])
        if cer <= 0 and timing <= 0:
            outcome = PARITY if cer == timing == 0 else ADVANTAGE
        elif cer >= 0 and timing >= 0:
            outcome = DISADVANTAGE
        else:
            outcome = MIXED
            reasons.append("문자 오류율과 시간 오차의 우열이 엇갈림")
    return {
        "outcome": outcome,
        "pairs": len(usable),
        "vea": _subtitle_display(vea),
        "competitor": _subtitle_display(other),
    }


def _offline_status(runs: list[Run]) -> dict[str, Any]:
    completed = sum(1 for run in runs if run.groups["offline"]["completed"])
    uploads = sorted(run.source_id for run in runs if run.groups["offline"]["uploads_detected"])
    if not runs:
        status = None
    else:
        status = completed == len(runs) and not uploads
    return {"runs": len(runs), "completed": completed, "uploads_detected_sources": uploads, "supported": status}


def _compare_offline(pairs: list[tuple[Run, Run]], reasons: list[str]) -> dict[str, Any]:
    usable = _with_dimension(pairs, "offline", reasons)
    vea = _offline_status([v for v, _ in usable])
    other = _offline_status([o for _, o in usable])
    if _not_enough("offline", len(usable), reasons):
        outcome = UNMEASURED
    elif not vea["supported"]:
        outcome = DISADVANTAGE if other["supported"] else PARITY
        reasons.append("VEA가 네트워크 차단 상태에서 끝까지 완료하지 못했거나 외부 전송이 감지됨")
    else:
        outcome = PARITY if other["supported"] else ADVANTAGE
    return {"outcome": outcome, "pairs": len(usable), "vea": vea, "competitor": other}


COMPARATORS: dict[str, Callable[[list[tuple[Run, Run]], list[str]], dict[str, Any]]] = {
    "time": _compare_time,
    "cut_accuracy": _compare_cuts,
    "subtitle_quality": _compare_subtitles,
    "offline": _compare_offline,
}


def _scenario_coverage(runs: list[Run], competitor_pairs: dict[str, list[tuple[Run, Run]]]) -> dict[str, Any]:
    coverage = {}
    for scenario, name in SCENARIOS.items():
        paired = {
            competitor: sum(1 for v, _ in pairs if v.scenario == scenario)
            for competitor, pairs in competitor_pairs.items()
        }
        coverage[scenario] = {
            "name": name,
            "vea_runs": sum(1 for run in runs if run.product == VEA and run.scenario == scenario),
            "pairs": {competitor: count for competitor, count in paired.items() if count},
        }
    return coverage


def evaluate(document: Any) -> dict[str, Any]:
    """비교 기록 문서를 비교 보고서로 바꾼다. 형식 오류는 ComparisonInputError."""
    collected = collect(document)
    runs = collected.runs
    present = sorted({run.product for run in runs if run.product != VEA}, key=COMPARED_PRODUCTS.index)
    competitor_pairs: dict[str, list[tuple[Run, Run]]] = {}
    pair_reasons: dict[str, list[str]] = {}
    for competitor in present:
        pair_reasons[competitor] = []
        competitor_pairs[competitor] = _pairs(runs, competitor, pair_reasons[competitor])

    dimensions: dict[str, Any] = {}
    matrix: dict[str, dict[str, str]] = {competitor: {} for competitor in present}
    session = document.get("session") or {}
    synthetic = session.get("synthetic") is True
    advantages: list[dict[str, str]] = []
    for dimension in DIMENSIONS:
        comparisons = {}
        for competitor in present:
            reasons = list(pair_reasons[competitor])
            comparison = COMPARATORS[dimension](competitor_pairs[competitor], reasons)
            comparison["reasons"] = reasons
            comparisons[competitor] = comparison
            matrix[competitor][dimension] = comparison["outcome"]
            if comparison["outcome"] == ADVANTAGE:
                advantages.append({"dimension": dimension, "competitor": competitor})
        dimensions[dimension] = {
            "name": DIMENSION_NAMES[dimension],
            "min_pairs": MIN_PAIRS[dimension],
            "comparisons": comparisons,
        }

    # 기준선(수동 편집) 대비 우위는 경쟁 우위가 아니므로 따로 둔다. 합성 기록은 주장 근거가 아니다.
    claims = [item for item in advantages if item["competitor"] not in BASELINE_PRODUCTS]
    baseline_advantages = [item for item in advantages if item["competitor"] in BASELINE_PRODUCTS]
    products = {
        name: {
            "name": PRODUCT_NAMES[name],
            "role": "vea" if name == VEA else "baseline" if name in BASELINE_PRODUCTS else "competitor",
            "accepted_runs": sum(1 for run in runs if run.product == name),
        }
        for name in (VEA, *present)
    }
    return {
        "schema": REPORT_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "synthetic": synthetic,
        "session": {
            key: session[key]
            for key in ("linear_issue", "measurement_period", "notes")
            if isinstance(session.get(key), str) and session[key].strip()
        },
        "products": products,
        "dimensions": dimensions,
        "matrix": matrix,
        "claims": [] if synthetic else claims,
        "synthetic_advantages": claims if synthetic else [],
        "baseline_advantages": [] if synthetic else baseline_advantages,
        "scenarios": _scenario_coverage(runs, competitor_pairs),
        "accepted_runs": len(runs),
        "excluded_runs": collected.excluded_runs,
        "excluded_measurements": collected.excluded_measurements,
    }


# ---------------------------------------------------------------------------
# 보고서 출력


def _fmt(value: Any, kind: str = "number") -> str:
    if value is None:
        return "—"
    if kind == "percent":
        return f"{value:.1%}"
    if kind == "bool":
        return "예" if value else "아니오"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _detail_rows(dimension: str, comparison: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(지표, VEA, 경쟁 제품) 행."""
    vea, other = comparison["vea"], comparison["competitor"]
    if dimension == "time":
        rows = [
            ("편집 소요 시간 중앙값(개입+재작업, 초)", "effective_seconds"),
            ("편집자 개입 중앙값(초)", "editor_intervention_seconds"),
            ("재작업·보완 중앙값(초)", "rework_seconds"),
            ("기계 대기 중앙값(초)", "machine_wait_seconds"),
            ("총 경과 중앙값(초)", "total_elapsed_seconds"),
        ]
        result = [(label, _fmt(vea[key]), _fmt(other[key])) for label, key in rows]
        result.append(("절감률 중앙값", _fmt(comparison["median_reduction"], "percent"), ""))
        return result
    if dimension == "cut_accuracy":
        rows = [
            ("정답 컷 구간", "reference_cut_ranges", "number"),
            ("정탐", "true_positive_cuts", "number"),
            ("오탐(잘못 자른 구간)", "false_positive_cuts", "number"),
            ("미탐(놓친 컷)", "false_negative_cuts", "number"),
            ("정밀도", "precision", "percent"),
            ("재현율", "recall", "percent"),
            ("F1", "f1", "percent"),
            ("유지 구간 누락", "required_keep_ranges_missed", "number"),
        ]
        return [(label, _fmt(vea[key], kind), _fmt(other[key], kind)) for label, key, kind in rows]
    if dimension == "subtitle_quality":
        rows = [
            ("정답 문자 수", "reference_characters", "number"),
            ("문자 오류", "character_errors", "number"),
            ("문자 오류율(CER)", "character_error_rate", "percent"),
            ("시간 검사점", "timing_checkpoints", "number"),
            ("시간 오차 최대(프레임)", "max_timing_error_frames", "number"),
            ("시간 오차 중앙값(프레임)", "median_timing_error_frames", "number"),
        ]
        return [(label, _fmt(vea[key], kind), _fmt(other[key], kind)) for label, key, kind in rows]
    return [
        ("오프라인 측정 기록", _fmt(vea["runs"]), _fmt(other["runs"])),
        ("끝까지 완료", _fmt(vea["completed"]), _fmt(other["completed"])),
        (
            "외부 전송 감지 원본",
            ", ".join(vea["uploads_detected_sources"]) or "없음",
            ", ".join(other["uploads_detected_sources"]) or "없음",
        ),
        ("오프라인 동작", _fmt(vea["supported"], "bool"), _fmt(other["supported"], "bool")),
    ]


def _product_label(report: dict[str, Any], name: str) -> str:
    product = report["products"][name]
    return product["name"] + (" (기준선)" if product["role"] == "baseline" else "")


SYNTHETIC_NOTICE = "합성 샘플 데이터입니다. 실제 제품 실측값이 아니며 우위 주장 근거로 쓰지 않습니다."
CLAIM_NOTICE = (
    "우위는 같은 원본·같은 시나리오·같은 환경의 짝이 최소 건수 이상일 때만 판정합니다. "
    "판매 문구는 증거(review_log)를 확인한 우위만 사용합니다."
)


def _claim_lines(report: dict[str, Any]) -> list[str]:
    """주장 가능한 경쟁 우위와 기준선 대비 개선을 사람이 읽는 문장으로."""
    def label(items: list[dict[str, str]]) -> str:
        return ", ".join(f"{DIMENSION_NAMES[c['dimension']]} 대 {PRODUCT_NAMES[c['competitor']]}" for c in items)

    if report["synthetic"]:
        lines = ["주장 가능한 경쟁 우위: 없음 (합성 샘플은 주장 근거가 아님)"]
        if report["synthetic_advantages"]:
            lines.append(f"합성 샘플에서 우위로 계산된 조합(주장 금지): {label(report['synthetic_advantages'])}")
        return lines
    lines = [f"주장 가능한 경쟁 우위: {label(report['claims']) or '없음'}"]
    if report["baseline_advantages"]:
        lines.append(f"기준선 대비 개선(경쟁 우위 아님): {label(report['baseline_advantages'])}")
    return lines


def format_text(report: dict[str, Any]) -> str:
    lines = ["BETA-04 경쟁 제품 비교"]
    if report["synthetic"]:
        lines.append(f"[합성] {SYNTHETIC_NOTICE}")
    lines.append(f"채택 기록 {report['accepted_runs']}건, 제외 기록 {len(report['excluded_runs'])}건, "
                 f"제외 측정값 {len(report['excluded_measurements'])}건")
    if not report["matrix"]:
        lines.append("비교할 경쟁 제품 기록 없음")
    for competitor, outcomes in report["matrix"].items():
        parts = [f"{DIMENSION_NAMES[d]} {OUTCOME_LABELS[o]}" for d, o in outcomes.items()]
        lines.append(f"  대 {_product_label(report, competitor)}: {', '.join(parts)}")
    lines.extend(_claim_lines(report))
    for dimension, result in report["dimensions"].items():
        lines.append("")
        lines.append(f"[{result['name']}] (최소 짝 {result['min_pairs']}건)")
        for competitor, comparison in result["comparisons"].items():
            lines.append(
                f"  대 {_product_label(report, competitor)}: {OUTCOME_LABELS[comparison['outcome']]} "
                f"(짝 {comparison['pairs']}건)"
            )
            lines.extend(f"    - {reason}" for reason in comparison["reasons"])
    for item in report["excluded_runs"]:
        lines.append(f"제외 runs[{item['index']}] ({item['product'] or '제품 미기재'}): {'; '.join(item['reasons'])}")
    for item in report["excluded_measurements"]:
        lines.append(
            f"제외 runs[{item['index']}].{DIMENSION_GROUPS[item['dimension']]} ({item['product']}): "
            f"{'; '.join(item['reasons'])}"
        )
    return "\n".join(lines)


def _md(text: Any) -> str:
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(_md(cell) for cell in header) + " |", "|" + " --- |" * len(header)]
    lines += ["| " + " | ".join(_md(cell) for cell in row) + " |" for row in rows]
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# BETA-04 경쟁 제품 비교 보고서", ""]
    if report["synthetic"]:
        lines += [f"> **합성 샘플:** {SYNTHETIC_NOTICE}", ""]
    for key, label in (("linear_issue", "이슈"), ("measurement_period", "측정 기간"), ("notes", "메모")):
        if key in report["session"]:
            lines.append(f"- {label}: {_md(report['session'][key])}")
    lines += [
        f"- 채택 기록 {report['accepted_runs']}건, 제외 기록 {len(report['excluded_runs'])}건, "
        f"제외 측정값 {len(report['excluded_measurements'])}건",
        "",
        "## 비교표",
        "",
        f"VEA 기준 판정입니다. {CLAIM_NOTICE}",
        "",
    ]
    if report["matrix"]:
        lines += _md_table(
            ["비교 대상", *[DIMENSION_NAMES[d] for d in DIMENSIONS]],
            [
                [_product_label(report, competitor), *[OUTCOME_LABELS[outcomes[d]] for d in DIMENSIONS]]
                for competitor, outcomes in report["matrix"].items()
            ],
        )
    else:
        lines.append("비교할 경쟁 제품 기록이 없습니다.")
    lines += ["", "## 주장 가능한 우위", ""]
    lines += [f"- {_md(line)}" for line in _claim_lines(report)]
    lines += ["", "## 시나리오별 짝", ""]
    lines += _md_table(
        ["시나리오", "VEA 기록", "경쟁 제품별 같은 원본 짝"],
        [
            [
                item["name"],
                str(item["vea_runs"]),
                ", ".join(f"{PRODUCT_NAMES[c]} {n}" for c, n in item["pairs"].items()) or "없음",
            ]
            for item in report["scenarios"].values()
        ],
    )
    for dimension, result in report["dimensions"].items():
        lines += ["", f"## {result['name']}", "", f"최소 같은 원본 짝: {result['min_pairs']}건", ""]
        if not result["comparisons"]:
            lines.append("비교할 경쟁 제품 기록이 없습니다.")
        for competitor, comparison in result["comparisons"].items():
            lines += [
                f"### 대 {_product_label(report, competitor)} — {OUTCOME_LABELS[comparison['outcome']]} "
                f"(짝 {comparison['pairs']}건)",
                "",
            ]
            lines += _md_table(
                ["지표", "VEA", PRODUCT_NAMES[competitor]],
                [list(row) for row in _detail_rows(dimension, comparison)],
            )
            if comparison["reasons"]:
                lines.append("")
                lines += [f"- {_md(reason)}" for reason in comparison["reasons"]]
            lines.append("")
    if report["excluded_runs"] or report["excluded_measurements"]:
        lines += ["", "## 제외된 기록", ""]
        lines += [
            f"- runs[{item['index']}] ({_md(item['product'] or '제품 미기재')}): {_md('; '.join(item['reasons']))}"
            for item in report["excluded_runs"]
        ]
        lines += [
            f"- runs[{item['index']}].{DIMENSION_GROUPS[item['dimension']]} ({_md(item['product'])}): "
            f"{_md('; '.join(item['reasons']))}"
            for item in report["excluded_measurements"]
        ]
    return "\n".join(lines).rstrip() + "\n"


HTML_STYLE = """
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:2rem auto;max-width:72rem;padding:0 1rem;
color:#1f2328;background:#fff;line-height:1.5}
table{border-collapse:collapse;margin:.5rem 0 1rem;width:100%}
th,td{border:1px solid #d0d7de;padding:.35rem .6rem;text-align:left;vertical-align:top}
th{background:#f6f8fa}
.notice{border-left:4px solid #9a6700;background:#fff8c5;padding:.5rem .8rem}
.o-advantage{background:#dafbe1}.o-disadvantage{background:#ffebe9}.o-mixed{background:#fff8c5}
.o-parity{background:#ddf4ff}.o-unmeasured{background:#f6f8fa;color:#57606a}
@media (prefers-color-scheme:dark){body{color:#e6edf3;background:#0d1117}th{background:#161b22}
th,td{border-color:#30363d}.notice{background:#3b2e00}.o-advantage{background:#0f3d1f}
.o-disadvantage{background:#4a1515}.o-mixed{background:#3b2e00}.o-parity{background:#0c2d4a}
.o-unmeasured{background:#161b22;color:#8b949e}}
"""


def _h(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _html_table(header: list[str], rows: list[list[tuple[str, str]]]) -> list[str]:
    """rows의 각 칸은 (텍스트, CSS 클래스)."""
    lines = ["<table>", "<thead><tr>" + "".join(f"<th>{_h(cell)}</th>" for cell in header) + "</tr></thead>", "<tbody>"]
    for row in rows:
        cells = "".join(
            f'<td class="{_h(css)}">{_h(text)}</td>' if css else f"<td>{_h(text)}</td>" for text, css in row
        )
        lines.append(f"<tr>{cells}</tr>")
    lines += ["</tbody>", "</table>"]
    return lines


def render_html(report: dict[str, Any]) -> str:
    """외부 자원·스크립트 없이 열리는 단일 HTML 보고서."""
    body = ["<h1>BETA-04 경쟁 제품 비교 보고서</h1>"]
    if report["synthetic"]:
        body.append(f'<p class="notice"><strong>합성 샘플:</strong> {_h(SYNTHETIC_NOTICE)}</p>')
    meta = [
        f"<li>{_h(label)}: {_h(report['session'][key])}</li>"
        for key, label in (("linear_issue", "이슈"), ("measurement_period", "측정 기간"), ("notes", "메모"))
        if key in report["session"]
    ]
    meta.append(
        f"<li>채택 기록 {report['accepted_runs']}건, 제외 기록 {len(report['excluded_runs'])}건, "
        f"제외 측정값 {len(report['excluded_measurements'])}건</li>"
    )
    body += ["<ul>", *meta, "</ul>", "<h2>비교표</h2>", f"<p>VEA 기준 판정입니다. {_h(CLAIM_NOTICE)}</p>"]
    if report["matrix"]:
        body += _html_table(
            ["비교 대상", *[DIMENSION_NAMES[d] for d in DIMENSIONS]],
            [
                [
                    (_product_label(report, competitor), ""),
                    *[(OUTCOME_LABELS[outcomes[d]], f"o-{outcomes[d]}") for d in DIMENSIONS],
                ]
                for competitor, outcomes in report["matrix"].items()
            ],
        )
    else:
        body.append("<p>비교할 경쟁 제품 기록이 없습니다.</p>")
    body.append("<h2>주장 가능한 우위</h2>")
    body += ["<ul>", *[f"<li>{_h(line)}</li>" for line in _claim_lines(report)], "</ul>"]
    body.append("<h2>시나리오별 짝</h2>")
    body += _html_table(
        ["시나리오", "VEA 기록", "경쟁 제품별 같은 원본 짝"],
        [
            [
                (item["name"], ""),
                (str(item["vea_runs"]), ""),
                (", ".join(f"{PRODUCT_NAMES[c]} {n}" for c, n in item["pairs"].items()) or "없음", ""),
            ]
            for item in report["scenarios"].values()
        ],
    )
    for dimension, result in report["dimensions"].items():
        body += [f"<h2>{_h(result['name'])}</h2>", f"<p>최소 같은 원본 짝: {result['min_pairs']}건</p>"]
        for competitor, comparison in result["comparisons"].items():
            outcome = comparison["outcome"]
            body.append(
                f"<h3>대 {_h(_product_label(report, competitor))} — "
                f'<span class="o-{_h(outcome)}">{_h(OUTCOME_LABELS[outcome])}</span> (짝 {comparison["pairs"]}건)</h3>'
            )
            body += _html_table(
                ["지표", "VEA", PRODUCT_NAMES[competitor]],
                [[(a, ""), (b, ""), (c, "")] for a, b, c in _detail_rows(dimension, comparison)],
            )
            if comparison["reasons"]:
                body += ["<ul>", *[f"<li>{_h(reason)}</li>" for reason in comparison["reasons"]], "</ul>"]
    if report["excluded_runs"] or report["excluded_measurements"]:
        body += ["<h2>제외된 기록</h2>", "<ul>"]
        body += [
            f"<li>runs[{item['index']}] ({_h(item['product'] or '제품 미기재')}): {_h('; '.join(item['reasons']))}</li>"
            for item in report["excluded_runs"]
        ]
        body += [
            f"<li>runs[{item['index']}].{_h(DIMENSION_GROUPS[item['dimension']])} ({_h(item['product'])}): "
            f"{_h('; '.join(item['reasons']))}</li>"
            for item in report["excluded_measurements"]
        ]
        body.append("</ul>")
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="ko">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
            "<title>BETA-04 경쟁 제품 비교 보고서</title>",
            f"<style>{HTML_STYLE.strip()}</style>",
            "</head>",
            "<body>",
            *body,
            "</body>",
            "</html>",
            "",
        ]
    )


RENDERERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "markdown": render_markdown,
    "html": render_html,
    "json": lambda report: json.dumps(report, ensure_ascii=False, indent=2) + "\n",
}
SUFFIX_FORMATS = {".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html", ".json": "json"}


# ---------------------------------------------------------------------------
# 합성 샘플


def synthetic_sample() -> dict[str, Any]:
    """도구 확인용 합성 기록. 모든 값은 가공한 수치이며 실제 제품 실측값이 아니다.

    결과에 우위·동등·열위·혼재·미측정과 제외 사유가 모두 나오도록 값을 고른다.
    """
    scenarios = [name for name in SCENARIOS if name != "other"]
    runs: list[dict[str, Any]] = []

    def run(product: str, index: int, **groups: Any) -> dict[str, Any]:
        record = {
            "product": product,
            "product_version": "synthetic-0.0",
            "machine_id": "synthetic-bench-01",
            "os": "synthetic-os",
            "gpu": "none (CPU)",
            "storage": "internal-nvme",
            "codec": "synthetic-h264-1080p30",
            "settings": {"preset": "synthetic"},
            "source_id": f"synthetic-{index:02d}",
            "review_log": f"synthetic-review-{product}-{index:02d}",
            "scenario": scenarios[index % len(scenarios)],
            "comparable": True,
        }
        record.update(groups)
        return record

    def time_group(intervention: float, rework: float) -> dict[str, float]:
        return {
            "editor_intervention_seconds": intervention,
            "machine_wait_seconds": 120,
            "total_elapsed_seconds": intervention + rework + 120,
            "rework_seconds": rework,
        }

    def cuts(tp: int, fp: int, fn: int, missed: int = 0) -> dict[str, int]:
        return {
            "reference_cut_ranges": tp + fn,
            "true_positive_cuts": tp,
            "false_positive_cuts": fp,
            "false_negative_cuts": fn,
            "required_keep_ranges_total": 4,
            "required_keep_ranges_missed": missed,
        }

    def subtitles(errors: int, timing: float) -> dict[str, Any]:
        return {
            "reference_characters": 2000,
            "character_errors": errors,
            "timing_checkpoints": 12,
            "max_timing_error_frames": timing,
        }

    def offline(completed: bool, uploads: bool = False) -> dict[str, bool]:
        return {"network_disabled": True, "completed": completed, "uploads_detected": uploads}

    for index in range(24):
        runs.append(
            run("vea", index, time=time_group(600, 60), cuts=cuts(18, 2, 2),
                subtitles=subtitles(40, 0.5), offline=offline(True))
        )
        runs.append(run("premiere", index, time=time_group(1800, 0), cuts=cuts(19, 1, 1), offline=offline(True)))
        runs.append(
            run("firecut", index, time=time_group(900, 240), cuts=cuts(15, 5, 5),
                subtitles=subtitles(40, 0.5), offline=offline(False))
        )
        runs.append(run("vrew", index, subtitles=subtitles(30, 2.0), offline=offline(True, uploads=index == 0)))
        if index < 6:
            runs.append(run("recut", index, time=time_group(700, 0)))
    runs.append(
        run(
            "cutback",
            0,
            comparable=False,
            not_comparable_reason="합성 예: 측정 OS를 지원하지 않음",
        )
    )
    runs.append(run("makemyclip", 1, time={"editor_intervention_seconds": "느림"}))
    return {
        "schema": INPUT_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "session": {
            "linear_issue": "AMO-46",
            "measurement_period": "synthetic",
            "notes": "합성 샘플. 실제 제품 실측값이 아님.",
            "synthetic": True,
        },
        "runs": runs,
    }


# ---------------------------------------------------------------------------
# 명령행


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m vea.competitor_comparison",
        description="BETA-04 경쟁 제품 비교 기록 검사, 집계와 Markdown·HTML·JSON 보고서 생성",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    child = sub.add_parser("validate", help="기록 형식 검사와 제외될 기록·측정값 표시")
    child.add_argument("measurements", help="비교 기록 JSON")
    child = sub.add_parser("summarize", help="비교 결과를 터미널에 출력")
    child.add_argument("measurements", help="비교 기록 JSON")
    child.add_argument("--json", action="store_true", help="보고서를 JSON으로 출력")
    child = sub.add_parser("report", help="보고서 파일 생성 (기존 파일은 덮어쓰지 않음)")
    child.add_argument("measurements", help="비교 기록 JSON")
    child.add_argument("--output", required=True, help="보고서 경로 (.md, .html, .json)")
    child.add_argument("--format", choices=tuple(RENDERERS), help="보고서 형식 (기본: 확장자로 판단)")
    child = sub.add_parser("sample", help="도구 확인용 합성 기록 생성 (실측값 아님)")
    child.add_argument("--output", help="합성 기록 JSON 저장 경로 (기존 파일은 덮어쓰지 않음, 기본: 표준 출력)")
    args = parser.parse_args(argv)

    try:
        if args.action == "sample":
            text = json.dumps(synthetic_sample(), ensure_ascii=False, indent=2) + "\n"
            if args.output:
                write_new_text(Path(args.output), text, prefix=".beta04-")
                print(f"합성 기록을 만들었습니다: {Path(args.output).name}")
            else:
                sys.stdout.write(text)
            return 0
        report = evaluate(load_measurements(args.measurements))
        if args.action == "validate":
            print(
                f"비교 기록 형식: 정상 (채택 {report['accepted_runs']}건, 제외될 기록 {len(report['excluded_runs'])}건, "
                f"제외될 측정값 {len(report['excluded_measurements'])}건)"
            )
            for item in report["excluded_runs"]:
                print(f"- runs[{item['index']}]: {'; '.join(item['reasons'])}")
            for item in report["excluded_measurements"]:
                print(f"- runs[{item['index']}].{DIMENSION_GROUPS[item['dimension']]}: {'; '.join(item['reasons'])}")
            return 0
        if args.action == "summarize":
            print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_text(report))
            return 0
        output = Path(args.output)
        output_format = args.format or SUFFIX_FORMATS.get(output.suffix.casefold())
        if output_format is None:
            raise ComparisonInputError("보고서 형식을 확장자(.md, .html, .json)나 --format으로 지정하세요.")
        write_new_text(output, RENDERERS[output_format](report), prefix=".beta04-")
        print(f"보고서를 만들었습니다: {output.name} ({output_format})")
        return 0
    except BenchmarkInputError as error:
        print(f"입력 오류: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
