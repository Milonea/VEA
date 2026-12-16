## 요약

<!-- 무엇을 왜 변경했는지 핵심을 적어 주세요. -->

## 변경 범위

<!-- 수정·추가한 주요 파일과 구성 요소를 적고, 의도적으로 제외한 작업이 있으면 함께 기재합니다. -->

## 검증

- **검증한 커밋 SHA:** `<!-- git rev-parse HEAD 또는 short SHA -->`
- **자동 검증 링크:** `<!-- GitHub Actions validate.yml 실행 URL -->`
- **로컬 자동 검증 결과:**
  - `npm test`: <!-- PASS / FAIL / 미실행 -->
  - `npm run check`: <!-- PASS / FAIL / 미실행 -->
  - `python tools/validate.py --scope all`: <!-- PASS / FAIL / 미실행 -->
  - `python tools/check_docs.py` / `check_public_hygiene.py` / `check_policy_integrity.py`: <!-- PASS / FAIL / 미실행 -->
- **실기·외부 연동 결과 또는 미실행 이유 (`PASS` · `SKIPPED` · `미실행` · `수동 확인 대기`):**
  - Windows / Premiere Pro 27.0 / GPU / Apple Silicon / 외장 SSD: <!-- 예: 미실행 (이 PR은 문서·정적 HTML·검증 스크립트 범위이며 실기기 연동 변경 없음) 또는 수동 확인 대기 (docs/INTEGRATION_TEST_CHECKLIST.md 참조) -->

## 위험 및 수동 게이트

<!-- 보안, 공개 저장소 경계(미디어·프로젝트·토큰·개인 경로), 원본 비파괴, 수동 호스트 검증 영향을 적어 주세요. 해당 없으면 "없음 (사유)"로 기재합니다. -->

## 롤백

<!-- 되돌리기 명령 또는 복구 절차를 정확히 적어 주세요. 예: `git revert <merge_commit_sha>` -->
