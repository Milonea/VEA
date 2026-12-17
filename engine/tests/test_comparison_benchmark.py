"""AMO-16 비교 실측 집계·판정 테스트.

모든 수치는 판정 경계를 확인하기 위한 합성 값이며 실제 제품 실측값이 아니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vea import comparison_benchmark as cb

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "docs" / "benchmark" / "amo-16-실측-템플릿.json"
PROTOCOL = ROOT / "docs" / "benchmark" / "amo-16-비교-실측-프로토콜.md"


def evidence(product: str, source_id: str, **metrics):
    run = {
        "product": product,
        "product_version": "synthetic-1.0",
        "machine_id": "bench-01",
        "os": "synthetic-os",
        "gpu": "synthetic-gpu",
        "storage": "internal-nvme",
        "codec": "h264",
        "settings": {"preset": "synthetic"},
        "source_id": source_id,
        "review_log": f"review-{product}-{source_id}",
        "comparable": True,
    }
    run.update(metrics)
    return run


def document(**axes):
    return {"schema": cb.INPUT_SCHEMA, "schema_version": cb.SCHEMA_VERSION, "axes": axes}


def time_run(product, source, intervention, missed=0):
    return evidence(
        product,
        source,
        editor_intervention_seconds=intervention,
        machine_wait_seconds=30,
        total_elapsed_seconds=intervention + 30,
        required_keep_ranges_total=3,
        required_keep_ranges_missed=missed,
    )


def time_axis(count=20, vea_seconds=400, competitor_seconds=1000, competitors=("premiere", "firecut", "recut")):
    runs = []
    for index in range(count):
        source = f"src-{index:02d}"
        runs.append(time_run("vea", source, vea_seconds))
        runs.extend(time_run(product, source, competitor_seconds) for product in competitors)
    return {"runs": runs}


def repeat_axis(count=10, vea_seconds=40, competitor_seconds=90, channel="channel-a"):
    runs = []
    for index in range(count):
        source = f"ep-{index:02d}"
        for product, seconds in (("vea", vea_seconds), ("cutback", competitor_seconds), ("firecut", competitor_seconds)):
            runs.append(evidence(product, source, channel_id=channel, source_order=index + 2, setup_seconds=seconds))
    return {"runs": runs}


def korean_run(product, baseline, glossary, occurrences=120, general_before=2, general_after=2, source="ko-src"):
    return evidence(
        product,
        source,
        term_set_id="terms-v1",
        term_occurrences=occurrences,
        baseline_term_errors=baseline,
        glossary_term_errors=glossary,
        baseline_general_errors=general_before,
        glossary_general_errors=general_after,
    )


def korean_axis(vea=(20, 10), cutback=(20, 15), vrew=(20, 18), **vea_kwargs):
    return {
        "runs": [
            korean_run("vea", *vea, **vea_kwargs),
            korean_run("cutback", *cutback),
            korean_run("vrew", *vrew),
        ]
    }


R6_OK = {"checkpoint_verified": True, "artifact_hashes_verified": True, "source_unchanged": True}


def recovery_run(product, recovery_seconds, reprocessed=120, interrupted=5400, duration=10800, r6=None):
    run = evidence(
        product,
        "three-hour-src",
        source_duration_seconds=duration,
        interrupted_at_seconds=interrupted,
        recovery_seconds=recovery_seconds,
        reprocessed_seconds=reprocessed,
    )
    if r6 is not None:
        run["r6_integrity"] = r6
    return run


def recovery_axis(vea_seconds=60, r6=R6_OK, makemyclip=300, recut=200):
    return {
        "runs": [
            recovery_run("vea", vea_seconds, r6=r6),
            recovery_run("makemyclip", makemyclip),
            recovery_run("recut", recut),
        ]
    }


def full_passing_document():
    return document(time=time_axis(), repeat_setup=repeat_axis(), korean=korean_axis(), recovery=recovery_axis())


# --- 문서·템플릿 -----------------------------------------------------------------


def test_template_is_valid_and_every_axis_stays_unmeasured_until_filled():
    report = cb.evaluate(json.loads(TEMPLATE.read_text(encoding="utf-8")))

    assert report["verdict"] == cb.UNMEASURED
    for axis in cb.AXES:
        result = report["axes"][axis]
        assert result["verdict"] == cb.UNMEASURED
        assert result["accepted_runs"] == 0
        assert {item["product"] for item in result["excluded_runs"]} == {"vea", *cb.AXIS_COMPETITORS[axis]}


def test_protocol_document_states_every_threshold_the_tool_enforces():
    text = PROTOCOL.read_text(encoding="utf-8")
    for phrase in ("20건", "50%", "60초", "10건", "100회", "30%", "3시간", "R6", "미측정", "python -m vea.comparison_benchmark"):
        assert phrase in text
    for product in cb.PRODUCT_NAMES.values():
        assert product.split(" (")[0] in text


# --- 전체 판정 ---------------------------------------------------------------------


def test_all_axes_pass_with_synthetic_advantage():
    report = cb.evaluate(full_passing_document())

    assert report["verdict"] == cb.PASS
    assert all(report["axes"][axis]["verdict"] == cb.PASS for axis in cb.AXES)
    assert report["axes"]["time"]["comparisons"]["premiere"]["median_reduction"] == 0.6
    assert report["axes"]["time"]["comparisons"]["premiere"]["pairs"] == 20


def test_missing_axis_is_unmeasured_not_pass():
    report = cb.evaluate(document(time=time_axis()))

    assert report["axes"]["time"]["verdict"] == cb.PASS
    assert report["axes"]["korean"]["verdict"] == cb.UNMEASURED
    assert report["verdict"] == cb.UNMEASURED


# --- 시간 축 -----------------------------------------------------------------------


def test_time_reduction_exactly_fifty_percent_passes_and_just_below_fails():
    passing = cb.evaluate(document(time=time_axis(vea_seconds=500, competitor_seconds=1000)))
    failing = cb.evaluate(document(time=time_axis(vea_seconds=501, competitor_seconds=1000)))

    assert passing["axes"]["time"]["comparisons"]["firecut"]["verdict"] == cb.PASS
    assert failing["axes"]["time"]["comparisons"]["firecut"]["verdict"] == cb.FAIL
    assert failing["axes"]["time"]["verdict"] == cb.FAIL


def test_time_uses_median_not_mean():
    axis = time_axis()
    # 한 원본만 VEA가 크게 느려도 중앙값은 그대로 60%다.
    axis["runs"][0]["editor_intervention_seconds"] = 5000
    axis["runs"][0]["total_elapsed_seconds"] = 5030
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["comparisons"]["recut"]["median_reduction"] == 0.6
    assert report["axes"]["time"]["verdict"] == cb.PASS


def test_time_needs_twenty_same_source_pairs():
    report = cb.evaluate(document(time=time_axis(count=19)))

    comparison = report["axes"]["time"]["comparisons"]["premiere"]
    assert comparison["verdict"] == cb.UNMEASURED
    assert comparison["advantage"] is None
    assert "19건" in comparison["reasons"][0]


def test_time_pairs_only_runs_on_the_same_source():
    axis = time_axis(competitors=("premiere", "recut"))
    for index in range(20):
        axis["runs"].append(time_run("firecut", f"other-{index:02d}", 1000))
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["comparisons"]["firecut"]["pairs"] == 0
    assert report["axes"]["time"]["comparisons"]["firecut"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["time"]["verdict"] == cb.UNMEASURED


def test_time_single_missed_keep_range_fails_regardless_of_savings():
    axis = time_axis(vea_seconds=100)
    axis["runs"][0]["required_keep_ranges_missed"] = 1
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["vea"]["verdict"] == cb.FAIL
    assert report["axes"]["time"]["vea"]["required_keep_ranges_missed"] == 1
    assert all(item["verdict"] == cb.FAIL for item in report["axes"]["time"]["comparisons"].values())


def test_time_records_machine_wait_and_elapsed_separately():
    report = cb.evaluate(document(time=time_axis()))
    comparison = report["axes"]["time"]["comparisons"]["premiere"]

    assert comparison["median_vea_machine_wait_seconds"] == 30
    assert comparison["median_vea_total_elapsed_seconds"] == 430
    assert comparison["median_vea_intervention_seconds"] == 400


def test_time_rejects_inconsistent_durations():
    axis = time_axis()
    axis["runs"][0]["editor_intervention_seconds"] = 10_000
    report = cb.evaluate(document(time=axis))

    excluded = report["axes"]["time"]["excluded_runs"]
    assert excluded[0]["index"] == 0
    assert "총 경과 시간보다 큼" in excluded[0]["reasons"][0]
    assert report["axes"]["time"]["comparisons"]["premiere"]["verdict"] == cb.UNMEASURED


# --- 증거 규칙 ---------------------------------------------------------------------


@pytest.mark.parametrize("missing", cb.EVIDENCE_FIELDS[1:])
def test_missing_evidence_excludes_run_as_unmeasured(missing):
    axis = time_axis()
    axis["runs"][0][missing] = "" if missing != "settings" else {}
    report = cb.evaluate(document(time=axis))

    excluded = report["axes"]["time"]["excluded_runs"]
    assert excluded == [
        {"index": 0, "product": "vea", "source_id": excluded[0]["source_id"], "reasons": [f"증거 누락: {missing}"]}
    ]
    assert report["axes"]["time"]["comparisons"]["premiere"]["pairs"] == 19
    assert report["axes"]["time"]["verdict"] == cb.UNMEASURED


def test_not_comparable_run_is_excluded_with_its_reason():
    axis = time_axis()
    axis["runs"][1]["comparable"] = False
    axis["runs"][1]["not_comparable_reason"] = "해당 OS 미지원"
    report = cb.evaluate(document(time=axis))

    excluded = report["axes"]["time"]["excluded_runs"]
    assert excluded[0]["reasons"] == ["비교 불가로 기록됨: 해당 OS 미지원"]
    assert report["axes"]["time"]["comparisons"]["premiere"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["time"]["comparisons"]["firecut"]["verdict"] == cb.PASS


def test_product_outside_axis_is_excluded():
    axis = time_axis()
    axis["runs"].append(time_run("vrew", "src-00", 1000))
    report = cb.evaluate(document(time=axis))

    assert "이 축의 비교 대상이 아닌 제품" in report["axes"]["time"]["excluded_runs"][0]["reasons"][0]


@pytest.mark.parametrize("value", [None, "12", True, -1, float("nan")])
def test_non_numeric_or_negative_metric_is_excluded(value):
    axis = time_axis()
    axis["runs"][0]["machine_wait_seconds"] = value
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["excluded_runs"][0]["index"] == 0


def test_duplicate_product_and_source_is_an_input_error():
    axis = time_axis()
    axis["runs"].append(time_run("vea", "src-00", 300))
    with pytest.raises(cb.BenchmarkInputError, match="이미 있습니다"):
        cb.evaluate(document(time=axis))


@pytest.mark.parametrize(
    "broken",
    [
        [],
        {"schema": "other", "schema_version": 1, "axes": {}},
        {"schema": cb.INPUT_SCHEMA, "schema_version": 2, "axes": {}},
        {"schema": cb.INPUT_SCHEMA, "schema_version": 1},
        {"schema": cb.INPUT_SCHEMA, "schema_version": 1, "axes": {"speed": {}}},
        {"schema": cb.INPUT_SCHEMA, "schema_version": 1, "axes": {"time": {"runs": {}}}},
    ],
)
def test_malformed_document_is_rejected(broken):
    with pytest.raises(cb.BenchmarkInputError):
        cb.evaluate(broken)


# --- 증거 형식·환경 동일성 (린 검토 HOLD 1 회귀) ---------------------------------------


def test_reviewer_repro_malformed_evidence_and_mixed_environments_is_not_pass():
    axis = time_axis()
    for index, run in enumerate(axis["runs"]):
        if run["product"] == "premiere":
            run["settings"] = True
            run["comparable"] = "false"
            run["os"] = f"other-os-{index}"
            run["gpu"] = f"other-gpu-{index}"
    report = cb.evaluate(document(time=axis))

    comparison = report["axes"]["time"]["comparisons"]["premiere"]
    assert comparison["verdict"] == cb.UNMEASURED
    assert comparison["pairs"] == 0
    assert report["axes"]["time"]["verdict"] == cb.UNMEASURED
    premiere_excluded = [item for item in report["axes"]["time"]["excluded_runs"] if item["product"] == "premiere"]
    assert len(premiere_excluded) == 20
    assert premiere_excluded[0]["reasons"] == ["comparable은 true 또는 false(불리언)여야 함"]


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_comparable_must_be_boolean(value):
    axis = time_axis()
    if value is None:
        del axis["runs"][0]["comparable"]
    else:
        axis["runs"][0]["comparable"] = value
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["excluded_runs"][0]["index"] == 0
    assert report["axes"]["time"]["verdict"] == cb.UNMEASURED


@pytest.mark.parametrize(
    ("field", "value"),
    [("settings", True), ("settings", "preset"), ("settings", ["a"]), ("product_version", 1.2), ("gpu", True), ("review_log", 7)],
)
def test_evidence_field_types_are_enforced(field, value):
    axis = time_axis()
    axis["runs"][0][field] = value
    report = cb.evaluate(document(time=axis))

    excluded = report["axes"]["time"]["excluded_runs"]
    assert excluded[0]["index"] == 0
    assert excluded[0]["reasons"][0].startswith("증거 형식 오류")
    assert report["axes"]["time"]["verdict"] == cb.UNMEASURED


@pytest.mark.parametrize("field", cb.ENVIRONMENT_FIELDS)
def test_pairs_from_different_environments_are_excluded(field):
    axis = time_axis()
    for run in axis["runs"]:
        if run["product"] == "firecut":
            run[field] = "different"
    report = cb.evaluate(document(time=axis))

    comparison = report["axes"]["time"]["comparisons"]["firecut"]
    assert comparison["pairs"] == 0
    assert comparison["verdict"] == cb.UNMEASURED
    assert f"측정 환경이 달라 비교 불가 ({field})" in comparison["reasons"][0]
    assert report["axes"]["time"]["comparisons"]["premiere"]["verdict"] == cb.PASS


def test_environment_comparison_ignores_case_and_whitespace():
    axis = time_axis()
    for run in axis["runs"]:
        if run["product"] == "recut":
            run["storage"] = "  Internal-NVMe "
    report = cb.evaluate(document(time=axis))

    assert report["axes"]["time"]["comparisons"]["recut"]["verdict"] == cb.PASS


def test_environment_check_applies_to_other_axes():
    recovery = recovery_axis()
    recovery["runs"][2]["machine_id"] = "bench-02"
    repeat = repeat_axis()
    for run in repeat["runs"]:
        if run["product"] == "cutback":
            run["gpu"] = "other"
    report = cb.evaluate(document(recovery=recovery, repeat_setup=repeat))

    assert report["axes"]["recovery"]["comparisons"]["recut"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["recovery"]["comparisons"]["makemyclip"]["verdict"] == cb.PASS
    assert report["axes"]["repeat_setup"]["comparisons"]["cutback"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["repeat_setup"]["comparisons"]["firecut"]["verdict"] == cb.PASS


# --- 반복 설정 축 -----------------------------------------------------------------


def test_repeat_setup_boundary_sixty_seconds():
    assert cb.evaluate(document(repeat_setup=repeat_axis(vea_seconds=60)))["axes"]["repeat_setup"]["verdict"] == cb.PASS
    report = cb.evaluate(document(repeat_setup=repeat_axis(vea_seconds=61)))

    assert report["axes"]["repeat_setup"]["vea"]["verdict"] == cb.FAIL
    assert report["axes"]["repeat_setup"]["verdict"] == cb.FAIL


def test_repeat_setup_first_source_of_channel_is_not_counted():
    axis = repeat_axis()
    for run in axis["runs"]:
        if run["source_id"] == "ep-00":
            run["source_order"] = 1
    report = cb.evaluate(document(repeat_setup=axis))

    assert report["axes"]["repeat_setup"]["vea"]["runs"] == 9
    assert report["axes"]["repeat_setup"]["vea"]["verdict"] == cb.UNMEASURED
    assert len(report["axes"]["repeat_setup"]["excluded_runs"]) == 3
    assert report["axes"]["repeat_setup"]["accepted_runs"] == 27


def test_repeat_setup_requires_one_channel():
    axis = repeat_axis()
    axis["runs"][0]["channel_id"] = "channel-b"
    report = cb.evaluate(document(repeat_setup=axis))

    assert report["axes"]["repeat_setup"]["vea"]["verdict"] == cb.UNMEASURED


def test_repeat_setup_no_advantage_when_competitor_is_as_fast():
    report = cb.evaluate(document(repeat_setup=repeat_axis(vea_seconds=40, competitor_seconds=40)))

    comparison = report["axes"]["repeat_setup"]["comparisons"]["cutback"]
    assert report["axes"]["repeat_setup"]["vea"]["verdict"] == cb.PASS
    assert comparison["verdict"] == cb.FAIL
    assert comparison["advantage"] is False


# --- 한국어 축 ---------------------------------------------------------------------


def test_korean_thirty_percent_reduction_boundary():
    assert cb.evaluate(document(korean=korean_axis(vea=(20, 14))))["axes"]["korean"]["vea"]["verdict"] == cb.PASS
    report = cb.evaluate(document(korean=korean_axis(vea=(20, 15))))

    assert report["axes"]["korean"]["vea"]["verdict"] == cb.FAIL
    assert report["axes"]["korean"]["vea"]["error_reduction"] == 0.25


def test_korean_requires_hundred_term_occurrences():
    report = cb.evaluate(document(korean=korean_axis(occurrences=99)))

    assert report["axes"]["korean"]["vea"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["korean"]["verdict"] == cb.UNMEASURED


def test_korean_zero_baseline_errors_must_stay_zero():
    passing = cb.evaluate(document(korean=korean_axis(vea=(0, 0), cutback=(0, 1), vrew=(0, 2))))
    failing = cb.evaluate(document(korean=korean_axis(vea=(0, 1))))

    assert passing["axes"]["korean"]["verdict"] == cb.PASS
    assert passing["axes"]["korean"]["vea"]["error_reduction"] is None
    assert failing["axes"]["korean"]["vea"]["verdict"] == cb.FAIL


def test_korean_any_general_word_miscorrection_increase_fails():
    report = cb.evaluate(document(korean=korean_axis(general_before=2, general_after=3)))

    assert report["axes"]["korean"]["vea"]["general_miscorrection_increase"] == 1
    assert report["axes"]["korean"]["verdict"] == cb.FAIL


def test_korean_competitor_with_fewer_errors_means_no_advantage():
    report = cb.evaluate(document(korean=korean_axis(vea=(20, 10), cutback=(20, 9))))

    assert report["axes"]["korean"]["comparisons"]["cutback"]["verdict"] == cb.FAIL
    assert report["axes"]["korean"]["comparisons"]["vrew"]["verdict"] == cb.PASS


def test_korean_different_term_sets_are_not_compared():
    axis = korean_axis()
    axis["runs"][2]["term_set_id"] = "terms-v2"
    report = cb.evaluate(document(korean=axis))

    assert report["axes"]["korean"]["comparisons"]["vrew"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["korean"]["comparisons"]["vrew"]["pairs"] == 0


def test_reviewer_repro_korean_occurrence_mismatch_is_not_pass():
    axis = korean_axis()
    axis["runs"][0]["term_occurrences"] = 100
    axis["runs"][1]["term_occurrences"] = 100
    vrew = axis["runs"][2]
    vrew.update(term_occurrences=2, baseline_term_errors=2, glossary_term_errors=2)
    report = cb.evaluate(document(korean=axis))

    comparison = report["axes"]["korean"]["comparisons"]["vrew"]
    assert comparison["verdict"] == cb.UNMEASURED
    assert comparison["advantage"] is None
    assert comparison["pairs"] == 0
    assert "정답 용어 출현 수 불일치 (VEA 100회 / 경쟁 제품 2회)" in comparison["reasons"][0]
    assert report["axes"]["korean"]["comparisons"]["cutback"]["verdict"] == cb.PASS
    assert report["axes"]["korean"]["verdict"] == cb.UNMEASURED


def test_korean_valid_pairs_below_hundred_occurrences_are_unmeasured():
    axis = {
        "runs": [
            korean_run("vea", 10, 5, occurrences=60, source="a"),
            korean_run("vrew", 10, 9, occurrences=60, source="a"),
            korean_run("vea", 10, 5, occurrences=60, source="b"),
            korean_run("vrew", 10, 9, occurrences=59, source="b"),
            korean_run("cutback", 10, 9, occurrences=60, source="a"),
            korean_run("cutback", 10, 9, occurrences=60, source="b"),
        ]
    }
    report = cb.evaluate(document(korean=axis))

    assert report["axes"]["korean"]["vea"]["verdict"] == cb.PASS
    vrew = report["axes"]["korean"]["comparisons"]["vrew"]
    assert vrew["pairs"] == 1
    assert vrew["verdict"] == cb.UNMEASURED
    assert any("60회" in reason for reason in vrew["reasons"])
    assert report["axes"]["korean"]["comparisons"]["cutback"]["verdict"] == cb.PASS


def test_korean_rejects_error_count_above_occurrences():
    axis = korean_axis()
    axis["runs"][0]["baseline_term_errors"] = 500
    report = cb.evaluate(document(korean=axis))

    assert report["axes"]["korean"]["excluded_runs"][0]["product"] == "vea"


# --- 복구 축 -----------------------------------------------------------------------


def test_recovery_advantage_only_when_faster_and_r6_holds():
    report = cb.evaluate(document(recovery=recovery_axis(vea_seconds=250)))

    assert report["axes"]["recovery"]["comparisons"]["makemyclip"]["verdict"] == cb.PASS
    assert report["axes"]["recovery"]["comparisons"]["recut"]["verdict"] == cb.FAIL
    assert report["axes"]["recovery"]["comparisons"]["recut"]["advantage"] is False


def test_recovery_r6_failure_blocks_any_advantage():
    broken = dict(R6_OK, artifact_hashes_verified=False)
    report = cb.evaluate(document(recovery=recovery_axis(vea_seconds=1, r6=broken)))

    assert report["axes"]["recovery"]["vea"]["verdict"] == cb.FAIL
    assert all(item["advantage"] is False for item in report["axes"]["recovery"]["comparisons"].values())


def test_recovery_missing_r6_record_excludes_vea_run():
    axis = recovery_axis()
    del axis["runs"][0]["r6_integrity"]
    report = cb.evaluate(document(recovery=axis))

    assert report["axes"]["recovery"]["vea"]["verdict"] == cb.UNMEASURED
    assert "R6" in report["axes"]["recovery"]["excluded_runs"][0]["reasons"][0]


def test_recovery_requires_three_hour_source_and_same_interruption_point():
    short = recovery_axis()
    for run in short["runs"]:
        run["source_duration_seconds"] = 10_799
    assert cb.evaluate(document(recovery=short))["axes"]["recovery"]["verdict"] == cb.UNMEASURED

    shifted = recovery_axis()
    shifted["runs"][1]["interrupted_at_seconds"] = 5_500
    report = cb.evaluate(document(recovery=shifted))
    assert report["axes"]["recovery"]["comparisons"]["makemyclip"]["verdict"] == cb.UNMEASURED
    assert report["axes"]["recovery"]["comparisons"]["recut"]["verdict"] == cb.PASS


def test_recovery_reports_reprocessed_range():
    report = cb.evaluate(document(recovery=recovery_axis()))

    assert report["axes"]["recovery"]["comparisons"]["recut"]["median_vea_reprocessed_seconds"] == 120


# --- CLI ---------------------------------------------------------------------------


def write(tmp_path: Path, payload) -> Path:
    path = tmp_path / "measurements.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_cli_exit_codes(tmp_path, capsys):
    assert cb.main(["summarize", str(write(tmp_path, full_passing_document()))]) == 0
    assert "AMO-16 비교 실측 판정: 합격" in capsys.readouterr().out

    failing = full_passing_document()
    failing["axes"]["time"] = time_axis(vea_seconds=900)
    assert cb.main(["summarize", str(write(tmp_path, failing))]) == 1

    assert cb.main(["summarize", str(TEMPLATE)]) == 3

    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    assert cb.main(["summarize", str(tmp_path / "broken.json")]) == 2
    assert "입력 오류" in capsys.readouterr().err


def test_cli_validate_lists_excluded_runs(capsys):
    assert cb.main(["validate", str(TEMPLATE)]) == 0
    output = capsys.readouterr().out
    assert "실측 기록 형식: 정상 (제외될 기록 13건)" in output


def test_cli_json_output_and_report_file_is_never_overwritten(tmp_path, capsys):
    source = write(tmp_path, full_passing_document())
    report_path = tmp_path / "reports" / "amo16.json"

    assert cb.main(["summarize", str(source), "--json", "--output", str(report_path)]) == 0
    printed = json.loads(capsys.readouterr().out)
    saved = json.loads(report_path.read_text(encoding="utf-8"))
    assert printed == saved
    assert saved["schema"] == cb.REPORT_SCHEMA

    report_path.write_text("keep", encoding="utf-8")
    assert cb.main(["summarize", str(source), "--output", str(report_path)]) == 2
    assert report_path.read_text(encoding="utf-8") == "keep"
    assert sorted(p.name for p in report_path.parent.iterdir()) == ["amo16.json"]


# --- 제품 합격(Product Acceptance)과 경쟁 우위(Competitive Advantage) 분리 ------------


def test_report_separates_product_acceptance_and_competitive_advantage():
    report = cb.evaluate(full_passing_document())

    assert report["product_acceptance"]["verdict"] == cb.PASS
    assert report["competitive_advantage"]["verdict"] == cb.PASS
    assert report["verdict"] == cb.PASS
    assert set(report["product_acceptance"]["axes"]) == set(cb.AXES)
    assert report["product_acceptance"]["axes"]["time"]["baselines"] == {"premiere": cb.PASS}
    competitive = report["competitive_advantage"]
    assert "premiere" not in competitive["axes"]["time"]["comparisons"]
    assert set(competitive["competitors"]) == {"firecut", "recut", "cutback", "vrew", "makemyclip"}
    assert {(c["axis"], c["competitor"]) for c in competitive["claims"]} == {
        (axis, competitor)
        for axis, competitors in cb.AXIS_COMPETITORS.items()
        for competitor in competitors
        if competitor not in cb.BASELINE_COMPARISONS.get(axis, ())
    }


def test_missing_competitor_measurements_do_not_block_product_acceptance():
    doc = document(
        time=time_axis(competitors=("premiere",)),
        repeat_setup={"runs": [run for run in repeat_axis()["runs"] if run["product"] == "vea"]},
        korean={"runs": [korean_run("vea", 20, 10)]},
        recovery={"runs": [recovery_run("vea", 60, r6=R6_OK)]},
    )
    report = cb.evaluate(doc)

    assert report["product_acceptance"]["verdict"] == cb.PASS
    assert report["competitive_advantage"]["verdict"] == cb.UNMEASURED
    assert report["competitive_advantage"]["claims"] == []
    assert report["competitive_advantage"]["axes"]["korean"]["unmeasured"] == ["cutback", "vrew"]
    # 이전 방식 종합 판정은 그대로 미측정으로 남는다.
    assert report["verdict"] == cb.UNMEASURED


def test_slower_than_one_competitor_fails_only_competitive_advantage():
    doc = full_passing_document()
    doc["axes"]["recovery"] = recovery_axis(vea_seconds=250, makemyclip=300, recut=200)
    report = cb.evaluate(doc)

    assert report["product_acceptance"]["verdict"] == cb.PASS
    assert report["product_acceptance"]["axes"]["recovery"]["verdict"] == cb.PASS
    competitive = report["competitive_advantage"]
    assert competitive["verdict"] == cb.FAIL
    assert competitive["axes"]["recovery"]["claimable"] == ["makemyclip"]
    assert competitive["axes"]["recovery"]["not_advantaged"] == ["recut"]
    assert competitive["competitors"]["recut"] == {"verdict": cb.FAIL, "axes": {"time": cb.PASS, "recovery": cb.FAIL}}
    assert {"axis": "recovery", "competitor": "recut"} not in competitive["claims"]
    assert report["verdict"] == cb.FAIL


def test_time_competitor_shortfall_does_not_block_product_but_premiere_baseline_does():
    doc = full_passing_document()
    runs = []
    for index in range(20):
        source = f"src-{index:02d}"
        runs += [
            time_run("vea", source, 400),
            time_run("premiere", source, 1000),
            time_run("firecut", source, 500),
            time_run("recut", source, 1000),
        ]
    doc["axes"]["time"] = {"runs": runs}
    report = cb.evaluate(doc)
    assert report["product_acceptance"]["axes"]["time"]["verdict"] == cb.PASS
    assert report["competitive_advantage"]["axes"]["time"]["not_advantaged"] == ["firecut"]

    doc["axes"]["time"] = time_axis(competitors=("firecut", "recut"))
    report = cb.evaluate(doc)
    product_time = report["product_acceptance"]["axes"]["time"]
    assert product_time["verdict"] == cb.UNMEASURED
    assert product_time["baselines"] == {"premiere": cb.UNMEASURED}
    assert any(reason.startswith("기준선 Premiere Pro") for reason in product_time["reasons"])
    assert report["competitive_advantage"]["axes"]["time"]["verdict"] == cb.PASS


def test_vea_own_failure_fails_both_product_and_competitive():
    doc = full_passing_document()
    doc["axes"]["recovery"] = recovery_axis(r6={**R6_OK, "source_unchanged": False})
    report = cb.evaluate(doc)

    assert report["product_acceptance"]["axes"]["recovery"]["verdict"] == cb.FAIL
    assert report["product_acceptance"]["verdict"] == cb.FAIL
    assert report["competitive_advantage"]["axes"]["recovery"]["not_advantaged"] == ["makemyclip", "recut"]


def test_template_leaves_both_verdicts_unmeasured():
    report = cb.evaluate(json.loads(TEMPLATE.read_text(encoding="utf-8")))

    assert report["product_acceptance"]["verdict"] == cb.UNMEASURED
    assert report["competitive_advantage"]["verdict"] == cb.UNMEASURED
    assert report["competitive_advantage"]["claims"] == []


def test_gate_verdict_selects_the_requested_decision():
    doc = full_passing_document()
    doc["axes"]["recovery"] = recovery_axis(vea_seconds=250)
    report = cb.evaluate(doc)

    assert cb.gate_verdict(report) == cb.PASS
    assert cb.gate_verdict(report, cb.PRODUCT_GATE) == cb.PASS
    assert cb.gate_verdict(report, cb.COMPETITIVE_GATE) == cb.FAIL
    assert cb.gate_verdict(report, cb.COMBINED_GATE) == cb.FAIL
    with pytest.raises(ValueError):
        cb.gate_verdict(report, "unknown")


def test_cli_gate_controls_exit_code(tmp_path, capsys):
    doc = full_passing_document()
    doc["axes"]["recovery"] = recovery_axis(vea_seconds=250)
    source = write(tmp_path, doc)

    assert cb.main(["summarize", str(source)]) == 0
    output = capsys.readouterr().out
    assert "AMO-16 제품 합격(Product Acceptance): 합격" in output
    assert "AMO-16 경쟁 우위(Competitive Advantage): 불합격" in output
    assert "AMO-16 비교 실측 판정: 불합격" in output
    assert "복구 대 MakeMyClip" in output
    assert cb.main(["summarize", str(source), "--gate", "product"]) == 0
    assert cb.main(["summarize", str(source), "--gate", "competitive"]) == 1
    assert cb.main(["summarize", str(source), "--gate", "combined"]) == 1

    vea_only = document(
        time=time_axis(competitors=("premiere",)),
        repeat_setup={"runs": [run for run in repeat_axis()["runs"] if run["product"] == "vea"]},
        korean={"runs": [korean_run("vea", 20, 10)]},
        recovery={"runs": [recovery_run("vea", 60, r6=R6_OK)]},
    )
    source = write(tmp_path, vea_only)
    assert cb.main(["summarize", str(source)]) == 0
    assert cb.main(["summarize", str(source), "--gate", "competitive"]) == 3
    assert cb.main(["summarize", str(source), "--gate", "combined"]) == 3
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cb.main(["summarize", str(source), "--gate", "bogus"])


def test_protocol_document_describes_both_decisions_and_gate():
    text = PROTOCOL.read_text(encoding="utf-8")
    for phrase in ("Product Acceptance", "Competitive Advantage", "--gate", "기준선"):
        assert phrase in text


def test_format_report_first_line_stays_the_legacy_combined_verdict(tmp_path, capsys):
    doc = full_passing_document()
    doc["axes"]["recovery"] = recovery_axis(vea_seconds=250)
    source = write(tmp_path, doc)

    for gate in (None, "product", "competitive", "combined"):
        argv = ["summarize", str(source)] + ([] if gate is None else ["--gate", gate])
        cb.main(argv)
        lines = capsys.readouterr().out.splitlines()
        assert lines[0] == "AMO-16 비교 실측 판정: 불합격"
        assert lines[1] == "AMO-16 제품 합격(Product Acceptance): 합격"
        assert lines[2] == "AMO-16 경쟁 우위(Competitive Advantage): 불합격"

    assert cb.format_report(cb.evaluate(full_passing_document())).splitlines()[0] == "AMO-16 비교 실측 판정: 합격"
    template = cb.format_report(cb.evaluate(json.loads(TEMPLATE.read_text(encoding="utf-8"))))
    assert template.splitlines()[0] == "AMO-16 비교 실측 판정: 미측정"
