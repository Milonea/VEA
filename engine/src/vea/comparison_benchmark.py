"""AMO-16 비교 실측 기록의 집계와 합격 판정.

실측 기록(JSON)을 읽어 네 비교 축(시간, 반복 설정, 한국어, 복구)에 대해 두 판정을
따로 산출한다.

- 제품 합격(Product Acceptance): VEA 자체의 품질·생산성 목표 충족 여부. VEA 자체
  기준과 기준선(시간 축의 Premiere Pro 수동 편집) 대비 절감률만 본다.
- 경쟁 우위(Competitive Advantage): 특정 경쟁 제품 대비 우위를 주장할 수 있는지.
  경쟁 제품 실측이 모자라거나 특정 경쟁 제품보다 느려도 제품 합격은 막지 않는다.

보고서의 ``verdict``는 이전 방식(두 판정을 합친 종합 판정)으로 호환을 위해 남긴다. 이 모듈은 숫자를 만들어 내지 않는다. 증거가
빠졌거나 비교할 수 없는 기록은 제외하고, 표본이 모자라면 ``unmeasured``(미측정)로
남긴다. 프로토콜은 ``docs/benchmark/amo-16-비교-실측-프로토콜.md``에 있다.

실행::

    python -m vea.comparison_benchmark validate <기록.json>
    python -m vea.comparison_benchmark summarize <기록.json> [--json] [--output 보고서.json]
        [--gate product|competitive|combined]

종료 코드는 ``--gate``로 고른 판정을 따른다(기본 ``product``, 제품 합격):
0 합격, 1 불합격 있음, 2 입력 오류, 3 불합격은 없지만 미측정 있음.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

INPUT_SCHEMA = "vea-amo16-comparison-benchmark"
REPORT_SCHEMA = "vea-amo16-comparison-report"
SCHEMA_VERSION = 1

PASS = "pass"
FAIL = "fail"
UNMEASURED = "unmeasured"

VEA = "vea"
PRODUCT_NAMES = {
    VEA: "VEA",
    "premiere": "Premiere Pro (수동 편집)",
    "firecut": "FireCut",
    "recut": "Recut",
    "cutback": "Cutback Premiere Assistant",
    "vrew": "Vrew",
    "makemyclip": "MakeMyClip",
}

AXES = ("time", "repeat_setup", "korean", "recovery")
AXIS_NAMES = {
    "time": "시간",
    "repeat_setup": "반복 설정",
    "korean": "한국어",
    "recovery": "복구",
}
AXIS_COMPETITORS = {
    "time": ("premiere", "firecut", "recut"),
    "repeat_setup": ("cutback", "firecut"),
    "korean": ("cutback", "vrew"),
    "recovery": ("makemyclip", "recut"),
}

# 제품 합격 판정에 쓰는 기준선 비교. 경쟁 제품이 아니라 VEA가 대체하려는 기존 작업
# 흐름(Premiere Pro 수동 편집)이며, 시간 축의 생산성 목표(개입 시간 50% 절감)를 잰다.
# 여기에 없는 비교는 모두 경쟁 우위 판정에만 쓴다.
BASELINE_COMPARISONS = {"time": ("premiere",)}

PRODUCT_GATE = "product"
COMPETITIVE_GATE = "competitive"
COMBINED_GATE = "combined"
GATES = (PRODUCT_GATE, COMPETITIVE_GATE, COMBINED_GATE)

# 합격 기준 (AMO-16)
TIME_MIN_PAIRS = 20
TIME_MIN_MEDIAN_REDUCTION = 0.5
REPEAT_MIN_RUNS = 10
REPEAT_MAX_MEDIAN_SECONDS = 60.0
REPEAT_MIN_SOURCE_ORDER = 2
KOREAN_MIN_TERM_OCCURRENCES = 100
KOREAN_MIN_ERROR_REDUCTION = 0.3
RECOVERY_MIN_SOURCE_SECONDS = 3 * 60 * 60
RECOVERY_INTERRUPTION_TOLERANCE_SECONDS = 5.0
R6_INTEGRITY_CHECKS = ("checkpoint_verified", "artifact_hashes_verified", "source_unchanged")

EVIDENCE_FIELDS = (
    "product",
    "product_version",
    "machine_id",
    "os",
    "gpu",
    "storage",
    "codec",
    "settings",
    "source_id",
    "review_log",
)
# 같은 원본 짝은 이 네 값이 모두 같아야 같은 환경으로 본다 (장비·OS·GPU·저장장치).
ENVIRONMENT_FIELDS = ("machine_id", "os", "gpu", "storage")

AXIS_METRICS = {
    "time": (
        "editor_intervention_seconds",
        "machine_wait_seconds",
        "total_elapsed_seconds",
        "required_keep_ranges_total",
        "required_keep_ranges_missed",
    ),
    "repeat_setup": ("channel_id", "source_order", "setup_seconds"),
    "korean": (
        "term_set_id",
        "term_occurrences",
        "baseline_term_errors",
        "glossary_term_errors",
        "baseline_general_errors",
        "glossary_general_errors",
    ),
    "recovery": (
        "source_duration_seconds",
        "interrupted_at_seconds",
        "recovery_seconds",
        "reprocessed_seconds",
    ),
}
STRING_METRICS = {"channel_id", "term_set_id"}
INTEGER_METRICS = {
    "required_keep_ranges_total",
    "required_keep_ranges_missed",
    "source_order",
    "term_occurrences",
    "baseline_term_errors",
    "glossary_term_errors",
    "baseline_general_errors",
    "glossary_general_errors",
}


class BenchmarkInputError(ValueError):
    """실측 기록 파일 자체를 읽거나 해석할 수 없을 때."""


@dataclass
class Run:
    axis: str
    index: int
    product: str
    source_id: str
    data: dict[str, Any]


@dataclass
class AxisRuns:
    accepted: list[Run] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 입력 검사


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (dict, list)):
        return not value
    return False


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _check_metrics(axis: str, run: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    for name in AXIS_METRICS[axis]:
        value = run.get(name)
        if name in STRING_METRICS:
            if _is_blank(value) or not isinstance(value, str):
                reasons.append(f"측정값 누락: {name}")
            continue
        number = _number(value)
        if number is None:
            reasons.append(f"측정값 누락 또는 숫자 아님: {name}")
        elif number < 0:
            reasons.append(f"음수 측정값: {name}")
        elif name in INTEGER_METRICS and not float(number).is_integer():
            reasons.append(f"정수여야 하는 측정값: {name}")
    if reasons:
        return reasons

    if axis == "time":
        if run["required_keep_ranges_missed"] > run["required_keep_ranges_total"]:
            reasons.append("누락 유지 구간 수가 전체 유지 구간 수보다 큼")
        if run["editor_intervention_seconds"] > run["total_elapsed_seconds"]:
            reasons.append("편집자 개입 시간이 총 경과 시간보다 큼")
        if run["machine_wait_seconds"] > run["total_elapsed_seconds"]:
            reasons.append("기계 대기 시간이 총 경과 시간보다 큼")
    elif axis == "korean":
        if run["term_occurrences"] <= 0:
            reasons.append("정답 용어 출현 횟수가 0")
        for name in ("baseline_term_errors", "glossary_term_errors"):
            if run[name] > run["term_occurrences"]:
                reasons.append(f"{name}가 정답 용어 출현 횟수보다 큼")
    elif axis == "recovery":
        if run["interrupted_at_seconds"] > run["source_duration_seconds"]:
            reasons.append("중단 지점이 원본 길이보다 뒤")
        if run["reprocessed_seconds"] > run["source_duration_seconds"]:
            reasons.append("재처리 구간이 원본 길이보다 김")
    return reasons


def _check_r6(run: dict[str, Any]) -> list[str]:
    integrity = run.get("r6_integrity")
    if not isinstance(integrity, dict):
        return ["R6 무결성 기록 누락: r6_integrity"]
    reasons = []
    for check in R6_INTEGRITY_CHECKS:
        if not isinstance(integrity.get(check), bool):
            reasons.append(f"R6 무결성 기록 누락: r6_integrity.{check}")
    return reasons


def _check_evidence(run: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    for name in EVIDENCE_FIELDS:
        value = run.get(name)
        if _is_blank(value):
            reasons.append(f"증거 누락: {name}")
        elif name == "settings":
            if not isinstance(value, dict):
                reasons.append("증거 형식 오류: settings는 비어 있지 않은 객체여야 함")
        elif not isinstance(value, str):
            reasons.append(f"증거 형식 오류: {name}은 문자열이어야 함")
    reason = run.get("not_comparable_reason")
    if reason is not None and not isinstance(reason, str):
        reasons.append("증거 형식 오류: not_comparable_reason은 문자열이어야 함")
    return reasons


def _collect_axis(axis: str, raw: Any) -> AxisRuns:
    if raw is None:
        return AxisRuns()
    if not isinstance(raw, dict):
        raise BenchmarkInputError(f"axes.{axis}는 객체여야 합니다.")
    runs = raw.get("runs", [])
    if not isinstance(runs, list):
        raise BenchmarkInputError(f"axes.{axis}.runs는 배열이어야 합니다.")
    allowed = {VEA, *AXIS_COMPETITORS[axis]}
    result = AxisRuns()
    seen: dict[tuple[str, str], int] = {}
    for index, run in enumerate(runs):
        if not isinstance(run, dict):
            raise BenchmarkInputError(f"axes.{axis}.runs[{index}]는 객체여야 합니다.")
        product = run.get("product")
        product_key = product.strip().casefold() if isinstance(product, str) else ""
        reasons: list[str] = []
        comparable = run.get("comparable")
        if not isinstance(comparable, bool):
            reasons.append("comparable은 true 또는 false(불리언)여야 함")
        elif comparable is False:
            reason = run.get("not_comparable_reason")
            reasons.append(
                "비교 불가로 기록됨: " + (reason.strip() if isinstance(reason, str) and reason.strip() else "사유 미기재")
            )
        else:
            reasons.extend(_check_evidence(run))
            if product_key and product_key not in allowed:
                reasons.append(f"이 축의 비교 대상이 아닌 제품: {product}")
            if not reasons:
                reasons.extend(_check_metrics(axis, run))
            if not reasons and axis == "recovery" and product_key == VEA:
                reasons.extend(_check_r6(run))
        source_id = run.get("source_id") if isinstance(run.get("source_id"), str) else ""
        if reasons:
            result.excluded.append(
                {"index": index, "product": product_key or None, "source_id": source_id or None, "reasons": reasons}
            )
            continue
        key = (product_key, source_id.strip())
        if key in seen:
            raise BenchmarkInputError(
                f"axes.{axis}.runs[{index}]: 같은 제품({product_key})·원본({source_id})의 기록이 "
                f"runs[{seen[key]}]에 이미 있습니다. 재측정이면 이전 기록에 comparable: false와 사유를 남기세요."
            )
        seen[key] = index
        result.accepted.append(Run(axis, index, product_key, source_id.strip(), run))
    return result


def load_measurements(path: str | Path) -> dict[str, Any]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise BenchmarkInputError(f"실측 기록 파일이 없습니다: {Path(path).name}") from error
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BenchmarkInputError(f"실측 기록을 읽을 수 없습니다: {type(error).__name__}: {error}") from error
    return document


def _check_document(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise BenchmarkInputError("실측 기록 최상위는 객체여야 합니다.")
    if document.get("schema") != INPUT_SCHEMA:
        raise BenchmarkInputError(f"schema는 {INPUT_SCHEMA!r}이어야 합니다.")
    if document.get("schema_version") != SCHEMA_VERSION:
        raise BenchmarkInputError(f"schema_version은 {SCHEMA_VERSION}이어야 합니다.")
    axes = document.get("axes")
    if not isinstance(axes, dict):
        raise BenchmarkInputError("axes 객체가 필요합니다.")
    unknown = sorted(set(axes) - set(AXES))
    if unknown:
        raise BenchmarkInputError(f"알 수 없는 비교 축: {', '.join(unknown)}")
    return axes


# ---------------------------------------------------------------------------
# 축별 판정


def _by_product(runs: Iterable[Run]) -> dict[str, dict[str, Run]]:
    grouped: dict[str, dict[str, Run]] = {}
    for run in runs:
        grouped.setdefault(run.product, {})[run.source_id] = run
    return grouped


def _environment(run: Run) -> tuple[str, ...]:
    return tuple(run.data[name].strip().casefold() for name in ENVIRONMENT_FIELDS)


def _pairs(grouped: dict[Any, dict[Any, Run]], competitor: str, reasons: list[str]) -> list[tuple[Run, Run]]:
    """같은 원본(키)·같은 환경의 VEA/경쟁 제품 짝. 환경이 다른 짝은 사유와 함께 뺀다."""
    vea_runs = grouped.get(VEA, {})
    competitor_runs = grouped.get(competitor, {})
    pairs: list[tuple[Run, Run]] = []
    for key in sorted(set(vea_runs) & set(competitor_runs)):
        vea_run, other = vea_runs[key], competitor_runs[key]
        differing = [
            name for name in ENVIRONMENT_FIELDS
            if vea_run.data[name].strip().casefold() != other.data[name].strip().casefold()
        ]
        if differing:
            reasons.append(f"{vea_run.source_id}: 측정 환경이 달라 비교 불가 ({', '.join(differing)})")
            continue
        pairs.append((vea_run, other))
    return pairs


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _combine(verdicts: Iterable[str]) -> str:
    verdicts = list(verdicts)
    if not verdicts:
        return UNMEASURED
    if FAIL in verdicts:
        return FAIL
    if all(verdict == PASS for verdict in verdicts):
        return PASS
    return UNMEASURED


def _evaluate_time(runs: AxisRuns) -> dict[str, Any]:
    grouped = _by_product(runs.accepted)
    vea_runs = list(grouped.get(VEA, {}).values())
    missed_sources = sorted(run.source_id for run in vea_runs if run.data["required_keep_ranges_missed"])
    total_missed = sum(int(run.data["required_keep_ranges_missed"]) for run in vea_runs)
    vea_reasons: list[str] = []
    if not vea_runs:
        vea_verdict = UNMEASURED
        vea_reasons.append("VEA 시간 기록 없음")
    elif total_missed:
        vea_verdict = FAIL
        vea_reasons.append(f"명시된 유지 구간 {total_missed}건 누락 (허용 0건): {', '.join(missed_sources)}")
    else:
        vea_verdict = PASS
    comparisons: dict[str, Any] = {}
    for competitor in AXIS_COMPETITORS["time"]:
        reasons: list[str] = []
        pairs = _pairs(grouped, competitor, reasons)
        usable: list[tuple[Run, Run]] = []
        for vea_run, other in pairs:
            if other.data["editor_intervention_seconds"] <= 0:
                reasons.append(f"{other.source_id}: 기존 개입 시간이 0이라 절감률을 계산할 수 없어 제외")
                continue
            usable.append((vea_run, other))
        reductions = [
            1 - vea_run.data["editor_intervention_seconds"] / other.data["editor_intervention_seconds"]
            for vea_run, other in usable
        ]
        missed = sum(int(vea_run.data["required_keep_ranges_missed"]) for vea_run, _ in usable)
        median_reduction = statistics.median(reductions) if reductions else None
        if vea_verdict == FAIL:
            verdict = FAIL
            reasons.append("VEA가 명시된 유지 구간을 누락해 절감률과 관계없이 불합격")
        elif len(usable) < TIME_MIN_PAIRS:
            verdict = UNMEASURED
            reasons.append(f"같은 원본 짝 {len(usable)}건 (필요 {TIME_MIN_PAIRS}건 이상)")
        elif median_reduction >= TIME_MIN_MEDIAN_REDUCTION:
            verdict = PASS
        else:
            verdict = FAIL
            reasons.append(
                f"절감률 중앙값 {median_reduction:.1%} (기준 {TIME_MIN_MEDIAN_REDUCTION:.0%} 이상)"
            )
        comparisons[competitor] = {
            "verdict": verdict,
            "advantage": None if verdict == UNMEASURED else verdict == PASS,
            "pairs": len(usable),
            "median_reduction": _round(median_reduction),
            "vea_keep_ranges_missed": missed,
            "median_vea_intervention_seconds": _median([v.data["editor_intervention_seconds"] for v, _ in usable]),
            "median_competitor_intervention_seconds": _median(
                [o.data["editor_intervention_seconds"] for _, o in usable]
            ),
            "median_vea_machine_wait_seconds": _median([v.data["machine_wait_seconds"] for v, _ in usable]),
            "median_vea_total_elapsed_seconds": _median([v.data["total_elapsed_seconds"] for v, _ in usable]),
            "median_competitor_machine_wait_seconds": _median([o.data["machine_wait_seconds"] for _, o in usable]),
            "median_competitor_total_elapsed_seconds": _median(
                [o.data["total_elapsed_seconds"] for _, o in usable]
            ),
            "reasons": reasons,
        }
    return {
        "vea": {
            "verdict": vea_verdict,
            "runs": len(vea_runs),
            "required_keep_ranges_missed": total_missed,
            "reasons": vea_reasons,
        },
        "comparisons": comparisons,
    }


def _median(values: list[float]) -> float | None:
    return _round(statistics.median(values), 3) if values else None


def _evaluate_repeat_setup(runs: AxisRuns) -> dict[str, Any]:
    counted: list[Run] = []
    for run in runs.accepted:
        if run.data["source_order"] < REPEAT_MIN_SOURCE_ORDER:
            runs.excluded.append(
                {
                    "index": run.index,
                    "product": run.product,
                    "source_id": run.source_id,
                    "reasons": [f"채널의 {int(run.data['source_order'])}번째 원본이라 반복 설정 표본이 아님"],
                }
            )
            continue
        counted.append(run)
    runs.accepted = counted
    grouped = _by_product(counted)

    vea_runs = list(grouped.get(VEA, {}).values())
    vea_reasons: list[str] = []
    channels = sorted({run.data["channel_id"] for run in vea_runs})
    vea_median = statistics.median([run.data["setup_seconds"] for run in vea_runs]) if vea_runs else None
    if len(vea_runs) < REPEAT_MIN_RUNS:
        vea_verdict = UNMEASURED
        vea_reasons.append(f"VEA 두 번째 이후 원본 {len(vea_runs)}건 (필요 {REPEAT_MIN_RUNS}건 이상)")
    elif len(channels) != 1:
        vea_verdict = UNMEASURED
        vea_reasons.append(f"VEA 기록의 채널이 하나가 아님: {', '.join(channels)}")
    elif vea_median <= REPEAT_MAX_MEDIAN_SECONDS:
        vea_verdict = PASS
    else:
        vea_verdict = FAIL
        vea_reasons.append(f"설정 시간 중앙값 {vea_median:.1f}초 (기준 {REPEAT_MAX_MEDIAN_SECONDS:.0f}초 이내)")

    comparisons: dict[str, Any] = {}
    for competitor in AXIS_COMPETITORS["repeat_setup"]:
        reasons: list[str] = []
        pairs = _pairs(grouped, competitor, reasons)
        mismatched = [vea_run.source_id for vea_run, other in pairs if vea_run.data["channel_id"] != other.data["channel_id"]]
        pairs = [(v, o) for v, o in pairs if v.data["channel_id"] == o.data["channel_id"]]
        if mismatched:
            reasons.append(f"채널이 다른 원본 짝 제외: {', '.join(mismatched)}")
        vea_paired = _median([v.data["setup_seconds"] for v, _ in pairs])
        other_paired = _median([o.data["setup_seconds"] for _, o in pairs])
        if vea_verdict == FAIL:
            verdict = FAIL
            reasons.append("VEA 자체 기준(중앙값 60초 이내) 불합격")
        elif vea_verdict == UNMEASURED or len(pairs) < REPEAT_MIN_RUNS:
            verdict = UNMEASURED
            if len(pairs) < REPEAT_MIN_RUNS:
                reasons.append(f"같은 원본 짝 {len(pairs)}건 (필요 {REPEAT_MIN_RUNS}건 이상)")
        elif vea_paired < other_paired:
            verdict = PASS
        else:
            verdict = FAIL
            reasons.append(f"VEA 중앙값 {vea_paired}초가 경쟁 제품 {other_paired}초보다 짧지 않음")
        comparisons[competitor] = {
            "verdict": verdict,
            "advantage": None if verdict == UNMEASURED else verdict == PASS,
            "pairs": len(pairs),
            "median_vea_setup_seconds": vea_paired,
            "median_competitor_setup_seconds": other_paired,
            "reasons": reasons,
        }
    return {
        "vea": {
            "verdict": vea_verdict,
            "runs": len(vea_runs),
            "channel_ids": channels,
            "median_setup_seconds": _round(vea_median, 3),
            "reasons": vea_reasons,
        },
        "comparisons": comparisons,
    }


def _korean_totals(runs: list[Run]) -> dict[str, Any]:
    occurrences = sum(int(run.data["term_occurrences"]) for run in runs)
    baseline = sum(int(run.data["baseline_term_errors"]) for run in runs)
    glossary = sum(int(run.data["glossary_term_errors"]) for run in runs)
    general_increase = sum(
        max(0, int(run.data["glossary_general_errors"]) - int(run.data["baseline_general_errors"])) for run in runs
    )
    reduction = None if baseline == 0 else (baseline - glossary) / baseline
    return {
        "runs": len(runs),
        "term_occurrences": occurrences,
        "baseline_term_errors": baseline,
        "glossary_term_errors": glossary,
        "error_reduction": _round(reduction),
        "general_miscorrection_increase": general_increase,
    }


def _korean_verdict(totals: dict[str, Any]) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if totals["runs"] == 0:
        return UNMEASURED, ["기록 없음"]
    if totals["term_occurrences"] < KOREAN_MIN_TERM_OCCURRENCES:
        return UNMEASURED, [
            f"정답 용어 출현 {totals['term_occurrences']}회 (필요 {KOREAN_MIN_TERM_OCCURRENCES}회 이상)"
        ]
    if totals["general_miscorrection_increase"]:
        reasons.append(f"일반어 오교정 {totals['general_miscorrection_increase']}건 증가 (허용 0건)")
    if totals["baseline_term_errors"] == 0:
        if totals["glossary_term_errors"]:
            reasons.append(f"기본 오류 0건에서 용어집 적용 후 {totals['glossary_term_errors']}건 발생 (무오류 유지 필요)")
    elif totals["error_reduction"] < KOREAN_MIN_ERROR_REDUCTION:
        reasons.append(
            f"오인식 감소율 {totals['error_reduction']:.1%} (기준 {KOREAN_MIN_ERROR_REDUCTION:.0%} 이상)"
        )
    return (FAIL if reasons else PASS), reasons


def _evaluate_korean(runs: AxisRuns) -> dict[str, Any]:
    grouped: dict[str, dict[tuple[str, str], Run]] = {}
    for run in runs.accepted:
        grouped.setdefault(run.product, {})[(run.source_id, run.data["term_set_id"])] = run
    vea_all = list(grouped.get(VEA, {}).values())
    vea_totals = _korean_totals(vea_all)
    vea_verdict, vea_reasons = _korean_verdict(vea_totals)

    comparisons: dict[str, Any] = {}
    for competitor in AXIS_COMPETITORS["korean"]:
        reasons: list[str] = []
        pairs = []
        for vea_run, other in _pairs(grouped, competitor, reasons):
            if vea_run.data["term_occurrences"] != other.data["term_occurrences"]:
                reasons.append(
                    f"{vea_run.source_id}·{vea_run.data['term_set_id']}: 정답 용어 출현 수 불일치 "
                    f"(VEA {int(vea_run.data['term_occurrences'])}회 / 경쟁 제품 "
                    f"{int(other.data['term_occurrences'])}회)로 비교 불가"
                )
                continue
            pairs.append((vea_run, other))
        vea_pair = _korean_totals([v for v, _ in pairs])
        other_pair = _korean_totals([o for _, o in pairs])
        paired_verdict, paired_reasons = _korean_verdict(vea_pair)
        if vea_verdict == FAIL:
            verdict = FAIL
            reasons.append("VEA 자체 기준 불합격")
        elif not pairs or vea_pair["term_occurrences"] < KOREAN_MIN_TERM_OCCURRENCES:
            verdict = UNMEASURED
            reasons.append(
                f"같은 원본·정답 용어 세트 짝의 용어 출현 {vea_pair['term_occurrences']}회 "
                f"(필요 {KOREAN_MIN_TERM_OCCURRENCES}회 이상)"
            )
        elif paired_verdict != PASS:
            verdict = paired_verdict
            reasons.extend(paired_reasons)
        elif vea_verdict == UNMEASURED:
            verdict = UNMEASURED
            reasons.extend(vea_reasons)
        elif (
            vea_pair["glossary_term_errors"] < other_pair["glossary_term_errors"]
            and vea_pair["general_miscorrection_increase"] <= other_pair["general_miscorrection_increase"]
        ):
            verdict = PASS
        else:
            verdict = FAIL
            reasons.append(
                f"용어집 적용 후 오인식 VEA {vea_pair['glossary_term_errors']}건 / 경쟁 제품 "
                f"{other_pair['glossary_term_errors']}건, 일반어 오교정 증가 VEA "
                f"{vea_pair['general_miscorrection_increase']}건 / 경쟁 제품 "
                f"{other_pair['general_miscorrection_increase']}건 — 우위 아님"
            )
        comparisons[competitor] = {
            "verdict": verdict,
            "advantage": None if verdict == UNMEASURED else verdict == PASS,
            "pairs": len(pairs),
            "vea": vea_pair,
            "competitor": other_pair,
            "reasons": reasons,
        }
    return {"vea": {"verdict": vea_verdict, **vea_totals, "reasons": vea_reasons}, "comparisons": comparisons}


def _r6_ok(run: Run) -> bool:
    integrity = run.data["r6_integrity"]
    return all(integrity[check] is True for check in R6_INTEGRITY_CHECKS)


def _evaluate_recovery(runs: AxisRuns) -> dict[str, Any]:
    counted: list[Run] = []
    for run in runs.accepted:
        if run.data["source_duration_seconds"] < RECOVERY_MIN_SOURCE_SECONDS:
            runs.excluded.append(
                {
                    "index": run.index,
                    "product": run.product,
                    "source_id": run.source_id,
                    "reasons": [
                        f"원본 길이 {run.data['source_duration_seconds']}초 (3시간 = {RECOVERY_MIN_SOURCE_SECONDS}초 이상 필요)"
                    ],
                }
            )
            continue
        counted.append(run)
    runs.accepted = counted
    grouped = _by_product(counted)
    vea_runs = list(grouped.get(VEA, {}).values())
    failed_r6 = sorted(run.source_id for run in vea_runs if not _r6_ok(run))
    vea_reasons: list[str] = []
    if not vea_runs:
        vea_verdict = UNMEASURED
        vea_reasons.append("VEA 복구 기록 없음")
    elif failed_r6:
        vea_verdict = FAIL
        vea_reasons.append(f"R6 무결성 불만족 원본: {', '.join(failed_r6)}")
    else:
        vea_verdict = PASS

    comparisons: dict[str, Any] = {}
    for competitor in AXIS_COMPETITORS["recovery"]:
        reasons: list[str] = []
        pairs = []
        for vea_run, other in _pairs(grouped, competitor, reasons):
            gap = abs(vea_run.data["interrupted_at_seconds"] - other.data["interrupted_at_seconds"])
            if gap > RECOVERY_INTERRUPTION_TOLERANCE_SECONDS:
                reasons.append(f"{vea_run.source_id}: 중단 지점 차이 {gap:.1f}초로 비교 불가")
                continue
            if abs(vea_run.data["source_duration_seconds"] - other.data["source_duration_seconds"]) > 1:
                reasons.append(f"{vea_run.source_id}: 원본 길이 기록이 달라 비교 불가")
                continue
            pairs.append((vea_run, other))
        vea_recovery = _median([v.data["recovery_seconds"] for v, _ in pairs])
        other_recovery = _median([o.data["recovery_seconds"] for _, o in pairs])
        if vea_verdict == FAIL:
            verdict = FAIL
            reasons.append("R6 무결성을 만족하지 않아 우위를 기록하지 않음")
        elif not pairs:
            verdict = UNMEASURED
            reasons.append("같은 3시간 원본·같은 중단 지점의 짝 없음")
        elif vea_recovery < other_recovery:
            verdict = PASS
        else:
            verdict = FAIL
            reasons.append(f"VEA 복구 시간 중앙값 {vea_recovery}초가 경쟁 제품 {other_recovery}초보다 짧지 않음")
        comparisons[competitor] = {
            "verdict": verdict,
            "advantage": None if verdict == UNMEASURED else verdict == PASS,
            "pairs": len(pairs),
            "median_vea_recovery_seconds": vea_recovery,
            "median_competitor_recovery_seconds": other_recovery,
            "median_vea_reprocessed_seconds": _median([v.data["reprocessed_seconds"] for v, _ in pairs]),
            "median_competitor_reprocessed_seconds": _median([o.data["reprocessed_seconds"] for _, o in pairs]),
            "reasons": reasons,
        }
    return {
        "vea": {"verdict": vea_verdict, "runs": len(vea_runs), "reasons": vea_reasons},
        "comparisons": comparisons,
    }


EVALUATORS = {
    "time": _evaluate_time,
    "repeat_setup": _evaluate_repeat_setup,
    "korean": _evaluate_korean,
    "recovery": _evaluate_recovery,
}


def evaluate(document: Any) -> dict[str, Any]:
    """실측 기록 문서를 판정 보고서로 바꾼다. 형식 오류는 BenchmarkInputError."""
    axes = _check_document(document)
    report_axes: dict[str, Any] = {}
    for axis in AXES:
        runs = _collect_axis(axis, axes.get(axis))
        result = EVALUATORS[axis](runs)
        verdicts = [comparison["verdict"] for comparison in result["comparisons"].values()]
        if "vea" in result:
            verdicts.append(result["vea"]["verdict"])
        report_axes[axis] = {
            "name": AXIS_NAMES[axis],
            "verdict": _combine(verdicts),
            **result,
            "accepted_runs": len(runs.accepted),
            "excluded_runs": sorted(runs.excluded, key=lambda item: item["index"]),
        }
    return {
        "schema": REPORT_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        # 이전 방식의 종합 판정(제품 합격과 모든 비교를 합침). 호환을 위해 유지한다.
        "verdict": _combine(axis["verdict"] for axis in report_axes.values()),
        "product_acceptance": product_acceptance(report_axes),
        "competitive_advantage": competitive_advantage(report_axes),
        "axes": report_axes,
    }


def _baselines(axis: str) -> tuple[str, ...]:
    return BASELINE_COMPARISONS.get(axis, ())


def product_acceptance(report_axes: dict[str, Any]) -> dict[str, Any]:
    """VEA 자체 목표 충족 여부. 경쟁 제품 비교 결과는 보지 않는다."""
    axes: dict[str, Any] = {}
    for axis, result in report_axes.items():
        verdicts = [result["vea"]["verdict"]]
        reasons = list(result["vea"]["reasons"])
        for baseline in _baselines(axis):
            comparison = result["comparisons"][baseline]
            verdicts.append(comparison["verdict"])
            reasons.extend(f"기준선 {PRODUCT_NAMES[baseline]}: {reason}" for reason in comparison["reasons"])
        axes[axis] = {
            "name": result["name"],
            "verdict": _combine(verdicts),
            "vea_verdict": result["vea"]["verdict"],
            "baselines": {
                baseline: result["comparisons"][baseline]["verdict"] for baseline in _baselines(axis)
            },
            "reasons": reasons,
        }
    return {"verdict": _combine(item["verdict"] for item in axes.values()), "axes": axes}


def competitive_advantage(report_axes: dict[str, Any]) -> dict[str, Any]:
    """경쟁 제품별 우위 주장 가능 여부. 제품 합격 여부에는 영향을 주지 않는다."""
    axes: dict[str, Any] = {}
    competitors: dict[str, dict[str, str]] = {}
    claims: list[dict[str, str]] = []
    for axis, result in report_axes.items():
        verdicts: dict[str, str] = {}
        for competitor, comparison in result["comparisons"].items():
            if competitor in _baselines(axis):
                continue
            verdicts[competitor] = comparison["verdict"]
            competitors.setdefault(competitor, {})[axis] = comparison["verdict"]
            if comparison["verdict"] == PASS:
                claims.append({"axis": axis, "competitor": competitor})
        axes[axis] = {
            "name": result["name"],
            "verdict": _combine(verdicts.values()),
            "comparisons": verdicts,
            "claimable": [name for name, verdict in verdicts.items() if verdict == PASS],
            "not_advantaged": [name for name, verdict in verdicts.items() if verdict == FAIL],
            "unmeasured": [name for name, verdict in verdicts.items() if verdict == UNMEASURED],
        }
    return {
        "verdict": _combine(item["verdict"] for item in axes.values()),
        "axes": axes,
        "competitors": {
            name: {"verdict": _combine(by_axis.values()), "axes": by_axis} for name, by_axis in competitors.items()
        },
        "claims": claims,
    }


def gate_verdict(report: dict[str, Any], gate: str = PRODUCT_GATE) -> str:
    """종료 코드에 쓸 판정. product(기본)·competitive·combined(이전 방식)."""
    if gate == PRODUCT_GATE:
        return report["product_acceptance"]["verdict"]
    if gate == COMPETITIVE_GATE:
        return report["competitive_advantage"]["verdict"]
    if gate == COMBINED_GATE:
        return report["verdict"]
    raise ValueError(f"알 수 없는 판정 기준: {gate}")


# ---------------------------------------------------------------------------
# 출력


VERDICT_LABELS = {PASS: "합격", FAIL: "불합격", UNMEASURED: "미측정"}


def format_report(report: dict[str, Any]) -> str:
    product = report["product_acceptance"]
    competitive = report["competitive_advantage"]
    # 첫 줄은 이전과 같은 종합 판정 문구를 그대로 둔다(첫 줄을 읽는 기존 호출자 호환).
    lines = [
        f"AMO-16 비교 실측 판정: {VERDICT_LABELS[report['verdict']]}",
        f"AMO-16 제품 합격(Product Acceptance): {VERDICT_LABELS[product['verdict']]}",
        f"AMO-16 경쟁 우위(Competitive Advantage): {VERDICT_LABELS[competitive['verdict']]}",
        "",
        "제품 합격 (VEA 자체 목표, 경쟁 제품 결과와 무관)",
    ]
    for axis, item in product["axes"].items():
        lines.append(f"  [{item['name']}] {VERDICT_LABELS[item['verdict']]}")
    lines.append("경쟁 우위 (우위 주장 가능 여부)")
    for axis, item in competitive["axes"].items():
        parts = [f"{PRODUCT_NAMES[name]} {VERDICT_LABELS[verdict]}" for name, verdict in item["comparisons"].items()]
        lines.append(f"  [{item['name']}] {VERDICT_LABELS[item['verdict']]} — {', '.join(parts)}")
    if competitive["claims"]:
        claims = ", ".join(
            f"{AXIS_NAMES[claim['axis']]} 대 {PRODUCT_NAMES[claim['competitor']]}" for claim in competitive["claims"]
        )
        lines.append(f"  주장 가능한 우위: {claims}")
    else:
        lines.append("  주장 가능한 우위: 없음")
    for axis, result in report["axes"].items():
        lines.append("")
        lines.append(f"[{result['name']}] {VERDICT_LABELS[result['verdict']]} (채택 기록 {result['accepted_runs']}건, 제외 {len(result['excluded_runs'])}건)")
        if "vea" in result:
            vea = result["vea"]
            lines.append(f"  VEA 자체 기준: {VERDICT_LABELS[vea['verdict']]}")
            lines.extend(f"    - {reason}" for reason in vea["reasons"])
        for competitor, comparison in result["comparisons"].items():
            role = "기준선" if competitor in _baselines(axis) else "경쟁"
            lines.append(
                f"  대 {PRODUCT_NAMES[competitor]} ({role}): {VERDICT_LABELS[comparison['verdict']]} (짝 {comparison['pairs']}건)"
            )
            if axis == "time" and comparison["median_reduction"] is not None:
                lines.append(f"    절감률 중앙값 {comparison['median_reduction']:.1%}")
            lines.extend(f"    - {reason}" for reason in comparison["reasons"])
        for item in result["excluded_runs"]:
            lines.append(
                f"  제외 runs[{item['index']}] ({item['product'] or '제품 미기재'}): {'; '.join(item['reasons'])}"
            )
    return "\n".join(lines)


def write_new_text(path: Path, text: str, *, prefix: str = ".vea-report-") -> None:
    """기존 파일을 덮어쓰지 않고 새 텍스트 파일을 쓴다. 이미 있으면 BenchmarkInputError."""
    path = Path(path).expanduser()
    if path.exists():
        raise BenchmarkInputError(f"보고서 파일이 이미 있어 덮어쓰지 않습니다: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=prefix, suffix=path.suffix or ".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise
        except OSError:
            # 하드 링크를 지원하지 않는 볼륨: 배타적 생성으로 기존 파일을 덮어쓰지 않는다.
            with open(path, "x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
    except FileExistsError as error:
        raise BenchmarkInputError(f"보고서 파일이 이미 있어 덮어쓰지 않습니다: {path.name}") from error
    finally:
        os.unlink(temporary)


def _write_new_json(path: Path, payload: dict[str, Any]) -> None:
    """기존 파일을 덮어쓰지 않고 새 보고서를 쓴다."""
    write_new_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", prefix=".amo16-")


EXIT_CODES = {PASS: 0, FAIL: 1, UNMEASURED: 3}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m vea.comparison_benchmark",
        description="AMO-16 비교 실측 기록 검사와 합격 판정",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    child = sub.add_parser("validate", help="기록 형식 검사와 제외될 기록 목록 표시")
    child.add_argument("measurements", help="실측 기록 JSON")
    child = sub.add_parser("summarize", help="네 비교 축의 제품 합격·경쟁 우위 판정")
    child.add_argument("measurements", help="실측 기록 JSON")
    child.add_argument("--json", action="store_true", help="판정 보고서를 JSON으로 출력")
    child.add_argument("--output", help="판정 보고서 JSON 저장 경로 (기존 파일은 덮어쓰지 않음)")
    child.add_argument(
        "--gate",
        choices=GATES,
        default=PRODUCT_GATE,
        help="종료 코드에 쓸 판정: product(제품 합격, 기본), competitive(경쟁 우위), combined(이전 종합 판정)",
    )
    args = parser.parse_args(argv)

    try:
        report = evaluate(load_measurements(args.measurements))
        if args.action == "validate":
            excluded = [
                (axis, item) for axis, result in report["axes"].items() for item in result["excluded_runs"]
            ]
            print(f"실측 기록 형식: 정상 (제외될 기록 {len(excluded)}건)")
            for axis, item in excluded:
                print(f"- {AXIS_NAMES[axis]} runs[{item['index']}]: {'; '.join(item['reasons'])}")
            return 0
        if args.output:
            _write_new_json(Path(args.output), report)
    except BenchmarkInputError as error:
        print(f"입력 오류: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return EXIT_CODES[gate_verdict(report, args.gate)]


if __name__ == "__main__":
    raise SystemExit(main())
