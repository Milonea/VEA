# Premiere Integration 안내

## 통합 목표

Premiere adapter는 공통 Edit Plan과 Capability를 받아 Preflight를 수행하고, 충돌·잠금 트랙·누락 자산을 보고한 다음 편집 가능한 별도 시퀀스에서만 변경하도록 설계합니다. 실행 전 preview와 사용자 승인, 실행 후 결과 진단이 필수입니다.

기존 UXP와 레거시 JSX는 공통 데이터 검증 계층을 공유하되 호스트 API와 실제 지원 기능을 분리해 기록합니다. CEP와 After Effects 모듈은 지원 가치·라이선스·호스트 호환성을 확인하기 전까지 별도 어댑터 후보입니다.

## 현재 구현 상태

VEA Smart Silence 검토 UXP 패널, host-independent `runInsertionFlow`, 오류 경로 정리기와 프로젝트별 미디어 캐시가 이전되었습니다. VESupport의 고정 콘텐츠 버튼·DB·MOGRT 조작 UI는 콘텐츠 종속성이 있어 제외했습니다. 범용 Recipe planner는 이전했지만 초 단위 legacy plan과 공통 정수 프레임 Schema 연결 작업이 남아 있습니다.

UXP 패널의 정적 로직과 Premiere 공유 모듈은 Node.js 단위 테스트를 통과시킵니다. 실제 Premiere UXP 설치·Persistent Token·Razor 기반 분할·XML import·오디오/자막 싱크는 현재 대상 브랜치에서 다시 확인하지 않았으므로 `PENDING_HOST_VALIDATION`입니다. 원본 VEA 패널 문서에는 Premiere Beta 실험 기록이 있으나, 이를 이번 마이그레이션의 호스트 검증 완료로 계산하지 않습니다.

편집기 테스트에는 합성 미디어나 재배포 권한이 있는 자산만 사용합니다. 사용자의 외부 이미지·음원·MOGRT는 로컬 Workspace에 남기고 저장소에는 포함하지 않습니다.

## 향후 Capability 예시

`timeline.inspect`, `timeline.clone`, `timeline.insert_media`, `timeline.insert_mogrt`, `timeline.insert_audio`, `timeline.split_at_frame`, `project.import_xml`, `asset.persistent_access` 등 기능별로 지원 여부와 최소 호스트 버전을 명시합니다. 패널은 capability를 확인하지 않은 Action을 노출하지 않습니다.

## Premiere Pro 27.0 기준 자동/수동 경계

27.0 UXP에는 시간 지정 분할(Razor) API와 SRT로 캡션 트랙을 만드는 API가 없습니다. 패널은 Razor를 런타임에 검사해 없으면 마커만 넣은 REVIEW 사본을 만들고, 분할과 캡션 배치는 편집자가 수동으로 합니다. 프로젝트 생성과 XML 가져오기는 UXP 문서상 가능하지만 실기 확인 전이라 자동화하지 않았습니다. 실기 절차는 [통합 실기 테스트 체크리스트](INTEGRATION_TEST_CHECKLIST.md)에 있습니다.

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

## 실제 Host Adapter 설계 위험 근거

이 절은 실제 host adapter([TODO](../TODO.md#구현-남음), 검증 대기)를 구현하기 전에 지켜야 할 설계 조건입니다. 출처는 이전 저장소의 UXP adapter 설계 검토 문서이며, 콘텐츠 전용 액션·자산·템플릿 이름은 빼고 일반 규칙만 옮겼습니다. 아래 내용은 공개 API 문서와 정적 코드 검토에 근거한 설계 판단이고, Premiere 실기에서 확인한 사실이 아닙니다. 실제 adapter는 아직 없습니다.

위험의 중심은 삽입 API가 없다는 점이 아니라 식별·시간·상태·승인·복구의 의미가 정해지지 않았다는 점입니다.

### 1. 논리 sequence ID와 호스트 시퀀스 결속

Recipe와 Timeline Plan은 문자열 `sequence_id` 하나로 대상 시퀀스를 가리킵니다. UXP는 읽기 전용 `Project.guid`와 `Sequence.guid`를 제공하지만, 논리 ID를 실제 호스트 시퀀스와 묶는 규칙은 아직 없습니다. 활성 프로젝트나 활성 시퀀스를 그대로 쓰면 편집자가 다른 시퀀스를 열어 둔 상태에서 계획이 엉뚱한 곳에 적용됩니다.

- Preview 단계에서 프로젝트 GUID와 시퀀스 GUID를 읽어 계획과 함께 결속합니다. 공통 계약의 `ApprovalBinding`(`project_id`, `sequence_id`, 입력·작업 fingerprint)이 이 결속을 담습니다.
- 승인 시점과 실행 직전에 프로젝트, 시퀀스, 원본 fingerprint 중 하나라도 다르면 거부합니다.
- 시퀀스 이름은 식별자로 쓰지 않습니다. 이름은 중복되거나 바뀔 수 있습니다.
- 논리 자산 ID → 승인된 경로 → 호스트 `ProjectItem` ID 대응도 같은 방식으로 명시하고, 없거나 바뀐 대응은 거부합니다.

### 2. 초 단위 시간과 TickTime 정렬 규칙

공통 계약은 정수 프레임(`start_frame`, `duration_frames`)과 유리수 `frame_rate`를 쓰지만, 이전된 legacy Recipe/Plan은 초 단위 실수를 씁니다. Premiere 편집은 `TickTime`으로 이뤄집니다. 변환 함수(`TickTime.createWithSeconds`, 시퀀스 timebase)는 있지만 반올림·정렬 정책은 정해져 있지 않습니다.

- 시간 단위를 Schema 메타데이터로 명시합니다. 단위를 모르면 실행하지 않습니다.
- 초를 쓰는 입력은 대상 시퀀스 프레임 경계로 정렬하는 규칙(반올림 방향 포함)을 선언하고, 그 규칙으로만 `TickTime`을 만듭니다.
- 실행 뒤 실제 시작·끝을 읽어 선언한 tick/프레임 허용 오차 안에서 기대값과 비교합니다.
- 계획에 있는 source in/out(cue)을 처리하지 못하면 조용히 버리지 않고 거부합니다.

### 3. 트랙 잠금 상태 getter 부재

공식 `VideoTrack`·`AudioTrack` 참조 문서에는 잠금 변경 이벤트(`EVENT_TRACK_LOCK_CHANGED`)만 있고 잠금 상태를 읽는 getter가 없습니다. 이전 코드의 잠금 확인 helper는 문서에 없는 속성 이름을 차례로 시도하고, 아무것도 없으면 "잠기지 않음"을 돌려줬습니다. 이 동작은 fail-open입니다.

- 원칙: **잠금 상태를 읽지 못하면 쓰기를 거부합니다.** 상태를 모르는 트랙은 잠긴 트랙과 같게 다룹니다.
- 이벤트 구독만으로는 현재 상태 스냅샷이 되지 않습니다. 구독 전의 상태를 알 수 없기 때문입니다.
- getter가 문서에 없다는 것은 문서 수준의 공백이며, 미공개 API나 이후 버전의 API가 없다는 증거는 아닙니다. 대상 Premiere 버전에서 지원되는 getter를 실기로 확인하기 전까지는 위 원칙을 유지합니다.
- 계획 안의 겹침 검사와 호출자가 넘긴 잠금 목록만으로는 부족합니다. 호스트 트랙의 기존 클립 점유와 잠금 상태를 함께 읽어야 합니다.

### 4. Preview와 삽입 사이 재검증

Preflight와 삽입은 별개의 호출이라 그 사이에 편집자가 타임라인을 바꿀 수 있습니다. 또한 기존 버튼 방식 삽입은 "요청한 번호부터 처음 비어 있는 트랙"을 고르므로, 정확한 시퀀스·트랙·시작 시간을 지정한 계획과 의미가 다릅니다.

- Preview는 읽기 전용입니다. 시퀀스 복제, 자산 가져오기, 재생 헤드 이동, 트랙 추가, 타임라인 변경을 하지 않습니다. 복제가 필요하면 그것도 프로젝트 변경이므로 승인 뒤에 합니다.
- 승인은 Preview가 돌려준 계획 fingerprint, 프로젝트·시퀀스 GUID, 원본 fingerprint에 묶입니다. 하나라도 바뀌면 새 승인이 필요합니다.
- 변경 직전에, 지원되는 경우 `Project.lockedAccess` 같은 호스트 보호 아래에서 정확한 대상 범위(트랙 잠금, 점유, 자산 대응)를 다시 확인합니다.
- 요청한 트랙을 그대로 씁니다. 안전하지 않으면 다른 트랙으로 옮기지 않고 조정안과 함께 거부합니다. 점유된 범위를 덮어쓰거나 뒤로 밀지 않습니다.
- 상태 읽기가 실패하면 빈 트랙이나 잠기지 않은 트랙으로 간주하지 않고 `blocked`를 돌려줍니다.

### 5. 롤백을 약속하지 않음

Premiere의 undoable transaction은 작업 하나의 경계일 뿐, 여러 호스트 호출로 이뤄진 작업 전체를 되돌릴 수 있다는 보장이 아닙니다. 삽입 뒤 길이 조정처럼 후속 호출이 따로 있는 경우 더욱 그렇습니다.

- 작업마다 실제 `ProjectItem` ID, 트랙 번호, 시작·끝, 결과 시퀀스 GUID를 읽어 승인된 계획과 비교합니다.
- 불일치나 readback 실패가 나면 이후 작업을 멈추고 부분 결과를 돌려줍니다. 남은 변경은 `residual_mutation: present | none | unknown`으로 보고하고, 확인할 수 없으면 `unknown`입니다.
- 자동 정리나 롤백 성공은 호스트 증거로 증명되기 전까지 주장하지 않습니다. 롤백 상태 기본값은 `unavailable`입니다.
- 원본 시퀀스 변경 수와 별개로, 복제 시퀀스 생성이나 자산 가져오기 같은 프로젝트 수준 변경도 결과에 따로 적습니다.

공유 모듈의 `premiere-insert-readback.js`는 삽입된 TrackItem의 시작·끝을 TickTime tick 정수로 다시 읽어 예상 범위와 비교합니다. `applyDurationAfterInsert`는 주입된 duration writer가 반환하거나 실패한 뒤에도 readback을 수행합니다. 오차가 허용 범위를 넘으면 `residual_mutation: "present"`, readback을 할 수 없으면 `"unknown"`과 사용자 확인 필요를 보고합니다. 이 헬퍼는 아직 실제 UXP Adapter에 연결되지 않았고, 합성 호스트에서만 검증했습니다.

### 첫 구현 범위 제안과 검증 대기

첫 수직 구현은 알려진 이미지 자산 하나를 지정한 트랙·시작·길이에 넣는 `insert_media` 작업 하나로 제한하고, 편집자가 승인한 일회용 프로젝트 사본과 전용 테스트 시퀀스에서만 실행하는 것을 제안합니다. 오디오, 자막, 텍스트 설정, MOGRT, cue trim, 자동 트랙 선택, 다단계 계획은 각자의 계약이 생길 때까지 capability로 차단합니다.

이 조건들은 host adapter 구현과 함께 검증 대기입니다. 잠금 상태 readback 가능 여부, TickTime 정렬 결과, `getStartTime`/`getEndTime`의 tick 반환 형식, duration transaction 뒤 실제 timeline readback 동작은 Windows·Premiere 실기에서 확인한 뒤에 완료로 기록합니다. 관련 위험 근거는 이 절과 [공유 모듈 안내](../integrations/premiere/shared/README.md)에 연결했습니다.

참고한 공식 API 문서: [Project](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/project), [Sequence](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/sequence), [ProjectItem](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/projectitem), [TickTime](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/ticktime), [VideoTrack](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/videotrack), [AudioTrack](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/audiotrack), [SequenceEditor](https://developer.adobe.com/premiere-pro/uxp/ppro-reference/classes/sequenceeditor).

설치 경로와 실제 검증 순서는 [Windows 호스트 체크리스트](WINDOWS_HOST_VALIDATION_CHECKLIST.md)에 기록합니다.
