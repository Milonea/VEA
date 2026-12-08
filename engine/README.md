# VEA Media Engine

이 디렉터리는 Python 기반 미디어 분석·전처리 엔진입니다. `vea` CLI는 FFprobe/FFmpeg 탐색, 프로젝트 초기화, Workspace 확인, 타임코드와 편집 지시문 처리, 전사·자막, 비파괴 러프컷, Premiere 교환 XML, Smart Silence Split, 체크포인트 및 결과 보고 기능을 제공합니다.

## 설치

공통 설치는 Python 3.11 이상과 FFmpeg/FFprobe가 필요합니다. 개발 의존성은 저장소 루트에서 설치합니다.

```bash
python -m pip install -r requirements-dev.txt
python -m pip install -e ./engine
```

Whisper는 기본 설치에 포함하지 않습니다. 운영체제 프로필과 GPU 런타임을 확인한 뒤 필요한 선택 의존성만 설치합니다.

```bash
python -m pip install -e './engine[macos]'
# Windows CPU 전사
python -m pip install -e './engine[windows-cpu]'
# Windows CUDA 전사는 확인된 NVIDIA/CUDA 환경에서만 선택
python -m pip install -e './engine[windows]'
```

macOS 설치 스크립트는 기본적으로 개발 의존성만 설치하며 `--with-whisper`를 지정해야 Whisper를 추가합니다. Windows 스크립트도 기본 경량 설치를 사용하고 `-WithWhisper`, `-WithCuda` 옵션으로 전사 백엔드를 선택합니다.

## 공통 계약 내보내기

`vea export-timeline-ir PROJECT`는 `prepare`가 만든 `04_ROUGHCUT/edit_map.json`을 공통 계약 `TimelineIR` v1(`contracts/schemas/contracts-v1.schema.json#/$defs/TimelineIR`)으로 `04_ROUGHCUT/timeline_ir.json`에 씁니다. V1 한 트랙과 원본 오디오 스트림마다 오디오 트랙 하나를 두고, 컷 위치는 정수 프레임과 유리수 FPS로 기록합니다. 원본 지문은 크기·수정 시각·해시만 남기고 로컬 절대 경로는 넣지 않습니다. `--output`으로 프로젝트의 원본이나 재개에 필요한 파일(`project.json`, `02_INSTRUCTIONS/request.json`, `03_ANALYSIS/*`, `edit_map.json`, CFR sidecar 등)을 가리키면 별칭 경로까지 거부하고, TimelineIR 내보내기는 항상 새 파일만 만듭니다. 출력 경로에 무엇이든(일반 파일·FIFO·symlink) 있으면 그것을 열거나 옮기지 않고 거부하며, `04_ROUGHCUT/timeline_ir_v2.json`처럼 다른 이름이나 버전을 붙인 새 경로를 `--output`으로 지정하라고 안내합니다. 같은 이름을 교체하던 `--overwrite`는 지원 중단되어, 받으면 같은 안내와 함께 거부합니다(기능 축소: 이전 내보내기를 갱신하려면 새 이름으로 내보낸 뒤 직접 정리합니다). 확인 뒤 다른 작성자가 그 자리에 파일을 만들어도 덮지 않습니다. 완성하고 fsync한 JSON은 출력 폴더 안의 비공개 임시 폴더에서 하드 링크로만 공개하므로 미완성 파일이 보이지 않고, 하드 링크를 지원하지 않는 볼륨(FAT/exFAT 등)에서는 쓰지 않고 다른 경로를 안내합니다. 이 파일을 실제 Premiere 시퀀스로 만드는 host adapter는 아직 없으며, Premiere에는 지금처럼 `roughcut.xml`을 가져옵니다.

## 안전 경계

- Workspace manifest 파일명은 `.vea-workspace.json`이며 영상 데이터는 코드 저장소 외부에 둡니다.
- 원본 미디어와 기존 편집 프로젝트를 자동으로 덮어쓰거나 삭제하지 않습니다.
- Smart Silence Split은 후보와 검증 정보를 별도 산출물로 남기고 자동 삭제하지 않습니다.
- `vea` CLI 이름은 이전 사용자 호환성을 위해 유지됩니다.
- Apple Silicon, CUDA, Premiere 및 XML 호스트 동작은 실제 환경 검증이 되기 전까지 지원 완료로 간주하지 않습니다.

기능별 현재 상태는 [`../docs/FEATURE_SUPPORT_MATRIX.md`](../docs/FEATURE_SUPPORT_MATRIX.md)를 기준으로 확인하세요.
