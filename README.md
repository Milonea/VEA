# VEA — Video Editing Automation

[![validate](https://github.com/Milonea/VEA/actions/workflows/validate.yml/badge.svg)](https://github.com/Milonea/VEA/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](engine/pyproject.toml)
[![Node.js 20+](https://img.shields.io/badge/Node.js-20%2B-339933.svg)](package.json)

VEA는 영상 분석 엔진과 편집기 자동화를 공통 데이터 계약으로 연결하는 범용 프레임워크입니다. 저장소는 MIT License로 배포합니다. 원본 미디어, 개인 프로젝트, 직접 제작·수정하는 이미지·음원·MOGRT와 로컬 확장팩은 사용자 Workspace에 두며 공개 저장소에 포함하지 않습니다.

- **원본 비파괴:** 원본 미디어와 기존 시퀀스를 덮어쓰거나 삭제하지 않고, 복제본/REVIEW 사본과 체크포인트 기반으로 작업합니다.
- **Fail-closed 승인·Readback:** Dry-run과 동일 계획을 공유하는 공통 안전 모듈(`ApprovalRecord` 결속 검증·`premiere-insert-readback.js` 사후 검증)은 합성 호스트 검증 완료 상태이며, 실제 Premiere UXP Adapter 연결·실기 검증은 대기 중입니다([Premiere 통합 안내](docs/PREMIERE_INTEGRATION.md)).
- **크로스플랫폼 계약 검증:** macOS·Windows·Python·JavaScript 경계를 버전 지정 JSON Schema와 공용 Fixture, 자동 회귀 테스트로 함께 검증합니다.

```mermaid
flowchart LR
  A["Analyze (vea CLI · FFprobe)"] --> B["Plan (Dry-run · Edit Plan)"]
  B --> C["Preflight / Approval (공통 모듈 · 합성 호스트 검증 완료)"]
  C --> D["Premiere UXP (REVIEW 사본 · 실제 Adapter 연결/실기 검증 대기)"]
```

## 구성

| 모듈 | 위치 | 책임 | 상태 |
| --- | --- | --- | --- |
| Shared Contracts | `contracts/`, `packages/python`, `packages/javascript` | Project, Media, Timeline, Plan, Recipe, Extension, 작업 요청·결과 Schema | Schema와 Python/JavaScript 검사 구현, CI 검증 |
| Media Engine | `engine/` | `vea` CLI: 미디어 분석, 전사, 자막, 러프컷, Smart Silence 계획, 체크포인트 | 자동 회귀 테스트; 실제 OS/backend 검증 대기 |
| Editing Plans | `packages/javascript/editing-plans` | Timeline Plan, Recipe, 이미지·자막·무음 편집 계획기 | Node.js 회귀 테스트; `set_text` action 계약 결정 대기 |
| Editor Integration | `integrations/premiere` | Smart Silence UXP 검토 패널, Preflight·Dry-run·승인 공통 모듈 | 단위·Mock 테스트; 실제 Premiere host 검증 대기 |

CI 통과는 실제 Premiere·GPU·Apple Silicon·외장 SSD 검증을 뜻하지 않습니다. 기능별 상태는 [기능 지원표](docs/FEATURE_SUPPORT_MATRIX.md)([정적 상태판 HTML](docs/feature-support-dashboard.html)), 남은 작업은 [TODO.md](TODO.md), 변경 내역은 [CHANGELOG.md](CHANGELOG.md)에 있습니다.

## 빠른 시작

Python 3.11 이상과 Node.js 20 이상을 설치합니다. 기본 개발 의존성은 미디어 모델이나 GPU 런타임을 설치하지 않습니다.

```bash
python -m pip install -r requirements-dev.txt
python -m pip install -e ./engine
python tools/validate_contracts.py
python -m unittest discover -s packages/python/tests -v
python -m pytest engine/tests -q
npm test
python tools/check_docs.py
python tools/check_site.py
python tools/check_public_hygiene.py
python tools/check_policy_integrity.py
```

로컬 통합 검증 진입점을 사용하면 계약·JavaScript 빠른 검사나 범위별 전체 검증을 한 번에 실행할 수 있습니다.

```bash
# JavaScript 테스트 + 계약 Schema 검증 빠른 실행
npm run check

# 범위별 로컬 검증 (contracts | engine | js | all)
python tools/validate.py --scope contracts
python tools/validate.py --scope engine
python tools/validate.py --scope js
python tools/validate.py --scope all

# 기능 지원 상태판 정적 HTML 재생성 및 정본 동기화 확인
python tools/generate_feature_dashboard.py
python tools/generate_feature_dashboard.py --check
```

위 전체 명령은 CI(`.github/workflows/validate.yml`)와 같은 검증 세트입니다. FFmpeg와 FFprobe는 미디어 기능 실행 시 별도 설치가 필요합니다. Whisper는 선택 의존성이므로 필요한 환경에서만 설치합니다.

```bash
python -m pip install -e './engine[macos]'
# Windows CUDA 프로필은 실제 CUDA 런타임 요구사항을 확인한 뒤 설치
python -m pip install -e './engine[windows]'
```

사용자 설치는 [설치 안내](docs/INSTALL.ko.md)([English](docs/INSTALL.en.md))를 따르고, 설치 뒤 `vea setup check`와 `vea sample create <새 폴더> --run`으로 확인합니다. 기존 CLI 명령 `vea`는 호환성 때문에 유지합니다. 설치 세부 내용은 [엔진 안내](engine/README.md)를 참고하세요.

## 운영 원칙

1. **원본 보존:** 원본 파일과 기존 편집 시퀀스를 직접 덮어쓰거나 삭제하지 않으며 충돌 클립을 자동 삭제하지 않습니다.
2. **계획과 실행의 동일성:** Dry-run과 실제 실행은 같은 Edit Plan 계산 결과를 사용합니다.
3. **승인 우선:** 실행 전에 Preflight와 충돌 미리보기를 제공하고, 편집기 변경은 사용자 승인을 요구합니다.
4. **재개 가능성:** 체크포인트, 입력 지문, 명확한 부분 성공 상태를 보존합니다.
5. **상대 경로:** Workspace ID와 상대 경로를 우선하고, OS별 경로 차이는 resolver에 한정합니다.
6. **능력 확인:** GPU나 편집기가 설치되어 있다는 사실만으로 기능 지원을 주장하지 않습니다.
7. **확장 격리:** 콘텐츠별 데이터와 기능은 선언형 Extension 및 Recipe로 제공하며, 임의 코드 실행은 자동 허용하지 않습니다.
8. **검증 상태 분리:** Schema 검사, 단위 테스트, CI, 실제 Windows·Premiere 호스트 검증을 서로 다른 상태로 기록합니다.

macOS는 코드 개발과 경량 전처리, Windows는 실제 제작과 Premiere 통합의 우선 검증 환경입니다. 두 운영체제는 같은 Schema와 프로젝트 계약을 공유하며, 공통 코어는 Python·JavaScript를 강제 통일하지 않고 Schema/Adapter 경계로 연결합니다. 소스와 가상환경은 각 기기의 내장 SSD에, 영상 프로젝트와 로컬 제작 자산은 외장 SSD 또는 사용자 지정 Workspace에 둡니다.

## 문서

- 설치·첫 실행(R7): [설치 안내(한국어)](docs/INSTALL.ko.md), [Install guide (English)](docs/INSTALL.en.md) — 환경 검사, 샘플 프로젝트, 라이선스 인증, 오류별 복구, 진단 내보내기
- 사용: [편집자용 E2E 가이드](docs/EDITOR_GUIDE.md), [편집 가능한 Premiere 인계(R5)](docs/PREMIERE_HANDOFF.md), [Premiere 자막 검증 JSON 작성 절차](docs/PREMIERE_SUBTITLE_VERIFICATION.md), [복구 런북](docs/RECOVERY_RUNBOOK.md)
- 설치·플랫폼: [크로스플랫폼·macOS 개발](docs/CROSS_PLATFORM_DEVELOPMENT.md), [Windows 프로덕션](docs/WINDOWS_PRODUCTION.md), [외부 Workspace](docs/EXTERNAL_WORKSPACE.md)
- 구조·계약: [아키텍처](docs/ARCHITECTURE.md), [작업 요청·결과 계약](docs/AGENT_INTEGRATION_CONTRACT.md), [Extension 개발](docs/EXTENSION_DEVELOPMENT.md), [Recipe 개발](docs/RECIPE_DEVELOPMENT.md), [Premiere 통합](docs/PREMIERE_INTEGRATION.md)
- VEA Studio(Phase 2): [GUI-01 기술 검증 — Tauri 대 PySide6](docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md), [Core·Studio 경계 설계(DIST-01)](docs/VEA_CORE_STUDIO_BOUNDARY.md), [ADR 0001](docs/adr/0001-core-studio-boundary.md)
- VEA Studio(Phase 2): [Studio 브리지 프로토콜 `vea-studio-bridge-v1`(1차 통합 알파)](docs/VEA_STUDIO_BRIDGE_PROTOCOL.md)
- 홈페이지·데모: [공식 홈페이지와 한·영 인터랙티브 데모](site/README.md) — 정적 HTML(`site/index.html`, `site/demo.html`), 로컬·GitHub Pages용
- 상태·검증: [기능 지원표](docs/FEATURE_SUPPORT_MATRIX.md), [기능 지원 상태판 HTML](docs/feature-support-dashboard.html), [통합 실기 테스트 체크리스트](docs/INTEGRATION_TEST_CHECKLIST.md), [Windows host 검증 체크리스트](docs/WINDOWS_HOST_VALIDATION_CHECKLIST.md)
- 공개 경계: [보안·개인정보](docs/SECURITY_PRIVACY.md), [라이선스·원본 권리 결정 기록](docs/LICENSE_PROVENANCE.md), [제3자 라이선스 감사](docs/VEA_THIRD_PARTY_LICENSE_AUDIT.md), [Migration Matrix](docs/MIGRATION_MATRIX.md)

## 기여

작업 절차와 공개 데이터 경계는 [CONTRIBUTING.md](CONTRIBUTING.md)를 따릅니다. 기존 비공개 원본 저장소의 Git history와 원본 미디어는 이 저장소에 포함하지 않았습니다.
