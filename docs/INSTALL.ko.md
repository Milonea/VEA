# VEA 설치·실행 안내 (한국어)

[English](INSTALL.en.md)

이 안내만으로 판매자에게 묻지 않고 설치부터 첫 러프컷, 라이선스 인증, 문제 해결까지 할 수 있도록 정리했습니다. 각 단계 끝에 확인 방법이 있습니다. 오류가 나면 화면의 오류 코드로 `vea recover <코드>`를 실행하거나 아래 [문제 해결](#문제-해결)에서 같은 코드를 찾습니다.

<!-- step: requirements -->
## 1. 준비물

- macOS 13 이상(Apple Silicon/Intel) 또는 Windows 10/11 64비트
- Python 3.11 이상
- FFmpeg·FFprobe(원본 분석·음성 추출)
- 선택: 로컬 전사용 faster-whisper(설치 스크립트 옵션으로 설치)
- 작업 폴더가 있는 디스크에 5 GiB 이상 여유 공간

확인: 터미널에서 `python3 --version`(Windows는 `py -3 --version`)과 `ffmpeg -version`이 실행되면 됩니다.

<!-- step: install -->
## 2. 설치

판매 페이지에서 받은 설치본 폴더(또는 공개 저장소 사본)에서 실행합니다.

```sh
# macOS (전사 엔진까지 설치하려면 --with-whisper)
sh engine/scripts/install-macos.sh --with-whisper
source engine/.venv-macos/bin/activate
```

```powershell
# Windows PowerShell (전사 엔진 CPU 프로필. NVIDIA GPU는 -WithCuda 추가)
powershell -ExecutionPolicy Bypass -File engine\scripts\install-windows.ps1 -WithWhisper
& engine\.venv-windows\Scripts\Activate.ps1
```

설치 스크립트는 끝에서 `vea setup check`를 실행합니다.

확인: `vea --version`이 버전을 출력합니다. Windows CUDA 설정은 [Windows 운영 안내](WINDOWS_PRODUCTION.md)에 있습니다.

<!-- step: setup-check -->
## 3. 환경 검사

```sh
vea setup check
```

Python 버전, FFmpeg·FFprobe와 실행 가능 여부, 전사 엔진, 작업 폴더, 디스크 여유 공간, 라이선스 폴더 쓰기 권한, 라이선스 상태를 검사합니다. `[실패]`가 있으면 종료 코드 2로 끝나고 바로 아래에 오류별 해결 방법이 나옵니다. `[경고]`는 일부 기능만 제한됩니다. 기계가 읽을 결과가 필요하면 `vea setup check --json`(계약 `vea-setup-check-v1`)을 씁니다. 영어 안내는 `--lang en` 또는 환경 변수 `VEA_LANG=en`입니다.

확인: 마지막 줄이 `모든 필수 검사 통과` 또는 `필수 검사 통과(일부 기능 제한)`입니다.

<!-- step: license -->
## 4. 시험판·구매 라이선스 인증

판매용 설치본(release 빌드)은 처리 명령 전에 라이선스를 확인합니다. 공개 소스 빌드는 라이선스가 필요 없습니다.

1. 판매 페이지에서 시험판을 신청하거나 구매하면 라이선스 파일(`.json`)이 메일로 자동 발송됩니다. 판매자 승인 단계는 없습니다.
2. 구매할 때 기기 코드를 묻는 경우 `vea license machine-code` 값을 입력합니다. 이 값은 하드웨어 정보를 해시한 것이라 이름·주소를 담지 않습니다.
3. 받은 파일로 인증합니다. 인증은 이 컴퓨터에서 서명을 확인할 뿐 네트워크를 쓰지 않습니다.

```sh
vea license activate <라이선스 파일>
vea license status
```

4. 인증 뒤에는 인터넷이 끊겨도 실행됩니다. 실행할 때마다 로컬 파일만으로 서명·만료·기기·시계를 다시 확인합니다.
5. 시험판이 끝나면(`LICENSE_EXPIRED`) 구매 라이선스 파일로 `vea license activate`를 다시 실행합니다. 프로젝트 파일은 그대로이므로 `vea resume <프로젝트>`로 이어 갑니다.

확인: `vea license status`가 `라이선스: standard 인증됨(오프라인 재확인)`처럼 나옵니다.

<!-- step: sample -->
## 5. 샘플 프로젝트로 첫 실행

```sh
vea sample create <새 폴더>
cd <새 폴더>
vea prepare --source sample_source.mkv --instructions-file instructions.txt --project-dir project --transcribe-streams 1 --output-streams 1
```

`vea sample create <새 폴더> --run`은 만들고 바로 실행합니다. 샘플 영상은 FFmpeg 시험 신호로 만든 8초 합성 영상(음성 2개 트랙)이며 실제 촬영본이 아닙니다. 폴더가 비어 있지 않으면 덮어쓰지 않고 멈춥니다(`SAMPLE_TARGET_NOT_EMPTY`).

확인: `project/04_ROUGHCUT/roughcut.xml`이 생기고 마지막 줄이 `검증 상태: 자동 검사 통과`입니다. `vea report project`로 단계별 결과를 봅니다. XML을 Premiere에서 가져오면 3개 구간(0–2초, 3–5초, 6–8초)이 이어 붙어 있습니다.

<!-- step: first-project -->
## 6. 내 원본으로 실행

```sh
vea receive --source <원본 영상> --instructions-file <의뢰문.txt> --project-dir <프로젝트 폴더>
```

자세한 흐름은 [편집자 안내](EDITOR_GUIDE.md)에 있습니다. VEA는 원본 파일과 기존 시퀀스를 덮어쓰거나 지우지 않습니다.

<!-- step: diagnostics -->
## 7. 진단 묶음 만들기(동의 기반)

혼자 해결되지 않을 때만 씁니다. VEA는 진단 내용을 어디에도 전송하지 않습니다. 로컬 ZIP 파일만 만들고, 그 파일을 확인한 뒤 직접 보낼지 정합니다.

```sh
vea diagnostics export --output <진단.zip> --project-dir <프로젝트 폴더>
```

1. 먼저 포함·제외 목록을 보여 줍니다. 동의하지 않으면 파일을 만들지 않습니다(`DIAGNOSTICS_CONSENT_REQUIRED`). 터미널에서 `y`로 답하거나 `--yes`를 붙이면 동의한 것으로 기록합니다.
2. 기본 제외: 원본 영상·음성·이미지·Premiere 프로젝트(항상 제외), 의뢰문(항상 제외), 전사문·자막(기본 제외), 사용자 이름·호스트 이름·절대 경로(가림 처리), 이메일 주소(항상 가림).
3. 포함: 환경 요약(OS·Python·VEA 버전), 환경 검사 결과, 라이선스 상태(라이선스 ID는 해시), 프로젝트 단계 이름·상태·오류 종류(예외 이름)와 검증 이슈 코드. 오류 문장 자체는 경로나 전사문을 담을 수 있어 넣지 않습니다.
4. 전사문이 꼭 필요하면 `--include-transcripts`로 직접 고릅니다. 이때도 `07_TRANSCRIPTS` 폴더 바로 아래의 `.srt`·`.vtt`·`.json`만 들어가고, 의뢰문 폴더(대소문자 무관)와 해석된 의뢰문은 들어가지 않습니다. `--include-paths`는 전사 파일 이름과 사용자·호스트 이름을 가리지 않습니다. 이 선택도 진단 파일의 동의 기록에 남습니다.
5. 같은 이름의 파일이 있으면 덮어쓰지 않습니다(`DIAGNOSTICS_OUTPUT_EXISTS`).

확인: ZIP 안의 `diagnostics.json`(계약 `vea-diagnostics-bundle-v1`)에 포함 파일 목록·해시, 제외 항목, 동의 기록이 있습니다.

<!-- step: troubleshooting -->
## 문제 해결

모든 오류 코드는 `vea recover --list`로 볼 수 있고, `vea recover <코드>`가 아래와 같은 안내를 출력합니다. 해결되지 않으면 7단계의 진단 묶음을 만듭니다.

### PYTHON_VERSION_UNSUPPORTED

**Python 버전이 낮습니다** — VEA는 Python 3.11 이상에서만 실행됩니다.

1. python.org에서 Python 3.11 이상을 설치합니다.
2. 설치 스크립트(install-macos.sh 또는 install-windows.ps1)를 다시 실행합니다.
3. `vea setup check`로 다시 확인합니다.

### FFMPEG_MISSING

**FFmpeg를 찾지 못했습니다** — 원본 분석·음성 추출에 필요한 ffmpeg가 PATH에 없습니다.

1. macOS: `brew install ffmpeg`, Windows: `winget install Gyan.FFmpeg`로 설치합니다.
2. 터미널을 새로 열어 `ffmpeg -version`이 실행되는지 확인합니다.
3. `vea setup check`로 다시 확인합니다.

### FFPROBE_MISSING

**FFprobe를 찾지 못했습니다** — 원본 스트림 분석에 필요한 ffprobe가 PATH에 없습니다. 보통 FFmpeg와 함께 설치됩니다.

1. FFmpeg 전체 배포본을 설치합니다(FFMPEG_MISSING 안내와 같음).
2. 터미널을 새로 열어 `ffprobe -version`이 실행되는지 확인합니다.
3. `vea setup check`로 다시 확인합니다.

### FFMPEG_NOT_RUNNABLE

**FFmpeg를 실행할 수 없습니다** — ffmpeg 파일은 있지만 실행이 실패했습니다(권한, 손상, 보안 차단).

1. 터미널에서 `ffmpeg -version`을 직접 실행해 오류를 확인합니다.
2. macOS 보안 차단이면 시스템 설정 > 개인정보 보호 및 보안에서 허용합니다.
3. FFmpeg를 다시 설치한 뒤 `vea setup check`를 실행합니다.

### TRANSCRIBER_NOT_INSTALLED

**로컬 전사 엔진이 설치되지 않았습니다** — faster-whisper가 없어 자동 전사를 쓸 수 없습니다. 러프컷·XML 생성은 됩니다.

1. macOS: `engine/scripts/install-macos.sh --with-whisper`를 실행합니다.
2. Windows: `engine/scripts/install-windows.ps1 -WithWhisper`를 실행합니다(NVIDIA GPU는 `-WithCuda` 추가).
3. `vea setup check`에서 경고가 사라졌는지 확인합니다.

### WORKSPACE_UNRESOLVED

**영상 작업 폴더가 연결되지 않았습니다** — 프로젝트를 만들 기본 폴더가 정해지지 않았습니다. 명령마다 `--project-dir`를 주면 됩니다.

1. `vea workspace init <폴더>`로 작업 폴더 manifest를 미리 봅니다.
2. 또는 명령마다 `--project-dir`를 지정합니다.
3. `vea setup check`로 다시 확인합니다.

### DISK_SPACE_LOW

**디스크 여유 공간이 부족합니다** — 작업 폴더가 있는 디스크의 여유 공간이 5 GiB보다 적습니다.

1. 필요 없는 파일을 정리하거나 여유 공간이 큰 디스크를 작업 폴더로 씁니다.
2. 원본 파일은 지우지 않습니다.
3. `vea setup check`로 다시 확인합니다.

### WRITE_PERMISSION_DENIED

**폴더에 쓸 수 없습니다** — 작업 폴더나 라이선스 폴더에 파일을 만들 권한이 없습니다.

1. 폴더 권한(읽기 전용 디스크, 동기화 폴더 잠금)을 확인합니다.
2. 쓰기 가능한 폴더를 작업 폴더로 지정합니다.
3. `vea setup check`로 다시 확인합니다.

### LICENSE_MISSING

**인증된 라이선스가 없습니다** — 이 컴퓨터에서 라이선스를 인증한 적이 없습니다.

1. 구매 또는 시험판 신청 후 받은 메일의 라이선스 파일(.json)을 저장합니다.
2. `vea license activate <라이선스 파일>`을 실행합니다.
3. `vea license status`로 인증 상태를 확인합니다.

### LICENSE_FILE_INVALID

**라이선스 파일 형식이 맞지 않습니다** — 파일이 잘렸거나 다른 파일입니다.

1. 메일에 첨부된 원래 라이선스 파일을 다시 저장합니다(내용을 편집하지 않습니다).
2. 구매 페이지의 '라이선스 다시 받기'로 새 사본을 받습니다.
3. `vea license activate <라이선스 파일>`을 다시 실행합니다.

### LICENSE_SIGNATURE_INVALID

**라이선스 서명이 맞지 않습니다** — 라이선스 내용이 바뀌었거나 손상되었습니다.

1. 라이선스 파일을 편집하지 않은 원본으로 바꿉니다.
2. 구매 페이지에서 새 사본을 받아 `vea license activate`를 다시 실행합니다.

### LICENSE_UNTRUSTED_KEY

**이 빌드가 신뢰하지 않는 라이선스입니다** — 다른 판매처·시험 환경의 라이선스이거나 이 설치본이 공개 소스 빌드입니다.

1. 판매 페이지에서 받은 설치본(release 빌드)을 설치했는지 확인합니다.
2. 시험 환경 라이선스는 시험 환경에서만 사용합니다.
3. `vea license status`로 다시 확인합니다.

### LICENSE_PRODUCT_MISMATCH

**다른 제품의 라이선스입니다** — 이 라이선스는 VEA용이 아닙니다.

1. 구매 메일에서 VEA 라이선스 파일을 찾아 `vea license activate`를 실행합니다.

### LICENSE_NOT_YET_VALID

**아직 사용할 수 없는 라이선스입니다** — 라이선스 시작 시각 전이거나 시스템 시계가 늦습니다.

1. 시스템 날짜·시간과 시간대를 자동 설정으로 맞춥니다.
2. 시작 시각이 지난 뒤 `vea license status`로 다시 확인합니다.

### LICENSE_EXPIRED

**라이선스가 만료되었습니다** — 시험판 기간 또는 라이선스 유효 기간이 끝났습니다. 프로젝트 파일은 그대로 있습니다.

1. 판매 페이지에서 구매하면 메일로 구매 라이선스 파일이 옵니다.
2. `vea license activate <구매 라이선스 파일>`로 인증합니다.
3. 기존 프로젝트는 `vea resume <프로젝트>`로 이어서 진행합니다.

### LICENSE_VERSION_NOT_COVERED

**구매한 버전 범위를 넘는 업데이트입니다** — 이 라이선스가 포함하는 최고 버전보다 새 VEA를 설치했습니다.

1. 라이선스에 포함된 버전의 설치본을 다시 설치하거나
2. 판매 페이지에서 업데이트 라이선스를 받아 `vea license activate`를 실행합니다.

### LICENSE_MACHINE_MISMATCH

**다른 컴퓨터용 라이선스입니다** — 라이선스 또는 인증 기록이 다른 컴퓨터에 묶여 있습니다(폴더 복사, 하드웨어 변경).

1. `vea license machine-code`로 이 컴퓨터의 코드를 확인합니다.
2. 판매 페이지의 '기기 변경'에서 새 코드로 라이선스를 다시 받습니다.
3. `vea license activate <새 라이선스 파일>`을 실행합니다.

### LICENSE_CLOCK_ROLLBACK

**시스템 시각이 뒤로 돌아갔습니다** — 마지막 확인 시각보다 24시간 넘게 이른 시각입니다.

1. 시스템 날짜·시간을 자동 설정으로 맞춥니다.
2. `vea license status`로 다시 확인합니다.

### LICENSE_ACTIVATION_TAMPERED

**인증 기록이 손상되었습니다** — 라이선스 폴더의 installation.json이 손상되었거나 인증 기록이 라이선스와 맞지 않습니다.

1. 원래 라이선스 파일로 `vea license activate <라이선스 파일>`을 다시 실행합니다(새 인증 기록을 씁니다).

### LICENSE_DOWNGRADE_REFUSED

**구매 라이선스를 시험판으로 바꾸지 않습니다** — 유효한 구매 라이선스가 이미 인증되어 있습니다.

1. 추가 작업이 필요 없습니다. `vea license status`로 구매 라이선스 상태를 확인합니다.

### LICENSE_INSTALL_BUSY

**다른 VEA 실행이 라이선스를 쓰고 있습니다** — 다른 창이나 작업에서 라이선스 인증 또는 확인이 진행 중입니다. 설치된 라이선스는 바뀌지 않았습니다.

1. 다른 VEA 실행이 끝날 때까지 기다립니다.
2. `vea license activate <라이선스 파일>`을 다시 실행합니다.

### SAMPLE_TARGET_NOT_EMPTY

**샘플 폴더가 비어 있지 않습니다** — 기존 파일을 덮어쓰지 않기 위해 비어 있거나 없는 폴더만 사용합니다.

1. 새 폴더 이름으로 `vea sample create <새 폴더>`를 실행합니다.

### DIAGNOSTICS_CONSENT_REQUIRED

**진단 내보내기에 동의가 필요합니다** — 동의 없이 진단 파일을 만들지 않습니다. 미리보기만 표시했습니다.

1. 표시된 포함·제외 목록을 확인합니다.
2. 동의하면 `--yes`를 붙여 다시 실행합니다.

### DIAGNOSTICS_OUTPUT_EXISTS

**진단 파일이 이미 있습니다** — 기존 파일을 덮어쓰지 않습니다.

1. 다른 파일 이름으로 `--output`을 지정합니다.

### UNEXPECTED_ERROR

**예상하지 못한 오류입니다** — 분류되지 않은 오류로 명령이 멈췄습니다. 완료된 체크포인트와 원본은 그대로입니다.

1. `vea setup check`로 환경 문제가 없는지 확인합니다.
2. 같은 명령을 다시 실행하거나 `vea resume <프로젝트>`로 이어 갑니다.
