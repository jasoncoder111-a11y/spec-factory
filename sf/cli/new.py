"""sf new: 프로젝트 생성 조립과 WF-F01 출력 (T-07, F-01, AC-01.1~01.4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sf.adapters.git import GitCli
from sf.adapters.project_files import TemplateProjectFiles
from sf.adapters.store import SchemaVersionError, SqliteSpecRepository, open_store
from sf.cli.output import Item, Report
from sf.spec.domain import ProjectFolderNotEmpty, ProjectNameTaken
from sf.spec.ports import GitHubRepos
from sf.spec.services import ProjectPorts, ProjectResult, create_project

EXIT_USAGE = 3
NEXT_AFTER_NEW = "notes/ 에 인터뷰 메모를 넣고 sf draft domain"
NEXT_GITHUB_LATER = "연결되면 sf sync"


@dataclass(frozen=True)
class NewEnv:
    """sf new 조립에 필요한 바깥 값: DB 경로, 템플릿 원본, 시계."""

    db_path: Path
    template_root: Path
    clock: Callable[[], datetime]


def _shown(target: Path) -> str:
    return str(target) if target.is_absolute() else f"./{target}"


def _usage_error(report: Report, message: str, next_step: str) -> None:
    report.items.append(Item("fail", message))
    report.next = next_step
    report.exit_code = EXIT_USAGE


def run_new(
    report: Report, name: str, target: Path, github: GitHubRepos | None, env: NewEnv
) -> None:
    """프로젝트를 만들고 결과를 report 에 채운다. 거부는 종료 코드 3."""
    env.db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = open_store(env.db_path)
    except SchemaVersionError as exc:
        _usage_error(
            report,
            f"DB 스키마 버전 불일치: 현재 {exc.current}, 기대 {exc.expected} ({env.db_path})",
            "이 버전의 sf에 맞는 DB를 쓰거나 SF_DB로 다른 경로를 지정한 뒤 다시 실행",
        )
        return
    ports = ProjectPorts(
        SqliteSpecRepository(conn), TemplateProjectFiles(env.template_root), GitCli(), github
    )
    try:
        result = create_project(ports, name, target, clock=env.clock)
    except ProjectFolderNotEmpty:
        _usage_error(
            report,
            f"이미 있는 폴더입니다: {_shown(target)}",
            "다른 이름을 쓰거나 폴더를 옮기세요",
        )
        return
    except ProjectNameTaken:
        _usage_error(report, f"이미 등록된 프로젝트 이름입니다: {name}", "다른 이름을 쓰세요")
        return
    finally:
        conn.close()
    _report_created(report, result)


def _report_created(report: Report, result: ProjectResult) -> None:
    """WF-F01 판정 줄. GitHub 연결 실패는 [주의]이고 종료 코드는 0 (AC-01.4)."""
    items = [
        Item(
            "pass",
            f"docs/ 문서 템플릿 {result.documents}종",
            ("1-domain-definition.md … 7-swagger.json, 8-plan.md",),
        ),
        Item("pass", "지침 파일 AGENTS.md, backend/AGENTS.md, frontend/AGENTS.md"),
        Item("pass", "구조 규칙 backend/.importlinter (아키텍처 문서 승인 후 채움)"),
    ]
    if result.github == "linked":
        items.append(
            Item(
                "pass",
                "로컬 저장소 초기화, GitHub 비공개 저장소 연결",
                (f"{result.github_url} (private)",),
            )
        )
    elif result.github == "unavailable":
        items.append(Item("pass", "로컬 저장소 초기화"))
        items.append(Item("warn", "GitHub 연결 실패 — 로컬 저장소만 만들었습니다"))
    else:
        items.append(Item("pass", "로컬 저장소 초기화 (GitHub 연결 안 함: --no-github)"))
    items.append(Item("pass", "packaging/build.ps1, 라이선스 허용 목록"))
    report.items.extend(items)
    report.next = NEXT_GITHUB_LATER if result.github == "unavailable" else NEXT_AFTER_NEW
    report.data = {
        "path": str(result.root),
        "documents": result.documents,
        "github": result.github,
        "github_url": result.github_url,
    }
