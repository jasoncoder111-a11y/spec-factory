"""T-30, BR-28, NFR-08: 납품물에 들어가지 않는 빌드·관문 도구의 GPL 은 조건부(사람 승인 필요).

2026-12-23 사람 결정. 납품물(runtime)과 쓰임을 모르는 구성의 GPL, 도구라도 AGPL·SSPL·비상업은
그대로 금지다. 쓰임은 요구 파일만 보지 않고, 실행용 wheel 이 요구하는 것도 납품물로 본다.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

from sf.licenses import classify_license
from sf.release.domain import judge_wheel, shipped_uses
from tests import test_t26_build_kit as base

world = base.world  # 픽스처

HOOKS = "GPL-2.0-or-later AND Apache-2.0"
SIGNED = {
    "package": "hooks",
    "license": HOOKS,
    "approved_by": "이품질",
    "approved_on": "2027-02-09",
}


@pytest.mark.parametrize(
    "name,expected",
    [
        ("GPL-3.0-only", "conditional"),
        ("GNU General Public License v2 (GPLv2)", "conditional"),
        (HOOKS, "conditional"),
        ("GPL-2.0-or-later OR Apache-2.0", "allowed"),
        ("MIT", "allowed"),
        ("AGPL-3.0-only", "forbidden"),
        ("GNU Affero General Public License v3", "forbidden"),
        ("GNU Affero General Public License v3 (AGPLv3)", "forbidden"),
        ("SSPL-1.0", "forbidden"),
        ("GPL-2.0-only AND SSPL-1.0", "forbidden"),
        ("GPL-3.0 Non-Commercial", "forbidden"),
        ("GPL-2.0-only AND Foo-1.0", "unknown"),
        ("", "unknown"),
    ],
)
def test_tool_gpl_is_conditional_but_stricter_ones_stay(name: str, expected: str) -> None:
    """T-30, NFR-08: 도구일 때 GPL 만 풀린다. 식 안의 더 엄한 쪽은 그대로 이긴다."""
    assert classify_license(name, tool=True) == expected


@pytest.mark.parametrize("name", ["GPL-3.0-only", HOOKS, "GNU General Public License v3"])
def test_default_classification_still_forbids_gpl(name: str) -> None:
    """T-30: 도구라고 밝히지 않으면(이슈 관문 검사 10 포함) GPL 은 금지다."""
    assert classify_license(name) == "forbidden"


@pytest.mark.parametrize(
    "use,verdict,approver",
    [
        ("build", "conditional", "이품질"),
        ("gate", "conditional", "이품질"),
        ("runtime", "forbidden", None),
        (None, "forbidden", None),
    ],
)
def test_judge_wheel_gpl_depends_on_use(use: Any, verdict: str, approver: str | None) -> None:
    """T-30, BR-28: 같은 승인이 있어도 납품물과 쓰임을 모르는 구성은 금지다."""
    got = judge_wheel("hooks", "1.0", HOOKS, use, [SIGNED])
    assert (got.verdict, got.approved_by) == (verdict, approver)


def test_shipped_uses_follows_runtime_dependencies() -> None:
    """T-30: 실행용이 (거쳐서라도) 요구하는 것은 도구 요구 파일에만 적혀 있어도 runtime 이다."""
    uses: dict[str, Any] = {"app": "runtime", "mid": "gate", "deep-lib": "build", "tool": "build",
                            "tool-dep": "gate"}  # fmt: skip
    requires = {
        "app": ("Mid>=1", 'tool; extra == "dev"', 'tool-dep; sys_platform == "darwin"'),
        "mid": ("Deep_Lib", "app"),
        "tool": ("tool-dep",),
    }
    assert shipped_uses(uses, requires, "3.14.2") == {
        "app": "runtime", "mid": "runtime", "deep-lib": "runtime", "tool": "build",
        "tool-dep": "gate"}  # fmt: skip


def _with_hooks(world: dict[str, Any]) -> None:
    world["downloader"].wheels["hooks"] = ("1.0", [f"License-Expression: {HOOKS}"])
    base._edit(world, "packaging/requirements-build.txt", base.BUILD + "hooks==1.0\n")


def test_build_kit_tool_gpl_needs_approval(
    world: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-30, BR-28: 승인 없는 도구 GPL 은 종료 2, 판정은 조건부."""
    _with_hooks(world)
    base._approve_final(world)
    record = base._stopped(world, capsys, 2)
    comp = base._by_name(record)["hooks"]
    assert (comp["use"], comp["verdict"], comp["approved_by"]) == ("build", "conditional", None)


def test_build_kit_tool_gpl_with_approval_passes(
    world: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-30, BR-28: 사람이 승인한 도구 GPL 은 통과하고 승인자가 남는다."""
    _with_hooks(world)
    base._edit(world, "license-allowlist.toml",
          base.ALLOWLIST + base._exception("hooks", HOOKS, "이품질", "2027-02-09"))  # fmt: skip
    base._approve_final(world)
    assert base._build(world, "--json") == 0
    comp = {c["name"]: c for c in base._run_json(capsys)["data"]["components"]}["hooks"]
    assert (comp["verdict"], comp["approved_by"]) == ("conditional", "이품질")


def test_build_kit_runtime_gpl_stays_forbidden_even_if_approved(
    world: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-30, BR-28: 납품물의 GPL 은 승인이 있어도 종료 1."""
    world["downloader"].wheels["Django"] = ("5.2.1", ["License-Expression: GPL-3.0-only"])
    signed = base._exception("django", "GPL-3.0-only", "이품질", "2027-02-09")
    base._edit(world, "license-allowlist.toml", base.ALLOWLIST + signed)
    base._approve_final(world)
    assert base._by_name(base._stopped(world, capsys, 1))["Django"]["verdict"] == "forbidden"


def test_build_kit_gpl_needed_by_runtime_cannot_hide_in_build_file(
    world: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """T-30, BR-28: 납품물이 요구하는 GPL 을 빌드 요구 파일에 적어도 금지(종료 1)다."""
    _with_hooks(world)
    world["downloader"].wheels["Django"] = (
        "5.2.1", ["License-Expression: BSD-3-Clause", "Requires-Dist: hooks>=1"])  # fmt: skip
    listed = {"name": "hooks", "version": "1.0", "license": HOOKS, "text": "t"}
    base._edit(world, "packaging/notices.json", json.dumps([*base.NOTICES, listed]))
    base._edit(world, "license-allowlist.toml",
          base.ALLOWLIST + base._exception("hooks", HOOKS, "이품질", "2027-02-09"))  # fmt: skip
    base._approve_final(world)
    comp = base._by_name(base._stopped(world, capsys, 1))["hooks"]
    assert (comp["use"], comp["verdict"]) == ("runtime", "forbidden")


def test_template_allowlist_describes_the_tool_rule() -> None:
    """T-30: 새 프로젝트의 허용 목록에도 도구 GPL 이 조건부로 적혀 있다."""
    path = Path(__file__).resolve().parents[1] / "templates/project/license-allowlist.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert "GPL(납품물에 들어가지 않는 빌드·관문 도구)" in data["conditional"]
    assert "AGPL" in data["forbidden"] and "그 밖의 GPL" in data["forbidden"]
