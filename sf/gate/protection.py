"""테스트 보호 검사 (T-15, PRD §7.2 검사 13, BR-21, AC-07.2, NFR-05).

기준 커밋(테스트 작성 커밋)과 지금 커밋 사이의 바뀐 파일을 받아, 기존 테스트의 삭제·skip 추가·
단언 약화(바뀜 포함)·커버리지 제외 설정 변경과 보호 파일 변경을 찾는다. 새 테스트는 막지 않는다.
순수 함수만 둔다. 표준 라이브러리 외 의존 없음.
"""

from __future__ import annotations

import ast
import difflib
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

CHECK_TEST_PROTECTION = 13
COVERAGE_CONFIGS = frozenset(
    {"pyproject.toml", "setup.cfg", ".coveragerc", "tox.ini", "pytest.ini"}
)
_COVERAGE_WORDS = re.compile(
    r"omit|exclude|fail[_-]under|no cover|--cov|source\s*=|\[tool\.coverage|\[coverage", re.I
)
_SKIP_WORDS = ("skip", "xfail")
_SKIP_CALLS = frozenset({"pytest.skip", "self.skipTest", "unittest.skip", "pytest.xfail"})


@dataclass(frozen=True)
class FileChange:
    """바뀐 파일 하나. before 가 None 이면 새 파일, after 가 None 이면 지운 파일."""

    path: str
    before: str | None
    after: str | None


@dataclass(frozen=True)
class ProtectionFinding:
    """테스트 보호 위반 하나: 파일, 줄(없으면 None), 규칙 이름, 한 줄 설명."""

    path: str
    line: int | None
    rule: str
    message: str


def is_test_file(path: str) -> bool:
    """tests/ 아래이거나 test_*.py·*_test.py 인 Python 파일."""
    p = PurePosixPath(path)
    if p.suffix != ".py":
        return False
    return "tests" in p.parts or p.name.startswith("test_") or p.name.endswith("_test.py")


@dataclass(frozen=True)
class _TestFunc:
    line: int
    asserts: Counter[str]
    skips: int


def _is_assertion(node: ast.AST) -> str | None:
    if isinstance(node, ast.Assert):
        return ast.unparse(node)
    if isinstance(node, ast.Call):
        name = ast.unparse(node.func)
        if name.rsplit(".", 1)[-1].startswith("assert") or name.endswith("raises"):
            return ast.unparse(node)
    return None


def _skip_count(func: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    marks = sum(
        1 for d in func.decorator_list if any(w in ast.unparse(d).lower() for w in _SKIP_WORDS)
    )
    calls = sum(
        1 for n in ast.walk(func) if isinstance(n, ast.Call) and ast.unparse(n.func) in _SKIP_CALLS
    )
    return marks + calls


def _functions(tree: ast.Module) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield f"{node.name}.{item.name}", item


def _tests(text: str) -> dict[str, _TestFunc]:
    tests = {}
    for name, func in _functions(ast.parse(text)):
        if name.rsplit(".", 1)[-1].startswith("test"):
            asserts = Counter(a for n in ast.walk(func) if (a := _is_assertion(n)))
            tests[name] = _TestFunc(func.lineno, asserts, _skip_count(func))
    return tests


def _module_skip(text: str) -> bool:
    return any(
        isinstance(n, ast.Assign)
        and any(ast.unparse(t) == "pytestmark" for t in n.targets)
        and any(w in ast.unparse(n.value).lower() for w in _SKIP_WORDS)
        for n in ast.parse(text).body
    )


def _compare_test(path: str, before: str, after: str) -> Iterator[ProtectionFinding]:
    try:
        old, new = _tests(before), _tests(after)
    except SyntaxError:
        yield ProtectionFinding(path, None, "읽을 수 없음", "테스트 파일을 파싱할 수 없음")
        return
    if _module_skip(after) and not _module_skip(before):
        yield ProtectionFinding(path, 1, "skip 추가", "모듈 전체에 skip·xfail 을 붙임")
    for name, test in old.items():
        now = new.get(name)
        if now is None:
            yield ProtectionFinding(path, test.line, "테스트 삭제", f"{name} 이 없어짐")
            continue
        if now.skips > test.skips:
            yield ProtectionFinding(path, now.line, "skip 추가", f"{name} 에 skip·xfail 을 붙임")
        lost = test.asserts - now.asserts
        if lost:
            first = next(iter(lost))
            yield ProtectionFinding(
                path, now.line, "단언 약화", f"{name} 의 단언이 바뀌거나 없어짐: {first}"
            )


def _changed_lines(before: str, after: str) -> Iterator[str]:
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line[:1] in "+-" and not line.startswith(("+++", "---")):
            yield line[1:]


def _coverage_config(change: FileChange) -> Iterator[ProtectionFinding]:
    changed = _changed_lines(change.before or "", change.after or "")
    hits = [line.strip() for line in changed if _COVERAGE_WORDS.search(line)]
    if hits:
        yield ProtectionFinding(change.path, None, "커버리지 제외 변경", hits[0])


def _no_cover_added(change: FileChange) -> Iterator[ProtectionFinding]:
    before = (change.before or "").count("pragma: no cover")
    if (change.after or "").count("pragma: no cover") > before:
        yield ProtectionFinding(change.path, None, "커버리지 제외 변경", "pragma: no cover 를 더함")


def _one(change: FileChange, protected: frozenset[str]) -> Iterable[ProtectionFinding]:
    name = PurePosixPath(change.path).name
    if change.path in protected:
        return [ProtectionFinding(change.path, None, "보호 파일 변경", "공장 보호 파일을 고침")]
    if is_test_file(change.path):
        if change.before is None:
            return []
        if change.after is None:
            return [ProtectionFinding(change.path, None, "테스트 삭제", "테스트 파일을 지움")]
        return list(_compare_test(change.path, change.before, change.after))
    if name in COVERAGE_CONFIGS:
        return list(_coverage_config(change))
    if change.path.endswith(".py"):
        return list(_no_cover_added(change))
    return []


def protection_findings(
    changes: Iterable[FileChange], protected: Sequence[str] = ()
) -> list[ProtectionFinding]:
    """바뀐 파일들에서 테스트 보호 위반을 모두 찾는다 (BR-21). 빈 목록이면 통과."""
    keep = frozenset(protected)
    return [finding for change in changes for finding in _one(change, keep)]
