# 라이선스·원본 권리 결정 기록

이 저장소의 코드는 두 원본 저장소에서 이식했습니다. 이전 프로젝트 프로필(2026-12 정리에서 삭제)의 License gate는 “최종 라이선스 미정, 엔진 원본은 LICENSE와 패키지 선언이 다르고, 편집기 자동화 원본에는 LICENSE가 없으므로 권리 조건 확인 전에는 이식하지 않는다”였습니다. 아래는 그 조건을 해소한 결정과 근거입니다. 이식 범위의 파일별 분류는 [Migration Matrix](MIGRATION_MATRIX.md)에 있습니다.

## 결정

- **결정:** 공개 프레임워크의 프로젝트 코드에 MIT License(root `LICENSE`, Copyright (c) 2026 Milonea)를 적용합니다.
- **결정자와 시점:** 저장소 소유자, 2026-11-24. PR #1(`codex/vea-shared-contract-foundation`)의 마이그레이션 보고서와 당시 `ToDo.md`(현재 `TODO.md`) Phase 0 “프로젝트 코드 MIT 적용 사용자 결정 반영”에 기록되어 있으며, 이 문서는 그 결정을 코드가 실제로 들어오는 층에 다시 남긴 것입니다.
- **범위 밖:** 개인 제작 이미지·음원·MOGRT, 콘텐츠 DB, 재배포 권리를 확인하지 않은 제3자 자산(Adobe `CSInterface.js` 등 SDK)은 MIT 범위가 아니며 저장소에 넣지 않습니다.

## 원본별 근거

2026-12-08에 GitHub API(`repos/<owner>/<repo>`, `repos/<owner>/<repo>/contributors`)로 다시 확인한 값입니다.

| 원본 | 기준 commit | 소유·기여자 | 원본 라이선스 상태 | MIT 적용 근거 | 이식하지 않은 것 |
| --- | --- | --- | --- | --- | --- |
| `Milonea/Video-Edit-Agent` (Python 엔진, Smart Silence UXP 패널) | `8f4d75845ac9496d1bc07f3a371651a1251b93e5` | 소유자 Milonea, private, 기여자 Milonea 한 명 | root `LICENSE`는 MIT(GitHub 판정 `MIT`). 패키지 metadata는 `Proprietary`로 선언돼 root `LICENSE`와 달랐음 | 유일한 저작권자인 소유자가 root `LICENSE`(MIT)를 기준으로 정했고, 대상 사본의 패키지 metadata를 MIT로 맞춤(`engine/pyproject.toml`) | 개인 Agent·Persona·운영 문서 |
| `Milonea/automation_VESupport` (편집 계획기, Premiere 공통 안전 모듈) | `5e2070d4aef0e26171a9e3a37130f6cb499e1a7` | 소유자 Milonea, private, 기여자 Milonea 한 명 | root `LICENSE` 없음(GitHub 판정 없음) | 라이선스가 없으면 저작권자 외에는 재배포 권리가 없으므로, 유일한 저작권자인 소유자가 이식하는 범용 코드에 MIT를 부여함 | Adobe CSInterface SDK, CEP/JSX/After Effects 코드, 콘텐츠 고정 UI·DB·MOGRT patcher, `Automation/assets/**`의 이미지·음원·MOGRT |

## 이 층에 들어오는 코드

- `packages/javascript/editing-plans/**`, `integrations/premiere/shared/**`: `automation_VESupport`의 범용 코드. 콘텐츠 이름은 합성 일반명으로 바꿨습니다.
- `integrations/premiere/uxp/silence-review/**`: `Video-Edit-Agent`의 UXP 패널.
- `contracts/**`, `packages/python/**`, `packages/javascript/contracts.cjs`: 이 저장소에서 새로 작성한 공통 계약.

Python 엔진(`engine/**`)은 다음 층에서 같은 결정으로 들어옵니다.

## R7 라이선스 서명 검증 코드

`engine/src/vea/ed25519.py`는 외부 라이브러리를 복사하지 않고 RFC 8032 §5.1의 알고리즘 설명을 바탕으로 이 저장소에서 새로 작성한 Ed25519 구현입니다(MIT). 정확성은 RFC 8032 §7.1의 공개 시험 벡터 1·2로 확인합니다(`engine/tests/test_licensing.py`). 상수 시간 구현이 아니므로 엔진은 검증에만 쓰고, 실제 판매처 서명은 검증된 라이브러리를 쓰는 판매처 쪽에서 합니다.

## 재확인이 필요한 경우

원본에 소유자 외의 기여자가 생겼거나 제3자 코드가 섞여 있다는 사실이 확인되면, 해당 파일의 이식을 멈추고 이 기록을 갱신합니다.
