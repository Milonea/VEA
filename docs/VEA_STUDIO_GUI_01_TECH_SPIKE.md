# VEA Studio GUI-01 기술 검증: Tauri(+React/TS) 대 PySide6

> 후속: 브리지는 GUI-03(AMO-28)에서 `vea-studio-bridge-v1`로 정식화했습니다. v0 메서드는 그대로 유지되며, 현재 계약은 [브리지 프로토콜 문서](VEA_STUDIO_BRIDGE_PROTOCOL.md)를 따릅니다. 아래 내용은 GUI-01 당시 기록입니다.

기준일 2026-12-18. VEA Studio Phase 2의 첫 작업(GUI-01)입니다. 기존 Python 엔진(`engine/src/vea/`)과 `vea` CLI는 그대로 두고, 데스크톱 호스트 두 후보를 같은 통신 계층 위에서 비교했습니다. 이 문서는 결정 근거 기록이며 프로덕션 GUI 완료를 뜻하지 않습니다.

## 1. 결론과 권장안

**권장: PySide6(Qt Widgets) 호스트 + 별도 프로세스 Python 브리지(`vea-studio-bridge-v0`).** 단, GUI-02에서 아래 [검증 대기](#7-검증-대기와-후속-작업) 항목 중 프레임 정확 탐색과 Windows 실기가 통과해야 확정합니다. 사용자(저장소 소유자) 결정 전까지는 권장안입니다.

핵심 근거(자세한 비교는 [4절](#4-기준별-비교)):

1. **배포 크기 차이가 결정 요인이 아닙니다.** 어느 쪽이든 Python 런타임과 전사 엔진을 함께 배포해야 합니다. 이 Mac에서 faster-whisper를 포함한 Python 브리지 단독 번들이 182 MB였고(Tauri의 sidecar에 해당), Qt Widgets·Multimedia를 포함한 PySide6 앱 번들은 전사 엔진 없이 117 MB였습니다. Tauri의 작은 셸 크기 이점은 이 공통 비용 앞에서 상대적으로 작습니다. Windows CUDA 런타임은 두 방식에 똑같이 붙습니다.
2. **VEA 원본의 핵심 형식을 그대로 재생합니다.** Qt Multimedia(FFmpeg 백엔드 내장)로 OBS식 MKV(영상 1 + 제목 붙은 오디오 2개: voice, game)를 열어 오디오 트랙 목록을 읽고 두 번째 트랙으로 전환하는 것을 실측했습니다. 웹뷰 `<video>`는 macOS(WKWebView)와 Windows(WebView2)의 코덱·컨테이너·오디오 트랙 선택 지원이 서로 달라(추정) 프록시 생성이 사실상 필수입니다.
3. **언어 스택이 하나 줄어듭니다.** Tauri는 Rust 셸 + TS UI + Python 엔진 3계층이고 sidecar 패키징(대상 triple별 단일 실행 파일)이 추가로 필요합니다. PySide6는 UI와 엔진이 같은 Python이라 빌드·디버깅·CI가 한 언어로 끝납니다.
4. **통신 계층을 공유하므로 되돌리기 비용이 낮습니다.** 두 PoC 모두 같은 stdio JSON-RPC 브리지를 씁니다. GUI-02에서 PySide6가 기준을 통과하지 못하면 브리지와 엔진은 그대로 두고 호스트만 Tauri로 바꿀 수 있습니다.

Tauri를 다시 검토할 조건: (a) Qt Multimedia의 프레임 단위 탐색·Windows 하드웨어 디코딩이 요구를 못 맞추고 프록시 재생으로 가야 하는 경우, (b) UI 요구가 웹 생태계(복잡한 타임라인 위젯, 웹 디자인 시스템)에 크게 기대는 경우, (c) LGPL 준수 비용이 판매 빌드에서 받아들일 수 없는 경우.

## 2. 범위·방법·환경

| 항목 | 값 |
| --- | --- |
| 실측 호스트 | macOS, Apple Silicon(arm64) 1대. Windows·Linux 데스크톱 실측 없음 |
| Python | 3.13.3 임시 가상환경(저장소 밖), 저장소 CI는 3.12 |
| PySide6 / Qt | 6.12.1 / 6.12.1 (Qt Multimedia FFmpeg 백엔드: FFmpeg 9.0.2, LGPL 2.1+) |
| Tauri 프론트엔드 | `@tauri-apps/api` 2.13.0, `@tauri-apps/plugin-shell` 2.6.0, `@tauri-apps/cli` 2.13.1, React 19.3.1, Vite 7.3.8, TypeScript 5.9.3 |
| Rust | **이 Mac에 설치되어 있지 않음.** Tauri Rust 셸은 빌드·실행하지 못했습니다(검증 대기) |
| 패키징 | PyInstaller 6.22.3, faster-whisper 1.2.1(ctranslate2 4.9.3, onnxruntime 1.32.0, PyAV) |
| 미디어 | 모두 FFmpeg `lavfi` 시험 신호로 임시 폴더에 생성 후 삭제. 사용자 미디어는 쓰지 않았고 저장소에 미디어를 넣지 않았습니다 |

상태 표기: **실측**(이 Mac에서 직접 측정), **CI**(저장소 테스트로 매 PR 자동 확인), **추정**(공개 문서·일반 지식 기반, 미측정), **검증 대기**(실기 필요, 통과로 보지 않음).

## 3. 산출물

| 경로 | 내용 | 검증 |
| --- | --- | --- |
| `engine/src/vea/studio_bridge.py` | 실험용 stdio JSON-RPC 브리지(`python -m vea.studio_bridge`). `bridge.hello/ping/shutdown`, `media.probe`, `media.waveform`(진행률 스트리밍·취소), `job.simulate`, `job.cancel` | CI |
| `engine/tests/test_studio_bridge.py` | 프레이밍, 오류 코드, 진행률 순서, stdout 오염 차단, 실제 파이프 취소, 한글 경로 파형·원본 불변 | CI |
| `spikes/gui-01/tauri/src/bridge-client.js` | Tauri 웹뷰와 Node가 함께 쓰는 전송 중립 클라이언트 | CI(`npm test`) |
| `spikes/gui-01/tauri/src/waveform-session.js` | 파형 요청 세션. 계산 중 새 미디어를 열면 이전 요청을 취소하고, 가장 최근 요청만 파형·진행률·취소 대상을 갱신 | CI(`npm test`) |
| `spikes/gui-01/tests/bridge-client.test.mjs` | Node가 실제 Python 브리지를 띄워 클라이언트와 파형 세션(두 파일 연달아 열기)을 검사 | CI(`npm test`) |
| `spikes/gui-01/tauri/` | Tauri 2 + React/TS PoC(파형·영상·진행률·취소·다크 테마·한/영 전환) | `tsc --noEmit`·`vite build` 실측, Rust 셸 검증 대기 |
| `spikes/gui-01/pyside6/vea_studio_poc.py` | PySide6 PoC(같은 기능 + `--smoke` 헤드리스 자체 검사) | 실측(offscreen) |

브리지는 실험용이라 `contracts/`의 버전 계약에 넣지 않았고, `vea` CLI와 기존 명령은 바꾸지 않았습니다. 브리지는 미디어를 읽기만 하며(FFprobe/FFmpeg, `file,pipe` 프로토콜만 허용) 원본을 쓰거나 옮기거나 지우지 않습니다.

## 4. 기준별 비교

### 4.1 Python 의존성·FFmpeg·Whisper 런타임 패키징과 배포

| 측정(PyInstaller, onedir 기준) | 크기 | 첫 실행 `bridge.ready` | 이후 중앙값(5회) | 상태 |
| --- | --- | --- | --- | --- |
| `python -m vea.studio_bridge`(가상환경, 비교 기준) | — | 41 ms | 39 ms | 실측 |
| 브리지 단독 onedir | 18 MB | 1,966 ms | 49 ms | 실측 |
| 브리지 단독 onefile | 7.6 MB | 1,644 ms | 1,490 ms | 실측 |
| 브리지 + faster-whisper onedir(모듈 즉시 import) | 182 MB | 20,582 ms | 266 ms | 실측 |
| PySide6 PoC 앱 onedir(`.app`, Qt Widgets·Multimedia, 전사 엔진 제외) | 117 MB | — | — | 실측 |
| 설치된 PySide6 전체 wheel(Addons·WebEngine 포함) | 1.2 GB | — | — | 실측(번들에는 필요 모듈만 들어감) |

관찰:

- **서명 안 된 번들의 첫 실행 지연**: onedir 첫 실행이 2.0 s, faster-whisper 포함 번들은 20.6 s였고 두 번째부터 49 ms·266 ms로 떨어졌습니다. macOS가 처음 보는 서명 없는 실행 파일을 검사하는 비용으로 보입니다(추정). 판매 빌드는 두 방식 모두 코드 서명·공증(hardened runtime)이 필요하며 서명 후 첫 실행 시간은 검증 대기입니다.
- **onefile은 매번 1.5 s**가 걸렸습니다(실행할 때마다 압축 해제). 상주 프로세스라도 GUI 시작이 늦어지므로 onedir를 권장합니다. Windows에서 PyInstaller onefile은 백신 오탐이 잦다는 보고가 많아(추정) 여기서도 onedir가 유리합니다.
- **전사 엔진은 import를 늦춥니다**: faster-whisper를 미리 import하면 브리지 기동이 49 → 266 ms로 늘었습니다. 실제 브리지는 전사 요청 때 import해야 합니다.
- **Windows CUDA**: `engine/pyproject.toml`의 `windows` extra는 `nvidia-cublas-cu12`·`nvidia-cuda-runtime-cu12`를 함께 설치합니다. 이 런타임은 수백 MB 단위로 커지며(추정) 두 호스트에 똑같이 붙습니다. CPU 전용 판매본과 CUDA 판매본을 나눌지 GUI-02에서 정해야 합니다. 크기·동작은 Windows 실기 검증 대기입니다.
- **FFmpeg**: 엔진은 PATH의 FFmpeg/FFprobe를 씁니다. 판매 빌드에서 FFmpeg를 함께 배포할지(라이선스 구성 LGPL/GPL 확인 필요)는 호스트와 무관한 공통 결정입니다. PySide6 번들에는 Qt Multimedia용 FFmpeg 라이브러리(`libavcodec` 등 LGPL)가 이미 들어 있지만 엔진의 `ffmpeg` 실행 파일을 대신하지는 않습니다.

| 기준 | Tauri(+React/TS) | PySide6 |
| --- | --- | --- |
| Python 런타임 | 별도 sidecar(PyInstaller 등)로 동결해 함께 배포. Tauri `bundle.externalBin`은 대상 triple 이름이 붙은 실행 파일 하나를 기대하므로(추정) onedir 번들은 `resources`로 넣고 Rust에서 경로를 찾아 띄우는 추가 작업이 필요 | 앱 자체가 Python. 한 번의 PyInstaller onedir 빌드로 UI·엔진·전사 엔진이 함께 들어감. 브리지는 같은 실행 파일을 브리지 모드로 다시 띄우거나 내부 스레드로 실행 |
| 툴체인 | Rust + Node + Python(3개). CI에 Rust 캐시·대상별 빌드 필요 | Python(+ 이미 있는 Node 테스트). 기존 CI 구성과 같음 |
| UI 런타임 크기 | 셸 자체는 수 MB(공식 자료 기준, 추정). 웹뷰는 OS 제공 | Qt 프레임워크 약 100 MB(실측: 번들 안 `PySide6` 99 MB, QML 모듈 제외로 더 줄일 여지 있음) |
| 라이선스 | Tauri MIT/Apache-2.0 | PySide6·Qt LGPLv3, Qt Multimedia FFmpeg LGPL 2.1+. 동적 링크 유지, 라이선스 고지, 사용자가 Qt 라이브러리를 교체할 수 있는 배포 형태(onedir가 해당) 필요. 판매 빌드 전 [라이선스 기록](LICENSE_PROVENANCE.md)에 근거 추가 필요 |

### 4.2 Python 엔진과의 통신 계층·진행률 스트리밍

두 호스트 모두 같은 프로토콜로 실측했습니다.

- **방식**: 엔진을 별도 프로세스로 띄우고 stdin/stdout에 JSON-RPC 2.0을 한 줄에 하나(NDJSON)씩 주고받습니다. JSON은 ASCII로 이스케이프해 Windows 코드 페이지·파이프 인코딩 문제를 피합니다(한글 에코·한글 경로 테스트 통과, CI).
- **stdout 보호**: 브리지가 시작되면 `sys.stdout`을 stderr로 돌립니다. 엔진 코드의 `print`가 프로토콜 스트림을 깨뜨리지 않는 것을 테스트로 확인했습니다(CI).
- **진행률**: 긴 작업은 작업 스레드에서 돌고, 요청 id를 작업 id로 써서 `progress` 알림(`fraction` 0~1, `stage`)을 보낸 뒤 응답을 한 번 보냅니다. 알림은 50 ms 간격으로 줄이고 마지막 1.0은 항상 보냅니다. 단조 증가와 "알림이 응답보다 먼저" 순서를 테스트로 확인했습니다(CI).
- **취소**: `job.cancel`은 작업의 FFmpeg 하위 프로세스를 종료하고 원래 요청을 `-32800`(LSP `RequestCancelled`와 같은 값)으로 끝냅니다. Python·Node·Qt 세 클라이언트에서 확인했습니다(CI, 실측).
- **오류 격리**: 브리지가 죽거나(CUDA 드라이버 오류 등) 멈춰도 UI 프로세스는 살아 있고 다시 띄울 수 있습니다. 이 때문에 PySide6에서도 엔진을 같은 프로세스 스레드로 돌리지 않고 별도 프로세스를 권장합니다.
- **대용량 결과**: 1시간 오디오(8 kHz 모노 디코딩)를 4,000 구간 파형으로 만드는 데 2.3 s, 진행률 알림 33회였습니다(실측). 파형은 한 줄 JSON으로 충분하지만, 썸네일·장시간 타임라인 파형은 브리지가 작업 폴더에 파일로 쓰고 경로만 돌려주는 방식이 맞습니다(GUI-02 설계 항목).

| 측정 | Tauri 경로 | PySide6 경로 |
| --- | --- | --- |
| 브리지 준비(`bridge.ready`)까지 | Node 대용 측정만 가능 | 47~49 ms(실측, offscreen) |
| 요청 왕복 | Node `child_process` 평균 0.03 ms/200회(실측, 로컬 파이프) | `bridge.hello` 3.2 ms(실측, Qt 이벤트 루프 경유 첫 요청) |
| 실제 앱 경로 | Rust `plugin-shell` → 웹뷰 이벤트 1단계가 추가됨. 측정은 검증 대기 | `QProcess` 시그널 → 위젯, 추가 단계 없음 |
| 클라이언트 코드 | `bridge-client.js`(웹뷰·Node 공유) | `BridgeProcess`(같은 규칙의 Python 구현) |

### 4.3 영상·파형·자막·타임라인 UI, 다크 테마·다국어

| 기준 | Tauri(+React/TS) | PySide6 |
| --- | --- | --- |
| 영상 재생 | `<video>` + asset protocol. macOS는 WKWebView(AVFoundation), Windows는 WebView2(Chromium)라 지원 코덱·컨테이너가 OS마다 다름. MKV·ProRes·다중 오디오 트랙 선택은 보장되지 않아(추정) 엔진의 CFR/H.264 프록시가 사실상 필수 | Qt Multimedia(FFmpeg 백엔드 내장). MKV + 오디오 2트랙 로드, 트랙 제목(voice/game) 읽기, 활성 트랙 전환 **실측**. 두 OS에서 같은 FFmpeg 백엔드를 씀(Windows는 검증 대기) |
| 프레임 정확 탐색 | `requestVideoFrameCallback` 등으로 가능하나 웹뷰별 차이(추정) | `setPosition`은 ms 단위, 프레임 정확도는 **검증 대기**. 필요하면 엔진이 프레임을 디코딩해 제공 |
| 파형 | Canvas 2D. PoC 빌드 통과 | `QPainter`. PoC 렌더 실측 |
| 자막 편집 | DOM·CSS로 서식 있는 편집이 쉬움 | `QTableView`/`QTextEdit`. 기능은 충분, 꾸미기는 더 손이 감 |
| 타임라인 | Canvas/DOM, 웹 라이브러리 다양 | `QGraphicsView`로 수천 개 항목 처리에 적합(추정) |
| 다크 테마 | CSS 변수(PoC 적용) | Fusion 스타일 + `QPalette`(PoC 적용·렌더 실측). macOS 기본 스타일은 시스템 다크 모드를 따름 |
| 다국어 | i18n 사전(PoC), 프로덕션은 ICU 기반 라이브러리 | 사전(PoC, 한/영 전환 실측), 프로덕션은 Qt Linguist(`.ts`/`.qm`) + `QTranslator` |
| 한글 IME 입력 | 검증 대기 | 검증 대기 |

### 4.4 Mac(Apple Silicon)·Windows 호환성

| 기준 | Tauri(+React/TS) | PySide6 |
| --- | --- | --- |
| Apple Silicon | 프론트엔드 빌드만 실측. Rust 셸·`.app` 번들은 검증 대기(Rust 미설치) | arm64 wheel 설치·실행, `.app` onedir 번들 생성 **실측** |
| Windows x64 | WebView2 필요(Windows 11 기본 포함, Windows 10은 설치 관리자가 부트스트랩, 추정). NSIS 대상 설정만 작성 | win_amd64 wheel 제공(추정). 실행은 검증 대기 |
| 렌더링 일관성 | 웹뷰 엔진이 OS마다 다름(WebKit 대 Chromium) | Qt가 직접 그려 OS 간 동일 |
| 서명·공증 | 필요(공통) | 필요(공통). Qt 프레임워크가 많아 서명 대상 파일 수가 많음 |

## 5. 위험과 완화

| 위험 | 대상 | 완화 |
| --- | --- | --- |
| Qt Multimedia 프레임 정확 탐색 부족 | PySide6 | GUI-02 첫 검사 항목. 부족하면 엔진의 프레임 디코딩(PyAV)으로 스크럽 미리보기를 보완하거나 Tauri 재검토 |
| LGPL 준수 | PySide6 | onedir 유지, 고지·교체 가능 구조, 판매 빌드 전 라이선스 기록 갱신 |
| 번들 크기(Qt ~100 MB) | PySide6 | QML·Quick·VirtualKeyboard 등 미사용 모듈 제외. 전사 엔진 대비 작은 비중 |
| 웹뷰 코덱 차이 | Tauri | 프록시 재생 강제, 원본 재생 포기 |
| 3언어 툴체인·sidecar 패키징 | Tauri | onedir를 resources로 넣고 Rust에서 실행, CI에 Rust 추가 |
| 서명 없는 첫 실행 지연(2~20 s) | 공통 | 코드 서명·공증, 전사 엔진 지연 import |

## 6. 재현 절차

저장소 검사(CI와 같음):

```bash
python -m pytest engine/tests/test_studio_bridge.py -q
npm test   # spikes/gui-01/tests/*.test.mjs 포함, VEA_PYTHON으로 인터프리터 지정 가능
```

PySide6 PoC(저장소 밖 가상환경에 `PySide6`와 `-e ./engine` 설치):

```bash
QT_QPA_PLATFORM=offscreen python spikes/gui-01/pyside6/vea_studio_poc.py --smoke
```

`--smoke`는 다음 검사가 모두 통과해야 종료 코드 0이고, 하나라도 실패하면 실패한 검사 이름을 출력하고 1로 끝납니다: 파형, 두 번째 오디오 스트림 파형 추출, 플레이어 오디오 트랙 목록(`voice`, `game`), 플레이어 트랙 전환(활성 트랙 1), 파형 계산 중 두 번째 파일 열기 경합, 취소(-32800), 프로토콜 오류 0건, 브리지 종료 코드 0, 시간 초과 없음.

경합 검사는 20초 클립의 파형을 요청한 직후 7초 클립을 엽니다. 두 GUI 모두 새 미디어를 열 때 진행 중인 요청을 취소하고, 요청 id가 현재 작업과 같은 응답만 파형·상태·취소 대상을 바꿉니다. 이전 요청이 끝났을 때 취소 대상이 여전히 두 번째 요청이고, 최종 파형 길이가 7초이면 통과입니다. 이 보호 조건을 일부러 없앤 사본으로 돌리면 PySide6 `--smoke`는 `superseded_request_race` 실패와 종료 코드 1, Node 테스트는 해당 테스트 실패로 끝나는 것을 확인했습니다(실측).

마지막 실측 결과(offscreen): `bridge_ready_ms` 47.0, `hello_rtt_ms` 3.18, 20초 클립 파형 2,000 구간 요청에 142.9 ms(1,980 구간 반환), 두 번째 오디오 스트림 파형 성공, 경합 검사 통과(이전 요청 -32800, 최종 파형 7.0초), 취소 코드 -32800, `media_status` `LoadedMedia`, 오디오 트랙 `["voice", "game"]`, 활성 트랙 1로 전환, 영어 전환 후 창 제목 `VEA Studio spike`, 렌더 1280×800, 브리지 종료 코드 0, 프로토콜 오류 0건.

Tauri PoC(저장소 밖 복사본에서 실행 권장):

```bash
cd spikes/gui-01/tauri
npm install
npm run build          # tsc --noEmit + vite build: 실측 통과
npm run tauri dev      # Rust 툴체인과 src-tauri/binaries/vea-bridge-<target-triple> 필요: 검증 대기
```

## 7. 검증 대기와 후속 작업

GUI-01에서 통과로 보지 않는 항목입니다.

- [ ] Tauri Rust 셸 빌드·실행, `plugin-shell` 경유 진행률 지연, `.app`·NSIS 번들 크기(Rust 툴체인 필요)
- [ ] Windows x64에서 두 PoC 실행, WebView2·Qt Multimedia 재생, CUDA 포함 번들 크기·기동
- [ ] Qt Multimedia 프레임 정확 탐색(29.97/59.94 fps, VFR 원본 포함)과 하드웨어 디코딩
- [ ] 코드 서명·공증 후 첫 실행 시간, hardened runtime에서 ctranslate2 동작
- [ ] 한글 IME 입력(자막 편집), 고해상도 디스플레이 배율
- [ ] 판매 빌드의 LGPL 고지·교체 가능 구조와 FFmpeg 배포 구성

GUI-02 제안: 권장안 확정 후 브리지를 `contracts/`의 버전 계약으로 승격하고, 전사·러프컷 작업을 브리지 메서드로 노출하며, 위 검증 대기 항목을 Windows 실기 체크리스트에 추가합니다.
