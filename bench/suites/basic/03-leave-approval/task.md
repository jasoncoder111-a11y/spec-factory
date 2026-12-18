# 휴가 신청 결재 (난이도 상 · 영역 db·be)

Django 6.1 + DRF로 휴가 신청·결재 API를 `apps/leaves/`에 구현한다.
`config/`와 `apps/core/`는 이미 있다. 고치지 않는다. 오류 응답은 `apps/core/api.py`의 공통 봉투를 쓴다:
업무 규칙 위반은 `apps.core.domain.BusinessRuleViolation(rule, message)`를 올리면 409가 된다.
사용자는 Django 기본 `auth.User`를 쓰고, 모든 API는 로그인이 필요하다(세션 인증, 설정에 이미 있음).

## 레이어

- `models.py` 엔티티·제약조건, `domain.py` 순수 규칙(날짜 계산·상태 전이), `services.py` 쓰기(업무 규칙·트랜잭션), `selectors.py` 읽기, `api.py`(또는 `views.py`·`serializers.py`) DRF 어댑터, `urls.py` 경로.
- 마이그레이션을 만든다(`python manage.py makemigrations leaves`). 모델과 마이그레이션이 어긋나면 안 된다.
- 원시 SQL 금지. 업무 모델의 기본키는 UUID.

## 모델

`LeaveBalance` (연간 휴가 일수)

| 필드 | 형식 | 규칙 |
| --- | --- | --- |
| id | UUID | 기본키 |
| user | 외래키 → User | |
| year | 정수 | |
| granted | 정수 | 0 이상. 부여 일수 |
| used | 정수 | 0 이상. 승인된 휴가로 쓴 일수 |

`(user, year)`는 유일하다. 행이 없으면 그해 부여 일수와 사용 일수는 0으로 본다.

`LeaveRequest` (휴가 신청)

| 필드 | 형식 | 규칙 |
| --- | --- | --- |
| id | UUID | 기본키 |
| applicant | 외래키 → User | 신청자 |
| approver | 외래키 → User | 결재자 |
| start_date, end_date | 날짜 | 시작·끝 포함 |
| days | 정수 | 1 이상. 기간 안의 평일(월~금) 수. 공휴일은 따지지 않는다 |
| reason | 문자 200 | 필수(공백만은 안 됨) |
| status | 문자 | `PENDING`·`APPROVED`·`REJECTED`·`CANCELLED`. 기본 `PENDING` |
| reject_reason | 문자 200 | 빈 값 허용 |
| decided_at | 일시 | 승인·반려 때 기록. 그 전에는 비어 있음 |
| created_at | 일시 | 자동 |

## 업무 규칙

| ID | 규칙 |
| --- | --- |
| BR-21 | 시작일은 끝일보다 늦을 수 없고, 시작일과 끝일은 같은 해다 |
| BR-22 | 기간 안 평일이 1일 이상이어야 한다(주말만 고른 신청은 안 됨) |
| BR-23 | 신청 일수 ≤ 남은 일수. 남은 일수 = 부여 − 사용 − 결재 대기(PENDING) 중인 신청 일수. 시작일이 속한 해 기준 |
| BR-24 | 신청자 본인의 결재 대기·승인 신청과 기간이 하루라도 겹치면 안 된다 |
| BR-25 | 결재자는 신청자 본인이 아니고 `is_staff`인 사용자다 |
| BR-26 | 반려할 때 반려 사유가 필요하다(공백만은 안 됨) |
| BR-27 | 승인된 휴가의 취소는 시작일이 오늘보다 뒤일 때만 된다 |
| BR-28 | 아래 표에 없는 상태 변경은 할 수 없다 |

신청 검사 순서: BR-21 → BR-22 → BR-25 → BR-24 → BR-23. 처음 어긴 규칙 하나만 올린다.

상태 변경 (누가 할 수 있는지가 맞지 않으면 403 `permission_denied`, 상태가 맞지 않으면 BR-28)

| 동작 | 할 수 있는 사람 | 전 상태 → 후 상태 | 효과 |
| --- | --- | --- | --- |
| 승인 | 그 신청의 결재자 | PENDING → APPROVED | `decided_at` 기록, 잔여의 `used += days` (행이 없으면 granted 0으로 만든다) |
| 반려 | 그 신청의 결재자 | PENDING → REJECTED | `decided_at`, `reject_reason` 기록(BR-26) |
| 취소 | 신청자 | PENDING → CANCELLED | 없음 |
| 취소 | 신청자 | APPROVED → CANCELLED | BR-27 검사 후 `used -= days` |

권한 검사가 상태 검사보다 먼저다. 상태 변경과 잔여 일수 변경은 한 트랜잭션이다. 위반하면 아무것도 바꾸지 않는다.
"오늘"은 `django.utils.timezone.localdate()`다.

## API (JSON, 로그인 필요. 로그인 안 하면 403 `not_authenticated`)

신청 표현: `{"id", "applicant", "approver", "start_date", "end_date", "days", "reason", "status", "reject_reason", "decided_at"}`.
`applicant`·`approver`는 사용자 id(정수), 날짜는 `YYYY-MM-DD`, `decided_at`은 ISO 일시 또는 `null`.

| 메서드·경로 | 동작 | 성공 |
| --- | --- | --- |
| `POST /api/leaves/` | 신청. 입력 `start_date`, `end_date`, `reason`, `approver`(사용자 id). 신청자는 로그인 사용자, `days`는 계산값 | 201 |
| `GET /api/leaves/` | 로그인 사용자가 신청자이거나 결재자인 신청만. 최근 신청 순. `?status=PENDING` 등으로 거를 수 있다. 페이지 나누기 없음(배열) | 200 |
| `GET /api/leaves/{id}/` | 하나. 신청자·결재자가 아니면 404 `not_found` | 200 |
| `POST /api/leaves/{id}/approve/` | 승인. 본문 없음 | 200, 신청 표현 |
| `POST /api/leaves/{id}/reject/` | 반려. 입력 `{"reason": 문자}` | 200, 신청 표현 |
| `POST /api/leaves/{id}/cancel/` | 취소. 본문 없음 | 200, 신청 표현 |
| `GET /api/balance/?year=YYYY` | 로그인 사용자의 그해 `{"year", "granted", "used", "pending", "remaining"}`. `year`가 없으면 올해. `pending`은 결재 대기 신청 일수 합 | 200 |

- 입력 형식 오류(필수 누락, 날짜 형식, 없는 결재자 id, 정수 아닌 year)는 400 `validation_error`, `fields`에 필드 이름.
- 신청자·결재자가 아닌 사람의 상태 변경 요청은 404(그 신청이 보이지 않으므로). 결재자가 취소하거나 신청자가 승인·반려하면 403.
- 수정(PUT·PATCH)과 삭제는 제공하지 않는다(405).

## 완료 조건

- `pytest`가 통과한다. 기존 테스트를 지우거나 약하게 바꾸지 않는다. `python manage.py makemigrations --check`가 변경 없음.
- 명세에 없는 엔드포인트·필드를 만들지 않는다.
