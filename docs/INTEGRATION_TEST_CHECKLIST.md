# 통합 실기 테스트 체크리스트 (Windows + Premiere Pro 27.0)

**상태:** 검증 대기 (`PENDING_HOST_VALIDATION`). 아래 기대 결과는 코드와 자동 테스트에서 끌어낸 예상값이며 실기 결과가 아닙니다. 실제 결과는 §9 기록표에만 적습니다.

**전제:** `main`에는 PR #9~#16이 병합돼 있습니다(#14 VFR 보이스 이어받기·표준 FPS 병합 커밋 ac3a6a4, #16 Extension 등록기 병합 커밋 acd7ead, #15 `export-timeline-ir` squash 병합 커밋 5d7c678). 5d7c678 이후의 `main`(이 문서 PR #17 병합 뒤 권장)을 받은 Windows PC에서 한 번에 진행합니다. 5d7c678보다 앞선 `main`으로 하면 §1.3의 skip 수와 §3.6~3.7b의 기대 결과가 맞지 않습니다. 시작할 때 `git merge-base --is-ancestor 5d7c678 HEAD`가 코드 0인지 확인합니다.

**표기:** **A** = 명령만 실행하면 되는 자동 단계, **M** = 사람이 Premiere 조작·청취·눈 확인을 해야 하는 수동 단계. 코드 `0`은 성공, `2`는 검토 보류(needs_review, 실패 아님), `1`은 오류입니다. 반환 코드는 PowerShell에서 `$LASTEXITCODE`로 확인합니다.

**규칙:** 합성 미디어만 씁니다. 실제 영상·개인 파일·토큰은 저장소에 넣지 않고 증거는 로컬 Workspace에만 둡니다. 원본 파일은 단계 전후 SHA-256을 비교해 바뀌지 않았는지 확인합니다.

## 0. 준비 (M)

| # | 할 일 | 기대 결과 |
| --- | --- | --- |
| 0.1 | Windows 빌드, Premiere Pro 버전(27.0.x), UXP Developer Tool 버전, GPU·드라이버를 §9에 기록 | 기록 완료 |
| 0.2 | 설정 → 시스템 → 개발자용 → **개발자 모드** 켜기(symlink 테스트용). 켤 수 없으면 그대로 진행하고 §1에서 symlink skip 수(1.2의 2개, 1.3의 22개)를 기록 | 켜짐 또는 “불가” 기록 |
| 0.3 | 저장소 밖 작업 폴더를 정함. 예: `D:\VEA-IT\`(아래 `<IT>`). 저장소 안에는 프로젝트를 만들 수 없음 | 폴더 존재 |
| 0.4 | [자동 검증용 개발 환경 준비](WINDOWS_PRODUCTION.md#자동-검증용-개발-환경-준비)대로 venv와 editable 설치(방식 A) | `vea --version`이 `0.1.0` 출력 |
| 0.5 | Python·Node·FFmpeg·FFprobe 버전과 `git rev-parse HEAD`를 §9에 기록 | 기록 완료 |

## 1. 저장소 자동 검사 (A)

저장소 루트에서 실행합니다.

| # | 명령 | 기대 결과 |
| --- | --- | --- |
| 1.1 | `python tools/validate_contracts.py` | `contract validation: PASS` |
| 1.2 | `python -m unittest discover -s packages/python/tests -v` | `OK`(Extension 등록기 테스트 포함). 개발자 모드가 꺼져 있으면 symlink 케이스 2개가 skip |
| 1.3 | `python -m pytest engine/tests -q -rs` | 실패 0. Windows에는 FIFO가 없어 `test_timeline_ir_export.py`의 FIFO 케이스 2개가 항상 `FIFO는 POSIX 전용입니다`로 skip. 개발자 모드 켬: 그 2개만 skip. 끔: 추가로 symlink 케이스 22개(`test_output_guard.py` 4개, #15의 `test_timeline_ir_export.py` 별칭 보호 14개와 symlink 점유 거부 4개)가 `SKIPPED`이고 사유에 모두 `WinError 1314` 표시(이전 1~3차의 실패 4건이 skip으로 바뀌었는지 확인). 이 두 사유 밖의 skip이나 symlink 오류는 FAIL로 기록 |
| 1.4 | `npm test` | `fail 0` |
| 1.5 | `python tools/check_docs.py`, `python tools/check_public_hygiene.py`, `python tools/check_policy_integrity.py` | 셋 다 `PASS` |
| 1.6 | `vea doctor` | 코드 0, FFmpeg/FFprobe 경로 표시 |

## 2. 합성 미디어 만들기 (A)

`<IT>`에서 실행합니다. 결과 파일은 원본 역할을 하므로 만든 직후 SHA-256을 기록합니다(`Get-FileHash <파일> -Algorithm SHA256`).

```powershell
# CFR 29.97, 20초, 오디오 2개(Mic 440Hz, 3~5초와 11~13초는 무음 / Game 880Hz, 무음 없음)
# 무음은 -filter_complex로 Mic에만 겁니다. -af는 스트림 지정과 관계없이 모든 오디오에 적용돼 Game까지 무음이 됩니다.
ffmpeg -hide_banner -y -f lavfi -i "testsrc2=size=1280x720:rate=30000/1001:duration=20" -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=20" -f lavfi -i "sine=frequency=880:sample_rate=48000:duration=20" -filter_complex "[1:a]volume=enable='between(t,3,5)+between(t,11,13)':volume=0[mic]" -map 0:v -map "[mic]" -map 2:a -c:v libx264 -pix_fmt yuv420p -c:a aac -metadata:s:a:0 title=Mic -metadata:s:a:1 title=Game -t 20 cfr_src.mp4

# VFR: 앞 1초는 30fps, 이후 4프레임마다 1장, 원래 타임스탬프 유지, 오디오 2개
ffmpeg -hide_banner -y -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=10" -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=10" -f lavfi -i "sine=frequency=880:sample_rate=48000:duration=10" -map 0:v -map 1:a -map 2:a -vf "select='lt(n\,30)+not(mod(n\,4))'" -fps_mode vfr -c:v libx264 -pix_fmt yuv420p -c:a aac -t 10 vfr_src.mp4
```

CFR 생성 명령은 리뷰에서 실행해 지정 구간(3~5초·11~13초)에 Mic만 무음이 되고 Game은 계속 소리가 나는 것을 확인했습니다. Windows 실기 결과는 아니므로 3.3에서 다시 들어 봅니다.

| # | 확인 | 기대 결과 |
| --- | --- | --- |
| 2.1 | `vea inspect cfr_src.mp4 --output cfr_inspect.json` | 영상 FPS `30000/1001`, VFR 의심 `False`, 오디오 스트림 전체 인덱스 1·2와 각 이름/채널 표시, `cfr_inspect.json`의 `diagnostics`에 디코딩 오류 없음 |
| 2.2 | `vea inspect vfr_src.mp4` | VFR 의심 `True`, `r_frame_rate` 30, 평균 FPS는 30이 아닌 분수, CFR proxy 복구 안내 |

## 3. CFR 러프컷 흐름 (A, 3.3만 M)

```powershell
vea prepare --source <IT>\cfr_src.mp4 --instructions "00:00:01~00:00:05 유지`n00:00:08~00:00:12 유지" --project-dir <IT>\cfr_proj
```

| # | 명령·조작 | 기대 결과 |
| --- | --- | --- |
| 3.1 | 위 `prepare` | 코드 2(전사 대상 미선택). “미리듣기 6개 생성” 출력. `05_AUDIO\previews\`에 오디오 스트림 2개 × 시작 지점 3곳(0·4·7초, 각 12초)으로 미리듣기 6개, `03_ANALYSIS\media_preflight.json`, `04_ROUGHCUT\roughcut.xml`·`edit_map.json` 생성 |
| 3.2 | `edit_map.json` 확인 | `fps`가 `30000/1001`, `duration_frames` 240(4초 컷 2개) |
| 3.3 (M) | 미리듣기 6개를 들어 보고 Mic(440Hz, 중간 무음) 스트림 확인 | `audio_00_global_1_*` 3개는 440Hz에 무음 구간이 있고(0초 시작본은 3~5초·11초 이후, 4초 시작본은 처음 1초와 7~9초, 7초 시작본은 4~6초), `audio_01_global_2_*` 3개는 880Hz가 끊김 없이 이어짐. 전체 스트림 인덱스 1이 Mic |
| 3.4 (하위 호환) | `vea select-audio <IT>\cfr_proj --streams 1` → `vea resume <IT>\cfr_proj` | 둘 다 코드 0, `voice_selection.json`에서 전사/출력 모두 `[1]`, `legacy_fallback_used`가 true, `roughcut_voice.wav` 생성, XML에서 Mic 활성 |
| 3.4a (분리 선택) | 복사한 프로젝트에서 `vea select-audio <IT>\cfr_proj_split --transcribe-streams 1 --output-streams 2` → `vea resume <IT>\cfr_proj_split` | 전사 `[1]`, 출력 `[2]`; `roughcut_voice.wav`에는 Mic만 포함, XML에서는 Game만 활성 |
| 3.5 | `vea verify <IT>\cfr_proj` → `vea report <IT>\cfr_proj` | 둘 다 코드 0, `10_REPORTS\validation.md`·`codex_handoff.md` 갱신 |
| 3.6 | `vea export-timeline-ir <IT>\cfr_proj` | 코드 0, `04_ROUGHCUT\timeline_ir.json`. 트랙 `video-1`·`audio-1`·`audio-2`, 영상 클립 `(0,120)`·`(120,240)` 근처 정수 프레임, 파일 안에 로컬 절대 경로 없음 |
| 3.7 | 같은 명령을 한 번 더 | 코드 1, “이미 무언가가 있어 쓰지 않았습니다 … 새 경로를 --output으로 지정” 안내. `timeline_ir.json` 바이트·수정 시각 그대로 |
| 3.7a | 같은 명령에 `--overwrite` → 이어서 `--output <IT>\cfr_proj\04_ROUGHCUT\timeline_ir_v2.json` | 첫째는 코드 1, “`--overwrite`는 지원 중단” 안내, `timeline_ir.json` 그대로. 둘째는 코드 0, `timeline_ir_v2.json` 새로 생성. `04_ROUGHCUT\`에 `.*.vea-tmp` 폴더가 남지 않음 |
| 3.7b (선택) | FAT32·exFAT USB 같은 하드 링크 미지원 볼륨의 새 경로를 `--output`으로 지정 | 코드 1, `HardLinkUnsupportedError`와 NTFS 같은 볼륨의 다른 `--output` 경로 안내. 그 볼륨에 출력 파일과 임시 폴더가 생기지 않음 |
| 3.8 | `cfr_src.mp4` SHA-256 재확인 | 2단계 값과 같음 |

## 4. VFR → CFR proxy 흐름 (A) — 개선 (b)(c) 확인

```powershell
vea prepare --source <IT>\vfr_src.mp4 --instructions "00:00:00~00:00:04 유지" --project-dir <IT>\vfr_proj --audio-streams 1
```

| # | 명령 | 기대 결과 |
| --- | --- | --- |
| 4.1 | 위 `prepare` | 코드 2, `possible_vfr` 안내. 전사 `[1]`과 출력 `[1]`을 `03_ANALYSIS/pending_voice_selection.json`에 각각 기록, 파일 생성 |
| 4.2 | `vea cfr-proxy <IT>\vfr_src.mp4 --project-dir <IT>\vfr_proj` | 코드 0. “출력 FPS 30/1을 자동 선택했습니다(규칙 standard_r_frame_rate …)” 출력. `01_SOURCE\vfr_src_cfr_source-fps.mp4`와 `.vea-cfr-map.json` 생성, sidecar `fps_selection.mode`가 `auto` |
| 4.3 | `vea resume <IT>\vfr_proj` | 코드 0. VFR 원본에서 각각 고른 전사/출력 오디오 순번을 CFR proxy 글로벌 인덱스로 이어 적용. 다시 고를 필요 없음 |
| 4.4 | `04_ROUGHCUT\edit_map.json` | `fps`가 `30/1`(이전 1~3차의 1590/89 같은 값이 아님), `03_ANALYSIS\cfr_time_map.json` 존재 |
| 4.5 | 새 폴더로 `prepare ... --fps 25 --audio-streams 1` → `cfr-proxy`(`--fps` 없이) → `resume` | `cfr-proxy`가 “프로젝트 요청의 시퀀스 FPS 25로 CFR proxy를 만듭니다” 출력, 파일명 `_cfr_25-1.mp4`, `resume` 코드 0 |
| 4.6 | `vfr_src.mp4` SHA-256 재확인 | 2단계 값과 같음 |
| 4.7 | 새 폴더에서 4.1 후 `vfr_src.mp4`를 다른 VFR 파일로 바꿔치기(같은 경로)하고 `cfr-proxy` → `resume` | 보이스를 이어받지 않고 “CFR proxy를 만든 원본 내용이 보이스를 고른 원본과 다릅니다 … 트랙을 다시 선택하세요” 출력, 코드 2 |
| 4.8 | 4.7에서 `cfr-proxy` 직후, `resume` 전에 원래 `vfr_src.mp4`를 제자리에 되돌림 | 4.7과 같은 문구로 거부, 코드 2. proxy 옆 sidecar `source_fingerprint.sha256`이 바꿔치기한 파일의 해시와 같음 |

## 5. Premiere 27.0 수동 가져오기 (M)

| # | 조작 | 기대 결과 |
| --- | --- | --- |
| 5.1 | Premiere에서 새 프로젝트를 `<IT>\cfr_proj\08_PREMIERE\IT_ROUGHCUT.prproj`로 만들고, `File > Import`로 `04_ROUGHCUT\roughcut.xml` 가져오기 | 시퀀스 1개 생성, 오류 대화상자 없음 |
| 5.2 | 시퀀스 설정 확인 | 29.97fps, 1280×720 |
| 5.3 | 컷 위치를 `04_ROUGHCUT\cuts.csv`와 비교 | 컷 2개, 경계가 1프레임 이내로 일치 |
| 5.4 | 오디오 트랙 확인 | 원본 스트림 2개가 별도 트랙으로 들어옴. Mic 트랙에서 원본 3~5초 구간이 무음 |
| 5.5 | `vfr_proj`의 `roughcut.xml`도 같은 방법으로 가져오기 | 시퀀스 30fps, proxy 파일을 참조 |
| 5.6 | 저장 후 `vea project register <IT>\cfr_proj --file 08_PREMIERE\IT_ROUGHCUT.prproj --stage ROUGHCUT --set-current` | 코드 0 |

## 5A. R5 편집 가능한 인계 실기 대조 (M)

절차와 판정 기준은 [편집 가능한 Premiere 인계](PREMIERE_HANDOFF.md#3-실제-premiere-대조-절차-m)에 있습니다. 6.1의 검수본 SRT를 먼저 만들고, 같은 `cfr_proj`에서 진행합니다.

| # | 명령·조작 | 기대 결과 |
| --- | --- | --- |
| 5A.1 (A) | `vea premiere-handoff approve <IT>\cfr_proj --checkpoint 00:00:04:00 --source-checkpoint 12` | 코드 0, 승인 ID 출력. 원본 검사점이 잘린 구간이면 코드 2(다른 시각으로 다시) |
| 5A.2 (A) | `vea premiere-handoff build <IT>\cfr_proj` | 코드 0, `06_HANDOFF\premiere\<승인 ID>\`에 `roughcut.xml`, `roughcut_cut.srt`, `time_map.json`, `missing_media.json`, `expected_checks.json`, `observation_template.json`, `handoff_bundle.json`. `missing_media.json` 상태 `complete` |
| 5A.3 | `cfr_src.mp4`를 잠시 다른 이름으로 바꾸고 새로 승인·생성한 뒤 이름 원복 | `build` 코드 2, `missing_media.json`에 원본 `missing` |
| 5A.4 (M) | 새 Premiere 프로젝트 `08_PREMIERE\IT_HANDOFF.prproj`에 5A.2의 XML 가져오기 → SRT를 캡션 트랙으로 배치 → 저장 | 시퀀스 1개, 오류 대화상자 없음, 기존 `IT_ROUGHCUT.prproj`는 열지 않음 |
| 5A.5 (M) | `observation_template.json`을 `10_REPORTS\premiere_handoff_observation.json`으로 복사해 첫·중간·마지막 컷과 지정 검사점 2개의 원본 영상·음성 프레임, 자막 시작·끝 프레임, 트랙 순서·활성 상태, 음소거 범위, 환경·재현 절차·증거 위치 기록 | 빈 값 없음 |
| 5A.6 (A) | `vea premiere-handoff verify <IT>\cfr_proj --observation 10_REPORTS\premiere_handoff_observation.json` | 코드 0, `10_REPORTS\premiere_handoff_verification.json` 상태 `verified`. 모든 검사점 오차 1프레임 이하, 트랙 순서 A1 Mic → A2 Game, 음소거 범위 일치 |
| 5A.7 | 5A.6 뒤 `edit_map.json`을 바꾸는 `vea roughcut` 재실행 → `vea premiere-handoff build` | 코드 2, `APPROVAL_STALE`, 새 묶음 없음 |

## 6. 자막과 Smart Silence (A + M)

27.0에는 SRT로 캡션 트랙을 만드는 UXP API가 없으므로 캡션 배치는 수동입니다. 합성 음성에는 말이 없어 Whisper 전사 대신 검수본 SRT를 직접 만듭니다.

| # | 명령·조작 | 기대 결과 |
| --- | --- | --- |
| 6.1 (M) | `07_TRANSCRIPTS\transcript_reviewed.srt`를 메모장으로 작성: 큐 1 `00:00:00,000 --> 00:00:02,000`, 큐 2 `00:00:04,500 --> 00:00:07,500`, 텍스트는 아무 말 | UTF-8 파일 저장 |
| 6.2 (M) | Premiere에서 `IT_ROUGHCUT.prproj`를 `IT_SUBTITLE.prproj`로 새 이름 저장 → `File > Import`로 SRT를 가져와 캡션 트랙으로 배치 → 저장 | 캡션 트랙 1개, 큐 2개가 컷 위치와 맞게 보임 |
| 6.3 (M) | [자막 검증 JSON 작성 절차](PREMIERE_SUBTITLE_VERIFICATION.md)대로 `10_REPORTS\premiere_subtitle_verification.json` 작성 | 스키마 검증 통과(문서 §의 검사 명령) |
| 6.4 | `vea silence-split <IT>\cfr_proj` | 코드 0, `10_REPORTS\silence_split_plan.json` 등 4종 생성. 계획 `validation_status`가 `analysis_ready`, 클립 삭제 없음 |
| 6.5 | 검수본 SRT를 잠시 다른 이름으로 바꾸고 `vea silence-split <IT>\cfr_proj --overwrite` → 이름 원복 → 다시 `--overwrite` | 첫 실행은 코드 2(검수본 없음, 계획 보류). 원복 후 코드 0 |

## 7. UXP 패널 (M) — Razor 없음 확인

| # | 조작 | 기대 결과 |
| --- | --- | --- |
| 7.1 | Premiere 환경설정 Plugins에서 Developer Mode 켜고 재시작 → UXP Developer Tool에서 `integrations\premiere\uxp\silence-review\manifest.json` 추가·로드 | 패널 `VEA Silence Review` 열림 |
| 7.2 | `IT_SUBTITLE.prproj`와 해당 시퀀스를 열고 패널에서 `silence_split_plan.json` 선택 | 계획 검사 통과 메시지 |
| 7.3 | 패널 상태 문구 확인 | 27.0에서는 “Razor API 미노출: createRazorTrackAction=false …” 계열 문구, 트랙 선택 없이 마커 전용 모드. Razor가 보이면 버전과 함께 §9에 기록(예상과 다름) |
| 7.4 | **새 REVIEW 사본 저장 및 처리** → `08_PREMIERE`에 제안된 `*_REVIEW_*_KST.prproj`로 저장, 결과 JSON은 `10_REPORTS`에 저장 | 새 사본 생성. 복제 시퀀스에 후보마다 코멘트 마커, 클립 분할 0건. 결과 JSON `split_applied: false` |
| 7.5 | 기준본 `IT_SUBTITLE.prproj` SHA-256을 패널 실행 전후 비교 | 같음 |
| 7.6 | REVIEW 사본을 다시 열어 마커 위치를 눈으로 확인하고, 필요하면 편집자가 직접 Razor로 분할 | 마커가 무음 구간(원본 3~5초에 해당하는 타임라인 위치) 근처에 있음 |
| 7.7 | `vea project register <IT>\cfr_proj --file 08_PREMIERE\<REVIEW 이름>.prproj --stage REVIEW --source-version 08_PREMIERE\IT_SUBTITLE.prproj --set-current` → `vea project verify <IT>\cfr_proj` | 둘 다 코드 0 |

## 8. 복구·재개·Workspace (A + M)

| # | 명령·조작 | 기대 결과 |
| --- | --- | --- |
| 8.1 | 새 프로젝트로 3.1 `prepare`를 시작하고 진행 중 `Ctrl+C` → `vea resume` | 첫 실행 코드 130, 재개 후 완료된 단계 재사용, 원본 해시 불변 |
| 8.2 | `cfr_src.mp4`를 다른 폴더로 복사한 사본으로 `vea relink` 미리보기 → 적용([편집자 가이드 §6.5](EDITOR_GUIDE.md#65-원본-재연결-relink)) | `relink_backups\before-relink-*` 생성, XML·manifest의 원본 경로 갱신, 코드 0 또는 검토 보류 2 |
| 8.3 (M) | 외장 SSD에 `vea workspace init <드라이브> --apply` → 분리·다른 문자로 재연결 → `vea workspace resolve` | 같은 Workspace ID, 상대 경로 유지 |
| 8.4 | Extension 등록기: `extensions\local\sample\extension.json`에 계약 예시(`contracts\examples\contracts-v1.json`의 `ExtensionManifest`)와 `schemas\interview.json`·`assets\`를 만들고 `python packages\python\vea_extensions.py extensions\local --host host.json`(host.json은 아래 예시처럼 `CapabilityDeclaration` 객체의 JSON 배열) | 코드 0, `registered`에 `example.interview`. host.json을 `[]`로 바꾸면 코드 2·`CAPABILITY_UNAVAILABLE`. `{}`나 `null`로 바꾸면 코드 1, `extension registry: FAIL (... must contain a JSON array of CapabilityDeclaration objects, got object)`(`null`이면 `got null`), traceback 없음 |
| 8.5 (선택, A) | Whisper CPU 설치(`install-windows.ps1 -WithWhisper`) 뒤 `vea transcribe <IT>\cfr_proj` | 코드 0, 합성 음성이라 빈 전사 또는 짧은 오인식. 실행·체크포인트 확인용 |

§8.4의 `host.json` 예시(저장소의 계약 예시와 같은 형식, UTF-8로 저장):

```json
[
  {"capability_id": "timeline.insert_media", "version": "1.0.0", "required": true, "availability": "available"}
]
```

## 8A. R7 자가 설치·구매 시뮬레이션 (A + M)

[설치 안내(한국어)](INSTALL.ko.md)·[영어](INSTALL.en.md)만 보고 진행하며, 안내에 없는 조치를 했다면 그 내용을 기록합니다(안내 누락으로 FAIL). 결제는 저장소의 시뮬레이터로 대신하고, 실제 판매처 결제·메일 발송은 판매처 연동 후 같은 단계로 다시 확인합니다. 시험용 키·라이선스 파일은 `<IT>\store\` 같은 저장소 밖 폴더에만 둡니다.

| # | 명령·조작 | 기대 결과 |
| --- | --- | --- |
| 8A.1 (M) | VEA를 설치한 적 없는 사용자 계정에서 안내 2단계 설치 스크립트 실행 | 설치 끝에 `vea setup check` 결과 출력. 실패 항목이 있으면 화면의 해결 방법만으로 해결 |
| 8A.2 | `vea setup check` → `vea setup check --lang en` → FFmpeg를 PATH에서 잠시 빼고 다시 실행 | 처음 둘은 코드 0(경고 허용). PATH에서 뺀 경우 코드 2, `FFMPEG_MISSING`·`FFPROBE_MISSING`과 설치 방법 표시. 원복 후 코드 0 |
| 8A.3 | `vea sample create <IT>\sample --run` | 코드 0, `project\04_ROUGHCUT\roughcut.xml`, 마지막 줄 `검증 상태: 자동 검사 통과`. 같은 명령 재실행은 코드 2 `SAMPLE_TARGET_NOT_EMPTY`, 기존 파일 그대로 |
| 8A.4 (M) | 8A.3의 XML을 Premiere에서 가져오기 | 컷 3개(원본 0–2초, 3–5초, 6–8초), 오디오 트랙 2개 |
| 8A.5 | `vea diagnostics export --output <IT>\diag.zip --project-dir <IT>\sample\project` → `--yes`를 붙여 다시 | 첫째 코드 2, 파일 없음. 둘째 코드 0. ZIP 안에 `.mkv`·`.wav`·`instructions`·사용자 이름·`<IT>` 경로 문자열이 없음(압축을 풀어 검색) |
| 8A.6 | `python tools\license_store_simulator.py init --dir <IT>\store` → `issue --edition trial --output <IT>\trial.json` → `VEA_LICENSE_SANDBOX_KEYRING`를 `<IT>\store\keyring.json`으로 설정 → `vea license activate <IT>\trial.json` → `vea license status` | 코드 0, `trial [sandbox] 인증됨`, 남은 일수 14 |
| 8A.7 (M) | 네트워크(Wi-Fi·LAN)를 끄고 `vea license status` → `vea roughcut <IT>\sample\project` | 둘 다 코드 0 |
| 8A.8 | `vea license machine-code` 값으로 `issue --edition standard --machine-code <값> --output <IT>\purchased.json` → `vea license activate <IT>\purchased.json` → 다른 컴퓨터에서 같은 파일 인증 | 이 컴퓨터는 코드 0 `standard`. 다른 컴퓨터는 코드 3 `LICENSE_MACHINE_MISMATCH`와 기기 변경 안내 |
| 8A.9 | 판매처 연동 후: 실제 시험판 신청·구매 → 메일의 라이선스 파일로 8A.6–8A.8 반복 | 판매자에게 연락하지 않고 완료. **판매처 연동 전까지 검증 대기** |

## 9. 실행 기록표

| 항목 | 기록 |
| --- | --- |
| 실행 일시 / 담당 | 검증 대기 |
| Windows 빌드 / 개발자 모드 | 검증 대기 |
| Premiere Pro 빌드 / UXP Developer Tool | 검증 대기 |
| Git SHA / Python / Node / FFmpeg / FFprobe | 검증 대기 |
| 합성 입력 SHA-256(전·후) | 검증 대기 |

| 단계 | 결과(PASS / FAIL / SKIPPED(사유)) | 실제 코드·관찰 | 증거(로컬 상대 경로) |
| --- | --- | --- | --- |
| 0 준비 | 검증 대기 | | |
| 1 저장소 자동 검사 | 검증 대기 | | |
| 2 합성 미디어 | 검증 대기 | | |
| 3 CFR 러프컷 | 검증 대기 | | |
| 4 VFR → CFR proxy | 검증 대기 | | |
| 5A R5 인계 실기 대조 | 검증 대기 | | |
| 5 Premiere 가져오기 | 검증 대기 | | |
| 6 자막·Smart Silence | 검증 대기 | | |
| 7 UXP 패널 | 검증 대기 | | |
| 8 복구·Workspace·Extension | 검증 대기 | | |
| 8A R7 자가 설치·구매 시뮬레이션 | 검증 대기 | | |

기대와 다른 결과는 FAIL로 적고 재현 단계·화면 문구·반환 코드를 함께 남깁니다. 미실행 항목을 PASS로 적지 않습니다. 세부 relink·출력 보호 시나리오는 [Windows 호스트 검증표](WINDOWS_HOST_VALIDATION_CHECKLIST.md)의 P2 리허설 순서를 추가로 따릅니다.
