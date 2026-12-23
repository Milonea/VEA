# BETA-04 경쟁 제품 비교 프로토콜 — 결과 품질과 오프라인 동작

이 문서는 Linear `AMO-46`(BETA-04: 주요 경쟁 제품 실측 비교)을 실제 장비에서 측정할 때 따르는 절차입니다. 측정자는 [비교 템플릿](beta-04-경쟁-비교-템플릿.json)을 복사해 값을 채운 뒤, 집계 도구로 비교표와 Markdown·HTML 보고서를 만듭니다.

> [Apple M2 선행 실측](beta-04-mac/README.md)은 합성 영상 한 편을 VEA로 처리한 시간과 컷·자막 정확도를 기록했습니다. 외부 제품과 편집자 시간은 실측 대기 중입니다. 도구 테스트(`engine/tests/test_competitor_comparison.py`)와 `sample` 명령의 합성 기록은 판정 경계와 보고서 형식만 확인합니다. 합성 기록 보고서는 주장 가능한 우위를 비워 두고, 실측하지 않은 항목은 `미측정`으로 남깁니다.

## 1. AMO-16과의 관계

| 구분 | [AMO-16 비교 실측](amo-16-비교-실측-프로토콜.md) | BETA-04 경쟁 비교(이 문서) |
| --- | --- | --- |
| 도구 | `python -m vea.comparison_benchmark` | `python -m vea.competitor_comparison` |
| 보는 것 | PRD의 네 축(시간·반복 설정·한국어·복구)에 대한 제품 합격과 경쟁 우위 | 같은 원본·같은 시나리오에서 잰 결과 품질(편집 소요 시간, 컷 오탐·미탐, 자막 품질, 오프라인 동작)의 제품별 비교표 |
| 결과 | 합격·불합격·미측정과 종료 코드 판정 | 우위·동등·열위·혼재·미측정 비교표와 Markdown·HTML·JSON 보고서 |

- 제품 목록, 증거 필드, 환경 동일성 규칙, 재측정 규칙은 AMO-16과 같습니다([AMO-16 3장](amo-16-비교-실측-프로토콜.md#3-증거-규칙-모든-축-공통)). 도구도 같은 검사 코드를 씁니다.
- PRD의 네 축에 대한 출시·판매 판정은 계속 AMO-16 도구로 냅니다. BETA-04 보고서는 그 판정을 대신하지 않고, 결과 품질 차이를 보여 주는 비교 자료입니다.
- 비교 대상은 AMO-16과 같은 `premiere`(Premiere Pro 수동 편집, 기준선), `firecut`, `recut`, `cutback`(Cutback Premiere Assistant), `vrew`, `makemyclip`(MakeMyClip)입니다. 다른 제품을 추가하려면 `vea.comparison_benchmark.PRODUCT_NAMES`와 두 프로토콜을 함께 바꿉니다.

## 2. 집계 도구

```sh
python -m pip install -e ./engine        # 처음 한 번
cp docs/benchmark/beta-04-경쟁-비교-템플릿.json <작업 폴더>/beta04-measurements.json
python -m vea.competitor_comparison validate <작업 폴더>/beta04-measurements.json
python -m vea.competitor_comparison summarize <작업 폴더>/beta04-measurements.json
python -m vea.competitor_comparison report <작업 폴더>/beta04-measurements.json --output <작업 폴더>/beta04-report.md
python -m vea.competitor_comparison report <작업 폴더>/beta04-measurements.json --output <작업 폴더>/beta04-report.html
python -m vea.competitor_comparison report <작업 폴더>/beta04-measurements.json --output <작업 폴더>/beta04-report.json
python -m vea.competitor_comparison sample --output <작업 폴더>/beta04-synthetic.json   # 도구 확인용 합성 기록
```

- `validate`는 파일 형식을 검사하고, 제외될 기록과 측정값을 사유와 함께 보여 줍니다.
- `summarize`는 비교표와 차원별 결과를 터미널에 출력합니다. `--json`은 보고서 JSON을 출력합니다.
- `report`는 `--output` 확장자(`.md`, `.html`, `.json`)나 `--format markdown|html|json`으로 형식을 고릅니다. 보고서 파일은 새로 만들기만 합니다. 같은 이름의 파일이 이미 있으면 덮어쓰지 않고 종료 코드 2로 끝납니다.
- HTML 보고서는 파일 하나로 열리며 외부 글꼴·스크립트·네트워크 요청이 없습니다(CSP로 차단).
- 종료 코드는 `0` 정상, `2` 입력 오류(파일 형식, 스키마, 같은 제품·원본 중복, 기존 보고서 파일 등)입니다. 비교 결과(우위·열위)는 종료 코드에 반영하지 않습니다.
- 실측 원본 기록과 보고서는 저장소 밖 작업 폴더에 둡니다. 위 Mac 선행 실측은 공개용 시험 신호에서 얻은 수치와 해시, 비식별 환경 정보만 선별해 수록했습니다. 원본 미디어, 전사문, 고객 식별 정보, 사용자별 절대 경로는 저장소에 커밋하지 않습니다([보안·개인정보](../SECURITY_PRIVACY.md)).

## 3. 기록 형식

`runs[]`의 항목 하나는 한 제품이 한 원본을 처리한 결과입니다. 공통 증거(AMO-16과 같음)에 더해 아래 값을 적습니다.

| 필드 | 내용 |
| --- | --- |
| `scenario` | `monologue_10m`(10분 독백), `gameplay_30m`(30분 게임), `multitrack_1h`(1시간 다중 트랙), `vfr_3h`(3시간 이상 VFR), `instruction_conflict`(지시 충돌), `revision_rerender`(수정 재출력), `other`(기타) 중 하나 |
| `time` | 편집 소요 시간(선택) |
| `cuts` | 컷 정확도(선택) |
| `subtitles` | 자막 품질(선택) |
| `offline` | 로컬 오프라인 동작(선택) |

- 측정값 객체 네 개는 각각 선택입니다. 재지 않은 차원은 객체를 지우거나 `null`로 둡니다. 값이 잘못된 객체는 그 차원만 제외되고 기록의 다른 차원은 그대로 집계됩니다.
- 공통 증거가 빠지거나 `scenario`가 목록에 없으면 기록 전체가 제외됩니다.
- **같은 원본 짝:** 비교는 VEA와 비교 대상이 같은 `source_id`·같은 `scenario`·같은 환경(`machine_id`·`os`·`gpu`·`storage`)으로 측정한 기록끼리만 합니다. 다르면 그 짝은 사유와 함께 빠집니다.
- **같은 정답 기준:** 같은 원본 짝이라도 `cuts`의 `reference_cut_ranges`·`required_keep_ranges_total`, `subtitles`의 `reference_characters`·`timing_checkpoints`가 다르면 그 짝은 해당 차원에서만 사유와 함께 빠지고, 최소 짝 수는 남은 짝으로 다시 셉니다.
- **판정 값:** 허용치와 우열은 반올림하지 않은 값으로 판정합니다. 보고서의 비율·프레임 값은 표시용으로만 반올림합니다.
- `session.synthetic`은 생략하거나 불리언 `true`/`false`로 적습니다. 문자열 `"true"` 등은 입력 오류(종료 코드 2)입니다.

### 3.1 `time` — 편집 소요 시간

| 값 | 내용 |
| --- | --- |
| `editor_intervention_seconds` | 파일 선택부터 Premiere 검수 완료까지 편집자가 조작·판단한 시간 |
| `rework_seconds` | 결과 품질을 맞추려고 한 재작업과 다른 도구로 보완한 시간(PRD 공통 비교법) |
| `machine_wait_seconds`, `total_elapsed_seconds` | 기계 대기와 총 경과 시간(별도 보고) |

편집 소요 시간은 `개입 + 재작업`입니다. 짝마다 `1 - VEA 소요 / 비교 대상 소요`를 계산하고, 그 중앙값이 0보다 크면 우위, 0이면 동등, 0보다 작으면 열위입니다. 같은 원본 짝이 20건(AMO-16과 같음) 미만이면 미측정입니다. 같은 짝의 VEA `cuts`에 유지 구간 누락이 있으면 시간이 짧아도 열위로 둡니다.

### 3.2 `cuts` — 컷 정확도(오탐·미탐)

| 값 | 내용 |
| --- | --- |
| `reference_cut_ranges` | 검수자가 미리 정한 정답 삭제 구간 수 |
| `true_positive_cuts` | 정답 구간과 맞게 자른 수 |
| `false_positive_cuts` | 오탐: 자르면 안 되는데 자른 구간 수 |
| `false_negative_cuts` | 미탐: 놓친 정답 구간 수 |
| `required_keep_ranges_total`, `required_keep_ranges_missed` | 의뢰서에 명시된 유지 구간 수와 결과에서 빠진 수 |

- `true_positive_cuts + false_negative_cuts`는 `reference_cut_ranges`와 같아야 합니다. 맞는지 판단하는 경계 허용치는 측정 전에 정하고 `settings`나 `review_log`에 남깁니다.
- 짝의 값을 합산해 정밀도 `TP / (TP + FP)`, 재현율 `TP / (TP + FN)`, F1을 계산합니다. 자른 구간이 하나도 없으면 정밀도는 1로 봅니다.
- VEA F1이 높으면 우위, 같으면 동등, 낮으면 열위입니다. VEA가 명시된 유지 구간을 하나라도 누락하면 F1과 관계없이 열위입니다. 같은 원본 짝 10건 미만이거나 정답 구간 합계가 0이면 미측정입니다.

### 3.3 `subtitles` — 자막 품질

| 값 | 내용 |
| --- | --- |
| `reference_characters` | 정답 자막 문자 수(공백 제외 권장, 측정 전에 기준을 고정) |
| `character_errors` | 치환·삭제·삽입 문자 수 |
| `timing_checkpoints` | 시간 검사점 수 |
| `max_timing_error_frames` | 검사점 시간 오차 최대(프레임) |

- 짝의 값을 합산해 문자 오류율(CER)을 계산하고, 시간 오차는 최댓값을 봅니다.
- VEA 시간 오차 최대가 1프레임(PRD R5 허용치)을 넘으면 열위입니다.
- CER과 시간 오차가 모두 VEA 쪽이 같거나 낫고 하나라도 나으면 우위, 둘 다 같으면 동등, 둘 다 같거나 나쁘면 열위, 엇갈리면 혼재입니다. 같은 원본 짝 10건 미만이면 미측정입니다.

### 3.4 `offline` — 로컬 오프라인 동작

| 값 | 내용 |
| --- | --- |
| `network_disabled` | 네트워크를 끈 상태였는지. `true`만 오프라인 기록으로 집계 |
| `completed` | 입력부터 출력까지 끝까지 완료했는지 |
| `uploads_detected` | 방화벽·패킷 기록 등으로 외부 전송이 감지됐는지 |

- 최초 모델·라이선스 설치처럼 측정 전 한 번 필요한 온라인 단계는 측정에 넣지 않고 `settings`에 적습니다.
- 짝의 모든 기록이 완료하고 외부 전송이 없으면 그 제품은 오프라인 동작으로 봅니다. VEA만 오프라인 동작이면 우위, 둘 다면 동등, VEA가 아니면 열위(비교 대상도 아니면 동등)입니다. 짝이 없으면 미측정입니다.

## 4. 판정 값과 우위 주장

| 값 | 표시 | 뜻 |
| --- | --- | --- |
| `advantage` | 우위 | VEA가 낫고 우위를 주장할 수 있음 |
| `parity` | 동등 | 차이 없음 |
| `disadvantage` | 열위 | 비교 대상이 낫거나, VEA가 유지 구간 누락·자막 허용치 초과·오프라인 미완료로 우위를 주장할 수 없음 |
| `mixed` | 혼재 | 자막의 CER과 시간 오차 우열이 엇갈림 |
| `unmeasured` | 미측정 | 짝 부족, 증거 누락, 비교 불가 |

- 보고서의 `claims`에는 경쟁 제품 대비 `우위`인 (차원, 제품)만 들어갑니다. 기준선(Premiere Pro 수동 편집) 대비 우위는 경쟁 우위가 아니므로 `baseline_advantages`에 따로 둡니다.
- 세션에 `"synthetic": true`가 있으면 보고서 맨 위에 합성 표시가 붙고, `claims`와 `baseline_advantages`는 비어 있습니다. 계산된 조합은 `synthetic_advantages`에만 남습니다.
- 판매 문구에는 `claims`에 있고 `review_log` 증거를 확인한 조합만 씁니다. PRD 네 축의 우위는 AMO-16 판정(`competitive_advantage.claims`)도 함께 확인합니다.

## 5. 절차

1. 측정 전에 원본, 의뢰서, 정답 컷 구간, 정답 자막과 검사점, 경계 허용치를 고정합니다. 시나리오마다 원본을 고르게 배정합니다.
2. 같은 PC에서 같은 숙련자가 도구 순서를 번갈아 실행합니다. 각 제품 설정은 `settings`에 적습니다.
3. 개입·재작업 시간은 타이머로 재고, 화면 녹화나 타이머 로그를 `review_log`로 남깁니다.
4. 검수자가 정답과 대조해 오탐·미탐·유지 구간 누락·자막 오류·시간 오차를 셉니다.
5. 오프라인 측정은 네트워크를 끈 뒤 같은 원본을 처음부터 끝까지 처리하고, 외부 전송 감지 방법을 `settings`에 적습니다.
6. `report`로 Markdown·HTML·JSON 보고서를 만들어 기록 파일, `review_log`와 함께 저장소 밖에 보관합니다.
7. `AMO-46`에는 비교표, 짝 수, 제외 사유를 적고, `미측정` 항목은 이유와 다음 측정 계획을 남깁니다. 실기 장비 검사가 필요한 항목은 [통합 테스트 체크리스트](../INTEGRATION_TEST_CHECKLIST.md)를 기준으로 합니다.
