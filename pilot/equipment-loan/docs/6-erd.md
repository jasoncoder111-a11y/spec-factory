# 사내 비품 대여 관리 ERD·스키마

| 항목 | 내용 |
| --- | --- |
| 문서 ID | EL-06 · 체인 6단계 `6-erd.md` |
| 버전·상태 | v0.1 · 초안 (2026-12-18) |
| 작성·승인 | 에이전트 초안 (T-06 보조, 사람 검토 전) · 미승인 |
| 기준 문서 | 도메인정의서 v0.1, PRD v0.1, 아키텍처 설계서 v0.1 |
| 다음 문서 | 스웨거 v0.1 |

## 1. ERD

```mermaid
erDiagram
  loans_category ||--o{ loans_equipment : "분류한다"
  loans_equipment ||--o{ loans_loan : "대여된다"
  loans_employee ||--o{ loans_loan : "빌린다"

  loans_category {
    uuid id PK
    varchar code UK "BR-01"
    varchar name
    text note
  }
  loans_equipment {
    uuid id PK
    varchar asset_no UK "BR-01"
    varchar name
    uuid category_id FK
    varchar status "available repair disposed"
    date purchased_on
    text note
  }
  loans_employee {
    uuid id PK
    varchar employee_no UK "BR-01"
    varchar name
    varchar department
    bool is_active "BR-04"
  }
  loans_loan {
    uuid id PK
    uuid equipment_id FK "BR-02"
    uuid employee_id FK
    date loan_date
    date due_date "BR-05"
    date return_date "BR-06"
    text note
  }
```

M:N 관계는 없습니다. 비품과 직원의 관계는 대여(ENT-04)가 풉니다. 그림에서 공통 열(BaseRecord)은 `id`만 보입니다.

## 2. 엔티티 정의서

모든 업무 테이블은 공장 템플릿의 `BaseRecord`를 상속하므로 아래 공통 열 6개를 가집니다(공장 ERD 공통 규칙). 엔티티 표에는 공통 열을 다시 적지 않습니다.

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 식별자 | `id` | char(UUID) | 32 | N | uuid4 | PK | 엑셀에도 그대로 나간다 |
| 만든 시각 | `created_at` | datetime | - | N | 저장 시각 | - | UTC |
| 고친 시각 | `updated_at` | datetime | - | N | 저장 시각 | - | UTC. 충돌 화면에 표시 |
| 변경 출처 | `updated_source` | varchar | 255 | N | `manual` | - | `manual` 또는 `import:<파일명>` |
| 행 버전 | `row_version` | integer unsigned | - | N | 1 | ≥ 0 | 수정마다 1 증가. 충돌·`conflict`(409) 판단 |
| 삭제 표시 | `is_deleted` | bool | - | N | false | - | BR-09 |

공통 테이블(공장 템플릿이 만든다, ERD 공통 규칙 참조): `core_app_info`, `core_import_log`, `core_import_issue`, `core_backup`

### 2.1 **ENT-01** 비품 분류 (`loans_category`)

관련: FR-01, BR-01, BR-09

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 분류 코드 | `code` | varchar | 10 | N | - | UNIQUE, 형식 `^[A-Z0-9]{2,10}$` | 사람이 읽는 키 (BR-01) |
| 분류 이름 | `name` | varchar | 50 | N | - | - | 예: 노트북 |
| 메모 | `note` | text | - | N | 빈 문자열 | - | |

### 2.2 **ENT-02** 비품 (`loans_equipment`)

관련: FR-02, BR-01, BR-03, BR-09

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 관리번호 | `asset_no` | varchar | 7 | N | - | UNIQUE, 형식 `^EQ-[0-9]{4}$` | 사람이 읽는 키 (BR-01, 형식 확인 필요) |
| 비품 이름 | `name` | varchar | 100 | N | - | - | |
| 분류 | `category_id` | char(UUID) | 32 | N | - | FK → `loans_category.id`, PROTECT | BR-09 |
| 비품 상태 | `status` | varchar | 20 | N | `available` | 선택지 `available`·`repair`·`disposed` | 사용 가능·수리 중·폐기 (BR-03) |
| 구입일 | `purchased_on` | date | - | Y | NULL | - | |
| 메모 | `note` | text | - | N | 빈 문자열 | - | |

### 2.3 **ENT-03** 직원 (`loans_employee`)

관련: FR-03, BR-01, BR-04, BR-09

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 사번 | `employee_no` | varchar | 6 | N | - | UNIQUE, 형식 `^[0-9]{6}$` | 사람이 읽는 키 (BR-01, 형식 확인 필요) |
| 이름 | `name` | varchar | 50 | N | - | - | 지어낸 이름만 시험 데이터로 쓴다 |
| 부서 | `department` | varchar | 50 | N | 빈 문자열 | - | 자유 입력 |
| 재직 여부 | `is_active` | bool | - | N | true | - | 거짓이면 대여 불가 (BR-04) |

### 2.4 **ENT-04** 대여 (`loans_loan`)

관련: FR-04, FR-05, FR-06, BR-02, BR-03, BR-04, BR-05, BR-06, BR-07, BR-08

| 논리명 | 물리명 | 타입 | 길이 | NULL | 기본값 | 제약 | 설명 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 비품 | `equipment_id` | char(UUID) | 32 | N | - | FK → `loans_equipment.id`, PROTECT. 부분 유일 `loan_one_open_per_equipment` | BR-02, BR-09 |
| 직원 | `employee_id` | char(UUID) | 32 | N | - | FK → `loans_employee.id`, PROTECT | BR-09 |
| 대여일 | `loan_date` | date | - | N | 오늘 | ≤ 오늘(서비스) | BR-05 |
| 반납 예정일 | `due_date` | date | - | N | 오늘 + `LOAN_DEFAULT_DAYS` | CHECK `due_date >= loan_date` | BR-05 |
| 반납일 | `return_date` | date | - | Y | NULL | CHECK `return_date IS NULL OR return_date >= loan_date` | NULL이면 열린 대여 (BR-06) |
| 메모 | `note` | text | - | N | 빈 문자열 | - | |

파생 값(저장하지 않음): 대여 상태(`open`·`overdue`·`returned`)와 지난 일수(`overdue_days`)는 `selectors.py`가 오늘 날짜로 계산합니다(BR-08). 반납 뒤 비품 상태는 반납 서비스가 ENT-02의 `status`에 씁니다.

인덱스: `loan_open_due_idx`(`return_date`, `due_date`) — 열린 대여·연체 조회(FR-06)용.

## 3. 데이터 도메인 정의

| 도메인 | 타입·길이 | 제약 | 쓰는 열 |
| --- | --- | --- | --- |
| 식별자 | UUID(char 32) | PK, uuid4 | 모든 `id`, 외래 키 |
| 코드 | varchar(10) | 영문 대문자·숫자, UNIQUE | `code` |
| 관리번호 | varchar(7) | `EQ-` + 숫자 4자리, UNIQUE | `asset_no` |
| 사번 | varchar(6) | 숫자 6자리, UNIQUE | `employee_no` |
| 짧은 이름 | varchar(50) | 앞뒤 공백 제거, 빈 값 불가(부서는 허용) | `loans_category.name`, `loans_employee.name`, `department` |
| 긴 이름 | varchar(100) | 앞뒤 공백 제거, 빈 값 불가 | `loans_equipment.name` |
| 날짜 | date | ISO 8601 `YYYY-MM-DD`, 시간대 없음 | `purchased_on`, `loan_date`, `due_date`, `return_date` |
| 상태 | varchar(20) | Django `TextChoices` | `status` |
| 여부 | bool | NULL 불가 | `is_active`, `is_deleted` |
| 메모 | text | NULL 불가, 빈 문자열 허용, 1,000자 이하(서비스) | `note` |

## 4. BR→제약조건 대응표

| BR | DB 제약조건 | 서비스 검증 | 테스트 |
| --- | --- | --- | --- |
| BR-01 | UNIQUE `code`, `asset_no`, `employee_no` | 형식 검사 (`domain.py`) | unit: 중복·형식 |
| BR-02 | 부분 유일 인덱스 `loan_one_open_per_equipment` | `create_loan` | unit·api: 이중 대여 422 |
| BR-03 | 없음 | `create_loan`, `update_equipment` | unit: 상태별 거부 |
| BR-04 | 없음 | `create_loan`, `update_employee` | unit: 퇴직 직원·퇴직 거부 |
| BR-05 | CHECK `loan_due_after_loan` | 대여 기간 값 객체 (오늘·상한 인자) | unit: 경계값 |
| BR-06 | CHECK `loan_return_after_loan` | `return_loan` | unit·api: 미래·이중 반납 |
| BR-07 | 없음 | `create_loan` (설정값 인자) | unit: 상한 도달 |
| BR-08 | 없음 | `is_overdue(loan, today)`, `create_loan` | unit: 당일·다음 날, 연체자 대여 거부 |
| BR-09 | FK `PROTECT` | `update_category`, `update_equipment`, `update_employee` | unit·api: 참조 중 삭제 표시 거부 |

## 5. 명명 규칙

- 테이블은 Django 기본 `<앱>_<모델 소문자>`(`loans_equipment`), 열은 영문 소문자 snake_case입니다.
- 외래 키 열은 `<참조 모델>_id`, 날짜 열은 `_date` 또는 `_on`, 여부 열은 `is_`로 시작합니다.
- 제약조건은 `<모델>_<규칙 요약>`, 인덱스는 `<모델>_<용도>_idx`입니다. Django가 자동으로 만드는 외래 키 인덱스 이름(해시 포함)은 그대로 둡니다.
- 모델 docstring 첫 줄에 ENT ID와 관련 FR·BR을 적습니다.

## 6. 엑셀 양식과 컬럼 대응

공통: 첫 시트는 데이터, 숨긴 시트 `_meta`에 양식 이름·양식 버전·내보낸 PC·내보낸 시각을 둡니다. 앞 세 열 `id`·`row_version`·`updated_at`은 잠금 스타일입니다. 파일 이름은 `화면명_v양식버전_날짜.xlsx`입니다. 외래 키는 사람이 읽는 키로 내보내고, 가져올 때 그 키로 찾습니다(없으면 오류 행).

| 양식 이름 | 버전 | 가져오기 | 엑셀 열 → 모델 필드 |
| --- | --- | --- | --- |
| 비품분류 | v1 | 예 | `id`→`id`, `row_version`→`row_version`, `updated_at`→`updated_at`, 분류코드→`code`, 분류이름→`name`, 메모→`note`, 삭제→`is_deleted` |
| 비품 | v1 | 예 | `id`, `row_version`, `updated_at`, 관리번호→`asset_no`, 이름→`name`, 분류코드→`category_id`(ENT-01 `code`로 찾음), 상태→`status`(사용 가능·수리 중·폐기), 구입일→`purchased_on`, 메모→`note`, 삭제→`is_deleted` |
| 직원 | v1 | 예 | `id`, `row_version`, `updated_at`, 사번→`employee_no`, 이름→`name`, 부서→`department`, 재직→`is_active`(예·아니오), 삭제→`is_deleted` |
| 대여 | v1 | 아니오 (내보내기만, 확인 필요) | `id`, `row_version`, `updated_at`, 관리번호→`equipment_id`(ENT-02 `asset_no`), 사번→`employee_id`(ENT-03 `employee_no`), 대여일→`loan_date`, 반납예정일→`due_date`, 반납일→`return_date`, 상태(파생 `open`·`overdue`·`returned`), 메모→`note` |

열 이름이 바뀌는 모델 변경은 양식 버전을 올립니다. 가져온 행은 화면 입력과 같은 서비스 함수를 거치므로 BR-01~BR-09 검사를 똑같이 받습니다.

## 7. schema.sql

`docs/schema.sql`에 둡니다. 공장 템플릿의 공통 테이블(Django 기본·`core_*`)에 이 프로젝트의 업무 테이블 4개를 더한 것이고, 빈 SQLite에 마이그레이션을 적용한 뒤 `sqlite_schema`를 정렬한 형식입니다.

이 초안의 `schema.sql`은 손으로 쓴 것입니다. Django가 외래 키 인덱스에 붙이는 해시 접미사는 `HASH`로 적어 두었고, 실행계획 T-01에서 실제 마이그레이션 출력으로 바꿉니다(확인 필요).

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-18 | 최초 초안 (T-06 에이전트 보조, 사람 검토 전) |
