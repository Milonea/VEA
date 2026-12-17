"""Self-contained sample project for first runs (R7, AMO-11).

``vea sample create <folder>`` synthesizes a short clip with FFmpeg's
built-in test sources (no downloaded or copyrighted media), writes a sample
client request and a ``sample.json`` manifest listing the exact next
commands. The folder must be new or empty so nothing is overwritten.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

from . import __version__

SCHEMA = "vea-sample-project-v1"
SOURCE_NAME = "sample_source.mkv"
INSTRUCTIONS_NAME = "instructions.txt"
MANIFEST_NAME = "sample.json"
README_NAME = "README.txt"
PROJECT_NAME = "project"
DURATION_SECONDS = 8
FPS = 30
INSTRUCTIONS = (
    "00:00:00~00:00:02 유지\n"
    "00:00:03~00:00:05 유지\n"
    "00:00:06~00:00:08 유지\n"
)
EXPECTED_SEGMENTS = [(0, 60), (90, 150), (180, 240)]  # source frames kept at 30 fps
README = """VEA 샘플 프로젝트 / VEA sample project

[한국어]
이 폴더의 영상은 FFmpeg 시험 신호로 만든 합성 영상입니다(실제 촬영본·저작물 아님).
이 폴더에서 다음 명령으로 러프컷을 만들어 보세요. 출력은 project 폴더에 생깁니다.
  {command}
결과 확인: project/04_ROUGHCUT/roughcut.xml 을 Premiere에서 가져오기, project/10_REPORTS/validation.md 확인.
문제가 있으면: vea setup check, vea recover <오류 코드>

[English]
The clip in this folder is synthesized from FFmpeg test signals (no real footage or copyrighted media).
From this folder, create a rough cut with the command below. Output goes to the project folder.
  {command}
Check the result: import project/04_ROUGHCUT/roughcut.xml into Premiere and read project/10_REPORTS/validation.md.
If something fails: vea setup check, vea recover <error code>
"""


class SampleError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def prepare_arguments(folder: Path) -> list[str]:
    return [
        "prepare",
        "--source", str(folder / SOURCE_NAME),
        "--instructions-file", str(folder / INSTRUCTIONS_NAME),
        "--project-dir", str(folder / PROJECT_NAME),
        "--transcribe-streams", "1",
        "--output-streams", "1",
    ]


def _display_command(folder: Path) -> str:
    arguments = prepare_arguments(Path("."))
    return "vea " + " ".join(f'"{item}"' if " " in item else item for item in arguments)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_sample(
    folder: str | Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    target = Path(folder).expanduser()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise SampleError("SAMPLE_TARGET_NOT_EMPTY", "비어 있지 않은 폴더나 파일에는 샘플을 만들지 않습니다.")
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        raise SampleError("FFMPEG_MISSING", "샘플 영상 합성에 ffmpeg가 필요합니다.")
    if not which("ffprobe"):
        raise SampleError("FFPROBE_MISSING", "샘플 실행에 ffprobe가 필요합니다.")
    target.mkdir(parents=True, exist_ok=True)
    source = target / SOURCE_NAME
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
        "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={FPS}:duration={DURATION_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={DURATION_SECONDS}",
        "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=48000:duration={DURATION_SECONDS}",
        "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0", "-t", str(DURATION_SECONDS),
        "-c:v", "mpeg4", "-q:v", "8", "-c:a", "pcm_s16le",
        "-metadata:s:a:0", "title=Voice", "-metadata:s:a:1", "title=BGM",
        str(source),
    ]
    try:
        completed = runner(command, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SampleError("FFMPEG_NOT_RUNNABLE", f"샘플 영상 합성 실패: {type(exc).__name__}") from None
    if completed.returncode != 0 or not source.is_file():
        raise SampleError("FFMPEG_NOT_RUNNABLE", "샘플 영상 합성에 실패했습니다.")
    (target / INSTRUCTIONS_NAME).write_text(INSTRUCTIONS, encoding="utf-8")
    display = _display_command(target)
    (target / README_NAME).write_text(README.format(command=display), encoding="utf-8")
    manifest = {
        "schema": SCHEMA,
        "vea_version": __version__,
        "media_origin": "ffmpeg_lavfi_synthetic",
        "files": [
            {"name": SOURCE_NAME, "role": "source", "sha256": _sha256(source)},
            {"name": INSTRUCTIONS_NAME, "role": "client_request", "sha256": _sha256(target / INSTRUCTIONS_NAME)},
            {"name": README_NAME, "role": "guide", "sha256": _sha256(target / README_NAME)},
        ],
        "media": {"duration_seconds": DURATION_SECONDS, "fps": FPS, "video_streams": 1, "audio_streams": 2},
        "next_commands": [display, "vea report project", "vea verify project"],
        "expected": {
            "project_folder": PROJECT_NAME,
            "kept_source_frames": [list(item) for item in EXPECTED_SEGMENTS],
            "outputs": ["04_ROUGHCUT/roughcut.xml", "04_ROUGHCUT/edit_map.json", "10_REPORTS/validation.md"],
        },
    }
    (target / MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest
