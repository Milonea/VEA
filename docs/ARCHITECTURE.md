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
| 공유 JS 삽입 흐름 | Preflight 후 `ApprovalRecord`의 결속 값을 적용 직전 라이브 상태와 대조, dry-run 경로 | boolean 승인은 받지 않습니다. 결속 값이 하나라도 다르거나 기록이 변조되면 삽입 함수를 호출하지 않고 재승인을 요구합니다. |

**공유 JS 삽입 승인 결속:** `runInsertionFlow`는 Preflight 통과 뒤 다음 네 요소로 `ApprovalBinding`을 다시 계산합니다.

| 요소 | 계산 출처 |
| --- | --- |
| `plan_id` | 호출자가 넘긴 `planId` |
| 대상 프로젝트·시퀀스 | `premiere.getActiveTarget()`의 `project_id`, `sequence_id` |
| 입력 지문 | `paths.fingerprintInput()`이 돌려준 영상(과 오디오) 파일의 `sha256:` 지문을 정규화해 다시 해시한 값 |
| 작업 내용 fingerprint | 자산 경로·종류, 길이, 트랙, 오디오 설정, Preflight 설정을 정규화해 해시한 값 |

승인 전 호출은 `awaiting_approval`과 함께 `approval_request`(결속 값과 `binding_digest`)를 돌려줍니다. 사용자가 승인하면 UI가 `createApprovalRecord`로 기록을 만들고, 적용 호출은 그 기록을 `approvalRecord`로 넘깁니다. `binding_digest`는 결속 값의 정규화 JSON(키 정렬, 공백 없음, UTF-8)에 대한 SHA-256이며 Python `vea_contracts`와 JS가 같은 값을 계산합니다. 판정은 다음과 같습니다.

- 그대로이면 `APPROVAL_VERIFIED` 후 삽입합니다.
- 결속 값이 바뀌면 `APPROVAL_STALE`, 상태 `awaiting_approval`, `reapproval_required: true`와 바뀐 요소(`plan_id`, `target`, `input_fingerprint`, `operation_fingerprint`)를 보고합니다.
- 기록의 digest가 자기 결속 값과 맞지 않으면 `APPROVAL_RECORD_TAMPERED`, 형식이 다르면 `APPROVAL_RECORD_INVALID`이며 상태는 `failed`입니다.
- 결속에 필요한 adapter나 `planId`가 없으면 `APPROVAL_BINDING_UNAVAILABLE`로 멈춥니다. boolean `approval: true`는 `APPROVAL_BINDING_REQUIRED`로 승인 대기에 머뭅니다.

digest는 변조·불일치 감지용이며 서명이 아닙니다. 기록을 쓸 수 있는 주체는 맞는 digest도 계산할 수 있으므로 기록은 승인 UI에서만 만듭니다. 실제 UXP adapter 연결과 호스트 검증은 남아 있습니다. 충돌 정책 기본 `block`, 원본 수정·자동 삭제 금지는 계약의 경계입니다. 부분 성공·중단·실패와 완전 성공은 구분해 보고합니다.

## 저장소와 Workspace

소스와 개발 가상환경은 각 컴퓨터의 내장 저장장치에 둡니다. 영상 원본·프로젝트·산출물은 외장 SSD 또는 사용자가 지정한 Workspace에 둡니다. 공유 저장소에는 개인 영상 데이터를 넣지 않습니다. 자세한 설정은 [크로스플랫폼 개발 안내](CROSS_PLATFORM_DEVELOPMENT.md)와 [외부 Workspace 안내](EXTERNAL_WORKSPACE.md)를 기준으로 합니다.
