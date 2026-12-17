# 기능 지원표

이 표는 대상 브랜치에 실제 포함된 기능과 검증 상태의 기준입니다. 자동 테스트 통과, CI 통과, 실제 호스트 검증을 서로 구분합니다.

| 기능 | 현재 상태 | 검증 근거 / 남은 작업 |
| --- | --- | --- |
| 공통 contracts v1: Project/Asset/Stream/AudioSelection/Timeline/Edit Plan/Recipe/Transcript/Extension/Agent | 구현 | JSON Schema, 합성 Fixture, Python/JavaScript 검사 |
| Python 계약 검사 및 JavaScript 계약 검사 | 구현 | 공통 Fixture 검증 및 안전 불변식 단위 테스트 |
| 기존 vea CLI | 코드 이전 | 명령 호환성을 유지; 엔진 pytest 회귀 테스트 실행 필요 |
| VEA FFprobe/FFmpeg 미디어 분석, 전사·출력 오디오 선택, 전처리와 FCP7 XML | 코드 이전 | R1 스트림 분리·하위 호환·샘플 디코딩 사전 진단 엔진 회귀 테스트; 실제 코덱·대용량 미디어 및 Premiere 가져오기는 별도 |
| 타임코드, CFR/VFR mapping, 자막, Glossary, checkpoint, version/report | 코드 이전, R6 체크포인트 무결성 강화 | SHA-256 기본 입력 지문, 대상·단계 상태·산출물 해시 검증; 합성 중단 후 재개 회귀 테스트; 실제 파일과 cross-OS 검사 별도 |
| Whisper CPU/CUDA | 코드 이전, host 검증 대기 | optional dependencies와 capability 검사; 실제 CPU/CUDA 런타임 미검증 |
| Whisper MLX | 미구현 | 원본에서도 backend 실행 경로가 확인되지 않음 |
| Smart Silence Split 계산 | 코드 이전, R3 의뢰서 보존 우선 | Python 테스트와 합성 fixture; 의뢰서 보존 구간 후보 제외·지시 충돌 차단 회귀 테스트; 실제 Premiere 결과는 별도 확인 |
| 의뢰서 지시 충돌·잘못된 시간 범위 차단(R3) | 구현 | 유지·삭제 동시 지시, 유지/보존·삭제 겹침, 보존 구간 내 컷, 역전·범위 초과·겹침 구간을 `prepare`에서 코드 2로 차단하는 엔진 회귀 테스트 |
| 클라이언트(채널) 프로필과 Recipe 참조(R4) | 구현 | 용어집·트랙 선택 규칙·무음 기준·컷 앞뒤 여백을 불변 버전으로 저장·복제·차이 비교(`vea client-profile`), 프로젝트 스냅샷만 읽어 A→B→A 전환 누출 0건·같은 입력/버전 출력 구간·순서 일치, 새 원본 트랙 구성이 다르면 재선택 요구를 확인하는 엔진·FFmpeg 합성 회귀 테스트; Recipe는 ID·버전 참조만 기록(실행 미연결), 실제 채널 원본·Premiere 확인은 별도 |
| 편집 가능한 Premiere 인계(R5) | 구현, host 검증 대기 | `vea premiere-handoff preview/approve/build/verify`: 승인(`ApprovalRecord`)된 계획 하나에서 XML·컷 이후 SRT·원본↔출력 시간 대응표·누락 미디어 보고서·기대 검사값을 함께 생성, 승인 뒤 변경·변조는 생성 거부, 관측 기록 계약(`premiere-handoff-observation-v1`)으로 검사점별 영상·음성·자막 1프레임 이내·트랙 순서·음소거 범위 대조. 엔진·FFmpeg 합성 회귀 테스트; 실제 Premiere 가져오기 대조는 [체크리스트 5A](INTEGRATION_TEST_CHECKLIST.md) 대기 |
| 혼자 설치하고 해결할 수 있는 배포(R7) | 구현, host 검증 대기 | 한국어·영어 [설치 안내](INSTALL.ko.md), `vea setup check`(오류 코드별 `vea recover` 안내), 합성 샘플 프로젝트(`vea sample create`), 동의 기반 진단 내보내기(원본·의뢰문 항상 제외, 전사문 기본 제외, 식별 경로 가림), Ed25519 서명 라이선스 인증과 오프라인 재확인(만료·포함 버전·기기·시계 되돌림·변조 거부). 엔진 단위·FFmpeg 합성 통합·구매 시뮬레이션 회귀 테스트; 실제 결제·메일 발송과 실기 설치는 [체크리스트 8A](INTEGRATION_TEST_CHECKLIST.md) 대기 |
| Smart Silence Premiere UXP 검토 패널 | 코드 이전, host 검증 대기 | 순수 JS 테스트; 설치·토큰·시퀀스 동작 미재검증 |
| Premiere Preflight / Dry-run / 결속 승인(`ApprovalRecord`) | 공통 안전 모듈 구현 | 합성 Mock 테스트(계획·대상·입력·작업 변경 및 변조 기록 차단; Dry-run 결속을 apply에서 재검증); 실제 UXP Adapter 미연결 |
| 프로젝트별 Media Import Cache, error sanitization | 공통 모듈 이전 | Node.js 단위 테스트; Premiere 성능 검증 대기 |
| Timeline Plan / Recipe planner | legacy planner 이전 + 부분 frame adapter | 원본 Node 테스트; 명시 FPS에서 프레임 정렬된 subset을 공통 EditPlan으로 변환, 비정렬 시간·미지원 action은 차단 |
| 이미지/영상/MOGRT/오디오 편집 계획 | planner에 포함 | Asset 참조와 충돌 검사; 실제 Premiere 삽입은 host 미검증 |
| Extension manifest 및 capability | Schema 구현 | 등록·호환성 검사·sandbox loader는 미구현 |
| 고유 콘텐츠 UI/DB 및 personal extension | 공개 코어에서 제외 | 사용자는 로컬 Workspace에서 별도 유지; 공개 자산 미포함 |
| JSX/CEP/After Effects | 미이전 | Adobe SDK 및 호스트별 권리/호환성 확인 후 결정 |
| macOS↔Windows Workspace 교차 편집 | 코드 이전, 실제 검증 대기 | resolver/config/profile 구현; 외장 SSD 양방향 실측 미완료 |
| development/lightweight/production/validation 설정 profile | 구현 | config merge unit test; OS별 실제 성능값은 검증 대기 |
| MIT License | 설정 완료 | root LICENSE와 Python package metadata 일치; 로컬/제3자 자산은 범위 밖 |
| Premiere Pro 27.0 API 범위 | 조사 반영, host 검증 대기 | Razor·SRT 캡션 트랙 생성 API 없음 → 마커 전용 REVIEW 사본과 수동 분할·캡션 배치. 자동/수동 경계는 [Premiere 통합 안내](PREMIERE_INTEGRATION.md#premiere-pro-270-기준-자동수동-경계) |
| Windows/Premiere/GPU/Apple Silicon 릴리스 준비 | Pending host validation | 이 실행 환경에서 실기기 검증 수행하지 않음. 절차는 [통합 실기 테스트 체크리스트](INTEGRATION_TEST_CHECKLIST.md) |

`PENDING_HOST_VALIDATION`는 자동화 검증만으로 완료 처리하지 않는 호스트·하드웨어 검증 상태입니다.

정적 HTML 상태판([`docs/feature-support-dashboard.html`](feature-support-dashboard.html))은 이 문서를 정본으로 삼아 `python3 tools/generate_feature_dashboard.py`로 생성하는 파생 산출물입니다. 상태를 변경할 때는 이 마크다운 표를 수정한 뒤 HTML을 재생성합니다.
