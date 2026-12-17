# 편집 가능한 Premiere 인계 (R5)

승인된 계획 하나에서 Premiere XML, 컷 이후 시간축의 SRT, 원본↔출력 시간 대응표, 누락 미디어 보고서를 함께 만들고, 실제 Premiere에서 가져온 결과를 프레임 단위로 대조하는 절차입니다.

- [관측 기록 정식 스키마](../contracts/schemas/premiere-handoff-observation-v1.schema.json)
- [관측 기록 예시](../contracts/examples/premiere-handoff-observation-v1.json): 자리표시 값입니다. 실제 기록은 인계 묶음의 `observation_template.json`을 복사해 채웁니다.
- 엔진 구현: `engine/src/vea/premiere_handoff.py`, 테스트: `engine/tests/test_premiere_handoff.py`

## 1. 흐름

```bash
# 1) 승인 전 미리보기(파일을 쓰지 않음)
vea premiere-handoff preview <PROJECT> [--srt 07_TRANSCRIPTS/transcript_reviewed.srt] \
  [--srt-timebase roughcut|source] [--checkpoint 00:00:05:12 ...] [--source-checkpoint 12.4 ...]

# 2) 같은 옵션으로 승인: 계획을 고정하고 승인 기록 발급
vea premiere-handoff approve <PROJECT> [같은 옵션]

# 3) 승인을 다시 대조한 뒤 인계 묶음 생성
vea premiere-handoff build <PROJECT>

# 4) Premiere에서 가져온 뒤 관측 기록 대조
vea premiere-handoff verify <PROJECT> --observation <관측 기록 JSON>
```

| 반환 코드 | 뜻 |
| --- | --- |
| 0 | 완료(`build`는 이번 실행에서 확인한 원본·자막이 모두 승인 때와 같음, `verify`는 `verified`) |
| 2 | 보류: 자막 없음·잘린 구간 검사점 등으로 계획 불가, 승인 없음·변경·변조(`APPROVAL_*`), 누락·변경 미디어 있음(`needs_relink`, 기존 묶음을 다시 쓸 때도 현재 원본을 다시 확인), 대조 실패(`failed`)·관측 기록 형식 오류(`invalid_observation`) |
| 1 | 예기치 않은 오류(예: 관측 기록 파일 없음) |

### 1.1 계획과 승인

`approve`는 현재 `04_ROUGHCUT/edit_map.json`의 컷, `03_ANALYSIS/media_info.json`의 원본 요약, `project.json`의 Premiere 출력 오디오 선택, 자막 파일의 SHA-256, 검사점을 `04_ROUGHCUT/premiere_handoff_plan.json`에 고정합니다. 이 계획에 대해 공통 계약 `ApprovalRecord`(contracts v1)를 `04_ROUGHCUT/premiere_handoff_approval.json`에 쓰고, 발급한 `approval_id → binding_digest`를 프로젝트 원장 `04_ROUGHCUT/premiere_handoff_ledger.json`에 남깁니다.

- 결속 값: `plan_id`(계획 내용 해시), `project_id`, `sequence_id`(`vea-xmeml:<시퀀스 이름>`), `input_fingerprint`(원본 경로·지문, 스트림 구성, 자막 경로·해시), `operation_fingerprint`(컷, FPS, 출력 오디오, 시퀀스 이름, 자막 시간 기준, 검사점, 허용 오차).
- 자막은 프로젝트 폴더 안 파일만 받습니다. 기본은 `07_TRANSCRIPTS/transcript_reviewed.srt`, 없으면 `transcript.srt`이며 둘 다 없으면 승인하지 않습니다.
- `--srt-timebase roughcut`(기본)은 러프컷 보이스(`05_AUDIO/roughcut_voice.wav`) 전사처럼 이미 출력 시간축인 자막입니다. `source`는 `transcribe --full-source`처럼 원본 시간축 자막이며, 유지 구간으로 옮깁니다.

### 1.2 생성 전 재검증

`build`는 현재 프로젝트 상태로 계획을 다시 계산해 승인 기록과 비교합니다. 판정 코드는 공통 JS 승인 흐름과 같습니다.

| 상황 | 코드 |
| --- | --- |
| 승인 기록 또는 고정 계획 없음 | `APPROVAL_REQUIRED` |
| 승인 기록 형식 오류·알 수 없는 필드 | `APPROVAL_RECORD_INVALID` |
| digest가 결속 값과 다름, 승인 뒤 고정 계획 파일이 바뀜 | `APPROVAL_RECORD_TAMPERED` |
| 원장에 없는 `approval_id` | `APPROVAL_NOT_ISSUED` |
| 승인 뒤 컷·자막·출력 오디오·검사점 등이 바뀜 | `APPROVAL_STALE`(바뀐 항목을 함께 출력) |

어느 경우든 인계 묶음을 쓰지 않습니다. 미리보기를 다시 확인하고 새로 승인하세요. 고정된 시퀀스 이름을 쓰므로 승인 뒤 프로젝트 제목만 바꾼 것은 변경으로 보지 않습니다.

## 2. 인계 묶음

`06_HANDOFF/premiere/<approval_id>/`에 새 폴더로 만듭니다. 임시 폴더에 모두 쓴 뒤 이름을 바꾸므로 반쯤 만든 묶음이 남지 않습니다. 같은 승인으로 다시 실행하면 기존 묶음의 해시를 확인해 그대로 쓰고, 해시가 다르면 덮어쓰지 않고 거부합니다. `04_ROUGHCUT/roughcut.xml`과 원본 미디어는 바꾸지 않습니다.

**생성 기록과 재사용.** `build`는 묶음을 만든 뒤 `handoff_bundle.json`의 SHA-256을 묶음 밖 원장(`04_ROUGHCUT/premiere_handoff_ledger.json`의 해당 승인 항목 `bundle`)에 고정합니다. 다시 실행하거나 `verify`할 때는 원장에 그 승인 ID가 발급돼 있는지, manifest의 승인 ID·계획 ID·결속 digest가 발급 기록과 같은지, manifest 해시가 원장 기록과 같은지, 묶음 파일 해시가 manifest와 같은지를 모두 확인합니다. 다른 승인으로 만든 묶음을 복사해 넣거나 파일과 manifest를 함께 고쳐도 거부합니다. 재사용할 때는 이전 결과를 믿지 않고 현재 원본·자막을 다시 확인해 `10_REPORTS/premiere_handoff_media_check.json`에 쓰며, 누락·변경이면 묶음은 그대로 두고 보류(반환 코드 2)합니다.

**동시 실행과 재시도.** `approve`와 `build`의 원장 읽기·쓰기는 OS 파일 잠금(`04_ROUGHCUT/.premiere_handoff_ledger.lock`, 프로세스가 끝나면 OS가 풀어 줌)으로 한 번에 하나씩만 실행하므로, 생성 중에 다른 승인이 끝나도 발급 기록이 사라지지 않습니다. `build`는 묶음을 공개(폴더 이름 변경)하기 전에 manifest 해시를 원장에 `pending`으로 먼저 고정하고, 공개 뒤 `published`로 바꿉니다. 공개 전 원장 쓰기가 실패하면 아무것도 공개하지 않고, 공개 직후 원장 쓰기가 실패해도 같은 승인으로 다시 실행하면 고정된 해시와 같은 묶음을 재사용합니다.

**자막은 한 번만 읽습니다.** `build`는 자막 파일을 한 번 읽어 그 바이트의 SHA-256을 승인 때 해시와 대조하고, 같은 바이트로 SRT와 검사점을 만듭니다. 승인 확인 뒤 파일이 잠시 바뀌었다가 돌아와도 바뀐 문장이 출력에 들어가지 않으며, 읽은 바이트가 다르면 `APPROVAL_STALE`로 아무것도 쓰지 않습니다.

| 파일 | 내용 |
| --- | --- |
| `roughcut.xml` | 고정 계획의 컷으로 만든 FCP7 XML(xmeml v5). 같은 계획이면 `prepare`의 `04_ROUGHCUT/roughcut.xml`과 바이트 단위로 같습니다 |
| `roughcut_cut.srt` | 컷 이후(출력) 시간축 SRT. 원본 시간축 자막은 유지 구간으로 옮기고, 잘린 구간을 가로지르는 자막은 조각마다 나누며, 잘린 구간에만 있는 자막은 빼고 `time_map.json`에 기록합니다 |
| `time_map.json` | 컷별 원본 in/out과 출력 start/end(프레임·초·NDF 타임코드), 잘린 원본 구간, 자막별 입력→출력 대응과 제외 사유 |
| `missing_media.json` | 생성 시점에 XML의 모든 `pathurl` 파일과 자막 입력을 확인한 결과. 승인에 SHA-256이 있으면 크기·수정 시각이 같아도 내용 해시를 대조합니다. `missing`·`changed`가 있으면 묶음 상태 `needs_relink`, 반환 코드 2 |
| `expected_checks.json` | Premiere 대조 기대값: 검사점(첫·중간·마지막 컷 시작과 지정 검사점)의 원본 영상·음성 프레임과 자막 시작·끝 프레임, 트랙 순서(V1, 원본 오디오 순서대로 A1…와 활성 여부), 음소거 범위, 허용 오차 1프레임 |
| `observation_template.json` | 관측 기록 빈 양식. 승인 ID·계획 ID·digest·XML/SRT SHA-256이 미리 들어 있습니다 |
| `handoff_bundle.json` | 위 파일들의 SHA-256·크기, 승인·계획 ID, 상태, 생성 시각, VEA 버전 |

음소거 범위는 두 가지입니다. Premiere 출력에서 뺀 오디오 스트림의 트랙은 시퀀스 전체가 `track_disabled`, 의뢰서에서 음소거한 컷은 활성 트랙마다 그 컷의 출력 범위가 `clip_muted`입니다.

## 3. 실제 Premiere 대조 절차 (M)

엔진은 Premiere를 볼 수 없습니다. 아래는 사람이 실제 호스트에서 수행하고, `verify`는 기록한 관측값만 판정합니다. CI·합성 테스트 통과는 이 단계의 통과를 뜻하지 않습니다.

1. 새 Premiere 프로젝트를 `<PROJECT>/08_PREMIERE`에 만들고, `File > Import`로 `06_HANDOFF/premiere/<approval_id>/roughcut.xml`을 가져옵니다. 기존 프로젝트·시퀀스를 덮어쓰지 않습니다.
2. 같은 폴더의 `roughcut_cut.srt`를 가져와 새 시퀀스의 캡션 트랙으로 배치합니다(27.0에는 자동 배치 API가 없습니다).
3. `observation_template.json`을 프로젝트 안 다른 이름(예: `10_REPORTS/premiere_handoff_observation.json`)으로 복사합니다.
4. 각 검사점의 출력 타임코드(`expected_checks.json`의 `output_timecode`)로 재생 헤드를 옮기고 다음을 기록합니다.
   - `video_source_frame`: 영상 클립의 원본 프레임(Match Frame 또는 Source Monitor의 원본 타임코드를 프레임으로 환산)
   - `audio_source_frame`: 같은 위치 오디오 클립의 원본 프레임
   - `subtitle_start_frame`, `subtitle_end_frame`: 기대값의 자막(`relation`이 `active`면 그 위치의 자막, `next`면 다음 자막)의 시퀀스 시작·끝 프레임. 기대 자막이 `null`이면 둘 다 `null`
5. 오디오 트랙 순서와 각 트랙 활성 상태를 `track_order`에, 음소거된 범위(비활성 트랙 전체, 비활성 클립 범위)를 `mute_ranges`에 기록합니다.
6. `environment`(Premiere 빌드, OS, 장비, VEA 버전), `reproduction`(실행한 명령과 조작 순서), `evidence`(스크린숏·녹화의 비공개 보관 위치)를 채웁니다.
7. `vea premiere-handoff verify <PROJECT> --observation 10_REPORTS/premiere_handoff_observation.json`을 실행합니다.

### 3.1 판정

- 모든 검사점에서 영상·음성·자막(시작·끝 중 큰 값) 오차가 각각 1프레임 이하
- 트랙 순서와 활성 상태가 원본 오디오 순서와 같음
- 음소거 범위가 기대값과 1프레임 이내로 일대일 대응(같은 트랙끼리 가능한 대응 전체에서 최대 매칭을 찾으므로 관측 배열 순서와 무관. 빠진 범위·예상 밖 범위 모두 실패)
- 관측 기록의 `plan_id`, `binding_digest`, `input.source_identifier`, `input.xml_sha256`, `input.srt_sha256`이 인계 묶음과 같고, 묶음 파일이 생성 뒤 바뀌지 않음

결과는 `10_REPORTS/premiere_handoff_verification.json`과 `.md`에 기대값·관측값·오차·재현 절차·증거 링크와 함께 남습니다. 상태는 `verified`, `failed`, `invalid_observation` 중 하나입니다.

### 3.2 공개 저장소 경계

관측 기록과 증거는 프로젝트 폴더(영상 워크스페이스)에 둡니다. 원본 미디어, 스크린숏, Premiere 프로젝트, 실제 채널 데이터는 공개 저장소에 올리지 않습니다. PR·이슈에는 빌드·환경, 입력 식별자(SHA-256), 기대값과 관측값, 재현 절차, 비공개 보관 위치를 가리키는 링크만 적습니다.

## 4. 남은 확인

- 실제 Premiere(Windows·macOS)에서 XML·SRT 가져오기와 1프레임 이내 대조는 [통합 실기 테스트 체크리스트](INTEGRATION_TEST_CHECKLIST.md#5a-r5-편집-가능한-인계-실기-대조-m)의 5A 단계로 수행합니다. 결과는 아직 없습니다(`PENDING_HOST_VALIDATION`).
- NTSC(29.97/59.94) 시퀀스의 타임코드 표시는 NDF 기준입니다. DF로 표시되는 시퀀스에서는 프레임 번호로 기록하세요.
