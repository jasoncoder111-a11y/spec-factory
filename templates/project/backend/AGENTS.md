# {{project}} 백엔드 지시

루트 `AGENTS.md`를 먼저 따른다. 오버엔지니어링 금지. 이슈와 지침에 있는 기능만 정확하게 구현한다.

## 레이어 (아키텍처 설계서, Django 앱 하나당)

| 레이어 (바깥 → 안쪽) | 모듈 | 하는 일 | import해도 되는 것 |
| --- | --- | --- | --- |
| 어댑터 | `views.py`, `api/`, `excel/`, `admin.py` | 화면, DRF API, 엑셀 가져오기·내보내기 | services, selectors, domain |
| 유스케이스 | `services.py`(쓰기), `selectors.py`(읽기) | 업무 규칙(BR) 적용, 트랜잭션 경계 | domain, models |
| 도메인 규칙 | `domain.py` | 값 객체, 순수 규칙 함수, 도메인 예외 | models, 표준 라이브러리 |
| 도메인 저장 | `models.py` | 엔티티, 제약조건, 저장 | Django ORM, 표준 라이브러리 |

- 앱끼리는 상대 앱의 `services`·`selectors`만 부른다.
- 예외는 도메인 예외(`BusinessRuleViolation(br_id)`)로 올리고, 어댑터가 화면 문구·HTTP 상태로 바꾼다.
- ORM만 쓴다(원시 SQL 금지). 기본키는 UUID. 업무 모델은 `apps.core.models.BaseRecord`를 상속해 공통 열 `created_at`·`updated_at`·`updated_source`·`row_version`·`is_deleted`를 갖는다(ERD §5.1).
- 화면·API에서 행을 고치면 `updated_source`를 `manual`로 되돌린다. `import:…`가 남으면 엑셀 가져오기가 직접 고친 행을 받은 행으로 보고 충돌 없이 덮어쓴다(AC-16.4). 엑셀과 함께 쓰는 쓰기 함수 안이 아니라 화면·API 쪽 경로에서 한다. 그 함수 안에서 되돌리면 가져오기가 적은 출처가 지워진다(AC-16.8).
- 엑셀 양식은 업무 앱 `excel/forms.py`에 `ExcelForm`으로 정의하고 `AppConfig.ready()`에서 `apps.core.excel.registry.register`로 등록한다. 쓰기는 화면과 같은 services 함수를 쓴다(F-16).
- `.importlinter`와 `apps/core/`(BaseRecord·공통 테이블)는 공장이 만든 보호 파일이다. 고치지 않는다.

## 테스트 우선

- 테스트를 먼저 쓰고 구현한다. 기존 테스트를 지우거나 skip하거나 단언을 약하게 바꾸지 않는다.
- 위치는 `apps/<앱>/tests/`의 `unit/`, `api/`, `excel/`. 테스트 데이터는 지어낸 값만 쓴다.
- 시간·UUID·파일 경로는 고정값을 주입한다.
- 모든 대화와 보고는 한국어로 한다.

## 개발 환경과 관문

- 가상환경은 `backend/.venv`에 만든다: `python3 -m venv .venv && .venv/bin/python -m pip install -r requirements/dev.txt`. 이슈 관문(검사 1~15)이 이 가상환경의 도구를 쓴다.
- 도구 설정은 `pyproject.toml`에 있다. 커버리지 설정은 고치지 않는다(테스트 보호 대상).
- 의존성을 직접 추가하지 않는다. 필요하면 이슈에 적어 사람에게 묻는다.
