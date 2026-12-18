# GUI-01 기술 검증 스파이크

VEA Studio 데스크톱 호스트 후보(Tauri + React/TS, PySide6)를 같은 Python 브리지(`python -m vea.studio_bridge`, 프로토콜 `vea-studio-bridge-v0`)에 붙여 비교한 최소 코드입니다. 결과와 권장안은 [기술 검증 문서](../../docs/VEA_STUDIO_GUI_01_TECH_SPIKE.md)에 있습니다. 브리지는 이후 `vea-studio-bridge-v1`로 정식화되었고 v0 메서드를 그대로 제공합니다([프로토콜 문서](../../docs/VEA_STUDIO_BRIDGE_PROTOCOL.md)).

| 경로 | 내용 | 저장소 검사 |
| --- | --- | --- |
| `tests/bridge-client.test.mjs` | 실제 브리지를 띄워 공유 클라이언트와 파형 세션(두 파일 연달아 열기)을 검사 | `npm test`에 포함 |
| `tauri/` | Tauri 2 + React/TS PoC. 의존성은 저장소 빌드에 포함하지 않음 | 없음(`npm run build`는 수동) |
| `pyside6/vea_studio_poc.py` | PySide6 PoC와 `--smoke` 헤드리스 자체 검사 | 없음(PySide6는 저장소 의존성이 아님) |

스파이크 코드는 프로덕션 코드가 아닙니다. 원본 미디어를 쓰거나 지우지 않고, 검사용 미디어는 FFmpeg 시험 신호로 임시 폴더에 만들어 씁니다. `node_modules`, `dist`, Rust `target`, sidecar 바이너리는 커밋하지 않습니다.
