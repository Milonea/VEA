# 보안 및 개인정보 정책

## 공개 저장소에 허용하지 않는 데이터

- 실제 원본 영상/오디오, Premiere·After Effects 프로젝트, 자막, 작업 보고서와 고객 자료
- 개인 콘텐츠 데이터베이스, 권리 확인 전의 이미지·음원·글꼴·MOGRT·템플릿
- 토큰, API Key, OAuth/Persistent Token, 계정 식별자와 사용자별 Persona
- 사용자명이 들어간 절대 경로, 장치 식별값, 로컬 캐시와 외장 Workspace manifest
- 원본 Git 저장소의 commit, branch, tag, release history

## 코드 라이선스와 로컬 자산

공개 프레임워크 코드에는 MIT License를 적용합니다. VEA 원본의 `LICENSE`는 MIT이며, 복사본의 패키지 metadata에 있던 상충 선언은 대상 사본에서 MIT로 맞췄습니다. automation_VESupport의 프로젝트 코드는 저장소 소유자의 명시적 선택으로 MIT 범위에 포함했습니다. Adobe SDK와 재배포 권리가 확인되지 않은 제3자 구성 요소는 복사하지 않았습니다.

사용자가 직접 제작·수정하는 외부 이미지, 음원, MOGRT와 콘텐츠 데이터베이스는 외장 SSD 또는 로컬 Workspace에서 계속 관리합니다. 이 자산은 공개 Git 이력에 올리지 않습니다. `.gitignore`가 대표 자산 확장자와 `assets/local/`, `extensions/local/`을 제외하며, 공개 변경 전 파일 경로와 라이선스를 별도 확인합니다. MIT 코드 라이선스는 별도 자산에 권리를 부여하지 않습니다.

## Extension과 파일 접근

향후 자산 resolver는 등록된 Workspace/Extension root 아래 상대경로만 허용하고 `..`, 절대경로, 심볼릭 링크 탈출을 검사해야 합니다. Extension 선언만으로 arbitrary code를 실행하지 않습니다. Premiere 파일 접근 토큰은 로컬 사용자 저장소에서 처리하며 JSON, 로그, PR에 기록하지 않습니다.

## 로컬 전사

전사 모델 로딩은 `local_files_only`와 오프라인 Hugging Face 설정을 사용하며 telemetry를 끕니다. 모델 캐시에 없는 항목은 외부 다운로드를 시도하지 않고 오류로 안내합니다. 전사 입력, 용어 교정 문장, 자막은 로컬 산출물로만 처리하며 업로드 경로를 두지 않습니다.

## 진단 내보내기와 라이선스(R7)

- `vea diagnostics export`는 포함·제외 목록을 먼저 보여 주고 사용자가 동의한 경우에만 로컬 ZIP을 만듭니다. 어디에도 전송하지 않습니다.
- 원본 영상·음성·이미지·Premiere 프로젝트와 의뢰문(`02_INSTRUCTIONS`)은 옵션과 관계없이 넣지 않습니다. 의뢰문 폴더 이름은 대소문자와 관계없이 비교하고 해석된 의뢰문(`03_ANALYSIS/instructions.json`)도 의뢰문으로 봅니다. 전사문·자막은 `--include-transcripts`를 고른 경우에만, `07_TRANSCRIPTS` 바로 아래의 `.srt`·`.vtt`·`.json`만 넣습니다.
- 프로젝트 요약은 체크포인트의 단계 이름·상태·시각과 예외 이름, 검증 이슈의 심각도·코드처럼 고정된 값만 넣고, 형식에 맞지 않는 값은 버립니다. 자유 형식 오류 문장은 넣지 않습니다.
- ZIP은 하드 링크로 공개하고, 하드 링크가 없는 볼륨(FAT/exFAT)에서는 배타적 생성(`O_EXCL`)으로 써서 그 사이에 생긴 같은 이름의 파일도 덮어쓰지 않습니다.
- 홈 폴더·사용자 이름·호스트 이름·프로젝트와 원본의 절대 경로는 `<HOME>`, `<USER>`, `<PROJECT>`, `<SOURCE>`, `<PATH>`로 가립니다(`--include-paths`로만 해제). 이메일 주소는 항상 가립니다. 검증 이슈는 전사문을 인용할 수 있어 메시지 없이 심각도·코드만 넣습니다. 가림 처리는 환경 검사 결과와 옵션으로 넣은 전사문에 적용되며, 사용자는 ZIP을 확인한 뒤 보낼지 정합니다.
- 라이선스 인증과 재확인은 네트워크를 쓰지 않습니다. 서명 문서와 인증 기록은 `installation.json` 한 파일에 담아 한 번에 원자적으로 바꾸므로 갱신 중 쓰기가 실패해도 기존 설치가 유지됩니다. 인증 기록에는 기기 정보를 라이선스 ID로 솔트한 SHA-256만 남기고, `vea license machine-code`도 해시만 보여 줍니다. 진단 묶음에는 라이선스 ID 대신 해시를 넣습니다.
- 공개 저장소에는 판매처 서명 개인 키를 두지 않습니다. `vea/distribution_build.py`에는 공개 키만 들어가며 공개 소스 빌드는 비어 있습니다. 시뮬레이터의 sandbox 키는 사용자가 정한 저장소 밖 폴더에 만들어지고, release 빌드는 sandbox 키 목록을 무시합니다.

## 편집 안전과 복구

원본은 읽기 전용 입력으로 취급합니다. Preflight, fingerprint, 충돌 검사, preview, 승인, clone sequence, 사후 검증과 checkpoint를 실행 계약에 둡니다. 자동 삭제, 원본 덮어쓰기 또는 충돌 시 임의 교체는 기본 동작이 될 수 없습니다.

## 현재 검사 범위

이번 변경에는 실제 미디어 파일, 콘텐츠 자산, 사용자 project 또는 credential이 없습니다. 합성 JSON Fixture와 코드만 포함하며 공개 Hygiene 검사와 hosted CI에서 확인합니다.
