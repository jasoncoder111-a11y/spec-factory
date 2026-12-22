"""추적표: 명세 항목 → 코드 위치 → 시험 판정 (T-29, F-10, AC-10.1, PRD §7.4). 모두 순수 함수다.

시험과 코드는 docstring·주석·본문에 적은 명세 ID 로 잇는다. 넓게 이으면 증거가 부풀려지므로,
시험 함수에는 종류(BR·FR·US 등)마다 가장 가까운 글의 ID 만 준다: 함수의 글, 없으면 감싼 클래스의
머리글(docstring 과 앞 주석), 그것도 없으면 모듈의 머리글.
"""

from __future__ import annotations

import ast
import re

# JUnit 은 공장이 띄운 pytest 가 쓴 파일이다. 외부에서 받은 XML 이 아니다.
import xml.etree.ElementTree as ElementTree  # nosec B405
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

TestVerdict = Literal["pass", "fail", "skipped"]
VERDICT_TEXT = {"pass": "통과", "fail": "실패", "none": "없음"}
_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(BR|FR|US|SC|WF|ENT|API)-(\d+)(?![0-9A-Za-z_])"
    r"(?:\s*~\s*(?:\1-)?(\d+)(?![0-9A-Za-z_]))?"
)
_MAX_RANGE = 200
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class TraceItem:
    """명세 항목 하나 (ERD spec_item)."""

    key: str
    kind: str
    title: str
    hash: str


@dataclass(frozen=True)
class TestCase:
    """시험 하나. 매개변수만 다른 실행은 하나로 모은다."""

    __test__ = False  # pytest 가 시험 클래스로 모으지 않게 한다

    id: str
    suite: str
    refs: tuple[str, ...]
    verdict: TestVerdict


@dataclass(frozen=True)
class TraceRow:
    """추적표 한 줄 (WF-F09)."""

    br: str
    fr: str
    us: tuple[str, ...]
    sc: tuple[str, ...]
    wf: tuple[str, ...]
    api: tuple[str, ...]
    ent: tuple[str, ...]
    code: tuple[str, ...]
    tests: tuple[str, ...]
    verdict: str


@dataclass(frozen=True)
class Trace:
    """추적표 전체. unreached 는 통과한 시험에 닿지 않는 FR."""

    items: tuple[TraceItem, ...]
    rows: tuple[TraceRow, ...]
    tests: tuple[TestCase, ...]
    unreached: tuple[TraceItem, ...]
    untested_rules: tuple[TraceItem, ...]

    @property
    def requirements(self) -> int:
        return sum(1 for item in self.items if item.kind == "FR")


def refs_in(text: str) -> set[str]:
    """글에 적힌 명세 ID. `US-01~US-04`, `FR-01~05` 는 펼친다."""
    found = set()
    for kind, first, last in _REF_RE.findall(text):
        found.add(f"{kind}-{first}")
        if last and 0 <= int(last) - int(first) <= _MAX_RANGE:
            found |= {f"{kind}-{n:0{len(first)}d}" for n in range(int(first), int(last) + 1)}
    return found


# ------------------------------------------------------------------ 소스 읽기


def _comments_before(lines: Sequence[str], line: int) -> str:
    """line(1부터) 바로 위에 붙은 주석 줄들."""
    start = line - 1
    while start > 0 and lines[start - 1].strip().startswith("#"):
        start -= 1
    return "\n".join(lines[start : line - 1])


def _first_line(node: ast.stmt) -> int:
    decorators = node.decorator_list if isinstance(node, _DEFS) else []
    return min([node.lineno, *(d.lineno for d in decorators)])


def _head(node: ast.Module | ast.ClassDef, lines: Sequence[str]) -> str:
    """클래스·모듈의 머리글: docstring 과 맨 앞 주석."""
    text = ast.get_docstring(node, clean=False) or ""
    if isinstance(node, ast.ClassDef):
        return text + "\n" + _comments_before(lines, _first_line(node))
    top = []
    for line in lines:
        if line.strip() and not line.lstrip().startswith("#"):
            break
        top.append(line)
    return text + "\n" + "\n".join(top)


def _nearest(own: set[str], outer: set[str]) -> set[str]:
    """종류마다 가까운 글의 ID. 머리글의 `BR-01~BR-09` 가 모든 시험에 붙는 것을 막는다."""
    kinds = {key.partition("-")[0] for key in own}
    return own | {key for key in outer if key.partition("-")[0] not in kinds}


def _functions(
    node: ast.Module | ast.ClassDef, lines: Sequence[str], path: str, outer: set[str]
) -> Iterator[tuple[str, set[str]]]:
    """(점으로 이은 이름, 그 이름에 걸리는 ID). 클래스는 자기 머리글로도 한 번 낸다."""
    refs = _nearest(refs_in(_head(node, lines)), outer)
    yield path, refs
    for child in node.body:
        name = f"{path}.{child.name}" if isinstance(child, _DEFS) else ""
        if isinstance(child, ast.ClassDef):
            yield from _functions(child, lines, name, refs)
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            start = _first_line(child)
            text = "\n".join(lines[start - 1 : child.end_lineno])
            yield name, _nearest(refs_in(text + "\n" + _comments_before(lines, start)), refs)


def _module_names(path: str) -> tuple[str, ...]:
    """시험 파일 경로 → JUnit classname 에 나올 수 있는 모듈 이름들."""
    parts = path.removesuffix(".py").split("/")
    names = [".".join(parts)]
    if parts[0] in ("backend", "e2e"):
        names.append(".".join(parts[1:]))
    return tuple(names)


def test_refs(sources: Mapping[str, str]) -> dict[str, set[str]]:
    """시험 소스(경로 → 본문) → 점으로 이은 이름마다 걸리는 ID."""
    found: dict[str, set[str]] = {}
    for path, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for module in _module_names(path):
            found.update(_functions(tree, text.splitlines(), module, set()))
    return found


test_refs.__test__ = False  # type: ignore[attr-defined]


def _owner(tree: ast.Module, line: int) -> tuple[int, str]:
    """line 을 감싼 가장 안쪽 함수·클래스의 (줄, 이름). 없으면 (1, "")."""
    found, name = 1, ""
    scope: ast.AST = tree
    while True:
        inner = next((n for n in ast.iter_child_nodes(scope) if isinstance(n, _DEFS)
                      and _first_line(n) <= line <= (n.end_lineno or n.lineno)), None)  # fmt: skip
        if inner is None:
            return found, name
        found, name = inner.lineno, f"{name}.{inner.name}".lstrip(".")
        scope = inner


def _python_locations(path: str, text: str) -> dict[str, list[str]]:
    """ID → `파일:줄 이름`. 함수·클래스에 적은 것이 있으면 파일 머리글의 것은 뺀다."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    named: dict[str, list[str]] = {}
    loose: dict[str, list[str]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        for key in sorted(refs_in(line)):
            at, name = _owner(tree, number)
            place = f"{path}:{at} {name}" if name else f"{path}:{number}"
            places = (named if name else loose).setdefault(key, [])
            if place not in places:
                places.append(place)
    return {**{k: v[:1] for k, v in loose.items()}, **named}


def _text_locations(path: str, text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        for key in refs_in(line):
            found.setdefault(key, [f"{path}:{number}"])
    return found


def code_locations(sources: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """생성 코드(경로 → 본문)에서 ID 를 적은 위치들."""
    found: dict[str, list[str]] = {}
    for path, text in sorted(sources.items()):
        read = _python_locations if path.endswith(".py") else _text_locations
        for key, places in read(path, text).items():
            found.setdefault(key, []).extend(places)
    return {key: tuple(places) for key, places in found.items()}


# ------------------------------------------------------------------ JUnit


def _case_verdict(case: ElementTree.Element) -> TestVerdict:
    tags = {child.tag for child in case}
    if tags & {"failure", "error"}:
        return "fail"
    return "skipped" if "skipped" in tags else "pass"


def _merged(before: TestVerdict | None, now: TestVerdict) -> TestVerdict:
    """같은 시험의 여러 실행: 하나라도 실패면 실패, 아니면 하나라도 통과면 통과."""
    ranks: tuple[TestVerdict, ...] = ("fail", "pass", "skipped")
    return now if before is None else min(before, now, key=ranks.index)


def _refs_of(name: str, refs: Mapping[str, set[str]]) -> set[str]:
    """이름이 소스에 없으면(물려받은 시험) 감싼 클래스·모듈의 ID 를 쓴다."""
    while name:
        if name in refs:
            return refs[name]
        name = name.rpartition(".")[0]
    return set()


def junit_cases(suite: str, text: str, refs: Mapping[str, set[str]]) -> tuple[TestCase, ...]:
    """JUnit XML → 시험 목록. 형식이 틀리면 ElementTree.ParseError(ValueError 가 아님)."""
    root = ElementTree.fromstring(text)  # nosec B314
    found: dict[str, TestVerdict] = {}
    for case in root.iter("testcase"):
        name = case.get("name", "").partition("[")[0]
        full = ".".join(part for part in (case.get("classname", ""), name) if part)
        found[full] = _merged(found.get(full), _case_verdict(case))
    return tuple(TestCase(name, suite, tuple(sorted(_refs_of(name, refs))), verdict)
                 for name, verdict in found.items())  # fmt: skip


# ------------------------------------------------------------------ 추적표


@dataclass
class _Links:
    """추적 링크(방향 없이)와 시험·코드 찾기."""

    items: Mapping[str, TraceItem]
    near: dict[str, set[str]] = field(default_factory=dict)

    def add(self, one: str, other: str) -> None:
        if one in self.items and other in self.items and one != other:
            self.near.setdefault(one, set()).add(other)
            self.near.setdefault(other, set()).add(one)

    def of(self, key: str, kind: str) -> tuple[str, ...]:
        return tuple(sorted(k for k in self.near.get(key, ()) if self.items[k].kind == kind))

    def around(self, fr: str, kind: str) -> tuple[str, ...]:
        """FR 이나 그 FR 의 US 에 이어진 항목 (SC·WF 는 US 를 거쳐 FR 에 닿는다)."""
        found = set(self.of(fr, kind))
        for us in self.of(fr, "US"):
            found.update(self.of(us, kind))
        return tuple(sorted(found))


def _judge(tests: Iterable[TestCase]) -> str:
    verdicts = {t.verdict for t in tests}
    return VERDICT_TEXT["fail" if "fail" in verdicts else "pass" if "pass" in verdicts else "none"]


def _citing(tests: Sequence[TestCase], keys: set[str]) -> list[TestCase]:
    return [t for t in tests if keys & set(t.refs)]


def _rows(links: _Links, fr: str, tests: Sequence[TestCase],
          code: Mapping[str, tuple[str, ...]]) -> Iterator[TraceRow]:  # fmt: skip
    """FR 자신의 시험·코드로 한 줄, 이어서 그 FR 의 BR 마다 한 줄."""
    us, api = links.of(fr, "US"), links.of(fr, "API")
    for br in ("", *links.of(fr, "BR")):
        keys = {br} if br else {fr, *us, *api}
        cited = _citing(tests, keys)
        places = dict.fromkeys(p for key in sorted(keys) for p in code.get(key, ()))
        yield TraceRow(br, fr, us, links.around(fr, "SC"), links.around(fr, "WF"), api,
                       links.of(fr, "ENT"), tuple(places), tuple(t.id for t in cited),
                       _judge(cited))  # fmt: skip


def build_trace(
    items: Sequence[TraceItem],
    links: Iterable[tuple[str, str]],
    tests: Sequence[TestCase],
    code: Mapping[str, tuple[str, ...]],
) -> Trace:
    """추적표를 만든다. FR 은 자기나 이어진 US·API 를 적은 시험이 통과해야 닿은 것이다 (AC-10.1)."""
    graph = _Links({i.key: i for i in items})
    for one, other in links:
        graph.add(one, other)

    def passes(keys: set[str]) -> bool:
        return _judge(_citing(tests, keys)) == VERDICT_TEXT["pass"]

    ordered = sorted(items, key=lambda i: i.key)
    requirements = [i for i in ordered if i.kind == "FR"]
    rows = [row for fr in requirements for row in _rows(graph, fr.key, tests, code)]
    unreached = []
    for fr in requirements:
        if not passes({fr.key, *graph.of(fr.key, "US"), *graph.of(fr.key, "API")}):
            unreached.append(fr)
    untested = [i for i in ordered if i.kind == "BR" and not passes({i.key})]
    return Trace(tuple(ordered), tuple(rows), tuple(tests), tuple(unreached), tuple(untested))
