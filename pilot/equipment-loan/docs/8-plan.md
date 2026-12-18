# 사내 비품 대여 관리 실행계획

| 항목 | 내용 |
| --- | --- |
| 문서 ID | EL-08 · 체인 8단계 `8-plan.md` |
| 버전·상태 | v0.1 · 초안 (2026-12-18) |
| 작성·승인 | 에이전트 초안 (T-06 보조, 사람 검토 전) · 미승인 |
| 기준 문서 | 아키텍처 설계서 v0.1, ERD·스키마 v0.1, 스웨거 v0.1 |
| 다음 문서 | 없음 |

## 1. 작업 목록 T-xx

### 읽는 법

- 작업마다 `관련 · 의존 · 영역 · 복잡도` 한 줄, `작업:` 한 줄(수행 작업), 들여쓴 완료 조건 체크박스를 둡니다.
- 영역은 `db`·`be`·`fe`·`pkg`·`qa`입니다. 화면(`fe`) 작업은 모두 백엔드 마감 확인(T-08) 뒤에 옵니다.
- 복잡도는 하·중·상입니다. 완료 조건은 도구(pytest, Playwright, Ruff, mypy, import-linter, 스키마 비교)로 확인할 수 있는 문장으로 씁니다.
- 기술 스택 (PRD §4·아키텍처 §3과 같은 표기, R-09): Python 3.15, Django 6.1 + DRF + drf-spectacular, Django 템플릿 + htmx, SQLite(기본키 UUID), openpyxl, waitress, PyInstaller one-folder.

```mermaid
flowchart LR
  T01[T-01 db] --> T02[T-02 be] & T03[T-03 be]
  T02 --> T04[T-04 be]
  T03 --> T04
  T04 --> T05[T-05 be]
  T02 & T03 & T04 --> T06[T-06 be]
  T01 --> T07[T-07 be]
  T05 & T06 & T07 --> T08[T-08 qa]
  T08 --> T09[T-09 fe] & T10[T-10 fe] & T11[T-11 fe] & T12[T-12 fe]
  T09 & T10 & T11 & T12 --> T13[T-13 qa]
  T13 --> T14[T-14 pkg]
```

### 백엔드

- [ ] T-01 업무 모델·제약조건·마이그레이션
  관련: ENT-01, ENT-02, ENT-03, ENT-04, FR-01, FR-02, FR-03, FR-04, US-01, US-02, US-03, US-04, BR-01, BR-02, BR-05, BR-06, BR-09 · 의존: 없음 · 영역: db · 복잡도: 중
  작업: `apps/loans/models.py`에 ENT-01~ENT-04를 `BaseRecord` 상속으로 만들고, UNIQUE·CHECK·부분 유일 인덱스·PROTECT를 넣고, 마이그레이션을 만든다
  - [ ] `manage.py makemigrations --check --dry-run`이 변경 없음으로 끝난다
  - [ ] 빈 SQLite에 마이그레이션을 적용한 `sqlite_schema` 정렬 결과가 `docs/schema.sql`과 같다 (`HASH` 자리를 실제 이름으로 바꾼 뒤)
  - [ ] 제약조건 테스트: 같은 비품의 열린 대여 2건(BR-02), `due_date < loan_date`(BR-05), `return_date < loan_date`(BR-06), 분류 코드·관리번호·사번 중복(BR-01) 저장이 `IntegrityError`로 실패한다
  - [ ] 모델 docstring에 ENT ID와 관련 FR·BR이 있다
- [ ] T-02 비품 분류·직원 서비스와 API
  관련: FR-01, FR-03, US-01, US-03, API-01, API-02, API-03, API-07, API-08, API-09, ENT-01, ENT-03, BR-01, BR-04, BR-09 · 의존: T-01 · 영역: be · 복잡도: 중
  작업: 분류·직원 등록·수정·삭제 표시·퇴직 처리 서비스와 selectors, 목록·상세·입력별 serializer, DRF 뷰를 만든다
  - [ ] `tests/unit/`에 BR-01 형식·중복, BR-04 열린 대여가 있는 직원 퇴직 거부, BR-09 참조 중 삭제 표시 거부 테스트가 있고 통과한다
  - [ ] `tests/api/`에서 API-01~API-03, API-07~API-09가 스웨거의 상태 코드(200·201·400·403·404·409·422)와 `Error` 형식, 422의 `br_id`를 돌려준다
  - [ ] `row_version`이 다른 PATCH는 409 `conflict`
- [ ] T-03 비품 서비스와 API
  관련: FR-02, US-02, API-04, API-05, API-06, ENT-01, ENT-02, BR-01, BR-03, BR-09 · 의존: T-01 · 영역: be · 복잡도: 중
  작업: 비품 등록·수정·삭제 표시 서비스와 대여 여부·빌린 직원을 붙인 목록 selector, serializer, DRF 뷰를 만든다
  - [ ] 새 비품의 `status`는 `available`이다 (API-05 테스트)
  - [ ] 대여 중인 비품을 `disposed`로 바꾸면 422 `br_id` BR-03, 대여 기록이 있는 비품 삭제 표시는 422 `br_id` BR-09
  - [ ] API-04의 `on_loan`·`status`·`category`·`q` 필터 테스트가 통과하고, 비품 1,000개 지어낸 데이터에서 첫 페이지 응답이 1초 이내다
- [ ] T-04 대여 등록·반납 서비스와 API
  관련: FR-04, FR-05, US-04, US-05, API-11, API-12, ENT-02, ENT-03, ENT-04, BR-02, BR-03, BR-04, BR-05, BR-06, BR-07, BR-08 · 의존: T-02, T-03 · 영역: be · 복잡도: 상
  작업: `domain.py`에 대여 기간 값 객체와 `is_overdue(loan, today)`를 만들고, `create_loan`·`return_loan` 서비스(오늘 날짜·설정값을 인자로 받음)와 DRF 뷰를 만든다
  - [ ] 고정 날짜를 주입한 단위 테스트가 BR-02~BR-08 위반을 각각 해당 `br_id`로 거부한다 (경계값: 대여 기간 0일·상한·상한+1일, 반납 예정일 당일·다음 날)
  - [ ] 반납 뒤 비품 `status`가 `equipment_status` 값으로 바뀌고, 같은 대여의 두 번째 반납은 422
  - [ ] API-11·API-12 테스트가 스웨거의 상태 코드와 `Error` 형식을 돌려준다
  - [ ] 설정값 `LOAN_MAX_DAYS`·`LOAN_MAX_OPEN_PER_EMPLOYEE`·`LOAN_DEFAULT_DAYS`를 바꾸면 결과가 바뀌는 테스트가 있다
- [ ] T-05 대여 현황·연체 조회
  관련: FR-06, US-06, API-10, ENT-04, BR-08 · 의존: T-04 · 영역: be · 복잡도: 중
  작업: 상태(`open`·`overdue`·`returned`·`all`)·직원·비품·대여일 범위 필터와 `overdue_days`를 계산하는 selector, DRF 뷰를 만든다
  - [ ] `state=overdue`는 열린 대여 중 오늘 > `due_date`인 것만 돌려준다 (고정 날짜 테스트)
  - [ ] 기본 정렬이 `due_date` 오름차순이다
  - [ ] 대여 10,000건 지어낸 데이터에서 `state=overdue` 첫 페이지 응답이 1초 이내다
- [ ] T-06 엑셀 양식 4종 연결
  관련: FR-07, US-07, API-C06, API-C07, API-C08, API-C09, ENT-01, ENT-02, ENT-03, ENT-04, BR-01, BR-03 · 의존: T-02, T-03, T-04 · 영역: be · 복잡도: 중
  작업: `excel/forms.py` 등록표에 비품분류·비품·직원(가져오기·내보내기)과 대여(내보내기만) 양식 v1을 ERD §6 대응표대로 더한다
  - [ ] 양식마다 내보내기 → 가져오기 왕복 테스트에서 데이터 차이 0
  - [ ] 규칙 위반 행(BR-01 형식, 없는 분류 코드, BR-03)이 거부되고 `core_import_issue`에 행 번호·`br_id`가 남는다
  - [ ] 양쪽에서 고친 행은 충돌로 분류되고, 양식 버전이 다른 파일은 409 `form_version_mismatch`
  - [ ] 양식 정의의 열이 모두 모델 필드나 파생 값을 가리킨다 (양식 검사 테스트)
- [ ] T-07 백업·정보 공통 기능 연결 확인
  관련: FR-08, US-08, API-C01, API-C02, API-C03, API-C04, API-C05 · 의존: T-01 · 영역: be · 복잡도: 하
  작업: 공장 템플릿의 `apps/core`가 이 프로젝트 설정(앱 이름·양식 버전 v1)으로 동작하는지 API 테스트를 더한다. `apps/core` 코드는 고치지 않는다
  - [ ] API-C03 백업 목록이 11번째 백업 뒤에도 10개다
  - [ ] API-C05 되돌리기 전에 백업이 하나 늘어난다
  - [ ] API-C01이 `form_version` 1을 돌려준다
- [ ] T-08 백엔드 마감 확인
  관련: FR-01, FR-02, FR-03, FR-04, FR-05, FR-06, FR-07, FR-08, US-01, US-02, US-03, US-04, US-05, US-06, US-07, US-08, API-01, API-02, API-03, API-04, API-05, API-06, API-07, API-08, API-09, API-10, API-11, API-12, API-C01, API-C09, ENT-01, ENT-02, ENT-03, ENT-04 · 의존: T-05, T-06, T-07 · 영역: qa · 복잡도: 중
  작업: 백엔드 마감 관문을 돌리고 문서와 코드의 차이를 없앤다
  - [ ] drf-spectacular로 다시 만든 스키마와 `docs/7-swagger.json`의 차이가 0 (API-01~API-12, API-C01~API-C09)
  - [ ] `docs/schema.sql` 차이 0, 명세에 없는 모델·API 0
  - [ ] `ruff check`, `ruff format --check`, `mypy`, `lint-imports`가 오류 0, `pytest --cov` 통과·커버리지 80% 이상
  - [ ] 엑셀 왕복 검사 통과

### 화면

- [ ] T-09 기준 정보 화면
  관련: WF-04, FR-01, FR-03, US-01, US-03, API-01, API-02, API-03, API-07, API-08, API-09, ENT-01, ENT-03 · 의존: T-02, T-08 · 영역: fe · 복잡도: 중
  작업: 비품 분류 탭·직원 탭 목록과 htmx 부분 입력 화면을 만든다
  - [ ] 뷰 테스트: 저장 성공 시 목록 부분 화면이 다시 그려지고, BR-01·BR-04·BR-09 오류 문구와 BR 번호가 입력 아래에 나온다
  - [ ] 빈 상태 문구가 와이어프레임과 같다
  - [ ] 템플릿·정적 파일에 외부 주소(http, CDN) 0
- [ ] T-10 비품 목록·상세 화면
  관련: WF-01, WF-02, FR-02, US-02, US-07, API-04, API-05, API-06, API-C09, ENT-02 · 의존: T-03, T-06, T-08 · 영역: fe · 복잡도: 중
  작업: 공통 레이아웃(상단 메뉴), 비품 목록(필터·대여 여부·엑셀 버튼), 비품 상세·입력(대여 기록 5건, 변경 출처)을 만든다
  - [ ] 뷰 테스트: 대여할 수 없는 비품(BR-03)의 [대여] 버튼이 비활성이다
  - [ ] [엑셀 내보내기]가 지금 필터 조건 그대로 `비품_v1_날짜.xlsx`를 내려준다
  - [ ] 다른 곳에서 먼저 고친 행 저장은 충돌 안내 문구를 보인다
- [ ] T-11 대여·반납 화면
  관련: WF-03, FR-04, FR-05, FR-06, US-04, US-05, US-06, API-10, API-11, API-12, ENT-04 · 의존: T-04, T-05, T-08 · 영역: fe · 복잡도: 중
  작업: 대여 현황 목록(상태 필터·연체 일수), 대여 등록·반납 입력 부분 화면을 만든다
  - [ ] 뷰 테스트: 대여 입력의 비품 선택지에 대여 가능한 비품만, 직원 선택지에 재직 중인 직원만 나온다
  - [ ] BR-02~BR-08 오류가 입력 아래에 BR 번호와 함께 나온다
  - [ ] 기본 필터 "열린", 반납 예정일 오름차순
- [ ] T-12 엑셀 가져오기·설정·정보 화면 연결
  관련: WF-05, WF-06, FR-07, FR-08, US-07, US-08, API-C01, API-C02, API-C03, API-C04, API-C05, API-C06, API-C07, API-C08 · 의존: T-06, T-07, T-08 · 영역: fe · 복잡도: 하
  작업: 공장 표준 가져오기·충돌·설정·정보 화면을 이 프로젝트의 메뉴와 양식 3종(비품분류·비품·직원)에 연결한다
  - [ ] 뷰 테스트: 비품·기준 정보 목록의 [엑셀 가져오기]가 해당 양식으로 미리보기를 연다
  - [ ] 충돌이 남아 있으면 [반영] 버튼이 비활성이다
  - [ ] 설정 화면에 백업 목록, 정보 화면에 앱 버전·양식 v1이 보인다

### 시험·패키지

- [ ] T-13 E2E 시나리오
  관련: FR-01, FR-02, FR-03, FR-04, FR-05, FR-06, FR-07, FR-08, US-01, US-02, US-03, US-04, US-05, US-06, US-07, US-08, WF-01, WF-02, WF-03, WF-04, WF-05, WF-06, API-11, API-12, API-C07, ENT-04 · 의존: T-09, T-10, T-11, T-12 · 영역: qa · 복잡도: 중
  작업: SC-01·SC-02·SC-03을 Playwright 테스트로 만든다. 데이터는 지어낸 값만 쓴다
  - [ ] `e2e/`의 시나리오 3개가 개발 서버에서 통과하고 단계별 스크린샷이 남는다
  - [ ] 각 시나리오의 예외 흐름 1개 이상이 테스트에 들어 있다
  - [ ] 네트워크를 차단한 상태에서도 통과한다
- [ ] T-14 패키지 빌드와 실행 시험
  관련: FR-08, US-08, API-C01, API-C03 · 의존: T-13 · 영역: pkg · 복잡도: 중
  작업: `packaging/app.spec`·`launcher.py`를 이 프로젝트 이름(equipment-loan)과 데이터 폴더로 맞추고, Windows 빌드 PC에서 PyInstaller one-folder로 빌드한다
  - [ ] `build.ps1`이 관문 1~15와 빌드를 오류 없이 끝낸다
  - [ ] Python이 없는 깨끗한 Windows PC에서 실행되고, 데이터가 `%LOCALAPPDATA%\equipment-loan\`에 생긴다
  - [ ] 패키지 대상 E2E(SC-01)가 통과하고, 다시 실행해도 데이터가 남는다

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-18 | 최초 초안 (T-06 에이전트 보조, 사람 검토 전) |
