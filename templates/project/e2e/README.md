# {{project}} E2E

사용자 시나리오(`docs/3-user-scenario.md`의 SC-xx)를 Playwright로 끝까지 돌리는 테스트 폴더입니다. 공장의 `sf gate e2e`가 이 폴더를 돌려 PRD §7.2 검사 16(E2E)과 검사 15의 네트워크 차단 실행을 판정합니다.

## 파일

| 파일 | 누가 만드나 | 내용 |
| --- | --- | --- |
| `conftest.py` | 공장 템플릿 | 시나리오마다 새 데이터 폴더로 서버 기동, 시스템 Chrome, 127.0.0.1 밖 요청 차단, 스크린샷 |
| `e2e_settings.py` | 공장 템플릿 | E2E 서버용 Django 설정 (임시 데이터 폴더, 바깥 소켓 연결 차단) |
| `requirements.txt` | 공장 템플릿 | E2E 파이썬 의존성 (정확한 버전 고정) |
| `test_common_screens.py` | 공장 템플릿 | 찍은 화면이 모두 열리고 엑셀·백업·정보가 되는지. 업무 앱을 찍기 전에는 건너뛴다 |
| `test_scNN_<이름>.py` | 프로젝트 | 시나리오 SC-NN 하나에 파일 하나 |
| `seed_data.py` | 프로젝트 | 준비 데이터 함수 (`servers.prepare("이름", "함수")`가 부른다) |
| `screenshots/` | 실행 결과 | 실행마다 새로 남긴다. 저장소에 넣지 않는다 (`.gitignore`) |

## 준비

E2E 파이썬은 백엔드 가상환경과 따로 둡니다. 브라우저는 내려받지 않고 컴퓨터에 설치된 Chrome을 씁니다.

```sh
python3 -m venv e2e/.venv
e2e/.venv/bin/pip install -r e2e/requirements.txt
```

다른 곳의 파이썬을 쓰려면 `sf.toml`의 `[e2e] python`이나 환경 변수 `SF_E2E_PYTHON`에 경로를 적습니다. 서버는 `backend/.venv/bin/python`으로 띄우고, 다른 파이썬이면 `E2E_SERVER_PYTHON`에 적습니다.

## 실행

```sh
sf gate e2e                                  # 공장 관문 (커밋한 상태에서)
e2e/.venv/bin/python -m pytest -q e2e        # 직접 돌려 보기
```

- 커밋하지 않은 변경이 있으면 `sf gate e2e`는 돌지 않습니다. 판정은 커밋에 묶입니다.
- `E2E_HEADED=1`이면 브라우저 창을 띄웁니다. `E2E_PACKAGE`에 빌드한 실행 파일을 적으면 개발 서버 대신 그것을 띄웁니다.

## 시나리오 테스트 쓰는 법

- SC 하나마다 `test_scNN_<이름>.py` 하나. 파일 이름이나 테스트 docstring에 `SC-NN`이 있어야 관문이 대응을 찾습니다. 테스트가 없는 SC가 있으면 검사 16이 실패합니다.
- `servers.prepare(...)`로 새 데이터 폴더를 만들고 `servers.serve(...)`로 서버를 띄운 뒤 `open_session(server)`으로 브라우저를 엽니다.
- 단계마다 `session.shot("01-목록")`이나 `screenshot(page, "01-목록")`으로 스크린샷을 남깁니다. 이번 실행의 스크린샷이 없으면 검사 16이 실패합니다.
- 끝에 `session.assert_clean()`으로 바깥 요청·콘솔 오류·5xx가 없음을 확인합니다.
- 테스트 데이터는 지어낸 값만 씁니다.

## 네트워크 차단 (검사 15 실행)

`sf gate e2e`는 pytest에 두 환경 변수를 넘깁니다.

- `PYTHONPATH` 맨 앞의 공장 소켓 가드: 이 환경을 물려받은 파이썬 프로세스에서 127.0.0.1 밖 연결과 바깥 이름 풀이를 막고 `server <대상>`을 적습니다.
- `SF_NET_LOG`: 막은 시도를 한 줄씩 적는 파일. `conftest.py`는 브라우저에서 끊은 요청을 `browser <URL>`로 적습니다.

그래서 서버 프로세스에는 `os.environ`을 그대로 물려줘야 합니다(`conftest.py`의 `_server_env`). 이 파일에 한 줄이라도 있으면 검사 15가 실패합니다. 관리자 권한이 필요 없는 대신 OS 수준 차단은 아니어서, 파이썬 밖 프로그램의 연결은 Windows 패키지 실행 시험(검사 17)이 잡습니다.
