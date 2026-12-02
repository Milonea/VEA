# Premiere 자막 검증 JSON 작성 절차

기준은 확정 코드 `4ef5356`입니다.

- [정식 스키마](../contracts/schemas/premiere-subtitle-verification-v1.schema.json)
- [예시 템플릿](../contracts/examples/premiere-subtitle-verification-v1.json): 복사한 뒤 실제 증빙으로 채웁니다.
- [명시적 증빙 이행 절차](PREMIERE_EVIDENCE_MIGRATION.md)
- [구조 검증 코드](../engine/src/vea/premiere_verification.py)의 `validate_premiere_subtitle_verification()`과 `package.py`의 파일 대조를 함께 사용합니다.

다른 기준 코드:

- `engine/src/vea/cli.py`의 `_command_silence_split()` (`vea silence-split`의 기준본 선택)
- `engine/src/vea/versioning.py`의 `_verified_evidence()` (버전 인덱스의 `verified` 표시)

전체 흐름은 [EDITOR_GUIDE.md](EDITOR_GUIDE.md)를 봅니다.

## 1. 이 파일이 하는 일

`<PROJECT>/10_REPORTS/premiere_subtitle_verification.json`은 "이 `.prproj` 파일에서 SRT 자막을 가져와 화면에 보이는 것까지 확인했다"는 사람의 증빙입니다. 이 파일을 만드는 `vea` 명령은 없습니다. 사람이 Premiere에서 확인한 뒤 직접 작성합니다.

세 곳에서 읽습니다.

| 읽는 곳 | 쓰는 필드 | 결과 |
| --- | --- | --- |
| 전달 패키지 검증 | 스키마 필수 필드 전부 + 파일 대조 | 결과가 기록되는 곳은 명령마다 다릅니다(아래 설명) |
| `vea silence-split` | 스키마 필수 필드 전부 + 프로젝트 대조, `sequence`, `sequence_duration`, `caption_track.name` | 기준 `.prproj`, 시퀀스 이름, 길이, 캡션 트랙 이름을 자동으로 정하고, 자막 수가 다르면 needs_review로 멈춥니다 |
| 버전 인덱스 (`vea project ...`) | `status`, `project_path`, `save_evidence.sha256`, `save_evidence.size_bytes`, `verified_at` | 해당 `.prproj` 버전을 `verified`로 표시합니다 |

전달 패키지 검증 결과가 기록되는 곳:

- **`vea verify`**: `10_REPORTS/validation.md`의 "Premiere 앱 검증" 줄과 `10_REPORTS/codex_handoff.md`만 갱신합니다. `manifest.json`의 `compatibility.premiere_import_verified`는 바꾸지 않습니다(manifest에는 `codex_handoff.md`의 해시만 반영).
- **패키지를 만드는 명령**: `manifest.json`의 `compatibility.premiere_import_verified`는 패키지를 다시 만들 때만 갱신됩니다. `vea handoff`가 대표적이고, 같은 패키지 생성 단계를 거치는 `prepare`/`resume`/`roughcut`, `audio`, `transcribe`, `relink`도 갱신합니다. JSON을 작성한 뒤 manifest에 반영하려면 `vea handoff <PROJECT>`를 실행합니다.

전달 패키지 검증은 두 단계입니다.

1. **스키마 검사**: 필드 형식과 값이 스키마를 따르는지 봅니다(`validate_premiere_subtitle_verification()`).
2. **프로젝트 대조**: `project_id`가 `project.json`과 같은지, `project_path`와 `source_immutability.path`가 프로젝트 폴더 안의 실제 파일인지, 기록한 `sha256`·`size_bytes`가 디스크의 파일과 같은지 봅니다. 이 단계는 스키마로 표현되지 않습니다.

`silence-split`과 패키지는 같은 구조 검사와 프로젝트 ID·폴더 내부 경로·원본/검증본 해시·크기 대조를 사용합니다. 불완전한 증빙은 자동 기준본으로 쓰지 않습니다. `--premiere-project`와 `--sequence-name`을 직접 주는 분석은 가능하지만 증빙 통과를 뜻하지 않습니다.

## 2. 언제 작성하나

- **`vea silence-split` 실행 전**에 작성합니다. 이 파일이 없으면 `silence-split`은 `--premiere-project`와 `--sequence-name`을 직접 받아야 합니다.
- 순서: 자막 검수로 `transcript_reviewed.srt` 확정 → Premiere에서 SRT 가져오기·확인 → `.prproj` 저장 → **이 JSON 작성** → `vea silence-split`.
- `.prproj`를 다시 저장하면 해시가 바뀌므로 JSON의 해시와 크기를 다시 계산해야 합니다.

## 3. 필드

표에서 패키지가 사용하는 필수 증빙은 `silence-split`의 자동 기준본 선택에서도 같은 검사에 사용됩니다.

"스키마" 열의 **필수**는 스키마 `required`에 있는 필드입니다. 필수 객체 안의 하위 필드도 같은 방식으로 표시했습니다.

| 필드 | 스키마 | 형식 | 의미와 값 구하는 법 | 쓰는 곳 |
| --- | --- | --- | --- | --- |
| `status` | 필수 | 상수 `"verified"` | 확인을 마쳤을 때만 씁니다. 다른 값이면 세 곳 모두 무시합니다 | 전부 |
| `project_id` | 필수 | 빈 문자열이 아닌 문자열 | `<PROJECT>/project.json`의 `project_id` 값을 그대로 복사. 다르면 프로젝트 대조에서 실패합니다 | 패키지 |
| `project_path` | 필수 | 빈 문자열이 아닌 문자열 | 자막을 확인하고 저장한 검증용 `.prproj`의 프로젝트 기준 상대 경로, `/` 구분. 예: `08_PREMIERE/Show_VALIDATION.prproj`. 프로젝트 폴더 밖이면 무시됩니다 | 전부 |
| `sequence` | 선택 | 빈 문자열이 아닌 문자열 | 확인한 시퀀스 이름(Premiere 표시 그대로). 없으면 `silence-split`에 `--sequence-name`이 필요합니다 | silence-split |
| `sequence_duration` | 선택 | `HH:MM:SS:FF` 또는 드롭프레임 `HH:MM:SS;FF` (끝까지 정확히 일치하며 끝 줄바꿈도 거부) | Premiere 시퀀스 길이 타임코드 | silence-split |
| `caption_track` | 필수 | 객체 | 아래 두 하위 필드 | — |
| `caption_track.type` | 필수 | 상수 `"Subtitle"` | 캡션 트랙 형식. 대소문자까지 정확히 `Subtitle` | 패키지 |
| `caption_track.name` | 선택 | 빈 문자열이 아닌 문자열 | 캡션 트랙 이름(예: `C1`) | silence-split |
| `cue_count` | 필수 | 정수값 JSON 숫자, 1 이상(`218.0` 허용). 문자열·boolean·소수값 거부 | Premiere 캡션 트랙의 자막 개수. `silence-split` 입력 SRT의 자막 수와 같아야 합니다 | 패키지, silence-split |
| `save_evidence` | 필수 | 객체 | `project_path` 파일(검증용 사본)의 저장 상태 | — |
| `save_evidence.saved` | 필수 | 상수 `true` | 저장을 마쳤는지 | 패키지 |
| `save_evidence.title_has_unsaved_marker` | 필수 | 상수 `false` | 저장 후 Premiere 창 제목에 미저장 표시(`*`)가 없었는지 | 패키지 |
| `save_evidence.sha256` | 필수 | 소문자 16진수 64자 (끝 줄바꿈도 거부) | `project_path` 파일의 SHA-256(4절) | 전부 |
| `save_evidence.size_bytes` | 필수 | 0 이상의 정수값 JSON 숫자(`2.0` 허용), 문자열·boolean·소수값 거부 | `project_path` 파일 크기(바이트) | 전부 |
| `source_immutability` | 필수 | 객체 | 검증으로 바뀌면 안 되는 원래 Premiere 프로젝트의 상태 | — |
| `source_immutability.unchanged` | 필수 | 상수 `true` | 검증 중 원래 프로젝트를 바꾸지 않았음을 확인 | 패키지 |
| `source_immutability.path` | 필수 | 빈 문자열이 아닌 문자열 | 원래 Premiere 프로젝트의 프로젝트 기준 상대 경로(예: 러프컷 XML을 가져와 저장한 `08_PREMIERE/Show.prproj`). 프로젝트 안의 실제 파일이어야 합니다 | 패키지 |
| `source_immutability.sha256` | 필수 | 소문자 16진수 64자 | 위 파일의 현재 SHA-256 | 패키지 |
| `source_immutability.size_bytes` | 필수 | 0 이상의 정수값 JSON 숫자(`2.0` 허용), 문자열·boolean·소수값 거부 | 위 파일 크기 | 패키지 |
| `observed_samples` | 필수 | 배열 | 화면 확인 지점 목록. 항목마다 `point`(빈 문자열이 아닌 문자열), `caption_visible`(boolean), `video_visible`(boolean)이 필수입니다. `start`, `middle`, `end`, `cut_boundary` 네 지점마다 `caption_visible`과 `video_visible`이 모두 `true`인 항목이 하나 이상 있어야 합니다. 다른 지점을 더 적어도 됩니다 | 패키지 |
| `mac_original_project` | 필수 | 객체 | 편집을 맡긴 원래 프로젝트를 검증 중 열거나 저장하지 않았음 | — |
| `mac_original_project.opened_or_saved_during_validation` | 필수 | 상수 `false` | 위 내용을 확인한 값. 필드 이름은 스키마 그대로입니다 | 패키지 |
| `verified_at` | 스키마에 없음 | ISO 8601 문자열 | 확인 시각. 스키마가 추가 필드를 막지 않아 함께 적을 수 있고, 버전 인덱스가 확인 시각으로 씁니다 | 버전 인덱스 |
| `save_evidence.last_write_time_utc` | 스키마에 없음 | ISO 8601 문자열 | `verified_at`이 없을 때 버전 인덱스가 대신 씁니다 | 버전 인덱스 |

## 4. 해시와 크기 구하기

프로젝트 폴더에서 실행합니다. 스키마는 해시를 **소문자**로만 받습니다.

macOS:

```bash
shasum -a 256 08_PREMIERE/Show_VALIDATION.prproj
stat -f %z 08_PREMIERE/Show_VALIDATION.prproj
```

Windows PowerShell (`Get-FileHash`는 대문자를 출력하므로 `ToLower()`가 필요합니다):

```powershell
(Get-FileHash -Algorithm SHA256 .\08_PREMIERE\Show_VALIDATION.prproj).Hash.ToLower()
(Get-Item .\08_PREMIERE\Show_VALIDATION.prproj).Length
```

공통(Python):

```bash
python -c "import hashlib, pathlib, sys; p = pathlib.Path(sys.argv[1]); print(hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_size)" 08_PREMIERE/Show_VALIDATION.prproj
```

해시를 구한 뒤에는 Premiere에서 그 파일을 다시 저장하지 마세요. `project_path`에는 Premiere 자동 저장 사본이 아니라 직접 저장한 파일을 적습니다.

### 4.1 `source_immutability`: 검증 전후 비교

`source_immutability`는 검증 작업이 원래 프로젝트를 바꾸지 않았다는 증빙입니다. 검증이 끝난 뒤 한 번만 계산하면 "바뀌지 않았다"를 보여 줄 수 없으므로, 전후 두 번 계산해 비교합니다.

1. **검증 시작 전**: 원래 프로젝트(예: `08_PREMIERE/Show.prproj`)의 SHA-256과 크기를 위 방법으로 계산해 따로 적어 둡니다. 이 파일은 Premiere에서 열기 전에 계산합니다.
2. 파일 복사로 검증용 사본(`project_path`)을 만든 뒤 Premiere에서는 사본만 엽니다. `mac_original_project.opened_or_saved_during_validation=false`를 사실대로 유지하도록 원래 프로젝트는 열거나 저장하지 않습니다.
3. **검증과 사본 저장이 끝난 뒤**: 원래 프로젝트의 SHA-256과 크기를 다시 계산합니다.
4. 1번과 3번 값이 **둘 다 같을 때만** `source_immutability`에 `path`, 그 `sha256`, `size_bytes`를 적고 `unchanged`를 `true`로 둡니다.
5. 값이 다르면 원래 프로젝트가 바뀐 것입니다. `unchanged`를 `true`로 적지 말고, 원래 프로젝트를 버전 인덱스나 백업에서 확인한 뒤 검증을 다시 합니다.

엔진은 4번에 적은 해시·크기를 현재 파일과 다시 대조합니다. 검증 전 값은 엔진이 알 수 없으므로 1번 기록은 사람이 보관합니다.

## 5. 예시

[정식 예시 파일](../contracts/examples/premiere-subtitle-verification-v1.json)과 같은 구조입니다. 마지막 `verified_at`만 스키마 밖 선택 필드로 더했습니다. `project_id`, 해시, 크기는 자리표시 값이니 실제 값으로 바꾸세요.

```json
{
  "status": "verified",
  "project_id": "0123456789ab",
  "project_path": "08_PREMIERE/Show_VALIDATION.prproj",
  "sequence": "Show_ROUGHCUT",
  "sequence_duration": "00:12:34:15",
  "caption_track": { "type": "Subtitle", "name": "C1" },
  "cue_count": 218,
  "save_evidence": {
    "saved": true,
    "title_has_unsaved_marker": false,
    "sha256": "0000000000000000000000000000000000000000000000000000000000000001",
    "size_bytes": 1234567
  },
  "source_immutability": {
    "unchanged": true,
    "path": "08_PREMIERE/Show.prproj",
    "sha256": "0000000000000000000000000000000000000000000000000000000000000002",
    "size_bytes": 1200000
  },
  "observed_samples": [
    { "point": "start", "caption_visible": true, "video_visible": true },
    { "point": "middle", "caption_visible": true, "video_visible": true },
    { "point": "end", "caption_visible": true, "video_visible": true },
    { "point": "cut_boundary", "caption_visible": true, "video_visible": true }
  ],
  "mac_original_project": { "opened_or_saved_during_validation": false },
  "verified_at": "2026-12-02T14:30:00+09:00"
}
```

작성 후 확인:

```bash
vea verify <PROJECT>
vea handoff <PROJECT>
vea silence-split <PROJECT>
```

- `vea verify`가 쓰는 `10_REPORTS/validation.md`의 "Premiere 앱 검증"이 `미수행`이 아니면 스키마 검사와 프로젝트 대조를 모두 통과한 것입니다.
- `manifest.json`의 `compatibility.premiere_import_verified`까지 `true`로 반영하려면 `vea handoff <PROJECT>`를 실행합니다. `vea verify`만으로는 이 값이 바뀌지 않습니다.
- `vea silence-split`이 만든 `10_REPORTS/silence_split_validation.md`의 "기준본 검증 일치"가 `예`이면 분할 계획 쪽 대조를 통과한 것입니다.
- Python에서 `validate_premiere_subtitle_verification()`을 직접 불러 스키마 오류 목록을 볼 수 있습니다. 빈 목록이면 형식이 맞습니다. 이 함수를 부르는 CLI 명령은 아직 없습니다.

## 6. 흔한 오류

스키마 검사 오류 문구는 `validate_premiere_subtitle_verification()`이 돌려주는 메시지입니다(영문).

| 증상 | 원인 | 해결 |
| --- | --- | --- |
| `validation.md`의 Premiere 앱 검증이 계속 `미수행` | 스키마 검사 또는 프로젝트 대조 중 하나라도 실패 | 아래 항목과 3절 표를 한 줄씩 대조합니다 |
| `missing required field: ...` | 스키마 필수 필드 누락. 자주 빠지는 것: `source_immutability`, `observed_samples`, `mac_original_project` | 5절 예시 구조대로 채웁니다 |
| `cue_count must be an integer of at least 1` | 문자열·boolean·소수값 또는 1 미만 | 실제 자막 수를 대조해 정수값 JSON 숫자로 이행합니다 |
| `save_evidence.sha256 must be 64 lowercase hex characters` | PowerShell 대문자 출력을 그대로 붙임, 앞뒤 공백·끝 줄바꿈, 파일 이름까지 붙여 넣음 | 4절대로 소문자 64자만 적습니다 |
| `save_evidence.size_bytes must be a non-negative integer` | 문자열·boolean·소수값 또는 음수 | 실제 파일 크기를 대조해 바이트 단위 정수값 JSON 숫자로 이행합니다 |
| `caption_track.type must be 'Subtitle'` | `subtitle`, `Subtitles`, `SRT` 등 | 정확히 `Subtitle` |
| `observed_samples must show caption and video visible at: ...` | 네 지점 중 일부 누락, `point` 철자 오류(`cut-boundary` 등), `true` 대신 `"true"` | `start`, `middle`, `end`, `cut_boundary` 네 개를 boolean `true`로 적습니다 |
| `sequence_duration must look like HH:MM:SS:FF` | 숫자형 값, 프레임 자리 누락, 끝 줄바꿈 | 시퀀스 FPS와 Premiere 표시를 확인해 `HH:MM:SS:FF` 또는 `HH:MM:SS;FF` 문자열로 이행합니다. 초·프레임을 추정 변환하지 않습니다 |
| 스키마는 통과하는데 계속 `미수행` | 프로젝트 대조 실패: `project_id` 불일치, 경로가 프로젝트 밖이거나 파일 없음, 해시·크기가 현재 파일과 다름 | `project.json`의 `project_id`와 두 파일의 해시·크기를 다시 확인합니다 |
| `silence-split`: `Premiere 기준본 검증 리포트가 없습니다. --premiere-project와 --sequence-name을 지정하세요.` | 파일 부재 또는 구조·프로젝트 ID·경로·해시·크기 검사 실패 | 파일 이름과 위치(`10_REPORTS/premiere_subtitle_verification.json`), `status`를 확인합니다 |
| `silence-split`에서 `--premiere-project` 직접 지정 시: `Premiere 기준 프로젝트는 VEA 프로젝트 폴더 안에 있어야 합니다.` | `project_path`가 프로젝트 밖을 가리킴 | `.prproj`를 `08_PREMIERE`에 저장하고 상대 경로를 씁니다 |
| `silence-split` 코드 2, `verified_caption_count_mismatch` | `cue_count`와 입력 SRT 자막 수가 다름 | 입력이 `transcript_reviewed.srt`인지 확인하고 Premiere의 자막 수를 다시 셉니다 |
| 버전 목록에서 `verified`가 붙지 않음 | 해시·크기 불일치, 또는 `project_path`가 등록한 파일과 다름 | 등록한 파일과 같은 경로인지 확인하고 해시를 다시 계산합니다 |
| JSON을 읽지 못함 | 문법 오류(마지막 쉼표, 따옴표), UTF-8이 아닌 인코딩 | JSON 검사기로 확인하고 UTF-8로 저장합니다 |

숫자 문자열과 숫자형 `sequence_duration`은 자동으로 수용하지 않습니다. 기존 JSON을 보존하고 사본에서 실제 자막 수·파일 크기·시퀀스 FPS·Premiere 표시를 확인해 고친 뒤 다시 검증합니다. 자세한 순서는 [증빙 이행 절차](PREMIERE_EVIDENCE_MIGRATION.md)를 따릅니다. `cue_count`와 두 `size_bytes`의 정수값 숫자(`2.0` 포함)는 허용하지만 boolean과 소수값은 거부합니다.

`observed_samples`의 `point`에 배열을 넣으면 `observed_samples[0].point must be a non-empty string`처럼 오류 목록을 반환합니다. 해시와 `sequence_duration`에는 끝 줄바꿈을 넣지 마세요.

기본 `silence-split`에서 검수본이 누락되면 코드 2로 계획·manifest·checkpoint를 보류합니다. 검수본 확정 후 `vea silence-split <PROJECT> --overwrite`로 재생성하며 `resume`으로는 재개하지 않습니다.

기존 계획이 있고 검증 기준본의 `cue_count`와 입력 자막 수가 달라 분석이 보류되면, `--overwrite` 안내 전에 기존 계획·manifest·checkpoint에 `needs_review`를 기록합니다. `--overwrite` 없이 실행하면 기존 산출물 오류(코드 1)가 나올 수 있고 기존 `silence_split_validation.md`는 최신이 아닐 수 있습니다. 계획의 보류 상태를 확인하고 자막 수 불일치 원인을 해소한 뒤 `vea silence-split <PROJECT> --overwrite`로 계획과 보고서를 재생성합니다.

UXP는 검수본 기반 준비 완료 계획을 적용 시작 시 다시 읽고, 저장 대화상자가 닫힌 뒤 Save As 직전에도 다시 읽습니다. 각 시점에서 계획이 보류됐거나 준비 이후 바뀌었으면 중단합니다.
