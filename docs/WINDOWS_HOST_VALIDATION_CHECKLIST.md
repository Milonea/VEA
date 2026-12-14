# Windows Host Validation Checklist

**초기 상태:** `PENDING_HOST_VALIDATION` — 실제 제작 환경에서 체크하지 않았습니다.

- [ ] Windows에서 Python과 Node 설치·지원 버전 확인([자동 검증용 개발 환경 준비](WINDOWS_PRODUCTION.md#자동-검증용-개발-환경-준비): venv, editable 설치와 PYTHONPATH 방식 차이, symlink 테스트용 개발자 모드)
- [ ] FFmpeg/FFprobe 경로와 버전 확인
- [ ] 외장 Workspace ID, 상대경로, Unicode 파일명 및 재연결 확인
- [ ] CPU backend 정상 실행 및 실패 진단 확인
- [ ] NVIDIA driver/CUDA/CTranslate2 capability를 실제 probe하고 fallback 확인
- [ ] Whisper 선택 설치, 모델 캐시, 중단 후 resume 및 설정 fingerprint 확인
- [ ] VFR 입력 분석, CFR 변환 map, 컷/자막 frame sync 확인
- [ ] 실제 Premiere Pro에서 UXP 패널 로드와 Capability 보고 확인
- [ ] Clone sequence 생성, 원본 sequence 보존, 잠긴 트랙 및 충돌 차단 확인
- [ ] 합성 또는 재배포 허가 자산만 사용해 승인 전 차단·승인 후 삽입을 확인
- [ ] 개인 제작 이미지·음원·MOGRT는 Workspace 밖으로 복사하지 않고 로컬에서만 확인
- [ ] JSX/CEP 호환을 지원 대상 버전별로 확인
- [ ] FCP7 XML import 후 audio stream, frame rate, caption sync 확인
- [ ] 장시간/대용량 처리의 CPU·GPU·RAM·disk peak 기록
- [ ] 프로세스 강제 중단 후 checkpoint로 재개하고 중복 실행/손상 없는지 확인
- [ ] 실패·부분 성공·완전 성공 상태와 보고서가 구분되는지 확인

실제 호스트 버전, 장치, 입력 합성/실제 여부, 로그·산출물의 위치, 각 항목의 PASS/FAIL 및 재현 단계를 기록합니다. 미실행 항목은 체크하지 않습니다.

## P2 합성 미디어 리허설 순서

실기 상태: **`PENDING_HOST_VALIDATION`**. 아래는 실행 계획이며 통과 기록이 아닙니다. 원본 사용자 미디어 대신 생성한 합성 영상·오디오·자막만 사용합니다. 명령과 수동 절차는 [편집자 가이드](EDITOR_GUIDE.md), 장애 대응은 [복구 런북](RECOVERY_RUNBOOK.md)을 따릅니다.

| 순서 | 실행·조작 | 확인할 증거 |
| --- | --- | --- |
| 1 | Workspace 연결 후 분리·재연결, 변경 마운트에서 resolve | 같은 ID·상대 경로·Unicode 이름, 잘못된 장치 거부 |
| 2 | 합성 CFR/VFR 각각 prepare, VFR은 cfr-proxy 후 resume | 코드 2 구분, map·FPS·컷/자막 싱크, 최초 hash-media 기록 |
| 3 | Ctrl-C·강제 종료 후 resume, 경로 변경 relink와 실패 복구 | checkpoint·임시 파일·재사용, 원본 해시 보존, 복구 사본 무결성 |
| 4 | Premiere 새 프로젝트에 XML·검수 SRT import 후 08_PREMIERE 저장 | 오디오 스트림·컷·FPS·캡션 싱크와 자막 검증 JSON |
| 5 | UXP 계획 로드·대상/트랙 확인·REVIEW Save As | 변경 계획 차단, 기준본 보존, capability별 분할 또는 마커 결과 JSON |
| 6 | REVIEW 재열기·버전 등록·verify 후 FINAL 저장·export | 원본/기준본 해시 불변, 최종 영상·음성·자막과 인덱스 |

3단계에서는 PR #6 반영 후 SRT·검증 JSON 중 한쪽 충돌과 XML 출력 충돌의 코드 1·바이트 보존, 명시적 교체, 별칭 거부, `04_ROUGHCUT/snapshots/before-regenerate-<임의 접미사>/`의 기존 파일 세트 및 백업 실패 시 두 파일 보존을 확인합니다. PR #7 반영 후 relink 첫 쓰기 전 백업 경로와 복구 대상 바이트를 기록하고, 중간 메타데이터·XML/CSV 쓰기 및 후속 manifest·checkpoint·보고서·복사 단계 실패를 각각 확인합니다. `RELINK_BACKUP_FAILED`·`RELINK_ROLLED_BACK`(일반 오류 코드 1, 사용자 중단 코드 130)·`RELINK_ROLLBACK_FAILED`(항상 코드 1), 정상 완료 검토 보류(코드 2)를 구분하고 신규 파일 정리·기존 원본 보존·수동 복원을 검증합니다. 강제 종료 시에는 자동 복구를 전제하지 않고 런북의 수동 복원으로 확인합니다.

## MG-W1 전사 backend 경계(PCC-02) 실기

실기 상태: **`PENDING_HOST_VALIDATION`**. CI는 가짜 faster-whisper로만 확인했습니다(골든 출력 비교, 구 체크포인트 재사용). 실제 모델 다운로드가 따르므로 선생님 승인 뒤 실행합니다. 입력은 합성 오디오만 씁니다(예: `ffmpeg -f lavfi -i "sine=frequency=440:duration=150" -ac 1 -ar 16000 synth.wav`를 `05_AUDIO\roughcut_voice.wav`로 사용, 청크 2개 이상이 되도록 `--chunk-seconds 60`).

| 순서 | 실행·조작 | 확인할 증거 |
| --- | --- | --- |
| 1 | PCC-02 이전 커밋(`25fb9e5`)으로 `vea transcribe <proj> --device cpu --model tiny --chunk-seconds 60` | 코드 0, `07_TRANSCRIPTS\transcript.srt`와 `checkpoint.json` 보관 |
| 2 | PCC-02 커밋으로 같은 프로젝트에 `vea resume <proj> --transcribe --device cpu --model tiny --chunk-seconds 60` | 코드 0, 모델 로드·추론 로그 없음, 메타데이터 `chunk_cache_hits`가 `chunk_count`와 같고 `chunk_backends[].source`가 모두 `legacy_checkpoint`, SRT 바이트 동일 |
| 3 | 새 폴더에서 1을 PCC-02 이전과 이후 코드로 각각 실행 | 두 SRT·TXT 바이트 동일, 이후 메타데이터 `backend`가 `faster-whisper`, `backend_version`이 `vea doctor`의 버전과 같음 |
| 4 | `vea doctor --backend faster-whisper`, `vea doctor --backend mlx-whisper` | 첫째 코드 0과 "사용 가능", 둘째 코드 2와 "지원하지 않는 전사 backend". 다른 backend로 바꾸지 않음 |
| 5 (CUDA 장비가 있을 때) | 1~3을 `--device cuda`로 반복 | CPU와 같은 기준. CUDA 실패 시 대체 순서가 이전과 같음(`attempts`) |

## 실행 기록 양식

공개 저장소에는 사용자 경로나 토큰·미디어를 올리지 않습니다. 증거는 로컬 Workspace에 두고 공유 기록에는 익명 ID·상대 경로만 씁니다.

| 항목 | 기록 |
| --- | --- |
| 실행 ID / 일시 / 담당자 | 미기록 |
| Windows 빌드 / 장치 / 파일시스템 / 여유 공간 | 미기록 |
| Git SHA / Python / Node / FFmpeg / FFprobe | 미기록 |
| Premiere 빌드 / UXP Developer Tool / 패널 버전·Capability | 미기록 |
| GPU / driver / CUDA / CTranslate2 / Whisper·모델 | 미기록 |
| 합성 입력 ID / 생성 조건 / FPS·길이·트랙 | 미기록 |
| Workspace ID / 재연결 전후 상대 경로 | 미기록 |
| 원본·기준 prproj 실행 전후 크기·SHA-256 | 미기록 |
| 결과 XML·SRT·REVIEW·export 크기·SHA-256 | 미기록 |

각 단계마다 다음 행을 복제합니다. 미실행은 PASS로 표시하지 않습니다.

| 단계 | 명령·조작 / 기대 결과 | 실제 반환 코드·상태 | PASS / FAIL / PENDING_HOST_VALIDATION | 로그·산출물 상대 경로 / 재현·복구 내용 |
| --- | --- | --- | --- | --- |
| 1~6 각각 | 미기록 | 미실행 | PENDING_HOST_VALIDATION | 미기록 |

relink는 쓰기·임시 파일 생성 전에 경로를 등록하고 복구 시 현재 존재 여부·SHA-256을 백업과 비교해 달라진 파일만 복원·정리하며 다른 작업의 보고서를 보존하는지, SHA 거부 시 기존 파일 재쓰기가 없는지 확인합니다. 백업 루트·mkdtemp·복사 실패와 백업 중·쓰기 후·교체 직후 Ctrl-C를 각각 재현해 진단·반환 코드를 기록합니다. subtitles는 잘못된 길이 입력의 코드 1에서 기존 SRT·검증 JSON이 모두 보존되는지도 확인합니다.

기존 디렉터리 충돌·os.replace 교체 거부 시 앞선 변경 복구가 성공하면 RELINK_ROLLED_BACK·코드 1인지, 교체 실패 대상과 기존 디렉터리가 유지되는지 확인합니다. 실제 변경 경로의 복구 실패만 RELINK_ROLLBACK_FAILED로 기록합니다.

교체 직후 Ctrl-C에서도 사전 등록 경로의 상태 차이를 찾아 복원하고 RELINK_ROLLED_BACK·코드 130으로 끝나는지 확인합니다. 변경되지 않은 등록 경로에는 복원 쓰기가 없어야 합니다.

자동 복구 범위는 파일 존재 여부와 내용입니다. 내용이 같은 파일의 권한·수정 시각만 바뀐 경우 그 속성이 남을 수 있으므로 내용 복구 결과와 속성 관찰 결과를 구분해 기록합니다.
