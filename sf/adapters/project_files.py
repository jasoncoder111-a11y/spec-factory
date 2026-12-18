"""프로젝트 템플릿 파일 어댑터: ProjectFiles 구현 (T-07, 아키텍처 §7.2).

원본은 공장 저장소의 templates/project/ 이고, 자리표시자 {{project}} 를 이름으로 바꾼다.
"""

from __future__ import annotations

from pathlib import Path

PLACEHOLDER = "{{project}}"
# 공장 저장소에서 도구를 돌리면 템플릿 안에 생기는 캐시. 템플릿의 일부가 아니다.
SKIPPED_DIRS = frozenset({".ruff_cache", ".mypy_cache", ".pytest_cache", "__pycache__", ".venv"})


class TemplateProjectFiles:
    """템플릿 폴더의 파일을 모두 텍스트(UTF-8)로 복사한다."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def is_empty(self, target: Path) -> bool:
        if not target.exists():
            return True
        return target.is_dir() and not any(target.iterdir())

    def create(self, target: Path, project: str) -> dict[str, str]:
        written: dict[str, str] = {}
        for source in sorted(self._root.rglob("*")):
            rel = source.relative_to(self._root)
            if not source.is_file() or SKIPPED_DIRS & set(rel.parts):
                continue
            text = source.read_text(encoding="utf-8").replace(PLACEHOLDER, project)
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
            written[rel.as_posix()] = text
        return written
