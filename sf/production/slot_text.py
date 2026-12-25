"""rules.py 의 빈칸을 다루는 글자 처리: 찾기, 보여 주기, 답에서 본문 꺼내기, 끼우기.

빈칸은 설명 다음에 raise NotImplementedError 만 있는 최상위 함수다.
"""

from __future__ import annotations

import ast
import re
import textwrap

_BLOCK_RE = re.compile(r"```(?:python)?\n(.*?)```", re.DOTALL)
_IMPORT_RE = re.compile(r"\A(?:\s*(?:from \S+ )?import (?:\([^)]*\)|[^\n]*)\n)+")
_DERIVED_RE = re.compile(r"^(\w+): ", re.MULTILINE)
_BANNED = frozenset({"open", "exec", "eval", "compile", "globals", "setattr", "delattr", "input"})


def _functions(source: str) -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}


def _body_line(node: ast.FunctionDef) -> int:
    """설명 다음 줄. 설명이 없으면 첫 문장의 줄."""
    if ast.get_docstring(node) is None:
        return node.body[0].lineno
    return (node.body[0].end_lineno or node.body[0].lineno) + 1


def _body(source: str, node: ast.FunctionDef) -> str:
    return "\n".join(source.splitlines()[_body_line(node) - 1 : node.end_lineno])


def _is_empty(node: ast.FunctionDef) -> bool:
    last = node.body[-1]
    raised = last.exc if isinstance(last, ast.Raise) else None
    name = raised.func if isinstance(raised, ast.Call) else raised
    return isinstance(name, ast.Name) and name.id == "NotImplementedError"


def slot_body(source: str, name: str) -> str:
    """함수 하나의 본문. 설명은 뺀다."""
    return textwrap.dedent(_body(source, _functions(source)[name]))


def fill(source: str, name: str, body: str) -> str:
    """함수 하나의 본문을 바꾼다. 설명은 그대로 둔다."""
    node = _functions(source)[name]
    lines = source.splitlines()
    lines[_body_line(node) - 1 : node.end_lineno] = body.splitlines()
    return "\n".join(lines) + "\n"


def empty_slots(source: str) -> list[str]:
    """빈칸 이름. 파생 값·목록 조건을 먼저 채워야 규칙 시험이 돌 수 있다."""
    names = [name for name, node in _functions(source).items() if _is_empty(node)]
    return sorted(names, key=lambda name: name.startswith("check_"))


def slot_view(source: str, name: str) -> str:
    """import 와 채울 함수 하나만. 다 보여 주면 모델이 파일 전체를 되풀이해 답한다."""
    functions = _functions(source)
    first = min(node.lineno for node in functions.values())
    node = functions[name]
    lines = source.splitlines()
    shown = lines[: first - 1] + lines[node.lineno - 1 : _body_line(node) - 1] + ["    ..."]
    return "\n".join(shown) + "\n"


def derived_names(source: str, name: str) -> list[str]:
    """설명에 적힌 파생 값 이름."""
    return _DERIVED_RE.findall(ast.get_docstring(_functions(source)[name]) or "")


def _stub(source: str, name: str) -> str:
    """막지 않는 규칙, 0 인 파생 값, 거르지 않는 조건."""
    returns = ast.unparse(_functions(source)[name].returns or ast.Constant(None))
    rows = re.fullmatch(r"QuerySet\[(\w+)\]", returns)
    if rows:
        zero = "Value(0, output_field=IntegerField())"
        values = ", ".join(f"{derived}={zero}" for derived in derived_names(source, name))
        given = [argument.arg for argument in _functions(source)[name].args.args]
        start = "rows" if "rows" in given else f"{rows[1]}.objects"
        return f"    return {start}.annotate({values})"
    return "    return Q()" if returns == "Q" else "    return None"


def with_stubs(source: str) -> str:
    """아직 빈 빈칸이 다른 빈칸의 채점을 막지 않게 임시 본문을 넣는다."""
    for name in empty_slots(source):
        source = fill(source, name, _stub(source, name))
    return source


def owes(source: str, name: str, test: str, output: str) -> bool:
    """실패한 시험이 이 빈칸의 몫인가.

    규칙은 시험 이름의 번호(test_br02_...), 파생 값은 실패 출력에 나온 이름으로 안다.
    아직 빈 규칙의 시험은 그 규칙이 없어서 떨어진 것이라, 출력에 파생 값 이름이 보여도 세지 않는다.
    목록 순서는 test_<자료>s_sorted_... 시험으로 안다.
    """
    rule = re.search(r"_br_(\d+)$", name)
    if rule:
        return test.startswith(f"test_br{rule[1]}_")
    owner = re.match(r"test_br(\d+)_", test)
    if owner and any(slot.endswith(f"_br_{owner[1]}") for slot in empty_slots(source)):
        return False
    if name.endswith("_condition"):
        return name.removesuffix("_condition") in output
    if "order_by" in (ast.get_docstring(_functions(source)[name]) or ""):
        entity = name.removesuffix("_rows")
        if re.match(rf"test_{entity}s?_sorted", test):
            return True
    return any(derived in output for derived in derived_names(source, name))


def _plain_getattr(call: ast.Call) -> bool:
    """getattr(행, "_state") 처럼 글자로 적은 평범한 이름만 읽는가."""
    name = call.args[1] if len(call.args) > 1 else None
    known = isinstance(name, ast.Constant) and isinstance(name.value, str)
    return known and "__" not in str(getattr(name, "value", ""))


def _refuse_unsafe(node: ast.FunctionDef) -> None:
    calls = [part for part in ast.walk(node) if isinstance(part, ast.Call)]
    plain = {id(call.func) for call in calls if _plain_getattr(call)}
    for part in ast.walk(node):
        if isinstance(part, ast.Name) and part.id == "getattr" and id(part) not in plain:
            raise ValueError("getattr 는 이름을 글자로 적을 때만 쓴다")
        if isinstance(part, ast.Import | ast.ImportFrom):
            raise ValueError("함수 안에 import 를 쓰지 않는다")
        if isinstance(part, ast.Name) and (part.id in _BANNED or part.id.startswith("__")):
            raise ValueError(f"쓸 수 없는 이름: {part.id}")
        if isinstance(part, ast.Attribute) and part.attr.startswith("__"):
            raise ValueError(f"쓸 수 없는 이름: {part.attr}")


def _parsed(block: str, source: str, name: str) -> tuple[str, ast.FunctionDef | None]:
    """답 한 덩이를 (소스, 함수)로. def 없이 본문만 쓴 답에는 서명을 붙인다."""
    if not re.search(r"^def ", block, re.MULTILINE):
        inner = textwrap.dedent(_IMPORT_RE.sub("", block).strip("\n"))
        arguments = ast.unparse(_functions(source)[name].args)
        block = f"def {name}({arguments}):\n{textwrap.indent(inner, '    ')}\n"
    return block, _functions(block).get(name)


def answer_body(answer: str, source: str, name: str) -> str:
    """모델의 답에서 함수 본문만 꺼낸다. 쓸 수 없으면 까닭을 담은 ValueError."""
    reason = "답이 비어 있다"
    for raw in _BLOCK_RE.findall(answer) or [answer]:
        if not raw.strip():
            continue
        try:
            block, node = _parsed(textwrap.dedent(raw), source, name)
        except SyntaxError as exc:
            reason = f"문법 오류: {exc.msg} ({exc.lineno}번째 줄)"
            continue
        if node is None:
            reason = f"{name} 함수가 답에 없다"
            continue
        _refuse_unsafe(node)
        body = _body(block, node)
        if body.strip():
            return body
        reason = "함수 본문이 비어 있다"
    raise ValueError(reason)


def carry_over(old: str, new: str) -> str:
    """다시 찍은 rules.py 에, 이미 채운 본문을 이름이 같은 빈칸으로 옮긴다."""
    filled = {name: node for name, node in _functions(old).items() if not _is_empty(node)}
    for name in empty_slots(new):
        if name in filled:
            new = fill(new, name, _body(old, filled[name]))
    return new
