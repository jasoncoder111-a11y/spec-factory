"""라이선스 문자열 분류: 허용·조건부·불명·금지 (NFR-08, BR-28). 표준 라이브러리만 쓰는 순수 규칙.

이슈 관문 검사 10(sf.gate.scans)과 빌드 묶음 판정(sf.release, T-26)이 함께 쓴다. 두 컨텍스트는
서로 import 할 수 없어(아키텍처 §3, import-linter factory-layers) 어느 컨텍스트에도 속하지 않는
이 모듈에 둔다.

이름 문자열("MIT License", "GNU General Public License v3")은 낱말로 나누고, SPDX 식을 더한다:
대문자 OR·AND·WITH 와 괄호만 연산자다(식별자 안의 소문자 or 는 아니다: GPL-2.0-or-later).
A OR B 는 너그러운 쪽, A AND B 는 엄한 쪽(allowed < conditional < unknown < forbidden),
"<GPL 계열> WITH <예외>" 는 conditional, 그 밖의 WITH 는 앞 식별자의 판정이다.

tool=True 는 납품물에 들어가지 않는 빌드·관문 도구다. GPL 이 금지 대신 conditional(사람 승인
필요)이 된다. AGPL·SSPL·비상업은 도구라도 금지다 (T-30, 2026-12-23 사람 결정).
"""

from __future__ import annotations

import re
from typing import Literal

LicenseClass = Literal["allowed", "conditional", "forbidden", "unknown"]
RANK: dict[LicenseClass, int] = {"allowed": 0, "conditional": 1, "unknown": 2, "forbidden": 3}

_FORBIDDEN = ("AGPL", "SSPL", "NON-COMMERCIAL", "NONCOMMERCIAL")
_CONDITIONAL = ("LGPL", "LESSER GENERAL", "MPL", "MOZILLA")
_ALLOWED = ("MIT", "BSD", "ISC", "APACHE", "PSF", "PYTHON SOFTWARE", "ZPL", "ZOPE", "PUBLIC DOMAIN",
            "UNLICENSE", "CC0", "OFL", "HPND", "0BSD")  # fmt: skip
_AFFERO = ("AGPL", "AFFERO")
_OPERATORS = frozenset({"OR", "AND", "WITH"})
_TOKEN_RE = re.compile(r"\(|\)|[^\s()]+")


def classify_name(name: str, *, tool: bool = False) -> LicenseClass:
    """라이선스 이름 하나(SPDX 식이 아닌 것)를 낱말로 판정한다. tool 은 모듈 설명 참조."""
    upper = name.upper()
    if not upper.strip() or upper.strip() in {"UNKNOWN", "UNKNOWN LICENSE"}:
        return "unknown"
    if any(word in upper for word in _FORBIDDEN):
        return "forbidden"
    if any(word in upper for word in _CONDITIONAL):
        return "conditional"
    if _gpl_family(upper):
        affero = any(word in upper for word in _AFFERO)
        return "conditional" if tool and not affero else "forbidden"
    if any(word in upper for word in _ALLOWED):
        return "allowed"
    return "unknown"


def _gpl_family(upper: str) -> bool:
    return "GPL" in upper or "GENERAL PUBLIC" in upper


def _tokens(text: str) -> list[str]:
    """괄호·연산자·이름 조각. 연산자 없는 괄호가 이름 바로 뒤에 오면 이름의 일부로 붙인다.

    예: "Mozilla Public License 2.0 (MPL 2.0)" 은 이름 하나다.
    """
    raw: list[str] = []
    for word in _TOKEN_RE.findall(text):
        joinable = raw and word not in _OPERATORS and word not in "()"
        if joinable and raw[-1] not in _OPERATORS and raw[-1] not in "()":
            raw[-1] = f"{raw[-1]} {word}"
        else:
            raw.append(word)
    merged: list[str] = []
    for token in raw:
        merged.append(token)
        tail = merged[-4:]
        if len(tail) == 4 and tail[1] == "(" and tail[3] == ")" and _is_name(tail[0], tail[2]):
            merged[-4:] = [f"{tail[0]} ({tail[2]})"]
    return merged


def _is_name(*tokens: str) -> bool:
    return all(t not in _OPERATORS and t not in "()" for t in tokens)


class _Parser:
    """SPDX 식: or_expr = and_expr {OR and_expr}, and_expr = with_expr {AND with_expr},
    with_expr = primary [WITH 이름], primary = 이름 | ( or_expr )."""

    def __init__(self, tokens: list[str], tool: bool) -> None:
        self._tokens = tokens
        self._tool = tool
        self._at = 0

    def _peek(self) -> str | None:
        return self._tokens[self._at] if self._at < len(self._tokens) else None

    def _take(self) -> str:
        token = self._peek()
        if token is None:
            raise ValueError("식이 끝났습니다")
        self._at += 1
        return token

    def parse(self) -> LicenseClass:
        result = self._or()
        if self._peek() is not None:
            raise ValueError(f"남은 조각: {self._peek()}")
        return result

    def _or(self) -> LicenseClass:
        result = self._and()
        while self._peek() == "OR":
            self._take()
            right = self._and()
            result = result if RANK[result] <= RANK[right] else right
        return result

    def _and(self) -> LicenseClass:
        result = self._with()
        while self._peek() == "AND":
            self._take()
            right = self._with()
            result = result if RANK[result] >= RANK[right] else right
        return result

    def _with(self) -> LicenseClass:
        token = self._peek()
        result = self._primary()
        if self._peek() != "WITH":
            return result
        self._take()
        if not _is_name(self._take()):
            raise ValueError("WITH 뒤에 예외 이름이 없습니다")
        upper = (token or "").upper()
        gpl = _gpl_family(upper) and not any(word in upper for word in _AFFERO)
        return "conditional" if gpl and result == "forbidden" else result

    def _primary(self) -> LicenseClass:
        token = self._take()
        if token == "(":
            result = self._or()
            if self._take() != ")":
                raise ValueError("닫는 괄호가 없습니다")
            return result
        if not _is_name(token):
            raise ValueError(f"이름 자리에 {token}")
        return classify_name(token, tool=self._tool)


def classify_license(name: str, *, tool: bool = False) -> LicenseClass:
    """라이선스 이름 또는 SPDX 식을 허용·조건부·금지·불명으로 나눈다.

    연산자가 없으면 이름 판정 그대로다. 식이 깨져 있으면 문자열 전체를 이름으로 판정한다.
    """
    tokens = _tokens(name)
    if not any(t in _OPERATORS or t in "()" for t in tokens):
        return classify_name(name, tool=tool)
    try:
        return _Parser(tokens, tool).parse()
    except ValueError:
        return classify_name(name, tool=tool)
