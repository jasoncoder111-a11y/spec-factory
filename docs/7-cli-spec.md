# 로컬 AI 시스템 생성 체계 명령 인터페이스·API 명세

| 항목 | 내용 |
| --- | --- |
| 문서 ID | SF-09 · 체인 7단계 `7-cli-spec.md` + `7-cli-schema.json` (공장에서 스웨거에 해당) |
| 버전·상태 | v0.2 · 초안 (2026-12-17) |
| 작성·승인 | @jason · 미승인 |
| 기준 문서 | PRD v0.4(F-01~F-18, NFR-15), 와이어프레임 v0.2(WF-F01~F10, WF-S01~S06), 아키텍처 v0.2, ERD·DDL v0.2 |
| 다음 문서 | 실행계획 (`8-plan.md`, SF-08). 체인 순서는 스웨거 → 실행계획(기획서 D-11) |
| 역할 | PRD NFR-15의 상세 규격. 공장 `sf` 명령의 인자·동작·종료 코드·기록·`--json` 형식과, 모든 생성 시스템에 공통인 API(§7)의 기준 |
| 구현 위치 | `sf/cli/`. 명령 해석·출력·조립만 맡고 업무 규칙은 각 컨텍스트의 services에 둔다(아키텍처 §3.2, §8) |

공장은 웹 서버가 아니라 명령줄 도구이므로, 교안 05의 스웨거 단계(7단계)를 `sf` 명령 명세로 바꿉니다. 생성 시스템의 API는 프로젝트마다 `docs/7-swagger.json`으로 따로 쓰고, 이 문서는 모든 프로젝트에 공통인 API만 견본으로 둡니다(§7).

## 1. 명령 공통 규칙

### 1.1 종료 코드

| 코드 | 뜻 | 예 |
| --- | --- | --- |
| 0 | 통과 | 관문 통과, 승인 기록됨 |
| 1 | 실패 | 규칙 위반, 관문 실패 |
| 2 | 사람 판단 필요 | 재시도 상한 초과, 라이선스 불명 |
| 3 | 사용 오류 (앞 단계 미완 포함) | 잘못된 인자, 저장소 밖에서 실행, DB 버전 불일치, 앞 단계 미승인, 모델 서버 없음 |

종료 코드의 뜻은 PRD NFR-15, 와이어프레임 §3.1과 같습니다. 2는 사람이 내용을 보고 결정해야 하는 경우, 3은 조건을 갖추고 다시 실행하면 되는 경우입니다.

### 1.2 화면 출력 규칙 (와이어프레임 §3.1)

- 첫 줄은 명령 이름, 프로젝트 이름, 실행 ID(RUN-yyyymmdd-n)다.
- 판정은 `[통과]` `[실패]` `[주의]` `[대기]` 네 가지만 쓴다. 색은 덧붙이는 표시이고, 색이 없어도 뜻이 통한다.
- 실패 항목은 파일 경로와 줄 번호, 규칙 ID, 한 줄 설명으로 쓴다.
- 실패 출력은 기본으로 첫 5개만 보이고, `--verbose`면 전부 보인다(AC-06.5). 전체는 항상 `.sf/runs/<RUN-ID>/`에 파일로 남는다(아키텍처 §6).
- 마지막 줄은 항상 `다음: <실행할 명령>` 한 줄이다. 할 일이 없으면 `다음: 없음`.

### 1.3 모든 명령에 공통인 옵션

| 옵션 | 뜻 |
| --- | --- |
| `--json` | 화면 출력과 같은 내용을 §6 스키마의 JSON 한 개로 표준 출력에 낸다. 진행 표시는 내지 않는다 |
| `--verbose` | 생략한 항목과 도구 원문 출력을 모두 보인다 |
| `--project <경로>` | 대상 프로젝트. 없으면 현재 폴더에서 위로 올라가며 `sf.toml`을 찾는다 |
| `--no-color` | 색 없이 출력. `NO_COLOR` 환경 변수도 같은 효과 |

설정은 `sf.toml`, 환경 변수 `SF_*`, 명령 옵션 순으로 덮어씁니다. 비밀값은 어디에도 넣지 않습니다. GitHub 인증은 gh CLI가 맡습니다.

## 2. 명령 목록

명령은 17개이고, Windows 빌드 PC에서만 도는 `build.ps1`이 하나 더 있습니다. 실행 순서는 와이어프레임 §2의 명령 흐름을 따릅니다.

| 명령 | 하는 일 | 모델 사용 | 기능 | 화면 | 릴리스 |
| --- | --- | --- | --- | --- | --- |
| `sf new <이름>` | 프로젝트·문서 템플릿·저장소 생성 | 아니오 | F-01 | WF-F01 | v0.1 |
| `sf draft <문서>` | 문서 초안과 질문 목록 | 예 | F-02 | 공통 규칙 | v1.0 |
| `sf check` | 명세 ID·참조 점검 | 아니오 | F-04 | WF-F02 | v0.1 |
| `sf review <문서>` | 5개 기준 평가 | 예(리뷰 모델) | F-03 | WF-F03 | v0.1 |
| `sf approve <단계>` | 문서 8종·backend·final 승인 | 아니오 | F-09 | WF-F07 | v0.1 / final은 v0.2 |
| `sf plan` | 실행계획 → GitHub 이슈 | 아니오 | F-05 | 공통 규칙 | v0.1 |
| `sf sync` | GitHub와 공장 DB 맞추기 | 아니오 | F-05 | 공통 규칙 | v0.1 |
| `sf stamp <앱>` | 명세에서 업무 앱을 찍고 규칙 빈칸 채우기 | 빈칸만 | F-06, F-08 | 공통 규칙 | v1.0 |
| `sf run [번호]` | 이슈 실행 루프 | 예 | F-06, F-07 | WF-F04 | v0.1 |
| `sf gate backend` | 백엔드 마감 관문 | 검토 의견만 | F-07, F-08, F-13 | 공통 규칙 | v0.1 |
| `sf gate e2e` | 화면 E2E와 네트워크 차단 실행 관문 | 아니오 | F-07, F-09 | 공통 규칙 | v0.2 |
| `sf status [번호]` | 진행 현황, 번호를 주면 이슈 상세 | 아니오 | F-14 | WF-F05, WF-F06 | v0.1 기본, 상세는 v1.0 |
| `sf impact <ID>` | 변경 영향 범위 | 아니오 | F-18 | WF-F10 | v1.0 |
| `sf build-kit` | USB 빌드 묶음과 SBOM | 아니오 | F-15 | 공통 규칙 | v0.2 |
| `build.ps1` | Windows 오프라인 빌드·시험·반입 묶음 | 아니오 | F-15, F-17 | WF-F08 | v0.2 |
| `sf evidence` | 증거 묶음과 요약 보고서 | 아니오 | F-10 | WF-F09 | v0.2 |
| `sf replay <릴리스>` | 검증 관문 재현 | 아니오 | F-11 | 공통 규칙 | v1.0 |
| `sf bench` | 모델·프롬프트 비교 | 예 | F-12 | 공통 규칙 | v0.1 |

F-13(목 서버·통합 가이드)은 따로 명령을 두지 않습니다. `sf gate backend`가 통과하면 통합 가이드를 만들고, 목 서버는 `sf run`이 `fe` 이슈에서 띄웁니다.

## 3. 명세 명령

명세 명령은 문서 8종을 만들고 점검·평가·승인합니다. `sf check`는 AI 없이 돌고, 같은 입력이면 항상 같은 결과를 냅니다(AC-04.3).

| 명령 | 인자·옵션 | 동작 | 종료 코드 | 남는 기록 |
| --- | --- | --- | --- | --- |
| `sf new <이름>` | `--dir <경로>`, `--no-github`(로컬만) | 문서 8종 템플릿, AGENTS.md 3개, `.importlinter`, 프로젝트 뼈대(아키텍처 §7.2), `sf.toml`, 비공개 GitHub 저장소를 만든다 | 0 생성, 3 이름 중복·폴더 비어 있지 않음 | `spec_package`, 문서별 `spec_document`(`draft`) |
| `sf draft <문서>` | 문서 = domain·prd·scenario·wireframe·architecture·erd·swagger·plan, `--notes <파일>` | 앞 단계 문서와 메모로 초안을 쓰고 빠진 정보를 질문 목록으로 낸다. 앞 단계가 승인되지 않았으면 멈춘다 | 0 초안 작성, 3 앞 단계 미승인 | `spec_document` 새 버전, `docs/questions/<문서>.md` |
| `sf check` | `--doc <문서>`(하나만) | 점검 규칙 R-01~R-09로 ID 누락·중복·끊긴 참조·문서 간 불일치를 찾아 파일과 줄 번호로 보고한다 | 0 위반 없음, 1 위반 있음 | `spec_check`, `spec_item`·`trace_link` 갱신 |
| `sf review <문서>` | `--model <이름>`(기본: 리뷰 모델) | 작성 모델과 다른 모델이 5개 기준 점수와 지적(문서 위치, 고칠 방향)을 낸다. `sf check`가 실패한 문서는 평가하지 않는다 | 0 평가 완료, 1 check 실패, 3 모델 서버 없음 | `review`, `docs/reviews/<문서>-<버전>.md` |
| `sf approve <문서>` | `--reject`, `--comment <문장>` | 최신 평가의 지적마다 반영함·반영 안 함·건너뜀을 대화형으로 묻고, 끝나면 승인을 기록한다. 사유 없는 반려·건너뜀은 받지 않는다(BR-15) | 0 승인·반려 기록, 3 평가 없음·사유 누락 | `approval`(stage=문서, target_kind=document, 문서 해시), `approval_finding` |

**문서 순서 규칙.** 문서는 도메인정의서 → PRD → 사용자 시나리오 → 와이어프레임 → 아키텍처 → ERD → 스웨거(공장은 이 문서) → 실행계획 순서로 승인합니다(기획서 D-11). 앞 문서가 바뀌어 그 승인이 무효가 되면(BR-14), 뒤 문서의 승인은 바로 무효가 되지 않고 상태가 "재확인 필요"(`needs_recheck`)로 바뀌어 `[주의]`로 표시됩니다. 다시 볼지는 `sf impact`로 판단합니다.

**출력 예 (sf check, 위반 있음)**

```text
sf check · edu-record · RUN-20270120-1
[실패] 명세 점검 — 위반 3건 (문서 8종, 항목 142개)
  docs/2-PRD.md:88  R-01 edu:FR-12가 참조하는 edu:BR-31이 도메인정의서에 없음
  docs/6-erd.md:41  R-01 edu:ENT-06이 두 번 정의됨 (줄 41, 줄 97)
  docs/8-plan.md:120  R-08 edu:T-19에 관련 ID 없음
다음: 고친 뒤 sf check
```

## 4. 이슈·실행 명령

이슈·실행 명령은 실행계획을 이슈로 바꾸고 에이전트를 돌린 뒤 관문으로 판정합니다. 판정은 도구 결과만으로 하고, 에이전트의 보고는 넣지 않습니다(AC-07.3, BR-11).

| 명령 | 인자·옵션 | 동작 | 종료 코드 | 남는 기록 |
| --- | --- | --- | --- | --- |
| `sf plan` | `--dry-run`(만들 이슈만 보기), `--from-impact <ID>` | 승인된 `8-plan.md`의 T-xx를 GitHub 이슈로 만든다. 명세 점검을 통과한 패키지에서만 돈다(BR-05). 이미 있는 이슈는 새로 만들지 않고, 아직 대기 중이면 제목·영역·선행 작업만 고친 계획에 맞춘다. `--from-impact`는 영향 범위 후보만 이슈로 만든다(AC-18.3) | 0 완료, 3 실행계획 미승인·점검 미통과·GitHub 인증 없음 | `issue`, `issue_dependency` |
| `sf sync` | 없음 | GitHub의 이슈·PR 상태와 공장 DB를 맞춘다. 여러 번 돌려도 결과가 같다(AC-05.5) | 0 완료, 1 충돌(양쪽 상태가 다름, 목록 표시) | `issue.synced_at` |
| `sf stamp <앱>` | `<앱>`은 `backend/apps/` 아래의 앱 이름(영문 소문자·숫자·밑줄, `core` 제외), `--no-fill`(찍기만 하고 모델을 쓰지 않는다) | 도메인정의서·ERD·스웨거에서 모델·API·엑셀·화면 코드를 AI 없이 찍고 마이그레이션을 만든다. 정형 코드로 옮길 수 없는 업무 규칙은 `rules.py`의 빈칸으로 두고 로컬 모델이 하나씩 채운다. 빈칸이 다 차면 PRD §7.2 검사 1·3·4·5·6·12를 돌린다. 이슈·브랜치·PR은 만들지 않는다. 아래 업무 앱 찍기 규칙 | 0 통과(`--no-fill`이면 찍기 완료), 1 검사 실패·읽을 수 없는 명세·채우기 전부터 떨어지는 검사, 2 빈칸이 남음(사람 필요), 3 선행 조건 미충족·모델 서버 없음 | `.sf/runs/<RUN-ID>/stamp/`(`slots.jsonl` 빈칸별 시도와 떨어진 까닭, `review.md` 채운 규칙 검토표, 검사 원문). 공장 DB에는 쓰지 않는다 |
| `sf run [번호]` | 번호 없으면 준비된 다음 이슈, `--human --minutes <분>`(사람이 고친 커밋을 관문에, AC-06.6. 고친 시간은 필수), `--max-retry <n>`(기본 3, BR-10) | `feature-<번호>` 브랜치 → 관련 문서 부분 추출 → 계획 → 테스트 작성 → 구현 → 이슈 관문(PRD §7.2 검사 1~15) → PR. 실패하면 실패 출력을 붙여 재시도한다. 테스트는 커밋하기 전에 걸러, 명세에 없는 주소·필드나 자리표시 테스트가 있으면 그 시도를 실패로 세고 까닭(`rejected-tests.txt`)을 붙여 다시 쓰게 한다. 테스트 단계에서 쓴 구현과 "사람 필요"로 끝날 때 남은 파일은 지우지 않고 git stash에 옮긴 뒤 이름과 목록을 보인다. 다른 브랜치에 커밋하지 않은 파일이 있으면 시작하지 않는다. 하위 프로세스는 64개까지이고 넘으면 모두 멈춘다. `fe` 이슈는 backend 승인이 유효해야 시작하고, 문서는 와이어프레임의 해당 절과 통합 가이드만 넘긴다. 실행계획의 `작업:` 줄(다룰 파일·주소)은 모든 이슈에 넘긴다 | 0 PR 생성, 1 관문 실패(재시도 남음), 2 상한 초과(사람 필요), 3 backend 승인 없음·커밋하지 않은 파일 있음 | `run`(kind=run), `attempt`, `gate_result`(gate=issue), `check_result`, `.sf/runs/<RUN-ID>/<이슈>/attempt-<n>/` |
| `sf gate backend` | `--skip-review`(검토 모델 의견 생략) | 백엔드 마감 관문: PRD §7.2 검사 1(전체 API 테스트), 5(구조 규칙), 7·8(보안), 10(라이선스), 12(문서 동기화), 14(엑셀 왕복). 검토 모델의 SOLID·OWASP 의견은 코드를 파일 묶음으로 나눠 차례로 묻고 합치며, 판정에 넣지 않고 backend 수동 확인 목록에 넣는다(AC-09.7). 일부만 검토했으면 검토하지 않은 파일과 까닭을 화면과 기록(`review.md`·`review.json`)에 남긴다. 통과하면 통합 가이드를 만든다 | 0 통과, 1 실패, 2 라이선스 불명 | `run`(kind=gate), `gate_result`(gate=backend), `check_result`, `docs/frontend-integration.md` |
| `sf gate e2e` | 없음(공통 옵션만) | 화면 E2E 관문: PRD §7.2 검사 16(E2E)과 검사 15의 실행 부분(네트워크 차단 실행). 대상은 지금 HEAD 커밋이고, 커밋하지 않은 변경이 있으면 거부한다(판정을 커밋에 묶어 `sf approve final`이 쓴다, AC-09.4). E2E 파이썬으로 `python -m pytest -q -p no:cacheprovider e2e`를 프로젝트 루트에서 돌린다. 시간 제한·하위 프로세스 제한은 `sf run`의 관문과 같다. 앱 서버와 브라우저 양쪽에서 127.0.0.1 밖 연결을 막고 막은 시도를 기록한다(아래 환경 변수 계약). 스크린샷은 `.sf/runs/<RUN-ID>/e2e/screenshots/`로 복사해 보관한다 | 0 통과, 1 실패, 3 선행 조건 미충족(`e2e/` 없음, E2E 파이썬 없음, 커밋하지 않은 변경 있음) | `run`(kind=gate), `gate_result`(gate=e2e, 커밋 해시), `check_result` 2개(검사 15 실행, 검사 16), `.sf/runs/<RUN-ID>/e2e/`(pytest 출력, `net-blocked.log`, 스크린샷) |
| `sf status [번호]` | `--since <날짜>`, `--time`(이슈별 에이전트·사람 시간 표) | 번호 없으면 실행계획 체크박스·문서 승인·이슈 상태·최근 관문을 한 화면에. 번호가 있으면 시도별 프롬프트·응답·실패 출력 위치 | 0 항상(읽기 전용). 없는 이슈 번호는 3(사용 오류) | 없음(읽기만). 완료 이슈는 `8-plan.md` 체크박스에 반영(AC-14.1) |
| `sf impact <ID>` | `--depth <n>` | 명세 항목 하나에서 추적 링크를 따라 닿는 항목·코드·테스트를 보여 주고 다시 할 작업을 후보로 낸다 | 0 완료, 3 없는 ID | 없음(후보는 `sf plan --from-impact`로 이슈화) |

**업무 앱 찍기 규칙 (`sf stamp`).**

- **선행 조건(종료 3):** 명세 세 가지(`1-domain-definition.md`, `6-erd.md`, `7-swagger.json`)와 `backend/.venv`의 도구(python·ruff·mypy·pytest)가 있어야 한다. 같은 이름의 앱이 있는데 공장이 찍은 것이 아니면 거절한다.
- **손으로 고친 것 보호:** 찍은 결과가 커밋하지 않은 수정과 다르면 원래 파일로 되돌리고 멈춘다(종료 3). 커밋한 수정은 덮어쓰며 git에서 되찾는다. `rules.py`에 채운 본문은 이름이 같은 빈칸으로 옮긴다.
- **합격 시험이 먼저다:** 시험은 `backend/apps/<앱>/tests/`에 사람이 미리 둔다. 떨어지는 시험이 없는 빈칸은 맞는지 가릴 수 없으므로 모델에 맡기지 않고 남긴다.
- **공장이 더하는 시험:** 사람이 빠뜨리기 쉬운 경우를 `tests/test_stamped_rules.py`에 함께 찍는다. 수정할 수 있는 자료의 빈칸 규칙마다 하나다. 상태 규칙은 새로 등록하면 막히는 값을 수정(옮기기·되살리기)으로도 만들 수 없는지, 행동 규칙(문장에 등록·바꾸기·옮기기 같은 말이 있는 규칙)은 규칙에 나오지 않는 글만 고칠 때 막지 않는지 본다. 규칙이 옳은지는 사람이 쓴 합격 시험이 가리며, 이 시험은 그것을 대신하지 않는다. 다시 찍으면 덮어쓴다.
- **채우기:** 빈칸마다 답을 최대 4번 받는다. 형식·타입 검사와 그 빈칸 몫의 시험을 통과하고 되던 시험을 깨지 않은 답만 남긴다(BR-11). 모델 서버가 멈추면 채운 데까지 두고, 다시 실행하면 이어서 한다.
- **채운 규칙 검토:** 시험을 통과한 답도 틀릴 수 있으므로, 지금까지 채운 빈칸마다 규칙 문장과 답을 나란히 적은 `review.md`를 남긴다. 바꿀 값(`changes`)을 보지 않고 바꾸기 전 값만 읽는 답은 `[주의]`로 알리고 검토표 앞에 둔다. 짐작이므로 답을 물리지 않고 종료 코드도 바꾸지 않는다. `[주의]`가 없다고 맞다는 뜻은 아니다.
- **모델:** `sf.toml` `[models]`의 `stamp`·`stamp_server`·`stamp_url`, 환경 변수 `SF_STAMP_URL`. 기본값은 문서 평가와 같은 서버(8082)다. localhost 주소만 받는다(NFR-03).
- **승인:** 승인되지 않은 명세로도 찍지만 `[주의]`로 문서 이름을 보인다. 납품 쪽 관문(`sf approve backend`·`final`, `sf build-kit`)의 조건은 그대로다.
- 진행은 표준 오류로 보인다. `--json`이면 내지 않는다.

**backend 승인 확인 규칙.** `sf run`은 이슈를 고르기 전에, `sf sync`는 병합을 반영한 뒤에 backend 승인을 확인합니다. 승인한 커밋 뒤로 기본 브랜치에서 화면용 파일(도메인정의서 §4.3) 말고 다른 백엔드 파일이 바뀌었으면 승인을 무효로 하고(BR-14), 원인 파일과 다음 할 일(`sf gate backend` → `sf approve backend`)을 보입니다. 승인한 커밋을 찾을 수 없을 때도 무효로 봅니다.

**E2E 관문 선행 조건.** 아래가 없으면 `sf gate e2e`는 돌지 않고 종료 3으로 까닭과 다음 할 일을 보입니다.

- `e2e/` 폴더와 `e2e/conftest.py`가 있다(프로젝트 템플릿, 아키텍처 §7.2).
- E2E 파이썬을 찾을 수 있고, 그 파이썬에서 `import playwright, pytest`가 된다. 공통 설정 규칙(§1.3, 뒤가 앞을 덮는다)대로 환경 변수 `SF_E2E_PYTHON`이 있으면 그것을, 없으면 `sf.toml`의 `[e2e] python`(상대 경로는 프로젝트 기준)을, 둘 다 없으면 기본값 `e2e/.venv/bin/python`을 쓴다.
- 작업 폴더에 커밋하지 않은 변경이 없다.

**E2E 관문 환경 변수 계약 (공장 → 프로젝트 E2E).** 공장은 pytest를 띄울 때 아래 환경을 넘기고, 프로젝트 E2E는 이 환경을 앱 서버 프로세스에 그대로 물려준다.

| 변수 | 값 | 누가 쓰는가 |
| --- | --- | --- |
| `SF_NET_LOG` | `.sf/runs/<RUN-ID>/e2e/net-blocked.log` | 막은 외부 연결 시도를 한 줄씩 적는다. 앱 서버 가드는 `server <대상>`, 브라우저 차단은 `browser <URL>` |
| `PYTHONPATH` | 앞에 공장이 만든 가드 폴더(`sitecustomize.py`)를 붙인다 | 이 환경을 물려받은 파이썬 프로세스(E2E conftest가 띄우는 runserver·패키지)에서 127.0.0.1·::1·localhost 밖으로의 `socket.connect`·`create_connection`·외부 이름 `getaddrinfo`를 `OSError`로 막는다 |

브라우저 쪽 차단은 프로젝트 `e2e/conftest.py`가 맡습니다. 127.0.0.1 밖 요청을 끊고, `SF_NET_LOG`가 있으면 막은 URL을 적습니다. 두 가지 모두 관리자 권한 없이 돌고, OS 수준 차단은 아닙니다. 파이썬 밖 하위 프로그램의 연결은 잡지 못하므로 Windows 패키지 실행 시험(PRD §7.2 검사 17)이 보완합니다.

**E2E 관문 판정 규칙.** 판정은 도구 결과만으로 합니다(BR-11). `check_result`의 `output_path`는 pytest 출력과 `net-blocked.log`를 가리킵니다.

| 검사 | check_name | 통과 조건 | 실패 조건 | metric 예 |
| --- | --- | --- | --- | --- |
| 16 | `E2E` | pytest 전부 통과, 모든 SC에 E2E 테스트가 있음, 이번 실행의 스크린샷이 있음 | 테스트 실패. `docs/3-user-scenario.md`의 `SC-xx` 가운데 E2E 테스트가 없는 것(파일 이름 `test_scNN*.py`, 또는 테스트 이름·docstring에 `SC-NN`). `e2e/screenshots/`에 이번 실행 결과가 없음. 시나리오 문서에 SC가 하나도 없음 | `SC 3개·테스트 4개 통과` |
| 15 | `외부 연결 금지(실행)` | `SF_NET_LOG`가 비어 있음 | 한 줄이라도 있음 | `외부 연결 시도 0건` |

검사 15의 정적 부분(외부 주소 참조 0)은 지금처럼 이슈 관문이 check_name `외부 연결 금지`로 판정합니다. 같은 검사 번호의 정적·실행 판정은 check_name과 gate(issue·e2e)로 구분합니다.

**출력 예 (sf gate e2e, 차단 1건)**

```text
sf gate e2e · edu-record · RUN-20270203-2
[통과] 16 E2E — SC 3개·테스트 4개 통과 (커밋 3f2a9c1)
[실패] 15 외부 연결 금지(실행) — 외부 연결 시도 1건
  browser http://203.0.113.10/fonts/a.woff2
  출력: .sf/runs/RUN-20270203-2/e2e/net-blocked.log
다음: 고친 뒤 sf gate e2e
```

**재시도 횟수 규칙.** 모델 서버가 죽거나 장비가 꺼져 끊긴 시도는 `attempt.counted = 0`으로 남고 횟수에 들어가지 않습니다(BR-10, AC-07.1). `sf run`을 다시 실행하면 그 단계부터 이어서 합니다.

**출력 예 (sf run, 상한 초과)**

```text
sf run 42 · edu-record · RUN-20270120-3
[실패] #42 엑셀 오류 목록 내려받기 — 시도 3/3
  관문: 1 테스트 [통과]  2 커버리지 [실패 76%]  4 타입 [통과]  5 구조 규칙 [통과]
  실패 출력: .sf/runs/RUN-20270120-3/42/attempt-3/coverage.txt
[대기] #42 상태를 '사람 필요'로 바꿈
다음: sf status 42
```

## 5. 납품 명령

납품 명령은 최종 승인 뒤에만 돕니다. 순서는 final 승인 → 빌드 묶음(맥북) → USB → 빌드·반입 묶음(Windows) → USB → 증거 묶음(맥북)입니다(PRD FS-1, F-15).

| 명령 | 인자·옵션 | 동작 | 종료 코드 | 남는 기록 |
| --- | --- | --- | --- | --- |
| `sf approve backend` / `sf approve final` | `--reject`, `--comment` | 단계별 수동 확인 목록을 대화형으로 묻는다. final은 유효한 backend 승인과 대상 커밋(HEAD)의 마지막 `sf gate e2e` 통과가 있고 커밋하지 않은 변경(`.sf/` 제외)이 없어야 하며, 모자라면 묻지 않고 모자란 것을 모두 보인다(AC-09.4, BR-16). final 확인 항목은 고정 6개다(와이어프레임 §6.1). 건너뜀 항목은 의견이 필수이고(BR-16), 실패 항목은 새 이슈가 된다(AC-09.6) | 0 기록, 3 선행 조건 미충족 | `approval`(stage=backend·final, target_kind=commit, 커밋 해시), `approval_check_item` |
| `sf build-kit` | `--out <경로>`(기본 `<프로젝트>/build-kit/<RUN-ID>`), `--version <x.y.z>` | final 승인이 유효한 HEAD 커밋에서(BR-17) 소스, Windows wheel 모음(실행·빌드·관문 도구), 해시 고정 `requirements.lock.txt`, Python 설치 파일, `build.ps1`, `sbom.json`, 반입 묶음 재료 `release/`(고지 파일, 라이선스 전문, 설명서, 묶음 시점 증거 요약, F-17), SHA256SUMS를 만든다(아래 배치). wheel과 Python 설치 파일은 공장 캐시를 거쳐 내려받는다. 받은 runtime wheel이 `packaging/notices.json`에 모두 있는지 검사하고(아래 고지 목록 검사), wheel·화면 자원·글꼴·생성 코드의 라이선스를 판정한다(BR-28, 아래 판정 규칙). 멈추면 묶음 폴더를 지우고 판정표만 기록 폴더에 남긴다 | 0 생성, 1 금지 라이선스, 2 불명 라이선스·승인 없는 조건부 라이선스, 3 선행 조건 미충족(final 승인 없음, 커밋하지 않은 변경, `[build] python`·버전·요구 파일 없음, `==` 고정이 아닌 요구 줄, 빠진 간접 의존성, 고지 목록에 빠진 항목)·내려받기 실패 | `run`(kind=build). 통과하면 한 트랜잭션으로 `release`(`kit_created`), `build_kit`, `sbom_component`. `.sf/runs/<RUN-ID>/build-kit/`(pip 출력, `sbom.json`) |
| `build.ps1` (Windows) | `-Kit <묶음 폴더>`, `-Memo "<빌드 PC 메모>"`, `-Out <폴더>`, 저장소 방식의 `-Python`, 시험용 `-Only Integrity` (아래 Windows 빌드) | 무결성(SHA256SUMS, BR-18) → Python 설치 → 오프라인 설치(`--no-index --require-hashes`, AC-15.1) → 관문 재실행(검사 1~15 중 이 PC에서 도는 것) → PyInstaller one-folder 빌드 → 패키지 실행 시험(검사 17, 네트워크 차단) → 결과(패키지, 패키지 해시 목록, `build-result.json`) → 반입 묶음(실행 패키지, 설명서, 고지 파일, 증거 요약, 파일별 해시 목록, F-17). 실패하면 그 단계에서 멈춘다 | 0 성공, 1 단계 실패(멈춘 단계 표시), 3 사용 오류(묶음 폴더 없음, 모르는 `-Only` 값) | 빌드 PC의 `<Out>\`(기본 `<묶음>\out\`), 반입 묶음은 `<Out>\bundle\<프로젝트>-<버전>-win64\`. `build-result.json`은 멈춰도 남는다. 맥북으로 가져와 `sf evidence --import`가 공장 DB에 넣는다 |
| `sf evidence` | `--import <build-result.json>`, `--previous <릴리스>` | 두 단계다. **가져오기(`--import`, T-27·T-28):** 빌드 결과 파일의 형식을 검사하고 묶음 해시를 공장 DB의 `build_kit`과 맞춘 뒤(BR-19) 관문 결과와 릴리스 상태를 기록한다. 통과 결과면 반입 묶음(`release_bundle`)도 기록한다(T-28, 아래 빌드 결과 가져오기). **증거 묶음(T-29):** 추적표, 관문 결과, 승인 기록, SBOM, 패키지 해시를 한 폴더와 한국어 요약 보고서(HTML 한 파일)로 묶는다. 이전 릴리스가 있으면 차이를 넣는다. 아래 증거 묶음 | 가져오기: 0 기록(빌드 통과), 1 기록(빌드 실패 결과)·거부(해시 불일치, 저장소 방식 결과, 다른 프로젝트, 커밋 불일치, 통과 결과를 이미 가져옴), 3 파일 없음·JSON 아님·schema 다름·필드 형식 오류(통과 결과인데 반입 묶음 없음 포함). 증거 묶음: 0 생성, 1 추적 끊김(통과한 시험에 닿지 않는 FR)·해시 불일치·릴리스 커밋의 시험 실패, 3 선행 조건 미충족. `--import`와 `--previous`를 함께 주면 3 | 가져오기: `run`(kind=build), `build_result`, `gate_result`(gate=build), `check_result`, `release`(`ready`·`build_failed`), 통과 결과면 `release_bundle`, `.sf/runs/<RUN-ID>/build/build-result.json`. 증거 묶음: `evidence_pack`, `evidence/<RUN-ID>/`(릴리스 상태는 바꾸지 않음) |
| `sf replay <릴리스>` | `--gate <issue·backend·e2e·build>` | 납품 커밋을 깨끗한 작업 폴더에 꺼내 검증 관문을 다시 돌리고 납품 당시 판정과 비교한다 | 0 동일, 1 차이 있음(항목별 보고)·증거 묶음이 바뀜, 3 선행 조건 미충족(아래 재현 실행) | `run`(kind=replay), `.sf/runs/<RUN-ID>/replay/`(검사 원문) |
| `sf bench` | `--models <a,b>`, `--prompts <폴더>`, `--suite <이름>` | 기준 명세 3종을 조합별로 돌려 통과율·재시도·소요 시간·최대 메모리를 표로 낸다. 정답 테스트는 에이전트에게 보이지 않는다(AC-12.2) | 0 완료, 3 모델 서버 없음 | `run`(kind=bench), `bench/results/<날짜>.md` |

**빌드 묶음 선행 조건.** 아래가 하나라도 모자라면 `sf build-kit`은 아무것도 만들지 않고 종료 3으로 모자란 것을 모두 보입니다.

- 대상은 지금 HEAD 커밋이고, 작업 폴더에 커밋하지 않은 변경이 없다(`.sf/`, `build-kit/` 제외).
- HEAD 커밋에 유효한 final 승인이 있다: stage=final, decision=approved, 무효 표시(`invalidated_at`) 없음, 대상 해시 = HEAD 해시, 그리고 그 커밋에 대한 마지막 final 결정이 승인이다(BR-17). 없으면 다음 할 일은 `sf gate e2e` 뒤 `sf approve final`이다.
- `sf.toml`의 `[build] python`이 정확한 `x.y.z` 꼴이다(예: `"3.15.1"`, 템플릿 기본은 3.15 계열). Windows wheel의 대상 Python과 설치 파일 버전이 이것으로 정해진다(PRD NFR-12).
- 릴리스 버전이 있다: `--version x.y.z`, 없으면 `sf.toml`의 `[project] version`.
- 요구 파일이 있다: `backend/requirements/base.txt`, `backend/requirements/dev.txt`, `packaging/requirements-build.txt`, `e2e/requirements.txt`(패키지 실행 시험 검사 17의 Playwright, T-27), `packaging/build.ps1`, `packaging/docs/README.txt`(설치·사용 설명서 원본, T-28), `license-allowlist.toml`, `packaging/notices.json`(고지 목록. 화면 자원·글꼴과 runtime wheel, 깨져 있어도 3).

**빌드 묶음 배치 (PRD §7.1).** 기본 위치는 프로젝트 안 `build-kit/<RUN-ID>/`이고 git으로 추적하지 않습니다.

```text
build-kit/<RUN-ID>/
  src/                       HEAD의 추적 파일 (git archive HEAD를 푼 것)
  wheelhouse/                win_amd64·cp<xy> wheel 전부 (base.txt + dev.txt + requirements-build.txt + e2e/requirements.txt)
  requirements.lock.txt      wheel마다 `이름==버전 --hash=sha256:<해시>` (pip --require-hashes용, BR-18)
  python-<x.y.z>-amd64.exe   Windows용 Python 설치 파일
  build.ps1                  src/packaging/build.ps1 복사본
  sbom.json                  구성별 name·version·license·metadata_license·source·use·verdict·approved_by
  release/                   반입 묶음 재료 (F-17, T-28. 아래 release/ 폴더)
    THIRD_PARTY_NOTICES.txt  오픈소스 고지 (packaging/notices.json에서 만듦)
    licenses/                항목마다 `<name>-<version>.txt` (라이선스 전문)
    README.txt               설치·사용 설명서 (packaging/docs/README.txt의 자리표시자를 채운 것)
    evidence-summary.json    묶음 시점 증거 요약 (`sf.kit-summary.v1`)
  SHA256SUMS                 위 모든 파일(자기 자신 제외, release/ 포함)의 `<sha256>  <상대 경로>` (슬래시 경로, 경로순 정렬)
```

`build_kit.sha256`은 SHA256SUMS 파일의 해시입니다. `build.ps1 -Kit`의 무결성 확인·오프라인 설치는 T-27이 맡습니다(아래 Windows 빌드). 묶음의 `src/e2e/`에 패키지 실행 시험이 쓰는 E2E 테스트가 들어 있습니다.

**release/ 폴더 (F-17, T-28).** 반입 묶음의 재료입니다. 맥북에서 공장이 만들고 SHA256SUMS에 들어가므로 Windows의 무결성 단계가 함께 확인합니다. `build.ps1`의 8단계가 이 폴더의 파일을 반입 묶음에 복사합니다(아래 Windows 빌드). 파일 이름은 ASCII로 하고(PowerShell 5.1과 USB 파일 시스템), `.txt` 파일은 메모장에서 바로 열리도록 UTF-8(BOM)으로 씁니다. 고지 파일과 앱의 정보 화면(API-C02, WF-S06)은 같은 원본 `packaging/notices.json`을 씁니다.

| 파일 | 내용 |
| --- | --- |
| `THIRD_PARTY_NOTICES.txt` | 머리(`<프로젝트> <버전> 오픈소스 고지`, 커밋, 항목 수) → `notices.json` 순서대로 `이름 버전 라이선스` 목록 → 항목마다 구분선, `이름 버전 (라이선스)`, 라이선스 전문 |
| `licenses/<name>-<version>.txt` | 항목마다 하나. 라이선스 전문. 파일 이름에 못 쓰는 글자는 `_`로 바꾼다 |
| `README.txt` | 설치·사용 설명서. `packaging/docs/README.txt`의 자리표시자 `@PROJECT@`·`@VERSION@`·`@COMMIT@`(커밋 해시 전체)·`@PYTHON@`을 채운다. 모르는 `@...@`는 그대로 둔다. 묶음 해시는 자기 자신을 가리키게 되므로 넣지 않는다 |
| `evidence-summary.json` | 묶음 시점 증거 요약(`sf.kit-summary.v1`, 아래 표). `build.ps1`이 Windows 빌드 결과를 붙여 `EVIDENCE-SUMMARY.txt` 한 장으로 만든다. 완전한 증거 묶음(추적표·시험 결과)은 맥북에서 `sf evidence`가 따로 만든다(T-29) |

| `evidence-summary.json` 필드 | 뜻 |
| --- | --- |
| `schema` | `"sf.kit-summary.v1"` |
| `project`, `version`, `commit`, `python` | 프로젝트 이름, 릴리스 버전, 대상 커밋 해시, 대상 Python(x.y.z) |
| `created_at` | 만든 시각(ISO 8601, 시간대 포함) |
| `approvals` | backend·final의 유효한 승인마다 `stage`, `approver`, `decided_at`, `commit`. final은 선행 조건 검사가 고른 승인이고 backend는 그 final이 가리키는 승인이다 |
| `gates` | 대상 커밋에서 쓰인 backend 관문과 e2e 관문의 마지막 통과마다 `gate`, `run`, `commit`, `finished_at`, `checks`(검사별 번호·이름·판정, 있으면) |
| `licenses` | `summary`(허용·조건부·금지·불명 수)와 승인된 예외 목록(`name`, `license`, `approved_by`, `approved_on`) |

출처는 공장 DB입니다.

**내려받기와 캐시.** Windows wheel과 Python 설치 파일은 공장 맥북이 PyPI·python.org에서 내려받아 공장 캐시에 두고, 다음부터는 캐시를 씁니다(PRD A-05). 캐시 폴더는 기본 `~/.cache/specfactory/`이고 환경 변수 `SF_CACHE_DIR`로 바꿉니다.

- 요구 파일 거르기: pip는 환경 표지(`; sys_platform == "win32"` 등)를 대상이 아니라 맥북 기준으로 평가하므로, 공장이 요구 파일 네 개를 `-r`을 따라 읽어(상대 경로는 그 파일 기준, 중복 제거, 주석·빈 줄 무시) 표지를 Windows 대상 환경으로 직접 평가한다. 대상 환경은 sys_platform `win32`, platform_system `Windows`, os_name `nt`, platform_machine `AMD64`, implementation_name `cpython`, platform_python_implementation `CPython`, python_version `x.y`, python_full_version `x.y.z`, extra `""`다. 각 줄은 `이름==버전[; 표지]`이어야 하고, `==` 정확 고정이 아닌 줄(BR-18 해시 고정의 전제)과 모르는 표지 변수·문법은 종료 3이다. 거른 목록(`이름==버전`)은 기록 폴더에 남는다.
- wheel: 거른 목록을 공장 파이썬의 `python -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version <x.y.z> --implementation cp --abi cp<xy> -r <거른 목록> -d <묶음>/wheelhouse --cache-dir <캐시>/pip`로 받는다. `--python-version`은 x.y.z 전체를 준다(x.y만 주면 x.y.0으로 보아 `!=x.y.0` 조건이 붙은 패키지를 못 찾는다). 바이너리 wheel이 없는 등 실패하면 종료 3으로 pip 출력의 마지막 줄들과 A-05 대처(순수 Python 대체재, 빌드 PC에서 한 번 만들어 보관)를 보인다. pip 출력은 기록 폴더에 남는다.
- 빠진 간접 의존성 검사: 받은 wheel마다 METADATA의 `Requires-Dist`를 같은 대상 환경(extra `""`)으로 평가해, 필요한 이름(소문자, `_`·`.` → `-`로 정규화)이 wheelhouse에 없으면 종료 3(`고정되지 않은 간접 의존성: …`)이다. 버전 범위는 보지 않는다. `pip`는 `python -m venv`가 늘 넣으므로 있는 것으로 본다(시범 실측: pip_api가 조건 없이 pip를 요구). sf run 의 커밋은 `.sf/`와 함께 `build-kit/`도 넣지 않는다.
- Python 설치 파일: `<캐시>/python/python-<x.y.z>-amd64.exe`가 있으면 쓰고, 없으면 `https://www.python.org/ftp/python/<x.y.z>/python-<x.y.z>-amd64.exe`에서 받아 캐시에 둔 뒤 묶음에 복사한다. 받지 못하면 종료 3.

**고지 목록 검사 (F-17, AC-17.4).** wheel을 받은 뒤, 라이선스 판정 전에 `packaging/notices.json`을 검사합니다. 모든 항목에 `name`·`version`·`license` 문자열과 `text`(라이선스 전문, 빈 문자열이 아닌 문자열)가 있어야 하고, 쓰임 `runtime`인 wheel마다 정규화한 이름(소문자, `_`·`.` → `-`)과 버전이 같은 항목이 있어야 합니다. 빠지거나 버전이 다르면 종료 3으로 멈추고 묶음 폴더를 지웁니다. 빠진 항목은 `이름 버전` 목록으로 보이고, 마지막 줄은 `다음: packaging/notices.json 에 빠진 항목(name·version·license·text)을 더해 커밋한 뒤 sf build-kit`입니다.

**라이선스 판정 규칙 (BR-28, PRD NFR-08).** 묶음의 모든 구성을 판정해 `sbom.json`에 적습니다. 구성마다 쓰임(`use`)을 붙여 납품물에 들어가는 것(`runtime`, base.txt)과 도구(`build`, requirements-build.txt · `gate`, dev.txt와 e2e/requirements.txt)를 구분합니다. 요구 파일에 적힌 쓰임이 도구여도, 실행용 wheel이 `Requires-Dist`로(거쳐서라도, Windows 대상 환경 기준) 요구하는 것은 `runtime`으로 바로잡습니다. 판정은 GPL 하나만 쓰임에 따라 다르고(아래), 멈춤 규칙은 쓰임과 관계없이 같습니다. 쓰임은 `sbom.json`과 `--json`에만 있고 공장 DB에는 없습니다(ERD `sbom_component`).

| 구성 | source | 라이선스를 얻는 곳 |
| --- | --- | --- |
| wheel | `wheel` | wheel 안 `*.dist-info/METADATA`의 `License-Expression` → `License` → `Classifier: License ::` 순. `License`가 긴 전문(한 줄 80자 넘음 또는 여러 줄)이면 건너뛰고 분류자를 쓴다 |
| 화면 자원 | `static_asset` | `packaging/notices.json`의 wheel이 아닌 항목(`frontend/static/`의 htmx 등) |
| 글꼴 | `font` | 같은 목록의 글꼴 항목(OFL, 예: Pretendard) |
| 생성 코드 | `generated_code` | 프로젝트 자신 1행. 라이선스 "자체 코드", 판정 `allowed` |

- 라이선스 문자열은 허용 목록의 분류(`allowed` < `conditional` < `unknown` < `forbidden`)로 판정한다. SPDX 식은 `A OR B`면 가장 너그러운 쪽, `A AND B`면 가장 엄한 쪽, `X WITH <예외>`는 GPL 계열이면 `conditional`이다. 분류자가 여럿이면 OR·AND를 알 수 없으므로 가장 엄한 쪽으로 본다.
- 쓰임이 `build`·`gate`인 도구의 GPL은 `forbidden` 대신 `conditional`이다(사람 승인 필요). `runtime`이거나 쓰임을 모르는 구성의 GPL, 도구라도 AGPL·SSPL·비상업은 `forbidden`이다. 승인하는 사람은 그 도구의 GPL 부분이 실행 파일에 들어가지 않는지 확인하고 `reason`에 적는다. 이슈 관문의 검사 10은 쓰임을 모르므로 GPL을 그대로 금지한다.
- 예외가 판정을 대신한다: `license-allowlist.toml`의 `[[exception]]`에 `package`(pip 이름)가 같은 항목이 있으면 그 예외의 `license`(사람이 확인한 라이선스)로 다시 판정한다. 그 결과가 `forbidden`이면 그대로 금지, `allowed`면 통과, `conditional`이면 `approved_by`·`approved_on`이 모두 채워져 있어야 승인된 것으로 본다. 승인된 조건부도 판정은 `conditional` 그대로 두고 `approved_by`에 승인자를 적는다. `sbom.json`에는 예외로 다시 판정한 구성에 한해 메타데이터에서 얻은 원래 라이선스(`metadata_license`)와 판정에 쓴 라이선스(`license`, 공장 DB `sbom_component.license`와 같음)를 둘 다 남긴다. 예외 형식은 아키텍처 §6, PRD NFR-08.
- 결과: `forbidden`이 하나라도 있으면 종료 1. 아니면 `unknown`이 하나라도 있으면 종료 2. 아니면 승인 없는 `conditional`이 하나라도 있으면 종료 2. 셋 다 없으면 묶음을 만들고 종료 0.
- 종료 1·2면 묶음 폴더를 지워 부분 결과를 남기지 않고, 판정표는 `.sf/runs/<RUN-ID>/build-kit/sbom.json`에 남긴다. 공장 DB에는 `run`만 남는다. 종료 0이면 `release`(package, version, commit_sha, final_approval, status `kit_created`), `build_kit`(path, sha256, python_version, wheel_count), 구성마다 `sbom_component`를 한 트랜잭션으로 기록한다.

**출력 예 (sf build-kit, 승인 없는 조건부 1건)**

```text
sf build-kit · edu-record · RUN-20270210-1
[통과] 대상 커밋 3f2a9c1 · final 승인 2027-02-09 jason
[통과] Python 3.15.1 · wheel 42개 (캐시 39개)
[대기] 라이선스 — 허용 44 · 조건부 1(승인 0) · 불명 0 · 금지 0
  pyinstaller 6.17.0  GPL-2.0-or-later WITH Bootloader-exception  build  승인 없음
  판정표: .sf/runs/RUN-20270210-1/build-kit/sbom.json (묶음은 지움)
다음: license-allowlist.toml 예외에 approved_by·approved_on 을 채운 뒤 sf build-kit
```

통과하면 묶음 경로와 SHA256SUMS 해시를 보이고, 마지막 줄은 `다음: USB로 옮겨 Windows에서 build.ps1 -Kit <경로>`입니다.

**Windows 빌드 (`build.ps1`, T-27·T-28, F-15·F-17).** 원본은 템플릿 `templates/project/packaging/build.ps1`이고, 프로젝트의 `packaging/build.ps1`을 `sf build-kit`이 묶음 맨 위에 복사합니다. 관리자 권한 없이 돌고, 화면 출력은 와이어프레임 WF-F08(§6.2)처럼 번호 있는 단계 한 줄씩입니다. 실행 방식은 두 가지입니다.

| 방식 | 실행 | 무결성 | Python·설치 | `build-result.json` |
| --- | --- | --- | --- | --- |
| 묶음(납품용) | `powershell -ExecutionPolicy Bypass -File build.ps1 -Kit <묶음 폴더> [-Memo "<빌드 PC 메모>"] [-Out <폴더>]`. `-Kit`을 생략하면 스크립트 폴더(`$PSScriptRoot`)에 SHA256SUMS가 있을 때 그 폴더를 묶음으로 본다 | SHA256SUMS 전체 대조 | 묶음의 Python 설치 파일, 인터넷 없이 해시 고정 설치 | `kit_sha256` = SHA256SUMS 파일의 해시, `bundle_sha256` = 반입 묶음 SHA256SUMS.txt의 해시 |
| 저장소(개발용) | 저장소의 `packaging\build.ps1`을 그대로 실행(SHA256SUMS 없음) | "없음"으로 표시하고 넘어간다 | `-Python`(기본 `py -3`)으로 가상환경, 온라인 설치 허용 | `kit_sha256: null`, `bundle: null`(반입 묶음을 만들지 않음). `sf evidence --import`가 받지 않는다 |

| 매개변수 | 뜻 |
| --- | --- |
| `-Kit <폴더>` | 묶음 폴더. 폴더가 없으면 종료 3 |
| `-Memo "<문자열>"` | 빌드 PC 메모(장비 이름, Windows 버전 등. 사람이 적는다). `build-result.json`의 `memo`, 공장 DB `build_result.device` |
| `-Out <폴더>` | 산출물 폴더. 기본 `<묶음>\out`(저장소 방식은 `<저장소>\out`) |
| `-Python "<명령>"` | 저장소 방식에서만 쓴다. 기본 `py -3` |
| `-Only Integrity` | 시험용. 무결성 단계만 돌리고 끝낸다. `<Out>`에 Python·가상환경 폴더를 만들지 않는다. 통과면 0, 멈추면 1이고 그때 `build-result.json`(`verdict` `fail`, `failed_step` `무결성`)을 남긴다. 공장 테스트가 맞는 묶음은 0, 한 바이트 바꾼 묶음은 1이고 아무것도 설치하지 않음을 확인한다. 다른 값은 종료 3 |

| 단계 | `failed_step` | 하는 일 | 멈추는 경우 |
| --- | --- | --- | --- |
| 1 무결성 | `무결성` | SHA256SUMS의 모든 줄(`<sha256>  <상대 경로>`, T-26 형식. 옛 형식 `<sha256> *<경로>`도 읽는다)을 대조한다 | 해시가 다르거나 파일이 없다. 목록에 없는 파일이 묶음에 있다(SHA256SUMS 자신과 `-Out` 폴더 제외). 이때 아무것도 설치하지 않는다(BR-18) |
| 2 Python | `Python` | 묶음의 `python-<x.y.z>-amd64.exe`를 사용자 범위로 조용히 `<Out>\python`에 설치한다(`/quiet InstallAllUsers=0 TargetDir=<Out>\python Include_launcher=0 Include_test=0 PrependPath=0 Shortcuts=0`). 같은 버전이 이미 있으면 건너뛴다 | 설치 실패, 설치된 버전이 다름 |
| 3 오프라인 설치 | `오프라인 설치` | `<Out>\venv`를 새로 만들고 `pip install --no-index --find-links <묶음>\wheelhouse --require-hashes -r requirements.lock.txt` (BR-18, AC-15.1) | pip 실패(해시 불일치 포함) |
| 4 관문 재실행 | `관문` | PRD §7.2 검사 1~15 중 이 PC에서 도구로 도는 것: 1 테스트, 2 커버리지 80%, 3 린트·형식, 4 타입, 5 레이어 계약·복잡도, 6 마이그레이션 누락·설정 점검, 7 Bandit, 10 라이선스 목록, 14 엑셀 왕복. 8 pip-audit는 "생략(인터넷 필요)", 맥에서만 도는 검사(7 Opengrep, 9, 10 허용 목록 판정, 11~13, 15)는 "맥"으로 표시한다 | 돈 검사가 하나라도 실패 |
| 5 빌드 | `빌드` | PyInstaller one-folder(`packaging\app.spec`). 빌드 중에는 LOCALAPPDATA를 임시 폴더로 바꿔 이 PC의 데이터 폴더를 건드리지 않는다 | `packaging\notices.json` 없음(A11-01), 빌드 실패, 실행 파일 없음 |
| 6 패키지 실행 시험 | `패키지 실행 시험` | 검사 17(AC-15.2~15.3): 새 사용자 데이터 폴더(임시 LOCALAPPDATA)로 실행 파일을 띄워 핵심 시나리오의 E2E를 패키지 대상으로 돌린다(`E2E_PACKAGE=<실행 파일>`). 아래 네트워크 차단 | E2E 실패, `net-blocked.log`에 한 줄이라도 있음, 서버 주소가 127.0.0.1이 아님 |
| 7 결과 | `결과` | `<Out>\package\<프로젝트>\`(실행 패키지), `<Out>\package-SHA256SUMS.txt`(패키지 파일별 `<sha256>  <상대 경로>`, T-26 형식), `<Out>\build-result.json` | 파일을 쓰지 못함 |
| 8 반입 묶음 | `반입 묶음` | `<Out>\bundle\<프로젝트>-<버전>-win64\`를 만든다(아래 반입 묶음, F-17, AC-17.3·17.4). 저장소 방식은 `[주의] 없음 (저장소 방식: 반입 묶음을 만들지 않음)`으로 넘긴다 | 패키지에 `_internal` 폴더가 없음, 파일을 쓰지 못함 |

- 단계가 실패하면 뒤 단계를 하지 않고 그 줄을 `[실패]`로 보인 뒤 종료 1이다. 그때까지의 결과로 `build-result.json`을 남긴다(`verdict` `fail`, `failed_step`). 모두 통과하면 종료 0이다.
- 같은 번호에 도구가 여럿이면(검사 3 린트·형식, 검사 5 계약·복잡도 등) 한 항목으로 합치고 하나라도 실패면 실패다. 이 PC에서 돈 도구가 없는 번호는 `skipped`이고 `note`에 까닭("인터넷 필요", "맥")을 적는다.
- `build-result.json`은 8단계의 결과(`bundle`, `bundle_sha256`, `bundle_sums`)까지 넣어 쓴다. 중간에 멈추면 그때까지의 결과로 쓴다.
- 끝 출력은 `반입 묶음: <경로>\ (SHA256SUMS.txt 해시 <앞 12자>…)`, `빌드 결과: <Out>\build-result.json → USB 로 맥북에 가져가 sf evidence --import`, 이어서 `반입 묶음 폴더를 내부망으로 옮긴다`이다(와이어프레임 WF-F08).

**반입 묶음 (8단계, F-17, T-28).** 내부망으로 가져가는 것은 이 폴더 하나입니다(PRD NFR-02, SC-05.6). 이미 있으면 지우고 새로 만듭니다(`<Out>` 안이므로).

```text
<Out>\bundle\<프로젝트>-<버전>-win64\
  <프로젝트>\                      <Out>\package\<프로젝트> 복사본 + _internal\packaging\release.json
  README.txt                       묶음 release\ 에서 복사 (설치·사용 설명서)
  THIRD_PARTY_NOTICES.txt          묶음 release\ 에서 복사
  licenses\                        묶음 release\ 에서 복사
  EVIDENCE-SUMMARY.txt             evidence-summary.json + 이번 빌드 검사 결과 (한국어 한 장)
  SHA256SUMS.txt                   `<sha256>  <상대 경로>` (자신과 release.json 제외)
```

- 순서: 폴더 만들기 → 패키지 복사 → `release\` 파일 복사 → `EVIDENCE-SUMMARY.txt` → `SHA256SUMS.txt` → 그 파일의 해시(`bundle_sha256`) → `release.json`. `_internal`은 PyInstaller 6의 contents 폴더이고, 없으면 이 단계의 실패다.
- `EVIDENCE-SUMMARY.txt`: 머리(프로젝트·버전·커밋·빌드 시각·빌드 PC 메모), 맥 단계(승인 줄과 관문 줄, 출처 `evidence-summary.json`), 라이선스 수, Windows 빌드(검사 번호·이름·판정·메모, 네트워크 차단 수, Python·PyInstaller 버전, `package_sha256`), 맺음("전체 증거 묶음(추적표·시험 결과)은 공장 sf evidence 가 따로 만든다").
- `SHA256SUMS.txt`: T-26과 같은 `<sha256>  <상대 경로>` 형식, `/` 구분, 경로순. 자신과 `<프로젝트>/_internal/packaging/release.json`은 넣지 않는다. `release.json`은 이 목록의 해시를 담으므로 목록에 넣을 수 없다. 이 사실은 설명서(`README.txt`)에 적는다(AC-17.3).
- **반입 묶음 해시** = `SHA256SUMS.txt` 파일의 sha256. `release.json`, `build-result.json`의 `bundle_sha256`, 공장 DB `release_bundle.sha256`, 정보 화면(API-C01, WF-S06)이 모두 같은 값이다.
- 파일 이름은 ASCII, `.txt` 파일 내용은 UTF-8(BOM)이다(release/ 폴더와 같은 까닭).

**release.json (`sf.release-info.v1`).** 8단계가 `<프로젝트>\_internal\packaging\release.json`에 씁니다. 묶인 앱이 시작할 때 읽어 정보 화면의 버전·커밋·묶음 해시를 채웁니다(아키텍처 §9.1). 파일이 없거나 깨졌거나 schema가 다르면 앱은 그대로 뜨고 정보 화면은 "없음"을 보입니다.

| 필드 | 형식 | 뜻 |
| --- | --- | --- |
| `schema` | 문자열 | `"sf.release-info.v1"` |
| `project` | 문자열 | 프로젝트 이름 |
| `version` | 문자열 | 릴리스 버전(x.y.z) |
| `commit` | 문자열 | 빌드 커밋 해시(전체) |
| `kit_sha256` | 64자 16진수 | 빌드 묶음 SHA256SUMS 파일의 해시 |
| `bundle_sha256` | 64자 16진수 | 반입 묶음 SHA256SUMS.txt의 해시 |
| `built_at` | ISO 8601, 시간대 포함 | 빌드 시각 |

**패키지 실행 시험의 네트워크 차단.** 6단계는 실행 파일의 환경에 아래 두 변수를 줍니다. 관리자 권한이 필요 없고 OS 수준 차단은 아닙니다(PRD §7.2).

| 변수 | build.ps1이 주는 값 | 받는 쪽과 동작 |
| --- | --- | --- |
| `APP_NET_GUARD` | `1` | launcher가 이 값이 `1`일 때만 시작하자마자 프로세스 안에서 127.0.0.1·::1·localhost 밖으로의 `socket.connect`·`connect_ex`·`create_connection`과 외부 이름 `getaddrinfo`를 `OSError`로 막는다(`sf gate e2e`의 가드와 같은 동작, 표준 라이브러리만). 묶인 실행 파일에는 공장의 `PYTHONPATH` 가드(§4)가 따라가지 않으므로 launcher가 직접 둔다. 평소 실행에는 영향이 없다(아키텍처 §9) |
| `SF_NET_LOG` | `<Out>\net-blocked.log` | 막은 시도를 한 줄씩 적는다. launcher 가드는 `server <대상>`, 브라우저 차단(E2E `e2e/conftest.py`)은 `browser <URL>` (§4 환경 변수 계약과 같은 형식) |

서버가 127.0.0.1에만 열리는지는 E2E(`e2e/conftest.py`)가 실행 창의 `주소: http://127.0.0.1:<포트>/` 줄로 주소를 찾는 것으로(다른 호스트면 주소를 찾지 못해 E2E가 실패한다), 화면이 10초 안에 뜨는지는 E2E의 기다림으로 확인합니다(AC-15.3, NFR-09). `net-blocked.log`의 줄 수가 `build-result.json`의 `network.blocked`이고, 0이 아니면 검사 17은 실패입니다.

**build-result.json (`sf.build-result.v2`).** `build.ps1`이 `<Out>\build-result.json`에 UTF-8로 씁니다. 멈춰도 그때까지의 결과로 남습니다. USB로 맥북에 가져와 `sf evidence --import`에 줍니다.

| 필드 | 형식 | 뜻 |
| --- | --- | --- |
| `schema` | 문자열 | `"sf.build-result.v2"`. 형식이 바뀌면 올린다(v2: `bundle`·`bundle_sha256`(T-28)·`bundle_sums`(T-29) 추가. v2로 만든 결과가 아직 없어 이름은 그대로 둔다) |
| `project` | 문자열 | 프로젝트 이름(`sf.toml`) |
| `kit_sha256` | 64자 16진수 또는 null | 묶음 SHA256SUMS 파일의 sha256(공장 DB `build_kit.sha256`과 같은 값). 저장소 방식은 null |
| `commit` | 문자열 또는 null | 묶음 `sbom.json`의 `commit`. 저장소 방식은 `git rev-parse HEAD`, 얻지 못하면 null |
| `built_at` | ISO 8601, 시간대 포함 | 빌드를 끝내거나 멈춘 시각(예: `2027-03-15T14:02:11+09:00`) |
| `python` | 문자열 또는 null | 빌드에 쓴 Python 버전(x.y.z). Python 단계 전에 멈췄으면 null |
| `pyinstaller` | 문자열 또는 null | PyInstaller 버전. 설치 전에 멈췄으면 null |
| `package_sha256` | 64자 16진수 또는 null | `package-SHA256SUMS.txt` 파일의 sha256. 결과 단계 전에 멈췄으면 null |
| `bundle` | 문자열 또는 null | 반입 묶음 폴더 이름 `<프로젝트>-<버전>-win64`. 8단계를 끝내기 전에 멈췄거나 저장소 방식이면 null |
| `bundle_sha256` | 64자 16진수 또는 null | 반입 묶음 `SHA256SUMS.txt` 파일의 sha256. `bundle`과 함께 있거나 함께 null이다 |
| `bundle_sums` | 문자열 또는 null | 반입 묶음 `SHA256SUMS.txt`의 글(BOM 뺀 것, T-29). `bundle`과 함께 있거나 함께 null. UTF-8 BOM을 붙인 글의 sha256이 `bundle_sha256`과 같아야 한다. 증거 묶음의 반입 목록이 된다 |
| `checks` | 배열 | 검사마다 `no`(PRD §7.2 번호 1~17), `name`, `verdict`(`pass`·`fail`·`skipped`), `note`(수치·생략 까닭, 없으면 빈 문자열). 검사 17이 패키지 실행 시험이다. 돌기 전에 멈춘 검사는 넣지 않는다 |
| `network` | 객체 | `verdict`(`pass`·`fail`, 6단계 전에 멈췄으면 `skipped`), `blocked`(막은 시도 수) |
| `memo` | 문자열 또는 null | `-Memo`로 받은 빌드 PC 메모 |
| `verdict` | `pass` · `fail` | 모든 단계를 통과했으면 `pass` |
| `failed_step` | 문자열 또는 null | 멈춘 단계 이름(위 단계 표의 `failed_step` 값: `무결성`·`Python`·`오프라인 설치`·`관문`·`빌드`·`패키지 실행 시험`·`결과`·`반입 묶음`). 통과면 null |

**빌드 결과 가져오기 (`sf evidence --import`, T-27·T-28, AC-15.5, BR-19).** 공장이 `build-result.json`을 검사하고 기록합니다. 통과 결과면 반입 묶음(`release_bundle`)도 기록합니다. 증거 묶음 만들기(추적표, 요약 보고서, `evidence_pack`)는 아래 증거 묶음이 맡습니다. 검사는 아래 순서로 하고, 하나라도 걸리면 공장 DB에 아무것도 쓰지 않고 복사본도 만들지 않습니다.

1. 파일이 있고 JSON이며 `schema`가 `sf.build-result.v2`이고 필드가 모두 있고 형식이 위 표와 맞다(`kit_sha256`이 있으면 `commit`도 문자열이어야 한다). `bundle`과 `bundle_sha256`은 둘 다 있거나 둘 다 null이어야 하고, `verdict`가 `pass`이고 `kit_sha256`이 있으면(묶음 방식) 둘 다 있어야 한다. 아니면 어느 필드인지 보이고 종료 3. `sf.build-result.v1`도 종료 3이다(v1 결과는 가져온 적이 없어 받지 않는다).
2. `kit_sha256`이 null이 아니다. null이면 "저장소 방식 결과는 받지 않음"으로 종료 1.
3. `project`가 이 프로젝트(`sf.toml`)다. 다르면 "다른 프로젝트의 빌드 결과"로 종료 1. 공장 DB에 이 프로젝트가 없으면 종료 3.
4. 이 프로젝트 릴리스의 `build_kit` 중 `sha256`이 같은 것이 있다(BR-19). 없으면 "묶음 해시 불일치"로 종료 1.
5. `commit`이 그 묶음 릴리스의 `commit_sha`와 같다. 다르면 "커밋이 묶음의 릴리스와 다름"으로 종료 1.
6. 그 묶음의 통과한 결과(`build_result.gate_verdict` = `pass`)가 아직 없다. 있으면 "이미 가져옴"으로 종료 1(새로 빌드하려면 `sf build-kit`으로 새 묶음). 앞서 가져온 결과가 모두 실패면 같은 묶음으로 다시 빌드한 결과를 받는다(빌드 PC 문제를 고쳐 다시 돌린 경우).

검사를 모두 지나면 파일을 `.sf/runs/<RUN-ID>/build/build-result.json`에 복사하고 한 트랜잭션으로 기록합니다.

- `run`: kind `build`, commit_sha = 파일의 `commit`, verdict = 파일의 `verdict`.
- `build_result`: build_kit, built_at(파일 값), device = `memo`, package_sha256, gate_verdict = 파일의 `verdict`(빌드 관문 전체 판정), smoke_verdict(검사 17의 판정, 없거나 `skipped`면 null), imported_at(지금).
- `gate_result`: gate `build`, commit_sha = 파일의 `commit`, verdict = 파일의 `verdict`, run = 이번 실행.
- `check_result`: 판정이 `pass`·`fail`인 검사마다 한 행. check_name = `name`, tool = `build.ps1`, tool_version = 파일의 `schema`, metric = `note`, output_path = 복사한 파일(바이트 그대로) 경로. `skipped` 검사는 ERD `check_result.verdict` 허용값에 없어서 쓰지 않고, 복사한 파일과 `--json`에만 남는다.
- `release_bundle`(통과 결과만): release = 그 묶음의 릴리스, build_result = 이번 `build_result`, path = 파일의 `bundle`(반입 묶음 폴더 이름), sha256 = 파일의 `bundle_sha256`. ERD에서 release당 하나다. 통과 결과는 묶음당 하나이고, `sf build-kit`은 같은 버전의 릴리스가 있으면 멈추므로 릴리스당 빌드 묶음도 하나라서 겹치지 않는다. 실패 결과에는 반입 묶음이 없으므로 쓰지 않는다.
- `release.status`: 파일의 `verdict`가 `pass`면 `ready`(반입 가능: 빌드 결과가 맥북에 돌아와 묶음 해시가 맞고 그 묶음은 final 승인이 있는 커밋에서만 만들어진다, BR-19), `fail`이면 `build_failed`. 상태는 마지막으로 받은 결과를 따른다(실패 → 통과면 `ready`). T-29의 증거 묶음은 상태를 바꾸지 않는다.

종료 코드는 빌드가 통과한 결과를 기록하면 0, 실패한 결과를 기록하면 1(`[실패]`에 멈춘 단계 표시), 위 검사 2~6에서 거부하면 1(공장 DB에 프로젝트가 없으면 3), 검사 1에서 거부하면 3입니다. 마지막 줄은 통과면 `sf evidence`(증거 묶음) 안내, 실패면 빌드 PC 문제를 고쳐 같은 묶음으로 다시 빌드하거나 코드를 고쳐 `sf build-kit`으로 새 묶음을 만들라는 안내입니다.

**출력 예 (sf evidence --import, 통과)**

```text
sf evidence · edu-record · RUN-20270316-1
[통과] 묶음 해시 일치 — build-kit/RUN-20270315-1 · 커밋 9b13d02 · 1.0.0
[통과] 빌드 결과 — 관문 통과(검사 9개, 생략 1 · 맥 5) · 패키지 실행 시험 통과 · 외부 연결 0
  빌드 PC: 외부망 노트북 Windows 11 · 2027-03-15T14:02:11+09:00
  기록: .sf/runs/RUN-20270316-1/build/build-result.json
  릴리스 1.0.0: kit_created → ready (반입 가능)
[통과] 반입 묶음 edu-record-1.0.0-win64 a7c3f0d29b14…
다음: sf evidence (증거 묶음)
```

거부하면 판정 줄이 `[실패] 묶음 해시 불일치 — <kit_sha256 앞 12자> 가 공장 DB build_kit 에 없음`이고, 마지막 줄은 `다음: 맞는 묶음으로 빌드한 build-result.json 으로 sf evidence --import`입니다.

**증거 묶음 (`sf evidence`, T-29, F-10, AC-10.1~10.5).** 대상은 이 프로젝트의 가장 최근 `ready` 릴리스입니다. 아래 순서로 검사하고, 걸리면 `evidence/<RUN-ID>/`와 DB 행을 남기지 않습니다.

| 순서 | 검사 | 걸리면 |
| --- | --- | --- |
| 1 | `ready` 릴리스가 있고 아직 증거 묶음이 없다(릴리스당 하나). 릴리스 커밋이 git에 있다 | 3 |
| 2 | 이전 릴리스: `--previous <버전>`, 없으면 가장 최근에 만든 증거 묶음. 그 폴더의 `SHA256SUMS`·`traceability.json`이 있다 / 해시가 공장 DB·목록과 같다 | 3 / 1 |
| 3 | 공장 DB 명세(종류마다 마지막 판)의 해시가 릴리스 커밋의 `docs/`와 같다 | 3 (`sf check`) |
| 4 | 릴리스 커밋의 `sf gate e2e` 통과와 그 실행의 `junit.xml`이 있다 | 3 |
| 5 | 빌드 묶음 폴더와 가져온 `build-result.json` 복사본이 있다 / `SHA256SUMS`가 `build_kit.sha256`과, 쓰는 파일이 그 목록과, 복사본의 묶음·커밋·패키지·반입 묶음 해시가 공장 DB와 같다 | 3 / 1 |
| 6 | 릴리스 커밋을 임시 폴더에 풀어 backend 시험 전체를 다시 돌려 통과한다 | 1 |
| 7 | 모든 FR이 통과한 시험에 닿는다(AC-10.1) | 1 (닿지 않는 FR 목록) |

6·7에서 걸리면 시험 출력과 `traceability.json`을 `.sf/runs/<RUN-ID>/evidence/`에 남깁니다. `release.status`는 바꾸지 않고 `run` 행도 만들지 않습니다.

- **시험 판정.** backend 관문은 backend 승인 커밋(릴리스보다 앞설 수 있음, BR-14)의 것이라 시험별 판정에 쓰지 않고 6에서 다시 돌린 JUnit을 쓴다. E2E는 `sf gate e2e`가 남긴 `junit.xml`이다.
- **추적.** 종류(BR·FR·US 등)마다 가장 가까운 글에 적은 ID로 잇는다: 시험 함수의 본문·docstring·바로 위 주석, 없으면 감싼 클래스의 docstring과 앞 주석, 그것도 없으면 모듈의 docstring과 맨 앞 주석. `US-01~US-04` 같은 범위는 펼친다. FR은 자기나 추적 링크로 바로 이어진 US·API를 적은 시험 가운데 실패가 없고 하나라도 통과해야 닿은 것이다. BR만 같은 것은 닿은 것으로 보지 않는다. 통과한 시험이 없는 BR은 `[주의]`와 보고서의 미해결 사항에 적고 종료 코드는 바꾸지 않는다.
- **사람 작성.** 공장이 만드는 커밋 메시지(`#<이슈> 테스트 작성`, `#<이슈> 구현 (시도 N)`)만 에이전트 커밋이고, 병합을 뺀 나머지는 모두 "사람 작성"이다(BR-23, AC-10.4).
- **경로 가림.** 묶음에 넣는 글에서 프로젝트 절대 경로는 `<project>`, 홈 폴더는 `~`, `ls -l` 출력의 소유자는 `<user>`, JUnit의 PC 이름은 `-`로 바꾼다. 빌드 묶음에서 온 파일과 `build-result.json`은 바이트 그대로 넣는다.

```text
evidence/<RUN-ID>/
├── summary.html               # 요약 보고서(WF-F09). 외부 주소 없는 파일 하나
├── traceability.xlsx · traceability.json
├── junit/                     # backend.xml, e2e.xml, backend-output.txt, coverage.txt
├── screenshots/               # E2E 관문의 스크린샷
├── analysis/checks.json       # 관문(backend·e2e·build)별 검사·도구 버전·판정·지표
├── analysis/<관문>/           # 검사 원문
├── sbom.cdx.json              # CycloneDX 1.6
├── THIRD_PARTY_NOTICES.txt · licenses/
├── bundle/                    # build-result.json, SHA256SUMS.txt(반입 묶음의 파일별 해시)
├── reproduction.yaml · approvals.json · commits.json · agent-log.jsonl
├── diff.json                  # 이전 릴리스가 있을 때: 바뀐 명세 항목·파일·시험
└── SHA256SUMS                 # 자신을 뺀 모든 파일. 이 파일의 해시가 evidence_pack.sha256
```

**출력 예 (sf evidence)**

```text
sf evidence · edu-record · RUN-20270316-2
[통과] 릴리스 1.0.0 · 커밋 9b13d02 · 묶음 해시 일치
[통과] 추적 — FR 24개 모두 통과한 시험에 닿음 · 시험 312개 통과
[통과] 증거 묶음 evidence/RUN-20270316-2 · 파일 96개
  SHA256SUMS 5f0c…
  사람 작성 커밋 2개 · 이전 릴리스 없음
다음: evidence/RUN-20270316-2/summary.html 을 검토하고 evidence/ 를 커밋
```

**재현 실행 (`sf replay`, T-32, F-11, AC-11.1~11.2).** `<릴리스>`는 버전(x.y.z)입니다. 납품 당시 판정은 공장 DB가 아니라 저장소에 커밋된 증거 묶음 `evidence/<RUN-ID>/`에서 읽으므로, 공장 DB가 없는 다른 장비에서도 돕니다. 아래 순서로 하고, 1~3에서 걸리면 관문을 돌리지 않고 `run`도 남기지 않습니다.

| 순서 | 하는 일 | 걸리면 |
| --- | --- | --- |
| 1 | `reproduction.yaml`의 `version`이 같은 증거 묶음을 찾는다(하나여야 한다) | 3 (`reproduction.yaml`을 읽지 못하면 1) |
| 2 | `reproduction.yaml`과 `analysis/checks.json`의 해시를 `SHA256SUMS`와, `SHA256SUMS`의 해시를 공장 DB `evidence_pack.sha256`과 대조한다. 공장 DB에 기록이 없는 장비면 그 사실과 해시를 보인다 | 1 (파일이 없으면 3) |
| 3 | `--gate`의 판정이 증거 묶음에 있고, 납품 커밋이 git에 있고, 이 장비에 backend 가상환경과 (E2E 관문이면) `sf gate e2e`의 선행 조건이 있다 | 3 |
| 4 | 납품 커밋을 임시 폴더에 꺼내(끝나면 지운다) 관문을 다시 돌리고 검사마다 판정(통과·실패·주의)을 견준다 | 하나라도 다르면 1 |

- **관문.** `--gate`가 없으면 증거 묶음에 있는 관문(backend·e2e·build)을 모두 돌린다. backend와 build에 함께 있는 검사는 한 번만 돌려 두 기록에 견준다. build의 검사 17(패키지 실행 시험)은 Windows 패키지가 있어야 해서 돌리지 않고 `[주의]`로 알린다. 이것만으로는 종료 코드가 바뀌지 않는다.
- **`--gate issue`.** 이슈 관문은 이슈마다 다른 커밋에서 돌아 증거 묶음에 납품 커밋의 판정이 없다. 견줄 것이 없으므로 종료 3이다.
- **도구.** 코드는 꺼낸 폴더의 것, 가상환경은 프로젝트의 것(`backend/.venv`, `sf.toml [e2e] python`)이다. 도구 버전·지표가 달라도 판정이 같으면 차이가 아니고, 차이가 난 검사에는 두 버전과 지표를 함께 보인다. 검사 8(pip-audit)은 납품 뒤에 새로 알려진 취약점 때문에 달라질 수 있다.
- 결과는 `gate_result`에 쓰지 않는다. 승인과 증거 묶음이 그 커밋의 마지막 관문 기록을 읽기 때문이다.

**출력 예 (sf replay, 차이 1건)**

```text
sf replay · edu-record · RUN-20270320-1
[통과] 납품 기록 1.0.0 · 커밋 9b13d02 · evidence/RUN-20270316-2
  SHA256SUMS 5f0c…
  공장 DB 의 해시와 같음
[실패] backend 8 의존성 취약점 — 납품 당시 통과, 지금 실패
  납품 당시: pip-audit 2.10.1 · No known vulnerabilities found
  지금: pip-audit 2.10.1 · Found 1 known vulnerability in 1 package
  출력: .sf/runs/RUN-20270320-1/replay/checks/check-08.txt
[통과] e2e — 검사 2개의 판정이 납품 당시와 같음
[통과] build — 검사 9개의 판정이 납품 당시와 같음
[주의] build 17 패키지 실행 시험 — 다시 돌리지 않음 (Windows 빌드 PC 의 build.ps1 만 돌린다)
다음: 차이의 까닭을 출력에서 확인한 뒤 sf replay 1.0.0
```

## 6. --json 출력 스키마

모든 명령의 `--json` 출력은 같은 봉투(envelope)를 쓰고, 명령별 내용은 `data`에만 다르게 들어갑니다. 스키마 원본은 `docs/7-cli-schema.json`(JSON Schema 2020-12)이고, 명령 테스트가 출력을 이 스키마로 검사합니다.

| 필드 | 형식 | 뜻 |
| --- | --- | --- |
| `schema` | 문자열 | `"sf.v1"`. 봉투가 바뀌면 올린다 |
| `command` | 문자열 | 실행한 명령 (예: `"run"`, `"gate backend"`) |
| `project` | 문자열 | 프로젝트 이름 (화면 첫 줄) |
| `run_id` | 문자열 | 실행 ID `RUN-yyyymmdd-n` (화면 첫 줄) |
| `verdict` | `pass` · `fail` · `warn` · `waiting` | 화면의 `[통과]` `[실패]` `[주의]` `[대기]` |
| `exit_code` | 0~3 | §1.1 종료 코드와 같은 값 |
| `summary` | 문자열 | 화면 판정 줄과 같은 한 줄 |
| `items` | 배열 | 판정 항목. 각 항목은 `verdict`, `message`, `location`(파일·줄, 선택), `rule`(규칙·검사 ID, 선택), `ref`(관련 ID, 선택), `output_path`(선택) |
| `next` | 문자열 또는 null | 화면 마지막 줄 `다음:`의 명령 |
| `data` | 객체 | 명령별 내용 (아래 표) |
| `started_at`, `ended_at` | ISO 8601 UTC | 실행 시각 |

**예: sf check (위반 1건)**

```json
{
  "schema": "sf.v1",
  "command": "check",
  "project": "edu-record",
  "run_id": "RUN-20270120-1",
  "verdict": "fail",
  "exit_code": 1,
  "summary": "명세 점검 — 위반 1건 (문서 8종, 항목 142개)",
  "items": [
    {
      "verdict": "fail",
      "message": "edu:FR-12가 참조하는 edu:BR-31이 도메인정의서에 없음",
      "location": {"file": "docs/2-PRD.md", "line": 88},
      "rule": "R-01",
      "ref": "edu:FR-12"
    }
  ],
  "next": "sf check",
  "data": {"documents": 8, "items": 142, "links": 311},
  "started_at": "2027-01-20T01:12:03Z",
  "ended_at": "2027-01-20T01:12:04Z"
}
```

**명령별 data**

| 명령 | data의 주요 필드 |
| --- | --- |
| `run` | `issue`(번호), `attempt`(회차), `counted`, `branch`, `pr`(번호 또는 null), `checks`(검사 번호 → 판정) |
| `stamp` | `app`, `model`(`--no-fill`이면 null), `files`(찍은 파일 수), `slots`(이번에 맡긴 빈칸별 `name`·`passed`·`tries`), `untested`(시험이 없어 맡기지 않은 빈칸), `left`(남은 빈칸), `checks`(검사별 `check_no`·`name`·`verdict`·`metric`·`output`). 찍기 전에 멈추면 비어 있다 |
| `gate backend` | `checks`(검사별 check_no, tool, tool_version, verdict, metric), `guide_path`, `review`(`notes`, `path`, `error`, `skipped`(검토하지 않은 파일의 `path`·`reason`)) |
| `gate e2e` | `commit`(대상 커밋 해시), `checks`(검사별 check_no, name, tool, tool_version, verdict, metric, output), `scenarios`(SC별 `id`·`files`(테스트 파일)·`verdict`(pass·fail·missing, missing은 테스트 없음)), `screenshots`(보관한 스크린샷 경로 목록), `blocked`(막힌 시도마다 `net-blocked.log`의 한 줄, `server <대상>` 또는 `browser <URL>`) |
| `approve final` | `target`(대상 HEAD 커밋 해시), `approver`, `backend`(`commit`: 유효한 backend 승인의 커밋), `e2e`(`run_key`, `commit`), `decision`(approved·rejected), `comment`, `items`(항목별 `item_no`·`text`·`result`(pass·fail·skipped)·`comment`·`issue`(실패 항목의 새 이슈 표시 또는 null)). 선행 조건 미충족(종료 3)이면 `target`·`approver`만 있고, 이때 backend 승인을 무효로 했으면 `backend_invalidated`(`commit`, `files`, `reason`)가 더해진다 |
| `status` | `plan`(완료/전체), `documents`(문서별 상태), `issues`(상태별 개수), `recent`(최근 이벤트 10개). 번호를 주면 `issue`(`number`·`task_key`·`label`·`title`·`area`·`state`·`branch`·`related`·`blocked`(멈춘 후행 이슈)·`attempts`(시도별 `seq`·`role`·`author`·`outcome`·`failed`(실패 검사 `check_no`·`name`·`metric`)·`folder`)·`detail`(마지막 시도 폴더와 파일)). 없는 번호는 종료 3 |
| `build-kit` | `commit`(대상 HEAD 커밋 해시), `version`, `python`(x.y.z), `kit`(묶음 경로), `sha256`(SHA256SUMS 파일의 해시), `wheels`(wheel 수), `components`(구성별 `name`·`version`·`license`(판정에 쓴 라이선스, 예외가 있으면 예외의 것)·`metadata_license`(예외로 다시 판정했을 때 메타데이터에서 얻은 원래 라이선스, 아니면 null)·`source`(wheel·static_asset·generated_code·font)·`use`(runtime·build·gate. wheel은 요구 파일 base·requirements-build·dev·e2e 순으로, 화면 자원·글꼴·생성 코드는 runtime)·`verdict`·`approved_by`(승인된 조건부만, 아니면 null)), `summary`(`allowed`·`conditional`·`approved`·`unknown`·`forbidden` 개수). 종료 1·2면 `kit`·`sha256` 없이 판정 결과까지, 선행 조건 미충족·내려받기 실패(종료 3)면 비어 있을 수 있다 |
| `evidence` | 가져오기(`--import`, T-27·T-28): `verdict`(가져온 파일의 빌드 판정 pass·fail), `release_status`(기록 뒤 상태 `ready`·`build_failed`), `build_result_id`, `kit_sha256`, `package_sha256`, `bundle_sha256`(반입 묶음 SHA256SUMS.txt의 해시, `release_bundle.sha256`. 실패 결과면 null), `result_copy`(`.sf/runs/<RUN-ID>/build/build-result.json`). 거부(종료 1)·파일 없음·형식 오류(종료 3)면 비어 있을 수 있다. 증거 묶음(T-29): `pack_path`, `sha256`, `trace`(`fr` FR 수, `reached` 통과한 시험에 닿은 FR 수. 추적이 끊긴 종료 1에도 있다), `diff_from`(이전 릴리스 버전 또는 null) |
| `replay` | `version`, `commit`(납품 커밋 해시), `pack`(증거 묶음 경로), `same`(판정이 모두 같으면 true), `checks`(검사별 `gate`·`check_no`·`name`·`same`(다시 돌리지 않았으면 null)·`delivered`(`verdict`·`tool`·`tool_version`·`metric`)·`replayed`(`delivered`의 필드와 `output`, 다시 돌리지 않았으면 null)). 비교 전에 멈추면 비어 있다 |
| `bench` | `rows`(조합별 pass_rate, retries, seconds, peak_mem_gb) |

## 7. 생성 시스템 공통 API

모든 생성 시스템은 정보·백업·엑셀 교환 API 9개를 공통으로 갖습니다. 공장 템플릿(`apps/core`)이 만들고, 프로젝트 `7-swagger.json`에 그대로 들어갑니다. 화면(htmx)도 같은 services를 쓰므로 API와 화면의 규칙이 갈라지지 않습니다(아키텍처 §3.1). 공통 API의 ID는 `API-C01`~`API-C09`로 고정하고, 프로젝트의 `API-xx`와 겹치지 않게 합니다.

| ID | 메서드·경로 | 하는 일 | 응답 | 관련 |
| --- | --- | --- | --- | --- |
| API-C01 | `GET /api/v1/core/info` | 앱 버전·커밋·반입 묶음 해시·스키마 버전·양식 버전 (`core_app_info`) | 200 AppInfo | AC-17.4, WF-S06 |
| API-C02 | `GET /api/v1/core/notices` | 오픈소스 고지 목록 | 200 Notice[] | AC-17.4, WF-S06 |
| API-C03 | `GET /api/v1/core/backups` | 백업 목록 (최근 10개, `core_backup`) | 200 Backup[] | AC-15.7, WF-S05 |
| API-C04 | `POST /api/v1/core/backups` | 수동 백업 | 201 Backup | AC-15.7 |
| API-C05 | `POST /api/v1/core/backups/{id}/restore` | 되돌리기. 현재 상태를 먼저 백업 | 200 Backup(되돌리기 전 백업) | AC-15.7 |
| API-C06 | `POST /api/v1/core/imports` | xlsx 업로드 → 검증한 미리보기 (반영하지 않음) | 201 ImportPreview | AC-16.2~16.5, WF-S03 |
| API-C07 | `POST /api/v1/core/imports/{id}/apply` | 충돌 선택을 받아 반영. 반영 전 자동 백업 (`core_import_log`) | 200 ImportLog | AC-16.4, AC-16.6, WF-S04 |
| API-C08 | `GET /api/v1/core/imports/{id}/issues.xlsx` | 거부·충돌 행 오류 목록 내려받기 (`core_import_issue`) | 200 xlsx | AC-16.2 |
| API-C09 | `GET /api/v1/{자원}/export.xlsx` | 업무 자원별 내보내기. 파일명 `화면명_v양식버전_날짜.xlsx` (ERD §5.2) | 200 xlsx | AC-16.1, AC-16.7 |

**공통 규칙**

- 인증은 없다. 서버가 127.0.0.1에만 열리고(BR-24) PC 한 대를 한 사람이 쓴다는 전제다. 상태를 바꾸는 요청은 CSRF 토큰이 필요하다.
- 업로드는 xlsx만, 크기 상한 20MB(설정 가능). 매크로가 든 xlsm은 거부한다. 값만 읽고 수식은 실행하지 않는다(BR-27).
- 목록은 `?page=&page_size=`(기본 50, 최대 500)를 쓴다.

**오류 응답 형식** (모든 4xx·5xx)

```json
{
  "code": "business_rule_violation",
  "message": "종료일은 시작일보다 앞설 수 없습니다.",
  "br_id": "edu:BR-02",
  "fields": {"end_date": ["시작일 이후 날짜를 입력하세요."]}
}
```

| code | HTTP | 뜻 |
| --- | --- | --- |
| `validation_error` | 400 | 형식·필수 값 오류 |
| `business_rule_violation` | 422 | 업무 규칙 위반. `br_id` 포함 |
| `form_version_mismatch` | 409 | 엑셀 양식 버전이 다름 (BR-26, AC-16.5) |
| `conflict` | 409 | 다른 곳에서 이미 고친 행 (`row_version` 불일치, ERD §5.1) |
| `not_found` | 404 | 없는 자원 |
| `server_error` | 500 | 예상 못한 오류. 메시지에 내부 정보를 내지 않고 오류 로그 번호만 준다 |

오류 메시지는 한국어 존댓말이고, 같은 문구를 화면에서도 씁니다. 예시의 edu:BR-02와 필드는 ERD §6의 edu-record 견본(`CheckConstraint end_date >= start_date`)에 맞춘 것입니다.

## 8. 추적표

PRD의 기능 18개는 모두 명령이나 API 하나 이상으로 구현되고, 실행계획의 작업에 닿습니다. 빈 칸은 없습니다.

| 기능 | 명령·API | 화면 | 작업 |
| --- | --- | --- | --- |
| F-01 프로젝트 생성 | `sf new` | WF-F01 | T-07, T-16 |
| F-02 문서 초안 | `sf draft` | 공통 규칙 | T-31 |
| F-03 문서 평가 | `sf review` | WF-F03 | T-11 |
| F-04 명세 점검 | `sf check` | WF-F02 | T-08, T-09 |
| F-05 이슈 생성 | `sf plan`, `sf sync` | 공통 규칙 | T-13 |
| F-06 이슈 실행 | `sf run`, `sf stamp` | WF-F04 | T-14, T-22, T-35 |
| F-07 관문과 재시도 | `sf run`, `sf gate backend`, `sf gate e2e` | WF-F04 | T-15, T-19, T-23 |
| F-08 문서-코드 동기화 | `sf gate backend` (이슈 관문과 `sf stamp`의 검사 12에도 포함) | - | T-18, T-35 |
| F-09 사람 승인 | `sf approve`, `sf gate e2e`(final 선행 조건) | WF-F07 | T-12, T-23, T-24 |
| F-10 증거 묶음 | `sf evidence` | WF-F09 | T-29 |
| F-11 재현 실행 | `sf replay` | 공통 규칙 | T-32 |
| F-12 자체 평가 세트 | `sf bench` | 공통 규칙 | T-20 |
| F-13 목 서버·통합 가이드 | `sf gate backend`, `sf run`(`fe` 이슈) | - | T-25 |
| F-14 진행 현황 | `sf status` | WF-F05, WF-F06 | T-13, T-32 |
| F-15 USB 빌드·실행 패키지 | `sf build-kit`, `build.ps1`, `sf evidence --import`(AC-15.5), API-C03~C05 | WF-F08, WF-S05 | T-26, T-27 |
| F-16 엑셀 교환 | API-C06~C09 | WF-S01, WF-S03, WF-S04 | T-17 |
| F-17 반입 묶음 | `sf build-kit`(`release/`, 고지 목록 검사), `build.ps1`(8단계 반입 묶음), `sf evidence --import`(`release_bundle`), API-C01~C02 | WF-F08, WF-S06 | T-28 |
| F-18 영향 범위 | `sf impact`, `sf plan --from-impact` | WF-F10 | T-33 |

이 문서는 교안 05 문서 체인의 7단계입니다. 체인은 다음 문서인 실행계획(8단계, SF-08)으로 끝나고, 그다음은 실행계획 0단계(T-01~T-06)를 시작하는 것입니다.

## 9. 열린 질문

| ID | 질문 | 권장안 |
| --- | --- | --- |
| CL-1 | `sf sync`의 충돌(GitHub와 공장 DB 상태가 다름)을 실패(1)로 볼지 사람 판단(2)으로 볼지 | 1. 어느 쪽이 맞는지 정하는 규칙(GitHub 우선)이 있으므로 사람 판단까지는 아니다. 규칙은 이 문서 v0.3에서 정한다 |
| CL-2 | 공통 API에 인증을 두지 않는 전제(PC 한 대 한 사람)가 고객 내부망에서도 맞는지 | 유지. 고객 요구가 생기면 v1.0 뒤 별도 기능으로 |

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-17 | 최초 초안 |
| v0.2 | 2026-12-17 | 정합성 수정: 문서 머리 표 통일(SF-09). **체인 위치를 7단계로**(기획서 D-11: 스웨거 → 실행계획). v0.1의 "8단계, `docs/9-cli.md`"와 "체인이 이 문서로 끝난다"를 바로잡고 파일명을 `7-cli-spec.md`·`7-cli-schema.json`, 생성 시스템 스웨거를 `7-swagger.json`으로. 문서 승인 순서를 스웨거 → 실행계획으로, 앞 문서 무효 시 뒤 문서를 "재확인 필요"(`needs_recheck`)로. **종료 코드를 PRD NFR-15·와이어프레임 §3.1과 맞춤:** 앞 단계 미승인·선행 조건 미충족·모델 서버 없음은 3, 사람 판단이 필요한 경우만 2. 출력 규칙에 첫 줄(명령·프로젝트·실행 ID)과 실패 항목 형식 추가, `--json` 봉투에 `project`·`run_id`·`rule` 추가. **ERD v0.2와 맞춤:** `spec_evaluation` → `review`, `spec_check` 기록, backend·final 승인은 `approval_check_item`, `run.kind`(run·gate·build·replay·bench)와 `gate_result.gate`, `release.status`, 기록 경로 `.sf/runs/<RUN-ID>/<이슈>/attempt-<n>/`, 빌드 묶음 경로 `build-kit/<RUN-ID>`, 엑셀 파일명 `화면명_v양식버전_날짜.xlsx`, 오류 예시를 edu-record 견본(edu:BR-02)으로. 백엔드 마감 관문 검사를 PRD §7.2 번호로, 검토 모델 의견은 판정이 아닌 수동 확인 목록(AC-09.7). 통합 가이드 경로 `docs/frontend-integration.md`. 공통 API에 ID API-C01~C09 부여. 예시 ID에 `edu:` 접두어. BR·AC 인용 보강(BR-05·10·11·14~19·24·26~28, AC-05.5·06.5·06.6·09.6·18.3). 열린 질문 CL-1·CL-2 추가 |
| v0.2 (보완) | 2026-12-20 | §4 backend 승인 확인 규칙 추가(T-22, BR-14) |
| v0.2 (보완 2) | 2026-12-22 | `sf gate e2e` 신설(T-23, 사람 결정): 명령 목록·§4 상세 표, 선행 조건, 환경 변수 계약(`SF_NET_LOG`, 가드 `PYTHONPATH`), 판정 규칙(검사 15 실행·16), `--json` data, §8 F-07·F-09. `sf approve final` 선행 조건을 "backend 승인과 같은 커밋의 `gate e2e` 통과"로 구체화(구현은 T-24, AC-09.4, BR-16). 명령 수 15 → 16 |
| v0.2 (보완 3) | 2026-12-22 | `sf approve final` 구현(T-24): §5 선행 조건을 "유효한 backend 승인과 대상 커밋(HEAD)의 `gate e2e` 통과, 커밋하지 않은 변경 없음"으로 정리하고 "(확인 구현은 T-24)" 제거, §6 `approve final` data 추가 |
| v0.2 (보완 4) | 2026-12-22 | `sf build-kit` 상세(T-26, 사람 결정): §5 행과 선행 조건(HEAD의 유효한 final 승인, 커밋하지 않은 변경 없음, `sf.toml [build] python`, 버전, 요구 파일), 묶음 배치(`requirements.lock.txt`·`sbom.json` 추가), 내려받기와 공장 캐시(`~/.cache/specfactory/`, `SF_CACHE_DIR`), 환경 표지를 공장이 Windows 대상으로 평가해 거른 목록을 `--no-deps`로 받기(`--python-version` x.y.z, `==` 고정 아니면·빠진 간접 의존성 있으면 종료 3), 라이선스 판정 규칙(SPDX OR·AND·WITH, 분류자 여럿이면 엄한 쪽, 긴 `License` 전문은 분류자로, 허용 목록 예외의 `package`가 같으면 예외 `license`로 다시 판정하고 조건부는 승인 두 칸, `metadata_license` 함께 기록, 쓰임 runtime·build·gate), 종료 코드(2에 승인 없는 조건부, 3에 선행 조건·내려받기 실패), 멈출 때 묶음 폴더를 지우고 판정표를 기록 폴더에. §6 `build-kit` data를 `commit`·`python`·`kit`·`wheels`·`components`·`summary`로 바꾸고 스키마에 `data_build_kit` 추가 |
| v0.2 (보완 5) | 2026-12-22 | Windows 빌드와 빌드 결과 가져오기(T-27): `sf build-kit` 요구 파일에 `e2e/requirements.txt`(쓰임 gate, 검사 17의 Playwright). §5 `build.ps1` 행과 상세(묶음·저장소 두 실행 방식, 매개변수 `-Kit`·`-Memo`·`-Out`·`-Python`·시험용 `-Only Integrity`, 단계 7개와 멈춤 규칙, 산출물 폴더, 네트워크 차단 `APP_NET_GUARD`·`SF_NET_LOG`와 브라우저 차단, 반입 묶음은 T-28), `build-result.json` 필드 표(`sf.build-result.v1`). `sf evidence` 행을 가져오기(T-27: 검사·기록·상태 `ready`·`build_failed`)와 증거 묶음(T-29)으로 나누고 가져오기 상세(검사 순서, 기록, 종료 코드, 출력 예). §6 `evidence` data에 가져오기 필드, 스키마에 `data_evidence`. §8 F-15에 `sf evidence --import`. **구현 때 사용자 결정:** 통과 결과를 가져오면 릴리스는 바로 `ready`(BR-19, 증거 묶음 T-29는 상태를 바꾸지 않음). 같은 묶음은 앞 결과가 모두 실패면 다시 빌드한 결과를 받고 통과 결과가 있으면 거부, 상태는 마지막 결과를 따름. `project`가 다르거나 `commit`이 묶음 릴리스의 커밋과 다르면 거부(종료 1). 검사 17의 127.0.0.1 확인은 E2E가 실행 창 주소 줄로 한다 |
| v0.2 (보완 6) | 2026-12-22 | 반입 묶음과 정보 화면(T-28, F-17): `sf build-kit` 묶음에 `release/`(`THIRD_PARTY_NOTICES.txt`, `licenses/`, `README.txt`, `evidence-summary.json` `sf.kit-summary.v1`), 요구 파일에 `packaging/docs/README.txt`, 고지 목록 검사(모든 항목에 `text`, runtime wheel마다 이름·버전이 같은 항목, 빠지면 종료 3). `build.ps1` 단계를 8개로(`[8/8] 반입 묶음`, 구성, `SHA256SUMS.txt`에서 자신과 `release.json` 제외, `release.json` `sf.release-info.v1`, 저장소 방식은 주의로 넘김, 끝 출력). `build-result.json`을 `sf.build-result.v2`로(`bundle`, `bundle_sha256`). 가져오기는 v2만 받고 두 필드 형식 검사(통과인데 반입 묶음이 없으면 종료 3), 통과 결과면 같은 트랜잭션에서 `release_bundle` 기록, 출력 한 줄과 §6 `evidence` data `bundle_sha256`. §8 F-17. **사용자 결정:** 반입 묶음 해시는 반입 묶음 `SHA256SUMS.txt` 파일의 sha256이고 `release.json` 한 파일만 목록에서 빠지며 설명서에 적는다(`release_bundle.sha256`과 같은 값). 증거 요약은 묶음 시점 요약(`sf build-kit`)과 Windows 빌드 결과를 `build.ps1`이 한국어 TXT 한 장으로 합친 것이고 완전한 증거 묶음은 T-29. 고지 원본은 `packaging/notices.json`이고 빠졌는지는 `sf build-kit`이 검사한다(종료 3) |
| v0.2 (보완 7) | 2026-12-23 | 증거 묶음(T-29, F-10): §5 `sf evidence` 검사 순서와 종료 코드, 추적·사람 작성·경로 가림 규칙, 묶음 배치, 출력 예. `build-result.json`에 `bundle_sums`. §6 `trace` 필드 이름. `sf gate e2e`가 `junit.xml`을 남김 |
| v0.2 (보완 8) | 2026-12-23 | 재현 실행(T-32, F-11): §5 `sf replay`의 순서·종료 코드 3, 납품 당시 판정의 출처(증거 묶음), 검사 17과 `--gate issue`의 처리, 출력 예. §6 `replay` data |
| v0.2 (보완 9) | 2026-12-23 | §5 라이선스 판정 변경(T-30, 사람 결정, BR-28): 납품물에 들어가지 않는 빌드·관문 도구의 GPL은 조건부. 실행용 wheel이 요구하는 것은 도구 요구 파일에 적혀 있어도 `runtime` |
| v0.2 (보완 10) | 2026-12-24 | `sf stamp` 신설(T-35, 사람 결정): 명령 목록·§4 상세 표와 업무 앱 찍기 규칙, §6 `stamp` data, §8 F-06·F-08. 명령 수 16 → 17 |
| v0.2 (보완 11) | 2026-12-25 | `sf stamp`에 채운 규칙 검토(T-35, 사람 결정): §4 산출물 `review.md`와 업무 앱 찍기 규칙의 `[주의]` 기준. 명령·종료 코드·`stamp` data는 그대로 |
| v0.2 (보완 12) | 2026-12-25 | `sf stamp`가 규칙 시험 `tests/test_stamped_rules.py`를 함께 찍는다(T-35, 사람 결정): 업무 앱 찍기 규칙. 명령·종료 코드·`stamp` data는 그대로 |
