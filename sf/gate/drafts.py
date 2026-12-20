"""테스트 초안 거르기 (T-22, F-06, BR-21).

테스트 작성 단계가 끝나면 커밋하기 전에 두 가지를 찾는다. 한 번 커밋하면 구현 에이전트가 고칠 수
없어(BR-21), 틀린 테스트 하나가 남은 시도를 모두 쓴다 (8-plan §8.1).
- 명세(7-swagger.json)에 없는 API 주소와 필드를 부르는 테스트
- 구현과 관계없이 늘 실패하거나 아무것도 확인하지 않는 자리표시 테스트
값을 알 수 없는 주소(변수 등)는 묻지 않고 넘긴다. 순수 함수만 두고 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

API_PREFIX = "/api/"
_HOLE = "\0"  # 값을 알 수 없는 자리 (f-string 변수, 더한 변수)
_FORMAT_RE = re.compile(r"\{[^{}]*\}|%[sd]")
_CLIENT_CALLS = frozenset({"get", "post", "put", "patch", "delete", "generic"})
_BODY_KEYWORDS = frozenset({"data", "json", "body", "payload"})
_FRAMEWORK_FIELDS = frozenset({"non_field_errors"})

Function = ast.FunctionDef | ast.AsyncFunctionDef


def spec_paths(spec: Mapping[str, Any]) -> tuple[str, ...]:
    """명세에 적힌 API 주소."""
    return tuple(spec.get("paths") or {})


def spec_fields(node: object) -> set[str]:
    """명세 어디에든 나오는 속성·매개변수 이름."""
    found: set[str] = set()
    if isinstance(node, Mapping):
        properties = node.get("properties")
        if isinstance(properties, Mapping):
            found |= {str(name) for name in properties}
        if "in" in node and isinstance(node.get("name"), str):
            found.add(str(node["name"]))
        for value in node.values():
            found |= spec_fields(value)
    elif isinstance(node, list):
        for value in node:
            found |= spec_fields(value)
    return found


# ---------------------------------------------------------------- 주소


def _text(node: ast.AST | None, names: Mapping[str, str]) -> str | None:
    """문자열 식의 값. 모르는 부분은 _HOLE 이고, 문자열이 아니면 None."""
    if isinstance(node, ast.Constant):
        return _FORMAT_RE.sub(_HOLE, node.value) if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):
        return "".join(_joined_part(part, names) for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _text(node.left, names)
        return None if left is None else left + (_text(node.right, names) or _HOLE)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return _text(node.func.value, names) if node.func.attr == "format" else None
    return None


def _joined_part(part: ast.expr, names: Mapping[str, str]) -> str:
    if isinstance(part, ast.Constant):
        return str(part.value)
    inner = part.value if isinstance(part, ast.FormattedValue) else None
    return _text(inner, names) or _HOLE


def _names(tree: ast.Module) -> dict[str, str]:
    """모듈에서 한 번만 정한 문자열 상수."""
    values: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, text = node.targets[0], _text(node.value, values)
            if isinstance(target, ast.Name) and text is not None:
                values[target.id] = _HOLE if target.id in values else text
    return values


def _segment_matches(documented: str, used: str) -> bool:
    if "{" in documented:
        return bool(used)
    pattern = ".*".join(re.escape(part) for part in used.split(_HOLE))
    return re.fullmatch(pattern, documented) is not None


def _known_url(url: str, paths: Sequence[str], complete: bool) -> bool:
    """명세의 주소와 맞는가. complete 가 거짓이면 뒤를 더 붙일 앞부분도 받는다."""
    used = url.split("?")[0].split("/")
    open_end = used[-1].endswith(_HOLE) or not complete
    for path in paths:
        documented = path.split("/")
        if len(used) > len(documented) or (len(used) < len(documented) and not open_end):
            continue
        head = used[:-1] if open_end and used[-1] in ("", _HOLE) else used
        if all(map(_segment_matches, documented, head)):
            return True
    return False


def _is_client_call(node: ast.Call) -> bool:
    return isinstance(node.func, ast.Attribute) and node.func.attr in _CLIENT_CALLS


def _api_text(node: ast.AST, names: Mapping[str, str]) -> str | None:
    text = _text(node, names)
    if text is None or not text.startswith(API_PREFIX) or re.search(r"\s", text.split("?")[0]):
        return None
    return text


def _url_findings(
    tree: ast.Module, names: Mapping[str, str], paths: Sequence[str]
) -> Iterator[tuple[int, str]]:
    asked: set[int] = set()
    for node in ast.walk(tree):  # 너비 우선이라 바깥 식을 안쪽 조각보다 먼저 만난다
        if isinstance(node, ast.Call) and _is_client_call(node):
            asked |= {id(arg) for arg in node.args}
        named = isinstance(node, ast.Name) and id(node) in asked
        if named or isinstance(node, ast.Constant | ast.JoinedStr | ast.BinOp | ast.Call):
            text = _api_text(node, names)
        else:
            continue
        if text is None:
            continue
        if not _known_url(text, paths, complete=id(node) in asked):
            yield getattr(node, "lineno", 0), f"명세에 없는 주소 {text.replace(_HOLE, '{…}')}"


# ---------------------------------------------------------------- 필드


def _body_keys(call: ast.Call) -> Iterator[tuple[int, str]]:
    given = [*call.args, *(k.value for k in call.keywords if k.arg in _BODY_KEYWORDS)]
    for value in given:
        for key in value.keys if isinstance(value, ast.Dict) else ():
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                yield key.lineno, key.value


def _is_json_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "json"
        and not node.args
    )


def _response_keys(function: Function) -> Iterator[tuple[int, str]]:
    """응답 JSON 에서 바로 꺼내 쓰는 이름: r.json()["a"], body = r.json(); body["a"]."""
    bodies = {
        target.id
        for node in ast.walk(function)
        if isinstance(node, ast.Assign) and _is_json_call(node.value)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(function):
        if not isinstance(node, ast.Subscript) or not isinstance(node.slice, ast.Constant):
            continue
        root: ast.AST = node.value
        while isinstance(root, ast.Subscript):
            root = root.value
        known = _is_json_call(root) or (isinstance(root, ast.Name) and root.id in bodies)
        if known and isinstance(node.slice.value, str):
            yield node.lineno, node.slice.value


def _field_findings(
    function: Function, names: Mapping[str, str], fields: set[str]
) -> Iterator[tuple[int, str]]:
    calls = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and any(_api_text(arg, names) for arg in node.args)
    ]
    if not calls:  # API 를 부르지 않는 시험의 JSON 은 명세와 관계없다
        return
    used = [key for call in calls for key in _body_keys(call)]
    for line, name in [*used, *_response_keys(function)]:
        if name not in fields:
            yield line, f"명세에 없는 필드 {name}"


# ---------------------------------------------------------------- 자리표시


def _always_fails(node: ast.stmt) -> bool:
    if isinstance(node, ast.Assert):
        return isinstance(node.test, ast.Constant) and not node.test.value
    if isinstance(node, ast.Raise) and node.exc is not None:
        name = ast.unparse(node.exc).split("(")[0]
        return name in ("NotImplementedError", "AssertionError")
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        call = ast.unparse(node.value)
        return (
            re.match(r"(self|pytest)\.fail\(|self\.assert(True\(False|False\(True)", call)
            is not None
        )
    return False


def _placeholder(function: Function) -> str | None:
    body = [
        node
        for node in function.body
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        and not isinstance(node, ast.Pass)
    ]
    if not body:
        return f"아무것도 확인하지 않는 자리표시 테스트 {function.name}"
    if any(_always_fails(node) for node in body):
        return f"늘 실패하는 자리표시 테스트 {function.name}"
    return None


# ---------------------------------------------------------------- 묶음


def _file_findings(text: str, paths: Sequence[str], fields: set[str]) -> list[tuple[int, str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [(exc.lineno or 0, f"구문 오류: {exc.msg}")]
    names = _names(tree)
    found = list(_url_findings(tree, names, paths)) if paths else []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if fields:
            found.extend(_field_findings(node, names, fields))
        problem = _placeholder(node) if node.name.startswith("test") else None
        if problem:
            found.append((node.lineno, problem))
    return found


def draft_findings(files: Mapping[str, str], spec: Mapping[str, Any]) -> tuple[str, ...]:
    """테스트 파일(경로 → 본문)에서 거를 것을 `경로:줄 까닭` 으로 돌려준다. 없으면 빈 묶음."""
    paths, fields = spec_paths(spec), spec_fields(spec)
    if fields:
        fields |= _FRAMEWORK_FIELDS
    return tuple(
        f"{path}:{line} {problem}"
        for path in sorted(files)
        for line, problem in sorted(set(_file_findings(files[path], paths, fields)))
    )
