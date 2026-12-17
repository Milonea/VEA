# 편집자용 E2E 가이드

이 문서는 원본 영상과 의뢰문을 받은 뒤 Premiere에서 최종 export까지 가는 순서를 설명합니다. 대상 독자는 `vea` CLI와 Premiere를 함께 쓰는 편집자입니다.

- 산출물 보호·relink 복구 기준: PR #6·#7이 병합된 base `ac749e4`입니다.
- 기준 코드: `engine/src/vea/cli.py`의 argparse 파서와 각 명령 handler
- 표기: **자동**은 `vea`가 계산하고 파일을 씁니다. **사람**은 청취, 판단, Premiere 조작이 필요한 단계입니다.
- 경로 표기: `<SOURCE>`는 원본 영상 파일, `<PROJECT>`는 VEA 프로젝트 폴더, `<WORKSPACE>`는 외장 영상 Workspace 루트입니다. 실제 경로로 바꿔 입력하세요.
- 설치는 [engine/README.md](../engine/README.md), 기능별 지원 상태는 [FEATURE_SUPPORT_MATRIX.md](FEATURE_SUPPORT_MATRIX.md), Workspace 규칙은 [EXTERNAL_WORKSPACE.md](EXTERNAL_WORKSPACE.md)를 봅니다.

## 1. 한눈에 보는 순서

| # | 단계 | 명령 | 자동/사람 | 주요 산출물 |
| --- | --- | --- | --- | --- |
| 0 | 환경·Workspace 확인 | `vea doctor`, `vea workspace resolve` | 자동 | 화면 출력 |
| 1 | 원본·의뢰문 접수, 러프컷 준비 | `vea prepare` (또는 같은 handler인 `vea receive`) | 자동 | `project.json`, `02_INSTRUCTIONS/`, `03_ANALYSIS/`, `04_ROUGHCUT/`, `manifest.json` |
| 2 | (VFR일 때) CFR proxy 만들기 | `vea cfr-proxy` → `vea resume` | 사람이 실행 | `cfr-proxy`: `01_SOURCE/*_cfr_*.mp4`와 sidecar `*.mp4.vea-cfr-map.json` / 이어지는 `resume`(또는 `prepare`): `03_ANALYSIS/cfr_time_map.json` |
| 3 | 전사·Premiere 출력 오디오 선택 | `vea select-audio` → `vea resume` | **사람** | `03_ANALYSIS/voice_selection.json`, `05_AUDIO/roughcut_voice.wav` |
| 4 | 자동 검증·보고 | `vea verify`, `vea report` | 자동 | `verify`: `10_REPORTS/validation.md`, `10_REPORTS/codex_handoff.md` / `report`: `project_versions.json`, `manifest.json`, `10_REPORTS/codex_handoff.md` |
| 5 | Premiere에서 러프컷 XML 가져오기 | Premiere 수동 | **사람** | `08_PREMIERE/*.prproj` |
| 6 | 전사 | `vea transcribe` (재개: `vea resume --transcribe`) | 자동 | `07_TRANSCRIPTS/transcript.{srt,json,txt}`, `transcript_review.md` |
| 7 | 자막 검수 | 파일 작업 + Premiere | **사람** | `07_TRANSCRIPTS/transcript_reviewed.srt`, `10_REPORTS/transcript_human_review.md` |
| 8 | Premiere 자막 가져오기·검증 증빙 | Premiere 수동 + JSON 작성 | **사람** | `08_PREMIERE/*.prproj`, `10_REPORTS/premiere_subtitle_verification.json` |
| 9 | (선택) 무음 기준 자막 끝 미리보기 | `vea silence-preview` | 자동 | `07_TRANSCRIPTS/*_silence_preview.srt`, `10_REPORTS/transcript_silence_preview.{json,md}` |
| 10 | Smart Silence 분할 계획 | `vea silence-split` | 자동(계획만) | 보고서 4종(`10_REPORTS/silence_split_plan.json`, `silence_candidates.json`, `silence_candidates.csv`, `silence_split_validation.md`). 이와 함께 `checkpoint.json`, `project_versions.json`, `manifest.json`, `10_REPORTS/codex_handoff.md`도 갱신. 입력과 설정이 같으면 `--overwrite` 없이 기존 결과를 재사용 |
| 11 | REVIEW 사본 처리 | UXP `VEA Silence Review` 패널 | **사람** | `08_PREMIERE/*_REVIEW_*.prproj`, 계획 파일과 같은 폴더(기본 `10_REPORTS`)의 `silence_split_premiere_result_*.json` |
| 12 | 버전 등록·무결성 확인 | `vea project register`, `vea project verify` | 사람이 등록 | 프로젝트 루트의 버전 인덱스 `project_versions.json` |
| 13 | 최종 편집·export | Premiere 수동 | **사람** | `09_EXPORT/*.mp4` 등 |

원본을 다른 위치로 옮겼다면 언제든 [6.5 원본 재연결](#65-원본-재연결-relink)을 씁니다.

## 2. 프로젝트 폴더 구조

`vea prepare`가 처음 실행될 때 아래 10개 폴더를 만듭니다(`engine/src/vea/project.py`의 `PROJECT_FOLDERS`). 프로젝트 폴더는 코드 저장소 안에 만들 수 없습니다.

| 폴더 | 내용 | 주로 쓰는 쪽 |
| --- | --- | --- |
| `01_SOURCE` | `--include-source`로 복사한 원본 사본, `cfr-proxy`가 만든 CFR proxy와 sidecar `.vea-cfr-map.json` | `prepare`, `handoff`, `cfr-proxy` |
| `02_INSTRUCTIONS` | `client_request.txt`(의뢰문 원문), `request.json`(재개용 요청 기록) | `prepare` |
| `03_ANALYSIS` | `media_info.json`, `tracks.json`, `media_preflight.json`, `instructions.json`, `voice_selection.json`, `cfr_time_map.json`(CFR proxy를 쓸 때 `prepare`/`resume`이 생성), `pending_voice_selection.json`(VFR 원본에서 오디오를 선택했을 때 `prepare`가 생성) | `prepare`, `select-audio` |
| `04_ROUGHCUT` | `edit_map.json`, `cuts.csv`, `roughcut.xml`, 타임스탬프가 붙은 XML 버전 사본 | `prepare`, `roughcut`, `relink` |
| `05_AUDIO` | `previews/*.wav`(트랙 미리듣기), `voice_stream_*.wav`, `roughcut_voice.wav`, `voice_tracks.json` | `prepare`, `audio` |
| `06_HANDOFF` | 폴더만 만들어지며 현재 엔진은 여기에 쓰지 않습니다. 전달 정보 위치는 [4.4](#44-자동-검증과-보고-자동)를 봅니다 | 없음 |
| `07_TRANSCRIPTS` | 전사 결과와 검수용 SRT(`transcript*.srt`), 청크 임시 폴더 `.chunks/` | `transcribe`, `subtitles`, 사람 |
| `08_PREMIERE` | 편집자가 저장하는 `.prproj`, REVIEW 사본 | 사람, UXP 패널 |
| `09_EXPORT` | 최종 렌더 파일(`.mp4`, `.mov`, `.mxf`, `.avi`) | 사람 |
| `10_REPORTS` | `validation.md`, `codex_handoff.md`, 무음 분석 산출물, `premiere_subtitle_verification.json` 등 | 여러 명령, 사람 |

프로젝트 루트에는 `project.json`, `checkpoint.json`, `manifest.json`, `validation.md`(전달 패키지 검증 사본), 버전 인덱스 `project_versions.json`도 생깁니다.

## 3. 반환 코드와 대응

`vea`의 반환 코드는 `engine/src/vea/cli.py`의 `main()`과 각 handler에서 정합니다.

| 코드 | 의미 | 대응 |
| --- | --- | --- |
| `0` | 정상 완료 | 다음 단계로 갑니다. |
| `1` | 예외로 실패. stderr에 `vea: <예외 이름>: <메시지>`가 나옵니다 | 메시지대로 입력·경로·설정을 고친 뒤 같은 명령을 다시 실행합니다. 완료된 체크포인트 단계는 재사용됩니다. |
| `2` | **needs_review**: 자동 처리를 멈추고 사람 확인을 요구합니다 | 아래 표에서 명령별 원인을 확인하고 해결한 뒤 다시 실행합니다. |
| `130` | Ctrl-C로 중단. relink는 백업 중 `RELINK_BACKUP_FAILED`, 쓰기 후 복구 성공 시 `RELINK_ROLLED_BACK`을 함께 출력합니다. 복구 실패는 코드 1입니다. `작업이 중단되었습니다. 완료된 체크포인트는 보존했습니다.`가 출력됩니다 | 일반 파이프라인은 같은 명령 또는 `vea resume <PROJECT>`로 이어 갑니다. relink는 resume 대상이 아니므로 진단·복구 상태 확인 후 relink를 다시 실행합니다. |

> **주의**: argparse 입력 오류(필수 옵션 누락, 없는 옵션)도 반환 코드 `2`로 끝납니다. 이때는 stderr에 `usage:`와 `error:`가 나옵니다. needs_review와 구분해서 명령 철자를 먼저 고치세요.

### 3.0 출력 보호 오류(PR #6 반영 후)

아래 오류는 첫 출력 쓰기 전에 코드 `1`로 중단합니다. `--overwrite`로 우회하지 않습니다.

| 오류 문구 | 대응 |
| --- | --- |
| `출력 확장자는 {suffix}이어야 합니다` | subtitles 출력은 `.srt`(검증 JSON은 `.validation.json` 자동 생성), 영상 전용 XML은 `.xml` 지정. `.prproj`·미디어 확장자는 거부 |
| `입력·원본 경로 별칭은 교체할 수 없습니다` | 메타데이터의 원본·입력과 다른 새 경로로 지정. 심볼릭 링크·하드 링크·대소문자 별칭도 거부 |
| `출력 대상은 쓰기 가능한 일반 파일이어야 합니다` | 디렉터리·쓰기 불가 파일 대신 적절한 출력 지정 |
| `출력 부모 경로는 쓰기 가능한 디렉터리여야 합니다` | 가장 가까운 기존 부모의 디렉터리 여부와 쓰기·접근 권한 확인 |

### 3.1 needs_review(코드 2)를 만났을 때

| 명령 | 코드 2가 나오는 조건 | 할 일 |
| --- | --- | --- |
| `prepare`, `receive`, `resume`, `roughcut` | 원본이 VFR로 의심됨 | [4.2 VFR 원본](#42-vfr-원본일-때)을 따릅니다. |
| 같은 명령 | 의뢰문에서 확정된 시작·종료 구간을 찾지 못함 | `03_ANALYSIS/instructions.json`을 확인하고 의뢰문을 고친 뒤 `vea prepare`를 다시 실행합니다. |
| 같은 명령 | 타임라인 생성 보류(구간 오류) | 출력된 `타임라인 생성 보류:` 메시지를 보고 의뢰문의 시간 범위를 고칩니다. |
| 같은 명령 | 의뢰서 지시 충돌 또는 잘못된 시간 범위(R3) | `러프컷 생성을 막았습니다` 메시지와 `10_REPORTS/validation.md`의 `instruction_conflict`를 확인합니다. `03_ANALYSIS/instructions.json`에서 `validation_status`가 `conflict`·`overlap`·`invalid`·`out_of_range`·`invalid_padding`·`invalid_order`인 지시를 고친 뒤 `vea roughcut <PROJECT>`로 다시 실행합니다. 나머지 정상 구간만으로 러프컷을 만들지 않습니다. |
| 같은 명령 | 검증 항목 중 `error`·`warning`·`needs_review`가 있음(보이스 미선택 포함) | `10_REPORTS/validation.md`를 읽고 항목을 처리합니다. 보이스 미선택이면 [4.3](#43-보이스-트랙-선택-사람)으로 갑니다. |
| `verify`, `relink` | 검증 항목 중 `error`·`warning`·`needs_review`가 있음 | `10_REPORTS/validation.md`의 항목을 처리합니다. |
| `handoff` | 검증 항목 중 `error`가 있음 | 같은 방법으로 처리합니다. |
| `subtitles` | 자막 검증 항목 중 `error`가 있음 | 출력 SRT 옆의 `*.validation.json`을 확인합니다. |
| `project verify` | 인덱스의 파일 중 하나라도 무결성 검사(`integrity_ok`)에 실패함 | 출력에서 `integrity_ok`가 아닌 파일을 확인합니다. 의도한 수정이면 `vea project register`로 다시 등록하고, 아니면 파일을 되돌립니다. |
| `silence-split` | 기본 검수본 누락 또는 분석이 `blocked`(예: 증빙의 `cue_count`와 입력 자막 수 불일치) | 검수본 누락 시 계획의 `analysis.blocked=true`, `reviewed_input=false`, `validation_status=needs_review`와 manifest·checkpoint의 보류 상태를 확인합니다. 검수본을 저장한 뒤 `vea silence-split <PROJECT> --overwrite`로 재실행합니다. 그 밖의 분석 보류는 `silence_split_validation.md`의 "확인 필요"를 처리합니다. `resume`은 이 단계를 재개하지 않습니다. |

현재 상태는 `project.json`의 `progress_status`와 `next_step`에서도 볼 수 있습니다. 코드에 있는 값은 `initialized`, `preparing`, `prepared`, `prepared_needs_review`, `transcription_complete_review_pending`, `premiere_review_pending`, `in_progress`입니다.

## 4. 단계별 절차

### 4.0 환경과 Workspace 확인 (자동)

```bash
vea setup check
vea doctor
vea workspace resolve
```

`vea setup check`가 실패나 경고를 보이면 함께 나온 오류 코드로 `vea recover <코드>`를 실행합니다. 처음 설치했다면 `vea sample create <새 폴더> --run`으로 합성 샘플을 끝까지 돌려 봅니다. 설치·라이선스·진단 내보내기 절차는 [설치 안내](INSTALL.ko.md)에 있습니다.

Workspace manifest(`.vea-workspace.json`)가 없는 저장장치라면 먼저 미리보기로 확인하고, 내용이 맞을 때만 `--apply`로 씁니다.

```bash
vea workspace init <WORKSPACE>
vea workspace init <WORKSPACE> --apply
```

Workspace를 찾지 못하면 `prepare`는 현재 폴더에 프로젝트를 대신 만들지 않고 실패합니다. 이때는 `--video-workspace-root` 또는 `--project-dir`을 명시합니다.

### 4.1 원본·의뢰문 접수와 러프컷 준비 (자동)

```bash
vea prepare --source <SOURCE> --instructions-file request.txt --video-workspace-root <WORKSPACE>
```

- 의뢰문은 `--instructions "00:00:00~00:00:03 유지"`처럼 직접 넣거나 `--instructions-file`로 줍니다. 의뢰문 문법 문서는 아직 없습니다. 해석 결과는 `03_ANALYSIS/instructions.json`에서 확인합니다.
- **의뢰서와 자동 컷의 충돌 처리(R3):**
  - `보존`, `그대로`, `무음 포함`, `삭제하지 말고`, `자르지 마세요`, `컷 금지`, `do not cut`, `preserve`처럼 명시적으로 보존을 요청한 구간은 `preserve=true`로 기록됩니다. 구조화 의뢰문(JSON/CSV)은 `"action": "preserve"` 또는 `"preserve": true`를 씁니다. 단순 `유지`는 보존 요청이 아닙니다.
  - 보존 구간은 `edit_map.json` 클립에도 `preserve=true`로 남고, `silence-split`은 이 클립과 겹치는 무음 후보를 분할 목록에서 빼서 `protected_candidates`에 검토 기록으로만 남깁니다. 명시적 보존이 무음 제거보다 우선합니다.
  - 한 지시에 유지(보존)와 삭제가 함께 있거나, 유지·보존 구간과 삭제 구간이 겹치거나, 보존 구간 안에 컷 지점이 있으면 `conflict`로 기록합니다. 시작·종료가 뒤바뀐 구간, 원본 길이를 벗어난 구간, 겹치는 구간, 시간값을 읽을 수 없거나 종료 시각·action이 빠진 구조화 행도 함께 실행을 막습니다(코드 2). 같은 구간을 `유지`와 `보존`으로 두 번 쓰면 순서와 관계없이 보존으로 기록합니다. `00:10~00:20 보존, 00:15 여기서 컷`처럼 같은 줄의 컷 지점도 별도 지시로 읽습니다.
  - 한 줄에 여러 구간을 쓸 때는 `00:10~00:20 유지, 00:30~00:40 삭제`처럼 쉼표로 지시를 나누면 구간마다 따로 해석합니다.
- **채널별 클라이언트 프로필(R4):** 채널마다 다른 용어집, 오디오 트랙 선택 규칙, 무음 기준, 컷 앞뒤 기본 여백을 프로필로 저장해 두고 `--client-profile`로 고릅니다.

  ```bash
  vea client-profile create channel-a --glossary glossary.txt --min-gap 1.2 --padding-before 0.2 --padding-after 0.2
  vea client-profile update channel-a --track-rule-from <트랙을_선택한_PROJECT>   # 새 버전 v2
  vea client-profile clone channel-a channel-b                                     # B는 A의 복제본 v1
  vea client-profile diff channel-a channel-b
  vea prepare --source <SOURCE> --instructions-file request.txt --client-profile channel-a   # 최신 버전, 특정 버전은 channel-a@1
  vea client-profile status <PROJECT>
  ```

  - 프로필은 저장소 밖(`[client_profiles].store_dir`, `VEA_CLIENT_PROFILE_DIR`, 기본은 사용자 설정 폴더의 `client_profiles`)에 저장되고, 바꿀 때마다 새 버전 파일이 생깁니다. 기존 버전은 덮어쓰지 않으며 내용이 수정된 버전 파일은 해시 검사에서 거부됩니다.
  - `prepare`는 고른 버전을 `02_INSTRUCTIONS/client_profile.json`에 복사합니다. 이후 `roughcut`, `resume`, `transcribe`, `silence-split`은 이 스냅샷만 읽습니다. 저장소의 프로필을 고쳐도 기존 프로젝트는 바뀌지 않고, 새 버전을 쓰려면 `--client-profile`로 `prepare`를 다시 실행합니다. `--client-profile` 없이 `prepare`하면 프로필을 적용하지 않습니다.
  - 트랙 선택 규칙은 새 원본의 오디오 트랙 구성(트랙 서명)이 프로필에 저장된 구성과 같을 때만 적용합니다. 다르면 `트랙을 다시 선택하세요`를 출력하고 자동 선택하지 않으므로, 미리듣기 후 `vea select-audio`로 고릅니다(`project.json`의 `client_profile.track_rule`이 `track_layout_mismatch`).
  - 기본 여백은 앞뒤 여유를 직접 쓰지 않은 **유지** 구간에만 붙습니다. 원본 시작·끝, 삭제 구간, 컷 지점을 넘지 않고, 이웃한 유지 구간과는 사이 공백을 반씩 나눠 겹치지 않게 줄입니다. 적용된 구간은 `instructions.json`에 `padding_source: client_profile`로 표시됩니다.
  - 명령 옵션(`--glossary`, `--min-gap`, `--subtitle-tail`, `--transcribe-streams` 등)은 프로필보다 우선합니다. Recipe는 ID와 버전만 기록하며 이 명령이 Recipe를 실행하지는 않습니다.
- `vea receive`는 `prepare`와 같은 옵션과 handler를 씁니다.
- `--project-dir`을 주지 않으면 Workspace의 프로젝트 루트에 `<원본 이름>_VEA` 폴더를 만듭니다. 같은 원본을 쓰는 기존 프로젝트가 하나 있으면 그 폴더를 재사용하고, 여러 개면 멈춥니다.
- 이 명령은 probe → VFR 판정 → 의뢰문 파싱 → 타임라인 → (보이스가 선택되어 있으면) 보이스 오디오 → `roughcut.xml` → 전달 패키지와 검증까지 진행합니다.
- `hash_media` 기본값은 `true`이며, 입력 지문과 인계 검증은 원본 전체의 SHA-256을 사용합니다. 대용량 원본에서 처리 속도를 우선해야 할 때만 프로젝트 설정에 `hash_media = false`를 지정할 수 있습니다. 이 빠른 모드는 경로·크기·수정시각을 확인하므로 내용 동일성을 증명하지 않습니다. 기존 승인은 입력 지문이 달라지면 다시 받아야 합니다.

  ```bash
  vea prepare --source <SOURCE> --instructions-file request.txt --video-workspace-root <WORKSPACE>
  ```

- 원본 FPS와 시퀀스 FPS(`--fps`)가 다르면 실패합니다.

### 4.2 VFR 원본일 때

`prepare`가 VFR을 의심하면 코드 2로 멈추고 `10_REPORTS/validation.md`에 `possible_vfr`를 남깁니다. 아래 순서로 CFR proxy를 만든 뒤 이어서 실행합니다.

1. 아래 **둘 중 하나만** 골라 실행합니다.

   기본 FPS로 변환할 때(아래 “기본 FPS 선택 규칙” 참고):

   ```bash
   vea cfr-proxy <SOURCE> --project-dir <PROJECT>
   ```

   FPS를 직접 정해 변환할 때:

   ```bash
   vea cfr-proxy <SOURCE> --project-dir <PROJECT> --fps 30000/1001
   ```

2. 이어서 실행합니다.

   ```bash
   vea resume <PROJECT>
   ```

- `cfr-proxy`는 `01_SOURCE`에 두 파일을 씁니다. proxy MP4(`<원본 이름>_cfr_source-fps.mp4`, `--fps`를 주면 `<원본 이름>_cfr_30000-1001.mp4` 형식)와 그 옆의 sidecar `<proxy 이름>.mp4.vea-cfr-map.json`입니다.
- `03_ANALYSIS/cfr_time_map.json`은 `cfr-proxy`가 아니라 그다음 `resume`(또는 `prepare`)이 sidecar를 읽어 만듭니다.
- 프로젝트가 이미 있으면 `cfr-proxy`가 `project.json`과 `02_INSTRUCTIONS/request.json`의 원본을 proxy로 바꿉니다.
- `resume`은 `02_INSTRUCTIONS/request.json`에 저장된 요청(원본 경로, 의뢰문 파일, 제목, `fps`, `include_source`, `hash_media`, 설정 파일)으로 `prepare`를 다시 실행합니다. 명령줄에서 의뢰문이나 FPS를 새로 받지 않습니다.
- `resume`과 `roughcut`은 요청에 저장된 `hash_media` 정책을 유지합니다. 구형 요청에 이 값이 없으면 `project.json`의 저장된 입력 지문 모드(`stat` 또는 `sha256`)를 따르므로, 기본값 변경만으로 기존 오디오 선택이 무효화되지 않습니다. `--hash-media`로 재개 중 저장 정책을 바꾸지는 않습니다. `resume --config`는 저장된 설정 파일보다 우선하고, `--sample-rate`, `--crossfade-ms`, `--profile`도 재개 명령에서 지정할 수 있습니다.
- 그래서 처음 `prepare`에 `--fps`를 줬다면(또는 설정의 `project.sequence_fps`) `request.json`에 그 값이 남아 있습니다. `cfr-proxy`를 `--fps` 없이 실행하면 그 값을 그대로 쓰고 “프로젝트 요청의 시퀀스 FPS …로 CFR proxy를 만듭니다”를 출력합니다. `--fps`를 직접 줄 때는 같은 값을 고르세요. proxy FPS와 시퀀스 FPS가 다르면 `resume`이 실패합니다.
- **기본 FPS 선택 규칙**(`--fps`도 `request.json`의 FPS도 없을 때): VFR 원본의 FFprobe 평균 FPS는 1590/89(약 17.87)처럼 시퀀스에 쓸 수 없는 값이 나올 수 있어 그대로 쓰지 않습니다. 표준값(23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60) 중 ① 평균과 1% 이내인 값, ② 없으면 컨테이너 기준 `r_frame_rate`가 표준값일 때 그 값, ③ 둘 다 아니면 평균 이상인 가장 작은 표준값(최대 60)을 고릅니다. 고른 값과 규칙은 출력과 sidecar의 `fps_selection`에 남습니다. 원하는 값이 다르면 `--fps`로 지정합니다.
- **미디어 사전 진단:** `inspect`와 `prepare`는 FPS·VFR 의심 여부, 각 오디오 스트림 이름·채널 수·샘플레이트를 표시하고 FFmpeg로 영상 프레임과 오디오 샘플을 디코딩해 확인합니다. 미지원 코덱, 디코딩 실패, 비어 있는 트랙은 `media_preflight.json`과 검증 보고서에 원인과 재인코딩/트랙 재선택 방법을 기록합니다. 선택한 스트림에 문제가 있으면 의뢰문 분석 전에 준비를 보류합니다. OBS 게임음 트랙은 후보 정보만 제공하며 자동으로 전사하지 않으므로 미리 듣고 전사 대상을 골라야 합니다.
- **VFR 오디오 선택 이어받기:** VFR 원본에서 `--transcribe-streams`와 `--output-streams`(또는 이전 `--audio-streams`)를 지정하면 코드 2로 멈출 때 두 선택을 각각 오디오 순번으로 기록합니다. CFR proxy로 다시 `prepare`하거나 `resume`하면 같은 순번을 각 대상에 이어 적용합니다. 이어받기 전에 proxy가 선택 당시 원본에서 만들어졌는지 경로·크기·수정 시각·전체 SHA-256으로 확인합니다. 원본이 바뀌었거나, sidecar에 변환 해시가 없거나, 스트림 수가 달라지면 이전 선택은 적용하지 않고 다시 고르도록 안내합니다. `select-audio`에서 저장한 현재 선택이 있으면 pending 선택보다 우선합니다.
- `04_ROUGHCUT/roughcut.xml` 또는 `edit_map.json`이 이미 있으면 proxy로 바꾸지 않고 실패합니다.
- 같은 이름의 proxy가 이미 있으면 덮어쓰지 않고 실패합니다.

### 4.3 전사·Premiere 출력 오디오 선택 (사람)

`prepare`는 전사 대상이 선택되지 않았으면 `05_AUDIO/previews/`에 트랙별 미리듣기를 만들고 확인을 요청합니다. `voice_selection.json`과 `project.json`에는 두 목록을 별도 기록합니다. 전사 목록은 `roughcut_voice.wav`와 전사 입력을 정하고, 출력 목록은 FCP7 XML에서 Premiere에 활성 상태로 가져올 오디오 트랙을 정합니다. 트랙 이름·후보 분류는 참고 정보일 뿐 자동 전사 판정이 아니므로 반드시 들어 보고 고릅니다.

```bash
vea select-audio <PROJECT> --transcribe-streams 1 --output-streams 2
vea resume <PROJECT>
```

- 새 옵션에는 FFprobe **전체 스트림 인덱스**를 씁니다. `prepare` 출력과 `03_ANALYSIS/tracks.json`의 `global_index`를 확인하세요. 두 옵션은 각각 여러 인덱스를 받을 수 있습니다.
- `vea select-audio PROJECT --streams 1,2`와 `vea prepare ... --audio-streams 1,2`는 하위 호환 입력입니다. 예전처럼 두 용도에 같은 목록을 적용하고, 메타데이터에 `legacy_fallback_used: true`를 남깁니다.
- 처음부터 분리해 알고 있다면 `vea prepare ... --transcribe-streams 1 --output-streams 2`로 지정할 수 있습니다. `vea audio PROJECT --transcribe-streams 1`은 컷 정렬 전사 WAV만 다시 만듭니다.
- 원본이나 트랙 구성이 바뀌면 이전 선택은 재사용되지 않고 다시 선택하라는 오류가 납니다.
- 보이스 오디오만 다시 만들려면 `vea audio <PROJECT>`를 씁니다.

### 4.4 자동 검증과 보고 (자동)

```bash
vea verify <PROJECT>
vea report <PROJECT>
```

- `verify`는 `10_REPORTS/validation.md`를 쓰고 `10_REPORTS/codex_handoff.md`를 갱신합니다. `codex_handoff.md`의 해시는 `manifest.json`의 자산 목록에도 반영되지만, manifest의 다른 항목은 바꾸지 않습니다.
- `report`는 체크포인트 단계별 상태와 주요 산출물 존재 여부를 출력하고, 버전 인덱스 `project_versions.json`, `manifest.json`, `10_REPORTS/codex_handoff.md`를 갱신합니다.
- 전달 패키지를 다시 만들려면 `vea handoff <PROJECT>`를 씁니다. 패키지 정보는 프로젝트 루트의 `manifest.json`과 `validation.md`, `10_REPORTS/validation.md`, `10_REPORTS/codex_handoff.md`에 씁니다. `--include-source`를 붙이면 원본 사본을 `01_SOURCE`에 복사합니다. `handoff`는 별도 전달 폴더를 만들지 않으므로 전달할 때는 프로젝트 폴더 전체를 넘깁니다. `06_HANDOFF/premiere/`는 R5 인계 묶음(4.5) 전용입니다.

### 4.5 Premiere에서 러프컷 XML 가져오기 (사람)

1. Premiere에서 새 프로젝트를 만들고 `<PROJECT>/08_PREMIERE`에 저장합니다.
2. `File > Import`로 `04_ROUGHCUT/roughcut.xml`을 가져옵니다. XML은 원본을 참조만 하므로 원본 파일은 바뀌지 않습니다.
3. 시퀀스의 컷 위치, FPS, 보이스 트랙이 `04_ROUGHCUT/cuts.csv`와 맞는지 확인하고 저장합니다.
4. 저장한 `.prproj`를 버전 인덱스에 등록해 둡니다.

```bash
vea project register <PROJECT> --file 08_PREMIERE/<이름>.prproj --stage ROUGHCUT --set-current
```

Premiere 메뉴 이름은 버전마다 다를 수 있습니다. 실제 호스트 동작은 아직 지원 완료로 확인되지 않았습니다([FEATURE_SUPPORT_MATRIX.md](FEATURE_SUPPORT_MATRIX.md)).

**승인된 계획으로 인계할 때(R5):** 자막 검수(4.7)까지 마쳤다면 `vea premiere-handoff preview` → `approve` → `build`로 XML, 컷 이후 SRT, 원본↔출력 시간 대응표, 누락 미디어 보고서를 한 승인 계획에서 함께 만들고, 가져온 뒤 `verify`로 검사점별 1프레임 이내·트랙 순서·음소거 범위를 대조합니다. 자세한 절차는 [편집 가능한 Premiere 인계](PREMIERE_HANDOFF.md)에 있습니다.

```bash
vea premiere-handoff approve <PROJECT> --checkpoint 00:00:05:12
vea premiere-handoff build <PROJECT>
vea premiere-handoff verify <PROJECT> --observation 10_REPORTS/premiere_handoff_observation.json
```

### 4.6 전사 (자동)

```bash
vea transcribe <PROJECT>
# 중단 후 재개
vea resume <PROJECT> --transcribe
```

- Whisper(faster-whisper)는 선택 설치입니다. Windows 또는 macOS에서만 실행됩니다.
- 기본 입력은 `05_AUDIO/roughcut_voice.wav`입니다. 원본 전체를 전사하려면 `--full-source`(필요하면 `--audio-stream-index`)를, 다른 오디오는 `--audio`를 씁니다. 용어집은 `--glossary`로 줍니다.
- 전사 모델 로딩은 Hugging Face `local_files_only`와 오프라인 환경 변수로 제한합니다. 전사 중 모델 다운로드·외부 업로드는 하지 않습니다. 사용할 모델은 네트워크 연결 중 미리 설치해 캐시에 두세요. CUDA 실행이 실패하면 기본 설정에서 CPU로 이어서 시도하고 전환 사실을 표시합니다.
- 기존 줄 단위 용어집은 전사 프롬프트로 유지됩니다. `before`/`after` 교정을 적용하려면 JSON을 사용합니다.

```json
{
  "terms": ["서리한검"],
  "corrections": [
    {"before": "서리한", "after": "서리한검", "term": "아이템 이름", "rule": "게임 아이템 공식 표기"}
  ]
}
```

- 600초 단위 청크로 처리하고 청크마다 체크포인트를 남깁니다. 결과는 `07_TRANSCRIPTS/transcript.srt`, `transcript.json`, `transcript.txt`, `transcript_review.md`입니다. `--transcript-name`을 주면 그 이름으로 저장합니다.
- 실제 교정이 적용되면 `10_REPORTS/<전사명>_glossary_review.json`과 `.md`에 ID, 문장 타임코드, 원문, 교정문, 용어와 규칙이 기록됩니다. ID를 지정하면 원본 산출물을 보존하면서 개별 교정을 취소한 새 SRT/JSON/TXT를 만듭니다.

```bash
vea glossary-revert 07_TRANSCRIPTS/transcript.json --id gls-교정ID
```

### 4.7 자막 검수 (사람)

검수 규칙은 현재 `10_REPORTS/codex_handoff.md` 생성 코드에 들어 있는 절차를 따릅니다. 파일 이름이 정해져 있으니 그대로 씁니다.

| 파일 (`07_TRANSCRIPTS/`) | 만드는 방법 | 의미 |
| --- | --- | --- |
| `transcript.srt` | `vea transcribe` | 전사 원본 |
| `transcript_before_review.srt` | 사람이 `transcript.srt`를 **바이트 그대로 복사** | 검수 전 비교본 |
| `transcript_after_ai_review.srt` | 선택적으로 AI 검토를 반영해 별도로 작성 | 미확정 AI 후보본 |
| `transcript_reviewed.srt` | 원음과 대조해 확인한 수정만 반영 | 확정본 |

1. 원본 비교본 `transcript_before_review.srt`를 보존합니다. AI 후보는 선택 사항이며, 후보가 있으면 함께 비교하고 없으면 비교본으로 바로 검수합니다.
2. 고른 파일을 Premiere에서 원음과 대조합니다.
3. 실제로 확인한 수정만 `transcript_reviewed.srt`에 반영합니다.
4. 청취·수정 내용을 `10_REPORTS/transcript_human_review.md`에 기록합니다.

`vea subtitles <전사 JSON>`은 전사 JSON에서 SRT를 다시 만들고 검사합니다. 아래 [5.2 주의](#52-보호가-약한-곳-주의)를 먼저 읽으세요.

### 4.8 Premiere 자막 가져오기와 검증 증빙 (사람)

1. Premiere에서 작업 중인 `.prproj`를 `08_PREMIERE`에 **새 이름으로** 저장합니다. 이후 검증은 이 파일 기준입니다.
2. `File > Import`로 `transcript_reviewed.srt`를 가져와 시퀀스에 Subtitle 캡션 트랙으로 올립니다.
3. 시작·중간·끝·컷 경계에서 자막과 영상이 함께 보이는지 확인하고 저장합니다.
4. `10_REPORTS/premiere_subtitle_verification.json`을 작성합니다. 필드와 값 구하는 방법은 [PREMIERE_SUBTITLE_VERIFICATION.md](PREMIERE_SUBTITLE_VERIFICATION.md)를 봅니다. 이 파일을 만드는 `vea` 명령은 아직 없습니다.
5. 저장 후 `.prproj`를 다시 저장하면 해시가 바뀌어 검증이 무효가 됩니다. 이 경우 JSON의 해시를 다시 계산합니다.

### 4.9 (선택) 무음 기준 자막 끝 미리보기 (자동)

```bash
vea silence-preview <PROJECT> --input-srt 07_TRANSCRIPTS/transcript_reviewed.srt
```

- 기본 입력은 `07_TRANSCRIPTS/transcript_after_ai_review.srt`와 `05_AUDIO/roughcut_voice.wav`입니다. 다른 SRT는 `--input-srt`로 지정합니다.
- 결과는 `07_TRANSCRIPTS/transcript_after_ai_review_silence_preview.srt`, `10_REPORTS/transcript_silence_preview.{json,md}`입니다. 입력 SRT는 바꾸지 않습니다.
- 결과가 이미 있으면 실패합니다. 일부러 교체할 때만 `--overwrite`를 붙입니다.
- 이 미리보기는 사람 청취 검수본이 아닙니다.

### 4.10 Smart Silence 분할 계획 (자동, 계획만)

```bash
vea silence-split <PROJECT>
# 검증 JSON 없이 기준본을 직접 지정할 때
vea silence-split <PROJECT> --premiere-project 08_PREMIERE/<기준본>.prproj --sequence-name "<시퀀스 이름>"
```

- `premiere_subtitle_verification.json`이 있으면 그 안의 `project_path`와 해시로 기준 `.prproj`를 찾고, 현재 파일 해시가 다르면 다른 파일을 임의로 고르지 않고 실패합니다.
- 기준 `.prproj`는 프로젝트 폴더 안에 있어야 합니다.
- 결과: `10_REPORTS/silence_candidates.json`, `silence_candidates.csv`, `silence_split_plan.json`, `silence_split_validation.md`. 클립을 실제로 자르거나 지우지 않습니다.
- 결과가 이미 있고 입력이나 설정이 바뀌었으면 실패합니다. 갱신할 때만 `--overwrite`를 붙입니다.
- `auto_delete=true`나 보존 설정을 끄는 설정은 항상 거부됩니다.
- 의뢰서 보존 구간(`edit_map.json` 클립의 `preserve=true`)과 겹치는 후보는 분할하지 않고 `protected_candidates`와 검증 보고서의 "의뢰서 보존 구간으로 제외한 후보"에 남깁니다. `instructions.json`에 해결되지 않은 충돌이 있거나, 보존 지시마다 같은 원본·구간의 보존 클립이 `edit_map.json`에 없거나 대응 지시가 없는 보존 클립이 있으면(R3 이전 러프컷 포함) 계획을 `blocked`로 보류합니다. 의뢰문이나 러프컷이 바뀌면 캐시가 무효화되므로 `--overwrite`로 다시 만듭니다.

기본 입력은 `07_TRANSCRIPTS/transcript_reviewed.srt`입니다. 없으면 다른 자막으로 대체하지 않고 코드 2(needs_review)로 멈춥니다. 기존 계획도 `analysis.blocked=true`, `reviewed_input=false`, `validation_status=needs_review`로 바꾸고 manifest와 checkpoint에 보류 상태를 기록합니다.

검수를 마치고 위 경로에 저장한 뒤 `vea silence-split <PROJECT> --overwrite`로 계획을 다시 만듭니다. `resume`은 silence-split을 재개하지 않습니다. `--input-srt`와 `--input-json`은 입력을 의도적으로 바꾸는 상호 배타 옵션입니다. 다른 입력의 분석 결과는 UXP 적용용 검수본 계획으로 간주하지 않습니다.

기존 계획이 있는 상태에서 검증 기준본의 자막 수와 입력 자막 수가 달라 분석이 보류되면, `--overwrite` 안내를 내기 전에 기존 계획·manifest·checkpoint에 `needs_review`를 기록합니다. 이때 `--overwrite` 없이 실행하면 기존 산출물 오류(코드 1)로 끝날 수 있으며, 기존 `silence_split_validation.md`는 최신 분석을 반영하지 않을 수 있습니다. 계획의 보류 상태도 함께 확인하고 자막 수 불일치 원인을 해소한 뒤 `vea silence-split <PROJECT> --overwrite`로 보고서와 계획을 재생성하세요.

UXP는 `reviewed_input=true`와 `validation_status=analysis_ready`인 계획만 적용합니다. 적용 시작 시 계획 파일을 다시 읽고, 저장 대화상자가 닫힌 뒤 Save As 직전에도 다시 읽어 검사합니다. 두 시점 모두 계획이 보류되었거나 준비 이후 바뀌었으면 중단합니다. 증빙 JSON 전체가 캐시 서명에 포함되므로 증빙을 바꿨을 때도 `--overwrite`로 재생성합니다.

### 4.11 REVIEW 사본 처리 (사람, UXP 패널)

`VEA Silence Review` 패널 절차는 [UXP 패널 README](../integrations/premiere/uxp/silence-review/README.md)(영문)를 따릅니다. 요약:

1. Premiere 환경설정의 Plugins에서 Developer Mode를 켜고 재시작합니다.
2. Adobe UXP Developer Tool에서 패널 폴더의 `manifest.json`을 추가하고 로드합니다.
3. `10_REPORTS/silence_split_plan.json`에 적힌 바로 그 `.prproj`를 열고 해당 시퀀스를 활성화합니다.
4. 패널에서 plan JSON을 고릅니다. Razor API가 있으면 자를 영상 트랙과 따라갈 오디오 트랙을 직접 고릅니다.
5. 표시된 트랙 목록을 확인한 뒤 **새 REVIEW 사본 저장 및 처리**를 누릅니다.
6. `08_PREMIERE`에 `*_REVIEW_YYYYMMDD_HHmmss_KST.prproj` 이름으로 저장되는지 확인합니다. 기준본은 덮어쓰지 않습니다. 패널은 결과 JSON `silence_split_premiere_result_<KST 시각>.json`도 씁니다. 저장 폴더를 고르라고 하면 계획 파일이 있는 폴더(기본 `10_REPORTS`)를 고릅니다. 다른 폴더는 거부됩니다.
7. 사본을 다시 열어 눈으로 확인합니다.

2026-11-20 Windows Premiere Pro Beta 27.1.0.52 확인에서는 Razor API가 없어 마커만 추가되었습니다. 마커가 있다고 분할이 된 것으로 보지 마세요.

### 4.12 버전 등록과 무결성 확인

```bash
vea project register <PROJECT> --file 08_PREMIERE/<이름>_REVIEW_YYYYMMDD_HHmmss_KST.prproj --stage REVIEW --source-version 08_PREMIERE/<기준본>.prproj --set-current
vea project verify <PROJECT>
vea project latest <PROJECT>
```

- `--stage` 값: `SOURCE`, `ROUGHCUT`, `TRANSCRIBED`, `SILENCE_SPLIT`, `EDITING`, `REVIEW`, `FINAL`.
- `--validation-status`는 `pending`(기본), `failed`, `unknown`만 받습니다. `verified`는 손으로 지정할 수 없고, `10_REPORTS`의 Premiere 검증 JSON 해시가 파일과 맞을 때만 자동으로 붙습니다.
- 등록 파일은 프로젝트 폴더 안의 `.prproj` 또는 `.xml`이어야 합니다.
- 버전 인덱스는 프로젝트 루트의 `project_versions.json`입니다.
- `vea project verify`는 인덱스의 파일 중 하나라도 무결성 검사에 실패하면 코드 2를 반환합니다.
- 파일 해시가 바뀌면 이전 `verified` 상태는 내려갑니다.
- 목록은 `vea project versions`, 상태는 `vea project status`, 최신 파일 열기는 `vea project open-latest [--verified]`입니다.

### 4.13 최종 편집과 export (사람)

1. 최종 편집은 REVIEW 사본이나 그 뒤의 작업본을 **새 이름으로 저장**한 파일에서 합니다. 기준본과 REVIEW 사본을 직접 고치지 않습니다.
2. 편집 중 저장본은 `--stage EDITING`, 최종본은 `--stage FINAL`로 등록합니다.
3. 렌더 결과는 `<PROJECT>/09_EXPORT`에 저장합니다. 버전 인덱스가 이 폴더의 `.mp4`, `.mov`, `.mxf`, `.avi` 중 최신 파일을 기록합니다.

```bash
vea project register <PROJECT> --file 08_PREMIERE/<이름>_FINAL_YYYYMMDD_HHmmss_KST.prproj --stage FINAL --source-version 08_PREMIERE/<직전 작업본>.prproj --set-current
vea project index <PROJECT>
```

## 5. 원본 보호 원칙

착수 정책은 기존 산출물 기본 거부·명시적 `--overwrite` 교체, 입력·원본·기준 Premiere 파일과 경로 별칭 보호, 파이프라인 재생성 전 스냅샷입니다. 아래 표의 산출물 보호는 PR #6 반영 후 동작이며 전체 정책의 구현 완료를 뜻하지 않습니다. `--apply`는 미리보기에서 실제 쓰기로 전환하는 옵션이고, `--confirm-structural-match`는 SHA 없는 relink의 사람이 확인한 동일성에만 사용합니다.

> relink 복구는 PR #7 반영 후 적용됩니다. 백업·진단별 대응은 [복구 런북](RECOVERY_RUNBOOK.md#relink-실패-복구)을 확인하세요.

### 5.1 명령별 읽기·쓰기

| 명령 | 읽는 것 | 쓰는 것 | 덮어쓰기 조건 |
| --- | --- | --- | --- |
| `prepare`/`receive`/`resume`/`roughcut` | 원본(읽기 전용), 의뢰문 | 프로젝트 폴더 안 `02_`~`05_`, `10_REPORTS`, 루트 JSON | 기존 프로젝트가 다른 원본에 연결되어 있으면 거부. `--include-source`는 복사만 하며, 다른 내용의 같은 이름 파일이 있으면 덮어쓰지 않음. edit_map·cuts는 기존 파일을 한 스냅샷 폴더에 보존한 뒤 교체(5.2) |
| `cfr-proxy` | 원본 | `01_SOURCE/*_cfr_*.mp4`, 매핑 JSON, `project.json`, `request.json` | 출력이 이미 있거나 원본과 같은 경로면 거부. 러프컷이 있으면 거부. `.part` 임시 파일 뒤 교체 |
| `select-audio` | `tracks.json` | `03_ANALYSIS/voice_selection.json`, `project.json` | 확인 없이 교체 |
| `audio` | 원본, `edit_map.json` | `05_AUDIO/*.wav`, `voice_tracks.json` | 확인 없이 교체 |
| `transcribe` | 보이스 WAV 또는 원본 오디오 | `07_TRANSCRIPTS/*`, `project.json` | 입력 지문이 같으면 청크 재사용 |
| `subtitles` | 전사 JSON | `.srt`, 자동 생성 `.validation.json` | SRT·검증 JSON 중 하나라도 있으면 기본 거부, `--overwrite`로 교체. 입력 JSON·전사 메타데이터의 원본 별칭은 항상 거부. 확장자·쓰기 가능 여부·길이 변환·자막 검증 계산을 첫 쓰기 전에 완료. 잘못된 길이로 코드 1이면 기존 SRT·검증 JSON 보존 |
| `silence-preview` | SRT, 보이스 WAV | 미리보기 SRT, 보고서 2개 | `--overwrite` 필요 |
| `silence-split` | 기본 검수본 SRT, 명시적 SRT/JSON, `.prproj`(해시만), 검증 JSON | 보고서 4종, checkpoint·인덱스·manifest·인계 보고서. 검수본 누락 시 계획·manifest·checkpoint에 보류 기록 | 같은 입력·설정은 재사용. 검수 후 또는 입력·증빙 변경 후 `--overwrite`로 재생성 |
| `workspace init` | 저장장치 루트 | `.vea-workspace.json` | 기본은 미리보기, `--apply`일 때만 작성 |
| `relink` | 기존·새 원본(probe, 해시), 프로젝트 | 메타데이터·XML/CSV·manifest·checkpoint·보고서·버전·필요한 원본 사본 | 저장된 SHA 또는 패키지 원본 사본 SHA 일치 시 플래그 없이 검증. 둘 다 바이트 증명이 안 될 때만 기술 구성 일치·사람 확인 후 `--confirm-structural-match` 사용. 첫 변경 전 `relink_backups/before-relink-<임의 접미사>/` 백업, 예외 시 사전 등록 경로의 존재·SHA-256을 백업과 비교해 달라진 파일만 복구. 첫 쓰기 전 거부는 기존 파일 재쓰기 없음. 정상 검토 보류 코드 2는 유지 |
| `project register` | `.prproj`/`.xml`(해시) | 버전 인덱스, `project.json` | 프로젝트 밖 파일은 거부 |
| `premiere-video-only-xml` | 입력 XML | `.xml` 출력 경로 | 기존 출력은 기본 거부, `--overwrite`로 교체. 입력 XML·XML의 file URL 미디어 별칭은 항상 거부 |
| `export-timeline-ir` | `edit_map.json`, `project.json`, `media_info.json` | `04_ROUGHCUT/timeline_ir.json`(공통 `TimelineIR` v1, 로컬 절대 경로 제외) | 항상 새 파일만 만듦. 출력 경로에 무엇이든(파일·FIFO·symlink) 있으면 열거나 옮기지 않고 거부하며 `timeline_ir_v2.json`처럼 새 경로를 `--output`으로 지정하도록 안내. 같은 이름 교체(`--overwrite`)는 지원 중단되어 받으면 거부. 확인 뒤 생긴 파일도 덮지 않음. 완성·fsync한 파일을 하드 링크로만 공개하며 하드 링크 미지원 볼륨(FAT/exFAT 등)은 거부. 프로젝트 안에서는 `04_ROUGHCUT/` 바로 아래 새 JSON만 허용하고(`edit_map.json`·`cuts.csv`·`roughcut.xml` 이름 제외), 원본·CFR sidecar·`project.json`·`request.json`·`03_ANALYSIS` 재개 파일은 직접 경로·`..`·symlink·hardlink·대소문자 별칭 모두 거부. 겹치는 컷·원본/타임라인 길이 불일치·비정수 프레임은 쓰기 전 거부 |
| `premiere-handoff approve` | `edit_map.json`, `media_info.json`, `project.json`, 자막(프로젝트 안) | `04_ROUGHCUT/premiere_handoff_plan.json`·`_approval.json`·`_ledger.json` | 새 승인마다 계획·승인 기록을 교체하고 원장에 추가(이전 승인 ID도 원장에 남음). `preview`는 쓰지 않음 |
| `premiere-handoff build` | 위 입력과 승인 기록 | `06_HANDOFF/premiere/<승인 ID>/` 새 폴더 | 승인이 바뀌었거나 변조됐으면 쓰지 않음. 같은 승인 폴더가 있으면 원장에 고정한 생성 기록·승인 ID·계획 ID·digest·해시가 모두 같을 때만 재사용(다르면 거부)하고, 재사용 때도 현재 원본을 다시 확인해 누락·변경이면 묶음을 둔 채 코드 2. `04_ROUGHCUT/roughcut.xml`·원본은 바꾸지 않음 |
| `premiere-handoff verify` | 관측 기록, 인계 묶음 | `10_REPORTS/premiere_handoff_verification.json`·`.md` | 확인 없이 교체 |
| `sample create` | 없음(FFmpeg 시험 신호) | 지정한 새 폴더의 합성 원본·의뢰문·`sample.json`·`README.txt` | 폴더가 비어 있지 않으면 거부 |
| `diagnostics export` | 환경, 라이선스 상태, 프로젝트의 `checkpoint.json`·`project.json`·`10_REPORTS/validation.json`(전사문은 옵션) | `--output` ZIP 하나 | 동의 없으면 쓰지 않음, 기존 파일 거부. 원본 미디어·의뢰문은 읽지 않음 |
| `license activate` | 라이선스 파일 | 사용자 라이선스 폴더의 `installation.json`(서명 문서와 인증 기록 한 파일) | 검증을 통과한 경우에만 한 번의 원자적 교체로 바꿈. 쓰기 실패 시 기존 설치 유지. 유효한 구매 라이선스를 시험판으로 바꾸지 않음 |
| UXP 패널 | 기준 `.prproj` | `08_PREMIERE`의 새 REVIEW 사본 | 기준본은 Save As로 보존 |

공통으로, 엔진이 정하는 기본 출력 경로는 프로젝트 폴더 안이며, 엔진은 원본 미디어를 지우지 않습니다. ffmpeg 출력은 프로젝트 폴더 안의 임시 파일에 쓴 뒤 교체합니다. 엔진은 `.prproj`를 해시 계산용으로 읽기만 합니다.

> **직접 출력 경로 지정 시:** PR #6의 subtitles 가드는 입력 JSON과 그 메타데이터에서 확인되는 원본 경로(예: `metadata.requested.source.path`)를 보호합니다. 중첩 객체·목록의 `path`, `source_file`, `audio_file`, `source_path`, `audio_path`, 문자열 `source`를 읽으며 상대 경로는 전사 JSON 폴더 기준입니다. 미기록 원본까지 탐색하는 기능은 아니므로 검수본이나 원본 경로를 출력으로 지정하지 마세요. 영상 전용 XML은 입력 XML과 XML 내 `file:` pathurl 미디어를 보호합니다. 두 명령 모두 출력 간 별칭 및 출력 심볼릭 링크도 거부합니다. `silence-preview --overwrite`는 별도 동작으로 지정한 출력을 교체하므로 원본 폴더 밖 새 이름을 사용하세요.

### 5.1.1 공통 JS 삽입 승인 (개발 중 모듈)

공통 삽입 모듈(`integrations/premiere/shared`)의 승인은 버튼 한 번의 예/아니오가 아니라 승인 당시 조건의 기록입니다. 기록은 다음 네 가지에 묶입니다.

1. 계획 ID(`plan_id`)
2. 대상 `.prproj`와 활성 시퀀스
3. 넣을 파일(영상·오디오)의 내용 지문
4. 작업 내용(트랙, 길이, 자산 경로, Preflight 설정)

적용 직전에 네 가지를 다시 읽어 비교합니다. 파일 지문을 계산하는 동안 다른 프로젝트나 시퀀스로 전환해도 감지합니다. 다음 경우에는 삽입하지 않고 다시 승인하라고 안내합니다.

| 화면에 보이는 코드 | 이런 경우 | 할 일 |
| --- | --- | --- |
| `APPROVAL_STALE` | 승인 뒤 계획을 다시 만들었거나, 다른 프로젝트·시퀀스를 열었거나, 자산 파일을 교체했거나, 트랙·길이·오디오·Preflight 설정을 바꿈. 바뀐 항목이 함께 표시됨 | 미리보기를 다시 확인하고 새로 승인 |
| `APPROVAL_ALREADY_USED` | 한 번 적용에 쓴 승인을 다시 씀 | 새로 승인 |
| `APPROVAL_NOT_ISSUED` | 이 패널이 발급하지 않은 승인 기록(다른 세션의 기록, 패널을 다시 연 뒤의 이전 기록, 손으로 만든 기록) | 새로 승인 |
| `APPROVAL_RECORD_TAMPERED`, `APPROVAL_RECORD_INVALID` | 승인 기록을 손으로 고쳤거나 형식이 맞지 않음(`approved_at`이 `2026-12-02T09:00:00Z` 같은 날짜·시각 형식이 아니거나 0001-01-01~9999-12-31 범위를 벗어난 경우 포함) | 기록을 고치지 말고 새로 승인 |

영상과 오디오를 함께 넣는 작업에서 삽입 설정은 실행을 시작할 때 고정되며, 실행 중에 바꾼 트랙·길이·Preflight 설정은 이번 삽입에 쓰이지 않습니다. 영상이 들어간 뒤 오디오 파일이 바뀌거나, 실행 중 삽입 설정이 바뀌었거나, 프로젝트·시퀀스가 바뀌면, 오디오는 넣지 않고 부분 성공(`partial`)과 재승인 필요를 보고합니다. 이미 들어간 영상은 자동으로 지우지 않으므로 사본 시퀀스에서 확인합니다. 승인 기록은 패널이 열려 있는 동안만 유효합니다. 이 모듈은 아직 실제 UXP 패널에 연결되지 않았습니다. 현재 Smart Silence 패널([4.11](#411-review-사본-처리-사람-uxp-패널))의 동작은 바뀌지 않습니다. 개발 경계는 [ARCHITECTURE.md](ARCHITECTURE.md#실행-안전-흐름)를 봅니다.

### 5.2 보호가 약한 곳 (주의)

PR #6 반영 후 아래 1·2번 보호가 적용됩니다. relink는 PR #7 반영 후 아래 3번 복구 경계를 적용합니다.

1. **출력 교체**: `subtitles`는 SRT와 검증 JSON 모두를 쓰기 전에 검사합니다. 한쪽만 존재해도 코드 1로 거부합니다. 길이 변환과 자막 검증 계산도 첫 쓰기 전에 끝내므로 길이가 잘못되어 코드 1로 끝나면 기존 SRT·검증 JSON 모두 보존됩니다. `premiere-video-only-xml`도 기존 출력을 코드 1로 거부합니다. 교체하려는 산출물이 맞는지 확인한 후에만 아래 `--overwrite`를 씁니다. 입력·보호 대상 미디어의 직접 경로, 심볼릭 링크·하드 링크·대소문자 별칭은 플래그와 무관하게 거부합니다. 성공은 코드 0, 충돌·별칭·백업 실패는 코드 1, 자막 검증 오류는 기존대로 코드 2입니다.

   ```bash
   vea subtitles <TRANSCRIPT_JSON> --output <NEW_SRT> --overwrite
   vea premiere-video-only-xml <INPUT_XML> --output <NEW_XML> --overwrite
   ```

2. **재생성 스냅샷**: `prepare`·`receive`·`resume`·`roughcut`은 기존 `edit_map.json`과 `cuts.csv`를 `04_ROUGHCUT/snapshots/before-regenerate-<임의 접미사>/`에 한 세트로 보존한 뒤 교체합니다. 하나만 있으면 존재하는 파일만 보존하며 둘 다 없으면 스냅샷을 만들지 않습니다. 백업 실패 시 두 파일 모두 쓰지 않습니다. 이는 두 파일의 사전 보존이며 전체 파이프라인 롤백은 아닙니다. 보이스 WAV 등은 별도로 보존하세요. [스냅샷 복구](RECOVERY_RUNBOOK.md#재생성-스냅샷에서-복구)를 따릅니다.
3. **`relink` 백업·복구**: PR #7은 첫 변경 전 복구 대상 파일을 `relink_backups/before-relink-<임의 접미사>/`에 상대 경로 그대로 백업합니다. 메타데이터·XML/CSV뿐 아니라 후속 manifest·checkpoint·보고서의 쓰기 경로를 사전에 등록합니다. 예외 시 등록 경로의 현재 존재 여부와 SHA-256을 백업과 비교해 달라진 기존 파일만 복원하고, 원래 없던 등록 경로에 생성된 파일·심볼릭 링크만 제거합니다. 임시 경로도 생성 전에 등록하므로 교체 직후 Ctrl-C가 발생해도 변경을 복원하고 코드 130으로 끝납니다(복구 실패 시 코드 1). relink 실행 전에 같은 프로젝트를 갱신하는 다른 작업을 중지합니다. 다른 작업 보고서의 보존은 사전 등록되지 않은 경로에만 적용되며 같은 경로에 대한 동시 쓰기는 보존을 보장하지 않습니다. SHA 불일치처럼 첫 쓰기 전 거부된 경우 기존 파일을 다시 쓰지 않습니다. 자동 복구 범위는 파일 존재 여부와 내용이며, 내용이 같고 권한·수정 시각만 바뀐 경우 그 속성은 남을 수 있습니다. 백업은 성공·실패 모두 유지합니다. `RELINK_BACKUP_FAILED`·`RELINK_ROLLED_BACK`은 일반 오류 시 코드 1, 사용자 중단 시 코드 130입니다. 기존 디렉터리 충돌·`os.replace` 거부 이후 앞선 실제 변경을 복원하면 `RELINK_ROLLED_BACK`과 코드 1이며 교체 실패 대상·기존 디렉터리는 유지합니다. `RELINK_ROLLBACK_FAILED`는 실제 변경·생성한 경로의 복구 실패에만 해당하며 파일별 오류와 코드 1을 출력합니다. [진단별 복구 절차](RECOVERY_RUNBOOK.md#relink-실패-복구)를 따릅니다. 정상 인계 후 검토 보류 코드 2는 롤백하지 않습니다.
4. **`silence-split` 명시적 입력 확인**: 기본 검수본이 없으면 코드 2로 보류합니다. `--input-srt`·`--input-json`은 기본 입력 검사를 의도적으로 바꾸므로 실제 입력을 확인하세요. UXP 적용은 검수본 기반의 준비 완료 계획만 허용합니다([4.10](#410-smart-silence-분할-계획-자동-계획만)).

## 6. 장애와 재개

상세 복구 순서와 임시 파일 처리는 [RECOVERY_RUNBOOK.md](RECOVERY_RUNBOOK.md)를 따릅니다.

### 6.1 중단 후 재개

Ctrl-C(코드 130)나 오류(코드 1) 뒤에는 원인을 해결하고 아래 명령으로 이어 갑니다. 입력 지문이 같은 단계는 건너뜁니다. relink는 resume으로 이어지지 않으므로 진단과 복구 상태를 확인한 뒤 relink를 다시 실행합니다.

`silence-split`은 별도입니다. 검수본 누락으로 코드 2가 나면 `07_TRANSCRIPTS/transcript_reviewed.srt`를 확정한 뒤 `vea silence-split <PROJECT> --overwrite`로 다시 실행합니다. `vea resume`은 이 분할 단계를 재개하지 않습니다.

```bash
vea resume <PROJECT>
vea resume <PROJECT> --transcribe
vea report <PROJECT>
```

### 6.2 의뢰문을 고친 뒤

새 의뢰문 파일을 만들어 `vea prepare --source <SOURCE> --instructions-file <새 의뢰문> --project-dir <PROJECT>`를 실행합니다. 이때 `02_INSTRUCTIONS/client_request.txt`는 새 의뢰문으로 교체되므로, 이전 의뢰문이 필요하면 먼저 복사해 둡니다. 저장된 의뢰문으로 러프컷만 다시 만들려면 `vea roughcut <PROJECT>`를 씁니다. 두 경우 모두 5.2의 2번 주의가 적용됩니다.

### 6.3 디스크 공간

`prepare`, `audio`, `handoff --include-source`는 실행 전에 공간을 점검하고 결과를 `10_REPORTS/<단계>-disk-preflight.json`에 씁니다.

### 6.4 checkpoint 상태 읽기

`vea report <PROJECT>`가 `checkpoint.json`의 단계별 상태(`completed`, `failed`, `needs_review` 등)와 오류 메시지를 출력합니다.

### 6.5 원본 재연결 (relink)

외장 SSD 경로가 바뀌는 등 원본 위치만 달라졌을 때 씁니다.

```bash
vea relink <PROJECT> --source <새 원본 경로>
```

- 저장된 SHA-256이 있으면 새 파일과 비교하고, 다르면 거부합니다. 기본 설정으로 만든 프로젝트는 SHA-256을 저장합니다.
- 저장된 SHA-256이 없어도 manifest가 가리키는 프로젝트 내부 패키지 원본 사본의 SHA가 새 원본과 같으면 플래그 없이 성공하며 `sha256_verified_against_package_copy`로 기록합니다. 기술 구성 검사도 통과해야 합니다.
- 저장된 SHA와 패키지 사본 어느 쪽으로도 바이트 동일성을 증명할 수 없을 때에만, 기술 구성이 일치하고 사람이 같은 원본임을 확인한 뒤 `--confirm-structural-match`를 붙입니다.
- 스트림 구성이 다르면 거부합니다. PR #7 백업·복구 경계와 5.2의 3번 진단 절차를 확인합니다.

## 7. 관련 문서

- [PREMIERE_SUBTITLE_VERIFICATION.md](PREMIERE_SUBTITLE_VERIFICATION.md): 자막 검증 JSON 작성 절차
- [PREMIERE_HANDOFF.md](PREMIERE_HANDOFF.md): 승인된 계획 하나로 만드는 Premiere 인계 묶음과 실기 대조(R5)
- [INSTALL.ko.md](INSTALL.ko.md) / [INSTALL.en.md](INSTALL.en.md): 설치, 환경 검사, 샘플 프로젝트, 라이선스 인증, 오류별 복구, 진단 내보내기(R7)
- [UXP Silence Review 패널 README](../integrations/premiere/uxp/silence-review/README.md)
- [PREMIERE_INTEGRATION.md](PREMIERE_INTEGRATION.md), [EXTERNAL_WORKSPACE.md](EXTERNAL_WORKSPACE.md), [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md)
