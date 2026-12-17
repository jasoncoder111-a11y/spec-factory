"""T-02 공장 저장소 뼈대 테스트 (NFR-14, NFR-16, 아키텍처 §3.3·§7.1).

구현 없이 먼저 작성한 테스트다. bench/는 다루지 않는다.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONTEXTS = ("spec", "production", "gate", "approval", "release")
CONTEXT_FILES = ("domain.py", "ports.py", "services.py")
LAYER_SIBLINGS = "sf.spec | sf.production | sf.gate | sf.approval | sf.release"


def _norm(layer: str) -> str:
    """공백 차이를 없애 import-linter 레이어 문자열을 비교한다."""
    return " | ".join(part.strip() for part in layer.split("|"))


def _pyproject() -> dict[str, Any]:
    with (ROOT / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)


def _contracts() -> dict[str, dict[str, Any]]:
    cfg = _pyproject()["tool"]["importlinter"]
    return {c["id"]: c for c in cfg["contracts"]}


def test_skeleton_dirs_and_files_exist() -> None:
    """T-02, NFR-16, 아키텍처 §7.1: 루트 파일과 디렉터리가 있다."""
    assert (ROOT / "AGENTS.md").is_file()
    assert (ROOT / "pyproject.toml").is_file()
    for name in ("templates/project", "prompts", "tests"):
        assert (ROOT / name).is_dir(), name


@pytest.mark.parametrize("package", ["cli", "adapters", *CONTEXTS])
def test_skeleton_package_is_python_package(package: str) -> None:
    """T-02, 아키텍처 §7.1: sf 하위 패키지마다 __init__.py가 있다."""
    assert (ROOT / "sf" / "__init__.py").is_file()
    assert (ROOT / "sf" / package / "__init__.py").is_file()


@pytest.mark.parametrize("context", CONTEXTS)
def test_skeleton_context_has_domain_ports_services(context: str) -> None:
    """T-02, 아키텍처 §7.1: 컨텍스트마다 domain·ports·services가 있다."""
    for filename in CONTEXT_FILES:
        assert (ROOT / "sf" / context / filename).is_file(), filename


def test_pyproject_ruff_rules_and_limits() -> None:
    """T-02, NFR-14, AGENTS.md: C901·PLR0913·PLR0915 선택, 상한 10·5·50."""
    lint = _pyproject()["tool"]["ruff"]["lint"]
    for code in ("C901", "PLR0913", "PLR0915"):
        assert code in lint["select"], code
    assert lint["mccabe"]["max-complexity"] == 10
    assert lint["pylint"]["max-args"] == 5
    assert lint["pylint"]["max-statements"] == 50


def test_pyproject_mypy_pytest_coverage_sections() -> None:
    """T-02, NFR-14: mypy·pytest 설정이 있고 coverage fail_under는 80."""
    tool = _pyproject()["tool"]
    assert "mypy" in tool
    assert "pytest" in tool
    assert tool["coverage"]["report"]["fail_under"] == 80


def test_pyproject_importlinter_root_and_contract_ids() -> None:
    """T-02, 아키텍처 §3.3: root_packages=sf, 계약 id 두 개."""
    cfg = _pyproject()["tool"]["importlinter"]
    assert cfg["root_packages"] == ["sf"]
    assert set(_contracts()) == {"factory-layers", "context-layers"}


def test_pyproject_factory_layers_contract_matches_architecture() -> None:
    """T-02, 아키텍처 §3.3: factory-layers 레이어 순서."""
    contract = _contracts()["factory-layers"]
    assert contract["type"] == "layers"
    assert [_norm(x) for x in contract["layers"]] == [
        "sf.cli",
        "sf.adapters",
        _norm(LAYER_SIBLINGS),
    ]


def test_pyproject_context_layers_contract_matches_architecture() -> None:
    """T-02, 아키텍처 §3.3: context-layers 컨테이너와 레이어."""
    contract = _contracts()["context-layers"]
    assert contract["type"] == "layers"
    assert contract["containers"] == [f"sf.{c}" for c in CONTEXTS]
    assert [_norm(x) for x in contract["layers"]] == [
        "services",
        "(ports)",
        "domain",
    ]


def _lint(workdir: Path) -> subprocess.CompletedProcess[str]:
    exe = Path(sys.executable).parent / "lint-imports"
    return subprocess.run(
        [str(exe), "--no-cache"],
        cwd=workdir,
        env={"PATH": str(exe.parent), "PYTHONPATH": str(workdir)},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def copy_root(tmp_path: Path) -> Path:
    """sf/ 와 pyproject.toml 을 tmp_path 로 복사한다."""
    shutil.copytree(
        ROOT / "sf",
        tmp_path / "sf",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    return tmp_path


def _broken_contract_names(output: str) -> str:
    return "\n".join(line for line in output.splitlines() if "BROKEN" in line)


def test_lint_imports_original_copy_passes(copy_root: Path) -> None:
    """T-02, 아키텍처 §3.3: 원본 복사본은 lint-imports 통과(종료코드 0)."""
    result = _lint(copy_root)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("target", "added", "contract_id"),
    [
        ("spec/domain.py", "import sf.spec.services", "context-layers"),
        ("spec/services.py", "import sf.cli", "factory-layers"),
        ("spec/services.py", "import sf.gate.services", "factory-layers"),
    ],
    ids=["domain-imports-services", "context-imports-cli", "sibling-context"],
)
def test_lint_imports_violation_fails(
    copy_root: Path, target: str, added: str, contract_id: str
) -> None:
    """T-02, NFR-14, 아키텍처 §3.3: 계약을 어기면 해당 계약이 깨진다."""
    assert _lint(copy_root).returncode == 0
    path = copy_root / "sf" / target
    path.write_text(path.read_text(encoding="utf-8") + f"\n{added}\n", encoding="utf-8")
    result = _lint(copy_root)
    assert result.returncode != 0
    name = _contracts()[contract_id]["name"]
    assert name in _broken_contract_names(result.stdout), result.stdout
