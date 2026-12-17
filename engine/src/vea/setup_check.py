"""Installation environment check with per-error recovery codes (R7, AMO-11).

``vea setup check`` runs a fixed list of checks. Each result is ``pass``,
``warn`` (a feature is limited) or ``fail`` (VEA cannot run). Every non-pass
result carries a code from ``vea.recovery.CATALOG``. Nothing here uses the
network or changes user files; the write probe creates and removes one
temporary file in a folder VEA already owns.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from . import __version__
from . import distribution_build
from . import licensing
from .environment import _module_available
from .workspace import WorkspaceError, resolve_workspace

SCHEMA = "vea-setup-check-v1"
MIN_PYTHON = (3, 11)
LOW_DISK_BYTES = 5 * 1024**3
CHECK_IDS = (
    "python_version",
    "ffmpeg",
    "ffprobe",
    "ffmpeg_runs",
    "transcriber",
    "workspace",
    "disk_space",
    "license_folder_writable",
    "license",
)


def _result(check_id: str, status: str, detail: str, code: str | None = None) -> dict[str, Any]:
    return {"id": check_id, "status": status, "code": code, "detail": detail}


def _ffmpeg_runs(binary: str, runner: Callable[..., Any]) -> tuple[bool, str]:
    try:
        completed = runner([binary, "-hide_banner", "-version"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}"
    if completed.returncode != 0:
        return False, f"종료 코드 {completed.returncode}"
    first = (completed.stdout or "").splitlines()[:1]
    return True, first[0].strip() if first else "ffmpeg"


def _probe_writable(folder: Path) -> bool:
    """Create the folder if needed and write/remove one temporary file."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".vea-write-probe-", delete=True) as handle:
            handle.write(b"ok")
            handle.flush()
        return True
    except OSError:
        return False


def run_checks(
    *,
    config: Mapping[str, Any] | None = None,
    workspace_root: str | Path | None = None,
    license_folder: Path | None = None,
    keyring: Mapping[str, licensing.TrustedKey] | None = None,
    now: datetime | None = None,
    which: Callable[[str], str | None] | None = None,
    runner: Callable[..., Any] | None = None,
    python_version: tuple[int, int] | None = None,
    module_available: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    which = which or shutil.which
    runner = runner or subprocess.run
    module_available = module_available or _module_available
    checks: list[dict[str, Any]] = []
    version = python_version or (sys.version_info.major, sys.version_info.minor)
    if tuple(version) >= MIN_PYTHON:
        checks.append(_result("python_version", "pass", f"Python {version[0]}.{version[1]}"))
    else:
        checks.append(_result("python_version", "fail", f"Python {version[0]}.{version[1]} < 3.11", "PYTHON_VERSION_UNSUPPORTED"))

    ffmpeg, ffprobe = which("ffmpeg"), which("ffprobe")
    checks.append(_result("ffmpeg", "pass", "PATH에서 찾음") if ffmpeg else _result("ffmpeg", "fail", "PATH에 없음", "FFMPEG_MISSING"))
    checks.append(_result("ffprobe", "pass", "PATH에서 찾음") if ffprobe else _result("ffprobe", "fail", "PATH에 없음", "FFPROBE_MISSING"))
    if ffmpeg:
        runs, detail = _ffmpeg_runs(ffmpeg, runner)
        checks.append(_result("ffmpeg_runs", "pass" if runs else "fail", detail, None if runs else "FFMPEG_NOT_RUNNABLE"))
    else:
        checks.append(_result("ffmpeg_runs", "skip", "FFmpeg 없음"))

    if module_available("faster_whisper"):
        checks.append(_result("transcriber", "pass", "faster-whisper 설치됨"))
    else:
        checks.append(_result("transcriber", "warn", "faster-whisper 미설치(전사 제외 기능은 사용 가능)", "TRANSCRIBER_NOT_INSTALLED"))

    disk_target: Path = Path.cwd()
    try:
        workspace = resolve_workspace(config=config, explicit_root=workspace_root)
    except WorkspaceError:
        checks.append(_result("workspace", "warn", "작업 폴더 미연결(--project-dir로 지정 가능)", "WORKSPACE_UNRESOLVED"))
    else:
        disk_target = Path(workspace.projects_root)
        checks.append(_result("workspace", "pass", "작업 폴더 연결됨"))

    probe = disk_target if disk_target.exists() else disk_target.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        checks.append(_result("disk_space", "skip", "여유 공간 확인 불가"))
    else:
        gib = free / 1024**3
        if free < LOW_DISK_BYTES:
            checks.append(_result("disk_space", "warn", f"여유 {gib:.1f} GiB", "DISK_SPACE_LOW"))
        else:
            checks.append(_result("disk_space", "pass", f"여유 {gib:.1f} GiB"))

    folder = license_folder or licensing.license_home()
    if _probe_writable(folder):
        checks.append(_result("license_folder_writable", "pass", "라이선스 폴더에 쓸 수 있음"))
    else:
        checks.append(_result("license_folder_writable", "fail", "라이선스 폴더에 쓸 수 없음", "WRITE_PERMISSION_DENIED"))

    try:
        status = licensing.check_installed(home=folder, keyring=keyring, now=now, record=False)
    except licensing.LicenseError as error:
        status = licensing.LicenseStatus(valid=False, code=error.code, detail=error.detail)
    required = distribution_build.REQUIRE_LICENSE
    if status.valid:
        days = f", {status.days_remaining}일 남음" if status.days_remaining is not None else ""
        checks.append(_result("license", "pass", f"{status.edition} 라이선스 인증됨{days}"))
    elif not required and status.code == "LICENSE_MISSING":
        checks.append(_result("license", "pass", "공개 소스 빌드: 라이선스 불필요"))
    else:
        checks.append(_result("license", "fail" if required else "warn", status.detail or "", status.code))

    failed = [item for item in checks if item["status"] == "fail"]
    warned = [item for item in checks if item["status"] == "warn"]
    return {
        "schema": SCHEMA,
        "vea_version": __version__,
        "build_channel": distribution_build.BUILD_CHANNEL,
        "license_required": required,
        "platform": {"system": sys.platform, "python": f"{version[0]}.{version[1]}"},
        "status": "fail" if failed else ("warn" if warned else "pass"),
        "checks": checks,
        "recovery_codes": [item["code"] for item in checks if item["code"]],
    }


def exit_code(report: Mapping[str, Any]) -> int:
    return 2 if report["status"] == "fail" else 0

