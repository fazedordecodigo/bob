"""Testes do delta de CRAP em relação ao merge-base."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

from bob_quality import crap_delta
from bob_quality.adapters import class_scope
from bob_quality.adapters.class_scope import ClassScope, FunctionScope, SourceScopes, class_scopes
from bob_quality.adapters.lizard import parse_lizard_csv
from bob_quality.core import apply_crap_delta
from bob_quality.crap_delta import base_crap_by_function
from bob_quality.diff import changed_lines
from bob_quality.models import CyclomaticFunction, FunctionMetric
from bob_quality.probe import build_metrics
from bob_quality.tools import run_lizard_csv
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


def test_apply_crap_delta_rounds_to_two_decimal_places() -> None:
    item = _metric("work", "src/a.py", crap=4.126)

    updated = apply_crap_delta([item], {item: 2.0})

    assert updated[0].delta == 2.13


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (1, FunctionScope(())),
        (2, FunctionScope(("Outer",))),
        (3, FunctionScope(("Outer", "Inner"))),
        (4, FunctionScope(("Outer", "Inner"))),
        (5, None),
        (6, FunctionScope(("Other",))),
        (7, FunctionScope(())),
    ],
)
def test_unmapped_function_uses_unambiguous_enclosing_scope(
    line: int, expected: FunctionScope | None,
) -> None:
    scopes = SourceScopes(
        [
            ClassScope(2, 5, ("Outer",)),
            ClassScope(3, 4, ("Outer", "Inner")),
            ClassScope(5, 6, ("Other",)),
        ],
        {},
    )

    assert scopes.function_scope(line, line, "unmapped") == expected


def test_python_class_scope_distinguishes_nested_functions_and_property_accessors(
    tmp_path: Path,
) -> None:
    file = "scopes.py"
    (tmp_path / file).write_text(
        "def factory():\n"
        "    class Inner:\n"
        "        @property\n"
        "        def value(self):\n"
        "            return 1\n"
        "        @value.deleter\n"
        "        def value(self):\n"
        "            pass\n"
    )
    scopes = class_scopes(tmp_path, [file], "python")[file]
    owner = ("factory", "Inner")

    assert scopes.function_scope(4, 5, "factory.Inner.value") == FunctionScope(owner)
    assert scopes.function_scope(7, 8, "factory.Inner.value") == FunctionScope(owner, "deleter")
    assert scopes.classes == [ClassScope(2, 8, owner)]
    assert scopes.functions[4, "value"][0].last == 5


@pytest.mark.parametrize("exit_code", [0, 1])
def test_typescript_scope_probe_uses_packaged_node_modules_and_rejects_failed_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int,
) -> None:
    prefix = tmp_path / "plugin"
    monkeypatch.setattr(class_scope, "npm_prefix", lambda: prefix)
    stdout = json.dumps({"work.ts": [[[1, 3, ["Outer"]]], [[2, 2, "run", ["Outer"]]]]})

    def run(
        args: list[str], *, cwd: Path, input: str, capture_output: bool, text: bool,
        check: bool = False, env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        assert env is not None and env["NODE_PATH"] == str(prefix / "node_modules")
        if check and exit_code:
            raise subprocess.CalledProcessError(exit_code, args, output=stdout)
        return subprocess.CompletedProcess(args, exit_code, stdout)

    monkeypatch.setattr(class_scope.subprocess, "run", run)
    scopes = class_scopes(tmp_path, ["work.ts"], "typescript")

    if exit_code:
        assert scopes == {}
    else:
        assert scopes["work.ts"].function_scope(2, 2, "unmapped") == FunctionScope(("Outer",))


def test_class_scope_is_ambiguous_when_two_declarations_share_the_same_span(tmp_path: Path) -> None:
    file = "work.ts"
    (tmp_path / file).write_text(
        "class A { run() { return 1; } } class B { run() { return 2; } }\n"
    )
    scopes = class_scopes(tmp_path, [file], "typescript")[file]

    assert scopes.function_scope(1, 1, "run") is None


def test_typescript_exact_dotted_name_takes_priority_over_scope_fallback(tmp_path: Path) -> None:
    file = "work.ts"
    (tmp_path / file).write_text(
        'class A { "a.b"() { return 1; } } class B { run() { return 2; } }\n'
    )
    scopes = class_scopes(tmp_path, [file], "typescript")[file]

    assert scopes.function_scope(1, 1, '"a.b"') == FunctionScope(("A",))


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


def _measure_deltas(
    repo: Path, file: str, lang: str = "python"
) -> list[FunctionMetric]:
    functions = parse_lizard_csv(run_lizard_csv(repo, [file], [], language=lang))
    metrics = build_metrics(repo, functions, {}, changed_lines(repo, "main"), lang)
    return apply_crap_delta(metrics, base_crap_by_function(repo, "main", metrics))


def test_base_map_excludes_unchanged_function_in_changed_file(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.py"
    commit_on_main(repo, file, "def touched():\n    pass\n\ndef untouched():\n    pass\n", "base")
    touched = _metric("touched", file)
    untouched = _metric("untouched", file, changed=False, start_line=4)

    assert base_crap_by_function(repo, "main", [touched, untouched]) == {touched: 2.0}


def test_base_map_skips_missing_language_and_measures_remaining_files(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.py"
    commit_on_main(repo, file, "def work():\n    return 1\n", "base")
    python = _metric("work", file)
    missing = _metric("fresh", "src/app/fresh.ts", lang="typescript")

    assert base_crap_by_function(repo, "main", [missing, python]) == {python: 2.0}


def test_base_probe_bounds_lizard_to_each_languages_staged_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    py, ts = "src/app/a.py", "src/app/b.ts"
    commit_on_main(repo, py, "def first():\n    return 1\n", "Python base")
    commit_on_main(repo, ts, "function second() {\n  return 2;\n}\n", "TypeScript base")
    metrics = [_metric("first", py), _metric("second", ts, lang="typescript")]
    requests = []

    def measure(
        cwd: Path, include: list[str], exclude: list[str], language: str = "python",
    ) -> str:
        requests.append((include, language))
        return run_lizard_csv(cwd, include, exclude, language)

    monkeypatch.setattr(crap_delta, "run_lizard_csv", measure)

    assert base_crap_by_function(repo, "main", metrics) == dict.fromkeys(metrics, 2.0)
    assert requests == [([py], "python"), ([ts], "typescript")]


def test_stage_skips_invalid_and_missing_blobs_without_abandoning_valid_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    stage = tmp_path / "stage"
    stage.mkdir()
    reads = []

    def read_blob(cwd: Path, rev: str, rel: str) -> bytes | None:
        reads.append(rel)
        return b"def work(): pass\n" if rel == "valid.py" else None

    monkeypatch.setattr(crap_delta, "_git_blob", read_blob)
    files = ["../escape.py", str(tmp_path / "absolute.py"), "missing.py", "valid.py"]

    assert crap_delta._stage_blobs(tmp_path, "base", stage, files, {}) == ["valid.py"]
    assert reads == ["missing.py", "valid.py"]


def test_base_scope_probe_skips_outputs_outside_staging_root(tmp_path: Path) -> None:
    functions = [
        CyclomaticFunction("../escape.py", "work", 1, 1, 2),
        CyclomaticFunction("valid.py", "work", 1, 1, 3),
    ]
    scopes = {"valid.py": SourceScopes([], {})}

    assert crap_delta._unique_cc(tmp_path, functions, scopes) == {
        ("valid.py", FunctionScope(()), "work"): 3,
    }


def test_ambiguous_scope_does_not_get_a_base_identity(tmp_path: Path) -> None:
    functions = [CyclomaticFunction("work.ts", "work", 1, 1, 2)]
    scopes = {"work.ts": SourceScopes([ClassScope(1, 1, ("A",)), ClassScope(1, 1, ("B",))], {})}

    assert crap_delta._unique_cc(tmp_path, functions, scopes) == {}


@pytest.mark.parametrize("duplicate_on_main", [True, False])
def test_repeated_definitions_are_not_paired(tmp_path: Path, duplicate_on_main: bool) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.py"
    old = "def work(x):\n    return x\n"
    new = "def work(x):\n    if x:\n        return x\n    return 0\n"
    commit_on_main(repo, file, old * (2 if duplicate_on_main else 1), "base definitions")
    commit_on_branch(repo, "feat", file, new * (1 if duplicate_on_main else 2), "edit definitions")

    assert [item.delta for item in _measure_deltas(repo, file)] == (
        [None] if duplicate_on_main else [None, None]
    )


def test_deltas_use_all_committed_renames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    funcs = [
        ("alpha", "src/app/a.py", "src/app/new_a.py"),
        ("beta", "src/app/b.py", "src/app/new_b.py"),
    ]
    for name, old, _ in funcs:
        code = f"def {name}():\n    return 1\n"
        commit_on_main(repo, old, code, f"add {name}")
    git(repo, "checkout", "-b", "feat")
    for _, old, new in funcs:
        git(repo, "mv", old, new)
    (repo / "src/app/0_unrelated.py").write_text("# unrelated addition\n")
    (repo / "HEAD").write_text("# same name as the revision\n")
    git(repo, "add", "src/app/0_unrelated.py", "HEAD")
    git(repo, "commit", "-m", "rename both files")
    git(repo, "mv", funcs[0][2], "src/app/worktree_only.py")
    (repo / funcs[0][2]).write_text("def alpha():\n    return 1\n")
    metrics = [_metric(name, new) for name, _, new in funcs]
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "diff.renames")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")

    assert base_crap_by_function(repo, "main", metrics) == dict.fromkeys(metrics, 2.0)
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "diff.relative")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    assert crap_delta._renamed_paths(repo / "src", git(repo, "rev-parse", "main")) == {
        new: old for _, old, new in funcs
    }


def test_generated_expression_does_not_abort_crap_delta(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.py"
    expr = "+".join(["1"] * 1500)
    base = f"def work(x):\n    return {expr}\n"
    head = f"def work(x):\n    if x:\n        return {expr}\n    return 0\n"
    commit_on_main(repo, file, base, "generated expression")
    commit_on_branch(repo, "feat", file, head, "edit generated function")

    assert [(item.name, item.delta) for item in _measure_deltas(repo, file)] == [
        ("work", 4.0),
    ]


def test_ast_parse_recursion_error_skips_only_the_affected_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    too_deep = b"def deep(): pass\n"
    (tmp_path / "deep.py").write_bytes(too_deep)
    (tmp_path / "normal.py").write_text("def normal(): pass\n")
    parse = ast.parse

    def parse_with_limit(source: bytes) -> ast.Module:
        if source == too_deep:
            raise RecursionError
        return parse(source)

    monkeypatch.setattr(ast, "parse", parse_with_limit)

    assert set(class_scopes(tmp_path, ["deep.py", "normal.py"], "python")) == {"normal.py"}


@pytest.mark.parametrize(("opening", "closing"), [("", ""), ("(", ")")])
def test_typescript_factory_returning_class_on_same_line_keeps_delta(
    tmp_path: Path, opening: str, closing: str
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.ts"
    commit_on_main(repo, file, "const make = (x: boolean) => x;\n", "base factory")
    head = (
        f"const make = {opening}(x: boolean) => class Foo {{\n"
        "  run() { return x ? 1 : 0; }\n"
        f"}}{closing};\n"
    )
    commit_on_branch(repo, "feat", file, head, "return a class from factory")

    assert {item.name: item.delta for item in _measure_deltas(repo, file, "typescript")} == {
        "make": 0.0,
        "run": None,
    }


@pytest.mark.parametrize("separate_lines", [True, False])
def test_new_typescript_overloads_do_not_hide_implementation_delta(
    tmp_path: Path, separate_lines: bool
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.ts"
    base = "class Worker {\n  run(x: string | number) { return x; }\n}\n"
    separator = "\n  " if separate_lines else " "
    head = (
        "class Worker {\n"
        f"  run(x: string): string;{separator}"
        f"run(x: number): number;{separator}"
        "run(x: string | number) {\n"
        "    if (typeof x === 'string') return x.trim();\n"
        "    return x;\n"
        "  }\n"
        "}\n"
    )
    commit_on_main(repo, file, base, "base method")
    commit_on_branch(repo, "feat", file, head, "edit method and add overload signatures")

    updated = _measure_deltas(repo, file, "typescript")

    assert [item.start_line for item in updated] == ([2, 3, 4] if separate_lines else [2, 2, 2])
    assert [item.delta for item in updated] == [None, None, 4.0]


def test_typescript_arrow_function_type_does_not_hide_implementation_delta(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.ts"
    base = "const fn: (x: number) => number = (x) => x;\n"
    head = "const fn: (x: number) => number = (x) => x ? 1 : 0;\n"
    commit_on_main(repo, file, base, "base typed arrow")
    commit_on_branch(repo, "feat", file, head, "edit typed arrow")

    assert [(item.name, item.delta) for item in _measure_deltas(repo, file, "typescript")] == [
        ("fn", 4.0),
    ]


def test_new_python_property_setter_does_not_hide_getter_delta(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    file = "src/app/work.py"
    base = "class Worker:\n    @property\n    def value(self):\n        return self._value\n"
    head = (
        "class Worker:\n"
        "    @property\n"
        "    def value(self):\n"
        "        if self._value < 0:\n"
        "            return 0\n"
        "        return self._value\n"
        "\n"
        "    @value.setter\n"
        "    def value(self, n):\n"
        "        self._value = n\n"
    )
    commit_on_main(repo, file, base, "base getter")
    commit_on_branch(repo, "feat", file, head, "edit getter and add setter")

    assert [(item.start_line, item.delta) for item in _measure_deltas(repo, file)] == [
        (3, 4.0),
        (9, None),
    ]
