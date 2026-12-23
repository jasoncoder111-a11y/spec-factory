# 로컬 AI 시스템 생성 체계 ERD·DDL

| 항목 | 내용 |
| --- | --- |
| 문서 ID | SF-07 · 체인 6단계 `6-erd.md` + `schema.sql` |
| 버전·상태 | v0.2 · 초안 (2026-12-17) |
| 작성·승인 | @jason · 미승인 |
| 기준 문서 | 도메인정의서 v1.1 (용어·애그리게이트·상태·BR), PRD v0.4, 아키텍처 v0.2 |
| 다음 문서 | 명령 인터페이스 명세·스웨거 (`7-cli-spec.md`, `7-swagger.json`) → 실행계획 (`8-plan.md`) |
| 대상 | ① 공장 SQLite (`~/.specfactory/factory.db`) ② 생성 시스템의 공통 테이블과 업무 테이블 작성 규칙 |

## 1. 데이터 설계 원칙과 데이터 도메인

공장과 생성 시스템은 각자 SQLite 파일 하나를 씁니다. 테이블은 도메인정의서 §3의 애그리게이트를 그대로 따르고, 애그리게이트 밖에서는 뿌리 테이블의 ID로만 참조합니다. 테이블·열 이름은 도메인정의서 §2 용어사전의 영문 이름을 snake_case로 쓴 것입니다(아키텍처 §4).

### 1.1 공통 원칙

| 주제 | 규칙 | 이유 |
| --- | --- | --- |
| 기본 키 | UUID 문자열(36자, `TEXT`). 사람이 읽는 키(FR-01, T-07, RUN-20270112-1)는 별도 열 + 유일 제약 | PC끼리 엑셀을 주고받아도 키가 겹치지 않는다 (BR-26, AC-16.3) |
| 시각 | ISO 8601 UTC 문자열(`TEXT`), 화면에서만 Asia/Seoul로 표시 | SQLite에 날짜 형식이 없고, 정렬이 문자열 순서와 같다 |
| 상태 값 | 한국어 표시명이 아니라 영문 코드 + `CHECK` 제약. 표시명은 코드에서 바꾼다 (§1.3 대응표) | 문구가 바뀌어도 데이터가 바뀌지 않는다 |
| 삭제 | 기록성 테이블(시도·판정·승인·증거·이벤트)은 지우지 않는다. 무효화는 `invalidated_at` 열로 | 증거 묶음이 과거 판정을 그대로 보여야 한다 (BR-20) |
| 무결성 | `PRAGMA foreign_keys = ON`, 외래 키마다 `ON DELETE` 동작을 명시 | SQLite는 기본으로 외래 키를 검사하지 않는다 |
| 동시성 | `PRAGMA journal_mode = WAL`, 명령 하나가 트랜잭션 하나 | 공장은 단일 사용자지만 `sf status`가 실행 중에 읽는다 |
| 해시 | 파일·문서 내용은 SHA-256 16진수 64자 | 승인 무효화(AC-09.3)와 반입 무결성(AC-17.3)의 기준 |
| 명명 | 테이블·열은 영문 snake_case 단수형, 용어사전 영문 이름과 같게 | 아키텍처 §4 |

### 1.2 데이터 도메인 정의

같은 성격의 열은 같은 형식과 제약을 씁니다. 교안(UI/UX와 ERD)의 "도메인 정의서"에 해당합니다(PRD §6.2).

| 데이터 도메인 | SQLite 형식 | 제약 | 쓰는 열 |
| --- | --- | --- | --- |
| 식별자 | TEXT | UUID 36자 | `id`, `*_id` |
| 사람용 키 | TEXT | 패턴 `^[A-Z]+-[0-9]+(\.[0-9]+)?$` 또는 `RUN-yyyymmdd-n`, 유일 | `item_key`, `task_key`, `run_key` |
| 시각 | TEXT | ISO 8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`) | `*_at` |
| 해시 | TEXT | 소문자 16진수 64자 | `*_hash`, `sha256` |
| 커밋 | TEXT | 16진수 40자 | `commit_sha` |
| 버전 | TEXT | `Major.Minor.Patch` 또는 문서 버전 `vN.N` | `version` |
| 상태 코드 | TEXT | 영문 소문자 코드 + `CHECK` 목록 | `status`, `state`, `verdict`, `decision` |
| 불리언 | INTEGER | 0 또는 1 | `counted` |
| 경로 | TEXT | 저장소 또는 공장 데이터 폴더 기준 상대 경로 | `*_path` |
| JSON | TEXT | `json_valid()` | `payload` |

### 1.3 상태 코드 대응표

상태 이름의 기준은 도메인정의서 §4입니다. DB에는 아래 코드만 들어갑니다.

| 대상 | 도메인정의서 상태 → 코드 |
| --- | --- |
| 이슈 (`issue.state`) | 대기 `waiting`, 준비 `ready`, 진행 중 `in_progress`, 검토 대기 `review`, 완료 `done`, 사람 필요 `needs_human` |
| 문서 (`spec_document.status`) | 초안 `draft`, 평가완료 `reviewed`, 승인 `approved`, 재확인 필요 `needs_recheck` |
| 영역 (`issue.area`) | DB `db`, BE `be`, FE `fe`, PKG `pkg`, QA `qa` |
| 승인 (`approval`) | 유효 = `invalidated_at IS NULL`, 무효 = 값 있음 |
| 릴리스 (`release.status`) | 빌드 묶음 생성 `kit_created`, 빌드 중 `building`(허용값만, 지금은 쓰지 않음), 빌드 실패 `build_failed`, 반입 가능 `ready`, 납품 `delivered` |

## 2. 공장 ERD

공장 테이블은 도메인정의서의 다섯 애그리게이트(명세, 작업, 실행, 승인, 릴리스)로 나뉩니다. 애그리게이트 사이의 참조는 모두 상대 애그리게이트의 뿌리나 기록 테이블을 가리킵니다. 테이블이 속한 코드 패키지는 아키텍처 §3.2의 컨텍스트입니다(명세 `sf.spec`, 작업 `sf.production`, 실행 `sf.gate`, 승인 `sf.approval`, 릴리스 `sf.release`).

```mermaid
erDiagram
  spec_package ||--o{ spec_document : has
  spec_package ||--o{ spec_item : has
  spec_package ||--o{ spec_check : checked_by
  spec_document ||--o{ spec_item : defines
  spec_document ||--o{ review : reviewed_by
  spec_item ||--o{ trace_link : from

  spec_package ||--o{ issue : planned_into
  issue ||--o{ issue_dependency : depends
  issue ||--o{ attempt : tried_by
  model_profile ||--o{ attempt : used_in

  run ||--o{ gate_result : contains
  attempt |o--o{ gate_result : judged_by
  gate_result ||--o{ check_result : contains

  approval ||--o{ approval_finding : records
  approval ||--o{ approval_check_item : records
  review |o--o{ approval_finding : source

  spec_package ||--o{ release : released_as
  approval ||--o{ release : final_approval
  release ||--o{ build_kit : built_from
  build_kit ||--o{ sbom_component : lists
  build_kit ||--o{ build_result : returns
  release ||--|| release_bundle : ships
  build_result ||--|| release_bundle : produces
  release ||--|| evidence_pack : proves
  evidence_pack |o--o| evidence_pack : previous
```

릴리스는 승인(final 승인)과 명세(패키지)를 모두 참조하므로, final 승인 없는 릴리스는 DB에 들어갈 수 없습니다(BR-17).

## 3. 공장 테이블 정의

공장 테이블은 다섯 애그리게이트에 걸쳐 22개이고, 보조 테이블 `domain_event`가 하나 더 있습니다. 공통 열 `id`(UUID), `created_at`은 모든 테이블에 있어 아래 표에서 뺐습니다.

| 애그리게이트 | 테이블 | 주요 열 (FK는 →) | 제약·규칙 |
| --- | --- | --- | --- |
| 명세 | `spec_package` | name, root_path, content_hash, current_version | name 유일. content_hash는 승인된 문서 버전 조합의 해시 |
| 명세 | `spec_document` | → package, kind, version, path, content_hash, status, prev_document | kind ∈ 8종. (package, kind, version) 유일. status는 §1.3 |
| 명세 | `review` | → document, reviewer_model, criterion, score, finding_count, report_path | criterion 5종. 작성 모델과 다른 계열(BR-06)은 서비스가 확인 |
| 명세 | `spec_item` | → package, → document, item_key, kind, title, content_hash, line | (package, item_key) 유일 (BR-01) |
| 명세 | `trace_link` | → from_item, → to_item(선택), to_ref(선택), link_kind, source | to_item과 to_ref 중 하나만. to_ref는 코드·테스트 위치 (BR-22) |
| 명세 | `spec_check` | → package, package_hash, verdict, violation_count, report_path | verdict=pass여야 이슈 생성 가능 (BR-05) |
| 작업 | `issue` | → package, task_key, github_number, title, area, state, retry_count, branch, pr_number, synced_at | task_key는 패키지 안에서 유일(AC-05.1). state·area는 §1.3 |
| 작업 | `issue_dependency` | → issue, → depends_on | 복합 기본 키, 자기 참조 금지. 순환 금지(BR-08)는 서비스가 확인 |
| 작업 | `model_profile` | model_hash, quantization, context_length, sampling, license, model_card_path | 바꾸지 않는다. 설정이 바뀌면 새 행 |
| 작업 | `attempt` | → issue, seq, role, author, → model_profile, prompt_version, prompt_path, response_path, outcome, counted, started_at, ended_at | role ∈ test·implement. author ∈ agent·human(BR-23). outcome ∈ pass·fail·aborted. 사람 시도는 prompt_version이 `human-t22`이면 started_at이 고치기 시작한 시각이다(그 값이 없는 옛 기록은 시간을 모른다). 모델 서버 중단은 counted=0 (BR-10, AC-07.1) |
| 실행 | `run` | run_key, kind, device, commit_sha, started_at, ended_at, verdict | run_key 유일(RUN-yyyymmdd-n). kind ∈ run·gate·build·replay·bench |
| 실행 | `gate_result` | → run, → attempt(선택), gate, verdict | gate ∈ issue·backend·build·e2e. 이슈 관문은 attempt 필수. e2e는 `sf gate e2e`(PRD §7.2 검사 15 실행·16)의 결과이고 `run.commit_sha`가 대상 커밋이다 |
| 실행 | `check_result` | → gate_result, check_no, check_name, tool, tool_version, verdict, metric, output_path | check_no는 PRD §7.2 표의 번호(1~17). output_path 필수 (BR-11) |
| 승인 | `approval` | stage, target_kind, target_ref, target_hash, approver, decision, comment, decided_at, invalidated_at | stage ∈ 문서 8종·backend·final. 반려면 comment 필수 (BR-15, AC-09.2) |
| 승인 | `approval_finding` | → approval, → review(선택), finding_text, decision, reason | 문서 승인 때 평가 지적별 기록. decision ∈ applied·not_applied. not_applied면 reason 필수 (AC-09.5) |
| 승인 | `approval_check_item` | → approval, item_no, item_text, result, comment, → created_issue(선택) | 수동 확인 목록(BR-16). result ∈ pass·fail·skipped. skipped면 comment 필수, fail이면 새 이슈 (AC-09.6) |
| 릴리스 | `release` | → package, version, commit_sha, → final_approval, status | (package, version) 유일. final_approval 필수 (BR-17). status는 §1.3. 전이: `kit_created`(`sf build-kit`) → `ready`(통과한 빌드 결과를 `sf evidence --import`로 가져옴: 결과가 맥북에 돌아와 묶음 해시가 맞고 final 승인이 있는 커밋의 묶음, BR-19. 같은 트랜잭션에서 `release_bundle`을 쓴다) 또는 `build_failed`(실패한 결과를 가져옴). `build_failed`에서 같은 묶음으로 다시 빌드한 결과를 가져오면 그 결과를 따른다(통과면 `ready`). → `delivered`. T-29의 증거 묶음은 상태를 바꾸지 않는다. `building`은 허용값에만 남고 지금은 쓰지 않는다. 전이는 릴리스 컨텍스트의 `domain.py`가 지킨다 |
| 릴리스 | `build_kit` | → release, path, sha256, python_version, wheel_count | release당 여러 개 가능(재빌드). sha256은 묶음 안 SHA256SUMS 파일의 해시(묶음의 다른 파일은 SHA256SUMS가 묶는다). python_version은 `sf.toml [build] python`의 x.y.z |
| 릴리스 | `sbom_component` | → build_kit, name, version, license, source, verdict | verdict ∈ allowed·conditional·forbidden·unknown. forbidden·unknown·승인 없는 conditional이면 묶음 생성 중단이고, 이때는 이 테이블에 쓰지 않는다(판정표는 `.sf/runs/<RUN-ID>/build-kit/sbom.json`) (BR-28, AC-15.6). source: `wheel`(wheelhouse의 wheel), `static_asset`(`packaging/notices.json`의 화면 자원), `font`(같은 목록의 글꼴), `generated_code`(프로젝트 자신 1행). license는 판정에 쓴 라이선스(허용 목록 예외가 있으면 예외의 것). 쓰임(runtime·build·gate)·메타데이터 라이선스·예외 승인자는 묶음의 `sbom.json`과 `--json`에만 있다 |
| 릴리스 | `build_result` | → build_kit, built_at, device, package_sha256, gate_verdict, smoke_verdict, imported_at | USB로 돌아온 `build-result.json`을 `sf evidence --import`가 넣는다 (AC-15.5, BR-19). 파일의 `kit_sha256`이 `build_kit.sha256`과 같고 `commit`이 그 릴리스의 `commit_sha`와 같아야 한다. 통과 결과(gate_verdict `pass`)는 build_kit당 하나만 받는다(서비스가 막음). 실패 결과 뒤에는 같은 묶음으로 다시 빌드한 결과를 더 받는다. device는 빌드 PC 메모(파일의 `memo`, `build.ps1 -Memo`), package_sha256은 `package-SHA256SUMS.txt` 파일의 해시(패키지 파일별 해시는 그 파일이 묶는다), gate_verdict는 빌드 관문 전체 판정(파일의 `verdict`, 어느 단계에서든 멈췄으면 fail), smoke_verdict는 검사 17(돌기 전에 멈췄으면 NULL). 검사별 판정은 같은 가져오기의 `gate_result`(gate=build)·`check_result`에 있고, `skipped` 검사는 `check_result`에 쓰지 않는다. 형식은 `7-cli-spec.md` §5 |
| 릴리스 | `release_bundle` | → release, → build_result, path, sha256 | release당 하나. 통과한 빌드 결과를 `sf evidence --import`로 가져올 때 `build_result`·`release.status` 기록과 같은 트랜잭션에서 쓴다(T-28, F-17). build_result는 그 통과 결과, path는 반입 묶음 폴더 이름(파일의 `bundle`, `<프로젝트>-<버전>-win64`), sha256은 그 폴더 `SHA256SUMS.txt` 파일의 해시(파일의 `bundle_sha256`. 묶인 앱의 `release.json`·정보 화면 값과 같음). 통과 결과는 build_kit당 하나이고, 지금 `sf build-kit`은 같은 버전의 릴리스가 있으면 멈추므로 릴리스당 build_kit도 하나라서 겹치지 않는다. 실패 결과에는 쓰지 않는다. 형식은 `7-cli-spec.md` §5 |
| 릴리스 | `evidence_pack` | → release, path, sha256, summary_path, → previous(선택) | previous가 있으면 차이 보고 포함 (AC-10.5) |

**이벤트 기록.** 도메인정의서 §6.2의 이벤트(문서가 승인됨, 이슈가 병합됨, 시도가 실패함 등)는 `domain_event`(occurred_at, kind, aggregate, aggregate_id, payload JSON)에 쌓습니다. 컨텍스트 사이 통신과 `sf status`의 최근 활동이 이 표를 읽습니다. 22개 집계에 넣지 않은 보조 테이블입니다.

**상태 전이 규칙 위치.** `issue.state` 같은 값의 허용 전이(예: 진행 중 → 검토 대기)는 DB 제약이 아니라 각 컨텍스트의 `domain.py`가 지킵니다(아키텍처 §3.2). DB는 값의 범위와 §4.1의 규칙만 막습니다.

## 4. 공장 DDL (SQLite)

아래 스키마는 `STRICT` 테이블입니다. 열 형식이 다른 값은 저장되지 않습니다. 공장은 Django를 쓰지 않으므로 이 파일(`sf/adapters/schema.sql`, 저장소 문서의 `schema.sql`과 같은 내용)이 스키마의 원본이고, 버전은 `PRAGMA user_version`으로 관리합니다. 지금 버전은 2입니다(§4.3).

### 4.1 BR → 제약조건 대응표

| BR | DB에서 막는 방법 | DB 밖에서 막는 곳 |
| --- | --- | --- |
| BR-01 ID 유일 | `spec_item` UNIQUE (package_id, item_key) | `sf check` R-01 |
| BR-05 점검 후 이슈 | - | 작업 컨텍스트 서비스가 최신 `spec_check.verdict='pass'`와 package_hash 일치 확인 |
| BR-08 선행 이슈 | `issue_dependency` 자기 참조 CHECK | 순환 검사는 서비스, R-08 |
| BR-10 재시도 상한 | `attempt.counted`, `attempt.role` | 서비스가 단계(role)별 counted=1인 실패 수로 판단 |
| BR-11 원본 출력 | `check_result.output_path` NOT NULL | 관문 서비스 |
| BR-14 승인 무효 | `approval.invalidated_at` | 승인 서비스가 target_hash 비교. backend 승인은 `target_ref` 커밋 뒤로 바뀐 파일 목록도 본다 |
| BR-15 반려 사유 | `approval` CHECK | - |
| BR-16 수동 확인 | `approval_check_item` 건너뜀 의견 CHECK | 승인 서비스가 항목 수 확인 |
| BR-17 final 후 빌드 | `release.final_approval_id` NOT NULL FK | 릴리스 서비스가 유효 여부 확인 |
| BR-20 기록 보존 | 기록성 테이블 DELETE 금지 트리거, 판정 테이블 UPDATE 금지 트리거 | - |
| BR-22 추적성 | `trace_link` 대상 하나 CHECK | 관문 검사 11 |
| BR-23 사람 작성 | `attempt.author` | 증거 생성 |
| BR-28 라이선스 | `sbom_component.verdict` CHECK | 빌드 묶음 생성 서비스 |

### 4.2 DDL

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA user_version = 2;

-- 명세
CREATE TABLE spec_package (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  name TEXT NOT NULL UNIQUE, root_path TEXT NOT NULL,
  content_hash TEXT, current_version TEXT
) STRICT;

CREATE TABLE spec_document (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  package_id TEXT NOT NULL REFERENCES spec_package(id) ON DELETE RESTRICT,
  kind TEXT NOT NULL CHECK (kind IN ('domain','prd','scenario','wireframe','architecture','erd','swagger','plan')),
  version TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','reviewed','approved','needs_recheck')),
  prev_document_id TEXT REFERENCES spec_document(id) ON DELETE RESTRICT,
  UNIQUE (package_id, kind, version)
) STRICT;

CREATE TABLE review (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  document_id TEXT NOT NULL REFERENCES spec_document(id) ON DELETE RESTRICT,
  reviewer_model TEXT NOT NULL,
  criterion TEXT NOT NULL CHECK (criterion IN ('completeness','clarity','traceability','verifiability','maintainability')),
  score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
  finding_count INTEGER NOT NULL DEFAULT 0, report_path TEXT NOT NULL
) STRICT;

CREATE TABLE spec_item (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  package_id TEXT NOT NULL REFERENCES spec_package(id) ON DELETE RESTRICT,
  document_id TEXT NOT NULL REFERENCES spec_document(id) ON DELETE RESTRICT,
  item_key TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('BR','FR','US','SC','WF','ENT','API','T')),
  title TEXT NOT NULL, content_hash TEXT NOT NULL, line INTEGER,
  UNIQUE (package_id, item_key)
) STRICT;

CREATE TABLE trace_link (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  from_item_id TEXT NOT NULL REFERENCES spec_item(id) ON DELETE CASCADE,
  to_item_id TEXT REFERENCES spec_item(id) ON DELETE CASCADE,
  to_ref TEXT,
  link_kind TEXT NOT NULL CHECK (link_kind IN ('derives','implements','tests','realizes')),
  source TEXT NOT NULL CHECK (source IN ('document','x_req','code_comment')),
  CHECK ((to_item_id IS NULL) <> (to_ref IS NULL))
) STRICT;

CREATE TABLE spec_check (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  package_id TEXT NOT NULL REFERENCES spec_package(id) ON DELETE RESTRICT,
  package_hash TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('pass','fail')),
  violation_count INTEGER NOT NULL DEFAULT 0, report_path TEXT NOT NULL
) STRICT;

-- 작업
CREATE TABLE issue (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  package_id TEXT NOT NULL REFERENCES spec_package(id) ON DELETE RESTRICT,
  task_key TEXT NOT NULL, github_number INTEGER, title TEXT NOT NULL,
  area TEXT NOT NULL CHECK (area IN ('db','be','fe','pkg','qa')),
  state TEXT NOT NULL DEFAULT 'waiting'
    CHECK (state IN ('waiting','ready','in_progress','review','done','needs_human')),
  retry_count INTEGER NOT NULL DEFAULT 0, branch TEXT, pr_number INTEGER, synced_at TEXT,
  UNIQUE (package_id, task_key),
  UNIQUE (package_id, github_number)
) STRICT;

CREATE TABLE issue_dependency (
  issue_id TEXT NOT NULL REFERENCES issue(id) ON DELETE CASCADE,
  depends_on_id TEXT NOT NULL REFERENCES issue(id) ON DELETE CASCADE,
  PRIMARY KEY (issue_id, depends_on_id),
  CHECK (issue_id <> depends_on_id)
) STRICT;

CREATE TABLE model_profile (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  name TEXT NOT NULL, model_hash TEXT NOT NULL, quantization TEXT NOT NULL,
  context_length INTEGER NOT NULL, sampling TEXT NOT NULL CHECK (json_valid(sampling)),
  license TEXT NOT NULL, model_card_path TEXT NOT NULL,
  UNIQUE (model_hash, quantization, context_length, sampling)
) STRICT;

CREATE TABLE attempt (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  issue_id TEXT NOT NULL REFERENCES issue(id) ON DELETE RESTRICT,
  seq INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('test','implement')),
  author TEXT NOT NULL CHECK (author IN ('agent','human')),
  model_profile_id TEXT REFERENCES model_profile(id) ON DELETE RESTRICT,
  prompt_version TEXT, prompt_path TEXT, response_path TEXT,
  outcome TEXT CHECK (outcome IN ('pass','fail','aborted')),
  counted INTEGER NOT NULL DEFAULT 1 CHECK (counted IN (0,1)),
  started_at TEXT NOT NULL, ended_at TEXT,
  UNIQUE (issue_id, seq),
  CHECK (author = 'human' OR model_profile_id IS NOT NULL)
) STRICT;

-- 실행
CREATE TABLE run (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  run_key TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('run','gate','build','replay','bench')),
  device TEXT NOT NULL, commit_sha TEXT,
  started_at TEXT NOT NULL, ended_at TEXT,
  verdict TEXT CHECK (verdict IN ('pass','fail','needs_human'))
) STRICT;

CREATE TABLE gate_result (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  run_id TEXT NOT NULL REFERENCES run(id) ON DELETE RESTRICT,
  attempt_id TEXT REFERENCES attempt(id) ON DELETE RESTRICT,
  gate TEXT NOT NULL CHECK (gate IN ('issue','backend','build','e2e')),
  commit_sha TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('pass','fail')),
  CHECK (gate <> 'issue' OR attempt_id IS NOT NULL)
) STRICT;

CREATE TABLE check_result (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  gate_result_id TEXT NOT NULL REFERENCES gate_result(id) ON DELETE RESTRICT,
  check_no INTEGER NOT NULL CHECK (check_no BETWEEN 1 AND 17),
  check_name TEXT NOT NULL, tool TEXT NOT NULL, tool_version TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('pass','fail','warn')),
  metric TEXT, output_path TEXT NOT NULL,
  UNIQUE (gate_result_id, check_no)
) STRICT;

-- 승인
CREATE TABLE approval (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  stage TEXT NOT NULL CHECK (stage IN ('domain','prd','scenario','wireframe','architecture','erd','swagger','plan','backend','final')),
  target_kind TEXT NOT NULL CHECK (target_kind IN ('document','commit')),
  target_ref TEXT NOT NULL, target_hash TEXT NOT NULL,
  approver TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('approved','rejected')),
  comment TEXT, decided_at TEXT NOT NULL, invalidated_at TEXT,
  CHECK (decision <> 'rejected' OR coalesce(length(trim(comment)), 0) > 0)
) STRICT;

CREATE TABLE approval_finding (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  approval_id TEXT NOT NULL REFERENCES approval(id) ON DELETE RESTRICT,
  review_id TEXT REFERENCES review(id) ON DELETE RESTRICT,
  finding_text TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('applied','not_applied')),
  reason TEXT,
  CHECK (decision = 'applied' OR coalesce(length(trim(reason)), 0) > 0)
) STRICT;

CREATE TABLE approval_check_item (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  approval_id TEXT NOT NULL REFERENCES approval(id) ON DELETE RESTRICT,
  item_no INTEGER NOT NULL, item_text TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('pass','fail','skipped')),
  comment TEXT,
  created_issue_id TEXT REFERENCES issue(id) ON DELETE RESTRICT,
  UNIQUE (approval_id, item_no),
  CHECK (result <> 'skipped' OR coalesce(length(trim(comment)), 0) > 0)
) STRICT;

-- 릴리스
CREATE TABLE release (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  package_id TEXT NOT NULL REFERENCES spec_package(id) ON DELETE RESTRICT,
  version TEXT NOT NULL, commit_sha TEXT NOT NULL,
  final_approval_id TEXT NOT NULL REFERENCES approval(id) ON DELETE RESTRICT,
  status TEXT NOT NULL DEFAULT 'kit_created'
    CHECK (status IN ('kit_created','building','build_failed','ready','delivered')),
  UNIQUE (package_id, version)
) STRICT;

CREATE TABLE build_kit (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  release_id TEXT NOT NULL REFERENCES release(id) ON DELETE RESTRICT,
  path TEXT NOT NULL, sha256 TEXT NOT NULL, python_version TEXT NOT NULL,
  wheel_count INTEGER NOT NULL
) STRICT;

CREATE TABLE sbom_component (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  build_kit_id TEXT NOT NULL REFERENCES build_kit(id) ON DELETE RESTRICT,
  name TEXT NOT NULL, version TEXT NOT NULL, license TEXT,
  source TEXT NOT NULL CHECK (source IN ('wheel','static_asset','generated_code','font')),
  verdict TEXT NOT NULL CHECK (verdict IN ('allowed','conditional','forbidden','unknown'))
) STRICT;

CREATE TABLE build_result (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  build_kit_id TEXT NOT NULL REFERENCES build_kit(id) ON DELETE RESTRICT,
  built_at TEXT NOT NULL, device TEXT, package_sha256 TEXT,
  gate_verdict TEXT NOT NULL CHECK (gate_verdict IN ('pass','fail')),
  smoke_verdict TEXT CHECK (smoke_verdict IN ('pass','fail')),
  imported_at TEXT NOT NULL
) STRICT;

CREATE TABLE release_bundle (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  release_id TEXT NOT NULL UNIQUE REFERENCES release(id) ON DELETE RESTRICT,
  build_result_id TEXT NOT NULL REFERENCES build_result(id) ON DELETE RESTRICT,
  path TEXT NOT NULL, sha256 TEXT NOT NULL
) STRICT;

CREATE TABLE evidence_pack (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
  release_id TEXT NOT NULL UNIQUE REFERENCES release(id) ON DELETE RESTRICT,
  previous_id TEXT REFERENCES evidence_pack(id) ON DELETE RESTRICT,
  path TEXT NOT NULL, sha256 TEXT NOT NULL, summary_path TEXT NOT NULL
) STRICT;

-- 보조: 도메인 이벤트
CREATE TABLE domain_event (
  id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL,
  kind TEXT NOT NULL, aggregate TEXT NOT NULL, aggregate_id TEXT NOT NULL,
  payload TEXT NOT NULL CHECK (json_valid(payload))
) STRICT;

-- BR-20: 기록은 지우거나 덮어쓰지 않는다
CREATE TRIGGER no_delete_attempt BEFORE DELETE ON attempt
  BEGIN SELECT RAISE(ABORT, 'BR-20: attempt is append-only'); END;
CREATE TRIGGER no_delete_gate_result BEFORE DELETE ON gate_result
  BEGIN SELECT RAISE(ABORT, 'BR-20: gate_result is append-only'); END;
CREATE TRIGGER no_change_check_result BEFORE UPDATE ON check_result
  BEGIN SELECT RAISE(ABORT, 'BR-20: check_result is immutable'); END;
CREATE TRIGGER no_delete_check_result BEFORE DELETE ON check_result
  BEGIN SELECT RAISE(ABORT, 'BR-20: check_result is append-only'); END;
CREATE TRIGGER no_delete_approval BEFORE DELETE ON approval
  BEGIN SELECT RAISE(ABORT, 'BR-20: approval is append-only'); END;
CREATE TRIGGER approval_only_invalidate BEFORE UPDATE ON approval
  WHEN NEW.decision IS NOT OLD.decision OR NEW.target_hash IS NOT OLD.target_hash
    OR NEW.approver IS NOT OLD.approver OR NEW.decided_at IS NOT OLD.decided_at
  BEGIN SELECT RAISE(ABORT, 'BR-20: only invalidated_at may change'); END;
CREATE TRIGGER no_change_domain_event BEFORE UPDATE ON domain_event
  BEGIN SELECT RAISE(ABORT, 'BR-20: domain_event is immutable'); END;
CREATE TRIGGER no_delete_domain_event BEFORE DELETE ON domain_event
  BEGIN SELECT RAISE(ABORT, 'BR-20: domain_event is append-only'); END;

CREATE INDEX ix_issue_state ON issue(package_id, state);
CREATE INDEX ix_attempt_issue ON attempt(issue_id);
CREATE INDEX ix_gate_run ON gate_result(run_id);
CREATE INDEX ix_gate_attempt ON gate_result(attempt_id);
CREATE INDEX ix_check_gate ON check_result(gate_result_id);
CREATE INDEX ix_approval_stage ON approval(stage, invalidated_at);
CREATE INDEX ix_trace_from ON trace_link(from_item_id);
CREATE INDEX ix_trace_to ON trace_link(to_item_id);
CREATE INDEX ix_event_time ON domain_event(occurred_at);
```

DB가 막는 규칙은 §4.1 대응표의 "DB에서 막는 방법" 열입니다. 승인이 아직 유효한지(`invalidated_at`이 비어 있고 대상 해시가 같은지)는 승인 컨텍스트의 서비스가 릴리스를 만들기 전에 확인합니다.

### 4.3 스키마 버전과 업그레이드

| 버전 | 바뀐 것 | 관련 |
| --- | --- | --- |
| 1 | 최초 스키마 | T-03 |
| 2 | `gate_result.gate` CHECK에 `'e2e'` 추가 | T-23, PRD §7.2 검사 15·16 |

`sf`는 DB를 열 때 `PRAGMA user_version`을 코드의 기대값(`SCHEMA_VERSION` = 2)과 비교합니다.

- 2면 그대로 연다.
- 1이면 2로 올린다. 올리기 전에 DB 파일을 `<파일>.v1.bak`로 복사한다. 방법은 SQLite 문서에 있는 것 가운데 안전한 것을 쓴다. 기본은 테이블 재작성 절차다. `foreign_keys`를 끈 뒤 한 트랜잭션 안에서 새 `gate_result` 표를 만들어 행을 복사하고 바꾸고, 그 표의 트리거·인덱스를 다시 만들고, `PRAGMA foreign_key_check`가 비어 있는지 확인한다. 끝나면 `user_version`을 2로 바꾸고 `foreign_keys`를 다시 켠다.
- 올린 뒤에도 기존 행, BR-20 보존 트리거 8개, 외래 키, 인덱스 9개가 그대로 있어야 한다. 하나라도 어긋나면 트랜잭션을 되돌리고 종료 3으로 백업 파일 위치를 알린다.
- 그 밖의 버전(0, 3 이상)은 올리지 않고 지금처럼 종료 3(DB 버전 불일치, NFR-15)으로 멈춘다.

## 5. 생성 시스템 공통 데이터 규칙

생성 시스템의 업무 테이블은 프로젝트마다 다르지만, 모든 업무 테이블은 같은 공통 열과 규칙을 따릅니다. 공장은 이 규칙을 Django 추상 모델 `BaseRecord`로 프로젝트 템플릿에 넣습니다.

### 5.1 공통 열 (BaseRecord)

| 열 | 형식 | 의미 | 근거 |
| --- | --- | --- | --- |
| `id` | UUIDField, 기본값 uuid4 | 행 식별자. 엑셀에도 그대로 나간다 | BR-26, AC-16.3 |
| `created_at` | DateTimeField(UTC) | 처음 만든 시각 | - |
| `updated_at` | DateTimeField(UTC) | 마지막 수정 시각. 엑셀 충돌 화면에 표시하고, `row_version`이 같은 행의 양쪽 수정을 가릴 때 파일의 값과 비교한다 (§5.2 4번) | AC-16.4 |
| `updated_source` | CharField | `manual`(화면 입력) 또는 `import:<파일명>` | AC-16.8 |
| `row_version` | PositiveIntegerField | 수정마다 1 증가. 내보낸 파일의 값과 비교해 양쪽 수정을 찾는다. 두 PC가 한 번씩 고치면 값이 같아지므로 `updated_at`과 행을 받은 PC를 함께 본다 (§5.2 4번) | AC-16.4 |
| `is_deleted` | BooleanField | 삭제 표시. 엑셀로 삭제를 전달하려면 행이 남아 있어야 한다 | AC-16.1 |

### 5.2 엑셀 양식과 컬럼 대응 규칙

1. 내보내기 파일의 첫 시트는 데이터, 숨긴 시트 `_meta`에 양식 이름·양식 버전·내보낸 PC 이름·내보낸 시각을 둔다. 파일 이름은 `화면명_v양식버전_날짜.xlsx` (AC-16.7).
2. 데이터 시트의 앞 열은 항상 `id`, `row_version`, `updated_at`이고, 잠금 스타일로 표시한다. 사람이 고칠 열은 그 뒤에 온다.
3. 엑셀 열 이름과 모델 필드의 대응은 앱의 `excel/` 양식 정의 한 곳에 둔다(아키텍처 §3.1). 프로젝트 ERD 문서의 "엑셀 양식과 컬럼 대응" 표가 그 원본이다 (PRD §6.2).
4. 가져오기는 행마다 `id`와 `row_version`으로 나뉜다. 새 `id`면 추가하고 파일의 `row_version`을 이어받는다(비었으면 1). 내 DB의 `row_version`이 더 크면 양쪽에서 고친 것이므로 충돌이고, 사용자가 고른다 (WF-S04). 파일의 값이 더 크면 상대 PC에서 더 고친 것이므로 역시 충돌로 묻고, 열 값이 모두 같을 때만 변화 없음. 파일의 값이 없거나 DB에 담지 못할 만큼 크면 거부. 버전과 값이 모두 같으면 변화 없음. 반영한 행의 `row_version`은 DB와 파일 가운데 큰 값 + 1. 버전이 같고 값이 다르면 다음 순서로 정한다.
   - 파일의 `updated_at`이 DB와 같으면(엑셀 반올림 오차 1ms까지) 이 DB가 내보낸 상태를 고친 것이므로 갱신.
   - 다르더라도 파일과 같은 PC에서 받은 행이면 갱신. DB 행의 `updated_source`가 `import:<파일명>`이고, 그 파일명·같은 양식으로 반영된 `core_import_log`가 하나 이상 있으며 그 `source_pc`가 모두 지금 파일의 `source_pc`와 같을 때다.
   - 그 밖(직접 입력한 행, 다른 PC에서 받았거나 기록이 없는 행, `source_pc`가 빈 파일, 파일의 `updated_at`이 비었거나 읽을 수 없음)은 충돌.
5. 양식 버전이 다르면 안내 후 거부한다 (BR-26, AC-16.5). 열 이름이 바뀌는 모델 변경은 양식 버전을 올린다.
6. 값만 읽고 수식은 실행하지 않는다 (BR-27, NFR-07). `=`로 시작하는 값을 내보낼 때는 앞에 `'`를 붙여 수식 삽입을 막는다. xlsx에 담을 수 없는 제어 문자는 엑셀 표기 `_xHHHH_`로 적고 가져올 때 되돌린다.

### 5.3 마이그레이션·백업 규칙

- 마이그레이션은 Django 마이그레이션만 쓴다. 데이터를 잃는 변경(열 삭제, 형식 축소)은 두 릴리스에 걸쳐 나눈다. 새 열 추가 → 다음 릴리스에서 이전 열 삭제.
- launcher는 적용할 마이그레이션이 있을 때 SQLite 온라인 백업 API로 파일을 복사한 뒤 적용한다. 엑셀 반영 전에도 같은 방식으로 백업한다 (BR-25). 백업 이름은 `db_<앱버전>_<시각>.sqlite3`, 최근 10개만 남긴다 (AC-15.7).
- 마이그레이션이 실패하면 백업으로 되돌리고 서버를 띄우지 않으며, 오류 로그에 이유를 남긴다.
- 더 낮은 앱 버전으로는 같은 데이터 폴더를 열지 않는다 (`core_app_info.schema_version` 비교).

## 6. 생성 시스템 공통 테이블과 업무 테이블 견본

생성 시스템의 스키마 원본은 Django 모델입니다. SQL은 `manage.py sqlmigrate`로 만들어 `docs/schema.sql`에 넣고, 관문이 둘의 차이를 검사합니다(§7). 모든 프로젝트에 들어가는 공통 부분은 아래와 같습니다.

| 테이블 | 용도 | 주요 열 |
| --- | --- | --- |
| `core_app_info` | 행 하나. 정보 화면과 버전 확인 (AC-17.4, WF-S06) | app_version, commit_sha, bundle_sha256, schema_version, form_version, installed_at |
| `core_import_log` | 엑셀 가져오기 한 번 = 행 하나 (WF-S03) | file_name, form_name, form_version, source_pc, rows_total, rows_added, rows_updated, rows_rejected, rows_conflict, backup_name, status |
| `core_import_issue` | 거부·충돌 행. 오류 목록 엑셀의 원본 (AC-16.2) | → import_log, row_number, record_id, kind(rejected·conflict), br_id, message, resolution |
| `core_backup` | 백업 목록과 되돌리기 (AC-15.7, WF-S05) | file_name, reason(migration·import·restore·manual), app_version, size_bytes, sha256 |

```python
# backend/apps/core/models.py (공장 템플릿이 생성, 에이전트 수정 금지)
import uuid
from django.db import models


class BaseRecord(models.Model):
    """모든 업무 테이블의 공통 열 (ERD §5.1)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_source = models.CharField(max_length=255, default="manual")
    row_version = models.PositiveIntegerField(default=1)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        abstract = True


class ImportLog(models.Model):
    """엑셀 가져오기 한 번의 기록 (WF-S03)."""

    class Status(models.TextChoices):
        PREVIEW = "preview"
        APPLIED = "applied"
        CANCELLED = "cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    file_name = models.CharField(max_length=255)
    form_name = models.CharField(max_length=100)
    form_version = models.PositiveIntegerField()
    source_pc = models.CharField(max_length=100)
    rows_total = models.PositiveIntegerField(default=0)
    rows_added = models.PositiveIntegerField(default=0)
    rows_updated = models.PositiveIntegerField(default=0)
    rows_rejected = models.PositiveIntegerField(default=0)
    rows_conflict = models.PositiveIntegerField(default=0)
    backup_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREVIEW)

    class Meta:
        db_table = "core_import_log"
```

`core_app_info`, `core_import_issue`, `core_backup`도 같은 파일에 같은 방식으로 둡니다. 기록성 테이블이므로 BaseRecord를 상속하지 않습니다.

**업무 테이블 견본.** 실제 업무 테이블은 각 프로젝트의 도메인정의서에서 나옵니다. 아래는 예시 프로젝트 교육 이수 관리의 수강 기록(`edu:ENT-02`, 가상 예)으로 모양만 보여 줍니다. 업무 규칙 `edu:BR-02`(종료일 ≥ 시작일)가 제약조건으로 옮겨진 모습도 함께 보입니다.

```python
# backend/apps/records/models.py
from django.db import models
from apps.core.models import BaseRecord


class Record(BaseRecord):
    """ENT-02 수강 기록. 관련: FR-03, BR-02."""

    class State(models.TextChoices):
        COMPLETED = "completed", "이수"
        NOT_COMPLETED = "not_completed", "미이수"

    employee_no = models.CharField(max_length=20)          # 사번 (사람이 읽는 키의 일부)
    employee_name = models.CharField(max_length=50)
    course = models.ForeignKey("courses.Course", on_delete=models.PROTECT)
    start_date = models.DateField()
    end_date = models.DateField()
    state = models.CharField(max_length=20, choices=State.choices, default=State.NOT_COMPLETED)

    class Meta:
        db_table = "records_record"
        indexes = [models.Index(fields=["course", "state"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="record_end_after_start",  # BR-02
            ),
        ]
```

업무 테이블을 만들 때 지킬 것은 네 가지입니다. BaseRecord를 상속합니다. 사람이 읽는 키가 필요하면 UUID와 별도의 유일 열로 둡니다. 모델 docstring에 ENT ID와 관련 FR·BR을 적습니다. DB로 막을 수 있는 BR은 제약조건으로도 막고, 같은 규칙의 검증은 서비스에도 둡니다(화면·엑셀 오류 문구를 내기 위해, 아키텍처 §3.1).

## 7. ERD-코드 동기화 관문과 추적성

ERD와 코드가 어긋나면 이슈 관문이 실패합니다(F-08). 문서를 고치는 변경은 같은 PR에 들어야 합니다(BR-22, AC-08.3). 아래 검사는 PRD §7.2의 검사 6(마이그레이션), 11(추적성), 12(문서 동기화)를 구체화한 것입니다.

| 검사 | 방법 | 실패 조건 | PRD §7.2 |
| --- | --- | --- | --- |
| 마이그레이션 누락 | `manage.py makemigrations --check --dry-run` | 모델과 마이그레이션이 다름 | 6 |
| 스키마 문서 차이 | 빈 SQLite에 마이그레이션을 적용한 뒤 `sqlite_schema`를 정렬해 `docs/schema.sql`과 비교 | 테이블·열·제약·인덱스 차이 1개 이상 | 12 |
| ENT 추적 | 모델 docstring의 ENT ID를 명세 항목과 대조 | 명세에 없는 모델, 모델이 없는 ENT | 11 |
| BaseRecord 상속 | 정적 검사 (core 외 앱의 모델) | 상속하지 않은 업무 모델 | 11 |
| 엑셀 양식 | 양식 정의의 열과 모델 필드 대조 | 없는 필드를 가리키는 열, 열 변경 후 양식 버전 그대로 | 12 |
| 공장 스키마 | `sf` 시작 때 `PRAGMA user_version`과 코드의 기대값 비교 | 1이면 2로 올리고(§4.3), 그 밖에 값이 다르면 종료 코드 3과 안내 (NFR-15) | - |

**추적 경로.** 업무 규칙 하나는 다음 경로로 끝까지 따라갑니다. BR-xx(도메인정의서) → FR-xx(PRD) → ENT-xx(이 문서) → API-xx(스웨거) → 모델·서비스 코드 → 테스트. 각 화살표가 `trace_link` 행 하나이고, `sf impact <ID>`가 이 연결을 따라갑니다(F-18).

## 8. 열린 질문

| # | 질문 | 현재안 |
| --- | --- | --- |
| E-1 | 공장 스키마를 올릴 때 마이그레이션 도구를 쓸지, `user_version`별 SQL 파일로 충분한지 | SQL 파일. 의존성 추가 없음 |
| E-2 | 엑셀 충돌 판단을 `row_version`만으로 할지, 열 단위 비교까지 할지 | 행 단위. `row_version`이 같고 값이 다르면 `updated_at`과 행을 받은 PC로 가린다 (§5.2 4번). 열 단위는 화면에서 두 값을 나란히 보여 주는 것으로 대신 (WF-S04) |
| E-3 | 삭제 표시(`is_deleted`)된 행을 언제 실제로 지울지 | 지우지 않음. 업무별 보존 기간이 정해지면 정리 명령 추가 |
| E-4 | 감사 이력(누가 무엇을 바꿨는지)을 행 단위로 남길 필요가 있는지 | 로컬 단일 사용자라 `updated_source`만 둔다. 한수원 업무별 요구가 있으면 `core_change_log` 추가 |

## 변경 이력

| 버전 | 날짜 | 내용 |
| --- | --- | --- |
| v0.1 | 2026-12-17 | 최초 초안 |
| v0.2 | 2026-12-17 | 정합성 수정: 문서 머리 표 통일, 기준 문서 버전 갱신, 파일명 `6-erd.md`·`schema.sql`과 다음 문서 순서(스웨거 → 실행계획) 반영. "집합체" → "애그리게이트", 애그리게이트 이름을 도메인정의서와 같게(이슈 → 작업, 납품 → 릴리스). **도메인정의서와 맞춤:** 문서 상태에 `needs_recheck`, 이슈 영역을 DB·BE·FE·PKG·QA로, 평가 테이블명 `spec_evaluation` → `review`, 릴리스 상태 열 추가, 시도에 역할·모델 프로필·프롬프트 버전 추가(`model_profile` 테이블 신설), 실행을 RUN-ID 단위로 바꾸고 관문 결과에 시도 연결, 수동 확인 목록 `approval_check_item` 신설(평가 지적과 분리), 명세 점검 기록 `spec_check` 신설(BR-05). BR → 제약조건 대응표와 BR-20 보존 트리거 추가. 데이터 도메인 정의와 상태 코드 대응표 추가. 공장 ERD를 mermaid erDiagram으로. trace_link 근거를 BR-05 → BR-22로 정정. 엑셀 파일 이름 규칙을 PRD와 같게. 업무 테이블 견본을 edu-record 예시로 바꾸고 BR → CheckConstraint 예 추가. 관문 검사를 PRD §7.2 번호와 연결. 본문 문체 통일, 오탈자(잏금) 수정 |
| v0.2 (보완) | 2026-12-20 | §4.1 대응표의 BR-14 보완(T-22): backend 승인은 승인 커밋 뒤로 바뀐 파일도 본다. 표와 열은 바꾸지 않음 |
| v0.2 (보완 2) | 2026-12-22 | `sf gate e2e` 반영(T-23, 사람 결정): `gate_result.gate`에 `e2e` 추가, 스키마 버전 1 → 2, §4.3 스키마 버전과 v1 → v2 업그레이드 규칙(백업 `.v1.bak`, 데이터·보존 트리거·외래 키·인덱스 유지). `schema.sql`도 같게 고침 |
| v0.2 (보완 3) | 2026-12-22 | `sf build-kit` 반영(T-26, 사람 결정): §3 `build_kit.sha256`은 SHA256SUMS 파일의 해시, `sbom_component.source` 값의 쓰임, 묶음을 멈추면 `sbom_component`에 쓰지 않음, 쓰임(runtime·build·gate)·메타데이터 라이선스·승인자는 `sbom.json`에만. 스키마는 바꾸지 않음 |
| v0.2 (보완 4) | 2026-12-22 | 빌드 결과 가져오기 반영(T-27): §3 `build_result` 열의 뜻(device = 빌드 PC 메모, package_sha256 = `package-SHA256SUMS.txt`의 해시, gate_verdict = 빌드 전체 판정, smoke_verdict = 검사 17, 통과 결과는 build_kit당 하나, 실패 뒤 다시 빌드한 결과는 받음), `release.status` 전이(`kit_created` → `ready`·`build_failed`, 마지막 결과를 따름. 증거 묶음 T-29는 상태를 바꾸지 않고 `building`은 쓰지 않음, 구현 때 사용자 결정). 표·열·DDL은 바꾸지 않음(스키마 버전 그대로) |
| v0.2 (보완 5) | 2026-12-22 | 반입 묶음 반영(T-28, F-17): §3 `release_bundle`은 통과한 빌드 결과를 가져올 때 같은 트랜잭션에서 쓴다. path는 반입 묶음 폴더 이름, sha256은 그 `SHA256SUMS.txt` 파일의 해시(사용자 결정). `release` 전이의 `ready` 설명에 같은 내용. 표·열·DDL은 바꾸지 않음(스키마 버전 그대로) |
| v0.2 (보완 6) | 2026-12-24 | §5.2 내보내기: xlsx에 담을 수 없는 제어 문자의 표기(T-17). 메모에 이런 글자가 있으면 내보내기가 500으로 끝나던 결함을 고침 |
