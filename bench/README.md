# 자체 평가 세트 (T-20, F-12, AC-12.1~12.2)

`sf bench`가 모델·프롬프트 조합을 비교할 때 쓰는 기준 명세와 정답 테스트다.
**공장 개발 에이전트와 생성 에이전트는 이 폴더를 읽지 않는다**(AGENTS.md, AC-12.2). 정답이 새면 평가가 무의미해진다.

## 구조

```
bench/
├── suites/<세트>/<패키지>/
│   ├── task.md      에이전트에게 주는 작업 명세
│   ├── starter/     시작 코드와 보이는 테스트 (에이전트 작업 폴더로 복사됨)
│   ├── answer/      정답 테스트 (채점 때 작업 폴더 복사본의 _answer/ 에만 들어감)
│   └── reference/   참고 구현 (정답 테스트 검증용. sf bench 는 쓰지 않음)
└── results/<날짜>.md  sf bench 결과 표
```

## 세트 basic (기본값)

| 패키지 | 난이도 | 영역 | 내용 | 보이는 테스트 | 정답 테스트 |
| --- | --- | --- | --- | --- | --- |
| `01-room-booking` | 하 | be | 회의실 예약 규칙 BR-01~08, 순수 Python 도메인 함수 | 3 | 31 |
| `02-supply-stock` | 중 | db·be | 소모품 재고 모델·입출고 서비스·DRF API, BR-11~13 | 3 | 37 |
| `03-leave-approval` | 상 | db·be | 휴가 신청·결재 상태 전이·잔여 일수·권한, BR-21~28 | 2 | 39 |

02·03은 생성 시스템 템플릿과 같은 규칙(레이어, UUID 기본키, `BusinessRuleViolation`, 공통 오류 봉투)을 작은 Django 프로젝트로 줄인 것이다.

## 채점 환경

채점은 `sf`를 돌리는 Python으로 `python -m pytest _answer`를 실행한다. 그 가상환경에
`pytest`, `pytest-django`, `Django`, `djangorestframework`가 있어야 한다(버전은 `templates/project/backend/requirements/dev.txt`와 같게).

## 정답 테스트 검증

정답 테스트를 고치면 패키지마다 두 가지를 확인한다.

1. `starter/` + `answer/` → 정답 테스트가 실패한다(시작 코드로는 통과하지 않음).
2. `starter/` + `reference/` 덮어쓰기 + `answer/` → 보이는 테스트와 정답 테스트가 모두 통과한다.

```bash
w=$(mktemp -d); p=bench/suites/basic/02-supply-stock
cp -r $p/starter/. $w && cp -r $p/answer $w/_answer
(cd $w && python -m pytest -q _answer)          # 실패해야 함
cp -r $p/reference/. $w
(cd $w && python -m pytest -q)                   # 모두 통과해야 함
```

시간에 기대는 시험(03의 BR-27)은 `timezone.localdate()` 기준이라 날짜가 바뀌어도 돈다. 나머지는 고정 날짜(2027·2030년)를 쓴다.
