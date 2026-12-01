# Premiere 자막 검증 JSON 작성 절차

> **메모: 스키마 확정 시 맞춤 예정.** `premiere_subtitle_verification.json`의 공식 JSON Schema는 아직 없습니다(작업 중). 이 문서는 현재 코드의 검사 조건을 기준으로 씁니다. 스키마가 확정되면 필드 이름, 필수 여부, 예시를 스키마에 맞춰 고칩니다.

기준 코드:

- `engine/src/vea/package.py`의 `_has_verified_premiere_subtitles()` (전달 패키지 검증)
- `engine/src/vea/cli.py`의 `_command_silence_split()` (`vea silence-split`의 기준본 선택)
- `engine/src/vea/versioning.py`의 `_verified_evidence()` (버전 인덱스의 `verified` 표시)

전체 흐름은 [EDITOR_GUIDE.md](EDITOR_GUIDE.md)를 봅니다.

## 1. 이 파일이 하는 일

`<PROJECT>/10_REPORTS/premiere_subtitle_verification.json`은 "이 `.prproj` 파일에서 SRT 자막을 가져와 화면에 보이는 것까지 확인했다"는 사람의 증빙입니다. 이 파일을 만드는 `vea` 명령은 없습니다. 사람이 Premiere에서 확인한 뒤 직접 작성합니다.

세 곳에서 읽습니다.

| 읽는 곳 | 쓰는 필드 | 결과 |
| --- | --- | --- |
| `vea silence-split` | `status`, `project_path`, `save_evidence.sha256`, `save_evidence.size_bytes`, `sequence`, `sequence_duration`, `cue_count`, `caption_track.name` | 기준 `.prproj`, 시퀀스 이름, 길이, 캡션 트랙 이름을 자동으로 정하고, 자막 수가 다르면 needs_review로 멈춥니다 |
| 전달 패키지 검증 (`prepare`, `handoff`, `verify`, `relink` 등) | 아래 2절의 **모든** 필드 | `manifest.json`의 `compatibility.premiere_import_verified`, `validation.md`와 `codex_handoff.md`의 "Premiere 앱 검증" 상태 |
| 버전 인덱스 (`vea project ...`) | `status`, `project_path`, `save_evidence.sha256`, `save_evidence.size_bytes`, `verified_at` | 해당 `.prproj` 버전을 `verified`로 표시합니다 |

전달 패키지 검증이 가장 엄격합니다. `silence-split`에 필요한 필드만 채우면 분할 계획은 만들어지지만, 패키지 쪽에서는 "미수행"으로 남습니다.

## 2. 언제 작성하나

- **`vea silence-split` 실행 전**에 작성합니다. 이 파일이 없으면 `silence-split`은 `--premiere-project`와 `--sequence-name`을 직접 받아야 합니다.
- 순서: 자막 검수로 `transcript_reviewed.srt` 확정 → Premiere에서 SRT 가져오기·확인 → `.prproj` 저장 → **이 JSON 작성** → `vea silence-split`.
- `.prproj`를 다시 저장하면 해시가 바뀌므로 JSON의 해시와 크기를 다시 계산해야 합니다.

## 3. 필드

| 필드 | 형식 | 의미와 값 구하는 법 | 검사하는 곳 |
| --- | --- | --- | --- |
| `status` | 문자열 `"verified"` | 확인을 마쳤을 때만 `"verified"`. 다른 값이면 세 곳 모두 무시합니다 | 전부 |
| `project_id` | 문자열 | `<PROJECT>/project.json`의 `project_id` 값을 그대로 복사 | 패키지 |
| `project_path` | 프로젝트 기준 상대 경로, `/` 구분 | 자막을 확인하고 저장한 `.prproj`. 예: `08_PREMIERE/Show_SUBTITLE_CHECK.prproj`. 프로젝트 폴더 밖이면 무시됩니다 | 전부 |
| `sequence` | 문자열 | 확인한 시퀀스 이름(Premiere 표시 그대로) | silence-split |
| `sequence_duration` | `HH:MM:SS:FF` 또는 드롭프레임 `HH:MM:SS;FF` | Premiere 시퀀스 길이 타임코드. 선택 항목이지만 형식이 틀리면 `silence-split`이 실패합니다 | silence-split |
| `cue_count` | 정수, 1 이상 | Premiere 캡션 트랙의 자막 개수. `silence-split` 입력 SRT의 자막 수와 같아야 합니다 | 패키지, silence-split |
| `caption_track.name` | 문자열 | 캡션 트랙 이름(예: `C1`) | silence-split |
| `caption_track.type` | 문자열 `"Subtitle"` | 캡션 트랙 형식. 대소문자까지 정확히 `Subtitle` | 패키지 |
| `save_evidence.saved` | `true` | 저장을 마쳤는지 | 패키지 |
| `save_evidence.title_has_unsaved_marker` | `false` | 저장 후 Premiere 창 제목에 미저장 표시(`*`)가 없었는지 | 패키지 |
| `save_evidence.sha256` | 소문자 16진수 64자 | `project_path` 파일의 SHA-256(4절) | 전부 |
| `save_evidence.size_bytes` | 정수 | `project_path` 파일 크기(바이트) | 전부 |
| `save_evidence.last_write_time_utc` | ISO 8601 문자열 | 선택. `verified_at`이 없을 때 버전 인덱스가 확인 시각으로 씁니다 | 버전 인덱스 |
| `source_immutability.path` | 프로젝트 기준 상대 경로 | 검증 작업 **전** 기준본 `.prproj`(예: 러프컷 XML을 가져와 저장한 파일). 프로젝트 안에 있어야 합니다 | 패키지 |
| `source_immutability.sha256` | 소문자 16진수 64자 | 위 파일의 현재 SHA-256 | 패키지 |
| `source_immutability.size_bytes` | 정수 | 위 파일 크기 | 패키지 |
| `source_immutability.unchanged` | `true` | 검증 중 기준본을 바꾸지 않았음을 확인 | 패키지 |
| `observed_samples` | 배열 | 화면 확인 지점 목록. `point`가 `start`, `middle`, `end`, `cut_boundary` 네 개를 모두 포함하고, 각 항목의 `caption_visible`과 `video_visible`이 `true`여야 합니다 | 패키지 |
| `mac_original_project.opened_or_saved_during_validation` | `false` | 다른 컴퓨터의 원래 프로젝트를 검증 중 열거나 저장하지 않았음. 필드 이름이 특정 운영 시나리오(Windows에서 검증, Mac 원본)에 묶여 있습니다. 스키마 확정 때 바뀔 수 있습니다 | 패키지 |
| `verified_at` | ISO 8601 문자열 | 선택. 확인 시각 | 버전 인덱스 |

## 4. 해시와 크기 구하기

프로젝트 폴더에서 실행합니다. 결과의 해시는 **소문자**로 적습니다.

macOS:

```bash
shasum -a 256 08_PREMIERE/Show_SUBTITLE_CHECK.prproj
stat -f %z 08_PREMIERE/Show_SUBTITLE_CHECK.prproj
```

Windows PowerShell (`Get-FileHash`는 대문자를 출력하므로 `ToLower()`가 필요합니다):

```powershell
(Get-FileHash -Algorithm SHA256 .\08_PREMIERE\Show_SUBTITLE_CHECK.prproj).Hash.ToLower()
(Get-Item .\08_PREMIERE\Show_SUBTITLE_CHECK.prproj).Length
```

공통(Python):

```bash
python -c "import hashlib, pathlib, sys; p = pathlib.Path(sys.argv[1]); print(hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_size)" 08_PREMIERE/Show_SUBTITLE_CHECK.prproj
```

해시를 구한 뒤에는 Premiere에서 그 파일을 다시 저장하지 마세요. `project_path`에는 Premiere 자동 저장 사본이 아니라 직접 저장한 파일을 적습니다.

## 5. 예시

해시와 크기는 자리표시 값입니다. 실제 값으로 바꾸세요.

```json
{
  "status": "verified",
  "project_id": "0123456789ab",
  "project_path": "08_PREMIERE/Show_SUBTITLE_CHECK.prproj",
  "sequence": "Show_ROUGHCUT",
  "sequence_duration": "00:12:34:15",
  "cue_count": 218,
  "caption_track": {
    "name": "C1",
    "type": "Subtitle"
  },
  "save_evidence": {
    "saved": true,
    "title_has_unsaved_marker": false,
    "sha256": "<project_path 파일의 SHA-256, 소문자 64자>",
    "size_bytes": 1234567,
    "last_write_time_utc": "2026-12-02T05:30:00Z"
  },
  "source_immutability": {
    "path": "08_PREMIERE/Show_ROUGHCUT.prproj",
    "sha256": "<기준본 파일의 SHA-256, 소문자 64자>",
    "size_bytes": 1200000,
    "unchanged": true
  },
  "observed_samples": [
    {"point": "start", "caption_visible": true, "video_visible": true},
    {"point": "middle", "caption_visible": true, "video_visible": true},
    {"point": "end", "caption_visible": true, "video_visible": true},
    {"point": "cut_boundary", "caption_visible": true, "video_visible": true}
  ],
  "mac_original_project": {
    "opened_or_saved_during_validation": false
  },
  "verified_at": "2026-12-02T14:30:00+09:00"
}
```

작성 후 확인:

```bash
vea verify <PROJECT>
vea silence-split <PROJECT>
```

- `vea verify`가 쓰는 `10_REPORTS/validation.md`의 "Premiere 앱 검증"이 `미수행`이 아니면 패키지 검사를 통과한 것입니다.
- `vea silence-split`이 만든 `10_REPORTS/silence_split_validation.md`의 "기준본 검증 일치"가 `예`이면 분할 계획 쪽 대조를 통과한 것입니다.

## 6. 흔한 오류

| 증상 | 원인 | 해결 |
| --- | --- | --- |
| `silence-split`: `Premiere 검증 리포트의 파일 해시가 현재 기준본과 다릅니다.` | JSON 작성 후 `.prproj`를 다시 저장했거나, 해시·크기를 잘못 적음 | 4절로 다시 계산해 `save_evidence`를 고칩니다 |
| `silence-split`: `Premiere 기준본 검증 리포트가 없습니다.` | 파일이 없거나 `status`가 `verified`가 아니거나 `project_path`가 비어 있음 | 파일 이름과 위치(`10_REPORTS/premiere_subtitle_verification.json`), `status`를 확인합니다 |
| `silence-split`: `Premiere 기준 프로젝트는 VEA 프로젝트 폴더 안에 있어야 합니다.` | `project_path`가 프로젝트 밖을 가리킴 | `.prproj`를 `08_PREMIERE`에 저장하고 상대 경로를 씁니다 |
| `silence-split`: `Premiere 시퀀스 길이 타임코드를 읽을 수 없습니다` | `sequence_duration` 형식 오류(초 단위 숫자, 프레임 자리 누락 등) | `HH:MM:SS:FF`로 고치거나 필드를 빼고 `--sequence-duration`(초)을 줍니다 |
| `silence-split` 코드 2, `verified_caption_count_mismatch` | `cue_count`와 입력 SRT 자막 수가 다름. 입력이 `transcript_reviewed.srt`가 아닌 다른 파일로 잡혔을 수 있음 | `--input-srt 07_TRANSCRIPTS/transcript_reviewed.srt`를 명시하고 Premiere의 자막 수를 다시 셉니다 |
| `validation.md`의 Premiere 앱 검증이 계속 `미수행` | 패키지 쪽 필드 중 하나라도 조건을 못 맞춤. 자주 틀리는 것: `project_id` 불일치, `caption_track.type` 대소문자, 해시 대문자, `size_bytes`를 문자열로 적음, `observed_samples` 네 지점 중 누락, `source_immutability.path` 파일이 없음 | 3절 표를 한 줄씩 대조합니다 |
| 버전 목록에서 `verified`가 붙지 않음 | 해시·크기 불일치, 또는 `project_path`가 등록한 파일과 다름 | 등록한 파일과 같은 경로인지 확인하고 해시를 다시 계산합니다 |
| JSON을 읽지 못함 | 문법 오류(마지막 쉼표, 따옴표), UTF-8이 아닌 인코딩 | JSON 검사기로 확인하고 UTF-8로 저장합니다 |
