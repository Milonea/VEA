# 장애 복구 런북

기준은 `93fa011`입니다. [편집자 가이드](EDITOR_GUIDE.md)의 보호표와 반환 코드 표를 함께 확인합니다. 원본 미디어는 복구 대상으로 덮어쓰거나 삭제하지 않습니다.

> **확정 대기(PR 1/PR 2 반영 후 갱신)**: PR 1의 덮어쓰기 가드·스냅샷 위치와 PR 2의 relink 백업·롤백 복구 절차는 구현 확정 후 갱신합니다. 아래는 현재 코드 기준입니다.

## 중단 후 resume

1. 같은 프로젝트의 실행을 모두 종료하고 마지막 명령, 반환 코드, stderr, 현재 파일 목록을 기록합니다. 프로젝트 전체를 별도 복구 사본으로 보존합니다. 원본은 이동하지 않습니다.
2. 저장장치 연결·여유 공간·접근 권한을 확인하고 실패 원인을 해결합니다.
3. 저장된 요청으로 재개합니다. 전사 재개는 두 번째 명령을 선택합니다.

```bash
vea resume <PROJECT>
vea resume <PROJECT> --transcribe
vea report <PROJECT>
vea verify <PROJECT>
```

`resume`은 `02_INSTRUCTIONS/request.json`의 요청으로 prepare를 다시 실행합니다. 의뢰문 변경은 새 파일을 만들어 prepare로 지정합니다. `silence-split`은 resume 범위 밖입니다. 검수 확정본을 준비한 후 별도로 재생성합니다.

```bash
vea silence-split <PROJECT> --overwrite
```

## checkpoint 해석

`checkpoint.json`의 `current_stage`, `stages`, 단계별 `status`, `signature`, `outputs`, `error`를 읽습니다. `completed`이고 signature가 같으며 기대 출력이 모두 파일로 존재할 때만 캐시를 재사용합니다. 존재 검사는 바이트 무결성 검증과 다릅니다.

| 상태 | 대응 |
| --- | --- |
| `pending` / `running` | 완료로 간주하지 말고 프로세스 종료 확인 후 재개 |
| `completed` | 입력·설정이 같으면 재사용 가능; 변경 파일은 별도 무결성 확인 |
| `failed` | error와 stderr 원인을 해결한 뒤 재개 |
| `needs_review` | 아래 보류 해소 절차 적용 |
| `skipped` | 단계 생략 사유 확인; 산출물 완료로 해석하지 않음 |

손상되거나 버전이 다른 checkpoint는 로드 시 `checkpoint.corrupt.json`(이미 있으면 시각을 붙인 이름)으로 보존되고 새 checkpoint를 만듭니다. 이를 자동 복원 성공으로 간주하지 말고 보존본과 산출물을 확인합니다. 상태를 수동으로 completed로 바꾸지 않습니다. `report`도 인덱스·manifest·인계 보고서를 갱신하므로 증거 보존을 먼저 합니다.

## 임시 파일

FFmpeg 오디오의 `.*.part.wav`, CFR의 `.*.part.mp4` 같은 파일은 완성본이 아닙니다. JSON 원자 쓰기는 대상 옆 `.<파일명>.*.tmp`를 사용합니다. 정상 예외 처리에서 정리하지만 강제 종료·장치 분리 후 남을 수 있습니다. 전사 `07_TRANSCRIPTS/.chunks/`는 재개 캐시이므로 일괄 삭제하지 않습니다.

프로세스가 종료된 것을 확인한 후 잔여 임시 파일의 경로·크기·시각을 기록하고 별도 복구 폴더로 보존합니다. 완성본 이름으로 바꾸지 않습니다. 재실행에서 경로 충돌이 나면 오류와 해당 출력만 확인하고, 원본이나 검수본을 삭제해 우회하지 않습니다.

## 외장 Workspace 재연결

1. 기존 `.vea-workspace.json`과 Workspace ID를 유지한 채 장치를 다시 연결합니다. 새 Workspace를 만들어 기존 것을 대체하지 않습니다.
2. 마운트 위치와 프로젝트·원본 파일 존재를 확인합니다.

```bash
vea workspace resolve
vea report <PROJECT>
```

3. 새 마운트 경로의 `<PROJECT>`를 명시합니다. Workspace 탐색 실패 시 prepare에는 `--video-workspace-root` 또는 `--project-dir`을 명시합니다. 원본 경로가 바뀌었으면 아래 relink를 적용합니다.

## 코드 2 보류 해소

`usage:`와 `error:`가 있으면 argparse 오류입니다. 명령을 수정합니다. 그 외에는 [가이드의 명령별 표](EDITOR_GUIDE.md#31-needs_review코드-2를-만났을-때)와 `10_REPORTS/validation.md`를 확인합니다.

- VFR: CFR proxy를 만든 뒤 resume합니다. 보이스 미선택: 트랙을 청취·선택한 뒤 resume합니다.
- 의뢰문·구간 오류: 수정 의뢰문으로 prepare합니다.
- 자막 검수본 누락: 원음과 싱크를 검수해 `transcript_reviewed.srt`를 저장합니다. AI 후보는 필수가 아닙니다.
- 자막 수·기준 프로젝트 해시 불일치: [자막 증빙 절차](PREMIERE_SUBTITLE_VERIFICATION.md)로 현재 저장본과 증빙을 다시 확인하고 분할 계획을 재생성합니다.
- 버전 무결성 실패: 의도한 변경인지 확인한 뒤 재등록하거나 보존본에서 복구합니다. 확인 전 verified로 취급하지 않습니다.

코드 2는 승인 기록이 아니며 실패와도 같지 않습니다. relink가 후속 검증 때문에 코드 2로 끝나면 이미 경로 갱신이 완료되었을 수 있으므로 바로 되돌리지 말고 manifest와 검증 보고서를 확인합니다.

## relink 실패 복구

**확정 대기(PR 1/PR 2 반영 후 갱신)** — 현재 relink에는 전체 트랜잭션 백업·롤백이 없습니다. 개별 원자 쓰기 이후 XML 버전 사본, manifest·checkpoint·보고서·원본 사본 생성까지 진행하므로 중간 실패에서 파일들이 어긋날 수 있습니다.

1. 실행 전에 프로젝트 전체를 별도 위치에 복사하고 목록과 해시를 기록합니다. 원본 위치와 새 위치의 동일성을 확인합니다.

```bash
vea relink <PROJECT> --source <NEW_SOURCE>
```

2. 저장된 SHA-256이 있으면 일치해야 합니다. SHA가 없으면 구조 비교만 가능하므로 사람이 동일성을 확인한 때만 다음 옵션을 씁니다. 바이트 동일성 증명이 필요한 인계는 최초 prepare에 `--hash-media`를 사용합니다(기본 false).

```bash
vea relink <PROJECT> --source <NEW_SOURCE> --confirm-structural-match
```

3. 실패하면 추가 쓰기를 멈추고 현재 프로젝트도 별도로 보존합니다. 부분 상태 위에 relink를 반복하지 않습니다.
4. 실행 전 전체 보존본을 새로운 복구 폴더에 복사해 그 프로젝트로 작업을 재개합니다. 이전 프로젝트·원본을 덮어쓰지 않습니다. 전체 보존본이 없다면 자동 복구를 단정할 수 없으므로 불일치 파일 목록·오류를 남기고 운영 담당자에게 판단을 요청합니다.
5. 복구 사본의 원본 참조·XML·cuts·manifest·checkpoint·버전 인덱스를 확인하고 verify합니다. Premiere에서 다시 링크·자막·싱크를 확인하고 새 저장본의 증빙을 갱신합니다.
