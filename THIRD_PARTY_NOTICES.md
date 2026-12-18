# Third-Party Notices (초안 / DRAFT)

> **상태: 초안.** 이 파일은 VEA Studio 판매본에 넣을 제3자 고지의 뼈대입니다. 실제 판매본 고지는 PyInstaller 산출물의 실제 파일 목록과 lock 파일로 다시 생성해야 하며, 아래 "검증 대기" 항목이 남아 있는 동안에는 판매 빌드에 쓰지 않습니다. 근거와 판단은 [의존성·제3자 라이선스 감사](docs/VEA_THIRD_PARTY_LICENSE_AUDIT.md)에 있습니다.
>
> **공개 Core 저장소 배포에 대해:** 이 저장소(소스)는 제3자 코드를 동봉하지 않으며 런타임 기본 의존성이 없습니다. 아래 구성 요소는 사용자가 선택 설치하거나 Studio 판매본이 묶어 배포할 때만 해당합니다.

기준: 2026-12-18 감사, 저장소 commit `9e9ec60`. 라이선스 원문은 판매본의 `licenses/` 폴더에 구성 요소별로 넣습니다(아래 "원문 출처").

---

## 1. VEA Core

- 구성 요소: VEA Core(`engine/`, `contracts/`, `packages/`, `integrations/premiere/`)
- 라이선스: MIT License
- 저작권: Copyright (c) 2026 Milonea
- 원문: 이 저장소 root `LICENSE`

## 2. GUI 프레임워크

### Qt for Python (PySide6_Essentials, PySide6_Addons, shiboken6) 6.12.1 / Qt 6.12.1

- 라이선스: GNU Lesser General Public License v3.0 (`LGPL-3.0-only`) — 상용 Qt 라이선스를 사지 않는 경우
- 저작권: Copyright (C) The Qt Company Ltd. and other contributors
- 원문 출처: wheel에 LGPL 원문이 없음 → <https://www.gnu.org/licenses/lgpl-3.0.txt>, <https://www.gnu.org/licenses/gpl-3.0.txt>를 판매본에 동봉
- 소스 입수: <https://code.qt.io/cgit/pyside/pyside-setup.git/>(태그 `v6.12.1`), Qt 소스 <https://download.qt.io/>
- 의무(요약): Qt 라이브러리 동적 링크 유지, 사용자가 Qt 라이브러리를 교체할 수 있는 배포 형태, 교체 방법 안내, EULA가 LGPL 부분의 수정·역공학을 금지하지 않을 것
- 검증 대기: D1(LGPL 대 상용 결정), V4(GPL 전용 Qt 모듈 제외 확인)

### Qt Multimedia에 포함된 FFmpeg 라이브러리 (FFmpeg n9.0.2, `libavcodec` 63)

- 라이선스: GNU Lesser General Public License v2.1 or later (macOS wheel의 `avcodec_license()` 확인)
- 저작권: Copyright (c) the FFmpeg developers
- 소스 입수: **확인 대기**(감사 V8). 배포 바이너리와 정확히 대응하는 소스·변경분·빌드 구성과 그 입수 방법을 확인한 뒤 적습니다. FFmpeg 일반 다운로드 페이지는 대응 소스로 쓰지 않습니다.
- 검증 대기: V2(Windows wheel 구성)

## 3. 음성 인식(전사) 엔진 — 전사 포함 판매본

| 구성 요소 | 버전 | 라이선스 | 저작권 | 원문 출처 |
| --- | --- | --- | --- | --- |
| faster-whisper | 1.2.1 | MIT | Copyright (c) 2023 SYSTRAN | wheel `faster_whisper-1.2.1.dist-info/LICENSE` |
| Silero VAD 모델(`silero_vad_v6.onnx`, faster-whisper 동봉) | v6 | MIT | Copyright (c) Silero Team | <https://github.com/snakers4/silero-vad/blob/master/LICENSE> |
| CTranslate2 | 4.9.3 | MIT | Copyright (c) OpenNMT / SYSTRAN contributors | <https://github.com/OpenNMT/CTranslate2/blob/master/LICENSE>(wheel에 원문 없음) |
| ONNX Runtime | 1.32.0 | MIT | Copyright (c) Microsoft Corporation | wheel `onnxruntime/LICENSE` + `onnxruntime/ThirdPartyNotices.txt` **전체 동봉** |
| tokenizers | 0.23.3 | Apache-2.0 | Copyright (c) Hugging Face, Inc. | <https://github.com/huggingface/tokenizers/blob/main/LICENSE> |
| huggingface_hub | 2.8.0 | Apache-2.0 | Copyright (c) Hugging Face, Inc. | wheel 라이선스 파일 |
| hf-xet | 1.8.2 | Apache-2.0 | Copyright (c) Hugging Face, Inc. | wheel 라이선스 파일 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | Copyright (c) NumPy Developers | wheel 라이선스 파일 |
| protobuf | 7.37.0 | BSD-3-Clause | Copyright Google Inc. | wheel 라이선스 파일 |
| flatbuffers | 26.12.11 | Apache-2.0 | Copyright Google Inc. | wheel 라이선스 파일 |
| PyYAML | 6.0.5 | MIT | Copyright (c) Ingy döt Net, Kirill Simonov | wheel 라이선스 파일 |
| tqdm | 4.70.2 | MPL-2.0 AND MIT | Copyright (c) tqdm developers | wheel 라이선스 파일, 소스 <https://github.com/tqdm/tqdm> |
| httpx2 / httpcore2 | 2.18.1 | BSD-3-Clause | 각 프로젝트 저작권자 | wheel 라이선스 파일 |
| h11 | 0.16.0 | MIT | Copyright (c) Nathaniel J. Smith and contributors | wheel 라이선스 파일 |
| anyio | 4.16.0 | MIT | Copyright (c) Alex Grönholm | wheel 라이선스 파일 |
| idna | 3.22 | BSD-3-Clause | Copyright (c) Kim Davies | wheel 라이선스 파일 |
| truststore | 0.10.5 | MIT | Copyright (c) Seth Michael Larson | wheel 라이선스 파일 |
| click | 8.5.1 | BSD-3-Clause | Copyright Pallets | wheel 라이선스 파일 |
| filelock | 4.6.2 | MIT | filelock contributors | wheel 라이선스 파일 |
| fsspec | 2026.9.0 | BSD-3-Clause | Copyright (c) Anaconda, Inc. and contributors | wheel 라이선스 파일 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | Copyright (c) Donald Stufft and contributors | wheel 라이선스 파일 |
| typing_extensions | 4.16.0 | PSF-2.0 | Copyright (c) Python Software Foundation | wheel 라이선스 파일 |

저작권 행은 각 프로젝트의 일반적인 표기를 적은 **초안**이며, 판매본 생성 시 wheel 안 라이선스 파일의 저작권 줄로 바꿉니다(검증 대기 V3).

### Whisper 모델(첫 실행 다운로드, 판매본 미동봉 예정)

- `Systran/faster-whisper-*`, `Systran/faster-distil-whisper-*`: MIT(Hugging Face 모델 카드)
- `turbo`/`large-v3-turbo`: `dropbox-dash/faster-whisper-large-v3-turbo`(구 `mobiuslabsgmbh`), MIT
- 원본 Whisper: MIT, Copyright (c) 2022 OpenAI

### PyAV (`av`) 18.1.1 — **판매본 동봉 보류**

- PyAV 자체: BSD-3-Clause, "Copyright retained by original committers"
- **PyPI wheel에 동봉된 FFmpeg는 libx264·libx265(GPL-2.0-or-later)와 결합되어 있어 이 상태로는 동봉하지 않습니다**(감사 F1). GPL 코덱 없이 다시 빌드한 PyAV를 쓰고, 그 FFmpeg 구성과 LGPL 고지로 이 항목을 바꿉니다(결정 대기 D2).

## 4. FFmpeg / FFprobe 실행 파일 — 동봉 여부 결정 대기

- 동봉하는 경우: LGPL 전용 구성(`--enable-gpl`·`--enable-nonfree` 없음)으로 빌드하고 이 자리에 버전, `ffmpeg -version`의 configuration, LGPL 원문, 그 바이너리와 정확히 대응하는 소스·변경분·빌드 구성의 입수 방법을 적습니다(확인 대기, 감사 V8). 재빌드한 PyAV의 FFmpeg도 같은 기준입니다.
- 동봉하지 않는 경우: 사용자 설치 FFmpeg를 PATH에서 찾는다는 안내만 둡니다(결정 대기 D3).
- 코덱 특허는 이 고지와 별개입니다(검증 대기 V5).

## 5. NVIDIA CUDA 구성 요소 — Windows CUDA 판매본만

| 구성 요소 | 버전 | 동봉 파일 | 라이선스 |
| --- | --- | --- | --- |
| NVIDIA CUDA Runtime | 12.9.79 | `cudart64_12.dll` | NVIDIA Software License Agreement + CUDA Toolkit Supplement. Attachment A 재배포 허용 대상인지 **확인 대기**(감사 V9) |
| NVIDIA cuBLAS | 12.9.1.4 | `cublas64_12.dll`, `cublasLt64_12.dll` | 같음. Attachment A 대응 **확인 대기**(감사 V9) |
| NVIDIA cuDNN(CTranslate2 동봉) | 9 | `cudnn64_9.dll` | 검증 대기 V1 |
| Intel OpenMP 런타임(CTranslate2 동봉) | — | `libiomp5md.dll` | 검증 대기 V1 |

- 고지 문구: "This software contains NVIDIA CUDA Runtime and cuBLAS libraries, Copyright (c) NVIDIA Corporation. Use is subject to the NVIDIA Software License Agreement." (초안 문구, 원문 `License.txt` 동봉. 파일 대응 확인(감사 V9) 전에는 사용하지 않음)
- `nvblas64_12.dll`은 재배포 허용 목록에 없으므로 동봉하지 않습니다.
- Attachment A는 `cudart.dll`·`cublas.dll`·`cublasLt.dll`로 적고 있어, 위 실제 파일 이름이 여기에 해당한다는 것은 아직 추정입니다. 판매 빌드 wheel의 `License.txt` 원문과 파일 대응을 확인하기 전에는 이 항목을 재배포 허용으로 확정하지 않습니다.

## 6. 패키징 도구

### PyInstaller 6.22.3 (부트로더·실행 시 모듈)

- 라이선스: GPL-2.0-or-later **with Bootloader Exception**(결합 실행 파일 배포 허용). 실행 시 hook과 `fake-modules`는 Apache-2.0.
- 저작권: Copyright (c) 2010-2023, PyInstaller Development Team; Copyright (c) 2005-2009, Giovanni Bajo; based on previous work under copyright (c) 2002 McMillan Enterprises, Inc.
- 원문 출처: wheel `pyinstaller-6.22.3.dist-info/licenses/COPYING.txt`

### Python 런타임

- CPython: Python Software Foundation License Version 2
- 함께 들어가는 OpenSSL·zlib·libffi·SQLite 등: 검증 대기 V3(실제 번들 파일 목록 기준)

## 7. 글꼴 — 채택 시

### Pretendard v1.3.9

- 라이선스: SIL Open Font License, Version 1.1
- 저작권: Copyright (c) 2021, Kil Hyung-jin (<https://github.com/orioncactus/pretendard>), with Reserved Font Name 'Pretendard'. Copyright 2014-2021 Adobe, with Reserved Font Name 'Source'. Copyright (c) 2016 The Inter Project Authors, with Reserved Font Name 'Inter'. Copyright 2021 The M+ FONTS Project Authors, with Reserved Font Name 'M PLUS 1'.
- 원문 출처: <https://github.com/orioncactus/pretendard/blob/main/LICENSE>(판매본에 전체 동봉)
- 조건: 글꼴 단독 판매 금지. 직접 서브셋·변환한 파일은 이름 `Pretendard`를 쓰지 않음.

## 8. 대안 호스트 — Tauri를 택하는 경우만

- Tauri 2(`tauri`, `tauri-plugin-shell`, `tauri-plugin-dialog`, `@tauri-apps/*`): Apache-2.0 OR MIT, Copyright (c) The Tauri Programme in the Commons Conservancy
- React 19, Vite 7, TypeScript 5 및 Rust crate 전이 의존성: lockfile 기반 자동 생성으로 대체(검증 대기 V7)
