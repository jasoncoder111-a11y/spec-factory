"""T-13 실행계획 파싱·이슈 본문 테스트 (순수 도메인, 입출력 없음).

관련: T-13, F-05, AC-05.1, AC-05.2, 8-plan §1 작업 형식.
구현 없이 먼저 작성한 테스트다. 값은 모두 지어낸 고정값이다.
"""

from __future__ import annotations

from sf.production.domain import (
    PlanTask,
    issue_body,
    issue_labels,
    parse_plan_tasks,
)

PLAN = """\
# 지어낸 실행계획

작업 하나의 형식(예시, 파싱 대상이 아니다):

```markdown
- [ ] T-99 예시 작업
  관련: F-99 · 의존: 없음 · 영역: be · 복잡도: 하
  - [ ] 예시 조건
```

## 1. 준비

- [x] T-01 저장소 준비 (사람 작업)
  관련: F-01, AC-01.1 · 의존: 없음 · 영역: pkg (사람 작업) · 복잡도: 하
  - [x] 저장소가 있다
- [ ] T-02 모델 만들기
  관련: F-02, BR-05, 아키텍처 §3.2 · 의존: T-01 · 영역: db · 복잡도: 중
  - [ ] 마이그레이션이 통과한다
  - [x] 모델 테스트가 있다
- [ ] T-03 API 만들기
  관련: F-03, AC-03.1~03.2 · 의존: T-01, T-02 · 영역: be · 복잡도: 상
  - [ ] 목록 API가 응답한다
"""


def _by_key() -> dict[str, PlanTask]:
    return {t.key: t for t in parse_plan_tasks(PLAN)}


def test_parse_plan_tasks_code_block_ignored_and_order_kept() -> None:
    """T-13, AC-05.1: 코드 블록 안의 T-99 는 무시하고 나머지는 문서 순서대로 읽는다."""
    assert [t.key for t in parse_plan_tasks(PLAN)] == ["T-01", "T-02", "T-03"]


def test_parse_plan_tasks_reads_title_area_complexity() -> None:
    """T-13, AC-05.1: 제목·영역·복잡도를 읽는다."""
    task = _by_key()["T-02"]
    assert task.title == "모델 만들기"
    assert task.area == "db"
    assert task.complexity == "중"


def test_parse_plan_tasks_related_and_depends_are_tuples() -> None:
    """T-13, AC-05.2: 관련 ID와 의존 목록을 항목 단위로 나눈다. 의존 없음은 빈 튜플."""
    tasks = _by_key()
    assert tasks["T-02"].related == ("F-02", "BR-05", "아키텍처 §3.2")
    assert tasks["T-02"].depends == ("T-01",)
    assert tasks["T-03"].depends == ("T-01", "T-02")
    assert tasks["T-01"].depends == ()


def test_parse_plan_tasks_human_task_marker_allowed_after_area() -> None:
    """T-13, 8-plan §1: 영역 뒤 '(사람 작업)' 이 있어도 영역은 pkg."""
    assert _by_key()["T-01"].area == "pkg"


def test_parse_plan_tasks_conditions_and_done_flag() -> None:
    """T-13, AC-14.1: 완료 조건 문장을 읽고, 작업 체크박스가 체크면 done."""
    tasks = _by_key()
    assert tasks["T-02"].conditions == ("마이그레이션이 통과한다", "모델 테스트가 있다")
    assert tasks["T-02"].done is False
    assert tasks["T-01"].done is True


def test_parse_plan_tasks_is_frozen_dataclass_value() -> None:
    """T-13: PlanTask 는 같은 입력이면 같은 값이다(비교 가능)."""
    assert parse_plan_tasks(PLAN) == parse_plan_tasks(PLAN)


def test_issue_body_contains_related_ids_conditions_and_dependencies() -> None:
    """T-13, AC-05.2: 본문에 관련 ID, 완료 조건 체크박스, 선행 작업, 영역·복잡도가 있다."""
    body = issue_body(_by_key()["T-03"])
    for expected in ("F-03", "AC-03.1~03.2", "T-01", "T-02", "- [ ] 목록 API가 응답한다"):
        assert expected in body
    assert "be" in body
    assert "상" in body


def test_issue_body_no_dependency_task_still_has_related_ids() -> None:
    """T-13, AC-05.2: 선행 작업이 없어도 관련 ID는 본문에 있다."""
    body = issue_body(_by_key()["T-01"])
    assert "F-01" in body
    assert "AC-01.1" in body


def test_issue_labels_are_area_and_complexity() -> None:
    """T-13, AC-05.1: 라벨은 영역과 복잡도."""
    labels = issue_labels(_by_key()["T-02"])
    assert "db" in labels
    assert "중" in labels
