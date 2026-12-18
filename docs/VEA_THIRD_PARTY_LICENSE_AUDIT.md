# VEA 의존성·제3자 라이선스 감사 (AMO-38 / DIST-03)

- 감사일: 2026-12-18
- 기준 commit: `9e9ec60` (`origin/main`)
- 범위: 공개 Core 저장소의 의존성 선언과, [Core·Studio 경계 설계](VEA_CORE_STUDIO_BOUNDARY.md) 6절·[GUI-01 기술 검증](VEA_STUDIO_GUI_01_TECH_SPIKE.md)이 판매 빌드(VEA Studio)에 넣겠다고 적은 구성 요소
- 결과물: 이 보고서와 root [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)(초안)

이 문서는 **법률 자문이 아닙니다.** 배포 파일과 공식 라이선스 원문에서 읽은 값을 기록하고, 판매 빌드 전에 결정·확인해야 할 일을 정리합니다. 최종 판단(특히 LGPL·GPL 해석, NVIDIA 계약, 코덱 특허)은 판매 전에 법률 검토로 확정합니다.

## 0. 표기 규칙

| 표기 | 뜻 |
| --- | --- |
| **확인(wheel)** | PyPI에서 받은 해당 버전 wheel 안의 `METADATA`·라이선스 파일·바이너리 문자열을 이 감사에서 직접 읽음 |
| **확인(원문)** | 프로젝트 공식 저장소의 라이선스 파일을 이 감사에서 직접 읽음(GitHub API `repos/<owner>/<repo>/license`, `contents/<file>`) |
| **확인(저장소)** | 이 저장소의 파일에서 직접 읽음 |
| **추정** | 공식 자료의 일반적인 설명이나 관례에 기댄 판단. 이 감사에서 원문으로 확인하지 않음 |
| **검증 대기** | 판매 빌드 산출물·다른 OS·실기·법률 검토가 있어야 확정 가능 |

## 1. 요약

| # | 결론 | 근거 수준 | 판매 빌드 영향 |
| --- | --- | --- | --- |
| F1 | **PyAV(`av` 18.1.1) wheel에 동봉된 FFmpeg는 libx264·libx265(GPL-2.0-or-later)를 동적 링크합니다.** `libavcodec` 자체는 "LGPL version 3 or later"로 자기 보고하지만, configure 문자열에 `--enable-libx264 --enable-libx265`가 있고 `--enable-gpl`은 없습니다. FFmpeg 공식 `LICENSE.md`는 x264·x265를 결합하면 FFmpeg를 GPL로 구성해야 한다고 적습니다. 즉 이 wheel을 그대로 동봉하면 GPL 구성 요소를 재배포하게 됩니다 | 확인(wheel)·확인(원문) | **차단 조건.** faster-whisper가 PyAV에 의존하므로 판매 빌드는 GPL 코덱을 뺀 PyAV(직접 빌드)로 바꾸거나, GPL 의무를 받아들일지 결정해야 합니다 |
| F2 | 이 개발 Mac의 Homebrew FFmpeg 7.1.1은 `--enable-gpl --enable-version3` 구성이며 `ffmpeg -L`이 GPLv3를 보고합니다 | 확인(로컬 실행) | 개발용 PATH FFmpeg를 판매본에 그대로 넣으면 안 됩니다. 동봉한다면 LGPL 전용 빌드를 따로 만들어야 합니다 |
| F3 | PySide6 6.12.1 계열 wheel의 라이선스 메타데이터는 `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`입니다. wheel 안에 **LGPL 원문 파일이 없습니다**(macOS wheel에는 라이선스 파일 0개, Windows Essentials wheel에는 `LicenseRef-Qt-Commercial.txt`만 있음) | 확인(wheel) | LGPLv3·GPLv3 원문을 판매본에 직접 넣어야 합니다 |
| F4 | `pip install PySide6` 메타 패키지는 Essentials 외에 Addons·WebEngine·Pdf까지 끌어옵니다. Qt Multimedia는 **Addons**에 있고, Addons 안에 Qt용 FFmpeg(`libavcodec` 63, "LGPL version 2.1 or later", `--enable-gpl` 없음)가 들어 있습니다 | 확인(wheel, macOS) | Studio는 `PySide6_Essentials` + `PySide6_Addons`만 고정하고, GPL 전용 Qt 모듈은 번들에서 제외해야 합니다 |
| F5 | PyInstaller 6.22.3은 GPL-2.0-or-later + **Bootloader Exception**입니다. 부트로더·`PyInstaller/loader`를 결합 실행 파일에 넣어 제한 없이 배포할 수 있다고 원문에 적혀 있고, 실행 시 hook은 Apache-2.0입니다 | 확인(wheel `COPYING.txt`) | 독점 Studio 번들에 쓸 수 있습니다. PyInstaller 자체를 수정·재배포할 때만 GPL이 적용됩니다 |
| F6 | `nvidia-cublas-cu12` 12.9.1.4·`nvidia-cuda-runtime-cu12` 12.9.79는 NVIDIA 독점 EULA(같은 1,568줄 `License.txt`)입니다. 재배포 가능 파일은 Attachment A에 나열된 것뿐이고(CUDA Runtime `cudart.dll`, CUDA BLAS `cublas.dll`·`cublasLt.dll`), "material additional functionality", NVIDIA GPU 시스템 전용, 수정 금지 등의 조건이 붙습니다 | 확인(wheel) | Windows CUDA 판매본은 Attachment A 파일만 넣고(`nvblas64_12.dll`은 목록에 없음) EULA 조건을 Studio EULA에 반영해야 합니다. 실제 DLL 이름(`cudart64_12.dll` 등)이 Attachment A 항목에 대응하는지는 추정이라 판매 전 확인합니다(V9) |
| F7 | CTranslate2 4.9.3 Windows wheel은 `cudnn64_9.dll`(cuDNN)과 `libiomp5md.dll`(Intel OpenMP)을 **함께 싣고 있지만, 이 둘의 라이선스 파일이 wheel에 없습니다.** CTranslate2 자체는 MIT입니다 | 확인(wheel)·확인(원문) | cuDNN·Intel OpenMP 재배포 조건을 별도로 확인해야 합니다(검증 대기) |
| F8 | Pretendard v1.3.9는 SIL OFL 1.1이며, Reserved Font Name `Pretendard`(및 Source·Inter·M PLUS 1)가 지정돼 있습니다 | 확인(원문) | 앱에 동봉 가능. 단독 판매 금지, 고지 동봉, **자체 서브셋·수정본은 이름 `Pretendard`를 쓸 수 없음** |
| F9 | Tauri는 `Apache-2.0` + `MIT`(이중) 선언입니다. Rust crate·npm 전이 의존성은 lockfile이 없어 해석하지 않았습니다 | 확인(원문 `LICENSE.spdx`) | 대안 유지 시 `cargo-about` 등으로 전이 의존성 고지를 별도로 만들어야 합니다(검증 대기) |
| F10 | 공개 Core 저장소 자체는 런타임 기본 의존성이 없고(`dependencies = []`), 선택 의존성은 사용자가 설치합니다. 위 의무는 **Studio가 묶어 재배포할 때** 생깁니다 | 확인(저장소) | Core 공개 배포에는 영향 없음 |

## 2. 조사 방법

1. 저장소 안 의존성 선언을 모두 찾았습니다: `requirements-dev.txt`, `package.json`, `engine/pyproject.toml`, `engine/requirements-{dev,macos,windows}.txt`, `spikes/gui-01/tauri/package.json`, `spikes/gui-01/tauri/src-tauri/Cargo.toml`. 저장소에는 `package-lock.json`·`Cargo.lock`·Python lock 파일이 **없습니다**(확인).
2. 선택 의존성과 Studio 후보 패키지를 `pip install --dry-run --report`로 해석했습니다(Python 3.12, 대상 플랫폼 `macosx_14_0_arm64`와 `win_amd64`, `--only-binary=:all:`). 해석 결과의 각 배포 `METADATA`에서 `License-Expression`·`License`·분류자를 읽었습니다.
3. 핵심 패키지 wheel을 저장소 밖 임시 폴더에 내려받아(`pip download --no-deps`) 압축을 풀지 않고 목록·라이선스 파일을 읽고, FFmpeg 라이브러리는 `strings`로 configure 문자열과 `avcodec_license()` 문자열을, `otool -L`로 링크 관계를 확인했습니다. 실행하거나 설치하지 않았습니다.
4. 공식 저장소 라이선스 파일은 GitHub API로 읽었고, Whisper 모델 라이선스는 Hugging Face 모델 API의 `license:` 태그로 읽었습니다(읽기 전용 조회).

주의: `pip --platform`은 wheel 태그만 대상 플랫폼으로 바꾸고 환경 마커(`sys_platform` 등)는 감사 호스트(macOS)로 평가합니다. 그래서 Windows 해석에도 macOS 전용 `macholib`이 들어가 있고, Windows에서만 쓰는 의존성(예: `click`·`tqdm`의 `colorama`, PyInstaller의 `pywin32-ctypes`·`pefile`, 추정)은 빠져 있을 수 있습니다. Windows 판매본 고지는 Windows 빌드 환경의 실제 설치 목록으로 다시 만들어야 합니다(검증 대기).

해석한 날짜(2026-12-18)의 최신 버전이라 시점에 따라 전이 의존성 버전은 바뀝니다. 판매 빌드에서는 lock 파일로 고정하고 이 표를 다시 만듭니다.

### 2.1 확인한 wheel(SHA-256 앞 16자리)

| wheel | SHA-256(앞 16) |
| --- | --- |
| `av-18.1.1-cp311-abi3-macosx_14_0_arm64.whl` | `bf001d2390ac0f7d` |
| `av-18.1.1-cp311-abi3-win_amd64.whl` | `2f93f859e0705abe` |
| `ctranslate2-4.9.3-cp312-cp312-macosx_11_0_arm64.whl` | `a1ee870f3c55a3a4` |
| `ctranslate2-4.9.3-cp312-cp312-win_amd64.whl` | `0178e9b98744e2ee` |
| `faster_whisper-1.2.1-py3-none-any.whl` | `79a66ad50688c0b7` |
| `onnxruntime-1.32.0-cp312-cp312-macosx_14_0_arm64.whl` | `d52510bbbcc880c1` |
| `pyinstaller-6.22.3-py3-none-macosx_10_13_universal2.whl` | `052f4a1cd4f81092` |
| `pyinstaller-6.22.3-py3-none-win_amd64.whl` | `500bd58c7bf7e584` |
| `pyside6-6.12.1-cp310-abi3-macosx_14_0_universal2.whl` | `19ece99d33e40944` |
| `pyside6_essentials-6.12.1-cp310-abi3-macosx_14_0_universal2.whl` | `57145211a3d42fef` |
| `pyside6_essentials-6.12.1-cp310-abi3-win_amd64.whl` | `b5b31abbf2d5c64e` |
| `pyside6_addons-6.12.1-cp310-abi3-macosx_14_0_universal2.whl` | `347dced5ab927f49` |
| `shiboken6-6.12.1-cp310-abi3-macosx_14_0_universal2.whl` | `65674daaf4722d39` |
| `tokenizers-0.23.3-cp310-abi3-macosx_11_0_arm64.whl` | `68649e97d5b43c44` |
| `nvidia_cublas_cu12-12.9.1.4-py3-none-win_amd64.whl` | `1e5fee10662e6e52` |
| `nvidia_cuda_runtime_cu12-12.9.79-py3-none-win_amd64.whl` | `8e018af8fa023638` |

## 3. 저장소의 의존성 선언(확인(저장소))

| 선언 파일 | 직접 의존성 | 용도·배포 여부 |
| --- | --- | --- |
| `engine/pyproject.toml` `[project] dependencies` | 없음 | Core 기본 설치는 표준 라이브러리만 사용 |
| `engine/pyproject.toml` `[macos]`, `[windows-cpu]` | `faster-whisper==1.2.1`, `av>=11,<19` | 선택 전사 엔진. Studio 판매본 동봉 후보 |
| `engine/pyproject.toml` `[windows]` | 위 + `nvidia-cublas-cu12==12.9.1.4`, `nvidia-cuda-runtime-cu12==12.9.79` | Windows CUDA 판매본 후보 |
| `engine/pyproject.toml` `[build-system]`, `[dev]` | `setuptools==80.9.0`, `pytest==8.4.2` | 빌드·개발 전용. 판매본에 넣지 않음 |
| `engine/requirements-macos.txt`, `engine/requirements-windows.txt` | 위 선택 의존성과 같음 | 설치 안내용 |
| `requirements-dev.txt`, `engine/requirements-dev.txt` | `jsonschema==4.26.0`, `pytest==8.4.2` | CI·개발 전용 |
| `package.json`(root) | 없음(`private: true`, Node 내장 `node --test`만 사용) | 개발 전용 |
| `spikes/gui-01/tauri/package.json` | `@tauri-apps/api`, `@tauri-apps/plugin-dialog`, `@tauri-apps/plugin-shell`, `react`, `react-dom`(모두 `^` 범위), dev: `@tauri-apps/cli`, `@types/react*`, `@vitejs/plugin-react`, `typescript`, `vite` | 스파이크 전용. 저장소 빌드·CI에 포함되지 않음 |
| `spikes/gui-01/tauri/src-tauri/Cargo.toml` | `tauri` 2, `tauri-plugin-shell` 2, `tauri-plugin-dialog` 2, `serde` 1, `serde_json` 1, build: `tauri-build` 2 | 스파이크 전용. Rust 툴체인이 없어 빌드한 적 없음 |
| `spikes/gui-01/pyside6/vea_studio_poc.py` | `PySide6`(QtCore·QtGui·QtMultimedia·QtMultimediaWidgets·QtWidgets import) | 스파이크 전용. 저장소 의존성 아님 |
| 외부 실행 파일 | FFmpeg·FFprobe(PATH) | Core가 별도 프로세스로 호출. 저장소에 동봉하지 않음 |
| 문서상 Studio 후보 | PySide6, PyInstaller(onedir), Pretendard(글꼴 후보), Tauri(대안) | [경계 설계](VEA_CORE_STUDIO_BOUNDARY.md) 6절, [GUI-01](VEA_STUDIO_GUI_01_TECH_SPIKE.md) |

## 4. 해석된 Python 의존성(전이 포함)

`faster-whisper==1.2.1`, `av>=11,<19`, `PySide6`, `pyinstaller`(+ Windows는 NVIDIA 두 패키지)를 함께 해석한 결과입니다. 라이선스 칸은 wheel `METADATA` 값(확인(wheel))이며, `License-Expression`이 없으면 `License` 필드 또는 분류자를 적었습니다.

| 패키지 | 버전 | 끌어온 쪽 | 메타데이터 라이선스 | Studio 번들 |
| --- | --- | --- | --- | --- |
| faster-whisper | 1.2.1 | 직접 | `MIT`(+ `LICENSE`: Copyright (c) 2023 SYSTRAN) | 전사 포함 판매본 |
| av (PyAV) | 18.1.1 | 직접 | `BSD-3-Clause` — **동봉 FFmpeg는 별도(F1)** | 전사 포함 판매본 |
| ctranslate2 | 4.9.3 | faster-whisper | `MIT`(wheel에 라이선스 파일 없음, 원문 MIT 확인) | 전사 포함 판매본 |
| onnxruntime | 1.32.0 | faster-whisper | `MIT License`(+ `LICENSE`, `ThirdPartyNotices.txt` 6,325줄) | 전사 포함 판매본 |
| tokenizers | 0.23.3 | faster-whisper | Apache Software License(분류자) | 전사 포함 판매본 |
| huggingface_hub | 2.8.0 | faster-whisper, tokenizers | `Apache-2.0` | 전사 포함 판매본(모델 다운로드) |
| hf-xet | 1.8.2 | huggingface_hub | `Apache-2.0` | 〃 |
| httpx2 / httpcore2 | 2.18.1 | huggingface_hub | `BSD-3-Clause` | 〃 |
| h11 | 0.16.0 | httpcore2 | `MIT` | 〃 |
| anyio | 4.16.0 | httpx2 | `MIT` | 〃 |
| idna | 3.22 | httpx2, anyio | `BSD-3-Clause` | 〃 |
| truststore | 0.10.5 | httpx2, httpcore2 | `MIT` | 〃 |
| click | 8.5.1 | huggingface_hub | `BSD-3-Clause` | 〃 |
| filelock | 4.6.2 | huggingface_hub | `MIT` | 〃 |
| fsspec | 2026.9.0 | huggingface_hub | `BSD-3-Clause` | 〃 |
| tqdm | 4.70.2 | faster-whisper, huggingface_hub | `MPL-2.0 AND MIT` | 〃 (MPL-2.0: 수정하지 않으면 고지·소스 위치 안내로 충분하다고 봄, 추정) |
| PyYAML | 6.0.5 | ctranslate2, huggingface_hub | `MIT` | 〃 |
| packaging | 26.4 | onnxruntime, huggingface_hub, pyinstaller | `Apache-2.0 OR BSD-2-Clause` | 〃 |
| typing_extensions | 4.16.0 | huggingface_hub, httpx2, anyio | `PSF-2.0` | 〃 |
| numpy | 2.5.5 | ctranslate2, onnxruntime | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | 〃 |
| protobuf | 7.37.0 | onnxruntime | `BSD-3-Clause` | 〃 |
| flatbuffers | 26.12.11 | onnxruntime | `Apache 2.0` | 〃 |
| PySide6 | 6.12.1 | Studio | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` | 메타 패키지 — 쓰지 않음(F4) |
| PySide6_Essentials | 6.12.1 | PySide6 | 〃 | Studio GUI |
| PySide6_Addons | 6.12.1 | PySide6 | 〃 | Studio GUI(Qt Multimedia) |
| PySide6_WebEngine, PySide6_Pdf | 6.12.1.140 | PySide6 | 〃 | 불필요. 번들에서 제외 |
| shiboken6 | 6.12.1 | PySide6 | 〃 | Studio GUI |
| pyinstaller | 6.22.3 | Studio 빌드 | `GPLv2-or-later with a special exception…`(F5) | 빌드 도구(부트로더만 결합) |
| pyinstaller-hooks-contrib | 2026.11 | pyinstaller | Apache Software License, GPLv2(분류자, 파일별 이중) | 빌드 도구. 실행 시 hook이 번들에 들어갈 수 있음(추정) |
| altgraph / macholib | 0.17.5 / 1.16.4 | pyinstaller | `MIT` | 빌드 도구 |
| setuptools | 84.2.1 | pyinstaller | `MIT` | 빌드 도구 |
| nvidia-cublas-cu12 | 12.9.1.4 | Core `[windows]` | `LicenseRef-NVIDIA-Proprietary` | Windows CUDA 판매본(F6) |
| nvidia-cuda-runtime-cu12 | 12.9.79 | Core `[windows]` | `LicenseRef-NVIDIA-Proprietary` | Windows CUDA 판매본(F6) |

## 5. 핵심 구성 요소별 상세

### 5.1 PySide6 / Shiboken6 / Qt 6 — LGPLv3 대 상용

**확인한 사실**

- 메타데이터: Essentials·Addons·WebEngine·Pdf·shiboken6 모두 `License-Expression: LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`(확인(wheel), macOS·Windows 동일).
- macOS wheel에는 `licenses/` 파일이 하나도 없고, Windows Essentials wheel에는 `LicenseRef-Qt-Commercial.txt` 한 개만 있습니다. 그 내용은 "상용 Qt 라이선스 보유자는 Qt Company와의 서면 계약에 따라 사용할 수 있다"는 안내뿐입니다(확인(wheel)). 즉 **LGPL 원문은 wheel에서 얻을 수 없으므로 판매본에 직접 넣어야** 합니다.
- Qt Multimedia(`QtMultimedia.abi3.so`, `QtMultimedia.framework`, `plugins/multimedia/libffmpegmediaplugin.dylib`)는 `PySide6_Addons`에 있습니다(확인(wheel, macOS)).
- Addons의 Qt용 FFmpeg: `libavcodec.63.1.102`, `avcodec_license()` 문자열 "LGPL version 2.1 or later", configure prefix `FFmpeg-n9.0.2`, `--enable-gpl`·`--enable-nonfree`·외부 GPL 코덱 없음(확인(wheel, macOS)).

**추정(공식 Qt 자료의 일반 설명, 이 감사에서 원문 미대조)**

- LGPLv3로 쓰려면 Qt 라이브러리를 동적 링크로 유지하고, 사용자가 수정한 Qt로 바꿔 끼울 수 있어야 하며(onedir 배포가 해당), 설치 정보 제공(LGPLv3 §4(e), GPLv3 §6의 "Installation Information")이 사용자 제품에 걸리는지 판단이 필요합니다. 코드 서명·공증된 macOS 앱에서 Qt 프레임워크를 바꾸면 서명이 깨지므로, 교체 절차 안내 문서가 필요할 수 있습니다.
- EULA가 LGPL 부분의 수정과 그 디버깅을 위한 역공학을 금지하면 안 됩니다.
- Qt 일부 모듈(예: Qt Charts, Qt Data Visualization, Qt Graphs, Qt Virtual Keyboard 등)은 오픈 소스판이 GPLv3 전용으로 알려져 있습니다. 이 모듈들이 `PySide6_Addons`에 들어 있으므로 번들에서 제외해야 합니다.
- LGPL로 개발한 뒤 상용 Qt로 바꾸는 경우의 제한 조건은 Qt 상용 약관에서 확인해야 합니다.

**권장**

1. Studio 의존성은 `PySide6_Essentials==<고정>` + `PySide6_Addons==<고정>`로 직접 선언하고 메타 패키지 `PySide6`는 쓰지 않습니다.
2. PyInstaller spec에서 GPL 전용 모듈·WebEngine·QML 등 미사용 모듈을 명시적으로 제외하고, 번들의 Qt 모듈 목록을 빌드 산출물로 남깁니다.
3. LGPLv3·GPLv3 원문, Qt 소스 입수 위치(`code.qt.io`의 해당 태그), Qt 라이브러리 교체 방법을 판매본 고지에 넣습니다.

### 5.2 FFmpeg / FFprobe — LGPL 대 GPL 빌드

**확인한 사실**

- FFmpeg 공식 `LICENSE.md`(확인(원문)): 기본은 LGPL 2.1+, `--enable-gpl`이면 GPL 2+, `--enable-version3`이면 (L)GPLv3, libx264·libx265는 GPLv2라 결합 시 `--enable-gpl` 필요, `--enable-nonfree` 결과물은 재배포할 수 없음, FDK AAC·OpenSSL은 GPL과 비호환.
- Core는 FFmpeg를 PATH의 별도 실행 파일로 호출합니다(확인(저장소), `engine/requirements-macos.txt` 주석 "FFmpeg and FFprobe are external binaries").
- 이 개발 Mac의 Homebrew FFmpeg 7.1.1: configure에 `--enable-gpl --enable-version3`, `ffmpeg -L`이 "GNU General Public License … version 3"(확인(로컬 실행)).
- PyAV 18.1.1 wheel(macOS arm64·Windows x64 모두)에 FFmpeg 공유 라이브러리가 들어 있습니다(`libavcodec.62`, `libavformat.62`, `libavfilter.11`, `libswresample.6` 등). 함께 들어 있는 외부 라이브러리: `libx264`, `libx265`, `libSvtAv1Enc`, `libdav1d`, `libvpx`, `libopus`, `libwebp`, `libvmaf`(macOS 목록 확인). `libavcodec`이 `@loader_path/libx264.165.dylib`·`libx265.217.dylib`를 링크합니다(`otool -L` 확인).
- 같은 `libavcodec`의 configure 문자열에는 `--enable-version3 --enable-libx264 --enable-libx265`가 있고 `--enable-gpl`은 없으며, 라이선스 문자열은 "LGPL version 3 or later"입니다(확인(wheel)). Windows wheel은 추가로 `--enable-nvenc --enable-nvdec --enable-amf --enable-libvpl`.
- x264 공식 미러 저장소 라이선스: GPL-2.0(확인(원문), `mirror/x264` `COPYING`).

**판단**

- PyAV wheel의 FFmpeg는 자기 보고(LGPLv3)와 실제 결합(GPL x264·x265)이 일치하지 않습니다. FFmpeg `LICENSE.md` 기준으로 이 결합의 배포는 GPL 조건을 따라야 한다고 보는 것이 안전합니다(판단, 법률 검토 대기).
- VEA는 PyAV를 faster-whisper의 **오디오 디코딩**에만 씁니다. 인코더(x264·x265·SVT-AV1)는 필요하지 않습니다(추정: Core 코드가 `av`를 직접 import하지 않고 `faster_whisper`만 import함을 확인(저장소) — `engine/src/vea/cli.py`).

**권장(판매 빌드 차단 조건 해소안)**

1. 판매본용 PyAV는 GPL 외부 코덱 없이(`--enable-gpl`·`libx264`·`libx265` 없이) 직접 빌드한 wheel을 씁니다. 빌드 구성 문자열과 `avcodec_license()` 결과를 빌드 산출물로 남깁니다.
2. FFmpeg·FFprobe 실행 파일을 동봉한다면 같은 기준(LGPL 전용, nonfree 없음)으로 빌드하고 `-version`·`-L` 출력을 기록합니다. 동봉하지 않으면 사용자 설치 안내를 둡니다.
3. LGPL FFmpeg를 동봉하면 LGPL 원문과 함께, 배포하는 바이너리와 **정확히 대응하는** 소스·적용한 변경분(패치)·빌드 구성(configure 옵션, 외부 라이브러리 버전)과 그 입수 방법을 고지합니다. FFmpeg 공식 LGPL 체크리스트(<https://ffmpeg.org/legal.html>)가 요구하는 수준이며, 단순히 같은 버전 번호의 공식 tarball 링크로는 부족할 수 있습니다(빌드 쪽이 패치를 적용했을 수 있음). 대상은 세 가지로 따로 확인합니다: (a) `PySide6_Addons`에 동봉된 Qt용 FFmpeg(n9.0.2, Qt가 빌드), (b) 판매본용으로 다시 빌드할 PyAV의 FFmpeg, (c) 별도로 동봉할 수 있는 `ffmpeg`·`ffprobe` 실행 파일. 이번 감사에서는 셋 다 대응 소스를 확인하지 않았습니다(V8).
4. H.264·HEVC·AAC 등 **코덱 특허**는 저작권 라이선스와 별개입니다. 디코딩만 하더라도 판매 지역별 특허 검토가 필요합니다(검증 대기). NVIDIA EULA 2.4절도 코덱 관련 제3자 라이선스 취득은 사용자 책임이라고 적습니다(확인(wheel)).

### 5.3 faster-whisper / CTranslate2 / onnxruntime / CUDA 런타임

| 구성 요소 | 확인한 라이선스 | 근거 | 재배포 조건 | 비고 |
| --- | --- | --- | --- | --- |
| faster-whisper 1.2.1 | MIT, Copyright (c) 2023 SYSTRAN | 확인(wheel `LICENSE`) | 저작권·허가 고지 | wheel에 Silero VAD 모델 `faster_whisper/assets/silero_vad_v6.onnx` 포함 |
| Silero VAD 모델 | MIT | 확인(원문, `snakers4/silero-vad` `LICENSE`) | 고지 | 모델 파일 자체의 별도 고지 여부는 원 저장소 기준 |
| CTranslate2 4.9.3 | MIT | 확인(wheel `METADATA`), 확인(원문 `OpenNMT/CTranslate2` `LICENSE`) | 고지(wheel에 원문 없음 → 원 저장소 원문을 넣어야 함) | |
| CTranslate2 동봉 `cudnn64_9.dll`(Windows) | NVIDIA cuDNN 라이선스(추정) | wheel에 라이선스 파일 없음(확인) | **검증 대기**: cuDNN SLA의 재배포 조건 | 266 KB 크기로 보아 cuDNN 9 로더 부분으로 보임(추정). 실제 GPU 추론에 cuDNN 하위 라이브러리가 더 필요한지 Windows 실기 확인 필요 |
| CTranslate2 동봉 `libiomp5md.dll`(Windows) | Intel OpenMP 런타임 라이선스(추정) | wheel에 라이선스 파일 없음(확인) | **검증 대기** | |
| onnxruntime 1.32.0 | MIT, Copyright (c) Microsoft Corporation | 확인(wheel `LICENSE`) | 고지 + `ThirdPartyNotices.txt`(6,325줄) 동봉 | |
| tokenizers 0.23.3, huggingface_hub 2.8.0 | Apache-2.0 | 확인(wheel `METADATA`) | 라이선스 사본, NOTICE 파일이 있으면 유지 | |
| NVIDIA CUDA Runtime 12.9.79, cuBLAS 12.9.1.4 | NVIDIA 독점 EULA(SDK 계약 + CUDA Toolkit 보충) | 확인(wheel `License.txt`, 두 패키지 동일 파일) | 1.1.2절 배포 요건(애플리케이션에 실질적 추가 기능, 배포분은 그 애플리케이션만 접근, EULA와 일관된 배포 조건), 2.1절 NVIDIA GPU 시스템용, 2.6절 Attachment A 파일만 재배포 | Attachment A는 `cudart.dll`·`cublas.dll`·`cublasLt.dll` 이름으로 적음. 실제 파일은 `cudart64_12.dll`·`cublas64_12.dll`·`cublasLt64_12.dll`이며 같은 구성 요소로 보는 것은 추정(판매 전 확인: V9). `nvblas64_12.dll`은 목록에 없으므로 동봉하지 않음 |
| Whisper 모델(Systran 변환본) | MIT | 확인(Hugging Face API 태그 `license:mit`: `Systran/faster-whisper-tiny`·`small`·`medium`·`large-v2`·`large-v3`, `Systran/faster-distil-whisper-large-v3`), 원본 `openai/whisper` 코드 MIT(확인(원문)) | 고지 | 모델은 첫 실행 다운로드라 판매본에 동봉하지 않으면 다운로드 화면·고지에 표시 |
| `turbo`/`large-v3-turbo` 모델 | MIT | 확인(Hugging Face API): faster-whisper 1.2.1이 가리키는 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`는 현재 `dropbox-dash/faster-whisper-large-v3-turbo`로 넘겨지고 태그는 `license:mit` | 고지 | 저장소 소유자가 바뀌었으므로 판매본은 모델 저장소와 revision을 고정할 것 |

### 5.4 PyInstaller

- 확인(wheel `COPYING.txt`, 6.22.3 macOS·Windows): GPL-2.0-or-later. **Bootloader Exception**: "link or embed compiled bootloader and related files into combinations with other programs, and to distribute those combinations without any restriction coming from the use of those files". 대상은 `./bootloader/`, `./PyInstaller/loader`. 실행 시 hook(`PyInstaller/hooks/rthooks`)과 `PyInstaller/fake-modules`는 Apache-2.0.
- 판단: 독점 Studio를 PyInstaller로 묶어 판매하는 것은 예외 조항 범위 안입니다. 판매본 고지에 Apache-2.0 실행 시 hook 고지를 넣습니다. PyInstaller 자체를 수정해 배포하면 GPL이 적용됩니다.
- 검증 대기: `pyinstaller-hooks-contrib`의 실행 시 hook이 번들에 들어가는지와 그 파일별 라이선스(Apache-2.0 또는 GPLv2 이중 분류자).

### 5.5 Tauri(대안 호스트)

- 확인(원문, `tauri-apps/tauri` `LICENSE.spdx`): `PackageLicenseDeclared: Apache-2.0`, `PackageLicenseDeclared: MIT`, 저장소에 `LICENSE-APACHE-2.0`·`LICENSE-MIT` 둘 다 있음. GitHub 판정은 `Apache-2.0`.
- 추정: 플러그인(`tauri-plugin-shell`·`tauri-plugin-dialog`)과 `@tauri-apps/*` npm 패키지도 같은 이중 라이선스로 알려져 있음.
- 검증 대기: `Cargo.lock`·`package-lock.json`이 없어 전이 crate(수백 개 규모, 추정)·npm 패키지의 라이선스를 해석하지 못함. 대안을 실제로 택하면 `cargo-about`(또는 `cargo-deny`)와 npm 라이선스 수집으로 고지를 생성. macOS WKWebView·Windows WebView2 런타임은 OS 구성 요소라 동봉 여부에 따라 별도 확인(WebView2 고정 버전 동봉 시 Microsoft 조건).

### 5.6 Pretendard(글꼴 후보)

- 확인(원문, `orioncactus/pretendard` `LICENSE`, 최신 릴리스 `v1.3.9`): SIL Open Font License 1.1. Reserved Font Name: `Pretendard`(Kil Hyung-jin), `Source`(Adobe), `Inter`(The Inter Project Authors), `M PLUS 1`(The M+ FONTS Project Authors). GitHub 판정은 `NOASSERTION`(OFL 인식 실패일 뿐 원문은 OFL 1.1).
- 조건(원문): (1) 글꼴만 따로 판매 금지, (2) 소프트웨어와 묶어 배포·판매 가능하되 저작권 고지와 라이선스를 함께 넣을 것, (3) 수정본은 Reserved Font Name 사용 금지, (4) 저작권자 이름으로 수정본 홍보 금지, (5) 글꼴은 OFL로만 배포.
- 판단: Studio 앱에 원본 Pretendard 파일을 동봉하는 것은 허용됩니다. **직접 서브셋·변환(예: WOFF2 재생성, 글리프 축소)하면 수정본**이 되어 이름을 `Pretendard`로 둘 수 없습니다. 공식 배포본(서브셋 포함)을 그대로 쓰거나, 자체 서브셋이면 다른 글꼴 이름을 씁니다(추정: OFL FAQ의 일반 해석).
- 검증 대기: 실제 채택 여부와 쓰는 파일 종류(OTF·Variable·서브셋).

### 5.7 그 밖의 번들 구성 요소

- CPython 런타임(PSF License)과 함께 들어가는 OpenSSL·zlib·libffi·SQLite·Tcl/Tk 등: PyInstaller가 실제로 넣는 파일 목록으로 확정해야 합니다(검증 대기).
- 판매본에 넣지 않는 개발 도구: pytest, jsonschema, setuptools, Node.js 테스트 러너.

## 6. 판매 빌드 전 결정·확인 목록

| # | 항목 | 상태 | 담당 |
| --- | --- | --- | --- |
| D1 | PySide6를 LGPLv3로 쓸지, Qt 상용 라이선스를 살지 | 결정 대기(사용자) | 소유자 |
| D2 | PyAV를 GPL 코덱 없이 다시 빌드할지(권장), 또는 GPL 의무를 받아들일지 | 결정 대기 — **F1 해소 전 판매 빌드 차단** | 소유자 |
| D3 | FFmpeg·FFprobe 실행 파일 동봉 여부와 LGPL 빌드 구성 | 결정 대기 | 소유자 |
| D4 | Windows CUDA 판매본 분리 여부, NVIDIA EULA 조건의 Studio EULA 반영 | 결정 대기 | 소유자 |
| V1 | cuDNN·Intel OpenMP(`ctranslate2` Windows wheel 동봉) 재배포 조건 원문 | 검증 대기 | |
| V2 | Windows `PySide6_Addons`의 Qt용 FFmpeg 구성(이번에는 macOS만 확인) | 검증 대기 | |
| V3 | 실제 PyInstaller onedir 산출물의 파일 목록으로 고지·SBOM 생성 | 검증 대기(Studio 저장소) | |
| V4 | Qt GPL 전용 모듈 목록을 Qt 공식 문서로 대조하고 번들 제외 확인 | 검증 대기 | |
| V5 | 코덱 특허(H.264·HEVC·AAC) 판매 지역별 검토 | 검증 대기(법률) | |
| V6 | EULA 초안이 LGPL·OFL·NVIDIA 조건과 충돌하지 않는지 | 검증 대기(법률) | |
| V7 | Tauri 대안 유지 시 lockfile 기반 전이 의존성 고지 | 검증 대기 | |
| V8 | FFmpeg 대응 소스·변경분·빌드 구성 기록([FFmpeg LGPL 체크리스트](https://ffmpeg.org/legal.html) 기준). 각각 따로 확인: (a) `PySide6_Addons` 동봉 Qt용 FFmpeg — Qt가 쓴 정확한 소스 태그·패치·configure와 Qt Company의 소스 제공 위치, (b) 판매본용 PyAV 재빌드 FFmpeg — 우리가 빌드하므로 소스 tarball·패치·configure·외부 라이브러리 버전을 빌드 산출물로 보관하고 판매본과 함께 제공, (c) 동봉 `ffmpeg`·`ffprobe` 실행 파일 — 같은 기준으로 보관·제공. 확인 전에는 고지에 일반 다운로드 링크를 소스 입수처로 쓰지 않음 | 검증 대기 — 확인 전 판매 빌드 불가 | |
| V9 | NVIDIA CUDA 재배포 파일 대응: 판매본에 넣을 wheel(`nvidia-cuda-runtime-cu12` 12.9.79, `nvidia-cublas-cu12` 12.9.1.4)에 실제로 적용되는 `License.txt` 원문을 판매 빌드 버전으로 다시 확인하고, 실제 동봉 파일(`cudart64_12.dll`, `cublas64_12.dll`, `cublasLt64_12.dll`)이 Attachment A의 `cudart.dll`·`cublas.dll`·`cublasLt.dll` 항목에 해당하는지 확인(필요하면 NVIDIA 문의). 확인 전에는 고지에 재배포 허용으로 확정해 쓰지 않음 | 검증 대기(현재 추정) | |

## 7. 재현 방법

저장소 밖 임시 폴더에서 실행합니다. 내려받은 wheel은 설치·실행하지 않고 읽기만 합니다.

```sh
python3 -m pip install --dry-run --ignore-installed --report mac.json \
  --python-version 3.12 --platform macosx_14_0_arm64 --only-binary=:all: --target t \
  "faster-whisper==1.2.1" "av>=11,<19" PySide6 pyinstaller
python3 -m pip download --no-deps --python-version 3.12 --platform macosx_14_0_arm64 \
  --only-binary=:all: -d mac av==18.1.1 PySide6_Addons==6.12.1
unzip -l mac/av-18.1.1-*.whl | grep -E 'x26[45]|avcodec'
# 압축을 푼 libavcodec에서:
strings -n 8 libavcodec.*.dylib | grep 'license:'
strings -n 20 libavcodec.*.dylib | grep -E '^--(disable|prefix)'
otool -L libavcodec.*.dylib | grep x26
gh api repos/FFmpeg/FFmpeg/contents/LICENSE.md --jq .content | base64 -d
gh api repos/orioncactus/pretendard/contents/LICENSE --jq .content | base64 -d
```

## 8. 관련 문서

- [Core·Studio 경계 설계](VEA_CORE_STUDIO_BOUNDARY.md) 6절 라이선스 검토 목록(이 감사로 일부 값이 확인으로 바뀜)
- [GUI-01 기술 검증](VEA_STUDIO_GUI_01_TECH_SPIKE.md)
- [라이선스·원본 권리 결정 기록](LICENSE_PROVENANCE.md)
- [제3자 고지 초안](../THIRD_PARTY_NOTICES.md)
