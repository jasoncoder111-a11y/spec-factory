# T-04 Windows 오프라인 빌드 시험 준비

실행계획 T-04(사람 작업, 관련 F-15·아키텍처 §10·기획서 D-07)를 사람이 바로 해 볼 수 있도록 에이전트가 만든 보조 자료입니다. 공장 코드(`sf/`)와는 상관없는 일회성 시험이며, 결과는 F-15(`sf build-kit`, `build.ps1`)를 만들 때의 근거가 됩니다.

## 고정한 버전

| 항목 | 버전 | 근거 | 라이선스 |
| --- | --- | --- | --- |
| PyInstaller | 6.22.3 (win_amd64 wheel SHA256 `500bd58c…915458b`) | 6.21.0(2026-06-13)에서 "Add support for Python 3.15", 6.22.3(2026-09-12)이 최신 패치. `Requires-Python <3.16,>=3.8` | GPL 2.0 이상 + 부트로더 예외 |
| pyinstaller-hooks-contrib | 2026.11 | PyInstaller 6.22.3이 `>=2026.7` 요구 | GPL 2.0 또는 Apache 2.0 |
| Python (Windows) | 3.15.3, nuget.org `python` 패키지 (SHA256 `eab0df84…c6de7b4`) | python.org 공식 NuGet 배포본. 설치 없이 압축만 풀어 쓰므로 빌드 PC를 더럽히지 않음. NuGet 공개 SHA512와 일치 확인 | PSF |
| Django / waitress | 6.1.4 / 3.0.2 | 생성 시스템 스택(아키텍처 §10) | BSD-3 / ZPL 2.1 |

전체 해시는 [requirements.txt](requirements.txt)에 있습니다. 모두 PyPI가 공개한 wheel 해시이고 PyInstaller만 Windows 전용 wheel, 나머지는 순수 파이썬 wheel입니다.

## 파일

| 파일 | 하는 일 |
| --- | --- |
| `make-kit.sh` | 맥북(인터넷 연결)에서 wheel·Python 패키지를 받아 해시를 확인하고 `kit/`에 빌드 묶음과 `SHA256SUMS`를 만든다 |
| `build.bat`, `build.ps1` | Windows(인터넷 끊김)에서 무결성 확인 → Python 펼치기 → `pip install --no-index --require-hashes` → `manage.py check` → PyInstaller one-folder 빌드 → 실행 시험 → `result/` |
| `app/` | 빈 Django + waitress 시험 앱. `launcher.py`가 마이그레이션 → 127.0.0.1 빈 포트 → waitress → 브라우저 순으로 띄운다 |
| `CHECKLIST.md` | 사람이 따라 할 단계와 백신 차단 기록 칸 |

## 클라우드에서 확인한 것과 못 한 것 (2026-12-18, Linux·Python 3.13)

확인함:
- `make-kit.sh`가 Windows x64 · CPython 3.15 조건으로 의존성 12개를 `--require-hashes`로 모두 받음(빠진 의존성 없음), Python 3.15.3 패키지 해시 일치, 묶음 약 28MB
- 받은 wheel로 시험 앱 실행: `manage.py check` 통과, 마이그레이션 적용, `/health/` → `ok 4`, 8000번이 쓰이면 다른 포트로 열림
- `build.ps1`(PowerShell 7.5): 문법 오류 0, 무결성 확인 통과·파일 한 개 바꾸면 실패, 실행 시험 함수가 서버를 띄워 확인하고 끔

못 함(사람 작업): Windows PowerShell 5.1에서의 실제 실행, PyInstaller 빌드, Python 없는 PC 실행, 백신 반응.
