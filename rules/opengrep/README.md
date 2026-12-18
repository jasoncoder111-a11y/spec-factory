# Opengrep 자체 규칙 (기획서 D-09, PRD §7.2 검사 7)

생성 시스템(Django 백엔드)에 적용하는 공장 자체 보안 규칙입니다. Semgrep 관리 규칙은 상업 제공에 라이선스가 필요해서 쓰지 않습니다.

- 규칙 하나에 파일 둘: `<규칙>.yaml`(규칙)과 `<규칙>.py`(시험). 시험 파일의 `# ruleid: <id>` 다음 줄은 걸려야 하고, `# ok: <id>` 다음 줄은 걸리면 안 됩니다.
- 시험: `opengrep scan --test rules/opengrep` (공장 테스트 `tests/test_t19_opengrep_rules.py`가 돌림).
- 관문 검사 7(이슈 관문·백엔드 마감 관문)은 `opengrep scan --config rules/opengrep --error`로 생성 시스템 `backend/`를 검사합니다. 심각도는 모두 ERROR(높음)입니다.
