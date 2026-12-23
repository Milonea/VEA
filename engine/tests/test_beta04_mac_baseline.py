"""Check the public AMO-46 evidence without media, a model or a Mac."""

import json
from pathlib import Path
from statistics import median

from vea import competitor_comparison as cc

BASE = Path(__file__).resolve().parents[2] / "docs/benchmark/beta-04-mac"


def test_mac_baseline_is_one_source_without_external_claims():
    document = cc.load_measurements(BASE / "measurements.json")
    (run,) = document["runs"]
    assert run["product"] == "vea"
    assert run["time"] is None and run["offline"] is None
    pending = document["external_status"]
    assert set(pending) == {*cc.COMPARED_PRODUCTS, "premiere_auto_transcribe"}
    assert set(pending.values()) == {"PENDING_EXTERNAL_MEASUREMENT"}

    review = json.loads((BASE / run["review_log"]).read_text(encoding="utf-8"))
    assert run["source_id"] == "sha256-" + review["source_sha256"]
    trials = review["trials"]
    local = run["local_processing"]
    assert len(trials) == local["repetitions"] == 3
    assert median(t["total_seconds"] for t in trials) == local["median_total_seconds"]
    assert (
        median(t["child_cpu_seconds"] for t in trials)
        == local["median_child_cpu_seconds"]
    )
    for trial, output in zip(trials, review["postprocessing"]["outputs"], strict=True):
        assert trial["cuts"] == run["cuts"]
        assert trial["subtitles"] == run["subtitles"]
        assert trial["backend"]["chunk_cache_hits"] == 0
        assert (
            sum(output["text_tokens_per_segment"]) == local["final_text_tokens_per_run"]
        )
        errors = [
            abs(a - b) * 30
            for a, b in zip(
                review["reference_edges_seconds"],
                trial["subtitle_edges_seconds"],
                strict=True,
            )
        ]
        assert max(errors) == trial["subtitles"]["max_timing_error_frames"]

    report = cc.evaluate(document)
    assert report["accepted_runs"] == 1
    assert not report["excluded_runs"] and not report["excluded_measurements"]
    assert (
        not report["matrix"]
        and not report["claims"]
        and not report["baseline_advantages"]
    )
    assert json.loads((BASE / "report.json").read_text(encoding="utf-8")) == report
