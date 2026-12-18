# VEA 디자인 시스템

VEA Studio 다크 테마의 정본 토큰과 PySide6 Theme·QSS 생성기입니다. 설계 문서는 [docs/VEA_STUDIO_DESIGN_SYSTEM.md](../docs/VEA_STUDIO_DESIGN_SYSTEM.md)입니다.

| 경로 | 내용 |
| --- | --- |
| `tokens.json` | 정본 토큰(`vea-design-tokens-v1`): 색, 글꼴, 타이포그래피, 간격, 밀도, 모서리, 레이아웃, 상태 인코딩, 대비 요구 |
| `vea_design/` | 토큰 검증, WCAG 대비 계산, `Theme`·`QPalette`·QSS 생성, 하드코딩 색 금지 lint, 오프스크린 스냅샷 |
| `generated/` | 생성된 QSS(밀도 2종). 직접 고치지 말고 `python -m vea_design generate`로 다시 만듭니다 |

규칙:

- 색은 `tokens.json`에만 씁니다. `vea_design/`에는 hex·`rgb()`·숫자 `QColor`·Qt 전역 색을 쓰지 않습니다(`python -m vea_design lint`, CI 테스트).
- 이 패키지는 엔진(`vea`)을 import하지 않고 엔진도 이 패키지를 import하지 않습니다. PySide6는 선택 의존이며 저장소 의존성에 넣지 않습니다.
- 로고·아이콘 원본·Figma 파일·브랜드 자산은 넣지 않습니다([경계 설계](../docs/VEA_CORE_STUDIO_BOUNDARY.md) P2).

테스트는 `packages/python/tests/test_design_system.py`이며 `python -m unittest discover -s packages/python/tests -v`에 포함됩니다.
