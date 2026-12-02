# Premiere 증빙과 silence-split 최종 규칙

검수본 `07_TRANSCRIPTS/transcript_reviewed.srt`가 없으면 기본 silence-split은 코드 2로 종료하고 기존 계획의 analysis.blocked=true, reviewed_input=false, validation_status=needs_review 및 manifest와 checkpoint의 needs_review를 기록합니다. 검수 후 `silence-split PROJECT --overwrite`를 재실행합니다. `resume`은 silence-split을 재개하지 않습니다. 명시적 입력으로 분석할 수 있지만 UXP 적용은 reviewed_input=true와 analysis_ready인 검수본 기반 계획만 허용합니다. UXP는 적용 직전 계획 파일을 다시 읽고 보류 또는 준비 이후 변경된 계획을 거부합니다. 증빙 JSON 변경은 캐시 서명에 포함됩니다.

증빙 호환 정책은 **명시적 이행 절차**입니다. package와 silence-split은 같은 구조·프로젝트 ID·폴더 내부 경로·원본/검증본 해시 및 크기 검증을 사용합니다. 암묵적 숫자 변환으로 잘못된 증빙이 승인되는 일을 방지하기 위해 기존 파일을 보존하고 별도 사본에서 아래 값을 확인하여 갱신합니다.

- `cue_count: "2"` 같은 문자열은 실제 자막 수와 대조하여 JSON 숫자 `2`로 바꿉니다. `size_bytes` 문자열도 실제 파일 크기와 대조하여 숫자로 바꿉니다.
- 숫자형 `sequence_duration`은 해당 시퀀스 FPS와 Premiere 표시값을 확인하여 `HH:MM:SS:FF` 또는 `HH:MM:SS;FF` 문자열로 기록합니다. 초와 프레임 단위를 추정해서 변환하지 않습니다.
- 원본·검증본 경로, 해시, 크기 및 모든 필수 관찰 증빙을 스키마 예제와 대조하고 다시 검증합니다. 미완료 증빙은 미수행으로 처리되며 기본 기준본으로 사용할 수 없습니다.

정식 스키마는 `contracts/schemas/premiere-subtitle-verification-v1.schema.json`입니다. Draft 2020-12와 Python 모두 정수값 JSON 숫자(`2.0` 포함)를 cue_count와 size_bytes에서 허용하며, boolean·숫자 문자열·소수값은 거부합니다. cue_count는 1 이상, size_bytes는 0 이상입니다. SHA-256은 정확히 소문자 16진수 64자로, 끝 줄바꿈을 포함한 추가 문자를 거부합니다. sequence_duration의 끝 줄바꿈도 거부합니다. 관찰 point 배열 등 잘못된 구조는 예외 대신 오류 목록을 반환합니다.
