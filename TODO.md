# TODO

> **운영 안내:** 실행 중인 할 일·일정의 정본은 **Linear(AMO)** 에서 관리합니다. 이 문서는 저장소 내부의 기술 제약·미결정 설계 항목·실기 검증 보류 게이트를 기록하는 기술 메모용으로 유지합니다.

기준일 2026-12-11. 기능별 상태는 [기능 지원표](docs/FEATURE_SUPPORT_MATRIX.md), 완료된 변경은 [CHANGELOG.md](CHANGELOG.md)에 있습니다. 이 저장소는 아직 **프로덕션 릴리스 준비 완료가 아닙니다**.

## 결정 필요

- [ ] VEA Studio 데스크톱 호스트: GUI-01 권장안은 PySide6 호스트 + 별도 프로세스 Python 브리지입니다. 프레임 정확 탐색·Windows 실기 결과를 보고 확정합니다([GUI-01 기술 검증](docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md)).
- [ ] R7 배포 운영: 결제 서비스 선택, 시험판 기간, 구매 라이선스의 포함 버전(`max_version`) 정책, 기기 변경 허용 횟수, 판매처 서명 키 보관·교체 절차.
- [ ] Recipe `set_text` action: 공통 `PlanOperation`에 대응 action이 없고 코드에도 의미 정의가 없어 차단 중입니다. 계약 v1에 action을 추가할지 정해야 합니다([Recipe 개발](docs/RECIPE_DEVELOPMENT.md)).
- [ ] JSX/CEP/After Effects 어댑터 도입 여부: Adobe SDK 재배포 권리와 호스트 호환성 확인 전에는 이전하지 않습니다. 검수 SRT → 캡션 트랙 자동 생성(ExtendScript `createCaptionTrack`)은 이 결정이 먼저 필요합니다.

## 구현 남음

- [ ] R7 판매처 연동: 실제 결제 서비스의 시험판 신청·구매 완료 → 라이선스 자동 서명·메일 발송, 기기 변경(재발급) 페이지, release 빌드에서 `vea/distribution_build.py`의 공개 키·`REQUIRE_LICENSE` 주입. 저장소에는 시뮬레이터(`tools/license_store_simulator.py`)만 있습니다.
- [ ] Premiere host adapter: `vea export-timeline-ir`(TimelineIR v1)를 실제 시퀀스로 만드는 adapter. 그때까지 `roughcut.xml`을 수동으로 가져옵니다. 설계 조건은 [Premiere 통합 안내](docs/PREMIERE_INTEGRATION.md#실제-host-adapter-설계-위험-근거)에 있습니다.
- [ ] Schema 기반 UXP UI와 프로젝트 생성·XML 가져오기 자동화(실기 확인 후).
- [ ] Extension UXP 승인 UI와 호스트 capability probe(데이터 전용 등록기는 구현됨).

## 실기 검증 대기 (`PENDING_HOST_VALIDATION`)

절차는 [통합 실기 테스트 체크리스트](docs/INTEGRATION_TEST_CHECKLIST.md)와 [Windows host 검증 체크리스트](docs/WINDOWS_HOST_VALIDATION_CHECKLIST.md)에 있습니다.

- [ ] Windows CPU/CUDA 전사, 대용량·장시간 처리, checkpoint 재개(체크리스트 S·H 단계)
- [ ] Premiere UXP 패널 설치, REVIEW 사본, 버전 등록, Persistent Token, MOGRT, XML(체크리스트 P 단계)
- [ ] 외장 Workspace macOS↔Windows 교차 재개(체크리스트 W 단계), Apple Silicon 8GB
- [ ] R5 인계 묶음(`vea premiere-handoff`)의 실제 Premiere 가져오기와 검사점 1프레임 이내·트랙 순서·음소거 범위 대조(체크리스트 5A 단계)
- [ ] R7 자가 설치·구매 시뮬레이션 실기(체크리스트 8A): 새 Windows·macOS 계정에서 안내만으로 설치·환경 검사·샘플·진단 내보내기, 네트워크를 끈 상태의 재실행
- [ ] `export-timeline-ir` 하드 링크 공개: Windows NTFS·FAT/exFAT 동작(macOS FAT 거부는 확인됨)

## 수동 단계로 유지 (Premiere 27.0 API 부재)

- Razor 기반 무음 분할: 패널은 마커만 넣은 REVIEW 사본을 만들고 분할은 편집자가 합니다.
- 검수 SRT를 캡션 트랙으로 배치: 편집자가 SRT를 가져와 배치합니다.

## 범위 밖

- Whisper MLX 백엔드(원본에도 실행 경로 없음).
