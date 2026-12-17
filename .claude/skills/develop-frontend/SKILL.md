---
name: develop-frontend
description: 실행계획(docs/8-plan.md)의 fe 영역 작업 하나를 Django 템플릿 + htmx로 끝낸다 (backend 승인 이후에만)
argument-hint: "[T-번호, 예: T-22]"
arguments: [task]
disable-model-invocation: true
---

작업 $task 을(를) 아래 순서로 끝낸다. 판정은 도구 결과로만 한다.

## 0. 전제 확인

- 영역이 `fe`인지, backend 승인이 유효한지 확인한다 (`sf status` 또는 승인 기록). 아니면 시작하지 않고 보고한다 (AC-06.1)

## 1. 읽기

- `docs/8-plan.md`에서 $task 의 완료 조건과 관련 ID를 읽는다
- `docs/4-wireframes.md`의 해당 WF-Sxx와 `docs/frontend-integration.md`만 읽는다. API가 없으면 `7-swagger.json`으로 Prism 목 서버를 띄운다
- 기존 `templates/project/frontend/`와 해당 앱의 views를 확인한다

## 2. 테스트 먼저

- `test-engineer` 서브에이전트로 시나리오(SC-xx)별 Playwright E2E를 만든다. 실패를 확인한다

## 3. 구현

- `frontend-expert` 서브에이전트로 템플릿·부분 화면·views 연결을 만든다
- 스타일은 와이어프레임과 기존 `static/` CSS를 따른다. 새 디자인 체계를 만들지 않는다

## 4. 관문

```bash
ruff check . && mypy . && lint-imports
pytest --cov --cov-fail-under=80
npx playwright test
! grep -rnE "https?://" templates/project/frontend   # 외부 주소가 있으면 실패
```

- 외부 주소(http·CDN)가 하나라도 있으면 실패 (PRD §7.2 검사 15)
- 네트워크를 막은 상태로 E2E를 한 번 더 돌린다
- 실패하면 3단계로, 최대 3회. 그 뒤에는 멈추고 "사람 필요"로 보고한다

## 5. 마무리

- 브랜치 `feature-<이슈 번호>`, 커밋 첫 줄 `#<이슈 번호>`, 스크린샷 보관
- `docs/8-plan.md`의 $task 완료 조건을 체크한다
- PR만 열고 병합하지 않는다. 보고는 한국어로
