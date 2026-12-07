# Windows 프로덕션 안내

Windows는 실제 미디어 제작과 Premiere Pro 검증의 우선 대상입니다. Ryzen 9 3900X, RTX 2070 SUPER, RAM 64GB는 성능 참고 사양이며 필수 요구사항이 아닙니다.

## 현재 상태

VEA CLI, 미디어 엔진, Smart Silence UXP 패널과 Windows 설치 스크립트가 이전되어 있습니다. 다만 이번 대상 브랜치에서 Windows 생산환경 전체를 재검증하지 않았으므로, 실제 프로젝트 처리를 프로덕션 준비 완료로 표시하지 않습니다. 설치 후 실제 외장 Workspace와 Premiere 프로젝트의 백업 사본으로 체크리스트를 통과시켜야 합니다.

기본 설치 스크립트는 Whisper/CUDA를 자동 설치하지 않습니다. CPU Whisper는 `-WithWhisper`, 검증된 CUDA 환경은 `-WithWhisper -WithCuda`를 명시해 선택합니다. 가벼운 코드 개발에는 Whisper/GPU 옵션을 생략합니다.

## 릴리스 전에 필요한 검증

- Python·FFmpeg·FFprobe 설치와 버전 보고
- CPU 및 CUDA capability 탐지, 탐지 실패 시 안전한 fallback
- 선택 의존성만 설치하고 모델 캐시 위치 확인
- 원본 영상 보존 및 임시 디스크 공간 계산
- 다중 오디오 스트림과 자막·타임코드 싱크
- 대용량 미디어 처리 중 메모리·디스크 사용량
- 중단 후 체크포인트에서 재개 및 결과물 검증
- Premiere clone sequence, 충돌, 승인, 실행 결과 기록
- 외장 Workspace 연결 해제·재연결과 Unicode 경로

성능 테스트가 성공해도 원본 프로젝트 무결성이나 Premiere 결과를 자동으로 보증하지 않습니다. 체크리스트는 [Windows 호스트 검증표](WINDOWS_HOST_VALIDATION_CHECKLIST.md)를 사용합니다.

## 자동 검증용 개발 환경 준비

자동 테스트를 Windows에서 돌릴 때는 저장소 루트의 PowerShell에서 가상환경을 만들고 아래 두 방식 중 하나를 고릅니다. **권장은 방식 A**입니다. CI(`.github/workflows/validate.yml`)도 같은 방식을 씁니다.

```powershell
py -3.12 -m venv .venv-windows
.\.venv-windows\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

| 방식 | 설치 | `vea` 실행 | 차이 |
| --- | --- | --- | --- |
| A. editable 설치(권장) | `python -m pip install --no-deps -e ./engine` | `vea ...` 콘솔 명령 | 엔진 소스 변경이 바로 반영되고 콘솔 명령이 생깁니다. `engine/src/*.egg-info`가 생기며 `.gitignore` 대상입니다. |
| B. PYTHONPATH | 설치하지 않고 `$env:PYTHONPATH = "engine\src"` | `python -m vea ...` | 콘솔 명령 `vea`가 없습니다. 셸을 새로 열면 변수를 다시 설정해야 합니다. 설치 상태와 섞이면 어떤 사본이 import됐는지 헷갈리므로 한 환경에서는 한 방식만 씁니다. |

`--no-deps`는 Whisper·CUDA 같은 선택 백엔드를 빼고 엔진만 설치합니다. 전사 백엔드가 필요하면 `engine/scripts/install-windows.ps1 -WithWhisper`(CUDA는 `-WithCuda` 추가)를 씁니다. `packages/python` 계약 테스트는 테스트 파일이 직접 경로를 추가하므로 두 방식 모두 별도 설정이 필요 없습니다.

검사 명령은 [프로젝트 프로필](../.codex/PROJECT_PROFILE.md)의 Full required validation과 같습니다.

```powershell
python tools/validate_contracts.py
python -m unittest discover -s packages/python/tests -v
python -m pytest engine/tests -q
npm test
python tools/check_docs.py
python tools/check_public_hygiene.py
python tools/check_policy_integrity.py
```

### symlink 테스트와 개발자 모드

`engine/tests/test_output_guard.py`에는 출력 경로가 symlink로 원본을 가리킬 때 쓰기를 거부하는지 보는 케이스 4개가 있습니다. Windows는 **개발자 모드**(설정 → 시스템 → 개발자용 → 개발자 모드) 또는 관리자 셸에서만 일반 사용자의 symlink 생성을 허용합니다. 둘 다 아니면 fixture 준비가 `WinError 1314`로 실패하므로, 이 경우 해당 4개 케이스는 실패가 아니라 `SKIPPED`와 사유(“Windows symlink 생성 권한 없음(WinError 1314)”)로 보고됩니다. 다른 OSError는 그대로 실패합니다.

- symlink 보호까지 실제로 확인하려면 개발자 모드를 켠 뒤 다시 실행합니다. 기대 결과는 skip 0개입니다.
- 개발자 모드를 켤 수 없는 PC에서는 `pytest -rs`로 skip 사유를 기록하고, 검증 기록의 해당 항목을 PASS가 아닌 “SKIPPED(권한)”으로 남깁니다.
