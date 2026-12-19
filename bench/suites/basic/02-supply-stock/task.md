# 소모품 재고 API (난이도 중 · 영역 db·be)

Django 6.1 + DRF로 소모품 재고와 입출고 API를 `apps/supplies/`에 구현한다.
`config/`와 `apps/core/`는 이미 있다. 고치지 않는다. 오류 응답은 `apps/core/api.py`의 공통 봉투를 쓴다:
업무 규칙 위반은 `apps.core.domain.BusinessRuleViolation(rule, message)`를 올리면 409가 된다.

## 레이어

- `models.py` 엔티티·제약조건, `services.py` 쓰기(업무 규칙·트랜잭션), `selectors.py` 읽기, `api.py`(또는 `views.py`·`serializers.py`) DRF 어댑터, `urls.py` 경로.
- 마이그레이션을 만든다(`python manage.py makemigrations supplies`). 모델과 마이그레이션이 어긋나면 안 된다.
- 원시 SQL 금지. 기본키는 UUID.

## 모델

`Supply` (소모품)

| 필드 | 형식 | 규칙 |
| --- | --- | --- |
| id | UUID | 기본키, 자동 생성 |
| code | 문자 20 | 유일. 형식 `^[A-Z0-9-]{3,20}$`. 만든 뒤 바꿀 수 없다 |
| name | 문자 100 | 필수(공백만은 안 됨) |
| unit | 문자 | `EA`·`BOX`·`SET` 중 하나 |
| quantity | 정수 | 0 이상(DB CHECK 제약 이름 `supply_quantity_gte_0`). 기본 0. API로 직접 쓰지 못한다 |
| safety_stock | 정수 | 0 이상. 기본 0 |
| is_active | 참거짓 | 기본 참 |
| created_at, updated_at | 일시 | 자동 |

`StockMovement` (입출고 기록)

| 필드 | 형식 | 규칙 |
| --- | --- | --- |
| id | UUID | 기본키 |
| supply | 외래키 → Supply | 삭제 보호(PROTECT), 역참조 이름 `movements` |
| kind | 문자 | `IN`·`OUT` |
| amount | 정수 | 1 이상 |
| note | 문자 200 | 빈 값 허용 |
| created_at | 일시 | 자동 |

## 업무 규칙 (services.py)

```python
def receive(supply_id: UUID, amount: int, note: str = "") -> Supply   # 입고
def issue(supply_id: UUID, amount: int, note: str = "") -> Supply     # 출고
```

| ID | 규칙 |
| --- | --- |
| BR-11 | 입출고 수량은 1 이상이다 |
| BR-12 | 출고 수량은 현재 재고를 넘을 수 없다 |
| BR-13 | 사용 중지(`is_active=False`) 품목은 입출고할 수 없다 |

- 검사 순서는 BR-11 → BR-13 → BR-12. 위반하면 `BusinessRuleViolation("BR-xx", 문구)`를 올리고 아무것도 바꾸지 않는다.
- 성공하면 한 트랜잭션 안에서 재고를 바꾸고 `StockMovement` 한 건을 남긴 뒤, 바뀐 `Supply`를 돌려준다.
- 없는 품목이면 `Supply.DoesNotExist`가 그대로 올라간다(API에서 404).

## API (모두 JSON, 로그인 불필요)

응답 표현: `{"id", "code", "name", "unit", "quantity", "safety_stock", "is_active", "below_safety"}`.
`below_safety`는 `quantity < safety_stock`.

| 메서드·경로 | 동작 | 성공 |
| --- | --- | --- |
| `GET /api/supplies/` | 목록. `code` 오름차순. 기본은 사용 중인 품목만. `?include_inactive=true`면 전부. `?below_safety=true`면 `quantity < safety_stock`인 것만. 두 조건은 함께 쓸 수 있다. 페이지 나누기 없음(배열) | 200 |
| `POST /api/supplies/` | 등록. 입력 `code`, `name`, `unit`, `safety_stock`(선택). `quantity`를 보내도 무시하고 0으로 시작 | 201 |
| `GET /api/supplies/{id}/` | 하나 | 200 |
| `PATCH /api/supplies/{id}/` | `name`, `unit`, `safety_stock`, `is_active` 수정. `code`를 다른 값으로 보내면 400 `validation_error`(`fields.code`). `quantity`는 무시 | 200 |
| `DELETE /api/supplies/{id}/` | 제공하지 않는다 | 405 |
| `POST /api/supplies/{id}/receive/` | 입력 `{"amount": 정수, "note": 문자(선택)}`. 입고 후 품목 표현 | 200 |
| `POST /api/supplies/{id}/issue/` | 출고. 입력·응답은 입고와 같다 | 200 |
| `GET /api/supplies/{id}/movements/` | 그 품목의 입출고 기록 최신순 배열. 항목 `{"id", "kind", "amount", "note", "created_at"}` | 200 |

- 입력 형식 오류(필수 누락, 형식·선택지 위반, 중복 code, 정수 아님, 음수 safety_stock)는 400 `validation_error`, `fields`에 필드 이름.
- `amount`가 0 이하인 정수면 형식 오류가 아니라 BR-11(409)이다.
- 없는 id는 404 `not_found`.

## 완료 조건

- `pytest`가 통과한다. 기존 테스트를 지우거나 약하게 바꾸지 않는다. `python manage.py makemigrations --check`가 변경 없음.
- 명세에 없는 엔드포인트·필드를 만들지 않는다.
