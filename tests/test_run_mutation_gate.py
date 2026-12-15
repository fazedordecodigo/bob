"""`run_mutation_gate` no mesmo processo, com o mutmut trocado por um falso.

Os testes da CLI rodam o bob num subprocesso, que importa o pacote instalado e não o mutante.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import bob_quality.mutate as mutate
from bob_quality.config import Config
from bob_quality.diff import GitError, changed_lines
from bob_quality.messages import msg, render
from bob_quality.models import GateResult
from bob_quality.mutate import CACHE_NAME, run_mutation_gate
from bob_quality.tools import SuiteRun, ToolError
from helpers import commit_on_branch, commit_on_main, in_both, init_python_repo

FIXTURE = Path(__file__).parent / "fixtures" / "python_app"
CLASSIFY = (FIXTURE / "cases" / "survive_classify.py").read_text()
WEAK_TEST = (FIXTURE / "cases" / "test_classify_weak.py").read_text()
CONFIG = Config(include=("src/app",))
VERSIONS = {"mutmut": "3.8.0"}
WAIVER = {
    "id": "src/app/weak.py::classify",
    "reason": "o contrato exige estritamente maior que zero",
    "author": "ada",
    "date": "2026-10-12",
}
RESULTS = (
    "    app.weak.x_classify__mutmut_1: survived\n"
    "    app.weak.x_classify__mutmut_2: killed\n"
    "    app.other.x_elsewhere__mutmut_1: survived\n"
)
SHOW = "--- src/app/weak.py\n+++ src/app/weak.py\n@@ -2 +2 @@\n-    if n > 0:\n+    if n >= 0:\n"
SURVIVOR = {
    "id": "app.weak.x_classify__mutmut_1",
    "function": "classify",
    "file": "src/app/weak.py",
    "line": 2,
    "operator": "if n > 0: -> if n >= 0:",
    "status": "survived",
    "waiver": WAIVER["reason"],
    "blocking": False,
    "target": "src/app/weak.py::classify::if n > 0: -> if n >= 0:",
}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_branch(repo, "weak", "src/app/weak.py", CLASSIFY, "add classify")
    commit_on_branch(repo, "weak", "tests/test_classify.py", WEAK_TEST, "weak classify test")
    (repo / ".bob").mkdir()
    (repo / ".bob" / "waivers.yaml").write_text(
        "waivers:\n"
        f"  - id: {WAIVER['id']}\n"
        f"    reason: {WAIVER['reason']}\n"
        f"    author: {WAIVER['author']}\n"
        f"    date: '{WAIVER['date']}'\n"
    )
    monkeypatch.setattr(mutate, "mutmut_version", lambda: VERSIONS["mutmut"])
    return repo


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, list[str], int | None]]:
    seen: list[tuple[Path, list[str], int | None]] = []

    def fake_run(cwd: Path, patterns: list[str], max_workers: int | None) -> None:
        seen.append((cwd, list(patterns), max_workers))

    monkeypatch.setattr(mutate, "run_mutmut", fake_run)
    monkeypatch.setattr(mutate, "mutmut_results", lambda _cwd: RESULTS)
    monkeypatch.setattr(mutate, "mutmut_show", lambda _cwd, _mutant_id: SHOW)
    return seen


def _gate(
    repo: Path, baseline: SuiteRun | None = SuiteRun(0), since_last_run: bool = False
) -> mutate.MutationOutcome:
    with mutate.since_last_run(since_last_run):
        return run_mutation_gate(
            repo, CONFIG, changed_lines(repo, "main"), repo / ".bob", max_workers=2, baseline=baseline
        )


def test_a_fresh_run_mutates_in_the_workdir_and_caches_what_it_found(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    outcome = _gate(repo)
    work = repo / ".bob" / "mutmut"
    cache = json.loads((repo / ".bob" / CACHE_NAME).read_text())

    assert runs == [(work, ["app.weak.x_classify__mutmut*", "*app.weak.x_classify"], 2)]
    assert "source_paths =\n    src/app\n" in (work / "setup.cfg").read_text()
    assert outcome.exit_code == 0
    assert outcome.result == GateResult("mutate", "passed")
    assert outcome.versions == VERSIONS
    assert outcome.waivers == [WAIVER]
    assert outcome.survivors == [SURVIVOR]
    assert outcome.summary["remutated"] == ["src/app/weak.py::classify"]
    assert outcome.summary["reused"] == []
    assert list(cache["functions"]) == ["src/app/weak.py::classify"]
    assert [row["id"] for row in cache["functions"]["src/app/weak.py::classify"]["mutants"]] == [
        "app.weak.x_classify__mutmut_1",
        "app.weak.x_classify__mutmut_2",
    ]


def test_a_waived_unchanged_function_is_reused_without_running_mutmut(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    first = _gate(repo)
    cached = (repo / ".bob" / CACHE_NAME).read_text()

    second = _gate(repo)

    assert len(runs) == 1
    assert second.exit_code == 0
    assert second.versions == VERSIONS
    assert second.waivers == [WAIVER]
    assert second.survivors == first.survivors
    assert second.summary["remutated"] == []
    assert second.summary["reused"] == ["src/app/weak.py::classify"]
    assert json.loads((repo / ".bob" / CACHE_NAME).read_text()) == json.loads(cached)


def test_since_last_run_reuses_an_unchanged_survivor_and_remutates_an_edited_one(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    (repo / ".bob" / "waivers.yaml").unlink()
    first = _gate(repo)
    default = _gate(repo)

    assert first.exit_code == 3
    assert default.summary["remutated"] == ["src/app/weak.py::classify"]
    assert len(runs) == 2

    reused = _gate(repo, since_last_run=True)

    assert len(runs) == 2
    assert reused.exit_code == 3
    assert reused.result.status == "failed"
    assert reused.summary["remutated"] == []
    assert reused.summary["reused"] == ["src/app/weak.py::classify"]
    assert [row["id"] for row in reused.survivors] == ["app.weak.x_classify__mutmut_1"]
    assert reused.survivors[0]["blocking"] is True

    weak = repo / "src" / "app" / "weak.py"
    weak.write_text(weak.read_text().replace('"pos"', '"positive"'))
    edited = _gate(repo, since_last_run=True)

    assert len(runs) == 3
    assert edited.summary["remutated"] == ["src/app/weak.py::classify"]
    assert edited.summary["reused"] == []


def test_a_failed_worktree_projection_warns_with_the_git_reason(
    repo: Path, runs: list[tuple[Path, list[str], int | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_cwd: Path, _lines: dict[str, set[int]]) -> dict[str, set[int]]:
        raise GitError(msg("git.command_failed", command="diff", detail="fatal: bad object"))

    monkeypatch.setattr(mutate, "worktree_lines", broken)
    outcome = _gate(repo)

    assert outcome.exit_code == 0
    assert outcome.result.name == "mutate"
    assert outcome.result.status == "warn"
    assert outcome.result.reason is not None
    assert render(outcome.result.reason, "en") == (
        "worktree projection skipped, measuring the committed lines: "
        "git diff failed: fatal: bad object"
    )
    assert outcome.summary["remutated"] == ["src/app/weak.py::classify"]


def test_a_failed_worktree_projection_joins_the_failure_reason(
    repo: Path, runs: list[tuple[Path, list[str], int | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_cwd: Path, _lines: dict[str, set[int]]) -> dict[str, set[int]]:
        raise GitError(msg("git.command_failed", command="diff", detail="fatal: bad object"))

    (repo / ".bob" / "waivers.yaml").unlink()
    monkeypatch.setattr(mutate, "worktree_lines", broken)
    outcome = _gate(repo)

    assert outcome.exit_code == 3
    assert outcome.result.name == "mutate"
    assert outcome.result.status == "failed"
    assert outcome.result.reason is not None
    assert render(outcome.result.reason, "pt-BR").endswith(
        "; projeção na worktree ignorada, medindo as linhas do commit: "
        "git diff falhou: fatal: bad object"
    )


PROJECTION_NOTE = (
    "worktree projection skipped, measuring the committed lines: "
    "git diff failed: fatal: bad object"
)


@pytest.mark.parametrize(
    ("status", "before", "after"),
    [
        ("not_run", None, PROJECTION_NOTE),
        ("failed", "1 survivor", f"1 survivor; {PROJECTION_NOTE}"),
    ],
)
def test_a_failed_worktree_projection_keeps_the_status_and_adds_its_reason(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    before: str | None,
    after: str,
) -> None:
    def broken(_cwd: Path, _lines: dict[str, set[int]]) -> dict[str, set[int]]:
        raise GitError(msg("git.command_failed", command="diff", detail="fatal: bad object"))

    def measured(*_args: object) -> mutate.MutationOutcome:
        return mutate.MutationOutcome(GateResult("mutate", status, before), 3, {}, [], [], {})

    monkeypatch.setattr(mutate, "worktree_lines", broken)
    monkeypatch.setattr(mutate, "_measure", measured)
    outcome = _gate(repo)

    assert outcome.exit_code == 3
    assert outcome.result.name == "mutate"
    assert outcome.result.status == status
    assert outcome.result.reason is not None
    assert render(outcome.result.reason, "en") == after


def test_since_last_run_does_not_outlive_its_command(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    (repo / ".bob" / "waivers.yaml").unlink()
    _gate(repo)
    _gate(repo, since_last_run=True)
    after = _gate(repo)

    assert len(runs) == 2
    assert after.summary["remutated"] == ["src/app/weak.py::classify"]


def test_since_last_run_remeasures_a_survivor_when_other_production_code_changes(
    repo: Path, runs: list[tuple[Path, list[str], int | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".bob" / "waivers.yaml").unlink()
    flags = repo / "src" / "app" / "flags.py"
    flags.write_text("BLOCK = True\n")
    first = _gate(repo)
    flags.write_text("BLOCK = False\n")
    monkeypatch.setattr(
        mutate, "mutmut_results", lambda _cwd: RESULTS.replace("mutmut_1: survived", "mutmut_1: killed")
    )
    second = _gate(repo, since_last_run=True)

    assert first.exit_code == 3
    assert len(runs) == 2
    assert second.exit_code == 0
    assert second.summary["remutated"] == ["src/app/weak.py::classify"]
    assert second.survivors == []


def test_a_reused_waived_survivor_follows_its_function_down_the_file(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    first = _gate(repo)
    weak = repo / "src" / "app" / "weak.py"
    weak.write_text("# classify\n\n" + weak.read_text())
    moved = _gate(repo, since_last_run=True)

    assert len(runs) == 1
    assert moved.summary["reused"] == ["src/app/weak.py::classify"]
    assert [row["line"] for row in moved.survivors] == [row["line"] + 2 for row in first.survivors]


def test_a_waived_function_carried_past_a_suite_change_is_remeasured_back_in_scope(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    _gate(repo)
    (repo / "tests" / "test_extra.py").write_text("def test_extra():\n    assert True\n")
    with mutate.since_last_run(True):
        run_mutation_gate(repo, CONFIG, {}, repo / ".bob", max_workers=2, baseline=SuiteRun(0))
    back = _gate(repo, since_last_run=True)

    assert len(runs) == 2
    assert back.summary["remutated"] == ["src/app/weak.py::classify"]


def test_since_last_run_remeasures_survivors_when_production_code_is_unreadable(
    repo: Path, runs: list[tuple[Path, list[str], int | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".bob" / "waivers.yaml").unlink()
    _gate(repo)

    def unreadable(_cwd: Path) -> str:
        raise PermissionError("vendor/internal.py")

    monkeypatch.setattr(mutate, "source_fingerprint", unreadable)
    again = _gate(repo, since_last_run=True)

    assert len(runs) == 2
    assert again.exit_code == 3
    assert again.summary["remutated"] == ["src/app/weak.py::classify"]


def test_a_latin1_local_edit_outside_python_still_reaches_a_verdict(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    (repo / ".bob" / "waivers.yaml").unlink()
    commit_on_branch(repo, "weak", "docs/notes.txt", "cafe\n", "notes")
    (repo / "docs" / "notes.txt").write_bytes("café\n".encode("latin-1"))

    outcome = _gate(repo)

    assert len(runs) == 1
    assert outcome.exit_code == 3


def test_a_removal_whose_anchor_was_deleted_locally_still_mutates_the_function(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runs: list[tuple[Path, list[str], int | None]],
) -> None:
    monkeypatch.setattr(mutate, "mutmut_version", lambda: VERSIONS["mutmut"])
    repo = init_python_repo(tmp_path / "repo")
    flow = "def flow(n: int) -> bool:\n    x = n\n    print(x)\n    return x > 0\n"
    commit_on_main(repo, "src/app/flow.py", flow, "add flow")
    commit_on_branch(repo, "work", "src/app/flow.py", flow.replace("    print(x)\n", ""), "drop print")
    (repo / "src" / "app" / "flow.py").write_text("def flow(n: int) -> bool:\n    return n > 0\n")

    _gate(repo)

    assert len(runs) == 1


def test_a_changed_function_swapped_with_a_comment_locally_is_still_mutated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runs: list[tuple[Path, list[str], int | None]],
) -> None:
    monkeypatch.setattr(mutate, "mutmut_version", lambda: VERSIONS["mutmut"])
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "src/app/flow.py", "def f():\n    return 1\n# old note\n", "add f")
    commit_on_branch(repo, "work", "src/app/flow.py", "def f():\n    return 2\n# old note\n", "f=2")
    (repo / "src" / "app" / "flow.py").write_text("# a brand new note\ndef f():\n    return 3\n")

    _gate(repo)

    assert len(runs) == 1


def test_a_branch_function_deleted_locally_does_not_mutate_its_neighbour(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runs: list[tuple[Path, list[str], int | None]],
) -> None:
    monkeypatch.setattr(mutate, "mutmut_version", lambda: VERSIONS["mutmut"])
    repo = init_python_repo(tmp_path / "repo")
    old = "def old():\n    return 1\n"
    commit_on_main(repo, "src/app/flow.py", old, "add old")
    commit_on_branch(repo, "work", "src/app/flow.py", old + "\n\ndef new():\n    return 2\n", "add new")
    (repo / "src" / "app" / "flow.py").write_text(old)

    outcome = _gate(repo)

    assert runs == []
    assert outcome.exit_code == 0


def test_a_waived_function_carried_under_the_same_key_is_reused_back_in_scope(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    _gate(repo)
    with mutate.since_last_run(True):
        run_mutation_gate(repo, CONFIG, {}, repo / ".bob", max_workers=2, baseline=SuiteRun(0))
    back = _gate(repo, since_last_run=True)

    assert len(runs) == 1
    assert back.summary["remutated"] == []


def test_a_function_inserted_above_locally_does_not_take_the_branch_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runs: list[tuple[Path, list[str], int | None]],
) -> None:
    monkeypatch.setattr(mutate, "mutmut_version", lambda: VERSIONS["mutmut"])
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "src/app/flow.py", "def f(n):\n    return n > 0\n", "add f")
    commit_on_branch(repo, "work", "src/app/flow.py", "def f(n):\n    return n > 1\n", "f>1")
    (repo / "src" / "app" / "flow.py").write_text(
        "def g(n):\n    return n < 0\n\n\ndef f(n):\n    return n > 1\n"
    )

    _gate(repo)

    patterns = " ".join(runs[0][1])
    assert "x_f" in patterns
    assert "x_g" not in patterns


def test_the_baseline_runs_in_the_repo_when_no_exit_is_given(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(mutate, "pytest_exit_code", lambda cwd: seen.append(cwd) or SuiteRun(0))

    _gate(repo, baseline=None)

    assert seen == [repo]


def test_a_failed_baseline_names_pytest_its_exit_and_the_output_tail(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    monkeypatch.setattr(mutate, "pytest_exit_code", lambda _cwd: SuiteRun(1, "1 failed in 0.01s"))

    outcome = _gate(repo, baseline=None)

    assert outcome.exit_code == 2
    assert in_both(outcome.result.reason) == (
        "baseline tests failed before measuring (pytest exit 1): 1 failed in 0.01s",
        "testes da baseline falharam antes de medir (pytest saiu com 1): 1 failed in 0.01s",
    )
    assert runs == []


def test_a_failed_baseline_from_crap_keeps_the_output_tail(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    outcome = _gate(repo, baseline=SuiteRun(1, "1 failed in 0.01s"))

    assert outcome.exit_code == 2
    assert in_both(outcome.result.reason)[0] == (
        "baseline tests failed before measuring (pytest exit 1): 1 failed in 0.01s"
    )
    assert runs == []


def test_a_baseline_that_cannot_run_keeps_versions_and_waivers(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    def broken(_cwd: Path) -> SuiteRun:
        raise ToolError("pytest is gone")

    monkeypatch.setattr(mutate, "pytest_exit_code", broken)

    outcome = _gate(repo, baseline=None)

    assert outcome.exit_code == 4
    assert outcome.versions == VERSIONS
    assert [row["id"] for row in outcome.waivers] == [WAIVER["id"]]


def test_a_mutmut_failure_keeps_versions_and_waivers(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_cwd: Path, _patterns: list[str], _workers: int | None) -> None:
        raise ToolError("mutmut is gone")

    monkeypatch.setattr(mutate, "run_mutmut", broken)

    outcome = _gate(repo)

    assert outcome.exit_code == 4
    assert outcome.versions == VERSIONS
    assert [row["id"] for row in outcome.waivers] == [WAIVER["id"]]


def test_a_missing_mutmut_exits_4_without_versions(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> str:
        raise ToolError("mutmut not found")

    monkeypatch.setattr(mutate, "mutmut_version", broken)

    outcome = _gate(repo)

    assert outcome.exit_code == 4
    assert outcome.result.name == "mutate"
    assert outcome.result.status == "not_run"
    assert in_both(outcome.result.reason) == (
        "missing tool: mutmut not found",
        "ferramenta ausente: mutmut not found",
    )
    assert outcome.versions == {}
    assert outcome.waivers == []
    assert outcome.survivors == []
    assert outcome.summary == {"remutated": [], "reused": []}



def test_a_waived_function_that_no_longer_exists_leaves_the_cache(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    _gate(repo)
    (repo / "src" / "app" / "weak.py").unlink()

    run_mutation_gate(repo, CONFIG, {}, repo / ".bob", max_workers=2, baseline=SuiteRun(0))

    cache = json.loads((repo / ".bob" / CACHE_NAME).read_text())
    assert "src/app/weak.py::classify" not in cache["functions"]


def test_the_gate_lizards_only_the_diff_and_then_the_cached_files(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    seen: list[list[str]] = []
    real = mutate.run_lizard_csv

    def spy(cwd: Path, include: list[str], exclude: tuple[str, ...]) -> str:
        seen.append(list(include))
        return real(cwd, include, exclude)

    monkeypatch.setattr(mutate, "run_lizard_csv", spy)
    (repo / "src" / "app" / "other.py").write_text("def elsewhere(n):\n    return n\n")

    _gate(repo)
    run_mutation_gate(repo, CONFIG, {}, repo / ".bob", max_workers=2, baseline=SuiteRun(0))

    assert seen == [["src/app/weak.py"], ["src/app/weak.py"]]


def test_the_gate_lizards_a_large_diff_in_batches(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    seen: list[list[str]] = []
    real = mutate.run_lizard_csv

    def spy(cwd: Path, include: list[str], exclude: tuple[str, ...]) -> str:
        seen.append(list(include))
        return real(cwd, include, exclude)

    wanted = frozenset({"src/app/weak.py", "src/app/other.py", "src/app/third.py"})
    (repo / "src" / "app" / "other.py").write_text("def elsewhere(n):\n    return n\n")
    (repo / "src" / "app" / "third.py").write_text("def third(n):\n    return n\n")
    whole = mutate._measured_functions(repo, CONFIG, wanted)
    monkeypatch.setattr(mutate, "run_lizard_csv", spy)
    monkeypatch.setattr(mutate, "_LIZARD_BATCH", 2)

    functions = mutate._measured_functions(repo, CONFIG, wanted)

    assert sorted(len(batch) for batch in seen) == [1, 2]
    assert sorted(path for batch in seen for path in batch) == sorted(wanted)
    assert sorted(functions, key=repr) == sorted(whole, key=repr)
    assert {item.file for item in functions} == wanted


def test_a_suite_fingerprint_failure_keeps_versions_and_waivers(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    def broken(_cwd: Path) -> str:
        raise ToolError("git is gone")

    monkeypatch.setattr(mutate, "suite_fingerprint", broken)

    outcome = _gate(repo)

    assert outcome.exit_code == 4
    assert outcome.result == GateResult("mutate", "not_run", "git is gone")
    assert outcome.versions == VERSIONS
    assert outcome.waivers == [WAIVER]
    assert runs == []


def test_an_invalid_cache_keeps_versions_and_waivers(
    repo: Path, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    (repo / ".bob" / CACHE_NAME).write_text("{")

    outcome = _gate(repo)

    assert outcome.exit_code == 4
    assert outcome.result.status == "not_run"
    assert getattr(outcome.result.reason, "key", None) == "mutate.cache_invalid"
    assert outcome.versions == VERSIONS
    assert outcome.waivers == [WAIVER]
    assert runs == []


def test_a_lizard_failure_keeps_versions_and_waivers(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runs: list[tuple[Path, list[str], int | None]]
) -> None:
    def broken(_cwd: Path, _include: list[str], _exclude: tuple[str, ...]) -> str:
        raise ToolError("lizard is gone")

    monkeypatch.setattr(mutate, "run_lizard_csv", broken)

    outcome = _gate(repo)

    assert outcome.exit_code == 4
    assert outcome.result == GateResult("mutate", "not_run", "lizard is gone")
    assert outcome.versions == VERSIONS
    assert outcome.waivers == [WAIVER]
    assert runs == []


def test_a_failed_show_is_counted_in_the_reason(
    repo: Path, runs: list[tuple[Path, list[str], int | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_show(_cwd: Path, mutant_id: str) -> str:
        raise ToolError(f"mutmut show {mutant_id} failed")

    monkeypatch.setattr(mutate, "mutmut_show", broken_show)

    outcome = _gate(repo)

    assert outcome.exit_code == 3
    assert outcome.result.status == "failed"
    first = "app.weak.x_classify__mutmut_1"
    assert in_both(outcome.result.reason or "") == (
        "survivor without waiver: classify@:0; "
        f"mutmut show failed for 1 mutant (first: {first}); file, line and operator unavailable",
        "sobrevivente sem waiver: classify@:0; "
        f"mutmut show falhou para 1 mutante (primeiro: {first}); "
        "arquivo, linha e operador indisponíveis",
    )
    assert outcome.notes == (msg("mutate.show_failed_one", count=1, first=first),)
    assert [(row["file"], row["line"], row["operator"]) for row in outcome.survivors] == [
        ("", 0, "")
    ]


def test_a_failed_show_on_a_passing_run_keeps_the_note() -> None:
    from bob_quality.models import Mutant

    killed = Mutant("app.weak.x_classify__mutmut_2", "classify", "src/app/weak.py", 2, "", "killed")

    outcome = mutate.finish_outcome([killed], {}, [], [], VERSIONS, [], ["app.weak.x_classify__mutmut_1"])

    note = msg("mutate.show_failed_one", count=1, first="app.weak.x_classify__mutmut_1")
    assert outcome.exit_code == 0
    assert outcome.result == GateResult("mutate", "passed", note)
    assert outcome.notes == (note,)
