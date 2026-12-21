"""Testes do delta de CRAP em relação ao merge-base."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bob_quality.core import apply_crap_delta
from bob_quality.crap_delta import base_crap_by_function
from bob_quality.models import FunctionMetric
from helpers import commit_on_branch, commit_on_main, git, init_python_repo, run_bob


def _metric(
    name: str,
    file: str,
    *,
    lang: str = "python",
    start_line: int = 1,
    cc: int = 1,
    coverage: float = 0.0,
    crap: float = 2.0,
    changed: bool = True,
) -> FunctionMetric:
    return FunctionMetric(
        lang=lang,
        module="src.app.mod",
        name=name,
        file=file,
        start_line=start_line,
        end_line=start_line + 4,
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
        metrics[0]: 2.0,
        metrics[1]: 10.0,
        metrics[2]: 4.0,
        metrics[4]: 5.0,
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


@pytest.mark.parametrize(
    ("lang", "file", "existing", "addition"),
    [
        (
            "python",
            "src/app/work.py",
            "class Existing:\n    def run(self, x):\n        return x\n",
            "class Added:\n    def run(self, x):\n        return x\n",
        ),
        (
            "typescript",
            "src/app/work.ts",
            "class Existing {\n    run(x: number) {\n        return x; }\n}\n",
            "class Added {\n    run(x: number) {\n        return x; }\n}\n",
        ),
    ],
)
def test_only_existing_method_gets_delta_for_homonyms(
    tmp_path: Path, lang: str, file: str, existing: str, addition: str
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, file, existing, "existing method")
    guard = "if (x > 0)" if lang == "typescript" else "if x > 0:"
    edited = existing.replace("return x", f"{guard}\n            return x")
    commit_on_branch(repo, "feat", file, addition + "\n" + edited, "add and edit methods")
    metrics = [
        _metric("run", file, lang=lang, start_line=addition.count("\n") + 3, cc=2, crap=6.0),
        _metric("run", file, lang=lang, start_line=2, coverage=1.0, crap=1.0),
    ]

    updated = apply_crap_delta(metrics, base_crap_by_function(repo, "main", metrics))

    assert [item.delta for item in updated] == [4.0, None]


def test_bob_check_computes_crap_delta_for_edited_function_in_renamed_file(
    tmp_path: Path,
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    old = "src/app/antes.py"
    new = "src/app/código novo.py"
    base_code = (
        "# Long enough for Git to detect a rename even with the edited function.\n\n"
        "def work(x):\n"
        "    return x\n"
    )
    commit_on_main(repo, old, base_code, "base work")
    git(repo, "checkout", "-b", "feat")
    git(repo, "mv", old, new)
    branch_code = base_code.replace("    return x", "    if x > 0:\n        return x\n    return 0")
    (repo / new).write_text(branch_code)
    git(repo, "add", new)
    git(repo, "commit", "-m", "rename file and edit work")
    assert git(repo, "diff", "-M", "--name-status", "main", "HEAD").startswith("R")

    result = run_bob(repo, "check", "--gates", "crap", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 0, result.stderr
    assert [(row["file"], row["name"], row["delta"]) for row in payload["top_crap"]] == [
        (new, "work", 4.0),
    ]
