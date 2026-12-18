# 사내 비품 대여 관리 아키텍처 설계서

| 항목 | 내용 |
| --- | --- |
| 문서 ID | EL-05 · 체인 5단계 `5-architecture.md` |
| 버전·상태 | v0.1 · 초안 (2026-12-18) |
| 작성·승인 | 에이전트 초안 (T-06 보조, 사람 검토 전) · 미승인 |
| 기준 문서 | PRD v0.1, 와이어프레임 v0.1 |
| 다음 문서 | ERD·스키마 v0.1 |

이 시스템은 공장 프로젝트 템플릿의 구조를 그대로 씁니다. 이 문서는 템플릿 위에 얹는 업무 앱 하나(`loans`)의 배치와 규칙만 정합니다.

## 1. 프로젝트 구조 원칙

### 공통 원칙

- 오버엔지니어링 금지. 이슈와 지침에 있는 기능만 정확하게 구현한다. 구현이 하나뿐인 인터페이스는 만들지 않는다.
- 명세에 없는 기능·API·테이블을 만들지 않는다. 모든 코드는 FR·US·API·ENT ID로 추적된다.
- 업무 규칙(BR-01~BR-09)은 `domain.py`·`services.py`에만 둔다. 화면·API·엑셀은 같은 서비스 함수를 부른다.
- 외부 연결 없음. 서버는 127.0.0.1에만 열고 CDN·원격 로그·업데이트 확인을 쓰지 않는다.

### 레이어·의존성 (import-linter 계약으로 옮길 수 있는 형태로)

| 레이어 (바깥 → 안쪽) | 모듈 (`apps/loans/`) | 하는 일 | import해도 되는 것 |
| --- | --- | --- | --- |
| 어댑터 | `views.py`, `api/`, `excel/`, `admin.py` | WF-01~WF-04 화면(템플릿+htmx), API-01~API-12(DRF), 엑셀 양식 4종 | services, selectors, domain |
| 유스케이스 | `services.py`(쓰기), `selectors.py`(읽기) | BR 적용, 트랜잭션 경계, 대여 현황·연체 조회 | domain, models |
| 도메인 규칙 | `domain.py` | 대여 기간 값 객체, `is_overdue(loan, today)`, 관리번호·사번 형식, 도메인 예외(`BusinessRuleViolation(br_id)`) | models, 표준 라이브러리 |
| 도메인 저장 | `models.py` | ENT-01~ENT-04, 제약조건 | Django ORM, 표준 라이브러리 |

- 공통 앱 `apps/core`(백업·가져오기 기록·정보, API-C01~API-C09)는 공장 템플릿이 만들고 이 프로젝트에서 고치지 않는다. `loans`는 `core`의 `services`와 `BaseRecord`만 쓴다.
- 오늘 날짜와 설정값(`LOAN_MAX_DAYS`, `LOAN_MAX_OPEN_PER_EMPLOYEE`, `LOAN_DEFAULT_DAYS`)은 서비스 함수의 인자로 받는다. 조립은 views·api에서 한다.
- 계약 (`backend/.importlinter`, 공장이 생성, 에이전트 수정 금지):

```ini
[importlinter:contract:loans-layers]
name = loans 레이어
type = layers
containers =
    apps.loans
layers =
    views | api | excel | admin
    services | selectors
    domain
    models
```

### 명명

| 대상 | 규칙 | 예 |
| --- | --- | --- |
| 앱 | 업무 이름 복수형 영문 소문자 | `loans` |
| 모델 | 단수 영문 PascalCase, docstring 첫 줄에 ENT ID와 관련 FR·BR | `Equipment` — "ENT-02 비품. 관련: FR-02, BR-01, BR-03" |
| 테이블 | Django 기본 `<앱>_<모델 소문자>` | `loans_equipment` |
| 서비스 함수 | 동사로 시작, 한 가지 일 | `create_loan`, `return_loan`, `update_equipment` |
| 제약조건 이름 | `<모델>_<규칙 요약>` | `loan_due_after_loan` |
| 테스트 | `test_<BR 또는 FR>_<상황>` | `test_br05_due_date_over_limit_rejected` |

### 테스트·품질

- 테스트가 먼저다. 이슈마다 테스트 작성 → 구현 순서이고, 기존 테스트를 지우거나 약하게 바꾸지 않는다.
- `tests/unit/`(domain·services, BR마다 경계값), `tests/api/`(API-01~API-12 상태 코드·오류 형식), `tests/excel/`(양식별 왕복·거부 행), `e2e/`(SC-01~SC-03).
- 판정은 도구가 한다: pytest-django, coverage 80% 이상, Ruff(C901 복잡도 10, PLR0913 인자 5개, PLR0915 문장 50개), mypy + django-stubs, import-linter, drf-spectacular 스키마와 `7-swagger.json` 차이 0, `schema.sql` 차이 0.

### 설정·보안·운영

- 설정은 `config/settings/base.py`·`dev.py`·`packaged.py`. 바뀔 수 있는 값은 설정 파일·환경변수로 분리한다.
- 비밀키는 처음 실행할 때 PC마다 생성해 사용자 데이터 폴더에 둔다. 코드·로그에 비밀값을 두지 않는다.
- 상태를 바꾸는 요청은 CSRF 토큰이 필요하다. 인증은 없다(PC 한 대 한 사람).
- 업로드는 .xlsx만, 20MB 상한. 값만 읽고 수식은 실행하지 않는다. `=`로 시작하는 값을 내보낼 때는 앞에 `'`를 붙인다.
- 로그는 개발 설정에서만 자세히, 패키지 설정에서는 사용자 데이터 폴더에 최소한으로 남긴다.

### 디렉터리 구조

```text
equipment-loan/
├── AGENTS.md
├── docs/                   # 1-domain-definition.md … 6-erd.md, schema.sql, 7-swagger.json, 8-plan.md
├── backend/
│   ├── AGENTS.md
│   ├── .importlinter       # 공장 생성, 수정 금지
│   ├── manage.py
│   ├── config/             # settings/base.py, dev.py, packaged.py, urls.py
│   ├── apps/core/          # 공장 템플릿 (백업·가져오기 기록·정보), 수정 금지
│   ├── apps/loans/
│   │   ├── models.py  domain.py  services.py  selectors.py
│   │   ├── api/            # serializers.py(목록·상세·입력 분리), views.py, urls.py
│   │   ├── excel/          # forms.py(양식 4종 등록표), 가져오기·내보내기
│   │   ├── views.py        # WF-01~WF-04
│   │   └── tests/          # unit/, api/, excel/
│   └── requirements/       # base.txt, dev.txt, build.txt (버전·해시 고정)
├── frontend/
│   ├── AGENTS.md
│   ├── templates/loans/    # equipment_list.html, equipment_form.html, loans.html, master.html, 부분 화면
│   └── static/             # htmx·CSS·글꼴 파일
├── e2e/                    # sc01_first_loan, sc02_return_overdue, sc03_excel_exchange
├── packaging/              # launcher.py, app.spec, build.ps1, docs/, smoke/
└── evidence/<RUN-ID>/
```

## 2. SOLID 적용 규칙

| 원칙 | 이 프로젝트에서의 뜻 | 확인 방법 |
| --- | --- | --- |
| 단일 책임 (S) | `views.py`·`api/`는 입력 검증·변환과 응답만, BR은 `services.py`, 조회(대여 현황·연체)는 `selectors.py`, 저장과 불변 조건은 `models.py`·`domain.py`가 맡는다. 함수 하나는 한 가지 일만 한다 | Ruff C901·PLR0913·PLR0915 + 리뷰 모델 점검 |
| 개방·폐쇄 (O) | 새 업무 규칙은 서비스 함수를 더해 넣고 기존 뷰·API를 고치지 않는다. 엑셀 양식은 `excel/forms.py` 등록표에 항목을 더한다 | 리뷰 모델 점검 |
| 리스코프 치환 (L) | 상속은 Django·DRF 기본 클래스와 `BaseRecord`를 확장할 때만 쓰고, 하위 클래스는 상위 계약(입력·반환·예외)을 바꾸지 않는다 | 리뷰 모델 점검 + 테스트 |
| 인터페이스 분리 (I) | serializer는 용도(목록·상세·입력)별로 나누고 쓰지 않는 필드를 받지 않는다. 예: 대여 입력은 비품·직원·날짜·메모만, 반납 입력은 반납일·반납 뒤 상태만 받는다 | 리뷰 모델 점검 + API 테스트 |
| 의존성 역전 (D) | 서비스는 오늘 날짜·설정값·엑셀 파일을 인자로 받는다. 조립은 뷰·launcher에서 한다 | import-linter 계약 + 단위 테스트(고정 날짜 주입) |

## 3. 구성도

```mermaid
flowchart LR
  U[담당자 브라우저] -->|127.0.0.1| W[waitress]
  subgraph PKG[앱 패키지 폴더]
    W --> A[어댑터<br/>views · api · excel]
    A --> S[유스케이스<br/>services · selectors]
    S --> D[도메인 규칙<br/>domain]
    D --> M[도메인 저장<br/>models ENT-01~ENT-04]
    A --> C[apps/core<br/>백업 · 가져오기 기록 · 정보]
  end
  M --> DB[(data.sqlite3)]
  C --> DB
  C --> BK[(백업 10개)]
  X[엑셀 파일<br/>다른 담당자 PC] <-->|가져오기·내보내기| A
```

### 기술 스택 (PRD §4와 같은 표기, R-09)

| 영역 | 표기 |
| --- | --- |
| 언어 | Python 3.15 |
| 웹 프레임워크 | Django 6.1 + DRF + drf-spectacular |
| 화면 | Django 템플릿 + htmx (정적 파일 포함, CDN 없음) |
| DB | SQLite, 기본키 UUID |
| 엑셀 | openpyxl (값만 읽기, 수식 실행 없음) |
| 로컬 서버 | waitress, 127.0.0.1 |
| 패키징 | PyInstaller one-folder, Windows PC에서 빌드 |

## 4. 패키지 실행 구조 (런처·데이터 폴더)

| 항목 | 내용 |
| --- | --- |
| 실행 파일 | `equipment-loan.exe` (PyInstaller one-folder). 앱 패키지 폴더는 버전마다 새 폴더로 바꾼다 |
| 런처 순서 | 데이터 폴더 확인 → 적용할 마이그레이션이 있으면 백업 → 마이그레이션 → waitress(127.0.0.1, 기본 포트 8765, 사용 중이면 빈 포트) → 기본 브라우저 열기 |
| 데이터 폴더 | Windows `%LOCALAPPDATA%\equipment-loan\`, macOS `~/Library/Application Support/equipment-loan/`. `data.sqlite3`, `backups/`(최근 10개), `logs/`, 비밀키 파일 |
| 경로 | pathlib로 다루고, 패키지 폴더 안에는 쓰지 않는다 |
| 업그레이드 | 새 버전 폴더를 처음 실행하면 백업 후 마이그레이션. 더 낮은 버전으로는 같은 데이터 폴더를 열지 않는다 |
| 실행 창 | "사내 비품 대여 관리가 실행 중입니다. 이 창을 닫으면 종료됩니다." 한 줄만 보인다 |

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-18 | 최초 초안 (T-06 에이전트 보조, 사람 검토 전) |
