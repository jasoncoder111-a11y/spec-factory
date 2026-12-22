"""요구 파일 읽기: `-r` 따라가기, 주석 무시, Windows 대상 표지로 거르기 (T-26, BR-18, A-05).

각 줄은 `이름==버전[; 표지]` 이어야 한다(BR-18 해시 고정은 정확한 버전이 전제).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from sf.release.markers import MarkerError, evaluate_marker

_PIN_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*==\s*"
    r"(?P<version>[A-Za-z0-9][A-Za-z0-9.+!_-]*)\s*(?:;\s*(?P<marker>.+))?$"
)
_INCLUDE_RE = re.compile(r"^(?:-r|--requirement)(?:\s+|=)(?P<path>\S.*)$")
_COMMENT_RE = re.compile(r"(^|\s)#.*$")


class RequirementsError(Exception):
    """고정되지 않은 줄, 모르는 표지, 없는 -r 파일 (명령에서는 종료 3)."""


@dataclass(frozen=True)
class Pin:
    """정확히 고정된 요구 하나. 이름은 쓴 그대로."""

    name: str
    version: str


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lines(path: Path, seen: set[Path]) -> Iterator[tuple[Path, str]]:
    """(파일, 줄) 을 -r 을 따라 처음 나온 순서로. 이미 읽은 파일은 다시 읽지 않는다."""
    resolved = path.resolve()
    if resolved in seen:
        return
    seen.add(resolved)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RequirementsError(f"요구 파일을 읽지 못했습니다: {path} ({exc.strerror})") from exc
    for raw in text.splitlines():
        line = _COMMENT_RE.sub("", raw).strip()
        if not line:
            continue
        include = _INCLUDE_RE.match(line)
        if include:
            yield from _lines(path.parent / include.group("path").strip(), seen)
        else:
            yield path, line


def _pin(path: Path, line: str, python: str) -> Pin | None:
    match = _PIN_RE.match(line)
    if match is None:
        raise RequirementsError(f"== 로 정확히 고정되지 않은 요구 줄: {line} ({path.name})")
    marker = match.group("marker")
    try:
        wanted = marker is None or evaluate_marker(marker, python)
    except MarkerError as exc:
        raise RequirementsError(f"{exc}: {line} ({path.name})") from exc
    return Pin(match.group("name"), match.group("version")) if wanted else None


def read_pins(files: Sequence[Path], python: str) -> list[Pin]:
    """요구 파일들을 읽어 Windows 대상(python = "x.y.z")에서 필요한 고정 목록을 돌려준다.

    처음 나온 순서, 같은 (정규화 이름, 버전) 은 한 번. 문제가 있으면 RequirementsError.
    """
    seen_files: set[Path] = set()
    seen: set[tuple[str, str]] = set()
    pins: list[Pin] = []
    for file in files:
        for path, line in _lines(file, seen_files):
            pin = _pin(path, line, python)
            if pin is None or (_normalize(pin.name), pin.version) in seen:
                continue
            seen.add((_normalize(pin.name), pin.version))
            pins.append(pin)
    return pins
