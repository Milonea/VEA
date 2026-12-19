"""BETA-04 경쟁 제품 비교 집계·보고서 테스트.

모든 수치는 판정 경계를 확인하기 위한 합성 값이며 실제 제품 실측값이 아니다.
"""

from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from vea import comparison_benchmark as cb
from vea import competitor_comparison as cc

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "docs" / "benchmark" / "beta-04-경쟁-비교-템플릿.json"
PROTOCOL = ROOT / "docs" / "benchmark" / "beta-04-경쟁-비교-프로토콜.md"


def record(product, index, scenario="gameplay_30m", **groups):
    run = {
        "product": product,
        "product_version": "synthetic-1.0",
        "machine_id": "bench-01",
        "os": "synthetic-os",
        "gpu": "synthetic-gpu",
        "storage": "internal-nvme",
        "codec": "h264",
        "settings": {"preset": "synthetic"},
        "source_id": f"src-{index:02d}",
        "review_log": f"review-{product}-{index:02d}",
        "scenario": scenario,
        "comparable": True,
    }
    run.update(groups)
    return run


def document(runs, **session):
    return {"schema": cc.INPUT_SCHEMA, "schema_version": cc.SCHEMA_VERSION, "session": session, "runs": runs}


def time_group(intervention, rework=0):
    return {
        "editor_intervention_seconds": intervention,
        "machine_wait_seconds": 10,
        "total_elapsed_seconds": intervention + rework + 10,
        "rework_seconds": rework,
    }


def cuts(tp, fp, fn, missed=0):
    return {
        "reference_cut_ranges": tp + fn,
        "true_positive_cuts": tp,
        "false_positive_cuts": fp,
        "false_negative_cuts": fn,
        "required_keep_ranges_total": 3,
        "required_keep_ranges_missed": missed,
    }


def subtitles(errors, timing, characters=1000):
    return {
        "reference_characters": characters,
        "character_errors": errors,
        "timing_checkpoints": 5,
        "max_timing_error_frames": timing,
    }


def offline(completed=True, uploads=False, network_disabled=True):
    return {"network_disabled": network_disabled, "completed": completed, "uploads_detected": uploads}


def paired(count, vea, other, competitor="firecut"):
    runs = []
    for index in range(count):
        runs.append(record("vea", index, **copy.deepcopy(vea)))
        runs.append(record(competitor, index, **copy.deepcopy(other)))
    return runs


def outcome(report, dimension, competitor="firecut"):
    return report["dimensions"][dimension]["comparisons"][competitor]["outcome"]


# ---------------------------------------------------------------------------
# 편집 소요 시간


def test_time_advantage_counts_rework_and_reports_medians():
    report = cc.evaluate(document(paired(20, {"time": time_group(300, 100)}, {"time": time_group(500, 300)})))
    comparison = report["dimensions"]["time"]["comparisons"]["firecut"]
    assert comparison["outcome"] == cc.ADVANTAGE
    assert comparison["pairs"] == 20
    assert comparison["median_reduction"] == 0.5
    assert comparison["vea"]["effective_seconds"] == 400
    assert comparison["competitor"]["rework_seconds"] == 300
    assert report["claims"] == [{"dimension": "time", "competitor": "firecut"}]


def test_rework_can_turn_faster_intervention_into_disadvantage():
    report = cc.evaluate(document(paired(20, {"time": time_group(300, 400)}, {"time": time_group(500, 0)})))
    assert outcome(report, "time") == cc.DISADVANTAGE
    assert report["claims"] == []


def test_time_parity_and_minimum_pairs():
    report = cc.evaluate(document(paired(20, {"time": time_group(300)}, {"time": time_group(300)})))
    assert outcome(report, "time") == cc.PARITY
    report = cc.evaluate(document(paired(19, {"time": time_group(100)}, {"time": time_group(500)})))
    assert outcome(report, "time") == cc.UNMEASURED
    assert "같은 원본 짝 19건 (필요 20건 이상)" in report["dimensions"]["time"]["comparisons"]["firecut"]["reasons"]


def test_time_advantage_is_withheld_when_vea_misses_keep_range():
    vea = [{"time": time_group(100), "cuts": cuts(5, 0, 0, missed=1 if i == 3 else 0)} for i in range(20)]
    runs = []
    for index, groups in enumerate(vea):
        runs.append(record("vea", index, **groups))
        runs.append(record("firecut", index, time=time_group(500), cuts=cuts(5, 0, 0)))
    report = cc.evaluate(document(runs))
    assert outcome(report, "time") == cc.DISADVANTAGE
    assert any("src-03" in reason for reason in report["dimensions"]["time"]["comparisons"]["firecut"]["reasons"])


def test_competitor_with_zero_time_is_excluded_from_reduction():
    runs = paired(20, {"time": time_group(100)}, {"time": time_group(500)})
    runs[1]["time"] = {**time_group(0), "total_elapsed_seconds": 0, "machine_wait_seconds": 0}
    report = cc.evaluate(document(runs))
    comparison = report["dimensions"]["time"]["comparisons"]["firecut"]
    assert comparison["pairs"] == 19
    assert comparison["outcome"] == cc.UNMEASURED


# ---------------------------------------------------------------------------
# 컷 정확도


def test_cut_accuracy_uses_pooled_precision_recall_f1():
    report = cc.evaluate(document(paired(10, {"cuts": cuts(9, 1, 1)}, {"cuts": cuts(6, 4, 4)})))
    comparison = report["dimensions"]["cut_accuracy"]["comparisons"]["firecut"]
    assert comparison["outcome"] == cc.ADVANTAGE
    assert comparison["vea"]["false_positive_cuts"] == 10
    assert comparison["vea"]["false_negative_cuts"] == 10
    assert comparison["vea"]["precision"] == 0.9
    assert comparison["vea"]["recall"] == 0.9
    assert comparison["competitor"]["f1"] == 0.6


def test_cut_accuracy_disadvantage_parity_and_keep_range_miss():
    report = cc.evaluate(document(paired(10, {"cuts": cuts(6, 4, 4)}, {"cuts": cuts(9, 1, 1)})))
    assert outcome(report, "cut_accuracy") == cc.DISADVANTAGE
    report = cc.evaluate(document(paired(10, {"cuts": cuts(9, 1, 1)}, {"cuts": cuts(9, 1, 1)})))
    assert outcome(report, "cut_accuracy") == cc.PARITY
    report = cc.evaluate(document(paired(10, {"cuts": cuts(10, 0, 0, missed=1)}, {"cuts": cuts(5, 5, 5)})))
    assert outcome(report, "cut_accuracy") == cc.DISADVANTAGE


def test_cut_accuracy_without_predictions_has_precision_one_and_zero_reference_is_unmeasured():
    report = cc.evaluate(document(paired(10, {"cuts": cuts(0, 0, 4)}, {"cuts": cuts(2, 0, 2)})))
    comparison = report["dimensions"]["cut_accuracy"]["comparisons"]["firecut"]
    assert comparison["vea"]["precision"] == 1.0
    assert comparison["vea"]["f1"] == 0.0
    assert comparison["outcome"] == cc.DISADVANTAGE
    report = cc.evaluate(document(paired(10, {"cuts": cuts(0, 1, 0)}, {"cuts": cuts(0, 3, 0)})))
    assert outcome(report, "cut_accuracy") == cc.UNMEASURED


def test_inconsistent_cut_counts_exclude_only_that_dimension():
    runs = paired(10, {"cuts": cuts(9, 1, 1), "offline": offline()}, {"cuts": cuts(6, 4, 4), "offline": offline(False)})
    runs[0]["cuts"]["reference_cut_ranges"] = 99
    report = cc.evaluate(document(runs))
    assert report["excluded_runs"] == []
    excluded = report["excluded_measurements"]
    assert [(item["index"], item["dimension"]) for item in excluded] == [(0, "cut_accuracy")]
    assert outcome(report, "cut_accuracy") == cc.UNMEASURED
    assert outcome(report, "offline") == cc.ADVANTAGE


# ---------------------------------------------------------------------------
# 자막 품질


@pytest.mark.parametrize(
    ("vea", "other", "expected"),
    [
        ((10, 0.5), (20, 0.5), cc.ADVANTAGE),
        ((10, 0.0), (10, 1.0), cc.ADVANTAGE),
        ((10, 0.5), (10, 0.5), cc.PARITY),
        ((20, 0.5), (10, 0.5), cc.DISADVANTAGE),
        ((10, 1.0), (20, 0.0), cc.MIXED),
        ((1, 1.5), (50, 3.0), cc.DISADVANTAGE),
    ],
)
def test_subtitle_quality_outcomes(vea, other, expected):
    report = cc.evaluate(document(paired(10, {"subtitles": subtitles(*vea)}, {"subtitles": subtitles(*other)})))
    assert outcome(report, "subtitle_quality") == expected


def test_subtitle_scores_pool_characters_and_take_max_timing():
    runs = paired(10, {"subtitles": subtitles(10, 0.5)}, {"subtitles": subtitles(30, 0.5)})
    runs[0]["subtitles"]["max_timing_error_frames"] = 1.0
    report = cc.evaluate(document(runs))
    vea = report["dimensions"]["subtitle_quality"]["comparisons"]["firecut"]["vea"]
    assert vea["reference_characters"] == 10000
    assert vea["character_error_rate"] == 0.01
    assert vea["max_timing_error_frames"] == 1.0


# ---------------------------------------------------------------------------
# 오프라인 동작


@pytest.mark.parametrize(
    ("vea", "other", "expected"),
    [
        (offline(), offline(False), cc.ADVANTAGE),
        (offline(), offline(True, uploads=True), cc.ADVANTAGE),
        (offline(), offline(), cc.PARITY),
        (offline(False), offline(), cc.DISADVANTAGE),
        (offline(True, uploads=True), offline(False), cc.PARITY),
    ],
)
def test_offline_outcomes(vea, other, expected):
    report = cc.evaluate(document(paired(1, {"offline": vea}, {"offline": other})))
    assert outcome(report, "offline") == expected


def test_offline_record_must_have_network_disabled():
    report = cc.evaluate(document(paired(1, {"offline": offline(network_disabled=False)}, {"offline": offline()})))
    assert outcome(report, "offline") == cc.UNMEASURED
    assert "네트워크를 끈 상태" in report["excluded_measurements"][0]["reasons"][0]


# ---------------------------------------------------------------------------
# 짝·증거·형식


def test_pairs_require_same_scenario_and_environment():
    runs = paired(2, {"offline": offline()}, {"offline": offline(False)})
    runs[1]["scenario"] = "vfr_3h"
    runs[3]["gpu"] = "other-gpu"
    report = cc.evaluate(document(runs))
    comparison = report["dimensions"]["offline"]["comparisons"]["firecut"]
    assert comparison["outcome"] == cc.UNMEASURED
    assert any("시나리오가 달라" in reason for reason in comparison["reasons"])
    assert any("측정 환경이 달라 비교 불가 (gpu)" in reason for reason in comparison["reasons"])


def test_evidence_and_scenario_rules_exclude_whole_run():
    bad = record("firecut", 0, offline=offline())
    bad["review_log"] = ""
    unknown = record("firecut", 1, scenario="podcast")
    not_comparable = record("vrew", 0, comparable=False, not_comparable_reason="OS 미지원")
    string_bool = record("recut", 0, comparable="false")
    alien = record("othertool", 0)
    report = cc.evaluate(document([record("vea", 0, offline=offline()), bad, unknown, not_comparable, string_bool, alien]))
    reasons = {item["index"]: item["reasons"] for item in report["excluded_runs"]}
    assert "증거 누락: review_log" in reasons[1]
    assert any(reason.startswith("scenario는") for reason in reasons[2])
    assert reasons[3] == ["비교 불가로 기록됨: OS 미지원"]
    assert reasons[4] == ["comparable은 true 또는 false(불리언)여야 함"]
    assert "알 수 없는 제품: othertool" in reasons[5]
    assert report["matrix"] == {}


def test_duplicate_product_source_is_input_error():
    runs = [record("vea", 0), record("vea", 0)]
    with pytest.raises(cc.ComparisonInputError, match="runs\\[0\\]에 이미 있습니다"):
        cc.evaluate(document(runs))


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"schema": "other", "schema_version": 1, "runs": []},
        {"schema": cc.INPUT_SCHEMA, "schema_version": 2, "runs": []},
        {"schema": cc.INPUT_SCHEMA, "schema_version": 1, "runs": {}},
        {"schema": cc.INPUT_SCHEMA, "schema_version": 1, "session": [], "runs": []},
        {"schema": cc.INPUT_SCHEMA, "schema_version": 1, "runs": ["x"]},
    ],
)
def test_document_shape_errors(bad):
    with pytest.raises(cc.ComparisonInputError):
        cc.evaluate(bad)


def test_baseline_advantage_is_not_a_competitive_claim():
    report = cc.evaluate(document(paired(20, {"time": time_group(100)}, {"time": time_group(500)}, "premiere")))
    assert report["products"]["premiere"]["role"] == "baseline"
    assert report["claims"] == []
    assert report["baseline_advantages"] == [{"dimension": "time", "competitor": "premiere"}]


def test_products_and_evidence_rules_are_shared_with_amo16():
    assert cc.PRODUCT_NAMES is cb.PRODUCT_NAMES
    assert set(cc.COMPARED_PRODUCTS) == set(cb.PRODUCT_NAMES) - {cb.VEA}
    assert cc.MIN_PAIRS["time"] == cb.TIME_MIN_PAIRS


# ---------------------------------------------------------------------------
# 합성 샘플과 템플릿


def test_synthetic_sample_covers_every_outcome_and_withholds_claims():
    report = cc.evaluate(cc.synthetic_sample())
    assert report["synthetic"] is True
    outcomes = {value for row in report["matrix"].values() for value in row.values()}
    assert outcomes == set(cc.OUTCOMES)
    assert report["claims"] == []
    assert report["baseline_advantages"] == []
    assert report["synthetic_advantages"]
    assert report["excluded_runs"] and report["excluded_measurements"]
    covered = [key for key, item in report["scenarios"].items() if item["pairs"]]
    assert set(covered) == set(cc.SCENARIOS) - {"other"}


def test_template_is_valid_and_fully_unmeasured():
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    report = cc.evaluate(template)
    assert report["accepted_runs"] == 0
    assert len(report["excluded_runs"]) == len(cb.PRODUCT_NAMES)
    assert {run["product"] for run in template["runs"]} == set(cb.PRODUCT_NAMES)
    assert template["session"]["synthetic"] is False
    for run in template["runs"]:
        assert set(cc.DIMENSION_GROUPS.values()) <= set(run)


def test_protocol_documents_cli_scenarios_and_fields():
    text = PROTOCOL.read_text(encoding="utf-8")
    for needle in ("python -m vea.competitor_comparison", *cc.SCENARIOS, *cc.TIME_FIELDS, *cc.CUT_FIELDS,
                   *cc.SUBTITLE_INTEGER_FIELDS, "max_timing_error_frames", *cc.OFFLINE_FIELDS, *cc.OUTCOMES):
        assert needle in text, needle


# ---------------------------------------------------------------------------
# 보고서 렌더링


def test_markdown_report_has_matrix_and_escapes_cells():
    runs = paired(1, {"offline": offline()}, {"offline": offline(False)})
    report = cc.evaluate(document(runs, linear_issue="AMO-46", notes="a|b"))
    markdown = cc.render_markdown(report)
    assert "| 비교 대상 | 편집 소요 시간 | 컷 정확도(오탐·미탐) | 자막 품질 | 로컬 오프라인 동작 |" in markdown
    assert "| FireCut | 미측정 | 미측정 | 미측정 | 우위 |" in markdown
    assert "- 메모: a\\|b" in markdown
    assert "- 주장 가능한 경쟁 우위: 로컬 오프라인 동작 대 FireCut" in markdown
    assert "합성 샘플" not in markdown


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(attrs)


def test_html_report_is_self_contained_and_escaped():
    runs = paired(1, {"offline": offline()}, {"offline": offline(False)})
    report = cc.evaluate(document(runs, notes="<script>alert(1)</script>"))
    page = cc.render_html(report)
    assert "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    parser = _Collector()
    parser.feed(page)
    assert "script" not in parser.tags and "link" not in parser.tags and "img" not in parser.tags
    assert not any(name in {"src", "href"} for name, _ in parser.attrs)
    assert "default-src 'none'" in page
    assert not re.search(r"https?://", page)
    assert 'class="o-advantage"' in page


def test_synthetic_reports_are_labelled():
    report = cc.evaluate(cc.synthetic_sample())
    for rendered in (cc.render_markdown(report), cc.render_html(report), cc.format_text(report)):
        assert cc.SYNTHETIC_NOTICE in rendered
        assert "주장 가능한 경쟁 우위: 없음 (합성 샘플은 주장 근거가 아님)" in rendered


def test_empty_document_renders():
    report = cc.evaluate(document([]))
    assert report["matrix"] == {}
    assert "비교할 경쟁 제품 기록이 없습니다." in cc.render_markdown(report)
    assert "비교할 경쟁 제품 기록이 없습니다." in cc.render_html(report)
    assert "비교할 경쟁 제품 기록 없음" in cc.format_text(report)


# ---------------------------------------------------------------------------
# 명령행 (통합)


def test_cli_end_to_end_from_sample_to_reports(tmp_path, capsys):
    sample = tmp_path / "sample.json"
    assert cc.main(["sample", "--output", str(sample)]) == 0
    assert cc.main(["validate", str(sample)]) == 0
    assert "제외될 기록 1건" in capsys.readouterr().out
    for name, marker in (("r.md", "# BETA-04"), ("r.html", "<!doctype html>"), ("r.json", cc.REPORT_SCHEMA)):
        assert cc.main(["report", str(sample), "--output", str(tmp_path / name)]) == 0
        assert marker in (tmp_path / name).read_text(encoding="utf-8")
    saved = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert saved == cc.evaluate(json.loads(sample.read_text(encoding="utf-8")))
    assert cc.main(["report", str(sample), "--output", str(tmp_path / "x.txt"), "--format", "markdown"]) == 0
    capsys.readouterr()
    assert cc.main(["summarize", str(sample)]) == 0
    assert capsys.readouterr().out.startswith("BETA-04 경쟁 제품 비교")
    assert cc.main(["summarize", str(sample), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema"] == cc.REPORT_SCHEMA


def test_cli_never_overwrites_and_reports_input_errors(tmp_path, capsys):
    sample = tmp_path / "sample.json"
    assert cc.main(["sample", "--output", str(sample)]) == 0
    original = sample.read_text(encoding="utf-8")
    assert cc.main(["sample", "--output", str(sample)]) == 2
    assert sample.read_text(encoding="utf-8") == original
    existing = tmp_path / "r.md"
    existing.write_text("keep", encoding="utf-8")
    assert cc.main(["report", str(sample), "--output", str(existing)]) == 2
    assert existing.read_text(encoding="utf-8") == "keep"
    assert cc.main(["report", str(sample), "--output", str(tmp_path / "r.txt")]) == 2
    assert not (tmp_path / "r.txt").exists()
    assert cc.main(["summarize", str(tmp_path / "missing.json")]) == 2
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert cc.main(["validate", str(broken)]) == 2
    err = capsys.readouterr().err
    assert "덮어쓰지 않습니다" in err and "보고서 형식" in err and "파일이 없습니다" in err
    assert not [path for path in tmp_path.iterdir() if path.name.startswith(".beta04-")]


def test_sample_to_stdout(capsys):
    assert cc.main(["sample"]) == 0
    assert json.loads(capsys.readouterr().out)["session"]["synthetic"] is True


# ---------------------------------------------------------------------------
# 검토 HOLD 회귀 (PR #50)


def test_cut_pairs_with_different_reference_are_excluded_instead_of_crashing():
    # 경쟁 제품 정답 컷 0건, VEA 양수: 이전에는 F1 None 비교로 TypeError.
    runs = paired(10, {"cuts": cuts(9, 1, 1)}, {"cuts": cuts(0, 2, 0)})
    report = cc.evaluate(document(runs))
    comparison = report["dimensions"]["cut_accuracy"]["comparisons"]["firecut"]
    assert comparison["outcome"] == cc.UNMEASURED
    assert comparison["pairs"] == 0
    assert any("정답 기준이 달라" in reason and "reference_cut_ranges" in reason for reason in comparison["reasons"])
    assert "같은 원본 짝 0건 (필요 10건 이상)" in comparison["reasons"]
    cc.render_markdown(report)
    cc.render_html(report)


def test_reference_mismatch_recounts_minimum_pairs_per_dimension():
    runs = paired(
        11,
        {"cuts": cuts(9, 1, 1), "subtitles": subtitles(10, 0.5)},
        {"cuts": cuts(6, 4, 4), "subtitles": subtitles(20, 0.5)},
    )
    runs[1]["cuts"]["required_keep_ranges_total"] = 7
    runs[3]["cuts"]["required_keep_ranges_total"] = 7
    runs[5]["subtitles"]["timing_checkpoints"] = 9
    runs[7]["subtitles"]["reference_characters"] = 999
    runs[7]["subtitles"]["character_errors"] = 1
    report = cc.evaluate(document(runs))
    cut = report["dimensions"]["cut_accuracy"]["comparisons"]["firecut"]
    sub = report["dimensions"]["subtitle_quality"]["comparisons"]["firecut"]
    assert (cut["pairs"], cut["outcome"]) == (9, cc.UNMEASURED)
    assert (sub["pairs"], sub["outcome"]) == (9, cc.UNMEASURED)
    assert any("src-00" in r and "required_keep_ranges_total" in r for r in cut["reasons"])
    assert any("src-02" in r and "timing_checkpoints" in r for r in sub["reasons"])
    assert any("src-03" in r and "reference_characters" in r for r in sub["reasons"])
    # 기준이 같은 짝이 충분하면 판정한다.
    report = cc.evaluate(document(paired(10, {"cuts": cuts(9, 1, 1)}, {"cuts": cuts(6, 4, 4)})))
    assert outcome(report, "cut_accuracy") == cc.ADVANTAGE


def test_subtitle_limit_and_ranking_use_unrounded_values():
    report = cc.evaluate(document(paired(10, {"subtitles": subtitles(10, 1.0004)}, {"subtitles": subtitles(10, 1.0)})))
    comparison = report["dimensions"]["subtitle_quality"]["comparisons"]["firecut"]
    assert comparison["outcome"] == cc.DISADVANTAGE
    assert comparison["vea"]["max_timing_error_frames"] == 1.0  # 표시만 반올림
    assert report["claims"] == []
    report = cc.evaluate(document(paired(10, {"subtitles": subtitles(10, 0.5004)}, {"subtitles": subtitles(10, 0.5)})))
    assert outcome(report, "subtitle_quality") == cc.DISADVANTAGE
    # CER 차이가 반올림 자릿수보다 작아도 우열을 가린다.
    report = cc.evaluate(
        document(paired(10, {"subtitles": subtitles(1, 0.5, 100000)}, {"subtitles": subtitles(2, 0.5, 100000)}))
    )
    comparison = report["dimensions"]["subtitle_quality"]["comparisons"]["firecut"]
    assert comparison["vea"]["character_error_rate"] == comparison["competitor"]["character_error_rate"]
    assert comparison["outcome"] == cc.ADVANTAGE


def test_cut_ranking_uses_unrounded_f1():
    # F1 차이가 반올림 자릿수(4) 아래: 0.99999 대 0.99998 수준.
    vea, other = cuts(99999, 0, 1), cuts(99998, 0, 2)
    report = cc.evaluate(document(paired(10, {"cuts": vea}, {"cuts": other})))
    comparison = report["dimensions"]["cut_accuracy"]["comparisons"]["firecut"]
    assert comparison["vea"]["f1"] == comparison["competitor"]["f1"]
    assert comparison["outcome"] == cc.ADVANTAGE


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None, [], {}])
def test_session_synthetic_must_be_boolean(value):
    runs = paired(1, {"offline": offline()}, {"offline": offline(False)})
    with pytest.raises(cc.ComparisonInputError, match="session.synthetic"):
        cc.evaluate(document(runs, synthetic=value))


def test_session_synthetic_boolean_values_are_accepted(tmp_path, capsys):
    runs = paired(1, {"offline": offline()}, {"offline": offline(False)})
    assert cc.evaluate(document(runs, synthetic=False))["claims"]
    assert cc.evaluate(document(runs, synthetic=True))["claims"] == []
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(document(runs, synthetic="true")), encoding="utf-8")
    assert cc.main(["summarize", str(path)]) == 2
    assert "session.synthetic" in capsys.readouterr().err
