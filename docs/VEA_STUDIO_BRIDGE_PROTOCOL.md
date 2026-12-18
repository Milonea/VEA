# VEA Studio 브리지 프로토콜 `vea-studio-bridge-v1`

기준일 2026-12-18. AMO-28 / GUI-03(Studio Bridge 정식 구현)의 1차 통합 알파 계약입니다. VEA Studio 데스크톱 호스트(GUI-01 권장안: PySide6)가 별도 프로세스로 띄운 Python 엔진과 주고받는 메시지 규칙을 정합니다. GUI-01 기술 검증의 실험용 `vea-studio-bridge-v0`([기술 검증 문서](VEA_STUDIO_GUI_01_TECH_SPIKE.md))를 대체하되 v0 메서드는 그대로 유지합니다.

| 항목 | 위치 |
| --- | --- |
| 서버(프레이밍·디스패치·작업·메타·v0 메서드) | `engine/src/vea/studio_bridge.py` |
| v1 엔진 메서드(기존 엔진·CLI 재사용) | `engine/src/vea/studio_bridge_methods.py` |
| v0 호환 테스트 | `engine/tests/test_studio_bridge.py` |
| v1 단위·실제 프로세스 통합 테스트 | `engine/tests/test_studio_bridge_v1.py` |
| 실행 | `python -m vea.studio_bridge` (인자 없음) |

상태 표기: **CI**(저장소 테스트로 매 PR 확인), **실측**(개발 Mac에서 직접 확인), **검증 대기**(실기 필요, 통과로 보지 않음).

## 1. 버전 정책

- 브리지는 한 가지 프로토콜 `vea-studio-bridge-v1`만 말합니다. v1은 v0의 **상위 집합**입니다. v0 메서드 7개(`bridge.hello`, `bridge.ping`, `bridge.shutdown`, `job.cancel`, `job.simulate`, `media.probe`, `media.waveform`)의 매개변수, 결과 필드, `progress` 알림, 응답 순서, 오류 코드는 바뀌지 않습니다. v1은 **필드와 메서드를 추가만** 합니다(예: v0 결과 객체에 `meta`, `job.cancel` 결과에 `job_id`·`state`가 붙음). 결과를 통째로 같은지 비교하던 v0 호스트는 추가 필드를 무시하도록 바꿔야 합니다.
- `bridge.ready` 알림과 `bridge.hello` 결과에 `protocol: "vea-studio-bridge-v1"`, `compatible_protocols: ["vea-studio-bridge-v0"]`가 들어 있습니다. 호스트는 `protocol`이 자신이 아는 값이거나 `compatible_protocols`에 자신이 쓰는 버전이 있으면 연결을 유지합니다.
- 호스트는 `bridge.hello`에 `protocol`을 넣어 버전을 확인할 수 있습니다. 지원하지 않는 값이면 `-32009`(`PROTOCOL_UNSUPPORTED`)로 거부합니다.
- 기존 필드의 의미를 바꾸거나 필드·메서드를 없애는 변경은 `vea-studio-bridge-v2`로 올립니다. 이 프로토콜은 아직 `contracts/`의 버전 계약 스키마에 넣지 않았습니다(알파). 호스트 구현이 안정되면 JSON Schema 계약으로 옮깁니다.

## 2. 전송·프레이밍

- stdin/stdout에 JSON-RPC 2.0 메시지를 한 줄에 하나씩(NDJSON) 보냅니다. 입력은 UTF-8, 출력은 ASCII로 이스케이프한 JSON입니다(Windows 코드 페이지·파이프 인코딩 문제 회피). `\n`이 구분자이고 `\r\n`도 받습니다.
- stdout에는 프로토콜 프레임만 나옵니다. 브리지는 시작할 때 `sys.stdout`을 stderr로 돌려 엔진 `print`가 스트림을 깨지 않게 합니다. 로그는 stderr입니다(CI).
- 시작하면 `bridge.ready` 알림을 한 번 보냅니다: `{protocol, compatible_protocols, engine_version, session_id}`.
- `bridge.shutdown` 또는 stdin EOF에서 실행 중인 작업을 모두 취소하고(엔진 하위 프로세스 포함) 종료 코드 0으로 끝납니다.
- 한글·공백이 들어간 경로를 매개변수와 결과에 그대로 씁니다. 엔진 하위 프로세스는 인자 목록(셸 미사용)과 `PYTHONIOENCODING=utf-8`, `PYTHONUTF8=1`로 띄웁니다(CI: 한글·공백 경로로 프로젝트 생성부터 인계 묶음까지).

## 3. 요청 ID와 작업 ID

- 요청 `id`(정수 또는 문자열)는 **호스트 것**입니다. 응답 하나에만 쓰입니다. `id`가 없는 메시지는 알림으로 보고 응답하지 않습니다(작업 메서드는 시작하지 않음).
- `job_id`(문자열, `job-<session_id>-<번호>`)는 **브리지 것**입니다. v1 작업 메서드는 요청을 받는 즉시 `{job_id, state: "running", method, project_dir, meta}`로 응답하고, 그 뒤 작업 소식은 모두 `job_id`로 보냅니다.
  - `job.progress` 알림: `{job_id, request_id, job_seq, fraction, stage, message, meta}`. `fraction`은 0~1 또는 `null`(진행률을 계산할 수 없음). 같은 작업 안에서 줄어들지 않습니다. 50 ms보다 촘촘한 알림은 합치되 단계(`stage`)가 바뀌거나 1.0이면 항상 보냅니다.
  - `job.finished` 알림: 작업마다 **정확히 한 번**, `{job_id, request_id, job_seq, method, state, result | error, meta}`. `state`는 `succeeded`·`failed`·`cancelled`입니다.
  - `job.finished` 뒤에는 그 작업에 관한 프레임을 보내지 않습니다. 브리지는 작업마다 잠금을 두고 종료 표시 뒤의 진행률을 버립니다(CI: 단위 테스트와 실제 프로세스 취소 테스트).
- v0 작업(`media.waveform`, `job.simulate`)은 v0 방식 그대로입니다. 요청 `id`로 `progress` 알림(`{id, fraction, stage}` + 추가 `job_id`, `job_seq`)을 보낸 뒤 그 요청에 한 번 응답합니다.
- `job.cancel`: `{job_id}`(v1) 또는 `{id}`(v0, 요청 ID)를 받습니다. 결과는 `{cancelled, job_id, state, reason?}`이고 `reason`은 `not_found`·`already_finished`·`not_cancellable`입니다. 취소된 작업은 `job.finished`(`state: "cancelled"`, `error.code: -32800`)로 끝납니다. v0 작업은 원래 요청이 `-32800` 오류 응답으로 끝납니다.
- `job.status {job_id}`는 작업 스냅숏(`state`, `job_seq`, `fraction`, `stage`, 결과·오류)을, `job.list {active_only?}`는 이 세션의 작업 목록을 돌려줍니다. 끝난 작업은 최근 200개까지 기억합니다.

## 4. 늦은 응답 방지 메타

모든 v1 결과·오류(`error.data.meta`)·알림에 `meta`가 붙습니다.

| 필드 | 뜻 |
| --- | --- |
| `protocol` | `vea-studio-bridge-v1` |
| `session_id` | 브리지 프로세스마다 새 값. 브리지를 다시 띄웠는지 알아내는 데 씀 |
| `seq` | 브리지가 보낸 프레임의 전역 순번(실제 전송 순서대로 증가) |
| `project_epoch` | 이 요청(또는 작업)을 **받았을 때**의 프로젝트 세대 |
| `current_project_epoch` | 이 프레임을 **보낼 때**의 프로젝트 세대 |
| `request_id`, `job_id`, `job_seq` | 해당 요청·작업 식별자와 작업 안의 상태 순번 |

- `project.open`·`project.create`가 성공할 때마다 프로젝트 세대가 1 올라갑니다. 호스트 규칙: `meta.project_epoch`가 현재 화면의 세대와 다르면 그 응답·알림으로 화면을 바꾸지 않습니다. 같은 작업 안에서는 `job_seq`가 이미 본 값 이하인 프레임을 버립니다. `session_id`가 바뀌면 이전 세션의 모든 작업을 끝난 것으로 봅니다.
- 호스트는 요청에 `expect_project_epoch`를 넣을 수 있습니다. 브리지가 받을 때의 세대와 다르면 실행하지 않고 `-32005`(`STALE_PROJECT_EPOCH`, `expected_project_epoch`, `current_project_epoch`)로 거부합니다. 프로젝트를 바꾼 직후 이전 화면에서 출발한 요청이 새 프로젝트에 적용되는 것을 막습니다(CI).
- `project_dir`을 생략하면 **요청을 받은 시점에** 열려 있던 프로젝트를 씁니다. 브리지는 세대 확인과 이 경로 확정을 같은 잠금 안에서 하고, 작업 스레드에는 확정된 경로만 넘깁니다. 그래서 A에서 받은 `handoff.build`가 실행되기 전에 B가 열려도 A에만 씁니다(CI: `test_delayed_call_keeps_the_project_open_at_acceptance`). 열린 프로젝트가 없으면 `PROJECT_NOT_OPEN`입니다.

## 5. 오류 응답

엔진 안의 예외는 브리지 전체를 멈추지 않습니다. 메서드마다 예외를 잡아 아래 형식으로 돌려주고 다음 요청을 계속 받습니다(CI: `RuntimeError`, `SystemExit`를 일부러 일으킨 뒤 `bridge.ping` 응답 확인). 파이프라인 작업은 엔진 CLI를 하위 프로세스로 돌리므로 그쪽이 죽어도 브리지는 남습니다.

```json
{"code": -32003, "message": "Engine command failed",
 "data": {"error_code": "ENGINE_COMMAND_FAILED", "exit_code": 1, "exception_type": "ValueError",
          "detail": "...", "recovery_code": "UNEXPECTED_ERROR", "stderr_tail": ["..."], "meta": {"...": "..."}}}
```

| 코드 | `error_code` 예 | 뜻 |
| --- | --- | --- |
| -32700 / -32600 / -32601 / -32602 | — / — / — / `INSTRUCTIONS_REQUIRED`, `APPROVAL_CONFIRMATION_REQUIRED` | JSON-RPC 파싱·요청·메서드·매개변수 오류 |
| -32603 | `ENGINE_EXCEPTION` | 예상하지 못한 엔진 예외(`exception_type`, `detail`, `recovery_code: UNEXPECTED_ERROR`) |
| -32001 | `MEDIA_NOT_FOUND`, `MEDIA_TOOL_FAILED`, `AUDIO_STREAM_NOT_FOUND`, `FFMPEG_DECODE_FAILED` | 미디어 |
| -32002 | `PROJECT_NOT_FOUND`, `PROJECT_NOT_OPEN`, `PROJECT_EXISTS`, `PROJECT_METADATA_INVALID`, `PROJECT_SOURCE_MISSING`, `FILE_NOT_FOUND` | 프로젝트 |
| -32003 | `ENGINE_COMMAND_FAILED`, `ENGINE_REJECTED` | 엔진 CLI 실패(종료 코드·`vea recover` 코드 포함) 또는 엔진이 거부한 입력(`ValueError` 등) |
| -32004 | `PROJECT_BUSY` | 같은 프로젝트에 쓰기 작업이 이미 실행 중(`job_id` 포함) |
| -32005 | `STALE_PROJECT_EPOCH` | 4절 |
| -32006 | `PLAN_CHANGED`, `APPROVAL_MISMATCH`, `HANDOFF_ON_HOLD`, R5 승인 오류 코드(`APPROVAL_REQUIRED`, `APPROVAL_STALE` 등) | 인계 승인·생성 거부(`changed_fields` 포함, `APPROVAL_MISMATCH`는 6.4.1) |
| -32007 | `LICENSE_REQUIRED` | 판매 빌드에서 라이선스 확인 실패(`recovery_code`) |
| -32008 | `JOB_NOT_FOUND` | 모르는 `job_id` |
| -32009 | `PROTOCOL_UNSUPPORTED` | 1절 |
| -32800 | — | 취소됨(LSP `RequestCancelled`와 같은 값) |

`recovery_code`는 `vea recover <코드>`의 코드와 같습니다. 엔진 CLI가 stderr에 남긴 `vea recover CODE` 줄을 그대로 옮깁니다.

## 6. 메서드

종류: **즉시**(읽기 스레드에서 바로 응답), **호출**(작업 스레드에서 실행 후 한 번 응답, 읽기 스레드를 막지 않음), **작업**(3절의 `job_id` 흐름), **v0 작업**.

### 6.1 연결·작업 관리

| 메서드 | 종류 | 매개변수 | 결과 |
| --- | --- | --- | --- |
| `bridge.hello` | 즉시 | `protocol?` | `protocol`, `compatible_protocols`, `engine_version`, `session_id`, `python`, `platform`, `machine`, `methods`, `job_methods`, `tools`, `capabilities`(6.1.1) |
| `bridge.ping` | 즉시 | `echo?` | `{pong, echo, t}` |
| `bridge.shutdown` | 즉시 | — | `{stopping: true}` |
| `job.cancel` | 즉시 | `job_id` 또는 `id` | 3절 |
| `job.status` / `job.list` | 즉시 | `job_id` / `active_only?` | 3절 |

#### 6.1.1 `capabilities`

`bridge.hello` 결과의 `capabilities`는 메서드 이름을 키로, 그 메서드가 받는 **선택 기능** 이름 목록을 값으로 둡니다. 메서드가 있는지는 `methods`로, 같은 메서드의 추가 매개변수를 쓸 수 있는지는 `capabilities`로 확인합니다. v1 안에서는 항목을 추가만 하고 빼지 않습니다.

```json
"capabilities": {"handoff.build": ["expected_approval_id", "expected_plan_id"]}
```

`capabilities`가 없거나 `handoff.build` 항목에 `expected_approval_id`가 없는 브리지(이 기능 이전 빌드)는 그 매개변수를 모르는 채 무시하고 묶음을 만들 수 있습니다. 호스트는 지원을 확인한 뒤에만 이 대조에 기대야 합니다.

### 6.2 프로젝트·미디어

| 메서드 | 종류 | 매개변수 | 동작(재사용하는 엔진 코드) |
| --- | --- | --- | --- |
| `project.create` | 호출 | `project_dir`, `title?`, `source?` | `project.initialize_project`로 표준 폴더와 `project.json`을 만들고 엽니다. `project.json`이 이미 있으면 `PROJECT_EXISTS`로 거부합니다(기존 프로젝트를 덮어쓰거나 넘겨받지 않음). 코드 저장소 안 경로 거부는 엔진 규칙 그대로입니다. |
| `project.open` | 호출 | `project_dir` | `project.json`이 있는 폴더를 열고 세대를 올립니다. 결과 `{project, project_epoch}` |
| `project.status` | 호출 | `project_dir?` | 읽기 전용. `project.json` 요약, 주요 산출물 유무(`vea report`와 같은 목록 `PROJECT_STATUS_ARTIFACTS`), 체크포인트 단계 상태, 인계 승인 여부, 실행 중 작업, `busy_job_id` |
| `media.streams` | 호출 | `path?`(없으면 프로젝트 원본) | `media.probe_media` 결과 중 `path`, `duration`, `format_name`, `video`, `audio_streams`(제목·언어·채널·후보 분류), `all_stream_count`, `diagnostics` |
| `media.probe` | 호출 | `path` | v0 그대로(`MediaInfo.to_dict()`) |
| `media.waveform` | v0 작업 | `path`, `buckets?`, `sample_rate?`, `audio_stream?` | v0 그대로 |
| `job.simulate` | v0 작업 | `steps?`, `interval_ms?` | v0 그대로(시험용) |

미디어 메서드는 FFprobe/FFmpeg로 읽기만 하며(`file,pipe` 프로토콜만 허용) 원본을 쓰거나 옮기거나 지우지 않습니다.

### 6.3 파이프라인 작업(엔진 CLI 하위 프로세스)

이 작업들은 바뀌지 않은 `vea` CLI를 하위 프로세스(`python -m vea …`, PyInstaller 빌드에서는 `<실행 파일> --vea-cli …`)로 실행합니다. 체크포인트, 덮어쓰기 거부, 라이선스 확인, 복구 코드는 CLI 규칙 그대로입니다. 브리지는 진행률·취소·결과 요약만 더합니다.

- **진행률**: `stage`는 `starting` → `stage:<체크포인트 단계>`(0.25초마다 `checkpoint.json`의 `current_stage`를 읽음) → `done`. 전사는 전사기의 청크 진행 기록(JSON 줄)을 읽어 `transcribe:<phase>` 단계와 `fraction`(처리한 오디오 초 ÷ 전체 길이)을 보냅니다.
- **취소**: macOS·Linux는 SIGINT(CLI의 Ctrl+C 처리: 끝난 체크포인트 보존, 종료 코드 130)를 보내고 5초 뒤 terminate, 다시 5초 뒤 kill합니다. Windows는 terminate입니다(청크 체크포인트는 원자적으로 기록되므로 끝난 청크는 남음, Windows 실기 **검증 대기**).
- **종료 코드**: 0은 `outcome: "ok"`, 2는 `outcome: "needs_review"`(CLI가 사람 확인이 필요하다고 판단, 작업은 `succeeded`), 그 밖은 `failed`(`ENGINE_COMMAND_FAILED`). 전사는 0만 성공입니다.
- **동시 실행**: 같은 프로젝트의 쓰기 작업(아래 작업과 `handoff.approve`·`handoff.build`)은 하나만 실행합니다. 겹치면 `PROJECT_BUSY`입니다. 다른 프로젝트나 읽기 메서드는 막지 않습니다.

| 메서드 | 매개변수 | 실행하는 CLI | 결과(`job.finished.result`) |
| --- | --- | --- | --- |
| `roughcut.generate` | `instructions` 또는 `instructions_file`, `source?`, `title?`, `fps?`, `transcribe_streams?`, `output_streams?`, `hash_media?` | 저장된 요청(`02_INSTRUCTIONS/request.json`)이 있고 새 지시가 없으면 `vea roughcut`, 아니면 `vea prepare --project-dir …` | `exit_code`, `outcome`, `output_tail`, `edit_map`(컷 수·길이·FPS), `project`(상태) |
| `transcription.start` | `audio?` 또는 `full_source?`, `audio_stream_index?`, `model?`, `fallback_models?`, `device?`, `compute_type?`, `language?`, `beam_size?`, `chunk_seconds?`, `word_timestamps?`, `glossary?`, `transcript_name?`, `cpu_fallback?`, `backend?`, `allow_non_windows?`(진단용) | `vea transcribe` | `latest_transcript`, 마지막 진행 기록 |
| `silence.analyze` | `input_srt?` 또는 `input_json?`, `premiere_project?`, `sequence_name?`, `caption_track?`, `fps?`, `sequence_duration?`, `min_gap?`, `subtitle_tail?`, `overwrite?` | `vea silence-split` | 후보 요약(`candidate_count` 등), 보고서 경로 |
| `checkpoint.resume` | `transcribe?`, `model?`, `device?`, `compute_type?`, `language?`, `backend?`, `allow_non_windows?`, `hash_media?` | `vea resume` | `project`(상태) |

`transcription.status`(호출, `job_id?` 또는 `project_dir?`)는 해당 작업 스냅숏, `07_TRANSCRIPTS/transcription_progress.jsonl`의 마지막 기록, 전사 청크 체크포인트 상태를 돌려줍니다. 브리지를 다시 띄운 뒤에도 파일 기록으로 진행 상황을 볼 수 있습니다.

### 6.4 미리보기·인계·체크포인트·진단(엔진 함수 직접 호출)

| 메서드 | 종류 | 매개변수 | 동작 |
| --- | --- | --- | --- |
| `roughcut.preview` | 호출 | `instructions?`(없으면 저장된 의뢰문), `fps?` | `instruction_parser.parse_instructions`로 해석만 합니다(`writes_files: false`). 분석된 원본 길이·FPS를 쓰고, 현재 `edit_map` 요약을 함께 줍니다 |
| `handoff.preview` | 호출 | `srt?`, `srt_timebase?`, `checkpoints?`, `source_checkpoints?`, `sequence_name?` | `premiere_handoff.preview_plan`. `{plan_id, plan, binding, notes, approvable}`, 파일을 쓰지 않음 |
| `handoff.approve` | 호출 | `confirm: true`, `expected_plan_id`, 미리보기와 같은 옵션 | 미리보기를 다시 계산해 `plan_id`가 `expected_plan_id`와 같을 때만 `premiere_handoff.approve_plan`을 부릅니다. 다르면 `PLAN_CHANGED`로 거부하고 아무것도 쓰지 않습니다. 사람이 본 계획만 승인됩니다 |
| `handoff.build` | 호출 | `expected_approval_id?`, `expected_plan_id?` | `premiere_handoff.build_bundle`. 승인을 다시 대조하고 `06_HANDOFF/premiere/<승인 ID>/`를 만들거나 기존 묶음을 확인만 합니다(`reused: true`, 덮어쓰지 않음). 기대값을 넣으면 쓰기 전에 현재 승인과 대조합니다(아래). 결과 `status`(`ready` 또는 `needs_relink`), `approval_id`, `plan_id`, `folder`, `reused` 등 |
| `checkpoint.list` | 호출 | — | `checkpoint.json`을 읽기만 합니다(`Checkpoint` 객체는 저장·손상 파일 격리를 하므로 쓰지 않음). 단계별 상태·시각·오류·산출물, `resumable` |
| `diagnostics.check` | 호출 | `language?`, `config?`, `profile?`, `video_workspace_root?` | `vea setup check`와 같은 `setup_check.run_checks` 보고서, 종료 코드, 실패·경고 항목의 복구 안내(`recovery.guidance`) |

#### 6.4.1 `handoff.build` 승인 사전 대조

`handoff.approve`를 다시 부르면(같은 계획이어도) 새 승인 ID가 발급되어 이전 승인을 대체합니다. 호스트가 화면에 띄운 승인이 그 사이에 바뀌었을 때 엉뚱한 승인으로 묶음을 만들지 않도록, `handoff.build`는 선택 매개변수 두 개를 받습니다.

| 매개변수 | 대조 대상 |
| --- | --- |
| `expected_approval_id` | 현재 유효한 승인 기록(`approval.json`)의 `approval_id` |
| `expected_plan_id` | 그 승인이 결속한 `binding.plan_id` |

- 둘 다 선택이며 비어 있지 않은 문자열이어야 합니다(아니면 `-32602`). 넣은 것만 대조합니다. 둘 다 생략하면 이전과 똑같이 동작합니다(하위 호환).
- 대조는 `premiere_handoff.build_bundle` 안에서 승인 기록을 검증한 **바로 뒤, 디스크에 쓰기 전에** 합니다. 묶음은 이때 읽은 승인으로만 만들므로 대조한 승인과 쓰는 승인이 갈라지지 않습니다. 브리지 안의 다른 쓰기 요청은 같은 프로젝트 잠금(`PROJECT_BUSY`)으로 막힙니다.
- 하나라도 다르면 `-32006`, `error_code: "APPROVAL_MISMATCH"`로 거부합니다. 새 묶음 폴더·임시 폴더·원장·매체 확인 보고서를 만들거나 고치지 않으며, 어느 승인 폴더(이전 승인 ID 포함)에도 새 묶음이 생기지 않습니다. 현재 승인의 묶음이 이미 있어도 재사용 확인까지 가지 않습니다.
- 오류 `data`: `changed_fields`(`approval_id`·`plan_id` 중 다른 것), 넣은 기대값(`expected_approval_id`·`expected_plan_id`), 현재 값(`current_approval_id`, `current_plan_id`), `detail`, `meta`.

```json
{"code": -32006, "message": "Handoff approval mismatch",
 "data": {"error_code": "APPROVAL_MISMATCH", "changed_fields": ["approval_id"],
          "expected_approval_id": "<이전 승인 ID>", "current_approval_id": "<현재 승인 ID>",
          "current_plan_id": "<계획 ID>", "detail": "...", "meta": {"...": "..."}}}
```

호스트는 `handoff.approve` 결과의 `approval.approval_id`와 `plan_id`를 저장해 두었다가 `handoff.build`에 그대로 보냅니다. `APPROVAL_MISMATCH`를 받으면 `handoff.preview`부터 다시 보여 주고 사용자 확인을 다시 받습니다.

R5 승인 규칙(승인 기록·원장·결속값 대조, 원본·기존 시퀀스 불변)은 `premiere_handoff` 모듈이 그대로 지킵니다. 브리지는 승인을 대신 만들지 않으며, `handoff.approve`는 호스트가 사용자 확인을 받은 뒤에만 보내야 합니다.

### 6.5 라이선스

판매 빌드(`distribution_build.REQUIRE_LICENSE = True`)에서는 CLI와 같은 규칙으로 처리 메서드 전에 설치된 라이선스를 오프라인 확인합니다. 하위 프로세스 작업은 CLI 자체가, 브리지가 직접 부르는 `project.create`, `roughcut.preview`, `handoff.*`는 브리지가 확인합니다. 연결·작업 관리, `project.open`/`project.status`, `checkpoint.list`, `transcription.status`, `diagnostics.check`, `media.*`는 확인하지 않습니다(설치·복구 화면이 라이선스 없이도 동작해야 함). 공개 소스 빌드는 라이선스를 요구하지 않습니다.

## 7. 호스트 구현 규칙(요약)

1. `bridge.ready`를 받은 뒤 `bridge.hello`로 버전과 메서드를 확인합니다.
2. 요청 `id`는 응답 매칭에만, 작업 화면 상태는 `job_id`로 관리합니다.
3. 프로젝트를 바꾸면 이전 작업을 취소하거나 무시하고, `meta.project_epoch`가 다른 프레임은 화면에 반영하지 않습니다. 쓰기 요청에는 `expect_project_epoch`를 넣습니다.
4. 작업 상태는 `job.finished` 하나로 끝납니다. 그 뒤 같은 `job_id` 프레임이 오면 버립니다(브리지는 보내지 않지만 호스트도 방어합니다).
5. `handoff.approve`는 사용자가 본 `handoff.preview`의 `plan_id`를 `expected_plan_id`로 보냅니다. `bridge.hello`의 `capabilities["handoff.build"]`에 `expected_approval_id`가 있으면 `handoff.build`에 승인 결과의 `approval_id`·`plan_id`를 `expected_approval_id`·`expected_plan_id`로 보냅니다(6.4.1).
6. 브리지 프로세스가 끝나면(크래시 포함) 실행 중 작업을 모두 실패로 표시하고 다시 띄웁니다. 새 `session_id`를 확인합니다.

## 8. 검증

| 검사 | 상태 |
| --- | --- |
| v0 호환: 프레이밍, 오류 코드, `progress` 순서, stdout 오염 차단, 실제 파이프 취소, 한글 경로 파형·원본 불변 | CI(`test_studio_bridge.py`, `npm test`의 GUI-01 Node 클라이언트) |
| 구조화 오류·메타 순번, 엔진 예외·`SystemExit` 뒤 생존, 프로젝트 세대와 늦은 요청 거부, 종료 뒤 진행률 차단, 승인 확인 요구 | CI(`test_studio_bridge_v1.py` 단위) |
| 실제 하위 프로세스: 한글·공백 경로에서 `project.create` → `media.streams` → `roughcut.preview` → `roughcut.generate` → `checkpoint.list` → `checkpoint.resume` → `transcription.start`(가짜 faster-whisper 모듈, 모델 다운로드 없음) → `transcription.status` → `silence.analyze`(검수 SRT 없음 → 종료 코드 2, `needs_review`) → `handoff.preview` → 다른 계획 승인 거부 → `handoff.approve` → 승인 교체 뒤 이전 승인 ID로 `handoff.build` 거부 → 기대값을 맞춘 `handoff.build`(재실행 시 재사용) → `diagnostics.check`, 원본 SHA-256·수정 시각 불변 | CI(`test_alpha_flow_over_real_process_with_korean_paths`) |
| `handoff.build` 승인 사전 대조: `bridge.hello`의 `capabilities`, 승인 교체 뒤 이전 `expected_approval_id`·다른 `expected_plan_id`로 `APPROVAL_MISMATCH`, 어느 승인 폴더에도 새 묶음 없음, 맞는 기대값으로 생성, 생성 뒤에도 이전 ID 거부, 기대값 없는 호출의 기존 동작 | CI(실제 하위 프로세스 `test_alpha_flow_over_real_process_with_korean_paths`, 엔진 단위 `test_build_with_replaced_approval_expectation_writes_nothing`, 브리지 단위 `test_hello_advertises_handoff_build_expectations`, `test_handoff_build_rejects_malformed_expectations`) |
| 실제 하위 프로세스: 전사 중 `PROJECT_BUSY`, `job.cancel` → `cancelled`(-32800) 15초 안, 종료 뒤 프레임 없음, 엔진 CLI 실패의 종료 코드·복구 코드 전달, 취소 뒤 `bridge.ping` 응답 | CI(`test_cancel_conflict_and_engine_errors_over_real_process`) |
| 실제 faster-whisper 모델·CUDA 전사의 진행률·취소 | 검증 대기(Windows CUDA, Apple Silicon 실기) |
| Windows에서 취소 시 terminate 동작, 한글 사용자 이름 경로 | 검증 대기 |
| PyInstaller 빌드의 `--vea-cli` 하위 프로세스 경로 | 검증 대기(GUI-02 패키징) |
| PySide6 호스트에서의 실제 화면 연동 | 검증 대기(GUI-02 이후) |

재현:

```bash
python -m pytest engine/tests/test_studio_bridge.py engine/tests/test_studio_bridge_v1.py -q
npm test
```
