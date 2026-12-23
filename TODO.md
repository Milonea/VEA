# TODO

> **운영 안내:** 실행 중인 할 일·일정의 정본은 **Linear(AMO)** 에서 관리합니다. 이 문서는 저장소 내부의 기술 제약·미결정 설계 항목·실기 검증 보류 게이트를 기록하는 기술 메모용으로 유지합니다.

기준일 2026-12-18. 기능별 상태는 [기능 지원표](docs/FEATURE_SUPPORT_MATRIX.md), 완료된 변경은 [CHANGELOG.md](CHANGELOG.md)에 있습니다. 이 저장소는 아직 **프로덕션 릴리스 준비 완료가 아닙니다**.

## v1 기술 검증 기준

Windows에서 원본을 분석하고 승인한 편집 계획으로 FCP7 XML과 SRT를 생성한다. Premiere에서 두 파일을 수동으로 가져와 확인한다. R1~R7은 PR #31~#37로 엔진 구현과 자동 회귀 테스트까지 병합됐다. 실제 미디어·Windows·Premiere 실기와 배포 검증은 아직 하지 않았다. 아래 "확인할 결과"는 실기 합격 기준이며, 현재 지원 여부의 정본은 기능 지원표다.

| 단계 | 요구사항 | 확인할 결과(실기 합격 기준) | 현재 상태 |
| --- | --- | --- | --- |
| 분석 | R1 원본·트랙 | OBS 다중 트랙에서 분석용 마이크와 출력 트랙을 따로 선택한다. VFR과 누락 트랙을 감지한다. | 구현 완료(#31), 실제 코덱·대용량 원본 실기 대기 |
| 분석 | R2 로컬 전사 | 모델 설치 뒤 오프라인 CPU 전사를 확인한다. CUDA 미지원 시 대체 경로를 안내하고 용어 교정을 개별 취소할 수 있다. | 구현 완료(#33), 실제 Whisper CPU/CUDA 전사 실기 대기(체크리스트 S·H) |
| 분석 | R6 승인·복구 | 입력·계획·설정·대상 변경 시 재승인을 요구한다. 분석·전사·출력 중단 후 재개 결과가 정상 실행과 일치하고 원본 해시가 유지된다. | 구현 완료(#32), 장시간 강제 종료·교차 OS 재개 실기 대기(체크리스트 W) |
| 편집 | R3 지시 충돌 | 명시적 보존이 무음 제거보다 우선한다. 서로 충돌하는 지시와 잘못된 시간 범위는 검토 전까지 실행을 막는다. | 구현 완료(#34), 실제 의뢰서·Premiere 결과 확인 대기 |
| 편집 | R4 규칙 재사용 | 프로필 전환 시 이전 원본 경로와 승인을 재사용하지 않는다. 동일 입력·전사·규칙 버전의 구간과 순서가 일치한다. | 구현 완료(#35), 실제 채널 원본 운용 확인 대기 |
| 인계 | R5 XML·SRT | 한 계획에서 두 파일과 시간 대응표를 생성한다. 실제 Premiere의 첫·중간·마지막 및 지정 검사점에서 영상·음성·자막 오차가 각각 1프레임 이내이고 트랙 순서와 음소거가 유지된다. | 구현 완료(#36, `vea premiere-handoff`), 실제 Premiere 가져오기 대조 실기 대기(체크리스트 5A) |
| 배포 | R7 환경 진단 | 깨끗한 Windows 환경에서 설치·샘플 실행·오프라인 재실행을 검증한다. 진단 자료에서 원본·전사문·식별 경로를 제외한다. | 구현 완료(#37), 신규 계정 설치 실기(체크리스트 8A)와 실제 판매처 연동 대기 |

자동 회귀 증거와 출시 판정(현재 보류)은 [AMO-17 출시 판정 회귀 증거](docs/release/amo-17-출시-판정-회귀-증거.md), 외부 베타·신규 설치 기록 양식은 [베타 및 설치 검증 체크리스트](docs/release/amo-17-베타-및-설치-검증-체크리스트.md), 편집 시간 비교 실측 절차는 [AMO-16 비교 실측 프로토콜](docs/benchmark/amo-16-비교-실측-프로토콜.md), 경쟁 제품 결과 품질 비교(컷 오탐·미탐, 자막, 오프라인) 절차는 [BETA-04 경쟁 비교 프로토콜](docs/benchmark/beta-04-경쟁-비교-프로토콜.md)에 있다. BETA-04의 [Apple M2 자동 처리 실측](docs/benchmark/beta-04-mac/README.md)은 합성 원본 한 건이며, 편집자 시간과 외부 제품 비교는 실측 대기 중이다.

실기 기록에는 빌드, OS, 코덱, 프레임레이트, 트랙 구성, 재현 절차, 기대값과 관측값을 남긴다. 원본 변경·승인 우회·보존 구간 누락·싱크 초과 시 배포를 보류하고 수정 후 회귀 검증한다.

## 결정 필요

- [ ] VEA Studio 데스크톱 호스트: GUI-01 권장안은 PySide6 호스트 + 별도 프로세스 Python 브리지입니다. 프레임 정확 탐색·Windows 실기 결과를 보고 확정합니다([GUI-01 기술 검증](docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md)).
- [ ] R7 배포 운영: 결제 서비스 선택, 시험판 기간, 구매 라이선스의 포함 버전(`max_version`) 정책, 기기 변경 허용 횟수, 판매처 서명 키 보관·교체 절차.
- [ ] Recipe `set_text` action: 공통 `PlanOperation`에 대응 action이 없고 코드에도 의미 정의가 없어 차단 중입니다. 계약 v1에 action을 추가할지 정해야 합니다([Recipe 개발](docs/RECIPE_DEVELOPMENT.md)).
- [ ] JSX/CEP/After Effects 어댑터 도입 여부: Adobe SDK 재배포 권리와 호스트 호환성 확인 전에는 이전하지 않습니다. 검수 SRT → 캡션 트랙 자동 생성(ExtendScript `createCaptionTrack`)은 이 결정이 먼저 필요합니다.

## 후속 구현 · 직접 실행 및 확장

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
