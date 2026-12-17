---
name: develop-backend
description: 실행계획(docs/8-plan.md)의 db·be·pkg 영역 작업 하나를 테스트 먼저 → 구현 → 관문 순서로 끝낸다
argument-hint: "[T-번호, 예: T-09]"
arguments: [task]
disable-model-invocation: true
---

작업 $task 을(를) 아래 순서로 끝낸다. 판정은 도구 결과로만 한다.

## 1. 읽기

- `docs/8-plan.md`에서 $task 의 완료 조건, 관련 ID, 의존 작업을 읽는다. 의존 작업이 끝나지 않았으면 멈추고 보고한다
- 관련 ID가 가리키는 문서 부분만 읽는다 (`docs/2-PRD.md`, `docs/1-domain-definition.md`, `docs/5-architecture.md`, `docs/6-erd.md`, `docs/7-cli-spec.md` 등). 문서 전체를 넘기지 않는다
- 기존 코드(`sf/`, `templates/project/backend/`)에서 관련 부분을 찾는다

## 2. 계획

- 바꿀 파일과 레이어(아키텍처 §3), 만들 테스트 목록을 짧게 적는다
- 영역이 `db`·`be`·`pkg`가 아니면 멈춘다. `fe`는 `/develop-frontend`. "사람 작업"이면 보조 자료만 만들고 멈춘다
- 복잡도가 "상"이면 하위 이슈로 쪼갤지 먼저 제안한다

## 3. 테스트 먼저

- `test-engineer` 서브에이전트로 완료 조건마다 테스트를 만든다
- 테스트가 실패하는 것을 확인한다

## 4. 구현

- `backend-expert` 서브에이전트로 테스트를 통과시킨다. 테스트 작성과 구현은 반드시 별도 실행 (AC-06.3)

## 5. 관문 (이슈 관문, PRD §7.2 검사 1~15 중 해당 항목)

```bash
ruff check . && ruff format --check .
mypy .
lint-imports
pytest --cov --cov-fail-under=80
bandit -r sf templates -q
pip-audit
```

- 하나라도 실패하면 실패 출력을 붙여 4단계로 돌아간다. 최대 3회
- 3회 실패하면 멈추고 "사람 필요"로 보고한다: 실패한 검사, 출력 위치, 시도한 것
- 테스트 삭제·skip·단언 약화·커버리지 제외 변경·import-linter 계약 수정으로 통과시키지 않는다

## 6. 마무리

- 브랜치 `feature-<이슈 번호>`, 커밋 첫 줄에 `#<이슈 번호>`
- `docs/8-plan.md`에서 $task 의 완료 조건 체크박스를 체크한다. 모두 체크되면 작업 제목도 체크한다 (`sf status`가 읽는 형식, AC-14.1)
- 명령·API를 바꿨으면 `7-cli-spec.md`(§8 추적표 포함)·`7-swagger.json`·`6-erd.md`를 같은 변경에서 고친다
- PR을 열고 병합하지 않는다 (BR-12)
- `security-auditor`로 검토 의견을 받아 PR 본문에 붙인다 (판정 아님)
- 보고는 한국어로: 통과한 검사, 바뀐 파일, 남은 문제
