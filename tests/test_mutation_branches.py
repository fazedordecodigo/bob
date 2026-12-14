from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from bob_quality.adapters.lizard import LizardParseError
from bob_quality.churn import ChurnUnavailable
from bob_quality.adapters.stryker import StrykerParseError
from bob_quality.check import DEFAULT_GATES, _Measured, _assemble, run_check
from bob_quality.config import Config
from bob_quality.coverage_gate import CoverageOutcome
from bob_quality.exit_codes import PASSED, UNWAIVED_SURVIVOR
from bob_quality.messages import msg
from bob_quality.models import (
    Clone,
    CyclomaticFunction,
    DepViolation,
    DiffCoverage,
    DiffLine,
    FunctionMetric,
    GateResult,
    LanguageDiff,
    Report,
    TestSmell as SmellRow,
)
from bob_quality.mutate import STRYKER_MUTANTS_NAME, MutationOutcome
from bob_quality.mutate_gate import _coverage_exit, _has_unwaived
from bob_quality.stryker_gate import _from_report
from bob_quality.tools import ToolError
from bob_quality.waivers import Waiver, WaiverError
from helpers import commit_on_branch, in_both, init_ts_repo, run_bob

_WAIVER = {
    "id": "src/safe.ts:9",
    "reason": "kept so the waiver list is observable",
    "author": "test",
    "date": "2026-10-12",
}
_VERSIONS = {"stryker": "10.0.0", "stryker-vitest-runner": "10.0.0"}


def _write_waiver(repo: Path) -> None:
    bob = repo / ".bob"
    bob.mkdir(parents=True)
    (bob / "waivers.yaml").write_text(
        "waivers:\n"
        "- id: src/safe.ts:9\n"
        "  reason: kept so the waiver list is observable\n"
        "  author: test\n"
        "  date: '2026-10-12'\n"
    )


def _outcome(
    code: int,
    *,
    status: str,
    reason: object = None,
    versions: dict[str, str] | None = None,
    waivers: list[dict[str, object]] | None = None,
    survivors: list[dict[str, object]] | None = None,
    summary: dict[str, object] | None = None,
) -> MutationOutcome:
    return MutationOutcome(
        result=GateResult("mutate", status, reason),
        exit_code=code,
        versions={"mutmut": "3.8.0"} if versions is None else versions,
        waivers=[] if waivers is None else waivers,
        survivors=[] if survivors is None else survivors,
        summary={
            "remutated": [],
            "reused": [],
            "no_coverage": {"total": 0, "functions": []},
        }
        if summary is None
        else summary,
    )


def test_python_only_forwards_workers_and_does_not_invent_a_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import mutate_gate

    seen: dict[str, object] = {}
    outcome = _outcome(0, status="passed")

    def fake(*_args: object, **kwargs: object) -> MutationOutcome:
        seen.update(kwargs)
        return outcome

    original_merge = mutate_gate._merge

    def spy(python: MutationOutcome | None, typescript: MutationOutcome | None, skip: object):
        seen["typescript"] = typescript
        seen["skip"] = skip
        return original_merge(python, typescript, skip)

    monkeypatch.setattr(mutate_gate, "run_mutation_gate", fake)
    monkeypatch.setattr(mutate_gate, "_merge", spy)

    got = mutate_gate.run_mutate_gate(
        tmp_path,
        Config(),
        {},
        tmp_path,
        max_workers=3,
        baseline=2,
    )

    assert got is outcome
    assert seen["max_workers"] == 3
    assert seen["baseline"] == 2
    assert seen["typescript"] is None
    assert seen["skip"] is None


@pytest.mark.parametrize("workers", [None, "3"])
def test_mutate_cli_sets_stryker_concurrency_only_when_requested(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, workers: str | None
) -> None:
    from bob_quality import stryker_gate

    repo = init_ts_repo(tmp_path / "repo")
    commit_on_branch(
        repo,
        "change",
        "src/safe.ts",
        "export function add(a: number, b: number): number {\n  return a + b + 1;\n}\n",
        "change add",
    )
    commands: list[list[str]] = []
    waiver = Waiver("src/safe.ts::add", "known equivalent mutant", "test", "2026-10-12")
    mutant = {
        "id": "0",
        "mutatorName": "ArithmeticOperator",
        "status": "Survived",
        "location": {
            "start": {"line": 2, "column": 10},
            "end": {"line": 2, "column": 11},
        },
    }

    def invoke(cwd: Path, report: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(argv)
        report.write_text(json.dumps({"files": {"src/safe.ts": {"mutants": [mutant]}}}))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(stryker_gate, "_missing_tool", lambda: None)
    monkeypatch.setattr(stryker_gate, "_versions", lambda: _VERSIONS)
    monkeypatch.setattr(stryker_gate, "load_waivers", lambda _cwd: [waiver])
    monkeypatch.setattr(stryker_gate, "npm_prefix", lambda: tmp_path)
    monkeypatch.setattr(stryker_gate, "_invoke", invoke)

    args = () if workers is None else ("--max-workers", workers)
    result = run_bob(repo, "mutate", "--base", "main", *args)

    assert result.returncode == 0, result.stderr
    report = json.loads((repo / ".bob" / "report.json").read_text())
    (survivor,) = report["survivors"]
    assert survivor["waiver"] == waiver.reason
    (argv,) = commands
    concurrency = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--concurrency"]
    assert concurrency == ([] if workers is None else [workers])


def test_merge_keeps_the_worse_exit_and_both_sides() -> None:
    from bob_quality.mutate_gate import _merge

    python = _outcome(
        0,
        status="passed",
        versions={"mutmut": "3.8.0"},
        waivers=[{"id": "py"}],
        survivors=[
            {"function": "alpha", "file": "a.py", "line": 1, "waiver": "because"},
            {"function": "beta", "file": "b.py", "line": 2, "waiver": None, "blocking": True},
        ],
        summary={
            "remutated": ["a.py::alpha"],
            "reused": ["a.py::old"],
            "no_coverage": {
                "total": 1,
                "functions": [{"file": "a.py", "function": "alpha", "count": 1}],
            },
        },
    )
    typescript = _outcome(
        3,
        status="failed",
        versions={"stryker": "10.0.0"},
        survivors=[
            {"function": "gamma", "file": "c.ts", "line": 3, "waiver": None, "blocking": True},
        ],
        summary={
            "remutated": ["c.ts::gamma"],
            "reused": ["c.ts::old"],
            "no_coverage": {
                "total": 3,
                "functions": [
                    {"file": "a.py", "function": "alpha", "count": 2},
                    {"file": "c.ts", "function": "gamma", "count": 1},
                ],
            },
        },
    )
    skip = msg("npm.deps_missing", hint="npm ci")

    merged = _merge(python, typescript, skip)
    bare = _merge(python, typescript, None)

    assert merged.exit_code == 3
    assert merged.result.name == "mutate"
    assert merged.result.status == "failed"
    assert bare.result.name == "mutate"
    assert bare.result.status == "failed"
    assert in_both(bare.result.reason) == (
        "survivor without waiver: beta@b.py:2, gamma@c.ts:3",
        "sobrevivente sem waiver: beta@b.py:2, gamma@c.ts:3",
    )
    assert merged.versions == {"mutmut": "3.8.0", "stryker": "10.0.0"}
    assert merged.waivers == [{"id": "py"}]
    assert merged.survivors == [*python.survivors, *typescript.survivors]
    assert merged.summary == {
        "remutated": ["a.py::alpha", "c.ts::gamma"],
        "reused": ["a.py::old", "c.ts::old"],
        "no_coverage": {
            "total": 4,
            "functions": [
                {"file": "a.py", "function": "alpha", "count": 3},
                {"file": "c.ts", "function": "gamma", "count": 1},
            ],
        },
    }
    assert in_both(merged.result.reason) == (
        "survivor without waiver: beta@b.py:2, gamma@c.ts:3; "
        "TypeScript skipped: plugin npm dependencies missing: npm ci",
        "sobrevivente sem waiver: beta@b.py:2, gamma@c.ts:3; "
        "TypeScript pulado: dependências npm do plugin ausentes: npm ci",
    )


def test_merge_reports_the_side_that_hit_the_worse_hard_exit() -> None:
    from bob_quality.mutate_gate import _merge

    python = _outcome(4, status="not_run", reason=msg("stryker.no_report"))
    typescript = _outcome(2, status="not_run", reason=msg("probe.baseline_failed"))

    merged = _merge(python, typescript, None)

    assert merged is not python
    assert merged.exit_code == 4
    assert merged.result.name == "mutate"
    assert merged.result.status == "not_run"
    assert in_both(merged.result.reason) == (
        "Stryker did not write the report",
        "o Stryker não gravou o relatório",
    )


def test_merge_reports_typescript_when_only_that_side_hit_the_hard_exit() -> None:
    from bob_quality.mutate_gate import _merge

    python = _outcome(2, status="failed", reason=msg("probe.baseline_failed"))
    typescript = _outcome(4, status="not_run", reason=msg("stryker.no_report"))

    merged = _merge(python, typescript, None)

    assert merged.exit_code == 4
    assert merged.result.name == "mutate"
    assert merged.result.status == "not_run"
    assert in_both(merged.result.reason) == (
        "Stryker did not write the report",
        "o Stryker não gravou o relatório",
    )


def test_a_missing_language_is_returned_unchanged_until_a_skip_is_noted() -> None:
    from bob_quality.mutate_gate import _merge

    python = _outcome(0, status="passed", waivers=[{"id": "py"}])
    typescript = _outcome(3, status="failed", versions={"stryker": "10.0.0"})

    assert _merge(python, None, None) is python
    assert _merge(None, typescript, None) is typescript

    noted = _merge(python, None, msg("npm.deps_missing", hint="npm ci"))
    assert noted.exit_code == 0
    assert noted.waivers == [{"id": "py"}]
    assert noted.result.name == "mutate"
    assert noted.result.status == "warn"
    assert in_both(noted.result.reason) == (
        "TypeScript skipped: plugin npm dependencies missing: npm ci",
        "TypeScript pulado: dependências npm do plugin ausentes: npm ci",
    )


def test_merge_joins_both_hard_failures_and_warns_for_uncovered_mutants() -> None:
    from bob_quality.mutate_gate import _merge, _merge_no_coverage

    python = _outcome(2, status="not_run", reason=msg("probe.baseline_failed"))
    typescript = _outcome(2, status="failed", reason=msg("stryker.no_report"))
    joined = _merge(python, typescript, None)

    assert joined.exit_code == 2
    assert joined.result.name == "mutate"
    assert joined.result.status == "not_run"
    assert in_both(joined.result.reason) == (
        "baseline tests failed before measuring; Stryker did not write the report",
        "testes da baseline falharam antes de medir; o Stryker não gravou o relatório",
    )

    quiet = {
        "remutated": [],
        "reused": [],
        "no_coverage": {
            "total": 1,
            "functions": [{"file": "a.py", "function": "add", "count": 1}],
        },
    }
    blocked = _merge(
        _outcome(0, status="passed", summary=quiet),
        _outcome(
            0,
            status="passed",
            summary={
                "remutated": [],
                "reused": [],
                "no_coverage": {
                    "total": 1,
                    "functions": [{"file": "a.py", "function": "add", "count": 2}],
                },
            },
        ),
        None,
    )

    assert blocked.exit_code == 3
    assert blocked.result.name == "mutate"
    assert blocked.result.status == "failed"
    assert in_both(blocked.result.reason) == (
        "3 mutants without a test",
        "3 mutantes sem teste",
    )
    assert blocked.summary["no_coverage"] == {
        "total": 3,
        "functions": [{"file": "a.py", "function": "add", "count": 3}],
    }
    assert _merge_no_coverage(
        [
            "nope",
            {"functions": None},
            {
                "functions": [
                    None,
                    {"count": None},
                    {"file": "a.py", "function": "zeta", "count": 1},
                    {"file": "b.py", "function": "scale", "count": 1},
                    {"file": "a.py", "function": "add", "count": 4},
                ]
            },
        ]
    ) == {
        "total": 6,
        "functions": [
            {"file": "a.py", "function": "add", "count": 4},
            {"file": "a.py", "function": "zeta", "count": 1},
            {"file": "b.py", "function": "scale", "count": 1},
            {"file": "", "function": "", "count": 0},
        ],
    }


def test_equal_exit_codes_keep_the_first_value() -> None:
    from bob_quality.mutate_gate import _worse

    class _Code(int):
        pass

    python = _Code(2)
    typescript = _Code(2)

    assert _worse(python, typescript) is python
    assert _worse(python, _Code(4)) == 4
    assert _worse(_Code(4), typescript) == 4


def test_a_label_that_is_not_a_list_counts_as_empty() -> None:
    from bob_quality.mutate_gate import _merge

    summary = {
        "remutated": "nope",
        "reused": [],
        "no_coverage": {"total": 0, "functions": []},
    }

    merged = _merge(_outcome(0, status="passed", summary=summary), _outcome(0, status="passed"), None)

    assert merged.summary["remutated"] == []
    assert merged.summary["reused"] == []


def test_typescript_mutation_ignores_a_repo_without_that_language(tmp_path: Path) -> None:
    from bob_quality.stryker_gate import run_typescript_mutation

    assert run_typescript_mutation(
        tmp_path, Config(), {}, tmp_path, python_measured=False
    ) == (None, None)


def test_a_summary_without_its_label_list_is_a_bug() -> None:
    from bob_quality.mutate_gate import _merge

    broken = _outcome(0, status="passed", summary={"reused": [], "no_coverage": {"total": 0, "functions": []}})

    with pytest.raises(KeyError, match="remutated"):
        _merge(broken, _outcome(0, status="passed"), None)


def test_merge_without_either_language_names_the_bug() -> None:
    from bob_quality.mutate_gate import _merge

    with pytest.raises(RuntimeError, match="^mutate gate had neither language$"):
        _merge(None, None, None)


def test_absorb_records_every_gate_argument_and_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import check as check_mod

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("X = 1\n")
    config = Config(languages=("python", "typescript"))
    diff = {"src/safe.ts": {2}, "src/app.py": {4}}
    coverage = tmp_path / "coverage.json"
    out = tmp_path / "out"
    metric = FunctionMetric(
        lang="python",
        module="app",
        name="add",
        file="src/app.py",
        start_line=1,
        end_line=4,
        cc=1,
        coverage=1.0,
        crap=1.0,
        changed=True,
    )
    clone = Clone("src/a.ts", 1, 4, "src/b.ts", 1, 4, 4, 20)
    violation = DepViolation("app", "legacy", "cycle", True)
    mutation = _outcome(0, status="passed", versions={"mutmut": "3.8.0", "stryker": "10.0.0"})
    seen: dict[str, object] = {}

    def crap(**kwargs: object):
        seen["crap"] = kwargs
        return GateResult("crap", "passed"), [metric], 0, {"lizard": "1.24.1"}, 2

    def dry(**kwargs: object):
        seen["dry"] = kwargs
        return GateResult("dry", "warn", "clone"), [clone], 0, {"jscpd": "5.4.1"}

    def deps(cwd: Path, got_config: Config, files: set[str]):
        seen["deps"] = (cwd, got_config, files)
        return GateResult("deps", "passed"), 1, {"import-linter": "2.15"}, [violation]

    def mutate(**kwargs: object) -> MutationOutcome:
        seen["mutate"] = kwargs
        return mutation

    closed: list[object] = []
    real_close = check_mod.SuiteMemo.close

    def spy_close(self: object) -> None:
        closed.append(self)
        real_close(self)

    smell = SmellRow("tests/test_gap.py", 1, "missing-assert")

    def test_smells_gate(cwd: Path, got_config: Config, diff_lines: dict[str, set[int]]):
        seen["test_smells"] = (cwd, got_config, diff_lines)
        return GateResult("test_smells", "warn", "1 test smell in the diff"), (smell,), 0, {}

    monkeypatch.setattr(check_mod, "run_crap_gate", crap)
    monkeypatch.setattr(check_mod, "run_dry_gate", dry)
    monkeypatch.setattr(check_mod, "run_deps_gate", deps)
    monkeypatch.setattr(check_mod, "run_mutate_gate", mutate)
    monkeypatch.setattr(check_mod.SuiteMemo, "close", spy_close)
    monkeypatch.setattr(check_mod, "run_test_smells_gate", test_smells_gate)

    state = check_mod._measure(
        tmp_path,
        config,
        "main",
        diff,
        10.0,
        coverage,
        ["crap", "dry", "deps", "mutate", "test_smells", "nope"],
        out,
        4,
        True,
        0,
    )

    memo = seen["crap"].pop("memo")
    assert memo.want_json is True
    assert memo.want_lcov is False
    assert seen["crap"] == {
        "cwd": tmp_path,
        "config": config,
        "diff_lines": diff,
        "max_crap": 10.0,
        "coverage_file": coverage,
    }
    assert seen["dry"] == {
        "cwd": tmp_path,
        "config": config,
        "diff_lines": diff,
        "dry_fail": True,
        "max_new_clones": 0,
    }
    assert seen["deps"] == (tmp_path, config, set(diff))
    assert seen["mutate"] == {
        "cwd": tmp_path,
        "config": config,
        "diff_lines": diff,
        "out_dir": out,
        "max_workers": 4,
        "baseline": 2,
    }
    assert state.metrics == [metric]
    assert state.baseline == 2
    assert state.clones == [clone]
    assert state.violations == [violation]
    assert state.mutation is mutation
    assert state.test_smells == (smell,)
    assert seen["test_smells"] == (tmp_path, config, diff)
    assert state.exit_code == 1
    assert state.versions == {
        "lizard": "1.24.1",
        "jscpd": "5.4.1",
        "import-linter": "2.15",
        "mutmut": "3.8.0",
        "stryker": "10.0.0",
    }
    assert [(gate.name, gate.status) for gate in state.gates] == [
        ("crap", "passed"),
        ("dry", "warn"),
        ("deps", "passed"),
        ("mutate", "passed"),
        ("test_smells", "warn"),
        ("nope", "not_run"),
    ]
    assert in_both(state.gates[-1].reason) == (
        "gate not implemented in this slice",
        "gate não implementado nesta fatia",
    )
    assert closed == [memo]
    assert memo._closed is True

    diff_coverage = DiffCoverage((LanguageDiff("python", 90.0, (DiffLine("src/app.py", 4),)),))
    outcome = CoverageOutcome(
        GateResult("coverage", "failed"),
        1,
        {"diff-cover": "10.6.0"},
        diff_coverage,
    )

    def coverage_gate(
        cwd: Path,
        got_config: Config,
        base: str,
        coverage_file: Path | None,
        gate_memo: object,
    ) -> CoverageOutcome:
        seen["coverage"] = {
            "cwd": cwd,
            "config": got_config,
            "base": base,
            "coverage_file": coverage_file,
            "memo": gate_memo,
        }
        return outcome

    monkeypatch.setattr(check_mod, "run_coverage_gate", coverage_gate)
    covered = check_mod._measure(
        tmp_path,
        config,
        "origin/main",
        diff,
        10.0,
        coverage,
        ["coverage"],
        out,
        4,
        False,
        None,
    )
    coverage_memo = seen["coverage"].pop("memo")

    assert coverage_memo.want_lcov is True
    assert coverage_memo.want_json is False
    assert seen["coverage"] == {
        "cwd": tmp_path,
        "config": config,
        "base": "origin/main",
        "coverage_file": coverage,
    }
    assert covered.diff_coverage is diff_coverage
    assert covered.exit_code == 1
    assert covered.versions == {"diff-cover": "10.6.0"}
    assert covered.gates == [outcome.result]
    assert closed[-1] is coverage_memo
    assert coverage_memo._closed is True


def test_run_check_forwards_defaults_and_measured_arguments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import check as check_mod

    config = Config()
    diff = {"src/a.py": {1}}
    measured = _Measured()
    waivers = [{"id": "idle", "reason": "kept", "author": "ada", "date": "2026-10-12"}]
    report = Report(
        schema_version=1,
        commit="abc123",
        base="origin/feature",
        generated_at="2026-10-13T00:00:00+00:00",
        tool_versions={},
        gates=[],
        focus=[],
        top_crap=[],
        reproduce="bob check",
        exit_code=7,
    )
    opened = (config, "origin/feature", 9.5, "abc123", diff)
    seen: dict[str, object] = {}
    loads: list[tuple[object, ...]] = []

    def fake_open(
        cwd: Path,
        base: str | None,
        config_path: Path | None,
        threshold: float | None,
        command: str,
        gates: list[str],
    ) -> object:
        seen["open"] = (cwd, base, config_path, threshold, command, gates)
        return opened

    def fake_measure(
        cwd: Path,
        got_config: Config,
        base: str,
        diff_lines: dict[str, set[int]],
        max_crap: float,
        coverage_file: Path | None,
        gates: list[str],
        out_dir: Path,
        max_workers: int | None,
        dry_fail: bool,
        max_new_clones: int | None,
    ) -> _Measured:
        seen["measure"] = (
            cwd,
            got_config,
            base,
            diff_lines,
            max_crap,
            coverage_file,
            gates,
            out_dir,
            max_workers,
            dry_fail,
            max_new_clones,
        )
        return measured

    def fake_load(cwd: Path, base: str, command: str, gates: list[str]) -> list[dict[str, object]]:
        loads.append((cwd, base, command, gates))
        return waivers

    def fake_assemble(
        state: _Measured,
        commit: str,
        base: str,
        diff_lines: dict[str, set[int]],
        max_crap: float,
        command: str,
        churn: object,
    ) -> Report:
        seen["assemble"] = (state, commit, base, diff_lines, max_crap, command, churn)
        return report

    def fake_written(got_report: Report, out_dir: Path, fmt: str, lang: str) -> int:
        seen["written"] = (got_report, out_dir, fmt, lang)
        return got_report.exit_code

    monkeypatch.setattr(check_mod, "_open", fake_open)
    monkeypatch.setattr(check_mod, "_measure", fake_measure)
    monkeypatch.setattr(check_mod, "_load_idle_waivers", fake_load)
    monkeypatch.setattr(check_mod, "_assemble", fake_assemble)
    monkeypatch.setattr(check_mod, "_written", fake_written)

    coverage = tmp_path / "coverage.json"
    out = tmp_path / "out"
    config_path = tmp_path / "bob.yaml"
    code = run_check(
        tmp_path,
        base="origin/main",
        config_path=config_path,
        out_dir=out,
        fmt="json",
        threshold=4.0,
        coverage_file=coverage,
        max_workers=3,
        lang="pt-BR",
    )

    assert list(DEFAULT_GATES) == ["crap", "dry", "deps"]
    assert code == 7
    assert seen["open"] == (tmp_path, "origin/main", config_path, 4.0, "bob check", ["crap", "dry", "deps"])
    assert seen["measure"] == (
        tmp_path,
        config,
        "origin/feature",
        diff,
        9.5,
        coverage,
        ["crap", "dry", "deps"],
        out,
        3,
        False,
        None,
    )
    assert loads == [(tmp_path, "origin/feature", "bob check", ["crap", "dry", "deps"])]
    assert measured.loaded_waivers is waivers
    assert seen["assemble"] == (
        measured,
        "abc123",
        "origin/feature",
        diff,
        9.5,
        "bob check",
        ChurnUnavailable(),
    )
    assert seen["written"] == (report, out, "json", "pt-BR")

    measured.mutation = _outcome(0, status="passed")
    custom = run_check(
        tmp_path,
        base="origin/main",
        reproduce="bob mutate --since-last-run",
        gates=["mutate"],
    )

    assert custom == 7
    assert len(loads) == 1
    assert seen["open"] == (
        tmp_path,
        "origin/main",
        None,
        None,
        "bob mutate --since-last-run",
        ["mutate"],
    )
    assert seen["assemble"] == (
        measured,
        "abc123",
        "origin/feature",
        diff,
        9.5,
        "bob mutate --since-last-run",
        ChurnUnavailable(),
    )

    failed = Report(
        schema_version=1,
        commit="",
        base="origin/feature",
        generated_at="2026-10-13T00:00:00+00:00",
        tool_versions={},
        gates=[],
        focus=[],
        top_crap=[],
        reproduce="bob check",
        exit_code=4,
    )

    def fake_load_report(cwd: Path, base: str, command: str, gates: list[str]) -> Report:
        return failed

    measured.mutation = None
    monkeypatch.setattr(check_mod, "_load_idle_waivers", fake_load_report)
    broken = run_check(tmp_path, base="origin/main", out_dir=out, fmt="md", lang="en")

    assert broken == 4
    assert seen["written"] == (failed, out, "md", "en")


def test_assemble_copies_every_measured_field() -> None:
    clone = Clone("src/a.py", 1, 4, "src/b.py", 1, 4, 4, 20)
    metric = FunctionMetric(
        lang="python",
        module="app",
        name="add",
        file="src/app/safe.py",
        start_line=1,
        end_line=2,
        cc=1,
        coverage=1.0,
        crap=1.0,
        changed=True,
    )
    coverage = DiffCoverage((LanguageDiff("python", 80.0, (DiffLine("src/app/safe.py", 2),)),))
    debt = FunctionMetric(
        lang="python",
        module="app",
        name="old",
        file="src/app/old.py",
        start_line=4,
        end_line=8,
        cc=6,
        coverage=0.0,
        crap=36.0,
        changed=False,
    )
    state = _Measured()
    state.metrics = [metric, debt]
    state.clones = [clone]
    state.violations = [
        DepViolation("src/app/safe.py", "src/app/other.py", "keep apart", True),
        DepViolation("src/legacy.py", "src/app/safe.py", "old cycle", False),
    ]
    state.versions = {"lizard": "1.24.1"}
    state.exit_code = 0
    state.loaded_waivers = [{"id": "idle", "reason": "kept", "author": "ada", "date": "2026-10-12"}]
    state.diff_coverage = coverage

    idle = _assemble(
        state, "abc123", "origin/main", {"src/a.py": {1}}, 10.0, "bob check", ChurnUnavailable()
    )

    assert idle.schema_version == 1
    assert idle.commit == "abc123"
    assert idle.base == "origin/main"
    assert idle.generated_at.startswith("20") and idle.generated_at.endswith("+00:00")
    assert idle.tool_versions == {"lizard": "1.24.1"}
    assert idle.exit_code == 0
    assert idle.reproduce == "bob check"
    assert idle.waivers == state.loaded_waivers
    assert idle.survivors == []
    assert idle.mutation is None
    assert idle.diff_coverage is coverage
    assert idle.gates == []
    assert idle.clones == [clone]
    assert idle.focus == [
        {"file": "src/app/safe.py", "risk": 1.0},
        {"file": "src/a.py", "risk": 0.0, "clone": True},
    ]
    assert idle.top_crap[0]["name"] == "add"
    assert idle.old_debt == [
        {
            "lang": "python",
            "module": "app",
            "name": "old",
            "file": "src/app/old.py",
            "start_line": 4,
            "end_line": 8,
            "cc": 6,
            "coverage": 0.0,
            "crap": 36.0,
            "changed": False,
            "delta": None,
        }
    ]
    assert idle.dependencies == [
        {"origin": "src/app/safe.py", "destination": "src/app/other.py", "rule": "keep apart"}
    ]
    assert idle.old_dependencies == [
        {"origin": "src/legacy.py", "destination": "src/app/safe.py", "rule": "old cycle"}
    ]

    mutation = _outcome(
        0,
        status="passed",
        versions={"mutmut": "3.8.0"},
        waivers=[{"id": "live", "reason": "kept", "author": "ada", "date": "2026-10-12"}],
        survivors=[
            {
                "id": "src/a.py:add",
                "function": "add",
                "file": "src/a.py",
                "line": 1,
                "status": "survived",
                "blocking": True,
            }
        ],
        summary={"remutated": ["src/a.py::add"], "reused": [], "no_coverage": {"total": 1}},
    )
    state.mutation = mutation
    reported = _assemble(
        state, "abc123", "origin/main", {"src/a.py": {1}}, 10.0, "bob check", ChurnUnavailable()
    )

    assert reported.survivors == mutation.survivors
    assert reported.waivers == mutation.waivers
    assert reported.mutation == mutation.summary
    assert reported.diff_coverage is coverage
    assert reported.focus[0] == {"file": "src/a.py", "risk": 100.0, "clone": True}


def _lizard(file: str, name: str, start: int, end: int, cc: int) -> str:
    return f"1,{cc},1,0,1,0,{file},{name},{name},{start},{end}"


def test_changed_spans_keep_both_languages_and_the_include_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    calls: list[tuple[object, object, object]] = []

    def fake_csv(cwd: Path, include: object, exclude: object, language: str = "") -> str:
        calls.append((include, exclude, language))
        assert cwd == tmp_path
        if language == "typescript":
            return "\n".join(
                [
                    _lizard("src/types.d.ts", "ghost", 1, 1, 1),
                    _lizard("src/safe.ts", "add", 1, 4, 2),
                    _lizard("src/safe.ts", "add", 1, 4, 2),
                    _lizard("src/safe.ts", "scale", 6, 9, 3),
                ]
            )
        if language == "javascript":
            return _lizard("src/extra.js", "extra", 1, 3, 4)
        return ""

    monkeypatch.setattr(stryker_gate, "run_lizard_csv", fake_csv)
    config = Config(languages=("typescript",), include=("src", "lib"), exclude=("dist",))

    spans = stryker_gate._changed_spans(
        tmp_path,
        config,
        {"src/safe.ts": {2}, "src/extra.js": {1}},
    )

    assert calls == [
        (["src", "lib"], ["dist"], "typescript"),
        (["src", "lib"], ["dist"], "javascript"),
    ]
    assert [(item.file, item.name, item.cc) for item in spans] == [
        ("src/safe.ts", "add", 2),
        ("src/extra.js", "extra", 4),
    ]


def test_invoke_drops_pytest_variables_and_captures_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    report = tmp_path / "stryker-report.json"
    report.write_text("stale")
    seen: dict[str, object] = {}

    def fake(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen["args"] = args
        seen.update(kwargs)
        assert not report.exists()
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    monkeypatch.setattr(stryker_gate.subprocess, "run", fake)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_mutation_branches.py")
    monkeypatch.setenv("BOB_KEEP", "yes")

    completed = stryker_gate._invoke(tmp_path, report, ["npx", "stryker"])

    assert completed.stdout == "ok"
    assert seen["cwd"] == tmp_path
    assert seen["capture_output"] is True
    assert seen["text"] is True
    assert seen["stdin"] is subprocess.DEVNULL
    env = seen["env"]
    assert isinstance(env, dict)
    assert "PYTEST_CURRENT_TEST" not in env
    assert env["BOB_KEEP"] == "yes"


def test_relative_outside_the_repo_is_absolute(tmp_path: Path) -> None:
    from bob_quality.stryker_gate import _relative

    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside" / "report.json"
    outside.parent.mkdir()
    outside.write_text("{}\n")

    assert _relative(repo, outside) == str(outside.resolve())


def test_run_creates_a_missing_parent_and_carries_versions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    out = tmp_path / "missing" / "bob"
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)

    def invoke(cwd: Path, report: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
        assert cwd == tmp_path
        report.write_text(
            json.dumps(
                {
                    "files": {
                        "src/safe.ts": {
                            "mutants": [
                                {
                                    "id": "0",
                                    "mutatorName": "ArithmeticOperator",
                                    "status": "Killed",
                                    "location": {
                                        "start": {"line": 2, "column": 1},
                                        "end": {"line": 2, "column": 2},
                                    },
                                }
                            ]
                        }
                    }
                }
            )
        )
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

    monkeypatch.setattr(stryker_gate, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(stryker_gate, "_argv", lambda *_args, **_kwargs: ["npx"])
    monkeypatch.setattr(stryker_gate, "_invoke", invoke)

    outcome = stryker_gate._run(tmp_path, out, [span], {}, _VERSIONS, [_WAIVER], [])

    assert out.is_dir()
    assert outcome.exit_code == 0
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert outcome.summary["remutated"] == ["src/safe.ts::add"]


def test_a_dry_run_after_the_retry_is_still_baseline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    out = tmp_path / "bob"
    out.mkdir()
    incremental = out / "stryker-incremental.json"
    incremental.write_text("{}\n")
    seen: list[Path] = []

    def invoke(cwd: Path, _report: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
        seen.append(cwd)
        if len(seen) == 1:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no report")
        return subprocess.CompletedProcess(
            argv,
            1,
            stdout="",
            stderr="There were failed tests in the initial test run.",
        )

    monkeypatch.setattr(stryker_gate, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(stryker_gate, "_argv", lambda *_args, **_kwargs: ["npx"])
    monkeypatch.setattr(stryker_gate, "_invoke", invoke)

    outcome = stryker_gate._run(
        tmp_path,
        out,
        [CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)],
        {},
        _VERSIONS,
        [_WAIVER],
        [],
    )

    assert seen == [tmp_path, tmp_path]
    assert not incremental.exists()
    assert outcome.exit_code == 2
    assert outcome.result.name == "mutate"
    assert outcome.result.status == "not_run"
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert in_both(outcome.result.reason) == (
        "baseline tests failed before measuring",
        "testes da baseline falharam antes de medir",
    )


def test_a_json_list_is_not_a_stryker_report(tmp_path: Path) -> None:
    from bob_quality.stryker_gate import _from_report

    report = tmp_path / "stryker-report.json"
    report.write_text("[]\n")

    with pytest.raises(StrykerParseError) as caught:
        _from_report(report, [], {}, _VERSIONS, [_WAIVER], [])

    assert in_both(caught.value) == (
        "invalid Stryker report: stryker-report.json",
        "relatório do Stryker inválido: stryker-report.json",
    )


def test_a_non_utf8_stryker_report_exits_4_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    def invoke(_cwd: Path, report: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
        report.write_bytes(b"\xff")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

    monkeypatch.setattr(stryker_gate, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(stryker_gate, "_argv", lambda *_args, **_kwargs: ["npx"])
    monkeypatch.setattr(stryker_gate, "_invoke", invoke)

    outcome, skip = stryker_gate._with_stryker(
        tmp_path,
        tmp_path / "out",
        [CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)],
        {},
        _VERSIONS,
        [],
        [_WAIVER],
    )

    detail = "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"
    assert skip is None
    assert outcome is not None
    assert outcome.exit_code == 4
    assert outcome.result.name == "mutate"
    assert outcome.result.status == "not_run"
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert in_both(outcome.result.reason) == (detail, detail)


def test_from_report_keeps_versions_and_waiver_rows(tmp_path: Path) -> None:
    from bob_quality.stryker_gate import _from_report

    report = tmp_path / "stryker-report.json"
    report.write_text(json.dumps({"files": {}}))
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)

    outcome = _from_report(report, [span], {}, _VERSIONS, [_WAIVER], [])

    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert outcome.summary["remutated"] == ["src/safe.ts::add"]
    assert outcome.exit_code == 0


def test_from_report_records_the_mutants_for_bob_waive_and_shows_each_target(
    tmp_path: Path,
) -> None:
    def row(mutant_id: str, status: str, column: int) -> dict[str, object]:
        return {
            "id": mutant_id,
            "mutatorName": "ArithmeticOperator",
            "status": status,
            "location": {
                "start": {"line": 2, "column": column},
                "end": {"line": 2, "column": column + 1},
            },
        }

    report = tmp_path / "stryker-report.json"
    report.write_text(
        json.dumps(
            {"files": {"src/safe.ts": {"mutants": [row("0", "Survived", 3), row("1", "Killed", 7)]}}}
        )
    )
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    waived = Waiver("src/safe.ts::add::ArithmeticOperator@2:3-2:4", "porque", "ada", "2026-10-12")

    outcome = _from_report(report, [span], {}, _VERSIONS, [_WAIVER], [waived])
    recorded = json.loads((tmp_path / STRYKER_MUTANTS_NAME).read_text())

    assert recorded == {
        "mutants": [
            {
                "id": "src/safe.ts:0",
                "function": "add",
                "file": "src/safe.ts",
                "line": 2,
                "operator": "ArithmeticOperator@2:3-2:4",
                "status": "survived",
                "waiver": "porque",
            },
            {
                "id": "src/safe.ts:1",
                "function": "add",
                "file": "src/safe.ts",
                "line": 2,
                "operator": "ArithmeticOperator@2:7-2:8",
                "status": "killed",
                "waiver": None,
            },
        ]
    }
    assert outcome.exit_code == 0
    assert outcome.survivors == [
        {
            **recorded["mutants"][0],
            "blocking": False,
            "target": "src/safe.ts::add::ArithmeticOperator@2:3-2:4",
        }
    ]


def test_tool_and_waiver_errors_exit_4_without_versions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    monkeypatch.setattr(stryker_gate, "_missing_tool", lambda: None)
    config = Config(languages=("typescript",))

    def broken_versions() -> dict[str, str]:
        raise ToolError(msg("npm.deps_missing", hint="npm ci"))

    monkeypatch.setattr(stryker_gate, "_versions", broken_versions)
    outcome, skip = stryker_gate.run_typescript_mutation(tmp_path, config, {}, tmp_path, python_measured=False)
    assert skip is None
    assert outcome is not None
    assert outcome.exit_code == 4
    assert outcome.versions == {}
    assert outcome.waivers == []
    assert in_both(outcome.result.reason) == (
        "plugin npm dependencies missing: npm ci",
        "dependências npm do plugin ausentes: npm ci",
    )

    monkeypatch.setattr(stryker_gate, "_versions", lambda: dict(_VERSIONS))

    def broken_waivers(_cwd: Path) -> list[object]:
        raise WaiverError(msg("waiver.list_required", path=".bob/waivers.yaml", field="waivers"))

    monkeypatch.setattr(stryker_gate, "load_waivers", broken_waivers)
    outcome, skip = stryker_gate.run_typescript_mutation(tmp_path, config, {}, tmp_path, python_measured=False)
    assert skip is None
    assert outcome is not None
    assert outcome.versions == {}
    assert in_both(outcome.result.reason) == (
        ".bob/waivers.yaml: waivers must be a list",
        ".bob/waivers.yaml: waivers deve ser uma lista",
    )


def test_later_failures_keep_versions_and_the_loaded_waivers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    _write_waiver(tmp_path)
    monkeypatch.setattr(stryker_gate, "_missing_tool", lambda: None)
    monkeypatch.setattr(stryker_gate, "_versions", lambda: dict(_VERSIONS))
    config = Config(languages=("typescript",))

    def lizard_fails(*_args: object, **_kwargs: object) -> list[CyclomaticFunction]:
        raise LizardParseError(msg("lizard.unexpected_row", row=["short"]))

    monkeypatch.setattr(stryker_gate, "_changed_spans", lizard_fails)
    outcome, skip = stryker_gate.run_typescript_mutation(tmp_path, config, {}, tmp_path, python_measured=False)
    assert skip is None
    assert outcome is not None
    assert outcome.exit_code == 4
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert in_both(outcome.result.reason)[0].startswith("unexpected CSV row:")

    monkeypatch.setattr(stryker_gate, "_changed_spans", lambda *_args, **_kwargs: [])
    outcome, skip = stryker_gate.run_typescript_mutation(tmp_path, config, {}, tmp_path, python_measured=False)
    assert skip is None
    assert outcome is not None
    assert outcome.exit_code == 0
    assert outcome.result == GateResult("mutate", "passed")
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert outcome.summary == {
        "remutated": [],
        "reused": [],
        "no_coverage": {"total": 0, "functions": []},
    }

    def disk(*_args: object, **_kwargs: object) -> MutationOutcome:
        raise OSError("disk")

    monkeypatch.setattr(
        stryker_gate,
        "_changed_spans",
        lambda *_args, **_kwargs: [CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)],
    )
    monkeypatch.setattr(stryker_gate, "_run", disk)
    outcome, skip = stryker_gate.run_typescript_mutation(tmp_path, config, {}, tmp_path, python_measured=False)
    assert skip is None
    assert outcome is not None
    assert outcome.exit_code == 4
    assert outcome.versions == _VERSIONS
    assert outcome.waivers == [_WAIVER]
    assert in_both(outcome.result.reason) == ("disk", "disk")


def test_unchanged_function_does_not_hide_the_next_changed_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    def fake_csv(_cwd: Path, _include: object, _exclude: object, language: str = "") -> str:
        if language != "typescript":
            return ""
        return "\n".join(
            [
                _lizard("src/old.ts", "old", 1, 3, 1),
                _lizard("src/safe.ts", "add", 5, 8, 2),
            ]
        )

    monkeypatch.setattr(stryker_gate, "run_lizard_csv", fake_csv)

    spans = stryker_gate._changed_spans(
        tmp_path,
        Config(languages=("typescript",)),
        {"src/safe.ts": {6}},
    )

    assert [(item.name, item.cc) for item in spans] == [("add", 2)]


def test_coverage_exit_fails_only_when_the_count_is_a_positive_int() -> None:
    summary = {"no_coverage": {"total": 0}}

    assert _coverage_exit(PASSED, summary) == PASSED
    assert _coverage_exit(PASSED, {"no_coverage": {"total": 1}}) == UNWAIVED_SURVIVOR
    assert _coverage_exit(PASSED, {"no_coverage": {"total": "1"}}) == PASSED
    assert _coverage_exit(4, {"no_coverage": {"total": 3}}) == 4


def test_has_unwaived_is_true_only_for_a_blocking_survivor() -> None:
    assert _has_unwaived([{"waiver": "because", "blocking": False}]) is False
    assert _has_unwaived([{"waiver": None, "blocking": False}]) is False
    assert _has_unwaived([{"waiver": "because", "blocking": True}]) is True
    assert _has_unwaived([{"blocking": True}]) is True
    assert _has_unwaived([]) is False


def _passed() -> MutationOutcome:
    return _outcome(0, status="passed", versions=dict(_VERSIONS), waivers=[_WAIVER])


def test_both_mutation_returns_hand_the_diff_to_finish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import mutate
    from bob_quality.models import Mutant

    diff = {"src/app/a.py": {2}}
    versions = {"mutmut": "3.8.0"}
    rows = [{"id": "w"}]
    reused = Mutant("id", "a", "src/app/a.py", 2, "AOR", "survived")
    fresh = Mutant("id2", "a", "src/app/a.py", 3, "AOR", "killed")
    fresh_labels = ["src/app/a.py::a"]
    reused_labels = ["src/app/a.py::old"]
    seen: list[tuple[object, ...]] = []

    def finish(*args: object) -> MutationOutcome:
        seen.append(args)
        return _outcome(0, status="passed", versions=versions, waivers=rows)

    cache = mutate._Cache(tmp_path / "cache.json", {})
    monkeypatch.setattr(mutate, "finish_outcome", finish)
    monkeypatch.setattr(mutate, "_write_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mutate, "_cache_body", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(mutate, "_baseline_outcome", lambda *_args, **_kwargs: None)
    idle = mutate._Plan([], [], [reused], [], reused_labels, {})
    monkeypatch.setattr(
        mutate, "_prepare_mutation", lambda *_args, **_kwargs: (versions, [], rows, cache, idle)
    )

    mutate.run_mutation_gate(tmp_path, Config(), diff, tmp_path)

    assert seen[-1] == ([reused], diff, [], reused_labels, versions, rows)

    busy = mutate._Plan(
        [CyclomaticFunction("src/app/a.py", "a", 1, 3, 1)],
        [],
        [reused],
        fresh_labels,
        reused_labels,
        {},
    )
    monkeypatch.setattr(
        mutate, "_prepare_mutation", lambda *_args, **_kwargs: (versions, [], rows, cache, busy)
    )
    monkeypatch.setattr(mutate, "_collect_fresh", lambda *_args, **_kwargs: ([fresh], ["id9"]))

    mutate.run_mutation_gate(tmp_path, Config(), diff, tmp_path)

    assert seen[-1] == (
        [fresh, reused], diff, fresh_labels, reused_labels, versions, rows, ["id9"]
    )


def test_an_empty_typescript_diff_still_receives_the_line_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    seen: list[tuple[object, ...]] = []

    def finish(*args: object) -> MutationOutcome:
        seen.append(args)
        return _passed()

    monkeypatch.setattr(stryker_gate, "finish_outcome", finish)
    monkeypatch.setattr(stryker_gate, "_changed_spans", lambda *_args, **_kwargs: [])

    stryker_gate._with_spans(
        tmp_path, Config(languages=("typescript",)), diff, tmp_path, _VERSIONS, [], [_WAIVER]
    )

    assert seen[-1][1] is diff
    assert seen[-1][5] is not None and seen[-1][5] == [_WAIVER]


def test_changed_typescript_spans_keep_the_diff(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    seen: list[tuple[object, ...]] = []

    def with_stryker(*args: object) -> tuple[MutationOutcome, None]:
        seen.append(args)
        return _passed(), None

    monkeypatch.setattr(stryker_gate, "_changed_spans", lambda *_args, **_kwargs: [span])
    monkeypatch.setattr(stryker_gate, "_with_stryker", with_stryker)

    stryker_gate._with_spans(
        tmp_path, Config(languages=("typescript",)), diff, tmp_path, _VERSIONS, [], [_WAIVER]
    )

    assert seen[-1][3] is diff


def test_with_stryker_passes_the_diff_into_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    seen: list[tuple[object, ...]] = []

    def run(*args: object) -> MutationOutcome:
        seen.append(args)
        return _passed()

    monkeypatch.setattr(stryker_gate, "_run", run)

    stryker_gate._with_stryker(tmp_path, tmp_path, [span], diff, _VERSIONS, [], [_WAIVER])

    assert seen[-1][3] is diff


def test_run_passes_the_diff_into_the_report_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    seen: list[tuple[object, ...]] = []

    def retry(*args: object) -> MutationOutcome:
        seen.append(args)
        return _passed()

    monkeypatch.setattr(stryker_gate, "npm_prefix", lambda: tmp_path)
    monkeypatch.setattr(stryker_gate, "_write_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(stryker_gate, "_argv", lambda *_args, **_kwargs: ["npx"])
    monkeypatch.setattr(stryker_gate, "_report_or_retry", retry)

    stryker_gate._run(tmp_path, tmp_path, [span], diff, _VERSIONS, [_WAIVER], [])

    assert seen[-1][5] is diff


def test_report_retry_passes_the_diff_on_both_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    report = tmp_path / "stryker-report.json"
    incremental = tmp_path / "stryker-incremental.json"
    incremental.write_text("{}\n")
    seen: list[tuple[object, ...]] = []

    def read(
        *args: object,
    ) -> tuple[MutationOutcome | None, subprocess.CompletedProcess[str]]:
        seen.append(args)
        completed = subprocess.CompletedProcess(["npx"], 1, "", "")
        if len(seen) == 1:
            return None, completed
        return _passed(), completed

    monkeypatch.setattr(stryker_gate, "_read_report", read)

    waivers: list[Waiver] = []

    stryker_gate._report_or_retry(
        tmp_path, report, incremental, ["npx"], [span], diff, _VERSIONS, [_WAIVER], waivers
    )

    assert seen[0][4] is diff
    assert seen[1][4] is diff
    assert seen[0][7] is waivers
    assert seen[1][7] is waivers


def test_read_report_passes_the_diff_into_from_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    report = tmp_path / "stryker-report.json"
    seen: list[tuple[object, ...]] = []

    def invoke(_cwd: Path, report_path: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
        report_path.write_text('{"files": {}}\n')
        return subprocess.CompletedProcess(argv, 0, "", "")

    def from_report(*args: object) -> MutationOutcome:
        seen.append(args)
        return _passed()

    monkeypatch.setattr(stryker_gate, "_invoke", invoke)
    monkeypatch.setattr(stryker_gate, "_from_report", from_report)

    stryker_gate._read_report(tmp_path, report, ["npx"], [span], diff, _VERSIONS, [_WAIVER], [])

    assert seen[-1][2] is diff


def test_from_report_passes_the_diff_into_finish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bob_quality import stryker_gate

    diff = {"src/safe.ts": {2}}
    span = CyclomaticFunction("src/safe.ts", "add", 1, 4, 1)
    report = tmp_path / "stryker-report.json"
    report.write_text('{"files": {}}\n')
    seen: list[tuple[object, ...]] = []

    def finish(*args: object) -> MutationOutcome:
        seen.append(args)
        return _passed()

    monkeypatch.setattr(stryker_gate, "finish_outcome", finish)

    stryker_gate._from_report(report, [span], diff, _VERSIONS, [_WAIVER], [])

    assert seen[-1][1] is diff
    assert seen[-1][2] == ["src/safe.ts::add"]
    assert seen[-1][5] == [_WAIVER]


def test_show_notes_survive_the_merge_and_the_typescript_skip() -> None:
    from dataclasses import replace

    from bob_quality.mutate import _show_notes
    from bob_quality.mutate_gate import _merge

    notes = _show_notes(["m_1", "m_2"])
    python = replace(
        _outcome(0, status="passed", summary={"remutated": [], "reused": []}),
        notes=notes,
    )
    python = replace(python, result=GateResult("mutate", "passed", notes[0]))
    typescript = _outcome(0, status="passed", summary={"remutated": [], "reused": []})
    skip = msg("npm.deps_missing", hint="npm ci")

    merged = _merge(python, typescript, None)
    skipped = _merge(python, None, skip)

    shown = "mutmut show failed for 2 mutants (first: m_1); file, line and operator unavailable"
    assert merged.result.status == "passed"
    assert in_both(merged.result.reason)[0] == shown
    assert merged.notes == notes
    assert skipped.result.status == "warn"
    assert in_both(skipped.result.reason)[0].startswith(f"{shown}; ")
