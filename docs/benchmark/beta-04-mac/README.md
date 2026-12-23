# AMO-46 · Apple M2에서 측정한 VEA 러프컷과 한국어 전사

2026년 12월 24일(KST), **30초 합성 영상 한 편을 24초로 편집하고 자막을 만드는 데 중앙값 7.929초**가 걸렸습니다. 세 번 모두 지시한 프레임을 정확히 남겼습니다. 첫 자막은 발화보다 약 0.502초 일찍 시작해 [BETA-04 허용치](../beta-04-경쟁-비교-프로토콜.md) 1프레임을 넘었습니다.

[실행별 기록](review.json) · [하네스 입력](measurements.json) · [자동 생성 보고서](report.md) · [집계 JSON](report.json)

## 처리 시간과 비용

| 새 프로젝트 | `vea prepare` (초) | `vea transcribe` (초) | 합계 (초) | 자식 프로세스 CPU 시간 (초) |
| --- | ---: | ---: | ---: | ---: |
| 1 | 0.538 | 8.139 | 8.676 | 17.09 |
| 2 | 0.964 | 6.965 | 7.929 | 16.59 |
| 3 | 0.566 | 5.089 | 5.655 | 14.87 |

- 각 명령의 프로세스 시작부터 종료까지 `perf_counter`로 재고, 반올림 전 값을 합산했습니다. 원본 합성과 채점은 제외했습니다. 매번 모델 로딩을 포함하며 전사 청크 캐시 적중은 0건입니다. OS 파일 캐시는 초기화하지 않았습니다.
- 로컬 처리에 사용한 CPU 시간의 중앙값은 **16.59 CPU초**입니다. `os.times()`의 자식 프로세스 사용자·시스템 시간 차이를 더했습니다. 여러 코어의 작업 시간이 누적됩니다.
- 최종 자막 3개를 로컬 Whisper 토크나이저로 각각 다시 인코딩하면 매회 **15 + 19 + 15 = 49토큰**입니다. 특수 토큰과 디코더 내부 연산은 집계에서 제외했습니다. 로컬 모델만 사용해 VEA의 과금 대상 API 토큰은 0개, 해당 API 요금은 0원입니다. 전력량과 장비 비용은 미측정이므로 총비용은 알 수 없습니다.
- 파일 선택부터 Premiere 검수까지의 편집자 개입·재작업 시간은 재지 않았습니다. 하네스의 `time`은 `null`입니다. 모델은 로컬 캐시에서 읽었고 시스템 네트워크 차단과 패킷 검사는 수행하지 않아 `offline`도 `null`입니다.

## 결과 대조

| 항목 | 사전 기준 | 세 번의 공통 결과 |
| --- | --- | --- |
| 컷 | 30fps, 반열린 삭제 구간 [240, 330), [570, 660), 오차 0프레임 | TP 2, FP 0, FN 0, 정밀도·재현율·F1 각각 1.0 |
| 유지 | [0, 240), [330, 570), [660, 900) | 누락 0/3 |
| 문자 | 합성에 쓴 한국어 세 문장, 공백 제외·문장 부호 포함, 편집 거리 | 오류 1/74자, CER 1.35% |
| 시작·끝 | 16비트 PCM 절댓값 328 이상인 첫 샘플 시작과 마지막 샘플 직후, 러프컷 기준 0.501958초와 20.047083초 | 첫 자막 시작 0초, 마지막 자막 끝 19.76초. 최대 오차 15.059프레임 |

컷은 `edit_map.json`의 원본 프레임을 지시와 대조했습니다. 이 실험은 명시된 편집 구간의 적용 정확도만 다룹니다. 자막 시간 검사는 두 지점에 한정했습니다. `transcript_review.md`는 8초와 16초의 컷을 가로지르는 자막 두 개에 청취 검수를 요청했습니다. 실제 녹음, 장시간 영상, 수동 검수 결과로 일반화할 수 없습니다.

## 외부 실측 대기

| 대상 | 상태 |
| --- | --- |
| Premiere Pro 수동 편집 기준선 | [실측 대기] |
| Premiere Auto-Transcribe | [실측 대기] |
| FireCut | [실측 대기] |
| Recut | [실측 대기] |
| Cutback Premiere Assistant | [실측 대기] |
| Vrew | [실측 대기] |
| MakeMyClip | [실측 대기] |

세 번의 반복은 같은 원본 한 건으로 집계했습니다. `session.synthetic=false`는 실제 실행 기록을 뜻하며 원본은 시험용 합성 미디어입니다. `local_processing`과 `external_status`는 부가 기록으로, 하네스의 비교 계산에서 제외됩니다. Auto-Transcribe는 수동 편집 기준선과 별도로 추적합니다. 외부 제품은 `runs`에 넣지 않아 비교 짝은 0건이며 우위 판정은 없습니다. 다음 측정에서는 동일 환경·원본·정답을 사용해 제품별로 편집 시간 20쌍, 컷과 자막 각 10쌍, 네트워크 차단 검사 1쌍 이상을 확보해야 합니다.

## 재현

측정 환경은 macOS 27.2.1 arm64, Apple M2 CPU, 내장 SSD, Python 3.13.3, FFmpeg 7.1.1, VEA 0.1.0(`ec107f2`), faster-whisper 1.2.1, CTranslate2 4.9.4입니다. macOS용 엔진 의존성, FFmpeg와 FFprobe, Yuna 음성, 로컬 캐시에 설치한 `Systran/faster-whisper-small`이 필요합니다. 모델 리비전과 실행 옵션은 하네스 입력에 있습니다.

```sh
work=$(mktemp -d)
python tools/measure_beta04_mac.py "$work/run"
input=docs/benchmark/beta-04-mac/measurements.json
python -m vea.competitor_comparison validate "$input"
python -m vea.competitor_comparison summarize "$input"
python -m vea.competitor_comparison report "$input" --output "$work/report.md"
python -m vea.competitor_comparison report "$input" --output "$work/report.json"
python -m vea.competitor_comparison report "$input" --output "$work/report.html"
```

[측정 스크립트](../../../tools/measure_beta04_mac.py)는 새 폴더에 시험 영상, 프로젝트 세 개와 `review.json`을 만듭니다. 이어지는 하네스 명령은 **공개한 입력**을 재집계합니다. 재실측할 때는 입력을 작업 폴더에 복사해 새 환경·원본 해시·시각·측정값과 메모를 반영하세요. 음성 버전 등에 따라 해시가 달라지면 별도 원본으로 취급합니다. 원본, 전사문, 프로젝트, 경로를 포함한 로그는 저장소 밖에 보관합니다.
