# Premiere 공통 모듈

`error-sanitizer.js`, `host-operation-contract.js`, `project-item-cache.js`는 Premiere UXP 실행기에서 분리된 공통 안전 모듈입니다. 호스트 API는 인자로 주입하므로 Node.js에서 계약 검증을 수행할 수 있습니다.

`runInsertionFlow`는 외부 Workspace 선택, 자산 해석, Preflight, Dry-run, 승인된 삽입, 부분 성공 보고 순서를 강제합니다. Dry-run도 `planId`, 활성 대상, 입력 SHA-256을 읽어 승인 요청을 만들며 결속을 만들 수 없으면 fail-closed 합니다. Dry-run이 반환한 결속을 승인한 뒤 apply가 같은 계획을 다시 계산해 일치 여부를 확인합니다. Preflight가 명시적으로 통과하지 않거나 Dry-run이면 Premiere 삽입 함수를 호출하지 않습니다.

승인은 boolean이 아니라 `approval-binding.js`의 `ApprovalLedger`가 발급한 `ApprovalRecord`입니다. 흐름은 쓰기 직전에 `planId`, `premiere.getActiveTarget()`(지문 계산 전후 두 번), `paths.fingerprintInput()`, 작업 인자로 결속 값을 다시 계산하고, 원장의 `verify`로 형식·digest·발급 여부·조건을 대조합니다. 삽입 함수는 검증한 경로와 `{ target }`을 받고, 오디오는 결속 때 검증한 경로를 쓰기 직전에 다시 대조합니다. 자세한 경계는 [ARCHITECTURE.md](../../../docs/ARCHITECTURE.md#실행-안전-흐름)를 봅니다. 이 모듈만으로 UXP 설치 또는 Premiere 호스트 지원이 완료되는 것은 아닙니다.

삽입 함수가 실패하면 결과에 `inserted`(true, false, 알 수 없으면 null), `rollback`, `residual_mutation`, `source_mutations`, `user_action_required`, 정제된 `diagnostic`을 담습니다. 삽입이 확인됐거나 삽입 여부를 알 수 없는데 롤백·readback 기록(`unavailable`, `failed`, `completed`)이 없으면 `residual_mutation`은 `"unknown"`입니다. 기본값 `not_needed`/`none`은 삽입 뒤에는 증거로 쓰지 않습니다. 삽입이 확인됐거나 알 수 없을 때 `"none"`은 롤백이 `completed`이거나 타임라인 readback이 `readback: "absent"`로 부재를 확인한 경우에만 받아들이고, 근거 없는 `"none"`은 `"unknown"`과 `user_action_required: true`로 바꿉니다. 호스트가 `inserted: false`를 명시할 때만 기록 없이 `"none"`을 보고합니다.

호스트 Adapter용 범용 부품:

- `premiere-track-safety.js`: 트랙 범위 검사, 충돌 검사, 프레임 오프셋, 쓸 수 있는 트랙 선택. 잠금 상태는 `locked`, `unlocked`, `unknown` 중 하나이고 `trackIsLocked`는 읽지 못하면 `null`을 돌려줍니다. `unknown`인 트랙에는 쓰지 않습니다. 시간 값을 읽지 못한 클립은 요청 범위 전체와 겹친 것으로 봅니다.
- `premiere-preflight.js`: 일반 범위 목록(`name`, `kind`, `trackIndex`, `durationSeconds`, `startOffsetFrames`)을 받아 `runInsertionFlow`가 받는 Preflight 응답을 만듭니다. 같은 계획 안의 범위끼리 트랙 구간을 나눠 쓰지 않습니다.
- `premiere-project-items.js`: 미디어 경로로 project item을 찾고, 없을 때만 루트 Bin으로 가져옵니다. 캐시 항목은 경로를 다시 읽어 맞을 때만 씁니다. 오류 메시지에는 경로를 넣지 않습니다.
- `premiere-mogrt-params.js`: 호출자가 준 표시 이름이나 정확한 (paramIndex, componentParamCount)로 MOGRT 파라미터를 찾아 쓰고 다시 읽어 확인합니다. 찾지 못했거나 여러 개가 맞으면 기본적으로 아무것도 쓰지 않습니다. 시간 변화 해제와 값 쓰기는 별도 트랜잭션이므로, 값 쓰기가 거부되거나 실패하면 오류 `details`에 남은 변경(`time_varying_changed`), `residual_mutation`, `user_action_required`를 보고합니다.
- `premiere-insert-readback.js`: 삽입된 TrackItem의 시작·끝을 TickTime 정수 tick으로 다시 읽어 요청 범위와 비교합니다. 허용 오차는 호출자가 tick 단위로 지정하며 기본값은 0입니다. `applyDurationAfterInsert`는 주입된 duration writer 뒤에 같은 readback을 수행하고, 불일치는 `residual_mutation: "present"`, 읽기 실패는 `"unknown"`과 `user_action_required: true`로 반환하는 오류를 던집니다. 두 함수는 `host-operation-contract.js`에서도 export하며 실제 호스트 Adapter에 연결되지는 않았습니다. [위험 근거(#18)](../../../docs/PREMIERE_INTEGRATION.md#5-롤백을-약속하지-않음)

이 부품들은 Premiere UXP 객체를 인자로 받는 순수 로직이고 합성 객체로만 테스트했습니다. 실제 Premiere에서의 동작은 Windows·Premiere 실기 검증이 필요합니다.

개인 콘텐츠 설정, 사용자 자산, MOGRT 파일, Adobe SDK와 실제 편집기 UI는 이 공유 폴더에 포함하지 않습니다. 로컬 제작 이미지를 포함해 Workspace 외부 자산은 사용자 시스템에 보관합니다.
