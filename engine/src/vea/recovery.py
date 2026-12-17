"""Per-error recovery guidance in Korean and English (R7, AMO-11).

Every code that ``vea setup check``, ``vea license`` and ``vea diagnostics``
can report has an entry here, so a user can fix the problem alone with
``vea recover <CODE>``. The install guides (docs/INSTALL.ko.md and
docs/INSTALL.en.md) list the same codes; a test keeps them in step.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

LANGUAGES = ("ko", "en")
LANGUAGE_ENV = "VEA_LANG"
GUIDE = {"ko": "docs/INSTALL.ko.md", "en": "docs/INSTALL.en.md"}
SUPPORT_ESCALATION = {
    "ko": "그래도 해결되지 않으면 `vea diagnostics export --output <파일.zip>`로 진단 묶음을 만들어 내용을 확인한 뒤 직접 전달하세요.",
    "en": "If it is still not fixed, create a diagnostics bundle with `vea diagnostics export --output <file.zip>`, review it, and send it yourself.",
}


@dataclass(frozen=True)
class RecoveryEntry:
    code: str
    severity: str  # "error" blocks the run; "warning" limits a feature
    exit_code: int
    text: Mapping[str, Mapping[str, Any]]


def _entry(code: str, severity: str, exit_code: int, ko: tuple[str, str, list[str]], en: tuple[str, str, list[str]]) -> RecoveryEntry:
    return RecoveryEntry(
        code,
        severity,
        exit_code,
        {
            "ko": {"title": ko[0], "cause": ko[1], "steps": ko[2]},
            "en": {"title": en[0], "cause": en[1], "steps": en[2]},
        },
    )


_ENTRIES = [
    # --- environment -------------------------------------------------------
    _entry(
        "PYTHON_VERSION_UNSUPPORTED", "error", 2,
        ("Python 버전이 낮습니다", "VEA는 Python 3.11 이상에서만 실행됩니다.",
         ["python.org에서 Python 3.11 이상을 설치합니다.", "설치 스크립트(install-macos.sh 또는 install-windows.ps1)를 다시 실행합니다.", "`vea setup check`로 다시 확인합니다."]),
        ("Python is too old", "VEA runs on Python 3.11 or later only.",
         ["Install Python 3.11 or later from python.org.", "Run the installer script (install-macos.sh or install-windows.ps1) again.", "Check again with `vea setup check`."]),
    ),
    _entry(
        "FFMPEG_MISSING", "error", 2,
        ("FFmpeg를 찾지 못했습니다", "원본 분석·음성 추출에 필요한 ffmpeg가 PATH에 없습니다.",
         ["macOS: `brew install ffmpeg`, Windows: `winget install Gyan.FFmpeg`로 설치합니다.", "터미널을 새로 열어 `ffmpeg -version`이 실행되는지 확인합니다.", "`vea setup check`로 다시 확인합니다."]),
        ("FFmpeg was not found", "ffmpeg, needed for media analysis and audio extraction, is not on PATH.",
         ["Install it: macOS `brew install ffmpeg`, Windows `winget install Gyan.FFmpeg`.", "Open a new terminal and confirm `ffmpeg -version` runs.", "Check again with `vea setup check`."]),
    ),
    _entry(
        "FFPROBE_MISSING", "error", 2,
        ("FFprobe를 찾지 못했습니다", "원본 스트림 분석에 필요한 ffprobe가 PATH에 없습니다. 보통 FFmpeg와 함께 설치됩니다.",
         ["FFmpeg 전체 배포본을 설치합니다(FFMPEG_MISSING 안내와 같음).", "터미널을 새로 열어 `ffprobe -version`이 실행되는지 확인합니다.", "`vea setup check`로 다시 확인합니다."]),
        ("FFprobe was not found", "ffprobe, needed for stream analysis, is not on PATH. It usually ships with FFmpeg.",
         ["Install the full FFmpeg distribution (same as FFMPEG_MISSING).", "Open a new terminal and confirm `ffprobe -version` runs.", "Check again with `vea setup check`."]),
    ),
    _entry(
        "FFMPEG_NOT_RUNNABLE", "error", 2,
        ("FFmpeg를 실행할 수 없습니다", "ffmpeg 파일은 있지만 실행이 실패했습니다(권한, 손상, 보안 차단).",
         ["터미널에서 `ffmpeg -version`을 직접 실행해 오류를 확인합니다.", "macOS 보안 차단이면 시스템 설정 > 개인정보 보호 및 보안에서 허용합니다.", "FFmpeg를 다시 설치한 뒤 `vea setup check`를 실행합니다."]),
        ("FFmpeg cannot run", "The ffmpeg file exists but failed to run (permissions, damage, or a security block).",
         ["Run `ffmpeg -version` in a terminal to see the error.", "On macOS, allow it in System Settings > Privacy & Security if blocked.", "Reinstall FFmpeg, then run `vea setup check`."]),
    ),
    _entry(
        "TRANSCRIBER_NOT_INSTALLED", "warning", 0,
        ("로컬 전사 엔진이 설치되지 않았습니다", "faster-whisper가 없어 자동 전사를 쓸 수 없습니다. 러프컷·XML 생성은 됩니다.",
         ["macOS: `engine/scripts/install-macos.sh --with-whisper`를 실행합니다.", "Windows: `engine/scripts/install-windows.ps1 -WithWhisper`를 실행합니다(NVIDIA GPU는 `-WithCuda` 추가).", "`vea setup check`에서 경고가 사라졌는지 확인합니다."]),
        ("Local transcription engine is not installed", "faster-whisper is missing, so automatic transcription is unavailable. Rough cuts and XML still work.",
         ["macOS: run `engine/scripts/install-macos.sh --with-whisper`.", "Windows: run `engine/scripts/install-windows.ps1 -WithWhisper` (add `-WithCuda` for an NVIDIA GPU).", "Confirm the warning is gone in `vea setup check`."]),
    ),
    _entry(
        "WORKSPACE_UNRESOLVED", "warning", 0,
        ("영상 작업 폴더가 연결되지 않았습니다", "프로젝트를 만들 기본 폴더가 정해지지 않았습니다. 명령마다 `--project-dir`를 주면 됩니다.",
         ["`vea workspace init <폴더>`로 작업 폴더 manifest를 미리 봅니다.", "또는 명령마다 `--project-dir`를 지정합니다.", "`vea setup check`로 다시 확인합니다."]),
        ("No video workspace is connected", "No default project folder is set. Pass `--project-dir` to each command instead.",
         ["Preview a workspace manifest with `vea workspace init <folder>`.", "Or pass `--project-dir` to each command.", "Check again with `vea setup check`."]),
    ),
    _entry(
        "DISK_SPACE_LOW", "warning", 0,
        ("디스크 여유 공간이 부족합니다", "작업 폴더가 있는 디스크의 여유 공간이 5 GiB보다 적습니다.",
         ["필요 없는 파일을 정리하거나 여유 공간이 큰 디스크를 작업 폴더로 씁니다.", "원본 파일은 지우지 않습니다.", "`vea setup check`로 다시 확인합니다."]),
        ("Low disk space", "The disk holding the workspace has less than 5 GiB free.",
         ["Free space or use a larger disk for the workspace.", "Do not delete source media.", "Check again with `vea setup check`."]),
    ),
    _entry(
        "WRITE_PERMISSION_DENIED", "error", 2,
        ("폴더에 쓸 수 없습니다", "작업 폴더나 라이선스 폴더에 파일을 만들 권한이 없습니다.",
         ["폴더 권한(읽기 전용 디스크, 동기화 폴더 잠금)을 확인합니다.", "쓰기 가능한 폴더를 작업 폴더로 지정합니다.", "`vea setup check`로 다시 확인합니다."]),
        ("Cannot write to a folder", "VEA lacks permission to create files in the workspace or license folder.",
         ["Check folder permissions (read-only disk, locked sync folder).", "Choose a writable folder as the workspace.", "Check again with `vea setup check`."]),
    ),
    # --- license ------------------------------------------------------------
    _entry(
        "LICENSE_MISSING", "error", 3,
        ("인증된 라이선스가 없습니다", "이 컴퓨터에서 라이선스를 인증한 적이 없습니다.",
         ["구매 또는 시험판 신청 후 받은 메일의 라이선스 파일(.json)을 저장합니다.", "`vea license activate <라이선스 파일>`을 실행합니다.", "`vea license status`로 인증 상태를 확인합니다."]),
        ("No activated license", "No license has been activated on this computer.",
         ["Save the license file (.json) from the purchase or trial email.", "Run `vea license activate <license file>`.", "Check with `vea license status`."]),
    ),
    _entry(
        "LICENSE_FILE_INVALID", "error", 3,
        ("라이선스 파일 형식이 맞지 않습니다", "파일이 잘렸거나 다른 파일입니다.",
         ["메일에 첨부된 원래 라이선스 파일을 다시 저장합니다(내용을 편집하지 않습니다).", "구매 페이지의 '라이선스 다시 받기'로 새 사본을 받습니다.", "`vea license activate <라이선스 파일>`을 다시 실행합니다."]),
        ("License file format is wrong", "The file is truncated or is not a license file.",
         ["Save the original attachment again without editing it.", "Download a fresh copy with 'Resend license' on the purchase page.", "Run `vea license activate <license file>` again."]),
    ),
    _entry(
        "LICENSE_SIGNATURE_INVALID", "error", 3,
        ("라이선스 서명이 맞지 않습니다", "라이선스 내용이 바뀌었거나 손상되었습니다.",
         ["라이선스 파일을 편집하지 않은 원본으로 바꿉니다.", "구매 페이지에서 새 사본을 받아 `vea license activate`를 다시 실행합니다."]),
        ("License signature does not match", "The license content was changed or damaged.",
         ["Replace it with the original, unedited license file.", "Download a fresh copy from the purchase page and run `vea license activate` again."]),
    ),
    _entry(
        "LICENSE_UNTRUSTED_KEY", "error", 3,
        ("이 빌드가 신뢰하지 않는 라이선스입니다", "다른 판매처·시험 환경의 라이선스이거나 이 설치본이 공개 소스 빌드입니다.",
         ["판매 페이지에서 받은 설치본(release 빌드)을 설치했는지 확인합니다.", "시험 환경 라이선스는 시험 환경에서만 사용합니다.", "`vea license status`로 다시 확인합니다."]),
        ("License key is not trusted by this build", "The license is from another seller or a sandbox, or this is the public source build.",
         ["Make sure you installed the release build from the store page.", "Use sandbox licenses only with the sandbox setup.", "Check again with `vea license status`."]),
    ),
    _entry(
        "LICENSE_PRODUCT_MISMATCH", "error", 3,
        ("다른 제품의 라이선스입니다", "이 라이선스는 VEA용이 아닙니다.",
         ["구매 메일에서 VEA 라이선스 파일을 찾아 `vea license activate`를 실행합니다."]),
        ("License is for another product", "This license is not for VEA.",
         ["Find the VEA license file in the purchase email and run `vea license activate`."]),
    ),
    _entry(
        "LICENSE_NOT_YET_VALID", "error", 3,
        ("아직 사용할 수 없는 라이선스입니다", "라이선스 시작 시각 전이거나 시스템 시계가 늦습니다.",
         ["시스템 날짜·시간과 시간대를 자동 설정으로 맞춥니다.", "시작 시각이 지난 뒤 `vea license status`로 다시 확인합니다."]),
        ("License is not valid yet", "Its start time has not arrived, or the system clock is behind.",
         ["Set the system date, time and time zone automatically.", "After the start time, check again with `vea license status`."]),
    ),
    _entry(
        "LICENSE_EXPIRED", "error", 3,
        ("라이선스가 만료되었습니다", "시험판 기간 또는 라이선스 유효 기간이 끝났습니다. 프로젝트 파일은 그대로 있습니다.",
         ["판매 페이지에서 구매하면 메일로 구매 라이선스 파일이 옵니다.", "`vea license activate <구매 라이선스 파일>`로 인증합니다.", "기존 프로젝트는 `vea resume <프로젝트>`로 이어서 진행합니다."]),
        ("License expired", "The trial or license period has ended. Your project files are unchanged.",
         ["Buy on the store page; the purchased license file arrives by email.", "Activate it with `vea license activate <purchased license file>`.", "Continue existing projects with `vea resume <project>`."]),
    ),
    _entry(
        "LICENSE_VERSION_NOT_COVERED", "error", 3,
        ("구매한 버전 범위를 넘는 업데이트입니다", "이 라이선스가 포함하는 최고 버전보다 새 VEA를 설치했습니다.",
         ["라이선스에 포함된 버전의 설치본을 다시 설치하거나", "판매 페이지에서 업데이트 라이선스를 받아 `vea license activate`를 실행합니다."]),
        ("This update is beyond your purchased versions", "The installed VEA is newer than the highest version your license covers.",
         ["Reinstall a version your license covers, or", "get an upgrade license from the store page and run `vea license activate`."]),
    ),
    _entry(
        "LICENSE_MACHINE_MISMATCH", "error", 3,
        ("다른 컴퓨터용 라이선스입니다", "라이선스 또는 인증 기록이 다른 컴퓨터에 묶여 있습니다(폴더 복사, 하드웨어 변경).",
         ["`vea license machine-code`로 이 컴퓨터의 코드를 확인합니다.", "판매 페이지의 '기기 변경'에서 새 코드로 라이선스를 다시 받습니다.", "`vea license activate <새 라이선스 파일>`을 실행합니다."]),
        ("License is for another computer", "The license or activation record is bound to another computer (copied folder, hardware change).",
         ["Get this computer's code with `vea license machine-code`.", "Reissue the license for the new code with 'Change device' on the store page.", "Run `vea license activate <new license file>`."]),
    ),
    _entry(
        "LICENSE_CLOCK_ROLLBACK", "error", 3,
        ("시스템 시각이 뒤로 돌아갔습니다", "마지막 확인 시각보다 24시간 넘게 이른 시각입니다.",
         ["시스템 날짜·시간을 자동 설정으로 맞춥니다.", "`vea license status`로 다시 확인합니다."]),
        ("System clock moved backwards", "The clock is more than 24 hours earlier than the last check.",
         ["Set the system date and time automatically.", "Check again with `vea license status`."]),
    ),
    _entry(
        "LICENSE_ACTIVATION_TAMPERED", "error", 3,
        ("인증 기록이 손상되었습니다", "라이선스 폴더의 installation.json이 손상되었거나 인증 기록이 라이선스와 맞지 않습니다.",
         ["원래 라이선스 파일로 `vea license activate <라이선스 파일>`을 다시 실행합니다(새 인증 기록을 씁니다)."]),
        ("Activation record is damaged", "installation.json in the license folder is damaged, or its activation record does not match the license.",
         ["Run `vea license activate <license file>` again with the original license file (writes a new record)."]),
    ),
    _entry(
        "LICENSE_DOWNGRADE_REFUSED", "error", 3,
        ("구매 라이선스를 시험판으로 바꾸지 않습니다", "유효한 구매 라이선스가 이미 인증되어 있습니다.",
         ["추가 작업이 필요 없습니다. `vea license status`로 구매 라이선스 상태를 확인합니다."]),
        ("A purchased license is not replaced by a trial", "A valid purchased license is already activated.",
         ["Nothing to do. Check the purchased license with `vea license status`."]),
    ),
    _entry(
        "LICENSE_INSTALL_BUSY", "error", 3,
        ("다른 VEA 실행이 라이선스를 쓰고 있습니다", "다른 창이나 작업에서 라이선스 인증 또는 확인이 진행 중입니다. 설치된 라이선스는 바뀌지 않았습니다.",
         ["다른 VEA 실행이 끝날 때까지 기다립니다.", "`vea license activate <라이선스 파일>`을 다시 실행합니다."]),
        ("Another VEA run is writing the license", "A license activation or check is running in another window or job. The installed license is unchanged.",
         ["Wait until the other VEA run finishes.", "Run `vea license activate <license file>` again."]),
    ),
    # --- sample project and diagnostics ---------------------------------------
    _entry(
        "SAMPLE_TARGET_NOT_EMPTY", "error", 2,
        ("샘플 폴더가 비어 있지 않습니다", "기존 파일을 덮어쓰지 않기 위해 비어 있거나 없는 폴더만 사용합니다.",
         ["새 폴더 이름으로 `vea sample create <새 폴더>`를 실행합니다."]),
        ("Sample folder is not empty", "To avoid overwriting files, only a new or empty folder is used.",
         ["Run `vea sample create <new folder>` with a new folder name."]),
    ),
    _entry(
        "DIAGNOSTICS_CONSENT_REQUIRED", "error", 2,
        ("진단 내보내기에 동의가 필요합니다", "동의 없이 진단 파일을 만들지 않습니다. 미리보기만 표시했습니다.",
         ["표시된 포함·제외 목록을 확인합니다.", "동의하면 `--yes`를 붙여 다시 실행합니다."]),
        ("Consent is needed to export diagnostics", "No diagnostics file is created without consent. Only a preview was shown.",
         ["Review the included and excluded items shown.", "If you agree, run again with `--yes`."]),
    ),
    _entry(
        "DIAGNOSTICS_OUTPUT_EXISTS", "error", 2,
        ("진단 파일이 이미 있습니다", "기존 파일을 덮어쓰지 않습니다.",
         ["다른 파일 이름으로 `--output`을 지정합니다."]),
        ("Diagnostics file already exists", "Existing files are never overwritten.",
         ["Pass a different file name to `--output`."]),
    ),
    _entry(
        "UNEXPECTED_ERROR", "error", 1,
        ("예상하지 못한 오류입니다", "분류되지 않은 오류로 명령이 멈췄습니다. 완료된 체크포인트와 원본은 그대로입니다.",
         ["`vea setup check`로 환경 문제가 없는지 확인합니다.", "같은 명령을 다시 실행하거나 `vea resume <프로젝트>`로 이어 갑니다."]),
        ("Unexpected error", "The command stopped on an unclassified error. Completed checkpoints and source media are unchanged.",
         ["Check the environment with `vea setup check`.", "Run the same command again or continue with `vea resume <project>`."]),
    ),
]

CATALOG: dict[str, RecoveryEntry] = {entry.code: entry for entry in _ENTRIES}


def resolve_language(requested: str | None = None, env: Mapping[str, str] | None = None) -> str:
    environment = os.environ if env is None else env
    for candidate in (requested, environment.get(LANGUAGE_ENV), environment.get("LANG")):
        if candidate:
            prefix = candidate.strip().casefold()[:2]
            if prefix in LANGUAGES:
                return prefix
    return "ko"


def guidance(code: str, language: str = "ko") -> dict[str, Any]:
    entry = CATALOG.get(code) or CATALOG["UNEXPECTED_ERROR"]
    language = language if language in LANGUAGES else "ko"
    text = entry.text[language]
    return {
        "code": entry.code,
        "severity": entry.severity,
        "exit_code": entry.exit_code,
        "language": language,
        "title": text["title"],
        "cause": text["cause"],
        "steps": list(text["steps"]),
        "guide": f"{GUIDE[language]}#{entry.code.lower()}",
        "escalation": SUPPORT_ESCALATION[language],
    }


def format_guidance(code: str, language: str = "ko", detail: str | None = None) -> list[str]:
    item = guidance(code, language)
    heading = "오류" if language == "ko" else "Error"
    if item["severity"] == "warning":
        heading = "경고" if language == "ko" else "Warning"
    lines = [f"{heading} {item['code']}: {item['title']}", f"  {item['cause']}"]
    if detail:
        lines.append(f"  ({detail})")
    lines.append("  해결 방법:" if language == "ko" else "  How to fix:")
    lines.extend(f"    {index}. {step}" for index, step in enumerate(item["steps"], 1))
    lines.append(f"  {'자세히' if language == 'ko' else 'More'}: {item['guide']}")
    return lines
