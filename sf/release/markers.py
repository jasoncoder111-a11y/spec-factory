"""PEP 508 환경 표지를 Windows 대상 환경으로 평가한다 (T-26, BR-18, A-05). 의존성 없는 작은 평가기.

pip 은 표지를 대상이 아니라 공장 맥북 기준으로 평가하므로(설계 §2 실측) 공장이 직접 평가한다.
대상: sys_platform win32, platform_system Windows, os_name nt, platform_machine AMD64,
implementation_name cpython, platform_python_implementation CPython, python_version x.y,
python_full_version x.y.z, extra. 연산자 == != < <= > >= ~= in, not in, and, or, 괄호.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Mapping
from typing import Any

_VERSION_VARS = frozenset({"python_version", "python_full_version"})
_TOKEN_RE = re.compile(
    r"""\s*(?:(?P<str>'[^']*'|"[^"]*")|(?P<op>===|==|!=|<=|>=|~=|<|>)|(?P<paren>[()])"""
    r"""|(?P<word>[A-Za-z_][A-Za-z0-9_.]*)|(?P<bad>\S))"""
)
_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "===": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "in": lambda a, b: a in b,
    "not in": lambda a, b: a not in b,
}


class MarkerError(ValueError):
    """모르는 표지 변수나 문법 오류 (명령에서는 종료 3)."""


def target_environment(python: str, extra: str = "") -> dict[str, str]:
    """Windows amd64 CPython 대상 환경. python 은 "x.y.z"."""
    major_minor = ".".join(python.split(".")[:2])
    return {
        "sys_platform": "win32",
        "platform_system": "Windows",
        "os_name": "nt",
        "platform_machine": "AMD64",
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "python_version": major_minor,
        "python_full_version": python,
        "extra": extra,
    }


def _version(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.split("."):
        digits = re.match(r"\d+", piece)
        if digits is None:
            raise MarkerError(f"버전으로 읽을 수 없습니다: {text}")
        parts.append(int(digits.group()))
    return tuple(parts)


def _padded(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))


def _compare_versions(left: str, op: str, right: str) -> bool:
    """버전 비교. == / != 의 오른쪽 "x.*" 는 앞부분 일치, ~= 는 호환 버전."""
    if op in ("in", "not in"):
        return _OPS[op](left, right)
    if op in ("==", "!=") and right.endswith(".*"):
        prefix = _version(right[:-2])
        same = _version(left)[: len(prefix)] == prefix
        return same if op == "==" else not same
    if op == "~=":
        wanted = _version(right)
        if len(wanted) < 2:
            raise MarkerError(f"~= 에는 두 자리 이상의 버전이 필요합니다: {right}")
        a, b = _padded(_version(left), wanted)
        return a >= b and _version(left)[: len(wanted) - 1] == wanted[:-1]
    a, b = _padded(_version(left), _version(right))
    return _OPS[op](a, b)


def _normalized_extra(text: str) -> str:
    return re.sub(r"[-_.]+", "-", text).lower()


class _Parser:
    """marker = or_expr, or_expr = and_expr {or and_expr}, and_expr = atom {and atom},
    atom = ( or_expr ) | 값 연산자 값. 값은 변수 또는 따옴표 문자열."""

    def __init__(self, text: str, env: Mapping[str, str]) -> None:
        self._tokens = self._lex(text)
        self._at = 0
        self._env = env

    @staticmethod
    def _lex(text: str) -> list[tuple[str, str]]:
        tokens = []
        for match in _TOKEN_RE.finditer(text):
            kind = match.lastgroup
            if kind is None:
                continue
            value = match.group(kind)
            if kind == "bad":
                raise MarkerError(f"표지 문법 오류: {value!r} ({text})")
            tokens.append((kind, value))
        return tokens

    def _peek(self) -> tuple[str, str] | None:
        return self._tokens[self._at] if self._at < len(self._tokens) else None

    def _take(self) -> tuple[str, str]:
        token = self._peek()
        if token is None:
            raise MarkerError("표지가 중간에 끝났습니다")
        self._at += 1
        return token

    def parse(self) -> bool:
        if not self._tokens:
            raise MarkerError("빈 표지")
        result = self._or()
        rest = self._peek()
        if rest is not None:
            raise MarkerError(f"표지 문법 오류: 남은 조각 {rest[1]!r}")
        return result

    def _or(self) -> bool:
        result = self._and()
        while self._peek() == ("word", "or"):
            self._take()
            right = self._and()
            result = result or right
        return result

    def _and(self) -> bool:
        result = self._atom()
        while self._peek() == ("word", "and"):
            self._take()
            right = self._atom()
            result = result and right
        return result

    def _atom(self) -> bool:
        if self._peek() == ("paren", "("):
            self._take()
            result = self._or()
            if self._take() != ("paren", ")"):
                raise MarkerError("닫는 괄호가 없습니다")
            return result
        left = self._value()
        op = self._operator()
        right = self._value()
        return self._compare(left, op, right)

    def _operator(self) -> str:
        kind, value = self._take()
        if kind == "op":
            return value
        if (kind, value) == ("word", "in"):
            return "in"
        if (kind, value) == ("word", "not") and self._take() == ("word", "in"):
            return "not in"
        raise MarkerError(f"표지 연산자가 아닙니다: {value!r}")

    def _value(self) -> tuple[str, str]:
        """(변수 이름 또는 "", 값)."""
        kind, value = self._take()
        if kind == "str":
            return "", value[1:-1]
        if kind == "word" and value in self._env:
            return value, self._env[value]
        raise MarkerError(f"모르는 표지 변수: {value}")

    def _compare(self, left: tuple[str, str], op: str, right: tuple[str, str]) -> bool:
        names = {left[0], right[0]} - {""}
        if not names:
            raise MarkerError(f"표지에 변수가 없습니다: {left[1]!r} {op} {right[1]!r}")
        a, b = left[1], right[1]
        if "extra" in names:
            a, b = _normalized_extra(a), _normalized_extra(b)
        if names & _VERSION_VARS:
            return _compare_versions(a, op, b)
        if op == "~=":
            raise MarkerError(f"~= 는 버전 변수에만 씁니다: {sorted(names)[0]}")
        return _OPS[op](a, b)


def evaluate_marker(marker: str, python: str, extra: str = "") -> bool:
    """marker 를 Windows 대상(python = "x.y.z")에서 평가한다. 모르는 변수·문법은 MarkerError."""
    return _Parser(marker, target_environment(python, extra)).parse()
