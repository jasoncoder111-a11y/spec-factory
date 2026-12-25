"""채운 규칙을 사람이 견주어 볼 검토표. 시험이 놓친 잘못 가운데 글자로 알 수 있는 것을 짚는다.

check_ 함수는 바꾸기 전 행(row)과 바꿀 값(changes)을 따로 받는다. 어떤 열을 changes 에서는
한 번도 찾지 않고 row 에서만 읽거나 row 의 값을 먼저 고르면, 그 열을 바꾸는 수정에서
옛 값으로 판정한다.
짐작일 뿐이라 답을 물리지 않고 [주의] 로만 알린다. 짚지 않았다고 맞다는 뜻도 아니다.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from sf.production.slot_text import empty_slots, slot_body

_NOTE = """# 채운 규칙 검토표

시험을 통과한 답도 틀릴 수 있다. 규칙 문장과 답이 같은 뜻인지 견주어 본다.
`[주의]` 가 붙은 것이 먼저 나온다. `[주의]` 가 없어도 맞다는 뜻은 아니다.
"""


@dataclass(frozen=True)
class SlotNote:
    """채운 빈칸 하나. stale 은 새 값을 보지 않고 옛 값을 읽는 식, create_only 는 등록 때만 검사."""

    name: str
    rule: str
    body: str
    stale: tuple[str, ...]
    create_only: bool


def _columns(models: str) -> dict[str, set[str]]:
    """모델 이름 → 열 이름 (models.py 의 `이름 = models.…(...)`)."""
    return {
        node.name: {
            target.id
            for part in node.body
            if isinstance(part, ast.Assign) and ast.unparse(part.value).startswith("models.")
            for target in part.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.parse(models).body
        if isinstance(node, ast.ClassDef)
    }


def _text(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _looked_up(node: ast.AST) -> str:
    """changes 에서 찾는 열: changes.get("열"), changes["열"], "열" in changes."""
    if isinstance(node, ast.Call) and ast.unparse(node.func) == "changes.get" and node.args:
        return _text(node.args[0])
    if isinstance(node, ast.Subscript) and ast.unparse(node.value) == "changes":
        return _text(node.slice)
    if isinstance(node, ast.Compare) and ast.unparse(node.comparators[0]) == "changes":
        return _text(node.left)
    return ""


def _read(node: ast.AST, row: str) -> str:
    """row 에서 읽는 이름: row.열, getattr(row, "열")."""
    if isinstance(node, ast.Attribute) and ast.unparse(node.value) == row:
        return node.attr
    if isinstance(node, ast.Call) and ast.unparse(node.func) == "getattr" and len(node.args) > 1:
        return _text(node.args[1]) if ast.unparse(node.args[0]) == row else ""
    return ""


def _reads(node: ast.AST, row: str) -> Iterator[tuple[str, str]]:
    """(열, 보일 식). 외래 키를 따라간 읽기는 action.inspection.inspected_on 처럼 끝까지 보인다."""
    for child in ast.iter_child_nodes(node):
        name = _read(child, row)
        if name:
            whole = node if isinstance(node, ast.Attribute) else child
            yield name.removesuffix("_id"), ast.unparse(whole)
        yield from _reads(child, row)


def _old_first(node: ast.AST, row: str) -> str:
    """`row.열 or changes.get("열")`. changes 를 찾아도 옛 값이 이긴다."""
    if not (isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)):
        return ""
    name = _read(node.values[0], row).removesuffix("_id")
    later = {_looked_up(value).removesuffix("_id") for value in node.values[1:]}
    return ast.unparse(node) if name and name in later else ""


def _new_rows_only(statement: ast.stmt, row: str) -> bool:
    """`if not row._state.adding: return`. 이 뒤에서는 row 도 새 값이다."""
    return (
        isinstance(statement, ast.If)
        and ast.unparse(statement.test) == f"not {row}._state.adding"
        and isinstance(statement.body[-1], ast.Return)
    )


def _judge(node: ast.FunctionDef, columns: dict[str, set[str]]) -> tuple[tuple[str, ...], bool]:
    row = node.args.args[0]
    known = columns.get(ast.unparse(row.annotation) if row.annotation else "", set())
    statements = node.body[1:]
    guards = [i for i, part in enumerate(statements) if _new_rows_only(part, row.arg)]
    if guards:
        statements = statements[: guards[0]]
    seen = {_looked_up(part).removesuffix("_id") for part in ast.walk(node)}
    block = ast.Module(body=statements, type_ignores=[])
    stale = [text for name, text in _reads(block, row.arg) if name in known and name not in seen]
    stale += filter(None, (_old_first(part, row.arg) for part in ast.walk(block)))
    return tuple(dict.fromkeys(stale)), bool(guards)


def review_slots(rules: str, models: str) -> tuple[SlotNote, ...]:
    """채운 빈칸을 파일 순서대로. 설명이 없는 함수는 빈칸이 아니라 사람이 더한 것이라 뺀다."""
    empty, columns = empty_slots(rules), _columns(models)
    notes = []
    for node in ast.parse(rules).body:
        if not isinstance(node, ast.FunctionDef) or node.name in empty:
            continue
        doc = ast.get_docstring(node)
        if not doc:
            continue
        checks = node.name.startswith("check_") and bool(node.args.args)
        stale, create_only = _judge(node, columns) if checks else ((), False)
        # 규칙 함수의 설명은 첫 문단이 규칙이고 나머지는 모델에게 준 사용법이다.
        rule = doc.split("\n\n")[0] if checks else doc
        notes.append(SlotNote(node.name, rule, slot_body(rules, node.name), stale, create_only))
    return tuple(notes)


def _section(note: SlotNote) -> str:
    lines = [f"## {'[주의] ' if note.stale else ''}{note.name}", ""]
    lines += [f"> {line}".rstrip() for line in note.rule.splitlines()] + [""]
    if note.stale:
        reads = ", ".join(f"`{text}`" for text in note.stale)
        lines += [f"- 바꿀 값(changes)을 보지 않고 옛 값을 읽는다: {reads}"]
        lines += ["  이 값을 바꾸는 수정에서도 규칙이 맞는지 시험을 더해 확인한다.", ""]
    if note.create_only:
        lines += ["- 등록할 때만 검사하고 수정은 막지 않는다. 규칙 문장과 맞는지 본다.", ""]
    return "\n".join([*lines, "```python", note.body, "```", ""])


def render_review(notes: Sequence[SlotNote]) -> str:
    """검토표 글. 짚은 것을 앞에 둔다."""
    ordered = sorted(notes, key=lambda note: not note.stale)
    return "\n".join([_NOTE, *(_section(note) for note in ordered)])
