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
