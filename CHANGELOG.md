# 변경 기록

이 문서는 공개 저장소에서 실제 구현·검증된 변경만 기록합니다. 아직 릴리스 태그는 만들지 않았습니다.

## Unreleased — 2026-12-19

- 경쟁 제품 비교 하네스(AMO-46 / BETA-04): `python -m vea.competitor_comparison`이 같은 원본·같은 시나리오·같은 환경에서 잰 VEA와 비교 대상(Premiere Pro 수동 편집 기준선, FireCut, Recut, Cutback, Vrew, MakeMyClip)의 기록을 짝지어 편집 소요 시간(개입+재작업), 컷 정확도(오탐·미탐·정밀도·재현율·F1, 유지 구간 누락), 자막 품질(CER·시간 오차), 로컬 오프라인 동작을 우위·동등·열위·혼재·미측정으로 비교하고, 비교표와 Markdown·HTML(외부 자원 없음)·JSON 보고서를 새 파일로만 만듭니다. 제품 목록·증거·환경 동일성 규칙은 AMO-16 도구와 같은 코드를 쓰고, 기준선 대비 우위는 경쟁 우위 주장(`claims`)에서 뺍니다. `sample` 명령은 합성 기록을 만들며, 합성 기록 보고서는 표시가 붙고 주장 가능한 우위를 비워 둡니다. 절차는 [BETA-04 경쟁 비교 프로토콜](docs/benchmark/beta-04-경쟁-비교-프로토콜.md)에 있습니다. 실제 경쟁 제품 실측은 없으며 합성 값 테스트만 있습니다.
- 공식 홈페이지와 한·영 데모(AMO-47 / BETA-05): `site/`에 정적 홈페이지(`index.html`)와 인터랙티브 데모(`demo.html`)를 추가했습니다. 서버·빌드 도구·외부 스크립트·글꼴·분석 도구 없이 동작하고, CSP로 인라인 스크립트와 네트워크 요청을 막으며, `KO`/`EN` 버튼과 `?lang=`으로 한국어·영어를 전환합니다(선택만 브라우저에 저장). 데모는 합성 60초 녹화로 무음 기준·컷 여백, 보존·삭제 지시, 충돌·범위 초과 차단, 승인 지문과 승인 뒤 변경 시 `APPROVAL_STALE` 거부, 컷 이후 SRT·시간 대응표 미리보기를 보여 주는 단순화된 시뮬레이션이며 실제 엔진을 실행하지 않습니다. `tools/check_site.py`(로컬 자원·링크·저장소 문서 링크·CSP·한/영 키와 자리표시자 일치·네트워크 API 금지)를 CI와 `tools/validate.py`에 추가했고, 데모 계산·번역 사전 Node.js 테스트를 `npm test`에 넣었습니다. 홈↔데모 이동·새로고침에서 선택한 언어를 유지하고(주소·사이트 안 링크의 `lang`과 저장된 선택을 함께 갱신), 승인 전 거부된 생성 요청이나 계획 변경 전 생성 결과가 이후 승인만으로 다시 생성되지 않도록 요청을 승인 ID·계획 지문에 묶었습니다. 이 두 흐름은 Playwright 브라우저 테스트(`site/tests/test_site_browser.py`, CI는 러너의 Chrome 사용)로 확인합니다. GitHub Pages 게시 설정과 Safari·Firefox·접근성 도구 검사는 하지 않았습니다.

## Unreleased — 2026-12-18

- VEA Studio GUI-01 기술 검증: 기존 엔진을 바꾸지 않고 실험용 stdio JSON-RPC 브리지(`python -m vea.studio_bridge`, 프로토콜 `vea-studio-bridge-v0`)를 추가했습니다. 한 줄에 메시지 하나(ASCII JSON)로 주고받고, 엔진 `print`가 프로토콜 스트림에 섞이지 않게 막으며, 긴 작업(`media.waveform`)은 진행률 알림을 보낸 뒤 응답하고 `job.cancel`로 FFmpeg 하위 프로세스까지 멈춥니다. 미디어는 읽기만 합니다. 같은 브리지에 Tauri 2 + React/TS PoC와 PySide6 PoC를 붙여 패키징 크기·기동 시간·재생 형식·다크 테마·한/영 전환을 비교했고, 권장안(PySide6 호스트 + 별도 프로세스 브리지)과 검증 대기 항목을 [기술 검증 문서](docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md)에 남겼습니다. Tauri Rust 셸과 Windows 실기는 검증 대기입니다.
- 비교 실측 판정 분리(VAL-06, 감사 ISSUE 04): `python -m vea.comparison_benchmark` 보고서가 제품 합격(Product Acceptance, `product_acceptance`)과 경쟁 우위(Competitive Advantage, `competitive_advantage`)를 따로 냅니다. 제품 합격은 VEA 자체 기준과 기준선(시간 축의 Premiere Pro 수동 편집 대비 절감률 50%)만 보므로, 경쟁 제품 실측이 모자라거나 특정 경쟁 제품보다 느려도 막히지 않습니다. 경쟁 우위는 축·경쟁 제품별 판정과 주장 가능한 우위 목록(`claims`)을 냅니다. `summarize`의 종료 코드는 `--gate product`(기본)·`competitive`·`combined`(이전 종합 판정)로 고르며, 기존 `verdict`·축별 판정 필드는 이전 의미 그대로 남습니다. 실제 경쟁 제품 실측은 없으며 합성 값 테스트만 있습니다.
- R7 혼자 설치하고 해결할 수 있는 배포(AMO-11): 한국어·영어 설치 안내([INSTALL.ko.md](docs/INSTALL.ko.md)·[INSTALL.en.md](docs/INSTALL.en.md))를 같은 단계 순서로 추가했습니다. `vea setup check`(계약 `vea-setup-check-v1`)는 Python·FFmpeg/FFprobe와 실행 가능 여부·전사 엔진·작업 폴더·디스크·라이선스 폴더 쓰기·라이선스를 검사하고 문제마다 오류 코드를 붙입니다. `vea recover <코드>`는 코드 25개 각각의 원인과 해결 단계를 한국어·영어로 보여 주며, 설치 안내의 문제 해결 절과 같은 문구입니다. `vea sample create <폴더> [--run]`은 FFmpeg 시험 신호로 8초 합성 샘플·의뢰문·`sample.json`(계약 `vea-sample-project-v1`)을 만들고 비어 있지 않은 폴더는 건드리지 않습니다. `vea diagnostics export`는 포함·제외 목록을 먼저 보여 주고 동의(`--yes` 또는 대화형 `y`)한 경우에만 로컬 ZIP(계약 `vea-diagnostics-bundle-v1`)을 만들며, 원본 미디어와 의뢰문은 항상, 전사문·자막은 기본으로 빼고, 사용자·호스트 이름과 절대 경로는 가리며, 기존 파일은 덮어쓰지 않고 네트워크를 쓰지 않습니다. 라이선스(계약 `vea-license-v1`)는 판매처가 Ed25519로 서명한 파일을 `vea license activate`로 이 컴퓨터에 인증하고, 이후 실행마다 로컬 파일만으로 서명·만료·포함 버전·기기·시계 되돌림을 다시 확인하므로 인증 뒤 오프라인에서 재실행됩니다. 공개 소스 빌드는 라이선스를 요구하지 않고 신뢰 키도 없습니다(`vea/distribution_build.py`, release 빌드가 교체). 결제·메일 발송은 `tools/license_store_simulator.py`(sandbox 전용)로 시험판 → 만료 → 구매 → 오프라인 재실행 흐름을 시뮬레이션하며, 실제 판매처 연동과 실기 설치는 체크리스트 8A로 검증 대기입니다.
- R5 편집 가능한 Premiere 인계(AMO-15): `vea premiere-handoff preview/approve/build/verify`를 추가했습니다. `approve`는 현재 러프컷·원본 요약·출력 오디오 선택·자막 해시·검사점을 `04_ROUGHCUT/premiere_handoff_plan.json`에 고정하고 공통 계약 `ApprovalRecord`와 프로젝트 원장을 씁니다. `build`는 현재 상태로 결속을 다시 계산해 바뀌었거나 변조됐으면(`APPROVAL_STALE`/`_TAMPERED`/`_NOT_ISSUED`) 아무것도 쓰지 않고, 통과하면 `06_HANDOFF/premiere/<승인 ID>/`에 XML, 컷 이후 시간축 SRT(원본 시간축 자막은 유지 구간으로 옮기고 컷에서 나눔), 원본↔출력 시간 대응표, 누락 미디어 보고서, 기대 검사값, 관측 양식을 한 번에 만듭니다. 기존 묶음은 덮어쓰지 않습니다. `verify`는 새 계약 `premiere-handoff-observation-v1`의 실기 관측 기록을 받아 첫·중간·마지막 컷과 지정 검사점의 영상·음성·자막 오차 1프레임 이하, 원본 오디오 트랙 순서·활성 상태, 음소거 범위를 대조해 `10_REPORTS/premiere_handoff_verification.json`에 환경·입력 식별자·기대값과 관측값·재현 절차·증거 링크와 함께 남깁니다. 실제 Premiere 대조는 체크리스트 5A로 검증 대기입니다.
- R4 클라이언트 프로필과 Recipe(AMO-14): 채널별 용어집, 오디오 트랙 선택 규칙, 무음 기준(`min_silence_gap_seconds`·`subtitle_tail_seconds`), 컷 앞뒤 기본 여백, Recipe 참조를 저장소 밖 프로필 저장소에 불변 버전(`<id>/v0001.json`, `content_hash`)으로 저장합니다. `vea client-profile create/update/clone/show/history/list/diff/status`로 저장·복제·버전·차이를 관리하고, `prepare --client-profile <id>[@버전]`은 선택한 버전을 `02_INSTRUCTIONS/client_profile.json`에 복사해 `request.json`이 해시로 가리키게 합니다. `roughcut`·`resume`·`transcribe`·`silence-split`은 이 프로젝트 스냅샷만 읽으므로 채널 A → B → A 전환 때 B 설정이 A로 새지 않고, 같은 입력·버전·설정이면 출력 구간과 순서가 같습니다. 트랙 규칙은 새 원본의 오디오 트랙 구성이 저장된 구성과 같을 때만 적용하고 다르면 다시 선택하도록 멈춥니다. 프로필 기본 여백은 명시 여백이 없는 유지 구간에만 적용하며 원본 범위·삭제 구간·컷 지점·이웃 유지 구간과 겹치지 않게 줄입니다.

## Unreleased — 2026-12-17

- R3 의뢰서와 자동 컷의 충돌 처리(AMO-13): 의뢰문의 명시적 보존(`보존`, `그대로`, `삭제하지 말고`, `컷 금지`, `preserve` 등, 구조화 의뢰문의 `preserve`)을 `instructions.json`과 `edit_map.json`에 `preserve=true`로 기록하고, `silence-split`은 보존 클립과 겹치는 무음 후보를 분할 목록에서 빼 `protected_candidates`로만 남깁니다. UXP 분할 계획도 보존 후보를 거부합니다. 유지·삭제가 함께 있는 지시, 유지/보존과 삭제의 겹침, 보존 구간 안의 컷 지점은 `conflict`로, 역전·범위 초과·겹침 구간과 함께 `prepare`에서 코드 2로 막아 일부 구간만으로 러프컷을 만들지 않습니다. 파서 버전을 올려 기존 해석 캐시를 다시 계산합니다.

## Unreleased — 2026-12-15

- 삽입된 Premiere TrackItem의 시작·끝을 TickTime tick 정수로 다시 읽는 `premiere-insert-readback.js`와 duration 적용 후 readback 헬퍼를 추가했습니다. 불일치는 `residual_mutation="present"`, 읽기 실패는 `"unknown"` 및 사용자 확인 필요로 fail-closed 보고하며, 합성 호스트 테스트를 추가했습니다. 실제 UXP Adapter 연결과 Windows·Premiere 실기 확인은 대기 중입니다(Issue #22, 위험 근거는 `docs/PREMIERE_INTEGRATION.md`).

## Unreleased — 2026-12-10

- 전사를 공통 계층과 backend 계층(`engine/src/vea/transcription_backends.py`, 첫 adapter는 faster-whisper)으로 나눴습니다. 출력은 이전과 바이트 단위로 같고, 청크 signature·전사 메타데이터에 backend와 버전을 기록하며, 이전 체크포인트는 faster-whisper 것으로 보고 다시 전사하지 않습니다. `transcribe`·`resume --transcribe`·`doctor`에 `--backend`가 생겼고 요청한 backend가 없으면 다른 backend로 바꾸지 않고 실패합니다(PCC-02, 실제 전사 확인은 MG-W1 대기).
- 공유 JS 삽입 흐름이 호스트 쓰기 실패 때 삽입 여부, 롤백 기록, 잔여 변경, 진단을 보고하고, 삽입이 확인됐거나 알 수 없는데 롤백·readback 기록이 없으면 `residual_mutation="unknown"`으로 보고합니다(fail-closed). 출처는 automation_VESupport PR #27의 같은 수정입니다.
- 호스트 Adapter용 범용 부품 `premiere-track-safety.js`, `premiere-preflight.js`, `premiere-project-items.js`, `premiere-mogrt-params.js`를 콘텐츠 전용 이름 없이 다시 작성했습니다. 트랙 잠금 상태를 읽지 못하면 쓰기를 거부합니다. 합성 객체 테스트만 있고 Premiere 실기 검증은 대기 중입니다.

## Unreleased — 2026-12-09

- 실행 프로필과 호스트 제약을 분리했습니다(`engine/config/constraints/macos-low-memory.toml`): 12 GiB 미만 Mac에서 `--profile production`이 더는 `large-v3`·beam 5·600초 청크로 되돌리지 않고, `validation` 프로필 청크를 60초로 고쳤으며, `vea config status --resolved [--json]`이 최종 전사 설정과 출처·장치·backend를 보여 줍니다.
- Windows 설치 스크립트(`engine/scripts/install-windows.ps1`)를 UTF-8 BOM으로 저장하고 마지막 점검을 ASCII 안전한 `vea doctor --json`으로 바꿨습니다(CP949 콘솔 출력 오류 방지, Video-Edit-Agent PR #2에서 이식). 인계 보고서(`10_REPORTS/codex_handoff.md`) 문구의 Codex·Notion 이름을 "담당 에이전트"·"작업 기록"으로 바꿨습니다. 파일 이름과 함수 이름은 그대로입니다.

## Unreleased — 2026-12-08

- 남은 개발 감사 결과와 처리 상태를 `docs/IMPLEMENTATION_STATUS.md`에, Windows + Premiere Pro 27.0 통합 실기 절차(자동/수동 단계, 기대 결과, 기록표)를 `docs/INTEGRATION_TEST_CHECKLIST.md`에 추가했습니다. 실기 결과는 아직 없습니다(검증 대기).
- Premiere Pro 27.0에 Razor·SRT 캡션 트랙 API가 없다는 조사 결과를 Premiere 통합 문서와 기능 지원표에 반영했습니다.

## Unreleased — 2026-11-24

- 공유 JS 삽입 흐름의 승인을 boolean에서 `ApprovalRecord`로 바꿨습니다. 승인은 `plan_id`, 대상 프로젝트·시퀀스, 입력 지문, 작업 내용 fingerprint에 결속되고 삽입 직전에 다시 대조합니다. 하나라도 바뀌면 재승인을 요구하고, 정규화 결속 값의 SHA-256 digest가 맞지 않는 기록은 거부합니다. Python `vea_contracts`와 JS가 같은 digest를 계산합니다.
- 승인 출처를 검증기 쪽 `ApprovalLedger`(발급한 `approval_id` 목록, 1회 사용)로 확인하고, 지문 계산 중 대상 전환과 영상 삽입 뒤 오디오 변경을 감지해 쓰기를 멈춥니다. 삽입 함수에는 검증한 대상을 넘기고 `approved_at`은 RFC 3339 date-time으로 검증합니다.
- 오디오 옵션을 진입 시 정규화·동결해 Preflight·작업 지문·쓰기에 같은 사본을 쓰고, 원본이 바뀌면 오디오 쓰기를 멈춥니다. `approved_at` 범위를 0001-01-01~9999-12-31로 통일하고 스키마·JS·Python이 공용 벡터(`contracts/examples/approved-at-date-time-vectors.json`)를 함께 검사합니다.
- `runInsertionFlow`가 진입 시 모든 호출 입력을 deep freeze한 실행 계획으로 만들고 Preflight·승인 결속·작업 지문·쓰기가 그 계획만 읽게 했습니다. 삽입 필드와 겹치는 `preflightConfig` 키는 `PREFLIGHT_CONFIG_CONFLICT`로 거부합니다.

- 자막 수 불일치로 재분석이 보류되면 `--overwrite` 안내 전에 기존 계획과 manifest의 분석 상태를 보류로 갱신하며, UXP는 저장 대화상자가 닫힌 뒤 Save As 직전에 계획을 다시 확인합니다. 큰 JSON 정수 검증의 OverflowError도 수정했습니다.

- Smart Silence 검수 누락 시 기존 계획·manifest·checkpoint를 보류하고 UXP 적용 직전에 계획을 재확인합니다. 검수 후 `silence-split --overwrite` 재실행이 필요합니다.
- Premiere 증빙 소비 경로의 검증을 통일하고 정수값 JSON 숫자·해시 길이 검증을 스키마와 일치시켰습니다. 기존 숫자 문자열과 숫자형 길이의 이행 절차는 `docs/PREMIERE_EVIDENCE_MIGRATION.md`를 따릅니다.

- `prepare`의 VFR 안내 문구를 실제 `cfr-proxy`/`prepare` 옵션과 proxy 파일명에 맞추고, 문구 속 명령을 실제 파서로 검사하는 테스트를 추가했습니다.
- `silence-split`은 사람 검수본(`07_TRANSCRIPTS/transcript_reviewed.srt`)이 없으면 검수 전 자막으로 진행하지 않고 needs_review와 종료 코드 2로 멈춥니다. 검수 전 자막은 `--input-srt`로 직접 지정할 때만 씁니다.
- `premiere_subtitle_verification.json` 스키마(`contracts/schemas/premiere-subtitle-verification-v1.schema.json`)와 예시, 표준 라이브러리 검증 함수를 추가하고 패키지 검사가 이 검증을 쓰게 했습니다.
- 기존 VEA Python 엔진, `vea` CLI, Workspace Resolver, config와 회귀 테스트를 clean-history 브랜치에 이전했습니다.
- Smart Silence 검토용 Premiere UXP 패널과 Node.js 순수 로직 테스트를 이전했습니다.
- automation_VESupport의 Timeline Plan, Recipe, 이미지·자막·무음 planner, 안전 편집 primitive와 legacy fixture를 범용화해 이전했습니다.
- 초 단위 legacy edit plan을 정수 프레임 기반 공통 EditPlan으로 바꾸는 명시적 adapter를 추가했습니다. 프레임 정렬 오류와 미지원 action은 추측하거나 반올림하지 않고 차단합니다.
- Premiere 실행 공통 계약에 Preflight, Dry-run, 명시적 approval gate, error sanitization과 project cache 모듈을 추가했습니다.
- common/OS/profile/local/project/explicit/task 설정 병합, development/lightweight/production/validation 프로필 및 CLI `--profile`을 추가했습니다.
- macOS/Windows 설치 스크립트를 경량 기본 설치로 바꾸고 Whisper CPU/CUDA 의존성을 명시적으로 선택하게 했습니다.
- 개인 Persona 필드와 사용자 Workspace 식별자를 범용화하고 개인 제작 이미지·음원·MOGRT·콘텐츠 DB·Adobe SDK는 공개 저장소에서 제외했습니다.
- 대상 템플릿 정책을 유지하고 한국어 마이그레이션·보안·플랫폼·호스트 검증 문서를 갱신했습니다.
