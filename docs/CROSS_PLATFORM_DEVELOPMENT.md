# 크로스플랫폼 개발 안내

## 정책

- macOS는 기본 개발, 코드 리뷰, 공통 테스트와 경량 전처리를 고려한 환경입니다.
- Windows는 실제 영상 제작, Premiere 자동화, CUDA/CPU 처리 및 데이터 복구를 우선 검증할 환경입니다.
- 두 운영체제는 동일한 Schema, Workspace ID와 프로젝트 상대경로를 사용해야 합니다.
- 어떤 OS 조합도 실제 검증 전에는 호환 완료로 표시하지 않습니다.

## 설정 우선순위

엔진 설정 로더는 낮은 우선순위부터 다음 순서로 병합합니다.

1. 공통 기본값
2. OS별 설정
3. 실행 프로필 (`development`, `lightweight`, `production`, `validation`)
4. 사용자 로컬 설정
5. 프로젝트 설정
6. 명시적 설정 파일
7. CLI 실행 옵션

더 높은 항목이 같은 키의 낮은 값을 덮습니다. CLI에서는 각 명령 뒤에 `--profile development|lightweight|production|validation`을 지정할 수 있고 `VEA_PROFILE` 환경변수도 지원합니다. 네 가지 프로필은 실제 설치된 모델이나 backend를 보장하지 않으며 Whisper/GPU 의존성을 기본 설치하지 않습니다. JavaScript/UXP 설정도 같은 계약을 따라야 합니다.

### 호스트 제약

프로필은 목적(개발, 경량, 운영, 검증)을 나타내고, 그 컴퓨터가 감당할 수 있는 한계는 따로 `engine/config/constraints/*.toml`에 둡니다. 호스트 제약은 위 1~7 병합이 끝난 뒤 적용됩니다.

- 공통 기본값, OS별 설정, 프로필에서 온 값이 한계를 넘으면 한계까지 낮춥니다. 예: `macos-low-memory`는 전체 메모리 12 GiB 미만 Mac(메모리를 읽지 못하면 안전 쪽으로 적용)에서 `--profile production`의 `large-v3`, beam 5, 600초 청크를 `medium`, beam 3, 300초 청크로 낮춥니다.
- 사용자 로컬·프로젝트·명시 설정이나 CLI 옵션으로 사람이 직접 지정한 값은 낮추지 않고 경고로 알립니다.
- 모든 프로필의 `chunk_seconds`는 전사 단계 최솟값인 60초 이상이어야 합니다. 더 짧으면 디스크 사전 점검 전에 오류로 멈춥니다.
- 전사 숫자 필드는 정수만 받습니다: `beam_size`는 1 이상, `chunk_seconds`는 60 이상이며 상한은 없습니다(기존처럼 `--chunk-seconds 3601 --beam-size 21` 같은 큰 값도 엔진에 그대로 넘기고, 저메모리 호스트 제약을 넘으면 경고만 냅니다). `inf`·`-inf`·`nan`·실수·`true`/`false`·따옴표로 감싼 숫자는 형식 오류(`invalid_type`), 최솟값보다 작은 정수는 `out_of_range`입니다. 문자열·불리언·문자열 목록 필드도 다른 타입을 변환하지 않고 `invalid_type`으로 보고합니다. 호스트 제약 단계는 잘못된 값을 비교하지 않고 경고만 남깁니다.

`vea config status --resolved [--profile 이름] [--project-dir 폴더] [--json]`은 최종 전사 설정과 각 값의 출처 레이어, 적용된 호스트 제약과 낮춘 값, 요청 장치와 실제 선택될 장치, compute type, 설치된 전사 backend를 보여 줍니다. 읽지 않는 키는 경고, 형식이 잘못된 값(표가 아닌 `transcription`, 목록이 아닌 `fallback_models` 등)과 쓸 수 없는 장치는 오류로 표시하고(`diagnostics`에 severity·code·key 포함), 오류가 있으면 종료 코드 2를 돌려줍니다. `--resolved` 없는 `vea config status --json`은 기존 JSON 형식을 그대로 출력하고 같은 값 오류를 stderr에 `오류[code]: ...`로 알립니다. `vea transcribe`는 같은 오류에서 디스크 사전 점검 전에 멈춥니다. 이 명령은 모델을 불러오지 않으며, 실제로 사용한 backend와 모델(대체 모델 포함)은 전사 뒤 메타데이터에만 확정 기록됩니다.

## 공통 실행 계약

타임라인 위치는 정수 프레임, 프레임레이트는 분자/분모로 전달합니다. OS 경로는 Workspace Resolver가 실제 mount 위치로 변환하고, 공통 JSON에는 절대경로를 저장하지 않습니다. backend 자동 선택은 실행 시 capability probe를 통과한 결과만 사용합니다.

## macOS 개발 환경

macOS는 Python/JavaScript 공통 코드 작성, Schema 검증, 단위 테스트, 문서 작업과 가벼운 미디어 전처리를 위한 기준 개발 환경입니다. Apple Silicon M2·8GB RAM은 설계 참고점일 뿐 최소 요구사양이나 성능 보장값이 아닙니다. 검증 명령은 [README 빠른 시작](../README.md#빠른-시작)과 같습니다.

- 기본 개발 설치에는 Whisper 모델, CUDA 또는 대형 미디어 데이터가 포함되지 않습니다. 가벼운 설정은 `vea inspect ... --profile lightweight`처럼 선택합니다.
- `engine/scripts/install-macos.sh`도 기본으로 pytest와 엔진만 설치합니다. Whisper runtime이 필요한 경우에만 `--with-whisper`를 전달합니다(모델 다운로드와 메모리 요구가 발생할 수 있습니다).
- FFmpeg/FFprobe가 없으면 코드 검사와 단위 테스트는 계속 가능하지만 미디어 명령은 실행되지 않습니다.
- Apple Silicon 실측, Intel Mac, 8GB 메모리 사용량과 실제 전처리는 `PENDING_HOST_VALIDATION`입니다.

## 개발과 영상 자료의 분리

Git clone, virtualenv, Node 의존성과 build 결과는 각 컴퓨터의 내장 SSD에 둡니다. 외장 Workspace에는 원본 영상, 편집 프로젝트, 전사·자막·계획·체크포인트와 산출물을 둡니다. 외장 저장장치에는 한 번에 하나의 호스트만 쓰기 작업을 수행합니다.

현재 구현 상태는 [기능 지원표](FEATURE_SUPPORT_MATRIX.md)를, 실제 교차 운영 단계는 [외부 Workspace 안내](EXTERNAL_WORKSPACE.md)를 확인하세요.
