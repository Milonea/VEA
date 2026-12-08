# 구현 상태와 남은 개발 목록

**기준일:** 2026-12-08 (KST)
**실기 상태:** `PENDING_HOST_VALIDATION` — Windows + Premiere Pro 27.0 통합 실기 테스트는 아직 하지 않았습니다. 절차는 [통합 실기 테스트 체크리스트](INTEGRATION_TEST_CHECKLIST.md)에 있습니다.

이 문서는 저장소의 요구사항·계획 문서를 감사해 만든 남은 개발 목록과 그 처리 결과입니다. 기능별 세부 상태는 [기능 지원표](FEATURE_SUPPORT_MATRIX.md), 작업 순서는 [ToDo](../ToDo.md)를 함께 봅니다.

## 1. 감사 범위와 출발점

- 읽은 문서: `README.md`, `ToDo.md`, `CONCEPT.md`, `CHANGELOG.md`, `.codex/PROJECT_PROFILE.md`, `docs/`의 아키텍처·마이그레이션·기능 지원표·Premiere·Extension·Recipe·Windows·검증·복구·편집자 문서, Smart Silence UXP 패널 README.
- 열린 이슈: 없음(2026-12-08 `gh issue list` 기준).
- PR #1(Draft, `codex/vea-shared-contract-foundation`): `main`에는 #2만 병합돼 있었고, #3~#8은 PR #1 브랜치로 병합돼 있었습니다. 그래서 `main`에는 VEA 코드가 없었습니다. PR #1 전체가 아직 필요하다고 판단해 리뷰 가능한 크기의 스택 PR #9~#12로 나눴습니다. 리뷰 지적에 따라 각 층이 혼자 병합돼도 안전하도록, 코드 층(#10 편집기·계약, #11 엔진)은 #3~#8의 안전 수정을 포함한 최종 상태로 들여오고 #12에는 문서만 남겼습니다. #12 tip의 tree는 PR #1 브랜치와 같고, 차이는 `main`의 #2 정책 문서, CI 트리거, 라이선스 기록뿐입니다. #9~#14와 #16은 `main`에 병합됐습니다(#9 6a657a1, #10 e2aea4d, #11 42bfd39, #12 9dd5cc8, #13 41dac12, #14 ac3a6a4, #16 acd7ead). PR #1은 Draft로 둡니다. #15와 이 문서 PR(#17)은 #16 병합 뒤의 `main`(acd7ead)으로 rebase해 2차 리뷰 지적을 반영했고 재검토를 기다립니다.
- Windows 1~3차 확인(합성 데이터) 결과: 대부분 통과했고, 실패 4건은 symlink fixture 권한 문제(WinError 1314)였습니다. 개선 제안 (a)~(d)와 UXP API 조사 결과를 아래 목록에 넣었습니다.

## 2. 남은 개발 목록과 처리 결과

상태 표기: **병합됨**은 `main`에 들어간 상태(괄호 안은 병합 커밋), **PR 열림**은 구현과 자동 검사를 마치고 리뷰·병합을 기다리는 상태, **수동 단계 유지**는 Premiere 27.0 API에 없어서 자동화하지 않는 상태, **결정 필요**는 계약이나 범위 결정이 먼저 필요한 상태, **검증 대기**는 실기에서만 확인할 수 있는 상태입니다.

| # | 항목 | 근거 | 상태 | 처리 |
| --- | --- | --- | --- | --- |
| 1 | PR #1 내용을 `main`에 반영 | `ToDo.md` Phase 4–7 “사용자 PR 검토 후 대상 저장소 정책으로 최종 병합”, `docs/MIGRATION_REPORT.md` §G·§I-1 | 병합됨(#9 6a657a1, #10 e2aea4d, #11 42bfd39, #12 9dd5cc8) | #9 계약 기반(+모든 PR에서 CI 실행) → #10 편집기 JS·계약 + 승인 결속·UXP 계획 게이트 + [라이선스·원본 권리 결정 기록](LICENSE_PROVENANCE.md) → #11 엔진 + 출력 보호·relink 복구 → #12 P1/P2 운영 문서 |
| 2 | (a) symlink 테스트가 비관리자 Windows에서 실패 | Windows 확인 결과, `engine/tests/test_output_guard.py` | 병합됨(41dac12) | #13: `WinError 1314`일 때만 사유를 남기고 skip, 다른 오류는 실패 |
| 3 | (d) 검증 문서에 venv·PYTHONPATH와 editable 설치 차이, 개발자 모드 명시 | Windows 확인 결과, `docs/WINDOWS_PRODUCTION.md` | 병합됨(41dac12) | #13: “자동 검증용 개발 환경 준비” 절 |
| 4 | (b) VFR proxy 뒤 `prepare --audio-streams` 선택이 이어지지 않음 | Windows 확인 결과, `docs/EDITOR_GUIDE.md` §4.2·§4.3 | 병합됨(ac3a6a4) | #14: 오디오 순번으로 기록하고 proxy 스트림으로 자동 매핑. 원본 경로·크기·mtime·전체 SHA-256·스트림 수가 모두 같을 때만 적용. 리뷰 반영: `cfr-proxy`가 변환 전후 원본 SHA-256을 확인해 sidecar에 기록하고, 이 변환 해시가 보이스 선택 때 해시와 같아야 이어받음(변환 뒤 원본을 되돌린 경우도 거부, 해시 없는 기록은 다시 선택) |
| 5 | (c) 기본 시퀀스 FPS가 1590/89(약 17.87) | Windows 확인 결과, `engine/src/vea/cfr.py` | 병합됨(ac3a6a4) | #14: 표준 FPS 규칙으로 선택해 `fps_selection`에 기록하고, `request.json`의 FPS를 재사용 |
| 6 | Media Engine과 편집기 adapter 사이의 공통 계약 연결 | `ToDo.md` Phase 4–7, `docs/ARCHITECTURE.md` 경계 표 | 엔진 쪽 PR 열림 / adapter 쪽 검증 대기 | #15: `vea export-timeline-ir`가 러프컷을 `TimelineIR` v1으로 내보냄. Premiere 시퀀스 생성 adapter는 없으며 XML 가져오기를 계속 씀. 리뷰 반영: `--output`이 프로젝트 원본·재개 파일(`request.json` 등)을 가리키면 별칭 경로까지 거부. 2차 리뷰 반영: 검사 뒤 다른 작성자가 출력 자리에 파일을 만들거나 이전 내보내기를 바꾸면 쓰지 않고 오류(그 파일 바이트 보존). 새 출력은 하드 링크 또는 `O_EXCL` 생성으로만 확정. 최종 동작: 처음 확인 때 목적지가 비어 있었으면(플래그 없음 또는 `--overwrite`) 새 파일 생성으로 고정. 완성·fsync한 JSON과 복구할 이전 파일은 비공개 임시 폴더에서 하드 링크로만 공개하고, 하드 링크 미지원 볼륨은 거부하며 다른 `--output`을 안내(최종 경로 `O_EXCL` 직접 쓰기 폴백 없음). `--overwrite` 교체는 처음 확인한 파일의 dev/inode와 바이트가 모두 같을 때만 하고, 되돌리지 못하면 두 파일을 모두 보존하고 보존본 절대 경로와 원인을 오류에 표시. macOS FAT 볼륨에서는 거부를 확인했고, Windows NTFS·FAT/exFAT 실기는 검증 대기 |
| 7 | Extension 등록·호환성 검사·sandbox | `ToDo.md` Phase 4–7, `docs/EXTENSION_DEVELOPMENT.md` 현재 한계, `docs/FEATURE_SUPPORT_MATRIX.md` | 데이터 검사 병합됨(acd7ead) / UI 미구현 | #16: 데이터 전용 등록기(계약 검증·버전·경로 경계·capability). UXP 승인 UI와 호스트 capability probe는 남음. 리뷰 반영: host 보고서가 JSON 배열이 아니면(`{}`·`null` 등) 입력 오류(코드 1) |
| 8 | 전체 legacy Recipe action mapping | `ToDo.md` Phase 1·3, `docs/RECIPE_DEVELOPMENT.md` | 결정 필요 | 남은 미지원 action은 `set_text` 하나입니다. 공통 `PlanOperation`에 대응 action이 없고 코드에도 의미 정의가 없어 계속 차단합니다. 계약 v1에 action을 추가할지 정해야 합니다. |
| 9 | Razor 기반 무음 분할 자동화 | `integrations/premiere/uxp/silence-review/README.md`, UXP 조사 | 수동 단계 유지 | Premiere 27.0 UXP에는 Razor API가 없습니다. 패널은 런타임에 기능을 검사하고 마커만 넣은 REVIEW 사본을 만들며, 분할은 편집자가 수동으로 합니다. 다른 API로 대체하지 않습니다. |
| 10 | 검수 SRT를 Premiere 캡션 트랙으로 자동 생성 | UXP 조사, `docs/PREMIERE_SUBTITLE_VERIFICATION.md` | 수동 단계 유지 | UXP 공식 API가 없습니다. ExtendScript `createCaptionTrack`은 문서상 있지만 JSX/CEP는 이전하지 않았으므로(아래 11) 편집자가 SRT를 가져와 배치합니다. |
| 11 | JSX/CEP/After Effects 어댑터 | `docs/FEATURE_SUPPORT_MATRIX.md`, `docs/MIGRATION_REPORT.md` §B | 결정 필요 | Adobe SDK 재배포·호스트 호환성 확인 전에는 이전하지 않습니다. 10번 캡션 자동화가 필요하면 이 결정이 먼저 필요합니다. |
| 12 | Schema 기반 UXP UI와 실제 host adapter(XML import·프로젝트 생성 자동화) | `ToDo.md` Phase 3, `docs/PREMIERE_INTEGRATION.md` | 검증 대기 | UXP 문서상 프로젝트 생성·XML 가져오기·시퀀스 읽기·저장은 가능합니다. 다만 실기에서 확인하지 않은 API 호출을 추가하지 않고, 체크리스트로 먼저 동작을 기록합니다. 그때까지 해당 단계는 수동입니다. |
| 13 | Whisper MLX | `docs/FEATURE_SUPPORT_MATRIX.md` | 범위 밖 | 원본에도 실행 경로가 없고, 이번 실기 대상(Windows)과 관계없습니다. |
| 14 | Windows CPU/CUDA 전사, 대용량·장시간 처리, checkpoint 재개 | `ToDo.md` Phase 2, `docs/WINDOWS_HOST_VALIDATION_CHECKLIST.md` | 검증 대기 | 통합 체크리스트 S·H 단계 |
| 15 | Premiere UXP 패널 설치·REVIEW 사본·버전 등록 | `ToDo.md` Phase 3, `docs/PREMIERE_INTEGRATION.md` | 검증 대기 | 통합 체크리스트 P 단계 |
| 16 | 외장 Workspace macOS↔Windows 교차 재개, Apple Silicon 8GB | `ToDo.md` Phase 4–7, `docs/MIGRATION_REPORT.md` §D | 검증 대기 | Windows 쪽은 체크리스트 W 단계. macOS 교차 확인은 별도 장비가 필요합니다. |
| 17 | 상태 문서·patch notes 갱신 | `ToDo.md` Phase 4–7 | 이 PR | 이 문서, 통합 체크리스트, `ToDo.md`, 기능 지원표, `CHANGELOG.md` |

## 3. Premiere Pro 27.0에서의 자동/수동 경계

UXP 조사 결과와 패널 코드를 기준으로 정리했습니다. “패널 사용”은 `integrations/premiere/uxp/silence-review/main.js`가 실제로 호출하는 API이고, 27.0 실기 동작은 아직 확인하지 않았습니다.

| 작업 | 27.0 API 상황 | VEA 처리 |
| --- | --- | --- |
| 활성 프로젝트·시퀀스·트랙·캡션 트랙 읽기 | UXP 문서상 가능 | 패널 사용(계획과 대상 일치 확인) |
| 시퀀스 복제, 코멘트 마커 추가 | UXP 문서상 가능 | 패널 사용(REVIEW 사본 안에서만) |
| 프로젝트 Save As | UXP 문서상 가능 | 패널 사용(기준본 보존) |
| 새 프로젝트 만들기, FCP7 XML 가져오기 | UXP 문서상 가능 | 자동화하지 않음. 편집자가 수동으로 함 |
| 시간 지정 분할(Razor) | 27.0 UXP에 없음 | 자동 분할 없음. 마커만 남기고 편집자가 수동 분할 |
| SRT로 캡션 트랙 만들기 | UXP 공식 API 없음, ExtendScript `createCaptionTrack`은 문서상 있음 | 자동화하지 않음. 편집자가 SRT를 가져와 배치 |
| Clone/trim으로 분할 흉내 | 과거 Beta 실험에서 인접 클립을 덮어씀 | 사용 금지 |

## 4. 다음 행동

1. #9~#14와 #16은 병합을 마쳤습니다. 리뷰 담당이 #15와 이 문서 PR(#17)을 재검토해 병합합니다.
2. 선생님이 병합된 `main`으로 [통합 실기 테스트 체크리스트](INTEGRATION_TEST_CHECKLIST.md)를 한 번에 진행합니다.
3. 8번(`set_text` 계약)과 11번(JSX/CEP 도입 여부)은 실기 결과를 본 뒤 결정합니다.
