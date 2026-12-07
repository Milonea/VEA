# Extension 개발 안내

Extension은 콘텐츠별 Schema, Asset root, Glossary, Recipe와 Action 이름을 코어 밖에서 선언합니다. 현재 `contracts-v1.schema.json`에는 `ExtensionManifest`와 `CapabilityDeclaration` 형식이 정의되어 있습니다.

## 안전 규칙

- asset root와 참조 파일은 등록된 Extension root 안의 상대경로로 지정합니다.
- Schema validation과 capability 확인이 끝나기 전에는 Extension을 로드하지 않습니다.
- 임의 JavaScript/JSX 실행을 Manifest만으로 허용하지 않습니다.
- 필수 Capability가 없는 호스트에서는 Action을 비활성화합니다.
- 사용자 승인과 Preview가 필요한 편집 동작을 Extension 정책에서 끌 수 없습니다.
- 민감한 토큰, 실제 계정 ID와 개인 프로젝트 데이터는 Extension 패키지에 넣지 않습니다.

## 자산 보관

개인 제작 이미지, 음원, MOGRT와 콘텐츠 데이터는 외부 Workspace 또는 `extensions/local/` 아래에서 관리합니다. 해당 경로는 Git에서 제외됩니다. 예제 Extension은 합성 데이터만 포함하고, 배포할 자산을 넣을 때는 별도 권리 검토가 필요합니다.

## 등록과 호환성 검사

`packages/python/vea_extensions.py`가 Extension 디렉터리를 데이터로만 읽어 등록 여부를 판정합니다. Extension의 코드나 스크립트는 import·eval·실행하지 않습니다.

```bash
python packages/python/vea_extensions.py <EXTENSIONS_ROOT> --host <HOST_CAPABILITIES.json>
```

`<EXTENSIONS_ROOT>`의 바로 아래 하위 디렉터리마다 `extension.json`을 찾고 다음 순서로 검사합니다. 하나라도 오류가 있으면 그 Extension은 `blocked`이고 어떤 Action도 노출하지 않습니다.

| 순서 | 검사 | 진단 코드 |
| --- | --- | --- |
| 1 | `extension.json`이 일반 파일이고 `ExtensionManifest` 계약(스키마·상대 경로·중복 ID)을 통과 | `MANIFEST_MISSING`, `MANIFEST_UNREADABLE`, `MANIFEST_INVALID` |
| 2 | 루트 안에서 `extension_id`가 유일 | `EXTENSION_ID_DUPLICATE`(같은 ID 모두 차단) |
| 3 | `framework_compatibility`가 현재 프레임워크 버전(`0.1.0`)을 허용 | `FRAMEWORK_TOO_OLD`, `FRAMEWORK_TOO_NEW`, `FRAMEWORK_VERSION_INVALID` |
| 4 | `schemas`·`asset_roots`가 symlink를 따라가도 Extension 디렉터리 안에 있고, schema는 유효한 JSON Schema, asset root는 디렉터리 | `PATH_ESCAPES_EXTENSION`, `SCHEMA_MISSING`, `SCHEMA_INVALID`, `ASSET_ROOT_MISSING` |
| 5 | `required: true` capability를 호스트가 `available`로 보고하고 버전이 호환(주 버전 같음, 호스트 버전 ≥ 요청) | `CAPABILITY_UNAVAILABLE`, `CAPABILITY_VERSION_MISMATCH`, `CAPABILITY_VERSION_INVALID` |

선택 capability(`required: false`)가 없으면 경고만 남기고 등록합니다. 루트 아래의 symlink 디렉터리는 `EXTENSION_IS_SYMLINK`로 차단합니다. 호스트 보고서는 `CapabilityDeclaration` 문서의 JSON 배열이며, 배열이 아닌 값(`{}`, `null`, 문자열 등)이나 같은 ID가 두 번 나오면 입력 오류입니다(`extension registry: FAIL (... must contain a JSON array ...)`). 종료 코드는 전부 등록 0, 차단 있음 2, 입력 오류 1입니다.

## 현재 한계

- 등록 판정은 Python에만 있습니다. UXP 패널이 이 결과를 읽어 Action 버튼을 켜고 끄는 승인 UI와 실제 호스트 capability probe는 아직 없습니다. Premiere 27.0에서 어떤 capability가 `available`인지는 실기 체크리스트([Windows 호스트 검증표](WINDOWS_HOST_VALIDATION_CHECKLIST.md))로 확인합니다.
- `actions[].recipe_id`가 실제 Recipe를 가리키는지는 Recipe 저장소가 정해지지 않아 검사하지 않습니다.
- 전체 legacy Recipe action mapping 중 `set_text`는 공통 `PlanOperation`에 대응 action이 없어 계속 차단합니다(계약 확장 결정 필요).
- 개인 콘텐츠 확장팩은 공개 저장소에 포함되지 않았습니다.
