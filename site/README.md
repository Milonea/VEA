# VEA 공식 홈페이지와 한·영 데모

`site/`는 VEA 공식 홈페이지(`index.html`)와 인터랙티브 데모(`demo.html`)의 정적 원본입니다. 빌드 도구·서버·외부 스크립트·글꼴·분석 도구 없이 HTML·CSS·JavaScript만으로 동작하며, 한국어·영어를 상단 `KO`/`EN` 버튼으로 전환합니다.

## 구성

| 파일 | 내용 |
| --- | --- |
| `index.html` | 소개, 원칙, 작업 흐름, R1~R7 상태, 검증 상태, 시작하기 |
| `demo.html` | 합성 60초 녹화로 무음 컷 → 의뢰서 지시(보존·삭제·충돌) → 승인 → 인계 SRT·시간 대응표를 조작하는 데모 |
| `assets/i18n.js` | 한국어·영어 메시지 사전과 전환 로직(`?lang=ko` 또는 `?lang=en` → 저장된 선택 → 브라우저 언어 → 한국어) |
| `assets/demo-core.js` | 데모 계산(브라우저·Node.js 공용). 실제 엔진을 호출하지 않는 단순화된 시뮬레이션 |
| `assets/demo.js` | 데모 화면 연결 |
| `assets/styles.css` | 반응형·다크/라이트 공용 스타일 |
| `tests/site.test.js` | 데모 계산·번역 사전 Node.js 테스트(`npm test`에 포함) |
| `tests/test_site_browser.py` | Playwright 브라우저 테스트: 홈↔데모 이동·새로고침의 언어 유지, 인계 생성 요청 무효화(CI에서 실행) |

로고와 파비콘은 저장소가 이미지 파일(`*.svg`, `*.png` 등)을 `.gitignore`로 막고 있어 별도 파일 없이 HTML 안의 인라인 SVG와 `data:` URI로 넣었습니다.

데모 결과는 실제 편집 성능이나 실기 검증 결과가 아닙니다. 페이지 문구도 [기능 지원표](../docs/FEATURE_SUPPORT_MATRIX.md)와 같은 상태(구현·자동 테스트 완료, 실기 검증 대기)만 말합니다. 상태가 바뀌면 `assets/i18n.js`의 해당 문구를 함께 고칩니다.

## 로컬에서 보기

`site/index.html`을 브라우저로 바로 열어도 됩니다. 로컬 서버로 보려면 다음을 실행합니다.

```bash
python -m http.server 8000 --directory site
# http://localhost:8000/ , http://localhost:8000/demo.html?lang=en
```

## 검증

```bash
python tools/check_site.py      # 로컬 자원·링크·CSP·한/영 키 일치·네트워크 API 금지
node --test site/tests/*.test.js
# 브라우저 테스트(선택 의존성: pip install playwright==1.59.0 && python -m playwright install chromium)
python -m unittest discover -s site/tests -p "test_*.py" -v
```

언어는 `?lang=` → 저장된 선택 → 브라우저 언어 → 한국어 순서로 정하고, 정해진 언어를 저장하면서 주소의 `lang`(기록을 남기지 않는 `replaceState`)과 사이트 안 링크의 `lang`에 함께 반영합니다. 그래서 홈↔데모 이동과 새로고침, 저장소를 쓸 수 없는 환경에서도 현재 언어가 유지됩니다.

데모의 "인계 묶음 생성" 결과(생성 또는 거부)는 누른 시점의 승인 ID·계획 지문에 묶입니다. 승인이나 계획이 바뀌면 이전 요청은 무효가 되고(생성 결과는 거부 사유로 바뀜), 다시 승인해도 자동으로 생성하지 않으므로 생성 버튼을 다시 눌러야 합니다.

`tools/check_site.py`는 CI(`.github/workflows/validate.yml`)와 `python tools/validate.py --scope all`에서도 실행됩니다. 브라우저 테스트는 Chromium 계열만 다룹니다. Safari·Firefox와 접근성 도구 검사는 자동화하지 않았으므로 수동으로 확인합니다.

## GitHub Pages 게시

`site/`는 상대 경로만 쓰므로 GitHub Pages에 그대로 올릴 수 있습니다. 저장소 설정 변경과 배포 워크플로 추가는 관리자 결정 사항이라 이 저장소에는 아직 포함하지 않았습니다. 게시할 때는 다음 중 하나를 고릅니다.

1. 저장소 Settings → Pages에서 GitHub Actions 배포를 켜고, `actions/upload-pages-artifact`(경로 `site`)와 `actions/deploy-pages`를 쓰는 워크플로를 별도 PR로 추가합니다.
2. 또는 `site/` 내용만 담은 게시용 브랜치를 Pages 원본으로 지정합니다.

페이지 안의 문서 링크는 `https://github.com/Milonea/VEA/blob/main/...` 절대 주소이며, `check_site.py`가 같은 경로의 파일이 저장소에 있는지 확인합니다.
