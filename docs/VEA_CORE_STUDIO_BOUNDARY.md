# VEA Core·Studio 경계 설계 (AMO-36 / DIST-01)

기준일 2026-12-18, 기준 commit `7f5cd7f`(main). 공개 MIT 저장소의 **VEA Core**와 비공개 상용 제품 **VEA Studio**를 어디서 나누고, 저장소·패키지·의존성·자산·라이선스를 어떻게 다룰지 정한 설계서입니다. 결정과 대안 비교는 [ADR 0001](adr/0001-core-studio-boundary.md)에 따로 기록했습니다.

이 문서는 설계이며 코드·패키지·저장소 설정을 바꾸지 않습니다. 비공개 저장소 생성, 결제·서명 인프라 구성, 라이선스 법률 검토는 아직 하지 않았습니다.

상태 표기:

- **확인:** 이 저장소 파일이나 GitHub API로 직접 확인한 사실
- **추정:** 공개 자료·일반 지식 기반이며 판매 전에 원문 확인이 필요한 내용
- **결정 대기:** 저장소 소유자가 정해야 하는 항목. 정해지기 전에는 권장안일 뿐입니다.

## 목차

1. [요약](#1-요약)
2. [Core·Studio 경계](#2-corestudio-경계)
3. [저장소·패키지 구성안](#3-저장소패키지-구성안)
4. [의존성 관리 정책](#4-의존성-관리-정책)
5. [상용 자산 분류표](#5-상용-자산-분류표)
6. [라이선스 검토 목록](#6-라이선스-검토-목록)
7. [이행 순서](#7-이행-순서)
8. [결정 대기와 검증 대기](#8-결정-대기와-검증-대기)

## 1. 요약

| 항목 | 권장안 |
| --- | --- |
| 경계 원칙 | **"편집 결과를 만드는 능력"은 Core, "그 능력을 팔리는 제품으로 만드는 것"은 Studio.** Core만으로 CLI·계약·브리지로 같은 편집 결과를 재현할 수 있어야 하고, Studio는 사용 경험·관리·디자인·유통에서 가치를 만듭니다. |
| 의존 방향 | Studio → Core 한 방향. Core는 Studio를 import·호출·참조하지 않으며 Core CI는 Studio 없이 끝납니다. |
| 연결면 | Core의 공개 표면 세 가지만: `contracts/` 버전 Schema, `vea` CLI(종료 코드·JSON 출력), 별도 프로세스 브리지(`vea-studio-bridge-v1`, v0 메서드 호환, [프로토콜 문서](VEA_STUDIO_BRIDGE_PROTOCOL.md), 이후 버전 계약으로 승격). Studio가 Core 내부 모듈을 직접 import하는 것은 문서화한 예외만 허용합니다. |
| 저장소 | 공개 `Milonea/VEA`는 Core 전용으로 유지하고, Studio 전용 저장소는 **소유자 결정 대기**입니다. 권장안은 Studio 전용 비공개 저장소 1개입니다([3절](#3-저장소패키지-구성안)). |
| 패키징 | Studio는 Core를 태그 릴리스 wheel의 **정확한 버전 + SHA-256 해시**로 고정해 함께 번들합니다. 소스 복사(vendoring)·포크는 하지 않습니다. |
| 라이선스 | Core의 MIT는 소급 변경하지 않습니다. Studio는 독점 라이선스(EULA)이며 Core MIT 고지와 제3자 고지를 판매본에 포함합니다. PySide6(LGPLv3)·FFmpeg(LGPL/GPL 구성) 조건이 판매 빌드의 주요 확인 항목입니다. |

## 2. Core·Studio 경계

### 2.1 판정 기준

새 기능이 어느 쪽인지 다음 순서로 판정합니다. 앞에서 결론이 나면 멈춥니다.

1. **공개 금지 자산을 담는가?** 서명 키, 결제 자격증명, 사용자 데이터, 비공개 사업 자료([5절](#5-상용-자산-분류표) P0·P1)를 담거나 필요로 하면 Core에 둘 수 없습니다.
2. **편집 결과의 정확성·안전에 필요한가?** 미디어 분석, 시간 계산, 계획 생성, 원본 비파괴, Preflight·승인 결속, 체크포인트, 검증은 Core입니다. 유료 사용자만 안전한 편집을 받는 구조는 만들지 않습니다.
3. **여러 호스트가 공유하는 형식·인터페이스인가?** Schema, CLI, 브리지 프로토콜, Extension·Recipe 형식은 Core입니다. 형식이 공개돼야 서드파티 도구와 Premiere 연동이 같은 계약을 씁니다.
4. **사용 경험·관리·디자인·유통인가?** GUI, 프로젝트 관리 화면, 시각적 편집기, 브랜딩, 유료 콘텐츠, 판매·인증 발급·업데이트 배포는 Studio입니다.
5. 판단이 어려우면 **Core에 일반 인터페이스(hook·Schema)를 두고 Studio에 구현**합니다. 예: Core는 Recipe 실행기와 Schema, Studio는 시각적 Recipe 편집기.

### 2.2 경계표

| 영역 | VEA Core (MIT, 공개 `Milonea/VEA`) | VEA Studio (독점, 비공개) |
| --- | --- | --- |
| 미디어 엔진 | `engine/src/vea/`: FFprobe/FFmpeg 분석, 오디오 선택, CFR/VFR, 무음 분할, 러프컷, FCP7 XML, Premiere 인계 생성·검증 | 엔진 기능을 화면에서 호출·표시. 엔진 알고리즘을 Studio에서 따로 구현하지 않음 |
| 전사·처리 | 기본 전사(faster-whisper CPU/CUDA 백엔드), 자막, Glossary, 체크포인트, 설정 프로필 | 전사 결과 검수 UI, 모델 다운로드·관리 화면 |
| 데이터 계약 | `contracts/` Schema와 예제, `packages/python`·`packages/javascript` 검사기 | 계약을 소비만 함. Studio 전용 상태(창 배치 등)는 Studio 내부 형식 |
| 브리지 | `vea.studio_bridge`·`vea.studio_bridge_methods`(stdio JSON-RPC, `vea-studio-bridge-v1`)와 테스트, 이후 버전 계약 | 브리지 클라이언트, 작업 큐·재시도·오류 표시 |
| CLI | `vea` 명령 전체(이름·종료 코드 유지) | CLI를 직접 바꾸지 않음 |
| 편집기 연동 | Premiere 공통 안전 모듈, Smart Silence UXP 패널, 편집 계획기 | Studio에서 인계 결과를 여는 흐름과 안내 화면 |
| 프로젝트 관리 | Workspace·프로젝트 Manifest·경로 재연결·클라이언트 프로필(CLI·Schema) | 다중 프로젝트 대시보드, 검색·태그·보관, 팀 공유 같은 **고급 프로젝트 관리** |
| Recipe·Extension | Recipe·Extension Schema, 계획기, 이후 선언형 loader | **시각적 Recipe 편집기**, 유료 프리셋·확장팩 콘텐츠와 사용 권한 확인 |
| 디자인 | CLI 출력, 개발자 문서의 기본 도식 | **상품 디자인·브랜딩**: 아이콘, 로고, 테마, 화면 디자인 원본, 마케팅 이미지 |
| 라이선스 인증 | 오프라인 서명 **검증**(`vea.licensing`, `vea.ed25519`), 공개 소스 빌드 기본값(`distribution_build.py`: 공개 키 없음, 인증 불필요), 로컬 시뮬레이터 | **발급**: 판매처 서명, 결제 연동, 시험판·구매 처리, 기기 변경 재발급, release 빌드의 공개 키 주입 |
| 배포 | 개발자 설치(`pip install -e ./engine`), 공개 문서·테스트 | 판매 설치 파일, 코드 서명·공증, **자동 업데이트**, 상용 배포 채널 |
| 문서·테스트 | 개발자 문서, 계약·엔진·JS 테스트, CI | 사용자 도움말(상용), Studio UI 테스트, 판매 빌드 검증 |

### 2.3 현재 저장소 파일의 분류 (확인)

기준 commit에 이미 있는 파일 중 상용과 맞닿은 것들입니다. 모두 **이미 MIT로 공개된 이력**이므로 지우거나 라이선스를 바꾸지 않습니다([3.4](#34-mit-이력-보존-규칙)).

| 경로 | 분류 | 처리 |
| --- | --- | --- |
| `engine/src/vea/licensing.py`, `engine/src/vea/ed25519.py`, `contracts/schemas/vea-license-v1.schema.json` | Core | 검증 쪽 코드는 공개해도 안전합니다(공개 키만 사용). 유지합니다. 공개 소스는 누구나 인증 검사를 고칠 수 있다는 한계는 모듈 설명에 이미 적혀 있으며, 이것을 숨기려고 Core를 비공개로 돌리지 않습니다. |
| `engine/src/vea/distribution_build.py` | Core(공개 기본값) | 공개 빌드 값(`BUILD_CHANNEL = "source"`, 공개 키 없음)만 둡니다. release 값은 Studio 빌드 파이프라인이 빌드할 때 이 모듈을 바꿔 넣고, 그 값은 공개 저장소에 커밋하지 않습니다. |
| `tools/license_store_simulator.py` | Core(개발 도구) | sandbox 키를 저장소 밖에 만드는 시뮬레이터로 유지합니다. 실제 판매처 서명 서비스는 Studio 쪽입니다. |
| `engine/src/vea/studio_bridge.py`, `engine/tests/test_studio_bridge.py` | Core(공개 브리지) | 이름에 "studio"가 있지만 어떤 GUI든 쓸 수 있는 공개 인터페이스입니다. 이 작업에서는 수정하지 않으며, 이름·버전 계약 승격은 GUI-02에서 정합니다. |
| `spikes/gui-01/**` | Core(공개 실험 기록) | GUI-01 결정 근거로 남깁니다. **이 ADR 이후 프로덕션 GUI 코드(GUI-02 이후)는 공개 `spikes/`에 더하지 않고 Studio 저장소에서 작성**합니다. Studio는 MIT 조건(저작권·허가 고지 유지)으로 spike 코드를 가져갈 수 있습니다. |
| `docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md` | Core(공개 문서) | 기술 비교는 공개해도 됩니다. 가격·판매량·계약 같은 사업 자료는 이후 공개 문서에 쓰지 않습니다. |
| `design-system/**`, `docs/VEA_STUDIO_DESIGN_SYSTEM.md` | Core(공개, **P3 분류는 소유자 승인 대기**) | GUI-02(AMO-27)의 중립 다크 토큰·접근성 대비 계약·토큰→QSS/`QPalette` 생성기와 검사 코드만 둡니다. 엔진을 import하지 않고 엔진도 이것을 import하지 않습니다. 로고·아이콘 원본·브랜드 테마·Figma 원본·Studio 앱 화면 코드는 계속 P2로 Studio 쪽에 둡니다([디자인 시스템 9절](VEA_STUDIO_DESIGN_SYSTEM.md#9-배치와-corestudio-경계)). |

### 2.4 경계를 지키는 규칙

- **단방향 의존:** Core 코드·테스트·CI는 Studio 패키지, Studio 저장소 URL, Studio 비밀값에 의존하지 않습니다.
- **기능 동등성:** Studio에서만 가능한 편집 결과가 생기면 그 계산은 Core로 옮기고 Studio는 화면만 갖습니다. 예외는 유료 콘텐츠(프리셋·확장팩 데이터)뿐이며, 그 데이터를 해석하는 형식과 실행기는 Core에 있습니다.
- **안전 기능은 무료:** 원본 비파괴, 승인 결속, Preflight, Readback, 체크포인트는 Core에서 항상 동작합니다. 라이선스 상태가 안전 검사를 건너뛰게 만들지 않습니다.
- **인증은 Studio 판매본에서만 강제:** 공개 소스 빌드는 인증을 요구하지 않습니다(`REQUIRE_LICENSE = False`). 강제 여부는 release 빌드 값으로만 바뀝니다.
- **확장 지점은 Core에 공개 API로:** Studio가 필요한 hook은 Core에 테스트와 함께 추가합니다. Studio에서 Core를 monkeypatch하거나 비공개 함수를 import하지 않습니다.

## 3. 저장소·패키지 구성안

### 3.1 Studio 저장소 상태

Studio 전용 저장소는 **소유자 결정 대기**입니다. 아직 만들지 않았으며, 저장소를 무분별하게 늘리지 않는다는 소유자 정책 안에서 아래 대안 중 하나로 정합니다. 내부 저장소 목록과 상태는 공개 문서에 적지 않습니다.

### 3.2 대안 비교

| 안 | 내용 | 저장소 변화 | 판단 |
| --- | --- | --- | --- |
| **A. Studio 전용 비공개 저장소 1개 신설** | Studio 앱, 디자인 원본, 유료 콘텐츠, 판매·발급·업데이트 서비스 코드를 한 저장소에 모음 | 비공개 1개 추가 | **권장.** 협업자 권한·릴리스·이슈를 VEA 제품 단위로 묶습니다. 서명·결제 키는 이 저장소에도 두지 않고 [3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준)의 로컬 절차로 격리합니다. |
| B. 기존 비공개 저장소 하나에 `studio/` 디렉터리로 넣기 | 저장소 수 유지 | 추가 없음 | 다른 제품과 협업자 권한·Actions 설정·릴리스 태그를 공유하게 되고 목적이 섞입니다. 소유자가 저장소를 늘리지 않기로 정할 때만 쓰는 차선책입니다. |
| C. 공개 VEA 안에 비공개 submodule | 같은 작업 트리에서 개발 | 비공개 1개 추가 | 거부. 공개 저장소에 비공개 저장소 참조가 남고, 공개 CI·외부 기여자 checkout이 깨지며, 실수로 공개 경로에 상용 파일을 커밋할 위험이 큽니다. |
| D. Core를 비공개로 전환 | 하나의 비공개 monorepo | 추가 없음 | 거부. 이미 MIT로 배포된 이력은 되돌릴 수 없고, 공개 계약·Premiere 연동·기여 경로의 가치를 잃습니다. |
| E. Studio·콘텐츠·라이선스 서버·업데이트 서버를 각각 저장소로 | 역할별 분리 | 비공개 여러 개 추가 | 거부(현재 단계). 저장소를 무분별하게 늘립니다. 아래 분리 조건이 생길 때만 하나씩 나눕니다. |

**결정 대기:** 안 A와 안 B 중 소유자가 정합니다. 어느 쪽이든 서명·결제 키 보호는 GitHub 기능에 기대지 않고 [3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준)의 절차를 따르므로, 안 B를 골라도 같은 저장소의 다른 제품 workflow가 키에 닿지 않습니다.

Studio 저장소를 더 나누는 조건(그 전에는 한 저장소의 디렉터리로 유지):

- 외부 디자이너·콘텐츠 제작자에게 앱 코드 없이 콘텐츠만 열어야 할 때 → 콘텐츠 저장소 분리
- 라이선스 발급·결제 서비스를 앱과 다른 주기로 배포하고 접근자를 더 좁혀야 할 때 → 서비스 저장소 분리

### 3.3 권장 구성 (안 A 기준)

```text
Milonea/VEA            (공개, MIT)  ← 현재 저장소, Core 전용
  engine/              Python 엔진·vea CLI·브리지         배포: video-editing-automation-engine (import vea)
  contracts/           버전 Schema·예제
  packages/            Python·JavaScript 계약 검사기
  integrations/        Premiere 공통 안전 모듈·UXP 패널
  spikes/gui-01/       GUI-01 실험 기록(동결)
  docs/, tools/        개발자 문서·검증 도구

VEA Studio 비공개 저장소 (독점)
  LICENSE              독점 고지(All rights reserved), 배포 시 EULA
  THIRD_PARTY_NOTICES  Core MIT 고지 + 6절 의존성 고지
  pyproject.toml       배포 이름 vea-studio, import vea_studio
  requirements/        Core wheel 정확한 버전 + 해시 잠금
  src/vea_studio/      PySide6 앱, 고급 프로젝트 관리, 시각적 Recipe 편집기
  content/             유료 프리셋·확장팩 소스(선언형 데이터)
  design/              브랜딩 원본(대용량은 Git 밖 보관 후 참조)
  release/             PyInstaller spec, distribution_build 생성기, 로컬 서명·공증 스크립트(키는 담지 않고 키체인 항목 이름만 참조)
  services/            라이선스 발급·결제 webhook·업데이트 피드(배포 대상별 하위 디렉터리)
  docs/                사용자 도움말, 운영 런북(비공개)
```

패키지 이름:

| 대상 | 배포 이름 | import 이름 | 실행 이름 | 비고 |
| --- | --- | --- | --- | --- |
| Core 엔진 | `video-editing-automation-engine`(유지) | `vea`(유지) | `vea`(유지) | AGENTS.md의 CLI 이름 유지 규칙 |
| Core 계약 검사기 | 현재처럼 저장소 내부 패키지 | `vea_contracts` | — | 배포 필요 시 별도 결정 |
| Studio | `vea-studio` | `vea_studio` | `VEA Studio`(앱 번들) | 공개 색인(PyPI)에 올리지 않음 |

Studio의 import 이름을 `vea` 아래(`vea.studio` 등)에 두지 않습니다. 같은 namespace를 쓰면 Core wheel과 파일이 겹치거나 Core 내부를 Studio 코드로 착각하기 쉽습니다.

### 3.4 MIT 이력 보존 규칙

- root `LICENSE`(MIT, Copyright (c) 2026 Milonea)와 `engine/pyproject.toml`의 `license = "MIT"`를 바꾸지 않습니다. 이미 MIT로 공개된 commit은 그 시점 조건으로 계속 쓸 수 있습니다.
- 공개 저장소의 파일을 "상용으로 옮긴다"며 삭제하거나 history를 다시 쓰지 않습니다(AGENTS.md의 force-push 금지와 같은 원칙). 앞으로 상용 개발을 Studio 저장소에서 할 뿐입니다.
- Studio가 Core 코드를 포함·수정해 배포하면 MIT 저작권·허가 고지를 함께 넣습니다.
- 외부 기여를 받는 경우 기여는 MIT로 들어오며(inbound = outbound), Studio는 MIT 조건으로 사용합니다. Core를 다른 라이선스로 바꾸려면 모든 저작권자의 동의가 필요하므로 그런 변경은 계획하지 않습니다.
- 공개 저장소에 Studio 독점 코드를 실수로 커밋했다면 history를 지우지 말고 즉시 다음 PR에서 제거하고, 노출된 비밀값은 폐기·교체합니다(커밋 삭제로 노출이 취소되지 않음). 이미 공개된 코드가 MIT 고지 아래 있었는지는 법률 검토 대상입니다(결정 대기).

### 3.5 서명·결제 키 격리와 승인 절차 (GitHub Free 기준)

현재 정한 GitHub Free 범위에서는 비공개 저장소에 GitHub Environment의 필수 승인자 보호 규칙과 보호 브랜치를 쓸 수 없습니다. 그래서 키 보호를 GitHub 기능에 맡기지 않고, **키는 GitHub 밖에 두고 승인된 담당자가 직접 서명**하는 절차로 정합니다. 이 절차는 저장소 위치(안 A·B)와 무관하게 같습니다.

키 위치:

| 키·자격증명 | 위치 | 쓰는 사람·프로세스 |
| --- | --- | --- |
| 코드 서명 인증서·개인 키(Apple Developer ID, Windows Authenticode), 공증 자격증명 | 서명 담당자 서명 기기의 OS 키 저장소(macOS 키체인, Windows 인증서 저장소)에 **내보내기 불가**로 가져오거나 하드웨어 토큰 | 서명 담당자 본인이 로컬에서만 |
| 자동 업데이트 서명 키 | 위와 같음 | 서명 담당자 |
| 판매처 라이선스 서명 개인 키(Ed25519) | 라이선스 발급 서비스를 운영하는 호스팅 서비스의 비밀값 저장소. 백업은 오프라인 암호화 보관 | 발급 서비스 프로세스만. 사람은 교체·폐기 때만 |
| 결제 API 키·webhook 서명 secret, 메일 발송 자격증명 | 같은 호스팅 서비스의 비밀값 저장소 | 발급·결제 서비스 프로세스만 |

GitHub Actions Secret, 저장소 파일, CI 로그, 이슈·PR에는 위 값 어느 것도 두지 않습니다. 저장소에는 키체인 항목 이름·키 ID·공개 키만 적습니다.

승인·서명 절차:

1. CI(또는 담당자 기기)가 태그 commit에서 **서명하지 않은** 판매 빌드와 산출물 SHA-256 목록을 만듭니다.
2. 서명 담당자가 서명 기기에서 같은 태그를 checkout해 릴리스 점검표(검증 결과, 잠긴 Core wheel 해시, 라이선스 고지, 변경 내역)를 확인합니다. **이 확인과 서명 행위가 승인 단계**이며, GitHub의 승인 버튼을 대신합니다.
3. 담당자가 받은 산출물의 SHA-256이 목록과 같은지 확인한 뒤 로컬에서 코드 서명·공증·업데이트 피드 서명을 합니다. 해시가 다르면 멈춥니다.
4. 서명 결과(태그, 산출물 해시, 서명 인증서 지문, 날짜, 담당자)를 비공개 릴리스 기록에 남기고 서명된 산출물만 배포합니다.
5. 담당자가 한 명뿐인 동안에는 스스로 점검표를 확인하는 자기 승인이며, 이 한계를 비공개 런북에 적습니다. 담당자가 늘면 빌드한 사람과 서명한 사람을 나눕니다.

검증 항목(판매 빌드 선행 조건, [7절](#7-이행-순서) 8단계):

- [ ] 서명 키가 OS 키 저장소에서 내보내기 불가로 설정되어 있고, 서명 기기 밖에 평문 사본이 없다
- [ ] GitHub Actions Secret·저장소·CI 로그에 P0 값이 없다(secret-scan과 수동 확인)
- [ ] 시험 서명(sandbox 키·자체 서명 인증서)으로 1~4단계를 끝까지 수행했고, 일부러 바꾼 산출물은 3단계에서 멈췄다
- [ ] 라이선스 발급 서비스가 호스팅 비밀값 저장소의 키로만 서명하고, 키 교체 후 이전 키 ID를 폐기하는 절차를 시험했다
- [ ] 서명 기기 분실·키 노출 시 인증서 폐기·키 교체 런북이 있다

## 4. 의존성 관리 정책

### 4.1 Core의 호환 표면

Studio가 의존해도 되는 표면과 각자의 버전 규칙입니다. 이 밖의 Core 내부는 예고 없이 바뀔 수 있습니다.

| 표면 | 버전 식별 | 깨는 변경 규칙 |
| --- | --- | --- |
| 데이터 계약(`contracts/schemas/*-vN`) | Schema 이름의 `vN` | 기존 `vN`은 필드 의미를 바꾸지 않고 선택 필드만 추가. 깨는 변경은 `vN+1`을 새로 만들고 이전 버전 읽기를 한 Core minor 이상 유지. AGENTS.md의 "계약 Schema 버전 유지" 규칙 |
| 브리지 프로토콜 | `bridge.hello`의 `protocol`(현재 `vea-studio-bridge-v1`, `compatible_protocols`에 v0)과 `methods` 목록 | v1은 1차 통합 알파로 필드·메서드 추가만 허용하고 의미 변경은 v2로 올림([프로토콜 문서](VEA_STUDIO_BRIDGE_PROTOCOL.md) 1절). GUI-02에서 `contracts/`의 버전 계약으로 승격한 뒤에는 Schema와 같은 규칙 |
| `vea` CLI | Core 패키지 버전 | 명령 이름·종료 코드(0 성공, 2 `needs_review` 등)·JSON 출력 필드는 major에서만 제거 |
| Python 공개 API | Core 패키지 버전 | 지금은 공개 Python API를 선언하지 않았습니다. Studio에 필요한 함수는 Core에 "공개"로 표시하고 테스트를 붙인 뒤에만 import합니다 |

### 4.2 Core 버전 규칙

- **Semantic Versioning.** `engine/pyproject.toml`의 `version`과 `vea.__version__`(현재 둘 다 `0.1.0`, 확인)을 같은 값으로 올립니다. 두 곳 동기화를 검사하는 테스트 추가는 후속 작업입니다.
- **0.x 동안:** minor(`0.2 → 0.3`)는 깨는 변경을 포함할 수 있고 patch는 수정만 합니다. Studio는 minor 하나에 고정합니다.
- **1.0 조건:** 브리지 버전 계약 승격, 공개 Python API 목록 확정, Studio 첫 판매본이 그 표면만 쓰는 것을 확인했을 때.
- **릴리스 태그:** 공개 저장소에 `vX.Y.Z` 태그(현재 태그 없음, 확인)를 붙이고 CI가 wheel과 SHA-256을 GitHub Release 자산으로 올립니다. 태그는 다시 쓰지 않습니다. 릴리스 workflow 추가는 후속 PR입니다.
- **지원 기간:** 최신 Core minor와 바로 이전 minor에 보안·데이터 손상 수정을 patch로 냅니다. 판매 중인 Studio가 고정한 minor는 그 Studio 버전의 지원 기간 동안 patch를 받습니다.
- **폐기 예고:** 공개 표면을 없애기 전에 한 minor 동안 경고(CLI stderr, 브리지 `deprecated` 표시)를 냅니다.

### 4.3 Studio가 Core를 참조하는 방식

| 단계 | 방식 | 이유 |
| --- | --- | --- |
| 개발 | Studio 가상환경에 옆에 checkout한 Core를 `pip install -e`로 설치 | Core 수정과 Studio 화면을 함께 확인. 이 상태로 판매 빌드를 만들지 않습니다 |
| CI·판매 빌드 | Core 릴리스 wheel을 **정확한 버전 + `--hash=sha256:`**로 잠근 파일(`pip install --require-hashes`)로 설치 | 같은 입력에서 같은 번들. 태그·자산이 바뀌면 해시가 맞지 않아 빌드가 멈춥니다(fail-closed) |
| 공개 색인 | Core의 PyPI 배포는 보류(결정 대기). 배포 이름 선점 여부 확인 후 결정 | GitHub Release만으로 Studio 요구는 충족 |

하지 않는 것:

- Core 소스를 Studio 저장소에 복사(vendoring)하거나 장기 포크를 두지 않습니다. Core 수정은 공개 저장소 PR → patch 릴리스 → Studio 잠금 갱신 순서입니다. 긴급 보안 수정도 같은 순서를 빠르게 밟습니다.
- git branch·`main` 같은 움직이는 참조로 Core를 설치하지 않습니다.
- Studio에서만 필요한 기능을 위해 Core에 Studio 이름이 박힌 분기(`if studio:`)를 넣지 않습니다. 일반 옵션으로 추가합니다.

### 4.4 실행 중 호환 확인

- Studio는 브리지를 띄운 뒤 `bridge.ready`/`bridge.hello`의 `protocol`이 기대값과 **정확히 같고**, `engine_version`이 Studio가 선언한 범위(예: `>=0.2.0,<0.3.0`) 안이며, 필요한 `methods`가 모두 있는지 확인합니다. 하나라도 어긋나면 작업을 시작하지 않고 "엔진 버전 불일치"를 표시합니다.
- 번들 안 Core와 사용자가 따로 설치한 `vea`가 섞이지 않도록, Studio는 PATH의 `vea`가 아니라 번들 안 인터프리터로 `python -m vea.studio_bridge`를 실행합니다.

### 4.5 판매 빌드 구성

1. Core wheel(해시 확인) + Studio + PySide6 + 선택 전사 엔진을 PyInstaller **onedir**로 묶습니다([GUI-01 4.1](VEA_STUDIO_GUI_01_TECH_SPIKE.md#41-python-의존성ffmpegwhisper-런타임-패키징과-배포): onefile은 매 실행 1.5 s, LGPL 교체 가능성도 onedir가 유리).
2. 빌드 단계에서 `vea/distribution_build.py`를 release 값(`BUILD_CHANNEL = "release"`, `REQUIRE_LICENSE = True`, 판매처 **공개** 키)으로 바꿉니다. 바꾼 파일은 빌드 산출물에만 있고 어느 저장소에도 커밋하지 않습니다(공개 키라도 release 구성은 Studio 쪽 관리).
3. 번들에 들어간 Core 버전·wheel 해시·제3자 구성 요소 버전을 SBOM과 `THIRD_PARTY_NOTICES`에 기록합니다.
4. 코드 서명·공증은 CI가 아니라 [3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준)의 로컬 서명 절차로 하며, 서명 자격증명은 [5절](#5-상용-자산-분류표) P0으로 다룹니다. CI는 서명하지 않은 산출물과 SHA-256 목록만 만듭니다.
5. CPU 판매본과 Windows CUDA 판매본 분리 여부는 GUI-02 결정 대기입니다(CUDA 런타임 크기·재배포 조건, [6절](#6-라이선스-검토-목록)).

### 4.6 시험

- Core CI(현재 `validate`, `secret-scan`)는 그대로 Studio 없이 돕니다. 브리지 프로토콜 테스트(`engine/tests/test_studio_bridge.py`, `engine/tests/test_studio_bridge_v1.py`)가 Core 쪽 계약 시험입니다.
- Studio CI는 잠긴 Core wheel에 대해 (a) `bridge.hello` 호환 확인, (b) Studio가 쓰는 브리지 메서드·CLI 명령의 계약 시험, (c) Core `contracts/examples`로 Studio의 Schema 소비 시험을 돌립니다.
- Core 새 버전으로 잠금을 올리는 PR은 위 시험이 모두 통과해야 병합합니다.

## 5. 상용 자산 분류표

| 등급 | 의미 | 공개 `Milonea/VEA` | Studio 비공개 저장소 | 보관 위치 |
| --- | --- | --- | --- | --- |
| **P0** | 노출 시 즉시 폐기·교체가 필요한 비밀 | **절대 금지** | **커밋 금지** | 서명 담당자 기기의 OS 키 저장소(내보내기 불가 설정) 또는 하드웨어 토큰, 운영 서비스는 호스팅 서비스의 비밀값 저장소. GitHub Secret·저장소에는 두지 않음([3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준)) |
| **P1** | 개인정보·고객 자료 | **절대 금지** | **커밋 금지** | 사용자 기기·운영 DB. 시험에는 합성 데이터만 |
| **P2** | 상용 독점 자산 | **절대 금지** | 허용 | Studio 저장소 또는 비공개 자산 보관소 |
| **P3** | 공개 가능 | 허용 | 허용 | 공개 저장소 |

| 자산 | 등급 | 비고 |
| --- | --- | --- |
| 판매처 라이선스 서명 개인 키(Ed25519), sandbox가 아닌 키 seed | P0 | 공개 키만 release 빌드에 주입. 이미 [보안·개인정보](SECURITY_PRIVACY.md) 규칙 |
| 코드 서명 인증서·개인 키(Apple Developer ID, Windows Authenticode), 공증용 API 키·앱 전용 암호 | P0 | `.p12`/`.pfx`/`.p8` 파일 포함 |
| 자동 업데이트 서명 키, 업데이트 피드 배포 자격증명 | P0 | 업데이트 변조 방지의 기준 |
| 결제 서비스 API 키·webhook 서명 secret·판매처 계정 자격증명 | P0 | |
| 메일 발송·클라우드·DB 접속 자격증명, GitHub 토큰 | P0 | |
| 실제 사용자 프로젝트(Workspace, Manifest, 의뢰서, 전사문, Premiere 프로젝트) | P1 | 진단 내보내기 규칙과 같은 기준 |
| 개인 미디어·음성·얼굴이 담긴 원본, 사용자 제작 이미지·음원·MOGRT | P1 | 공개 저장소 위생 검사가 미디어 확장자를 차단(확인) |
| 고객·구매자 명단, 라이선스 발급 기록, 기기 코드, 이메일 주소, 결제 내역 | P1 | |
| 사용자별 절대 경로·계정 이름이 든 로그·스크린샷 | P1 | 위생 검사가 사용자 경로 패턴을 차단(확인) |
| Studio GUI 소스, 고급 프로젝트 관리, 시각적 Recipe 편집기 코드 | P2 | |
| 상품 디자인·브랜딩 원본(로고·아이콘·테마·화면 디자인·마케팅 이미지), 상품명 사용 지침 | P2 | |
| 유료 프리셋·확장팩 콘텐츠(Recipe·Extension 데이터와 동봉 자산) | P2 | 형식(Schema)과 실행기는 P3 |
| 판매·발급·결제 연동·업데이트 서비스 코드, release 빌드 구성 | P2 | |
| 비공개 사업 자료: 가격·할인 정책, 매출·판매량, 고객 계약, 협력사 조건, 사업 계획, 비공개 경쟁 분석 | P2 | 공개 문서에 수치·조건을 쓰지 않음 |
| 사용자 도움말(상용), 운영 런북, 고객 지원 기록 | P2(지원 기록은 P1) | |
| Core 엔진·CLI·계약·브리지·검증 코드, 개발자 문서, 합성 테스트 Fixture | P3 | |
| 라이선스 **검증** 코드, 공개 키가 비어 있는 `distribution_build.py`, 로컬 시뮬레이터 | P3 | sandbox 키는 저장소 밖 |
| GUI-01 기술 검증 문서·spike 코드 | P3 | 이미 MIT 공개 |
| 중립 디자인 토큰·대비 계약·QSS/`QPalette` 생성기(`design-system/`) | P3(소유자 승인 대기) | 브랜드 테마·아이콘·화면 디자인 원본은 P2 |

공개 저장소의 현재 자동 방어(확인): `tools/check_public_hygiene.py`(미디어·편집기 프로젝트 확장자, 50 MiB 초과, 대표적 개인 키·토큰 패턴, 사용자 절대 경로), `secret-scan` workflow(Gitleaks). 후속 작업으로 `.p12`·`.pfx`·`.p8` 확장자 차단과 Studio 패키지 이름(`vea_studio`) 유입 차단을 위생 검사에 더하는 것을 제안합니다. 자동 검사는 사업 자료·디자인 원본처럼 형식이 일정하지 않은 P2를 잡지 못하므로 PR 검토에서 이 표로 확인합니다.

## 6. 라이선스 검토 목록

아래 라이선스 값은 **추정**입니다(공개 자료 기반, 이 작업에서 원문·법률 검토를 하지 않음). 판매 빌드 전에 각 패키지의 배포 파일에 들어 있는 라이선스 원문으로 확인하고 결과를 [라이선스 기록](LICENSE_PROVENANCE.md)에 남깁니다.

> 2026-12-18 [의존성·제3자 라이선스 감사](VEA_THIRD_PARTY_LICENSE_AUDIT.md)(AMO-38 / DIST-03)에서 배포 wheel·공식 원문으로 이 표의 상당 부분을 확인했습니다. 특히 PyPI의 PyAV wheel에 동봉된 FFmpeg가 libx264·libx265(GPL)와 결합되어 있어 판매 빌드 차단 조건에 해당합니다. 최신 값과 확인/추정 구분은 감사 보고서와 [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) 초안을 기준으로 합니다.

| 구성 요소 | 라이선스(추정) | 쓰는 곳 | 판매 빌드 조건·위험 | 확인 항목 |
| --- | --- | --- | --- | --- |
| VEA Core | MIT(확인: root `LICENSE`, `engine/pyproject.toml`) | Core 전체, Studio 번들 | 저작권·허가 고지 포함 | `THIRD_PARTY_NOTICES`에 포함 |
| PySide6 / Shiboken6 / Qt 6 | LGPLv3 또는 Qt 상용 라이선스(이중) | Studio GUI | LGPL로 쓰면: 동적 링크 유지, 사용자가 Qt 라이브러리를 바꿔 끼울 수 있는 배포 형태(onedir), 라이선스 원문·소스 입수 방법 고지, EULA가 LGPL 부분의 수정·교체를 위한 역공학을 금지하지 않을 것. Mac App Store처럼 교체를 막는 유통 경로는 피함 | Qt 모듈별 라이선스(일부 모듈은 GPL 전용·상용 전용), EULA 문구, 나중에 상용 Qt로 바꿀 때 LGPL로 먼저 개발한 코드의 전환 제한 여부를 Qt 조건에서 확인 |
| Qt Multimedia의 FFmpeg 라이브러리 | LGPL 2.1+(GUI-01 문서 기준) | Studio 재생 | Qt와 같은 교체 가능성·고지 | 번들된 FFmpeg 빌드 구성 확인 |
| FFmpeg / FFprobe 실행 파일 | 빌드 구성에 따라 LGPL 2.1+ 또는 GPL(`--enable-gpl`, 예: libx264·libx265), `--enable-nonfree`는 재배포 불가 | Core가 PATH에서 호출, Studio가 함께 배포할지 결정 대기 | 별도 프로세스 호출이므로 Studio 코드에 라이선스가 번지지 않는다고 보는 것이 일반적이나(추정) GPL 빌드 재배포 시 해당 소스 제공 의무가 생김. **권장: LGPL 전용 빌드를 동봉하거나 사용자 설치를 안내** | 동봉할 빌드의 `-version` 구성 플래그 기록, 소스 제공 방법, H.264/AAC 등 코덱 **특허** 조건(저작권과 별개) |
| faster-whisper | MIT | Core 전사(선택 의존성) | 고지 | 버전 고정 `1.2.1`(확인) |
| CTranslate2 | MIT | faster-whisper 백엔드 | 고지 | |
| Whisper 모델 가중치(변환본 포함) | 모델별로 다름. 원본 Whisper 가중치는 MIT로 알려짐 | 전사 | 번들 동봉인지 첫 실행 다운로드인지에 따라 고지 위치가 다름 | 실제로 받는 모델 저장소별 라이선스 카드 확인 |
| PyAV(`av`) | BSD-3-Clause, 배포 wheel 안에 FFmpeg 라이브러리 포함 | Core 오디오 디코딩 | wheel에 든 FFmpeg의 구성(LGPL/GPL) 확인 필요 | 플랫폼별 wheel의 FFmpeg 라이선스 |
| onnxruntime | MIT | faster-whisper VAD | 고지 | |
| tokenizers, huggingface_hub | Apache-2.0 | faster-whisper 의존성 | NOTICE 파일 유지 | |
| NVIDIA CUDA runtime·cuBLAS(`nvidia-*-cu12`) | NVIDIA 소프트웨어 라이선스(재배포 허용 파일·조건 지정) | Windows CUDA 판매본 | 재배포 허용 목록 안의 파일만 동봉, 조건 고지 | 판매본 분리 여부와 함께 결정 |
| PyInstaller | GPL-2.0-or-later + bootloader 예외 | Studio 판매 빌드 | 예외 조항으로 독점 앱 번들 허용(추정). PyInstaller 자체를 수정·재배포하지 않음 | 사용하는 버전의 예외 조항 원문 |
| CPython 런타임 | PSF License | 번들 인터프리터 | 고지 | 함께 들어가는 OpenSSL·zlib·SQLite 등 고지 |
| setuptools, pytest | MIT | 빌드·개발 전용 | 판매본에 넣지 않음 | |
| Tauri(대안 호스트) | MIT 또는 Apache-2.0 | GUI-01 대안 | PySide6 LGPL 조건을 받아들일 수 없을 때의 재검토 대상 | |
| 자동 업데이트·결제 SDK(미정) | 선택 시 확인 | Studio | 후보 선정 시 이 표에 추가 | 결정 대기 |

공통 결론:

- **Core 공개 배포**는 현재 의존성 구성(기본 의존성 없음, 선택 의존성은 사용자가 설치)으로 위 조건 대부분이 Core 저장소에 직접 걸리지 않습니다. 조건이 걸리는 시점은 Studio가 이것들을 **묶어 재배포**할 때입니다.
- **판매 빌드 차단 조건:** 위 표의 "확인 항목"이 비어 있거나, 동봉 FFmpeg가 GPL·nonfree 구성인데 대응을 정하지 않았거나, EULA가 LGPL 조건과 충돌하면 판매 빌드를 내지 않습니다.

## 7. 이행 순서

| 순서 | 작업 | 저장소 | 선행 조건 |
| --- | --- | --- | --- |
| 1 | 이 설계서와 ADR 검토·승인, Studio 저장소(안 A·B) 결정 | 공개 | — |
| 2 | Studio 저장소 준비, 서명 담당자 지정, 서명 기기·키 저장소 준비와 [3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준) 절차 문서화(비공개 런북) | 비공개 | 1 |
| 3 | Core 버전 동기화 테스트, `vX.Y.Z` 릴리스 workflow(wheel + SHA-256) | 공개 | 1 |
| 4 | 위생 검사에 서명 자격증명 확장자·Studio 패키지 이름 차단 추가 | 공개 | 1 |
| 5 | GUI-02: 브리지를 버전 계약으로 승격, 공개 Python API 목록 선언 | 공개 | 3 |
| 6 | Studio 골격(PySide6 앱, Core 잠금 설치, 호환 확인, 계약 시험) | 비공개 | 2, 3 |
| 7 | 라이선스 검토 목록 원문 확인, FFmpeg 동봉 방식·CUDA 판매본 결정, `THIRD_PARTY_NOTICES` 작성 | 비공개(결과 요약은 공개 라이선스 기록) | 6 |
| 8 | **서명·키 격리 절차 검증**: [3.5](#35-서명결제-키-격리와-승인-절차-github-free-기준)의 검증 항목을 시험 서명(sandbox 키·자체 서명 인증서)으로 모두 통과 | 비공개 | 2 |
| 9 | release 빌드(`distribution_build` 주입, 로컬 서명·공증), 결제·발급 서비스 연동. **8이 통과하지 않으면 판매 빌드를 내지 않음** | 비공개 | 7, 8 |

## 8. 결정 대기와 검증 대기

결정 대기(소유자):

- [ ] Studio 전용 저장소: 비공개 저장소 신설(안 A) 또는 기존 비공개 저장소 사용(안 B)
- [ ] 서명 담당자와 서명 기기, 라이선스 발급 서비스를 둘 호스팅 서비스
- [ ] Core의 PyPI 배포 여부와 배포 이름
- [ ] 판매 대상이 Studio 앱만인지, 인증이 필요한 CLI release 빌드(R7)도 별도 판매하는지. 이 설계는 CLI release 빌드 파이프라인도 Studio 저장소에 둔다고 가정합니다
- [ ] PySide6를 LGPL로 쓸지 Qt 상용 라이선스를 살지
- [ ] FFmpeg 동봉 여부와 빌드 구성, CPU·CUDA 판매본 분리
- [ ] 상품명·로고 사용 정책(MIT는 상표 사용 권리를 명시적으로 주지 않는다고 보는 것이 일반적이나 법률 검토 대기)
- [ ] 공개 저장소에 상용 코드가 잘못 들어갔을 때의 처리 기준([3.4](#34-mit-이력-보존-규칙)) 법률 검토

검증 대기(실행 전 통과로 보지 않음):

- [ ] 3.5 서명·키 격리 절차 검증 항목 전부(판매 빌드 선행 조건)
- [ ] 6절 라이선스 표의 모든 "추정" 값 원문 확인
- [ ] 잠금 wheel 해시 불일치 시 Studio 빌드가 멈추는지(4.3)
- [ ] 엔진 버전·프로토콜 불일치 시 Studio가 작업을 시작하지 않는지(4.4)
- [ ] 실제 판매 빌드 산출물(주입된 `distribution_build`)이 sandbox 키 목록을 무시하고 판매처 공개 키로만 인증하는지. Core 단위 테스트(`engine/tests/test_licensing.py`)는 release 값을 monkeypatch로 흉내 내어 확인할 뿐 빌드 산출물을 검사하지 않습니다
