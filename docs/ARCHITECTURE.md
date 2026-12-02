# 아키텍처

## 설계 상태

공통 계약, Python 미디어 엔진, Smart Silence UXP 패널, JavaScript 편집 계획기와 Premiere 공통 안전 모듈이 이전되었습니다. 계약과 계획 검증은 자동 테스트 대상이며, Premiere API 실행 및 cross-platform 미디어 작업은 실제 호스트 검증 전까지 완료로 간주하지 않습니다.

```mermaid
flowchart TD
  A[Workspace 입력과 자산] --> B[공통 계약과 Schema 검증]
  B --> C[Edit Plan과 Preflight]
  C --> D[Media Engine]
  D --> E[편집기 Adapter와 승인 실행]
```

## 경계

| 계층 | 입력과 출력 | 주요 책임 |
| --- | --- | --- |
| Contracts | JSON 문서 ↔ 버전이 지정된 Schema | 프레임 시간, 자산 ID, 실행 상태, Extension과 Agent 전달 형식; 구현 |
| Workspace | Workspace ID + 상대 경로 ↔ 로컬 마운트 | 경로 재연결, Unicode 정규화, 외부 Workspace 확인; 코드 구현·실제 교차 검증 대기 |
| Media Engine | 미디어와 프로젝트 Manifest ↔ Transcript/Timeline/Plan | FFprobe, FFmpeg, 전사, 자막, 체크포인트와 검증; 코드 이전·단위 테스트 |
| Editor Adapter | Edit Plan + Capability ↔ 실행 결과 | Smart Silence UXP 및 Preflight/승인 공통 계약; host adapter/실제 Premiere 검증 대기 |
| Extensions | 선언형 Manifest/Schema/Recipe ↔ 등록된 Action | 공통 Schema 및 기존 planner 이전; 부분 frame adapter 구현, Extension loader 미구현 |

## 공통 시간 규격

- 편집 위치와 길이는 정수 프레임으로 기록합니다.
- 프레임레이트는 `{ numerator, denominator }` 유리수로 기록합니다. `29.97` 같은 소수만으로 타임라인을 계산하지 않습니다.
- Drop-frame 여부는 명시적 boolean이며 표시용 Timecode는 `:`와 `;`를 구분합니다.
- 원본 시간과 타임라인 시간의 변환은 별도 mapping/metadata로 기록합니다. VFR 원본을 단순 CFR로 가정하지 않습니다.

## 실행 안전 흐름

```text
입력 검증 → 자산 해석 → Edit Plan → Preflight → 미리보기 → 사용자 승인 → 복제본에서 실행 → 결과 검증 → 보고서/체크포인트
```

현재 구현의 게이트는 다음처럼 구분합니다.

| 계층 | 현재 조건 | 의미 |
| --- | --- | --- |
| Python 엔진 | 코드 2 `needs_review` | 검증·입력 보류이며 승인 토큰이 아닙니다. argparse 오류도 코드 2이므로 stderr를 구분합니다. |
| Smart Silence UXP | 검수본·준비 완료 상태 검사, 적용 시작 및 Save As 직전 계획 재확인, 사용자 버튼·저장 대화상자 | 기준 프로젝트·시퀀스를 확인하고 새 REVIEW 사본으로 저장합니다. |
| 공유 JS 삽입 흐름 | Preflight 후 검증기 쪽 `ApprovalLedger`가 발급한 `ApprovalRecord`를 쓰기 직전 라이브 상태와 대조, dry-run 경로 | boolean 승인은 받지 않습니다. 아래 판정이 `APPROVAL_VERIFIED`가 아니면 영상 삽입 함수를 호출하지 않습니다. |

**공유 JS 삽입 승인 결속:** `runInsertionFlow`는 Preflight 통과 뒤 다음 네 요소로 `ApprovalBinding`을 다시 계산합니다.

| 요소 | 계산 출처 |
| --- | --- |
| `plan_id` | 호출자가 넘긴 `planId` |
| 대상 프로젝트·시퀀스 | `premiere.getActiveTarget()`의 `project_id`, `sequence_id` |
| 입력 지문 | `paths.fingerprintInput()`이 돌려준 영상(과 오디오) 파일의 `sha256:` 지문을 정규화해 다시 해시한 값 |
| 작업 내용 fingerprint | 자산 경로·종류, 길이, 트랙, 오디오 설정, Preflight 설정을 정규화해 해시한 값 |

대상은 지문 계산 전과 후에 두 번 읽습니다. 두 값이 다르면 결속 값을 만들지 않고 멈춥니다(아래 "기록 판정 전에 흐름 자체가 멈추는 경우" 참고).

**발급과 출처.** 승인 전 호출은 `awaiting_approval`과 함께 `approval_request`(결속 값과 `binding_digest`)를 돌려줍니다. 사용자가 승인 버튼을 누르면 신뢰된 승인 UI가 `ApprovalLedger.issue(binding)`로 기록을 발급합니다. 원장은 검증기 쪽 메모리에 `approval_id → binding_digest` 목록을 두고, 적용 호출은 그 기록을 `approvalRecord`로, 같은 원장을 `approvalLedger`로 넘깁니다. `binding_digest`는 결속 값의 정규화 JSON(키 정렬, 공백 없음, UTF-8)에 대한 SHA-256이며 Python `vea_contracts`와 JS가 같은 값을 계산합니다. `approved_at`은 0001-01-01부터 9999-12-31까지의 RFC 3339 date-time(대문자 `T`·`Z`, 실제 달력 날짜, 윤초 제외)이어야 하며, 스키마·JS·Python이 공용 벡터 [`contracts/examples/approved-at-date-time-vectors.json`](../contracts/examples/approved-at-date-time-vectors.json)으로 같은 판정을 검사합니다.

**판정 순서.** `ApprovalLedger.verify`는 위에서부터 처음 걸리는 조건 하나로 판정합니다. 성공하면 그 `approval_id`를 소진하므로 같은 기록은 한 번만 쓸 수 있습니다. 성공 외에는 모두 `reapproval_required: true`이며 영상 삽입은 0회입니다.

| 조건 | 코드 | 상태 |
| --- | --- | --- |
| 이미 성공에 쓴 `approval_id` | `APPROVAL_ALREADY_USED` | `failed` |
| 객체가 아님, 알 수 없는 필드, `schema_version` 불일치, `approval_id`·결속 값·digest 형식 오류, `approved_at`이 RFC 3339가 아님 | `APPROVAL_RECORD_INVALID` | `failed` |
| digest가 기록 자신의 결속 값과 맞지 않음 | `APPROVAL_RECORD_TAMPERED` | `failed` |
| 원장에 없는 `approval_id`, 또는 원장이 그 id로 발급한 digest와 다름 | `APPROVAL_NOT_ISSUED` | `failed` |
| 결속 값 중 `plan_id`, `target`(프로젝트·시퀀스), `input_fingerprint`, `operation_fingerprint`가 다름 | `APPROVAL_STALE`(바뀐 요소를 `changed_fields`로 보고) | `awaiting_approval` |
| 모두 통과 | `APPROVAL_VERIFIED` | 삽입 진행 |

**실행 계획.** `runInsertionFlow`는 진입하자마자 모든 호출 입력(자산 경로·종류, 길이, 영상 트랙, 오디오 옵션, `preflightConfig`, `planId`, 승인 기록, dry-run 여부)을 한 번 정규화하고 deep freeze한 실행 계획 객체(`createExecutionPlan`)를 만듭니다. Preflight 인자, 승인 결속, 작업 fingerprint, 영상·오디오 쓰기는 이 객체만 읽습니다. Preflight 어댑터에는 계획의 복사본을 넘기므로 어댑터가 인자를 바꿔도 계획은 그대로입니다. `preflightConfig`에 삽입 필드(`feature`, `assetKind`, `assetPath`, `durationSeconds`, `videoTrackIndex`, `audio`, `planId`, `target`, `dryRun`과 그 snake_case 표기 등)가 있으면 덮어쓰지 않고, 어떤 어댑터도 호출하기 전에 `execution_plan` 단계 `PREFLIGHT_CONFIG_CONFLICT`(`failed`)로 거부합니다. 형식이 맞지 않는 입력(배열 `preflightConfig`, 객체가 아닌 `audio` 등)은 `EXECUTION_PLAN_INVALID`입니다.

기록 판정 전에 흐름 자체가 멈추는 경우는 다음과 같습니다.

- 기록은 있는데 `approvalLedger`가 없으면 기록 내용과 상관없이 `APPROVAL_PROVENANCE_UNAVAILABLE`, `failed`, `reapproval_required: true`입니다.
- 기록이 없으면 `APPROVAL_REQUIRED`, boolean `approval: true`만 넘기면 `APPROVAL_BINDING_REQUIRED`이며 둘 다 `awaiting_approval`입니다.
- 지문 계산 중 대상이 바뀌면 `APPROVAL_STALE`(`changed_fields: ["target"]`), `awaiting_approval`, `reapproval_required: true`입니다.
- `planId`, `getActiveTarget`, `fingerprintInput`이 없거나 지문이 `sha256:` 형식이 아니면 `APPROVAL_BINDING_UNAVAILABLE`, 대상 ID가 빈 문자열이면 `APPROVAL_BINDING_INVALID`이며 둘 다 `failed`입니다. Dry-run은 이때도 계속하고 `approval_request`를 `null`로 둡니다.

**쓰기에 쓰는 값.** 영상 삽입 함수는 검증한 자산 경로와 마지막 인자 `{ target }`(검증한 프로젝트·시퀀스)을 받습니다. 오디오는 결속 계산 때 해석하고 지문을 구한 경로를 그대로 쓰며, 영상 삽입 뒤에 다시 해석하지 않습니다. 영상 트랙·길이와 오디오 트랙·시작 오프셋은 실행 계획의 값입니다. 오디오 쓰기 직전에는 대상을 다시 읽고, 그 오디오 파일의 지문을 다시 계산하고, 호출자의 원본 인자(최상위 필드, `audio`, `preflightConfig`)를 다시 정규화한 결과가 실행 계획과 달라졌는지 확인합니다. 하나라도 다르면 오디오를 쓰지 않고 `partial`, `reapproval_required: true`, 오디오 단계 `APPROVAL_STALE`(`target`, `input_fingerprint`, 호출 인자 변경은 `operation_fingerprint`)을 보고합니다. 이미 들어간 영상은 되돌리지 않습니다. 결속 때 오디오 경로를 찾지 못했으면 기존처럼 `AUDIO_MISSING`, `partial`입니다. Host adapter는 넘겨받은 `target`에만 써야 합니다.

**출처 방식의 한계.** digest만으로는 기록의 일관성만 알 수 있으므로, 출처는 검증기 쪽 `approval_id` 목록으로 확인합니다. 원장은 프로세스 메모리에만 있어 패널을 다시 열면 비워지고, 그 전에 받은 승인은 다시 받아야 합니다. 원장 객체에 접근할 수 있는 같은 프로세스의 코드는 기록을 발급할 수 있으므로, 원장은 승인 버튼 처리기와 삽입 흐름 사이에서만 공유합니다. Python `verify_approval_record`는 같은 판정을 위해 `issued_approvals`(`approval_id → binding_digest`)를 인자로 받지만, 한 번만 쓰도록 소진하는 처리는 호출자 몫입니다. 실제 UXP adapter 연결과 호스트 검증은 남아 있습니다. 충돌 정책 기본 `block`, 원본 수정·자동 삭제 금지는 계약의 경계입니다. 부분 성공·중단·실패와 완전 성공은 구분해 보고합니다.

## 저장소와 Workspace

소스와 개발 가상환경은 각 컴퓨터의 내장 저장장치에 둡니다. 영상 원본·프로젝트·산출물은 외장 SSD 또는 사용자가 지정한 Workspace에 둡니다. 공유 저장소에는 개인 영상 데이터를 넣지 않습니다. 자세한 설정은 [크로스플랫폼 개발 안내](CROSS_PLATFORM_DEVELOPMENT.md)와 [외부 Workspace 안내](EXTERNAL_WORKSPACE.md)를 기준으로 합니다.
