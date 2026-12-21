"""Testes do delta de CRAP em relação ao merge-base."""

from __future__ import annotations

import json
from pathlib import Path

from bob_quality.core import apply_crap_delta
from bob_quality.crap_delta import base_crap_by_function
from bob_quality.models import FunctionMetric
from helpers import commit_on_branch, commit_on_main, init_python_repo, run_bob


def _metric(
    name: str,
    file: str,
    *,
    cc: int = 1,
    coverage: float = 0.0,
    crap: float = 2.0,
    changed: bool = True,
) -> FunctionMetric:
    return FunctionMetric(
        lang="python",
        module="src.app.mod",
        name=name,
        file=file,
        start_line=1,
        end_line=5,
        cc=cc,
        coverage=coverage,
        crap=crap,
        changed=changed,
    )


def test_apply_crap_delta_computes_positive_negative_zero_and_none() -> None:
    metrics = [
        _metric("grew", "src/a.py", crap=12.5, changed=True),
        _metric("shrank", "src/a.py", crap=3.25, changed=True),
        _metric("same", "src/a.py", crap=4.0, changed=True),
        _metric("brand_new", "src/a.py", crap=6.0, changed=True),
        _metric("untouched", "src/b.py", crap=20.0, changed=False),
    ]
    base = {
        ("src/a.py", "grew"): 2.0,
        ("src/a.py", "shrank"): 10.0,
        ("src/a.py", "same"): 4.0,
        ("src/b.py", "untouched"): 5.0,
    }

    updated = apply_crap_delta(metrics, base)

    assert [item.delta for item in updated] == [10.5, -6.75, 0.0, None, None]


def test_bob_check_computes_positive_and_negative_crap_delta(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    base_code = (
        "def grew(x):\n"
        "    return x\n"
        "\n"
        "def shrank(x):\n"
        "    if x > 0:\n"
        "        if x > 10:\n"
        "            return 2\n"
        "        return 1\n"
        "    return 0\n"
    )
    commit_on_main(repo, "src/app/work.py", base_code, "base work")
    branch_code = (
        "def grew(x):\n"
        "    if x > 0:\n"
        "        if x > 10:\n"
        "            return 2\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def shrank(x):\n"
        "    return x\n"
        "\n"
        "def added(x):\n"
        "    return x + 1\n"
    )
    commit_on_branch(repo, "feat", "src/app/work.py", branch_code, "change work")

    result = run_bob(repo, "check", "--gates", "crap", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())
    by_name = {row["name"]: row for row in payload["top_crap"]}

    assert result.returncode == 1, result.stderr
    assert by_name["grew"]["delta"] == 10.0
    assert by_name["shrank"]["delta"] == -10.0
    assert by_name["added"]["delta"] is None


def test_base_crap_by_function_handles_missing_base_and_new_files(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    metrics = [_metric("fresh", "src/app/new.py", cc=2, coverage=0.0, crap=6.0, changed=True)]

    assert base_crap_by_function(repo, "main", metrics) == {}
    assert base_crap_by_function(repo, "no-such-ref", metrics) == {}
    assert base_crap_by_function(repo, "main", []) == {}
    assert base_crap_by_function(repo, "main", [_metric("x", "../escape.py")]) == {}
