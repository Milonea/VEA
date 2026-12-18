# VEA Studio 디자인 시스템 (AMO-27 / GUI-02)

기준일 2026-12-18, 기준 commit `10f5f64`(main). VEA Studio 데스크톱 화면(GUI-01 권장 호스트: PySide6)의 정보 구조, 핵심 흐름, 상태 표현, 컴포넌트, 다크 테마 토큰과 PySide6 Theme·QSS 생성 규칙을 정한 정본입니다. 디자인 명세(다크 테마)를 저장소에서 검사할 수 있는 형태로 옮겼습니다.

상태 표기는 [경계 설계](VEA_CORE_STUDIO_BOUNDARY.md)와 같습니다.

- **확인:** 이 저장소의 코드·테스트로 직접 확인한 사실
- **추정:** 일반 지식이나 설계 판단이며 실제 화면·실기에서 확인이 필요한 내용
- **검증 대기:** 아직 실행하지 않은 검사. 통과로 보지 않습니다.

## 목차

1. [요약](#1-요약)
2. [정보 구조와 통합 워크스페이스](#2-정보-구조와-통합-워크스페이스)
3. [터미널 없는 핵심 흐름 12단계](#3-터미널-없는-핵심-흐름-12단계)
4. [컴포넌트](#4-컴포넌트)
5. [상태 표현](#5-상태-표현)
6. [토큰과 생성기](#6-토큰과-생성기)
7. [Figma 7페이지 구축 가이드](#7-figma-7페이지-구축-가이드)
8. [PySide6 수락 기준](#8-pyside6-수락-기준)
9. [배치와 Core·Studio 경계](#9-배치와-corestudio-경계)
10. [검증 대기와 후속 작업](#10-검증-대기와-후속-작업)

## 1. 요약

| 항목 | 결정 |
| --- | --- |
| 정본 | [`design-system/tokens.json`](../design-system/tokens.json)(`vea-design-tokens-v1`). 색·글꼴·간격·밀도·모서리·레이아웃 치수·상태 인코딩·대비 요구가 모두 여기에 있습니다. |
| 생성기 | [`design-system/vea_design/`](../design-system/vea_design/__init__.py): `Theme` 객체, `QPalette` 역할 매핑, QSS 생성(밀도 2종), WCAG 대비 검사, 하드코딩 색 금지 lint, 오프스크린 스냅샷 |
| 생성 산출물 | [`design-system/generated/`](../design-system/generated/vea-dark-compact.qss)의 QSS 2개. 직접 고치지 않고 `python -m vea_design generate`로 다시 만듭니다. 테스트가 동기화를 검사합니다. |
| 테마 | 다크 단일 테마(`vea-dark`). 라이트 테마는 이 작업 범위 밖입니다. |
| 접근성 | 본문 텍스트 4.5:1, 컨트롤 경계·상태 그래픽 3:1(WCAG 2.x AA). 상태는 **색 + 아이콘 + 패턴** 세 가지로 표현하고 색만으로 의미를 전달하지 않습니다. |
| 검사 | `packages/python/tests/test_design_system.py`(CI `Run Python tests` 단계에 포함). PySide6가 있으면 `QPalette`·오프스크린 스냅샷까지 검사합니다. |

## 2. 정보 구조와 통합 워크스페이스

### 2.1 필수 화면 9개

화면은 Studio가 할 일을 나눈 단위이고, 3~7번은 통합 워크스페이스 안의 모드(좌 레일 항목)로 구현합니다. 각 화면은 [브리지 프로토콜](VEA_STUDIO_BRIDGE_PROTOCOL.md) 메서드만으로 동작해야 하며 엔진 내부를 직접 부르지 않습니다.

| # | 화면 | 목적 | 주 브리지 메서드 | 형태 |
| --- | --- | --- | --- | --- |
| S1 | 시작·프로젝트 목록 | 최근 프로젝트 열기, 새 프로젝트 시작, 엔진 연결 상태 | `bridge.hello`, `project.open`, `project.status` | 단독 화면 |
| S2 | 새 프로젝트·원본 가져오기 | 프로젝트 폴더·원본 선택. 기존 `project.json`은 덮어쓰지 않음 | `project.create`, `media.streams` | 단계형 대화상자 |
| S3 | 미디어·오디오 스트림 확인 | 길이·FPS·VFR, 오디오 스트림 후보와 전사 대상 선택 | `media.streams`, `media.probe`, `media.waveform` | 워크스페이스 모드 |
| S4 | 전사·자막 검수 | 전사 실행·진행률, 문장 단위 검수, Glossary 적용 | `transcription.start`, `job.status`, `job.cancel` | 워크스페이스 모드 |
| S5 | 편집 지시·러프컷 미리보기 | 의뢰문 입력, 해석 결과 미리보기, 러프컷 생성 | `roughcut.preview`, `roughcut.generate` | 워크스페이스 모드 |
| S6 | 컷 검토(타임라인) | 유지·삭제·음소거 후보 검토, 충돌 해결 | `silence.analyze`, `roughcut.preview` | 워크스페이스 모드(기본) |
| S7 | 인계 승인 | 인계 계획 미리보기, `plan_id` 결속 승인, 묶음 생성 | `handoff.preview`, `handoff.approve`, `handoff.build` | 워크스페이스 모드 + 확인 대화상자 |
| S8 | 작업·체크포인트·복구 | 실행 중·실패 작업, 체크포인트 단계, 재개 | `job.list`, `checkpoint.list`, `checkpoint.resume` | 하단바 패널 + 단독 화면 |
| S9 | 설정·진단 | 엔진·FFmpeg·모델 점검, 복구 안내, 밀도·레일 설정 | `diagnostics.check` | 단독 화면 |

### 2.2 통합 워크스페이스

```text
┌──────────────────────────── 상단바 (bar, 높이 = density.control_height + space/4) ─────────────────────────────┐
│ 프로젝트 이름 · 단계 표시            검색/명령                         작업 상태   [주 동작: 승인 후 인계]      │
├────────┬─────────────────────────────────────────────────────────────────────────────┬─────────────────────┤
│ 좌 레일 │ 미리보기 (bg/panel, radius/panel)                                            │ 우 인스펙터          │
│ 168px  │   영상 프레임 · 타임코드(timecode)                                            │ (bg/panel)          │
│ (접힘   ├─────────────────────────────────────────────────────────────────────────────┤ 선택 구간 속성        │
│ 48px)  │ 타임라인 (bg/panel)                                                          │ 상태 배지 · 근거      │
│ 모드    │   트랙: 세그먼트 = 상태 색 + 아이콘 + 패턴                                    │ 충돌·오류 배너        │
│ S3~S7  │   행 높이 = density.row_height                                               │ 동작 버튼             │
├────────┴─────────────────────────────────────────────────────────────────────────────┴─────────────────────┤
│ 하단바 (bar): 엔진 연결·프로토콜 · 작업 진행률 · 체크포인트 · 경고 수                                         │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

| 영역 | 규칙 |
| --- | --- |
| 좌 레일 | 펼침 `rail/expanded` 168px, 접힘 `rail/collapsed` 48px(아이콘만, 툴팁에 이름). 창 너비 1280px 미만에서 자동 접힘(추정 기준, 실기 확인 대기). |
| 미리보기·타임라인 | 중앙 세로 분할(QSplitter). 기본 비율 3:1, 사용자가 조절하고 Studio 내부 설정에 저장합니다. |
| 우 인스펙터 | 기본 320px, 최소 280px. 접을 수 있지만 충돌·오류가 있으면 배지로 알립니다. |
| 상단바 | 화면 제목(`title`), 프로젝트·단계(`caption`), 오른쪽에 화면당 주 동작 하나(`veaRole="primary"`). |
| 하단바 | 엔진 연결·프로토콜, 실행 중 작업 진행률, 경고·오류 수. 클릭하면 S8 패널을 엽니다. |
| 모서리·간격 | 패널 `radius/panel` 6px, 컨트롤 `radius/control` 3px, 영역 사이 `space/3` 8px, 패널 안쪽 `space/4` 12px. |

오프스크린 스냅샷(`python -m vea_design snapshot`)은 이 골격과 상태 인코딩을 그립니다. 실제 미리보기·파형·편집 동작은 없습니다.

## 3. 터미널 없는 핵심 흐름 12단계

사용자가 터미널을 열지 않고 원본에서 Premiere 인계까지 가는 흐름입니다. 각 단계는 현재 CLI 동작과 같은 결과를 내야 하며, 화면이 새 편집 계산을 하지 않습니다(경계 규칙 "기능 동등성").

| 단계 | 사용자 행동(화면) | 브리지 호출 | 대응 CLI | 완료 조건 | 실패·복구 |
| --- | --- | --- | --- | --- | --- |
| 1 | 앱 실행, 엔진 연결 확인(S1) | `bridge.hello` | — | 프로토콜 호환, 하단바 "연결됨" | 불일치 시 작업 시작 금지, S9 안내 |
| 2 | 환경 점검(S9, 첫 실행 자동) | `diagnostics.check` | `vea setup check` | 실패 항목 0 | 항목별 `recovery.guidance` 표시 |
| 3 | 새 프로젝트 만들기(S2) | `project.create` | `vea receive`·`vea prepare`의 프로젝트 초기화 | `project.json` 생성 | `PROJECT_EXISTS`면 열기로 안내(덮어쓰지 않음) |
| 4 | 원본 선택·분석(S2→S3) | `media.streams` | `vea inspect` | 길이·FPS·스트림 표시 | 읽기 실패 시 경로 재선택 |
| 5 | 오디오 스트림 선택(S3) | `media.waveform` | `vea tracks`, `vea select-audio` | 전사 대상 스트림 확정 | 무음·채널 이상 경고 |
| 6 | 전사 실행(S4) | `transcription.start`, `job.status` | `vea transcribe` | 전사문 생성 | 취소·실패 시 체크포인트에서 재개(12단계) |
| 7 | 전사 검수·Glossary(S4) | 결과 읽기 | — | 사용자가 검수 완료 표시 | 저장 전 이탈 경고 |
| 8 | 편집 지시 입력·해석 미리보기(S5) | `roughcut.preview` | — (`writes_files: false`) | 해석 결과 표시 | 해석 경고를 인스펙터에 표시 |
| 9 | 러프컷·무음 후보 생성(S5→S6) | `roughcut.generate`, `silence.analyze` | `vea roughcut`, `vea silence-split` | 타임라인에 유지·삭제·음소거 표시 | 실패 작업은 S8에서 재시도 |
| 10 | 컷 검토·충돌 해결(S6) | `roughcut.preview` | — | 충돌 0건 | 충돌 배너가 승인 버튼을 막음 |
| 11 | 인계 계획 승인(S7) | `handoff.preview` → `handoff.approve(expected_plan_id)` | Premiere 인계 계획·승인(엔진 `premiere_handoff`) | 승인 기록, 상태 "승인" | `PLAN_CHANGED`면 다시 미리보기 |
| 12 | 인계 묶음 생성·Premiere 안내(S7, S8) | `handoff.build`, `checkpoint.list`/`checkpoint.resume` | `vea resume` | `ready` 또는 `needs_relink` 안내 | 재연결 안내, 기존 묶음 재사용(덮어쓰지 않음) |

대응 CLI 열은 같은 결과를 내는 CLI 명령이며, 직접 대응 명령이 없는 단계는 엔진 모듈을 적었습니다. 정확한 인자는 [브리지 프로토콜](VEA_STUDIO_BRIDGE_PROTOCOL.md) 표가 정본입니다.

지시서 v2.0 §10 대조: 이 표는 저장소의 브리지 메서드와 CLI를 기준으로 작성했습니다. 지시서 §10 원문은 공개 저장소에 없어 문구 단위 대조는 **검증 대기**이며, 차이가 나오면 이 표를 고칩니다.

## 4. 컴포넌트

모든 컴포넌트는 QSS 선택자(동적 속성)로 토큰에 묶입니다. 위젯 코드는 색을 직접 쓰지 않고 속성만 지정합니다.

### 4.1 버튼

| 종류 | 속성 | 기본 | hover | pressed/checked | focus | disabled |
| --- | --- | --- | --- | --- | --- | --- |
| 기본 | (없음) | `bg/raised`, 경계 `border/control` | `bg/hover`, 경계 `text/secondary` | `bg/selected`, 경계 `accent` | 경계 2px `accent` | `bg/panel`, 글자 `text/disabled` |
| 주 동작 | `veaRole="primary"` | `accent` 바탕, 글자 `on-accent` | 경계 `text/primary` | 같음 | 같음 | `bg/raised`, `text/disabled` |
| 위험 | `veaRole="danger"` | 글자·경계 `state/delete` | 기본과 같음 | 기본과 같음 | 같음 | 같음 |

높이는 밀도의 `control_height`(compact 28px, comfortable 32px), 글꼴 `label`. 화면당 주 동작 버튼은 하나입니다.

### 4.2 입력

`QLineEdit`, `QComboBox`, `QSpinBox`, 텍스트 영역. 바탕 `bg/panel`, 경계 `border/control`, hover 경계 `text/secondary`(hover 바탕에서도 3:1 유지), focus 2px `accent`. 잘못된 값은 `veaInvalid="true"`로 2px `state/delete` 경계와 함께 입력 아래 `caption` 문장으로 이유를 적습니다(색만으로 알리지 않음).

### 4.3 목록·표·트리

행 높이는 밀도의 `row_height`(compact 24px, comfortable 32px). 교대 행 `bg/raised`, hover `bg/hover`, 선택 `bg/selected` + `text/primary`. 헤더는 `label` 글꼴과 `text/secondary`.

### 4.4 타임라인 세그먼트·상태 배지

세그먼트와 배지는 [5절](#5-상태-표현)의 상태 인코딩을 그대로 씁니다. 세그먼트 = `bg/raised` 위에 상태 색 패턴(`qt_brush`) + 1단위(`space/1`) 상태 색 테두리 + 아이콘·한국어 이름. 단색 채움(`keep`) 위 글자는 `on-accent`, 패턴 채움 위 글자는 `text/primary`. 배지는 `QLabel[veaState=...]`: 상태 색 글자, 패턴에 대응하는 테두리 모양(실선·파선·점선·이중선).

### 4.5 미리보기·타임코드

미리보기 영역 `bg/panel`, 모서리 `radius/panel`. 타임코드는 `timecode`(12px/500, 고정폭 글꼴, 숫자 폭 고정)로 `HH:MM:SS:FF`. 재생 헤드는 `accent` 2px.

### 4.6 작업 진행·알림 배너

진행률 `QProgressBar`: 트랙 `bg/raised`, 채움 `accent`, 퍼센트 글자 표시. 배너 `QFrame[veaBanner=info|conflict|error]`: 왼쪽 4px 막대(`accent`/`state/conflict`/`state/delete`) + 아이콘 + 제목·설명 + 동작 버튼. 배너는 자동으로 사라지지 않습니다.

### 4.7 빈 상태·오류 상태·복구 상태

| 상태 | 표현 | 문구 원칙 | 동작 |
| --- | --- | --- | --- |
| 빈 상태 | `QFrame[veaEmpty="true"]`: `bg/panel`, `border/control` 파선, 가운데 아이콘·제목(`section`)·설명(`caption`) | 무엇이 없는지와 다음 행동 하나 | 주 동작 1개(예: "원본 가져오기") |
| 오류 상태 | `veaBanner="error"` + 오류 아이콘 | 무엇이 실패했는지, 원본·기존 산출물은 바뀌지 않았다는 사실, 엔진 오류 코드 | "다시 시도", "진단 열기"(S9) |
| 복구 상태 | `veaBanner="info"` + 체크포인트 단계 목록(S8) | 마지막 완료 단계와 재개 시 다시 하는 일 | "이어서 하기"(`checkpoint.resume`), "처음부터"(확인 대화상자) |
| 충돌 상태 | `veaBanner="conflict"` + 충돌 건수 배지 | 충돌 구간과 해결 방법 | 승인 버튼 비활성 + 이유 툴팁 |
| 엔진 끊김 | 하단바 상태 `state/delete` 아이콘 + 전체 화면 배너 | 작업은 중단되지 않았을 수 있음, 재연결 시 `job.list`로 확인 | "엔진 다시 연결" |

## 5. 상태 표현

편집 상태는 **색 + 아이콘 + 패턴**을 모두 써야 합니다(색각 이상·흑백 인쇄·스크린 리더 대응). 토큰 검증기가 다섯 상태의 색·아이콘·글리프·패턴·Qt 브러시가 서로 다른지 검사합니다(확인).

| 상태 | 색 토큰 | 값 | 아이콘(글리프) | 패턴(`Qt.BrushStyle`) | 배지 테두리 | 한국어 이름 |
| --- | --- | --- | --- | --- | --- | --- |
| 유지 | `state/keep` | `#4CC38A` | `check` (✓) | 단색(`SolidPattern`) | 실선 | 유지 |
| 삭제 | `state/delete` | `#F0605A` | `cut` (✕) | 사선(`BDiagPattern`) | 파선 | 삭제 |
| 음소거 | `state/mute` | `#A99BFF` | `speaker-off` (⊘) | 점(`Dense6Pattern`) | 점선 | 음소거 |
| 충돌 | `state/conflict` | `#F5AE4A` | `warning` (⚠) | 교차 사선(`DiagCrossPattern`) | 파선 | 충돌 |
| 승인 | `state/approve` | `#4A9BFF` | `lock-check` (✔) | 가로줄(`HorPattern`) | 이중선 | 승인 |

`state/approve`는 `accent`와 같은 값입니다. 승인은 "사람이 확인해 잠근 상태"라 강조색을 공유하되, 아이콘(자물쇠)과 가로줄 패턴으로 일반 선택(`bg/selected`)과 구별합니다. 스크린 리더용 접근성 이름은 한국어 이름을 씁니다.

## 6. 토큰과 생성기

### 6.1 토큰 값

| 분류 | 토큰 |
| --- | --- |
| 중립·강조 색 | `bg/app #161618`, `bg/panel #1F1F22`, `bg/raised #28282C`, `bg/hover #323238`, `bg/selected #233A57`, `border/subtle #33333A`, `border/control #70707C`, `text/primary #E6E6EA`, `text/secondary #A8A8B2`, `text/disabled #6E6E78`, `accent #4A9BFF`, `on-accent #0B1220` |
| 상태 색 | `state/keep #4CC38A`, `state/delete #F0605A`, `state/mute #A99BFF`, `state/conflict #F5AE4A`, `state/approve #4A9BFF` |
| 타이포그래피 | `caption 11/400`, `body 12/400`, `label 12/600`, `section 13/600`, `title 16/600`, `timecode 12/500 mono` (px/weight) |
| 글꼴 | UI: Pretendard → Segoe UI → SF Pro Text → Noto Sans KR → sans-serif. 고정폭: JetBrains Mono → Cascadia Mono → SF Mono → Consolas → monospace. 글꼴 파일은 저장소에 넣지 않습니다(이름 참조만). 동봉 조건은 [라이선스 감사](VEA_THIRD_PARTY_LICENSE_AUDIT.md) F8 |
| 간격 | `space/1..6` = 2/4/8/12/16/24 px |
| 밀도 | compact: 행 24px, 컨트롤 28px. comfortable: 행·컨트롤 32px. 명세의 "compact 24/28"을 행/컨트롤로 해석했습니다(추정) |
| 모서리 | `radius/none 0`, `radius/control 3`, `radius/panel 6` |
| 레이아웃 | `rail/expanded 168`, `rail/collapsed 48`, `focus_ring 2` |

### 6.2 대비 검증 (확인)

`tokens.json`의 `contrast` 그룹이 검사할 쌍을 선언하고, 테스트가 WCAG 2.x 상대 휘도 공식으로 모두 계산합니다. 현재 51쌍 모두 통과합니다(`python -m vea_design contrast`).

| 그룹 | 기준 | 전경 | 배경 | 최저값 |
| --- | --- | --- | --- | --- |
| `text` | 4.5 | `text/primary`, `text/secondary` | `bg/app`·`panel`·`raised`·`hover`·`selected` | 4.91 (`text/secondary` on `bg/selected`) |
| `accent_text` | 4.5 | `accent`, 상태 색 5종 | `bg/app`·`panel`·`raised` | 4.56 (`state/delete` on `bg/raised`) |
| `on_fill` | 4.5 | `on-accent` | `accent`, 상태 색 5종 | 5.82 (`state/delete`) |
| `control_boundary` | 3.0 | `border/control` | `bg/app`·`panel`·`raised` | 3.01 (`bg/raised`) |
| `control_boundary_hover` | 3.0 | `text/secondary` | `bg/hover`·`selected` | 4.91 |
| `state_graphics` | 3.0 | 상태 색, `accent` | `bg/hover`·`selected` | 3.60 (`state/delete` on `bg/selected`) |

예외(검사 제외, 사유는 `tokens.json`에 기록):

- `text/disabled`: WCAG 1.4.3이 비활성 컨트롤을 제외합니다. 대신 `text/secondary`보다 어두운지 검사합니다.
- `border/subtle`(1.17~1.44): 장식용 구분선입니다. 조작 가능한 컨트롤의 유일한 경계로 쓰지 않고 `border/control`을 씁니다.
- `border/control`은 `bg/hover`·`bg/selected` 위에서 3:1이 안 되므로(2.61·2.37) hover·선택 상태에서는 경계를 `text/secondary`로 바꿉니다. 생성된 QSS가 이 규칙을 따릅니다.
- `accent` 글자는 `bg/hover` 위에서 4.50(경계값)이라 글자 용도 검사에서 제외했습니다. hover 행 안의 링크 글자는 `text/primary`로 씁니다.

### 6.3 생성기 사용법

`design-system/`에서 실행합니다(PySide6 불필요, 스냅샷만 필요).

```text
python -m vea_design generate          # generated/vea-dark-{compact,comfortable}.qss 다시 만들기
python -m vea_design generate --check  # 동기화 검사
python -m vea_design contrast          # 대비 표
python -m vea_design lint [경로...]     # 하드코딩 색 금지 검사(기본: vea_design/)
python -m vea_design snapshot --out <png> [--density compact|comfortable] [--rail expanded|collapsed]
```

PySide6 앱에서는 `apply_theme(app, Theme.load(), "compact")` 한 줄로 Fusion 스타일, 토큰 `QPalette`, 생성 QSS를 적용합니다.

### 6.4 하드코딩 색 금지

테마 코드(`design-system/vea_design/`)에는 `#RGB`/`#RRGGBB`/`#RRGGBBAA`, `rgb()`/`rgba()` 숫자 리터럴, 숫자 `QColor(...)`, `Qt.white` 같은 전역 색이 있으면 안 됩니다. 색은 `theme.color("토큰")`으로만 얻습니다. `test_theme_code_has_no_hardcoded_colors`가 매 CI에서 검사하고, `test_lint_detects_literals`가 검사기 자체가 각 유형을 잡는지 확인합니다. 예외 주석(허용 pragma)은 두지 않았습니다. 생성 QSS는 토큰 값만 담는지(`test_qss_uses_only_token_colors`)로 따로 검사합니다.

GUI-01 spike(`spikes/gui-01/pyside6/vea_studio_poc.py`)는 동결된 실험 기록이라 하드코딩 색이 남아 있고 이 검사 대상이 아닙니다.

## 7. Figma 7페이지 구축 가이드

Figma 파일은 화면 디자인 원본(P2)이라 공개 저장소에 넣지 않습니다. 아래는 구축 규칙이며, 이 작업에서 Figma 파일이나 API를 만들거나 호출하지 않았습니다.

| 페이지 | 내용 | 규칙 |
| --- | --- | --- |
| 00 Cover·README | 버전, 정본 링크(`tokens.json` commit), 변경 기록 | 토큰 값을 여기서 정하지 않음. 저장소가 정본 |
| 01 Foundations | Variables 컬렉션 `color`, `space`, `radius`, `layout`, `density`(모드: compact·comfortable), Text styles 6종 | 변수 이름은 `tokens.json` 키와 글자 그대로 같게(`bg/app`, `space/3` …). 대비표를 함께 둠 |
| 02 Components | 4.1~4.6 컴포넌트, variant 속성 = QSS 동적 속성 이름(`veaRole`, `veaState`, `veaBanner` …) | 색·간격은 변수 참조만. 분리된(detached) 값 금지 |
| 03 States·Patterns | 상태 5종 × (세그먼트, 배지), 빈·오류·복구·충돌·엔진 끊김(4.7) | 색 + 아이콘 + 패턴 세 가지를 모두 보여 주고 흑백 미리보기 프레임을 함께 둠 |
| 04 Workspace | 통합 워크스페이스 1440×900·1280×800, 레일 펼침·접힘, 밀도 2종 | Auto layout. 레일 168/48, 인스펙터 320 |
| 05 Screens | S1~S9 | 각 프레임 이름에 화면 번호와 브리지 메서드를 주석으로 |
| 06 Flows·Handoff | 12단계 프로토타입, 개발 인계 메모, QA 결과 링크 | 단계 번호는 [3절](#3-터미널-없는-핵심-흐름-12단계)과 같게 |

토큰을 바꿀 때는 저장소 `tokens.json`을 먼저 바꾸고 테스트를 통과시킨 뒤 Figma Variables를 맞춥니다(단방향).

## 8. PySide6 수락 기준

두 종류의 검사를 섞지 않고 따로 표기합니다. 오프스크린 검사 통과는 Windows 실기 통과를 뜻하지 않습니다.

### 8.1 자동·오프스크린 검사

| # | 기준 | 검사 | 상태 |
| --- | --- | --- | --- |
| A1 | `tokens.json`이 필수 토큰·형식·상태 고유성을 만족 | `TokenContractTests` | 확인(CI, PySide6 없이) |
| A2 | 선언한 대비 쌍이 모두 기준 이상 | `ContrastTests` | 확인(CI) |
| A3 | 생성 QSS가 토큰 색만 쓰고 밀도·글꼴을 반영, 토큰 변경을 따라감 | `ThemeGenerationTests` | 확인(CI) |
| A4 | 커밋된 생성 QSS가 생성기 출력과 같음 | `test_generated_qss_is_in_sync` | 확인(CI) |
| A5 | 테마 코드에 하드코딩 색 없음, 엔진(`vea`) import 없음 | `HardcodedColorLintTests` | 확인(CI) |
| A6 | 실제 `QPalette`가 토큰 값으로 만들어지고 QSS가 파싱되며, 오프스크린 렌더링에서 배경·레일 색과 스냅샷 크기가 맞음 | `test_qpalette_and_offscreen_snapshot` | 확인(로컬 macOS, PySide6 6.12.1, `QT_QPA_PLATFORM=offscreen`). CI는 PySide6가 저장소 의존성이 아니라 **건너뜀** |

### 8.2 Windows 실기 QA (검증 대기)

[Windows 실기 체크리스트](WINDOWS_HOST_VALIDATION_CHECKLIST.md)와 같은 방식으로 기록하며, 실행 전에는 통과로 보지 않습니다.

- [ ] 100%·125%·150%·200% 배율에서 레일 168/48px, 행·컨트롤 높이, 글자 잘림 없음
- [ ] Pretendard 미설치 시 Segoe UI → 한글 대체 글꼴이 깨지지 않음, 고정폭 타임코드 자릿수 흔들림 없음
- [ ] 고대비 모드·다크 모드 전환 시 앱 팔레트가 유지되거나 의도대로 바뀜
- [ ] 키보드만으로 12단계 흐름 완주, focus 2px `accent` 링이 모든 컨트롤에서 보임
- [ ] Narrator로 상태 배지·세그먼트의 한국어 이름을 읽음
- [ ] 다중 모니터(배율 다름) 이동 시 레이아웃 유지
- [ ] 패턴 브러시가 GPU·원격 데스크톱에서도 구별됨

## 9. 배치와 Core·Studio 경계

[경계 설계](VEA_CORE_STUDIO_BOUNDARY.md)는 테마·화면 디자인 원본을 Studio 쪽 P2로, GUI-02 이후 프로덕션 GUI 코드를 Studio 저장소로 정했습니다. Studio 저장소는 아직 소유자 결정 대기입니다. 이 작업은 다음 조건으로 공개 저장소 최상위 `design-system/`에 두었습니다.

- **범위 한정:** 공개하는 것은 중립 다크 토큰, 접근성 대비 계약, 토큰→QSS·`QPalette` 생성기, 검사 코드와 이 문서입니다. 로고·아이콘 원본·브랜드 색 체계·Figma 원본·마케팅 이미지·Studio 앱 화면 코드는 넣지 않습니다(P2 유지).
- **의존 방향:** `design-system/`은 Core 엔진(`vea`)을 import하지 않고(테스트로 확인), Core도 `design-system/`을 import하지 않습니다. PySide6는 선택 의존입니다.
- **Studio 이전:** Studio 저장소가 생기면 Studio는 이 패키지를 MIT 조건으로 가져가거나 버전 고정해 씁니다. 브랜드 테마(상품 고유 색·아이콘)는 Studio 저장소에서 이 토큰을 덮어쓰는 방식으로 둡니다.
- **결정 대기:** 이 범위의 디자인 시스템을 P3(공개 가능)로 두는 것은 이 PR이 제안하는 분류입니다. 저장소 소유자가 PR 검토에서 승인하지 않으면 이 PR은 병합하지 않고 Studio 저장소로 옮깁니다.

## 10. 검증 대기와 후속 작업

- [ ] 지시서 v2.0 §10 원문과 [3절](#3-터미널-없는-핵심-흐름-12단계) 12단계 문구 대조
- [ ] 디자인 명세 원본과 9개 화면 목록·컴포넌트 번호(4.1~4.7) 대조
- [ ] [8.2](#82-windows-실기-qa-검증-대기) Windows 실기 QA 전부
- [ ] 레일 자동 접힘 기준 너비(1280px) 실사용 확인
- [ ] 소유자: `design-system/`의 P3 분류 승인 또는 Studio 저장소 이전 결정([9절](#9-배치와-corestudio-경계))
- [ ] 후속(GUI-02 나머지): 브리지 버전 계약 승격, Studio 앱 골격에서 `apply_theme` 사용
