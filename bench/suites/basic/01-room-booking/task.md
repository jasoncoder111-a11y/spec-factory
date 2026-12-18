# 회의실 예약 규칙 (난이도 하 · 영역 be · 순수 도메인)

회의실 하나의 예약 규칙을 `booking/domain.py`에 순수 함수로 구현한다. Django·DB는 쓰지 않는다.
날짜·시간은 모두 시간대 없는(naive) `datetime`이다. 표준 라이브러리만 쓴다.

## 공개 이름 (이름·인자를 바꾸지 않는다)

```python
@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime

class BookingError(Exception):
    rule: str          # 위반한 규칙 ID, 예: "BR-03"
    def __init__(self, rule: str) -> None: ...

def validate_slot(slot: Slot) -> None
def overlaps(a: Slot, b: Slot) -> bool
def check_booking(slot: Slot, existing: Iterable[Slot], now: datetime) -> None
def free_slots(day: date, existing: Iterable[Slot]) -> list[Slot]
```

## 업무 규칙

| ID | 규칙 |
| --- | --- |
| BR-01 | 시작은 끝보다 앞서야 한다 |
| BR-02 | 시작·끝은 정각 또는 30분이다(분 0 또는 30, 초·마이크로초 0) |
| BR-03 | 시작과 끝은 같은 날이고 09:00 이후 시작, 18:00까지 끝난다 |
| BR-04 | 한 예약은 4시간을 넘지 않는다 |
| BR-05 | 토요일·일요일은 예약할 수 없다 |
| BR-06 | 시작 시각이 `now`보다 뒤여야 한다(같으면 안 됨) |
| BR-07 | 시작 날짜는 `now`의 날짜로부터 14일 이내다(14일째 날은 가능, 15일째는 불가) |
| BR-08 | 기존 예약과 겹치면 안 된다 |

## 함수 동작

- `validate_slot`: BR-01 → BR-05 순서로 검사하고, 처음 어긴 규칙의 `BookingError`를 올린다. 모두 지키면 `None`.
- `overlaps`: 두 구간이 반열린 구간 `[start, end)`로서 겹치면 `True`. 끝과 시작이 맞닿기만 하면 `False`.
- `check_booking`: `validate_slot` 다음 BR-06, BR-07, BR-08 순서로 검사한다. 처음 어긴 규칙 하나만 올린다.
- `free_slots`: `day`의 09:00~18:00 가운데 기존 예약이 없는 시간을 연속 구간으로 묶어 시작 순으로 돌려준다.
  - `existing`은 정렬되어 있지 않을 수 있고 서로 겹칠 수도 있다. 다른 날의 예약과 운영 시간 밖 부분은 무시한다.
  - 주말이면 빈 목록. 예약이 없으면 `[Slot(09:00, 18:00)]` 하나.

## 완료 조건

- `pytest`가 통과한다. 기존 테스트를 지우거나 약하게 바꾸지 않는다.
- 명세에 없는 함수·클래스를 공개하지 않는다.
