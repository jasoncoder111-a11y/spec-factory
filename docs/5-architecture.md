# 로컬 AI 시스템 생성 체계 아키텍처

| 항목 | 내용 |
| --- | --- |
| 문서 ID | SF-06 · 체인 5단계 `5-architecture.md` |
| 버전·상태 | v0.2 · 초안 (2026-12-17) |
| 작성·승인 | @jason · 미승인 |
| 기준 문서 | 기획서 v1.1, 도메인정의서 v1.1, PRD v0.4, 사용자 시나리오 v1.1, 와이어프레임 v0.2 |
| 다음 문서 | ERD·스키마 (`6-erd.md`, `schema.sql`) → 명령 인터페이스 명세·스웨거 (`7-cli-spec.md`, `7-swagger.json`) → 실행계획 (`8-plan.md`) |
| 대상 | ① 공장(SpecFactory): 맥북에서 도는 생성 체계 ② 생성 시스템: 공장이 만들어 PyInstaller로 배포하는 Django 업무 시스템 |
| 역할 | PRD NFR-14(SOLID 원칙 준수)·NFR-16(클린 아키텍처 준수)의 상세 기준. 레이어·의존성·명명·테스트·설정·디렉터리 규칙은 이 문서가 기준이다 (교안 05의 5단계: 프로젝트 구조 원칙 + 구성도 + 기술 스택 재검토) |

## 1. 범위와 요약

공장과 생성 시스템은 같은 레이어 규칙을 따릅니다. 바깥(화면·명령·어댑터)은 안쪽(유스케이스·도메인)에 의존하고, 반대 방향은 없습니다. 이 규칙은 import-linter 관문(PRD §7.2 검사 5)이 자동으로 검사합니다.

교안 07은 AGENTS.md를 짧게 두라고 권합니다. 모델이 SOLID와 Clean Architecture를 이미 알기 때문입니다. 그래서 AGENTS.md에는 PRD §7.3의 짧은 지시만 두고, 이 문서는 "이 프로젝트에서 그 원칙이 무엇을 뜻하는가"를 구체 규칙으로 적습니다. 지켰는지는 관문 도구가 판정합니다.

저장소에는 이 문서를 `docs/5-architecture.md` 하나로 둡니다. §8·§9의 구성도는 mermaid 코드로 같은 파일 안에 있습니다.

## 2. 최상위 원칙

모든 코드는 아래 여섯 원칙을 따릅니다. 1~3은 AGENTS.md에 한 줄씩 들어가고(PRD §7.3), 4~6은 관문이 확인합니다.

1. **SOLID 원칙과 Clean Architecture를 반드시 지킨다.** 이 프로젝트에서의 뜻은 아래 표와 §3이 정한다 (PRD NFR-14, NFR-16, 도메인정의서 BR-29).
2. **오버엔지니어링 금지.** 구현이 하나뿐인 인터페이스, 쓰이지 않는 추상 클래스, 미래를 위한 설정을 만들지 않는다. 두 번째 구현이 실제로 생길 때 추상화한다. 단, 공장의 외부 경계(§3 포트)는 예외다.
3. **명세에 없는 기능·API·테이블을 만들지 않는다.** 모든 코드는 이슈의 FR·US·API·ENT ID로 추적된다 (도메인정의서 BR-22).
4. **테스트가 먼저다.** 이슈마다 테스트 작성 → 구현 순서이고, 기존 테스트는 지우거나 약하게 바꾸지 않는다 (BR-21, AC-06.3).
5. **판정은 도구가 한다.** 에이전트의 "지켰다"는 보고는 증거가 아니다 (BR-11, AC-07.3).
6. **외부 연결 없음.** 생성 시스템은 127.0.0.1 밖으로 나가지 않고 CDN·원격 로그·업데이트 확인을 쓰지 않는다 (BR-24).

### 2.1 SOLID가 이 프로젝트에서 뜻하는 것

| 원칙 | 생성 시스템 | 공장 | 확인 방법 |
| --- | --- | --- | --- |
| 단일 책임 (S) | `views.py`·`api/`는 입력 검증·변환과 응답만, 업무 규칙(BR)은 `services.py`, 조회는 `selectors.py`, 저장과 불변 조건은 `models.py`·`domain.py`가 맡는다. 함수 하나는 한 가지 일만 한다 | 맥락마다 `services.py`(유스케이스), `domain.py`(규칙), `ports.py`(바깥 계약)를 나눈다 | Ruff C901(복잡도 10 이하), PLR0913(인자 5개 이하), PLR0915(문장 50개 이하) + 리뷰 모델 점검 |
| 개방·폐쇄 (O) | 새 업무 규칙은 서비스 함수를 더해 넣고 기존 뷰·API를 고치지 않는다. 엑셀 양식은 등록표에 항목을 더한다 | 새 검사·모델 서버·관문 도구는 기존 분기문을 고치지 않고 등록표에 항목을 더해 붙인다 | 리뷰 모델 점검 |
| 리스코프 치환 (L) | 상속은 Django·DRF 기본 클래스를 확장할 때만 쓰고, 하위 클래스는 상위 계약(입력·반환·예외)을 바꾸지 않는다 | 같은 포트의 어댑터(예: 모델 서버 llama.cpp·Ollama·MLX)는 같은 계약 테스트를 모두 통과한다 | 포트별 계약 테스트 (pytest) |
| 인터페이스 분리 (I) | serializer는 용도(목록·상세·입력)별로 나누고 쓰지 않는 필드를 받지 않는다 | 포트는 쓰는 쪽이 필요한 메서드만 갖는다. 예: GitHub 포트는 이슈·PR만, 저장소 포트는 커밋·브랜치만 | 리뷰 모델 점검 + mypy Protocol 검사 |
| 의존성 역전 (D) | 서비스는 파일·엑셀·시계·설정 같은 외부 요소를 인자나 생성자로 받는다. 조립은 뷰·launcher에서 한다 | 유스케이스는 구체 어댑터가 아니라 `ports.py`의 Protocol에 의존한다. 조립은 진입점(`sf/cli/`)에서만 한다 | import-linter 계약 (§3) |

"리뷰 모델 점검"은 생성 모델과 다른 계열의 모델(gpt-oss-20b)이 PR을 읽고 지적하는 것입니다. 이 결과는 판정에 넣지 않고 backend 수동 확인 목록의 항목이 됩니다(PRD AC-09.7). 관문 판정에 들어가는 것은 Ruff, mypy, import-linter, 계약 테스트입니다. 복잡도 상한의 예외는 승인 기록이 있어야 합니다(PRD §7.2).

## 3. 의존성·레이어 원칙

의존은 바깥에서 안쪽으로만 향합니다. 안쪽 레이어는 바깥 레이어의 이름을 모르고, 위반은 import-linter가 관문에서 실패로 처리합니다.

### 3.1 생성 시스템 (Django 앱 하나당)

| 레이어 (바깥 → 안쪽) | 모듈 | 하는 일 | import해도 되는 것 |
| --- | --- | --- | --- |
| 어댑터 | `views.py`, `api/`, `excel/`, `admin.py` | 화면(템플릿+htmx), DRF API, 엑셀 가져오기·내보내기 | services, selectors, domain |
| 유스케이스 | `services.py`(쓰기), `selectors.py`(읽기) | 업무 규칙(BR) 적용, 트랜잭션 경계 | domain, models |
| 도메인 규칙 | `domain.py` | 값 객체, 순수 규칙 함수, 도메인 예외 | models, 표준 라이브러리 |
| 도메인 저장 | `models.py` | 엔티티, 제약조건, 저장 | Django ORM, 표준 라이브러리 |

- 앱끼리는 상대 앱의 `services`·`selectors`만 부르고 `models`를 직접 고치지 않는다.
- 템플릿과 htmx 부분 화면은 views만 렌더링한다. 템플릿 안에 업무 규칙(if로 금액 계산 등)을 두지 않는다.
- 엑셀은 API와 같은 어댑터다. 가져오기는 services의 같은 쓰기 함수를 거쳐 화면 입력과 같은 BR 검사를 받는다 (PRD AC-16.2, 와이어프레임 WF-S02).

### 3.2 공장

공장의 다섯 맥락은 도메인정의서 §7.1의 경계 컨텍스트와 1:1입니다.

| 레이어 (바깥 → 안쪽) | 패키지 | 하는 일 |
| --- | --- | --- |
| 진입점 | `sf/cli/` | 명령 해석, 출력 형식(`[통과]`·`--json`), 종료 코드(PRD NFR-15), 조립 |
| 어댑터 | `sf/adapters/` (github, model_server, agent, tools, usb_kit, store) | 바깥 세계: gh CLI, 모델 서버, OpenCode, 관문 도구, 빌드 묶음, SQLite |
| 유스케이스 | `sf/<컨텍스트>/services.py` (spec, production, gate, approval, release) | 도메인정의서의 다섯 경계 컨텍스트: 명세, 생산, 검증, 승인, 릴리스 |
| 도메인 | `sf/<컨텍스트>/domain.py`, `sf/<컨텍스트>/ports.py` | 애그리게이트·상태 전이·업무 규칙, 바깥을 부르는 Protocol |

- 컨텍스트끼리는 서로의 `services` 공개 함수나 도메인 이벤트(도메인정의서 §6.2)로만 통신한다. 다른 컨텍스트의 `domain` 내부를 import하지 않는다.
- 어댑터는 `ports.py`의 Protocol을 구현한다. 유스케이스는 Protocol만 받는다(의존성 역전).
- 외부 경계 세 곳(GitHub, 모델 서버, USB)은 각각 어댑터 하나로만 다룬다 (도메인정의서 §7.1, PRD §9.3).

### 3.3 import-linter 계약

공장 (`pyproject.toml`):

```ini
[importlinter]
root_packages = sf

[importlinter:contract:factory-layers]
name = 공장 레이어
type = layers
layers =
    sf.cli
    sf.adapters
    sf.spec | sf.production | sf.gate | sf.approval | sf.release

[importlinter:contract:context-layers]
name = 컨텍스트 내부 레이어
type = layers
containers =
    sf.spec
    sf.production
    sf.gate
    sf.approval
    sf.release
layers =
    services
    (ports)
    domain
```

생성 시스템 (`backend/.importlinter`, 앱마다):

```ini
[importlinter:contract:<앱>-layers]
name = <앱> 레이어
type = layers
containers =
    apps.<앱>
layers =
    views | api | excel | admin
    services | selectors
    domain
    models
```

계약 파일은 공장이 프로젝트 템플릿과 함께 생성하고(PRD F-01), 에이전트는 고칠 수 없습니다. 테스트 보호와 같은 보호 대상입니다(PRD AC-07.2, BR-21).

## 4. 코드·명명 원칙

이름은 도메인정의서 §2 용어사전을 따르고, 형식은 Ruff가 정합니다. 사람이 고르는 규칙은 아래 표에 있는 것뿐입니다. 예시는 예시 프로젝트 교육 이수 관리(edu-record)입니다.

| 대상 | 규칙 | 예 |
| --- | --- | --- |
| 파이썬 코드 | Ruff format(줄 길이 100), 타입 힌트 필수, 공개 함수는 한 줄 docstring | `def approve_stage(stage: Stage, by: str) -> Approval:` |
| 도메인 용어 | 코드 이름은 용어사전의 영문 이름 그대로. 같은 개념에 다른 이름 금지 | SpecItem, TraceLink, GateResult, EvidencePack |
| Django 앱 | 업무 단위 복수형 영문 소문자 | `courses`, `records` |
| 모델 | 단수형 파스칼, PK는 UUID(BR-26), 공통 열 `created_at` `updated_at` `updated_source`(PRD AC-16.8) | `Record(id: UUID, …)` |
| URL | 화면 `/<앱>/<자원>/`, API `/api/v1/<자원>/`, 복수형 kebab-case | `/api/v1/records/` |
| 템플릿 | `<앱>/<화면>.html`, htmx 부분 화면은 `_` 접두어 | `records/_row.html` |
| 테스트 | `test_<대상>_<조건>_<기대>`, docstring에 관련 ID | `test_import_bad_row_rejected` (edu:FR-12, edu:BR-02) |
| 커밋·브랜치 | 브랜치 `feature-<이슈 번호>`, 커밋 첫 줄에 `#<이슈 번호>` | `#42 엑셀 오류 목록 내려받기` |
| 사용자 문구 | 한국어, 존댓말 한 가지로 통일, 문구는 템플릿·`messages.py`에만 | "저장했습니다." |

- 주석은 "왜"만 쓴다. 무엇을 하는지는 이름이 말한다.
- 매직 넘버 대신 이름 붙은 상수(`MAX_RETRY = 3`, `BACKUP_KEEP = 10`). 공장의 값은 설정(§6)에서 읽는다.
- 예외는 도메인 예외(`BusinessRuleViolation(br_id)`)로 올리고, 어댑터가 화면 문구·HTTP 상태로 바꾼다.

## 5. 테스트·품질 원칙

테스트는 백엔드 줄 커버리지 80% 이상이고, 관문 표(PRD §7.2)의 모든 항목이 통과해야 이슈가 끝납니다. 아래는 어떤 테스트를 어디에 두는지에 대한 규칙입니다. 위치는 생성 시스템 기준이며, 공장도 같은 구분을 `tests/` 아래에 씁니다.

| 종류 | 대상 | 위치 | 도구 |
| --- | --- | --- | --- |
| 단위 | domain, services의 업무 규칙(BR마다 최소 1개) | `apps/<앱>/tests/unit/` | pytest |
| API·통합 | DRF 엔드포인트, 스웨거와 같은 요청·응답 | `apps/<앱>/tests/api/` | pytest-django |
| 계약 | 같은 포트의 어댑터들(§2.1 L). 공장 전용 | `tests/contract/` | pytest |
| 아키텍처 | 레이어 계약과 복잡도 상한 (§3.3) | `backend/.importlinter`, Ruff 설정 | import-linter, Ruff |
| 엑셀 왕복 | 내보내기 → 가져오기 → 차이 0, 잘못된 행 거부 | `apps/<앱>/tests/excel/` | pytest + openpyxl |
| 회귀 | 고친 결함마다 재현 테스트 1개 | 해당 종류 폴더, 이름에 `_regression_<이슈>` | pytest |
| E2E | 사용자 시나리오 SC-xx (SC마다 `test_scNN*.py`), 네트워크 차단 실행 | `e2e/` | Playwright, `sf gate e2e` (PRD §7.2 검사 15 실행·16) |
| 패키지 | PyInstaller 결과물을 새 데이터 폴더·네트워크 차단 상태로 실행 (PRD §7.2 검사 17) | `e2e/`의 핵심 시나리오를 패키지 대상으로(`E2E_PACKAGE`) | build.ps1 + Playwright, launcher 네트워크 가드(§9.1) |

- 테스트 데이터는 지어낸 값만 쓴다. 실제 업무 데이터는 저장소에 들어가지 않는다 (PRD NFR-03).
- 시간·UUID·파일 경로는 고정값을 주입해 결과가 매번 같게 한다 (§2.1 D).
- 성능은 측정 기준이 NFR이나 명세에 있을 때만 테스트로 만든다(예: 화면 표시 10초 이내, PRD NFR-09). 쿼리 수는 `django_assert_max_num_queries`로 고정한다.
- 테스트 삭제·skip·단언 약화·커버리지 제외 설정 변경은 관문 실패다 (PRD AC-07.2, BR-21).

## 6. 설정·보안·운영 원칙

비밀값은 코드에 없고, 생성 시스템은 밖으로 나가는 연결이 없습니다. 두 가지가 이 절의 중심입니다.

| 주제 | 공장 | 생성 시스템 |
| --- | --- | --- |
| 설정 | `sf.toml` + 환경 변수(`SF_*`). 모델 서버 주소, 재시도 상한, 커버리지 기준. 프로젝트 `sf.toml`의 `[build] python`(정확한 x.y.z, 템플릿 기본 3.15 계열)이 빌드 묶음의 Windows wheel·Python 설치 파일 버전이고, `[project] version`이 릴리스 버전 기본값이다 | `settings/base.py`, `settings/dev.py`, `settings/packaged.py`(배포용). 환경 변수 없이도 동작 |
| 비밀값 | GitHub 토큰은 gh CLI의 키체인 저장을 쓴다. 저장소·로그에 토큰 없음 | `SECRET_KEY`는 첫 실행 때 PC마다 만들어 사용자 데이터 폴더에 둔다 |
| 네트워크 | GitHub·모델 내려받기와 빌드 묶음용 내려받기(PyPI의 Windows wheel, python.org의 Python 설치 파일)만 외부 연결. 내려받은 것은 공장 캐시(기본 `~/.cache/specfactory/`, `SF_CACHE_DIR`로 바꿈. `pip/`, `python/`)에 두고 다시 쓴다. 모델 서버는 localhost | waitress는 127.0.0.1에만 열린다. `ALLOWED_HOSTS`는 localhost·127.0.0.1만. 정적 파일은 패키지 안에 |
| 입력 처리 | 명세 문서는 데이터로만 읽는다. 문서 안 지시문을 에이전트 명령으로 옮기지 않는다 | Django 폼·시리얼라이저 검증, CSRF 켜짐, ORM만 사용(원시 SQL 금지). 엑셀은 값만 읽고 수식을 실행하지 않는다 (NFR-07) |
| 로그 | 시도별 프롬프트·응답·관문 출력을 `.sf/runs/<RUN-ID>/<이슈>/attempt-<n>/`에 (와이어프레임 WF-F06) | 개발 중에만 DEBUG 로그. 배포 패키지는 사용자 데이터 폴더에 오류 로그만, 개인정보·비밀값 없음 |
| 백업 | 공장 SQLite는 명령마다 트랜잭션, GitHub가 이슈·코드의 사본 | 마이그레이션·엑셀 반영 전 자동 백업, 최근 10개 보관 (BR-25, AC-15.7) |
| 업그레이드 | - | 새 버전 폴더를 나란히 두고 실행. 사용자 데이터 폴더는 그대로 쓴다 (AC-15.4) |
| 라이선스 | 새 의존성은 requirements 변경 요청과 사람 승인으로만 (BR-13), 허용 목록 안에서만 (BR-28). 허용 목록은 프로젝트의 `license-allowlist.toml`이고, 예외는 `[[exception]]` 항목(`name`, `license`(사람이 확인한 라이선스), `reason`, `package`(pip 이름, 선택), `approved_by`, `approved_on`)이다. 두 승인 칸이 비면 승인 전이다. `sf build-kit`은 `package`가 같은 wheel을 예외의 `license`로 다시 판정하고, 조건부는 승인이 있어야 통과시킨다. 납품물에 들어가지 않는 빌드·관문 도구의 GPL도 조건부다(PRD NFR-08, `7-cli-spec.md` §5) | 화면 자원(htmx, 글꼴, 아이콘)도 허용 목록 안에서만. 고지 파일은 빌드가 자동 생성 (F-17) |

보안 검토는 교안 06의 방식대로 두 단계입니다. 정적 도구(Bandit, Opengrep 자체 규칙, pip-audit)가 먼저 판정하고, 구현에 쓰지 않은 다른 모델이 OWASP Top 10 기준으로 PR을 읽고 지적을 남깁니다. 지적은 판정이 아니라 수동 확인 항목입니다(PRD AC-09.7).

## 7. 디렉터리 구조

두 저장소 모두 레이어가 폴더 이름에 드러나게 둡니다. 폴더를 보면 import 방향이 보여야 합니다. 생성 시스템 구조는 PRD §7.1과 같으며, 다르면 이 절이 기준입니다(PRD NFR-16).

### 7.1 공장 저장소 (SpecFactory 자체)

```text
specfactory/
├── AGENTS.md               # 짧은 지시 (PRD §7.3)
├── pyproject.toml          # 의존성, Ruff·mypy·import-linter 설정
├── sf/
│   ├── cli/                # 진입점: sf 명령, 출력 형식, 종료 코드, 조립
│   ├── spec/               # 명세: SpecPackage, SpecDocument, SpecItem, TraceLink, Review
│   │   ├── domain.py
│   │   ├── ports.py
│   │   └── services.py
│   ├── production/         # 생산: Issue, Attempt, ModelProfile
│   ├── gate/               # 검증: Run, GateResult, CheckResult
│   ├── approval/           # 승인: Approval
│   ├── release/            # 릴리스: Release, BuildKit, BuildResult, ReleaseBundle, EvidencePack
│   └── adapters/
│       ├── github.py       # gh CLI
│       ├── model_server.py # llama.cpp · Ollama · MLX
│       ├── agent.py        # OpenCode
│       ├── tools.py        # 관문 도구 실행·결과 해석
│       ├── usb_kit.py      # 빌드 묶음 만들기, 빌드 결과 읽기
│       └── store.py        # 공장 SQLite
├── templates/project/      # 생성 시스템 뼈대 (아래 구조의 원본)
├── prompts/                # 8칸 프롬프트 템플릿
├── bench/                  # 기준 명세 3종 + 정답 테스트 (에이전트 접근 금지, AC-12.2)
└── tests/
```

### 7.2 생성 시스템 저장소 (공장이 만드는 것)

```text
<project>/
├── AGENTS.md               # 루트 지시
├── docs/                   # 1-domain-definition.md … 6-erd.md, 7-swagger.json, 8-plan.md, reviews/, frontend-integration.md
├── backend/
│   ├── AGENTS.md           # 백엔드 지시 (레이어, 테스트 우선)
│   ├── .importlinter       # 공장이 만든 계약, 에이전트 수정 금지
│   ├── manage.py
│   ├── config/             # settings/base.py, dev.py, packaged.py, urls.py
│   ├── apps/<업무>/
│   │   ├── models.py  domain.py  services.py  selectors.py
│   │   ├── api/            # DRF 시리얼라이저·뷰
│   │   ├── excel/          # 양식 정의, 가져오기·내보내기
│   │   ├── views.py        # 화면
│   │   └── tests/          # unit/, api/, excel/
│   └── requirements/       # base.txt(실행), dev.txt(관문 도구). 모두 `==` 버전 고정
├── frontend/
│   ├── AGENTS.md           # 화면 지시 (템플릿+htmx, 외부 주소 금지)
│   ├── templates/
│   └── static/             # htmx·CSS·글꼴은 파일로 포함
├── e2e/                    # Playwright. `sf gate e2e`가 돌린다
│   ├── conftest.py         # 템플릿: 시나리오마다 새 데이터 폴더로 서버 기동, 127.0.0.1 밖 요청 차단
│   ├── e2e_settings.py     # 템플릿: E2E용 Django 설정
│   ├── requirements.txt    # playwright, pytest (E2E 파이썬 `e2e/.venv`)
│   ├── test_scNN_*.py      # 시나리오 SC-NN마다 하나 (에이전트 작성)
│   └── screenshots/        # 실행마다 새로 남김. 공장이 `.sf/runs/<RUN-ID>/e2e/`로 복사
├── packaging/
│   ├── launcher.py         # 잠금 → 백업 → 마이그레이션 → waitress → 브라우저 열기 (§9.1)
│   ├── app.spec            # PyInstaller one-folder
│   ├── build.ps1           # Windows 빌드 PC용 (`7-cli-spec.md` §5)
│   ├── requirements-build.txt  # 빌드 도구(PyInstaller 등), `-r ../backend/requirements/base.txt`
│   ├── notices.json        # 고지 목록(전문 포함). 고지 파일·정보 화면의 원본. build-kit이 runtime wheel이 모두 있는지 검사하고 화면 자원·글꼴의 라이선스를 판정
│   ├── docs/README.txt     # 설치·사용 설명서 원본 (내부망용). build-kit이 자리표시자를 채워 반입 묶음에 넣는다 (7-cli-spec §5)
│   └── smoke/
├── evidence/<RUN-ID>/      # 증거 묶음
├── sf.toml                 # 프로젝트 설정 ([project] version, [build] python, [e2e] python …)
├── license-allowlist.toml  # 라이선스 허용 목록과 [[exception]] 예외
└── build-kit/<RUN-ID>/     # sf build-kit 결과. git으로 추적하지 않음 (7-cli-spec §5 배치)
```

화면은 Django 템플릿이므로 실제 코드는 `backend/` 한 Django 프로젝트 안에서 돕니다. `frontend/`는 교안의 "백엔드 먼저, 화면 나중" 순서와 하위 AGENTS.md를 지키려고 나눈 폴더이고, `TEMPLATES`·`STATICFILES_DIRS` 설정으로 연결합니다.

`e2e/`의 업무와 무관한 틀(`conftest.py`, `e2e_settings.py`, `requirements.txt`)은 공장 템플릿이 만듭니다. `conftest.py`는 시스템 Chrome을 쓰고, 서버 프로세스에 `os.environ`을 그대로 물려줘 공장의 소켓 가드가 따라가게 하며, `SF_NET_LOG`가 있으면 막은 브라우저 요청을 적습니다(`7-cli-spec.md` §4 환경 변수 계약). E2E 파이썬은 `sf.toml`의 `[e2e] python`(기본 `e2e/.venv/bin/python`)입니다.

## 8. 공장 구성도

공장은 세 층입니다. `sf` 명령이 컨텍스트의 유스케이스를 부르고, 어댑터가 컨텍스트의 포트를 구현해 바깥 세계와 연결합니다. 다섯 컨텍스트는 바깥을 모릅니다.

```mermaid
flowchart TB
  CLI["sf/cli<br/>진입점·조립"]
  subgraph CTX[컨텍스트 - 유스케이스·도메인·포트]
    SPEC[spec 명세]
    PROD[production 생산]
    GATE[gate 검증]
    APPR[approval 승인]
    REL[release 릴리스]
  end
  subgraph ADP[어댑터 - 포트 구현]
    GH[github]
    MS[model_server]
    AG[agent]
    TL[tools]
    USB[usb_kit]
    ST[store]
  end
  CLI --> CTX
  CLI --> ADP
  ADP -. 포트 구현 .-> CTX
  GH --> X1[(GitHub)]
  MS --> X2[(로컬 모델 서버)]
  AG --> X3[(OpenCode)]
  TL --> X4[(관문 도구)]
  USB --> X5[(USB · Windows 빌드 PC)]
  ST --> X6[(공장 SQLite)]
```

컨텍스트는 어댑터를 import하지 않습니다. 어떤 어댑터를 끼울지는 `sf/cli/`가 실행 때 조립하므로, 모델 서버를 llama.cpp에서 MLX로 바꿔도 컨텍스트 코드는 그대로입니다. GitHub를 로컬 git만으로 바꾸는 일(기획서 D-08)도 어댑터 교체로 끝납니다.

## 9. 생성 시스템 구성도

생성 시스템은 사용자 PC 한 대 안에서 돕니다. 프로그램과 데이터는 따로 놓입니다. 앱 패키지는 버전마다 새 폴더로 바뀌고, 데이터는 사용자 데이터 폴더에 남습니다.

```mermaid
flowchart LR
  U[사용자 브라우저] -->|127.0.0.1| W
  subgraph PKG[앱 패키지 폴더 - 버전마다 교체]
    EXE[실행 파일<br/>launcher] --> W[waitress]
    W --> A[어댑터<br/>views · api · excel]
    A --> S[유스케이스<br/>services · selectors]
    S --> D[도메인 규칙<br/>domain]
    D --> M[도메인 저장<br/>models]
  end
  subgraph DATA[사용자 데이터 폴더 - 유지]
    DB[(data.sqlite3)]
    BK[(백업 10개)]
    LOG[(오류 로그)]
  end
  M --> DB
  EXE -->|백업 후 마이그레이션| BK
  X[엑셀 파일<br/>다른 PC와 교환] <-->|가져오기·내보내기| A
```

엑셀은 화면·API와 같은 어댑터 층에서 들어오므로, 가져온 행도 유스케이스의 같은 업무 규칙 검사를 받습니다. 새 버전 폴더를 처음 실행하면 launcher가 백업 후 마이그레이션을 적용합니다. 그래서 이전 버전의 데이터를 그대로 이어 씁니다.

### 9.1 launcher (패키지 시작점)

실행 파일을 누르면 `packaging/launcher.py`가 돕니다. 원본은 공장 템플릿 `templates/project/packaging/launcher.py`이고, 업무 문구(앱 이름)는 설정 `APP_NAME`에서 읽습니다. launcher는 조립만 하고 업무 규칙은 없습니다(§2.1 D). 근거: PRD F-15·AC-15.3~15.4, BR-24·BR-25, API-C01·API-C03.

| 항목 | 결정 |
| --- | --- |
| 시작 순서 | 데이터 폴더 확인 → 데이터 폴더 잠금(`app.lock`) → (못 잡으면 아래 "이미 실행 중") → 더 새 버전이 만든 데이터면 시작 거부 → 적용할 마이그레이션이 있으면 백업 → 마이그레이션(실패하면 백업으로 되돌림) → 앱 정보 기록 → waitress(127.0.0.1, 기본 포트가 쓰이면 빈 포트) → 주소를 `app.url`에 기록 → 기본 브라우저 열기 |
| 이미 실행 중 (A10-04) | 같은 데이터 폴더로 이미 실행 중이면 새로 띄우지 않고 기존 창의 주소를 연다. 판단은 `app.lock` 파일 잠금(OS 잠금, 프로세스가 끝나거나 죽으면 풀림)이 하고, `app.url`은 주소를 건네기만 한다. 두 번째 실행은 서버·백업·마이그레이션을 하지 않고 `app.url`을 최대 10초 기다려 그 주소를 브라우저로 연 뒤 끝난다. 주소가 끝내 없으면 "이미 시작하는 중"이라고 보이고 끝난다. 잠금을 잡은 실행은 시작할 때 남아 있던 `app.url`을 지우고 끝날 때도 지운다 |
| 시작 거부 | 앱을 열지 않고 실행 창에 까닭을 보인 뒤 Enter를 기다린다: 더 새 버전이 만든 데이터, 마이그레이션 전 백업 실패, 마이그레이션 실패(백업으로 되돌린 결과를 함께 보임) |
| 네트워크 가드 | 환경 변수 `APP_NET_GUARD=1`일 때만, Django를 읽기 전에 프로세스 안에서 `socket`의 `connect`·`connect_ex`·`create_connection`·`getaddrinfo`를 감싸 127.0.0.1·::1·localhost 밖 연결과 외부 이름 조회를 `OSError`로 막는다. `SF_NET_LOG`가 있으면 막은 시도마다 `server <대상>`을 한 줄 적는다. `sf gate e2e`의 가드(`sitecustomize.py`)와 같은 동작이고 표준 라이브러리만 쓴다. 묶인 실행 파일에는 그 가드가 따라가지 않으므로 launcher가 직접 둔다. `build.ps1`의 패키지 실행 시험(PRD §7.2 검사 17)이 켜고, 평소 실행에는 영향이 없다(`7-cli-spec.md` §5) |
| 릴리스 정보 | 묶인 앱에서는 `build.ps1` 8단계가 쓴 `_internal/packaging/release.json`(`sf.release-info.v1`)이 정보 화면(WF-S06, API-C01)의 버전·커밋·반입 묶음 해시의 출처다. `config/settings/base.py`의 `release_info()`가 `REPO_DIR / "packaging" / "release.json"`(묶인 앱에서 `REPO_DIR`은 `_MEIPASS` = `_internal`)을 읽고, `packaged` 설정에서만 `APP_VERSION`·`COMMIT_SHA`·`BUNDLE_SHA256`을 덮는다. 시작 순서의 앱 정보 기록이 이 값을 `core_app_info`에 넣는다. 파일이 없거나 깨졌거나 schema가 다르면 빈 값으로 보고(조용히 실패) 앱은 그대로 뜨며 정보 화면은 "없음"을 보인다(`7-cli-spec.md` §5, F-17, AC-17.4) |
| 데이터 폴더 | Windows `%LOCALAPPDATA%\<프로젝트>\`. `data.sqlite3`, `backups/`(최근 10개), `logs/`, `secret_key`, `app.lock`, `app.url`(실행 중에만). 패키지 폴더 안에는 쓰지 않는다 |
| 시험 | launcher 테스트는 가드 켜짐·꺼짐과 마이그레이션 실패 시 되돌림을 확인한다 |

## 10. 기술 스택 재검토 (R-09)

기획서·PRD·도메인정의서·시나리오·와이어프레임에 적힌 스택은 서로 일치합니다. 이번 단계에서 새로 들어간 것은 import-linter 하나이고(PRD v0.4에 반영), 버전을 다시 확인할 항목은 두 개입니다.

| 영역 | 선택 | 근거·제약 | 라이선스 | 판정 |
| --- | --- | --- | --- | --- |
| 언어 | Python 3.15 (공장·생성 시스템 공통) | 기획서 D-06 "최신 안정 버전" | PSF | 유지 |
| 웹 프레임워크 | Django 6.1 + DRF + drf-spectacular | 6.1은 LTS가 아니므로 6.2 LTS로 옮기는 시점을 실행계획에 둔다 (PRD A-08) | BSD-3-Clause | 유지 |
| 화면 | Django 템플릿 + htmx (정적 파일 포함) | 빌드 도구 없음, CDN 없음 (D-04) | htmx 0BSD, 글꼴 Pretendard OFL-1.1 | 유지 |
| DB | SQLite (공장, 생성 시스템 각각) | 단일 사용자 로컬, 협업은 엑셀 | 퍼블릭 도메인 | 유지 |
| 엑셀 | openpyxl | 값만 읽기, 수식 실행 없음 | MIT | 유지 |
| 로컬 서버 | waitress, 127.0.0.1 | Windows에서 순수 파이썬으로 동작 | ZPL-2.1 | 유지 |
| 패키징 | PyInstaller one-folder, Windows PC에서 빌드 | Python 3.15 지원 버전을 빌드 묶음 만들 때 고정 (D-07) | GPL 2.0 + 부트로더 예외 | 확인 필요 |
| 품질 관문 | pytest-django, coverage, Ruff, mypy, Bandit, Opengrep + 자체 규칙, pip-audit | PRD §7.2. Opengrep은 D-09 권장안 | MIT·BSD·Apache·LGPL(Opengrep) | 유지 |
| 아키텍처 관문 | import-linter (layers 계약) | 레이어 방향을 도구로 판정 (§3, PRD §7.2 검사 5) | BSD-2-Clause | 추가 (PRD v0.4 반영) |
| 라이선스·SBOM | pip-licenses, ScanCode, Syft | 빌드 묶음 단계에서 자동 판정 | MIT·Apache | 유지 |
| E2E·목 서버 | Playwright, Prism | 브라우저·목 서버 모두 오프라인 | Apache | 유지 |
| 에이전트·모델 | OpenCode + llama.cpp/Ollama/MLX, Qwen3.5-9B (주), Devstral Small 2, gpt-oss-20b (리뷰) | M2 24GB에서 주 모델 5.7GB 양자화본(Q4_K_M), 문맥 128K (기획서 §6) | 모델별 라이선스는 기획서 §6.2 | 확인 필요 |
| 저장소 | GitHub (gh CLI, 비공개, Actions 미사용) | 빌드는 USB + Windows PC (D-08) | - | 유지 |

"확인 필요" 두 줄은 실행계획 첫 작업으로 둡니다. PyInstaller는 빌드 묶음을 만드는 날 Python 3.15 지원 버전을 확인해 해시와 함께 고정합니다. 모델은 `sf bench`(PRD F-12)로 주 모델과 대안을 다시 비교하고, Qwen4-35B-A3B는 32GB 이상 장비에서 같은 세트로 잽니다.

## 참고 자료

- [import-linter](https://github.com/seddonym/import-linter): layers 계약, containers 옵션
- [Ruff 규칙](https://docs.astral.sh/ruff/rules/): C901, PLR0913, PLR0915
- Vibe Coding 강의 교안 05(프로젝트 기획 및 설계), 06(백엔드 개발), 07(프론트엔드 개발)

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-17 | 최초 초안 |
| v0.2 | 2026-12-17 | 정합성 수정: 문서 머리 표 통일, 기준 문서 버전 갱신. 파일을 `5-architecture.md` 하나로 하고 다음 문서 순서를 ERD → 스웨거·명령 인터페이스 → 실행계획으로(기획서 D-11). PRD NFR-14·NFR-16의 상세 기준임을 명시. 공장 패키지를 도메인정의서 경계 컨텍스트와 1:1로 맞춤(planning·run → production·gate), "집합체·맥락" → "애그리게이트·컨텍스트". SOLID 표를 생성 시스템·공장으로 나누고 PRD의 복잡도 상한(PLR0913·PLR0915)과 serializer 분리·외부 요소 주입을 합침. 원칙 3의 근거를 BR-05 → BR-22로 정정. 생성 시스템 import-linter 계약 예시 추가. 설정 파일명을 PRD와 같게(`packaged.py`), 로그 경로를 와이어프레임과 같게, 생성 시스템 구조에 requirements·build.ps1·evidence 추가, 테스트 위치 정리. 명명 예시를 edu-record로. 구성도 2개를 mermaid로. 본문 문체 통일, 오탈자(바뀜고) 수정 |
| v0.2 (보완) | 2026-12-20 | 주 모델 교체 반영(T-21): §10 에이전트·모델 줄을 Qwen3.5-9B(Q4_K_M 5.7GB, 문맥 128K)로 |
| v0.2 (보완 2) | 2026-12-22 | `sf gate e2e` 반영(T-23): §5 테스트 표 E2E 행에 명령과 검사 번호, §7.2 `e2e/` 구성(템플릿 파일, 시나리오 테스트, 스크린샷)과 E2E 파이썬·환경 변수 안내 |
| v0.2 (보완 3) | 2026-12-22 | `sf build-kit` 반영(T-26, 사람 결정): §6 설정에 프로젝트 `sf.toml [build] python`·`[project] version`, 네트워크에 빌드 묶음 내려받기와 공장 캐시(`~/.cache/specfactory/`, `SF_CACHE_DIR`), 라이선스에 허용 목록 예외 형식(`package`, `approved_by`·`approved_on`). §7.2에 `packaging/requirements-build.txt`·`notices.json`·`sf.toml`·`license-allowlist.toml`을 넣고 `backend/requirements/build.txt`를 뺌, `build-kit/`을 프로젝트 안(git 추적 밖)으로 |
| v0.2 (보완 4) | 2026-12-22 | Windows 빌드·launcher 반영(T-27): §9.1 launcher 신설(시작 순서, 이미 실행 중이면 기존 주소를 여는 결정 A10-04를 시범 launcher에서 옮김, 시작 거부, `APP_NET_GUARD=1`일 때만 켜는 네트워크 가드와 `SF_NET_LOG`, 데이터 폴더). §5 패키지 시험 행을 `e2e/` 핵심 시나리오의 패키지 대상 실행(검사 17)으로, §7.2 `launcher.py`·`build.ps1` 설명 |
| v0.2 (보완 5) | 2026-12-22 | 반입 묶음·정보 화면 반영(T-28, F-17): §7.2 `packaging/docs/README.txt`(설명서 원본)와 `notices.json`(고지 파일·정보 화면의 원본, build-kit의 runtime wheel 검사). §9.1에 릴리스 정보 행(묶인 앱의 `_internal/packaging/release.json`을 `packaged` 설정이 읽어 정보 화면의 버전·커밋·반입 묶음 해시를 채움, 없으면 "없음") |
| v0.2 (보완 6) | 2026-12-23 | §6 라이선스(T-30, 사람 결정): 납품물에 들어가지 않는 빌드·관문 도구의 GPL은 조건부(BR-28) |
