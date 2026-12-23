"""Measure VEA on one generated Korean clip. Run in a fresh directory outside the repo."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from array import array
from datetime import UTC, datetime
from pathlib import Path

from vea import __version__

LINES = (
    "오늘은 영상 편집에 필요한 세 가지 방법을 알아보겠습니다.",
    "먼저 원본을 확인하고 필요한 장면만 순서대로 연결합니다.",
    "마지막으로 자막이 목소리에 맞게 나오는지 확인하세요.",
)
KEEP = [(0, 240), (330, 570), (660, 900)]
FPS = 30
RATE = 48000


def make_source(folder: Path) -> tuple[Path, list[float]]:
    """Place each utterance 0.5s into its slot. Locate speech before running VEA."""
    pcm = array("h", [0]) * (30 * RATE)
    edges = []
    for index, (line, (start, end)) in enumerate(zip(LINES, KEEP, strict=True)):
        voice = folder / f"voice-{index}.aiff"
        subprocess.run(
            ["say", "-v", "Yuna", "-r", "160", "-o", voice, line], check=True
        )
        samples = array(
            "h",
            subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    voice,
                    "-ar",
                    str(RATE),
                    "-ac",
                    "1",
                    "-f",
                    "s16le",
                    "-",
                ]
            ),
        )
        offset = start * RATE // FPS + RATE // 2
        if offset + len(samples) > end * RATE // FPS:
            raise ValueError("합성 음성이 유지 구간을 초과합니다.")
        pcm[offset : offset + len(samples)] = samples
        active = [i for i, value in enumerate(samples) if abs(value) >= 328]
        base = index * 8 + 0.5
        edges.extend([base + active[0] / RATE, base + (active[-1] + 1) / RATE])

    source = folder / "ko.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-n",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=30",
            "-f",
            "s16le",
            "-ar",
            str(RATE),
            "-ac",
            "1",
            "-i",
            "-",
            "-c:v",
            "mpeg4",
            "-q:v",
            "8",
            "-c:a",
            "pcm_s16le",
            "-fflags",
            "+bitexact",
            source,
        ],
        input=pcm.tobytes(),
        check=True,
    )
    return source, [edges[0], edges[-1]]


def distance(reference: str, result: str) -> int:
    row = list(range(len(result) + 1))
    for a in reference:
        prev = row
        row = [prev[0] + 1]
        for j, b in enumerate(result):
            row.append(min(row[-1] + 1, prev[j + 1] + 1, prev[j] + (a != b)))
    return row[-1]


def measure(source: Path, project: Path, edges: list[float]) -> dict:
    instructions = (
        "00:00:00~00:00:08 유지\n00:00:11~00:00:19 유지\n00:00:22~00:00:30 유지"
    )
    commands = [
        [
            "prepare",
            "--source",
            source,
            "--project-dir",
            project,
            "--instructions",
            instructions,
            "--transcribe-streams",
            "1",
            "--output-streams",
            "1",
        ],
        [
            "transcribe",
            project,
            "--model",
            "small",
            "--device",
            "cpu",
            "--compute-type",
            "int8",
            "--language",
            "ko",
            "--beam-size",
            "5",
            "--word-timestamps",
        ],
    ]
    elapsed = []
    started = datetime.now(UTC).isoformat()
    before = os.times()
    for args in commands:
        start = time.perf_counter()
        subprocess.run(
            [sys.executable, "-m", "vea", *args], check=True, stdout=subprocess.DEVNULL
        )
        elapsed.append(time.perf_counter() - start)
    after = os.times()
    cpu = (
        after.children_user
        - before.children_user
        + after.children_system
        - before.children_system
    )

    edit = json.loads(
        (project / "04_ROUGHCUT/edit_map.json").read_text(encoding="utf-8")
    )
    kept = [(c["source_in_frame"], c["source_out_frame"]) for c in edit["clips"]]
    if kept != sorted(kept) or edit["fps"] != {"numerator": FPS, "denominator": 1}:
        raise ValueError("순서 또는 프레임 레이트가 달라 비교할 수 없습니다.")
    removed = [
        (a, b)
        for (_, a), (b, _) in zip([(0, 0), *kept], [*kept, (900, 900)], strict=True)
        if a < b
    ]
    expected = {(240, 330), (570, 660)}

    transcript = json.loads(
        (project / "07_TRANSCRIPTS/transcript.json").read_text(encoding="utf-8")
    )
    meta = transcript["metadata"]
    if (
        meta["model"],
        meta["device"],
        meta["compute_type"],
        meta["chunk_cache_hits"],
    ) != ("small", "cpu", "int8", 0):
        raise ValueError("다른 모델 또는 캐시가 사용되었습니다.")
    segments = transcript["segments"]
    text = "".join(s["text"] for s in segments)
    ref = "".join("".join(LINES).split())
    observed = [segments[0]["start"], segments[-1]["end"]]
    return {
        "started_utc": started,
        "prepare_seconds": round(elapsed[0], 6),
        "transcribe_seconds": round(elapsed[1], 6),
        "total_seconds": round(sum(elapsed), 6),
        "child_cpu_seconds": round(cpu, 6),
        "kept_source_frames": kept,
        "removed_source_frames": removed,
        "cuts": {
            "reference_cut_ranges": len(expected),
            "true_positive_cuts": len(expected.intersection(removed)),
            "false_positive_cuts": len(set(removed) - expected),
            "false_negative_cuts": len(expected.difference(removed)),
            "required_keep_ranges_total": len(KEEP),
            "required_keep_ranges_missed": len(set(KEEP).difference(kept)),
        },
        "transcript_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "subtitle_edges_seconds": observed,
        "subtitles": {
            "reference_characters": len(ref),
            "character_errors": distance(ref, "".join(text.split())),
            "timing_checkpoints": len(edges),
            "max_timing_error_frames": max(
                abs(a - b) * FPS for a, b in zip(edges, observed, strict=True)
            ),
        },
        "backend": {
            k: meta[k]
            for k in (
                "backend",
                "backend_version",
                "model",
                "device",
                "compute_type",
                "chunk_cache_hits",
            )
        },
    }


def inspect_outputs(folder: Path) -> dict:
    """Count final text tokens locally, outside the timed CLI invocations."""
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer

    tokenizer_path = hf_hub_download(
        "Systran/faster-whisper-small", "tokenizer.json", local_files_only=True
    )
    tokenizer = Tokenizer.from_file(tokenizer_path)
    outputs = []
    for index in range(1, 4):
        project = folder / f"project-{index}"
        data = json.loads(
            (project / "07_TRANSCRIPTS/transcript.json").read_text(encoding="utf-8")
        )
        segments = data["segments"]
        outputs.append(
            {
                "text_tokens_per_segment": [
                    len(tokenizer.encode(s["text"], add_special_tokens=False).ids)
                    for s in segments
                ],
                "subtitle_crossings_seconds": [
                    t
                    for t in (8, 16)
                    if any(s["start"] < t < s["end"] for s in segments)
                ],
            }
        )
    return {
        "model_file": {
            "name": Path(tokenizer_path).name,
            "sha256": hashlib.sha256(Path(tokenizer_path).read_bytes()).hexdigest(),
        },
        "outputs": outputs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder.resolve()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        parser.error("Apple Silicon Mac이 필요합니다.")
    if folder.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("저장소 밖의 새 경로를 지정하세요.")
    folder.mkdir()
    os.environ.update(
        HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1"
    )
    source, edges = make_source(folder)
    evidence = {
        "vea": __version__,
        "python": platform.python_version(),
        "macos": platform.mac_ver()[0],
        "cpu": subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
        ).strip(),
        "ffmpeg": subprocess.check_output(["ffmpeg", "-version"], text=True).split()[2],
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "reference_edges_seconds": edges,
        "trials": [
            measure(source, folder / f"project-{i}", edges) for i in range(1, 4)
        ],
        "postprocessing": inspect_outputs(folder),
    }
    with (folder / "review.json").open("x", encoding="utf-8") as out:
        json.dump(evidence, out, ensure_ascii=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
