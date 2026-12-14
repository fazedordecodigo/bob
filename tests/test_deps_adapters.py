import json
import locale
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bob_quality.adapters.dependency_cruiser import parse_dependency_cruiser
from bob_quality.adapters.import_linter import broken_contract_name, parse_import_linter
from bob_quality.config import Config
from bob_quality.deps_gate import (
    _PYTHON_RUNNER,
    NodeMissing,
    _Package,
    UnparsedBreak,
    _cruise_violations,
    _import_linter_violations,
    _ini_roots,
    _probe_edges,
    _probe_python,
    _probe_runs,
    _python_env,
    _python_measurement,
    _node_env,
    _short,
    run_deps_gate,
)
from bob_quality.messages import msg, render
from bob_quality.models import DepViolation, GateResult, Report
from bob_quality.report import to_markdown
from bob_quality.tools import ToolError
from helpers import in_both

RAW = Path(__file__).parent / "fixtures" / "raw"


def test_import_linter_adapter_reads_cycle_breaker() -> None:
    violations = parse_import_linter((RAW / "import-linter-cycle.txt").read_text())

    assert [(item.origin, item.destination, item.rule) for item in violations] == [
        ("app.right", "app.left", "Proibido ciclo de dependência")
    ]


def test_import_linter_break_without_an_arrow_is_still_a_broken_contract() -> None:
    raw = "Layers BROKEN\n\nLayers\n------\n\n- some.module\n"

    assert parse_import_linter(raw) == []
    assert broken_contract_name(raw) == "Layers"


def test_broken_contract_keeps_a_long_name_and_strips_color() -> None:
    raw = "\x1b[31mIndependence contract\x1b[0m BROKEN\n"

    assert broken_contract_name(raw) == "Independence contract"


def _broken_layers() -> UnparsedBreak:
    completed = subprocess.CompletedProcess(
        args=["lint-imports"],
        returncode=1,
        stdout="Layers BROKEN\n",
        stderr="",
    )
    with pytest.raises(UnparsedBreak) as caught:
        _import_linter_violations(completed)
    return caught.value


def test_linter_exit_without_edges_does_not_count_as_passed() -> None:
    broken = _broken_layers()

    assert render(broken.reason, "en") == "broken contract: Layers"
    assert render(broken.reason, "pt-BR") == "contrato quebrado: Layers"


def test_report_names_a_broken_contract_when_no_edge_was_parsed() -> None:
    report = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-11T00:00:00+00:00",
        tool_versions={},
        gates=[GateResult("deps", "failed", _broken_layers().reason)],
        focus=[],
        top_crap=[],
        reproduce="bob deps",
        exit_code=1,
    )
    portuguese = to_markdown(report, "pt-BR")
    english = to_markdown(report, "en")

    assert "❌ `deps`: falhou (contrato quebrado: Layers)" in portuguese
    assert "- contrato quebrado: Layers" in portuguese
    assert "❌ `deps`: failed (broken contract: Layers)" in english
    assert "- broken contract: Layers" in english


def test_import_linter_adapter_reads_forbidden_contract() -> None:
    violations = parse_import_linter((RAW / "import-linter-forbidden.txt").read_text())

    assert [(item.origin, item.destination, item.rule) for item in violations] == [
        ("app.api", "app.domain", "API não importa domínio")
    ]


def test_dependency_cruiser_adapter_reads_cycle_and_skips_info() -> None:
    violations = parse_dependency_cruiser((RAW / "dependency-cruiser-cycle.json").read_text())
    edges = {(item.origin, item.destination, item.rule, item.in_diff) for item in violations}

    assert edges == {
        ("src/right.ts", "src/left.ts", "bob-no-circular", False),
        ("src/left.ts", "src/right.ts", "bob-no-circular", False),
    }


def test_dependency_cruiser_adapter_reads_forbidden_rule() -> None:
    violations = parse_dependency_cruiser((RAW / "dependency-cruiser-forbidden.json").read_text())

    assert [(item.origin, item.destination, item.rule) for item in violations] == [
        ("src/api.ts", "src/domain.ts", "api-not-domain")
    ]


def test_cruiser_violation_without_rule_metadata_still_blocks() -> None:
    raw = json.dumps(
        {"summary": {"violations": [{"from": "src/a.ts", "to": "src/b.ts"}]}}
    )

    violations = parse_dependency_cruiser(raw)

    assert [(item.origin, item.destination, item.in_diff) for item in violations] == [
        ("src/a.ts", "src/b.ts", False)
    ]
    assert in_both(violations[0].rule) == ("dependency", "dependência")


def test_cruiser_violation_without_an_origin_is_dropped() -> None:
    raw = json.dumps(
        {
            "summary": {
                "violations": [
                    {"to": "src/b.ts", "rule": {"name": "api-not-domain", "severity": "error"}}
                ]
            }
        }
    )

    assert parse_dependency_cruiser(raw) == []


def test_importlinter_roots_come_from_the_declared_section(tmp_path: Path) -> None:
    path = tmp_path / ".importlinter"
    path.write_text(
        "[importlinter]\nroot_packages =\n    alpha,\n    beta\n",
        encoding="utf-8",
    )

    assert _ini_roots(path) == ["alpha", "beta"]


def test_importlinter_roots_fall_back_to_the_singular_key(tmp_path: Path) -> None:
    path = tmp_path / ".importlinter"
    path.write_text("[importlinter]\nroot_package = only\n", encoding="utf-8")

    assert _ini_roots(path) == ["only"]


def test_importlinter_roots_ignore_a_file_without_the_section(tmp_path: Path) -> None:
    path = tmp_path / ".importlinter"
    path.write_text("[other]\nroot_packages = nope\n", encoding="utf-8")

    assert _ini_roots(path) == []


def test_importlinter_roots_read_utf8_names(tmp_path: Path) -> None:
    path = tmp_path / ".importlinter"
    path.write_bytes("[importlinter]\nroot_packages = nãoapp\n".encode("utf-8"))
    previous = locale.setlocale(locale.LC_ALL)
    locale.setlocale(locale.LC_ALL, "C")
    try:
        assert _ini_roots(path) == ["nãoapp"]
    finally:
        locale.setlocale(locale.LC_ALL, previous)


def test_importlinter_roots_are_empty_when_the_section_declares_none(tmp_path: Path) -> None:
    path = tmp_path / ".importlinter"
    path.write_text("[importlinter]\nroot_packages =\n", encoding="utf-8")

    assert _ini_roots(path) == []


def test_import_linter_edges_are_never_marked_in_diff() -> None:
    violations = parse_import_linter((RAW / "import-linter-forbidden.txt").read_text())

    assert [item.in_diff for item in violations] == [False]


def test_import_linter_reads_edges_painted_with_ansi_color() -> None:
    raw = "Layers\n------\n\n\x1b[31m- app.api -> app.domain\x1b[0m\n"

    assert [(item.origin, item.destination, item.rule) for item in parse_import_linter(raw)] == [
        ("app.api", "app.domain", "Layers")
    ]


def test_import_linter_edge_before_any_heading_keeps_the_default_rule() -> None:
    raw = "------\n- a.x -> a.y\n"

    assert [item.rule for item in parse_import_linter(raw)] == ["import-linter"]


def test_import_linter_heading_names_every_edge_below_it() -> None:
    raw = "Layers\n------\n\n------\n- a.x -> a.y\n- a.z -> a.y\n"

    assert [item.rule for item in parse_import_linter(raw)] == ["Layers", "Layers"]


def test_import_linter_sentence_ending_in_a_period_is_not_a_cycle_package() -> None:
    raw = (
        "Cycles\n------\n\n"
        "No cycles are allowed in app.\n"
        "Remove one dependency.\n"
        "- .right -> .left\n"
    )

    assert [(item.origin, item.destination) for item in parse_import_linter(raw)] == [
        ("app.right", "app.left")
    ]


def test_import_linter_cycle_line_without_final_period_keeps_the_previous_package() -> None:
    raw = (
        "Cycles\n------\n\n"
        "No cycles are allowed in app.\n"
        "No cycles are allowed in other\n"
        "- .right -> .left\n"
    )

    assert [(item.origin, item.destination) for item in parse_import_linter(raw)] == [
        ("app.right", "app.left")
    ]


def test_import_linter_repeated_edge_is_reported_once_and_later_edges_survive() -> None:
    raw = "Layers\n------\n\n- a.x -> a.y\n- a.x -> a.y\n- a.z -> a.y\n"

    assert [(item.origin, item.destination) for item in parse_import_linter(raw)] == [
        ("a.x", "a.y"),
        ("a.z", "a.y"),
    ]


def test_cruiser_cycle_skips_steps_without_a_name() -> None:
    raw = json.dumps(
        {
            "summary": {
                "violations": [
                    {
                        "rule": {"name": "no-circular", "severity": "error"},
                        "cycle": [{"name": "src/a.ts"}, {}, 5, "src/b.ts"],
                    }
                ]
            }
        }
    )

    assert [(item.origin, item.destination) for item in parse_dependency_cruiser(raw)] == [
        ("src/a.ts", "src/b.ts"),
        ("src/b.ts", "src/a.ts"),
    ]


def test_cruiser_rule_without_name_or_severity_uses_the_defaults() -> None:
    raw = json.dumps(
        {
            "summary": {
                "violations": [
                    {"from": "src/a.ts", "to": "src/b.ts", "rule": {"severity": "warn"}},
                    {"from": "src/c.ts", "to": "src/d.ts", "rule": {"name": "layers"}},
                ]
            }
        }
    )

    violations = parse_dependency_cruiser(raw)

    assert [(item.origin, item.destination) for item in violations] == [
        ("src/a.ts", "src/b.ts"),
        ("src/c.ts", "src/d.ts"),
    ]
    assert in_both(violations[0].rule) == ("dependency", "dependência")
    assert violations[1].rule == "layers"


def test_cruiser_reads_top_level_violations_when_summary_has_none() -> None:
    raw = json.dumps(
        {"summary": {}, "violations": [{"from": "src/a.ts", "to": "src/b.ts"}]}
    )

    assert [(item.origin, item.destination) for item in parse_dependency_cruiser(raw)] == [
        ("src/a.ts", "src/b.ts")
    ]


def test_cruiser_violation_without_a_destination_is_dropped() -> None:
    raw = json.dumps({"violations": [{"from": "src/a.ts"}]})

    assert parse_dependency_cruiser(raw) == []


def _linted(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["lint-imports"], returncode=returncode, stdout=stdout, stderr=stderr
    )


EMPTY_REPORT = "Contracts: 1 kept, 0 broken.\n"


def _run(returncode: int, stdout: str = "", stderr: str = "") -> dict[str, object]:
    return {"returncode": returncode, "stdout": stdout, "stderr": stderr}


def test_linter_clean_exit_returns_no_violation() -> None:
    assert _import_linter_violations(_linted(0, "Contracts: 1 kept, 0 broken.\n")) == []


def test_linter_broken_exit_with_edges_returns_them() -> None:
    raw = (RAW / "import-linter-forbidden.txt").read_text()

    violations = _import_linter_violations(_linted(1, raw))

    assert [(item.origin, item.destination) for item in violations] == [("app.api", "app.domain")]


def test_linter_broken_exit_without_contract_name_blames_import_linter() -> None:
    with pytest.raises(UnparsedBreak) as caught:
        _import_linter_violations(_linted(1, "nada útil\n"))

    assert render(caught.value.reason, "pt-BR") == "contrato quebrado: import-linter"


def test_linter_traceback_is_a_tool_failure_with_stderr_first() -> None:
    completed = _linted(1, "saída comum", "Traceback (most recent call last):\n  boom")

    with pytest.raises(ToolError, match="^Traceback \\(most recent call last\\): boom$"):
        _import_linter_violations(completed)


def test_linter_failure_falls_back_to_stdout_when_stderr_is_empty() -> None:
    with pytest.raises(ToolError, match="^Contract not configured correctly$"):
        _import_linter_violations(_linted(1, "Contract not configured correctly"))


def test_linter_could_not_import_without_an_edge_is_a_tool_failure() -> None:
    with pytest.raises(ToolError, match="^Could not import app$"):
        _import_linter_violations(_linted(1, "", "Could not import app"))


def test_linter_could_not_import_beside_an_edge_is_still_a_violation() -> None:
    raw = "Layers\n------\n\nCould not import app.extra\n- app.api -> app.domain\n"

    violations = _import_linter_violations(_linted(1, raw))

    assert [(item.origin, item.destination) for item in violations] == [("app.api", "app.domain")]


def test_linter_unexpected_exit_code_is_a_tool_failure() -> None:
    with pytest.raises(ToolError, match="^exit estranho$"):
        _import_linter_violations(_linted(2, "", "exit estranho"))


def test_tool_failure_text_is_one_line_capped_at_300_characters() -> None:
    assert _short("a\n\nb") == "a b"
    assert render(_short(" \n\t"), "pt-BR") == "ferramenta de dependência falhou"
    assert render(_short(" \n\t"), "en") == "dependency tool failed"
    assert _short("x" * 400) == "x" * 300


_LISTS = json.loads((RAW / "dependency-cruiser-violations-list.json").read_text())
_CRUISER_MISSING = (
    "dependency-cruiser: JSON without a violations list",
    "dependency-cruiser: JSON sem a lista violations",
)
_LINTER_UNRECOGNIZED = (
    "import-linter: output is not an empty report",
    "import-linter: saída não é um relatório vazio",
)
_KEPT_REPORT = (
    "---------\n"
    "Contracts\n"
    "---------\n"
    "\n"
    "Analyzed 3 files, 1 dependencies.\n"
    "---------------------------------\n"
    "\n"
    "Layers KEPT\n"
    "\n"
    "Contracts: 1 kept, 0 broken.\n"
)


def _cruiser_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raw: str
) -> tuple[GateResult, int, dict[str, str], list[DepViolation]]:
    def measure(cwd: Path, config: Config, versions: dict[str, str]) -> list[DepViolation]:
        versions["dependency-cruiser"] = "18.6.0"
        return _cruise_violations(_linted(0, raw))

    monkeypatch.setattr("bob_quality.deps_gate._typescript_violations", measure)
    return run_deps_gate(tmp_path, Config(languages=("typescript",)))


def _linter_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stdout: str
) -> tuple[GateResult, int, dict[str, str], list[DepViolation]]:
    def measure(
        cwd: Path, config: Config, packages: object, versions: dict[str, str], cycle_rule: str
    ) -> tuple[list[frozenset[str]], list[DepViolation]]:
        versions["import-linter"] = "2.15"
        return [], _import_linter_violations(_linted(0, stdout))

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", measure)
    return run_deps_gate(tmp_path, Config(languages=("python",)))


def test_cruiser_json_without_a_violations_list_exits_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, code, _, rows = _cruiser_gate(
        monkeypatch, tmp_path, json.dumps(_LISTS["missing_list"])
    )

    assert (code, result.name, result.status, rows) == (4, "deps", "not_run", [])
    assert in_both(result.reason) == _CRUISER_MISSING


@pytest.mark.parametrize("raw", ["[]", "null", '"nope"', "1"])
def test_cruiser_json_that_is_not_an_object_exits_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    result, code, _, rows = _cruiser_gate(monkeypatch, tmp_path, raw)

    assert (code, result.name, result.status, rows) == (4, "deps", "not_run", [])
    assert in_both(result.reason) == _CRUISER_MISSING


def test_cruiser_empty_violations_list_still_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, code, _, rows = _cruiser_gate(
        monkeypatch, tmp_path, json.dumps(_LISTS["empty_list"])
    )

    assert (code, result.name, result.status, result.reason, rows) == (
        0,
        "deps",
        "passed",
        None,
        [],
    )


def test_import_linter_exit_0_without_an_empty_report_exits_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, code, _, rows = _linter_gate(
        monkeypatch, tmp_path, "Analyzed 3 files, 1 dependencies.\n"
    )

    assert (code, result.name, result.status, rows) == (4, "deps", "not_run", [])
    assert in_both(result.reason) == _LINTER_UNRECOGNIZED


def test_import_linter_earlier_kept_line_does_not_hide_a_broken_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "Contracts: 1 kept, 0 broken.\nContracts: 1 kept, 1 broken.\n"
    result, code, _, rows = _linter_gate(monkeypatch, tmp_path, raw)

    assert (code, result.name, result.status, rows) == (4, "deps", "not_run", [])
    assert in_both(result.reason) == _LINTER_UNRECOGNIZED


def test_import_linter_last_summary_line_kept_still_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "Contracts: 1 kept, 1 broken.\nContracts: 2 kept, 0 broken.\n"
    result, code, _, rows = _linter_gate(monkeypatch, tmp_path, raw)

    assert (code, result.name, result.status, result.reason, rows) == (
        0,
        "deps",
        "passed",
        None,
        [],
    )


def test_import_linter_recognized_empty_report_still_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, code, _, rows = _linter_gate(monkeypatch, tmp_path, _KEPT_REPORT)

    assert (code, result.name, result.status, result.reason, rows) == (
        0,
        "deps",
        "passed",
        None,
        [],
    )


def test_import_linter_colored_empty_report_still_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    colored = "\x1b[32mContracts: 1 kept, 0 broken.\x1b[0m\n"
    result, code, _, rows = _linter_gate(monkeypatch, tmp_path, colored)

    assert (code, result.name, result.status, result.reason, rows) == (
        0,
        "deps",
        "passed",
        None,
        [],
    )


def test_cruiser_invalid_json_reports_stderr_before_stdout() -> None:
    with pytest.raises(ToolError, match=r"^\{$"):
        _cruise_violations(_linted(1, "{", ""))
    with pytest.raises(ToolError, match="^broken stderr$"):
        _cruise_violations(_linted(1, "{", "broken stderr"))


def test_typescript_only_measurement_stays_in_the_repo_and_skips_python_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}
    config = Config(languages=("typescript",))

    def forbid_python_graph(*args: object) -> tuple[list[frozenset[str]], list[DepViolation]]:
        raise ToolError(msg("deps.grimp_failed", detail="python graph"))

    def measure(cwd: Path, measured: Config, versions: dict[str, str]) -> list[DepViolation]:
        seen["cwd"] = cwd
        seen["config"] = measured
        versions["dependency-cruiser"] = "18.6.0"
        return []

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", forbid_python_graph)
    monkeypatch.setattr("bob_quality.deps_gate._typescript_violations", measure)
    result, code, versions, rows = run_deps_gate(tmp_path, config)

    assert (code, result.name, result.status, result.reason, rows) == (
        0,
        "deps",
        "passed",
        None,
        [],
    )
    assert seen["cwd"] == tmp_path
    assert seen["config"] is config
    assert versions["dependency-cruiser"] == "18.6.0"


def test_python_cycle_contract_is_named_from_the_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    seen: dict[str, object] = {}

    def ini(roots: list[str], cycle_rule: str) -> str:
        seen["roots"] = roots
        seen["rule"] = cycle_rule
        return "[importlinter]\n"

    def probe(cwd: Path, env: dict[str, str], roots: list[str], configs: list[Path]) -> dict:
        return {"edges": {}, "version": "2.15", "runs": [_run(0, EMPTY_REPORT)]}

    monkeypatch.setattr("bob_quality.deps_gate._cycle_ini", ini)
    monkeypatch.setattr("bob_quality.deps_gate._probe_python", probe)
    result, code, _, rows = run_deps_gate(tmp_path, Config(languages=("python",)))

    assert (code, result.status, rows) == (0, "passed", [])
    assert seen["roots"] == ["app"]
    assert seen["rule"] == "Forbidden dependency cycle"


def test_a_changed_module_in_the_cycle_marks_the_untouched_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def measure(
        cwd: Path, config: Config, packages: object, versions: dict[str, str], cycle_rule: str
    ) -> tuple[list[frozenset[str]], list[DepViolation]]:
        versions["import-linter"] = "2.15"
        return (
            [frozenset({"app.a", "app.b", "app.c"})],
            [DepViolation("app.a", "app.c", "cycle", False)],
        )

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", measure)
    result, code, _, rows = run_deps_gate(
        tmp_path, Config(languages=("python",)), {"app/b.py"}
    )

    assert code == 1
    assert result.status == "failed"
    assert [(item.origin, item.destination, item.in_diff) for item in rows] == [
        ("app.a", "app.c", True)
    ]


def test_changed_python_module_file_blocks_its_dependency_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def measure(
        cwd: Path, config: Config, packages: object, versions: dict[str, str], cycle_rule: str
    ) -> tuple[list[frozenset[str]], list[DepViolation]]:
        versions["import-linter"] = "2.15"
        return [], [DepViolation("app.api", "app.domain", "layers", False)]

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", measure)
    result, code, _, rows = run_deps_gate(
        tmp_path, Config(languages=("python",)), {"app/api.py"}
    )

    assert (code, result.status) == (1, "failed")
    assert [(item.origin, item.destination, item.in_diff) for item in rows] == [
        ("app.api", "app.domain", True)
    ]


def test_unparsed_break_fails_the_gate_with_the_contract_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(
        cwd: Path, config: Config, packages: object, versions: dict[str, str], cycle_rule: str
    ) -> tuple[list[frozenset[str]], list[DepViolation]]:
        versions["import-linter"] = "2.15"
        raise UnparsedBreak(msg("deps.contract_broken", name="Layers"))

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", broken)
    result, code, versions, rows = run_deps_gate(tmp_path, Config(languages=("python",)))

    assert (code, result.name, result.status, rows) == (1, "deps", "failed", [])
    assert versions["import-linter"] == "2.15"
    assert in_both(result.reason) == (
        "broken contract: Layers",
        "contrato quebrado: Layers",
    )


def test_missing_node_on_a_mixed_repo_warns_instead_of_skipping_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def python_ok(
        cwd: Path, config: Config, packages: object, versions: dict[str, str], cycle_rule: str
    ) -> tuple[list[frozenset[str]], list[DepViolation]]:
        versions["import-linter"] = "2.15"
        return [], []

    def typescript_missing(
        cwd: Path, config: Config, versions: dict[str, str]
    ) -> list[DepViolation]:
        raise NodeMissing(msg("deps.node_missing"))

    monkeypatch.setattr("bob_quality.deps_gate._python_measurement", python_ok)
    monkeypatch.setattr("bob_quality.deps_gate._typescript_violations", typescript_missing)
    result, code, _, rows = run_deps_gate(
        tmp_path, Config(languages=("python", "typescript"))
    )

    assert (code, result.name, result.status, rows) == (0, "deps", "warn", [])
    assert in_both(result.reason) == (
        "TypeScript skipped: Node missing: install Node.js for the dependency gate "
        "(dependency-cruiser via npx)",
        "TypeScript pulado: Node ausente: instale Node.js para o gate de dependências "
        "(dependency-cruiser via npx)",
    )


def _python_app(tmp_path: Path) -> None:
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")


def test_one_python_process_lints_the_user_contract_then_the_cycle_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _python_app(tmp_path)
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    app\n")
    calls: list[tuple[list[str], list[str]]] = []
    forbidden = (RAW / "import-linter-forbidden.txt").read_text()
    cycle = (RAW / "import-linter-cycle.txt").read_text()

    def probe(cwd: Path, env: dict[str, str], roots: list[str], configs: list[Path]) -> dict:
        calls.append((roots, [path.name for path in configs]))
        assert cwd == tmp_path
        assert configs[1].parent.name.startswith("bob-import-linter-")
        assert configs[1].read_text().count("acyclic_siblings") == 1
        return {
            "edges": {"app.left": ["app.right"], "app.right": ["app.left"]},
            "version": " 2.15\n",
            "runs": [_run(1, forbidden), _run(1, cycle)],
        }

    monkeypatch.setattr("bob_quality.deps_gate._probe_python", probe)
    versions: dict[str, str] = {}
    components, found = _python_measurement(
        tmp_path, Config(languages=("python",)), [], versions, "Forbidden dependency cycle"
    )

    assert calls == [(["app"], [".importlinter", ".importlinter"])]
    assert versions == {"import-linter": "2.15"}
    assert components == [frozenset({"app.left", "app.right"})]
    assert [(item.origin, item.destination) for item in found] == [
        ("app.api", "app.domain"),
        ("app.right", "app.left"),
    ]
    assert found[0].rule == "API não importa domínio"
    assert in_both(found[1].rule) == (
        "Forbidden dependency cycle",
        "Proibido ciclo de dependência",
    )


def test_python_measurement_without_roots_or_config_lints_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[list[str], list[Path]]] = []

    def probe(cwd: Path, env: dict[str, str], roots: list[str], configs: list[Path]) -> dict:
        seen.append((roots, configs))
        return {"version": "2.15", "runs": []}

    monkeypatch.setattr("bob_quality.deps_gate._probe_python", probe)
    versions: dict[str, str] = {}
    assert _python_measurement(tmp_path, Config(), [], versions, "cycle") == ([], [])
    assert seen == [([], [])]
    assert versions == {"import-linter": "2.15"}


def test_python_measurement_without_a_version_records_an_empty_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("bob_quality.deps_gate._probe_python", lambda *args: {"runs": []})
    versions: dict[str, str] = {}
    _python_measurement(tmp_path, Config(), [], versions, "cycle")
    assert versions == {"import-linter": ""}


@pytest.mark.parametrize(("env", "path"), [({"PYTHONPATH": "/repo:/src"}, "/repo:/src"), ({}, "")])
def test_probe_runs_the_single_runner_in_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], path: str
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        return _linted(0, '{"runs": []}')

    monkeypatch.setattr("bob_quality.deps_gate.subprocess.run", fake_run)
    config = tmp_path / ".importlinter"
    assert _probe_python(tmp_path, env, ["app"], [config]) == {"runs": []}
    assert calls == [
        (
            [sys.executable, "-c", _PYTHON_RUNNER, path, '["app"]', json.dumps([str(config)])],
            {
                "cwd": tmp_path,
                "capture_output": True,
                "text": True,
                "stdin": subprocess.DEVNULL,
                "env": env,
            },
        )
    ]


def test_python_env_puts_the_repo_first_and_drops_pytest_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEST_BOB_PROBE", "1")
    monkeypatch.delenv("PYTHONPATH", raising=False)
    env = _python_env(tmp_path, [_Package("app", tmp_path / "src")])
    assert "PYTEST_BOB_PROBE" not in env
    assert env["PYTHONPATH"].split(os.pathsep) == [
        str(tmp_path.resolve()),
        str((tmp_path / "src").resolve()),
    ]


def test_python_measurement_reports_missing_import_linter_after_the_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _python_app(tmp_path)
    monkeypatch.setattr(
        "bob_quality.deps_gate._probe_python",
        lambda *args: {"edges": {}, "import_linter_missing": True},
    )
    versions: dict[str, str] = {}
    with pytest.raises(ToolError) as caught:
        _python_measurement(tmp_path, Config(), [], versions, "cycle")
    assert in_both(caught.value.args[0]) == in_both(msg("tool.missing", tool="import-linter"))
    assert versions == {}


def test_probe_graph_error_is_a_grimp_failure() -> None:
    with pytest.raises(ToolError) as caught:
        _probe_edges({"graph_error": "Traceback\n  boom", "edges": {}})
    assert in_both(caught.value.args[0])[0] == "grimp could not build the graph: Traceback boom"


def test_probe_without_edges_has_an_empty_graph() -> None:
    assert _probe_edges({"version": "2.15"}) == {}
    assert _probe_edges({"edges": {"a": ["b", 1]}}) == {"a": ["b", "1"]}


@pytest.mark.parametrize("edges", [[], {"a": "b"}, None])
def test_probe_with_unreadable_edges_is_a_tool_failure(edges: object) -> None:
    with pytest.raises(ToolError) as caught:
        _probe_edges({"edges": edges})
    assert in_both(caught.value.args[0])[0] == "grimp returned an unreadable graph"


def test_probe_runs_become_completed_processes_in_order() -> None:
    runs = _probe_runs(
        {"runs": [_run(1, "out", "err"), {"returncode": "x"}]}, 2
    )
    assert [(run.returncode, run.stdout, run.stderr) for run in runs] == [
        (1, "out", "err"),
        (1, "", ""),
    ]


@pytest.mark.parametrize(
    "probe",
    [{}, {"runs": [_run(0)]}, {"runs": "x"}, {"runs": ["x", "y"]}],
)
def test_probe_runs_that_do_not_match_the_configs_are_a_tool_failure(probe: dict) -> None:
    with pytest.raises(ToolError) as caught:
        _probe_runs(probe, 2)
    assert in_both(caught.value.args[0])[0] == in_both(msg("deps.tool_failed"))[0]


def test_probe_runs_accept_no_configs() -> None:
    assert _probe_runs({}, 0) == []


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "expected"),
    [
        (1, "", "Traceback boom", "Traceback boom"),
        (1, "only stdout", "", "only stdout"),
        (0, "not json", "", "not json"),
        (0, "not json", "warning", "warning"),
    ],
)
def test_probe_process_failure_reports_stderr_first(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    stdout: str,
    stderr: str,
    expected: str,
) -> None:
    monkeypatch.setattr(
        "bob_quality.deps_gate.subprocess.run",
        lambda *args, **kwargs: _linted(returncode, stdout, stderr),
    )
    with pytest.raises(ToolError, match=f"^{expected}$"):
        _probe_python(tmp_path, {}, [], [])


def test_probe_process_json_that_is_not_an_object_is_a_tool_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "bob_quality.deps_gate.subprocess.run",
        lambda *args, **kwargs: _linted(0, "[]"),
    )
    with pytest.raises(ToolError) as caught:
        _probe_python(tmp_path, {}, [], [])
    assert in_both(caught.value.args[0])[0] == in_both(msg("deps.tool_failed"))[0]


def test_python_deps_run_in_a_single_process_that_builds_one_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "a.py").write_text("from app import b\n")
    (package / "b.py").write_text("from app import a\n")
    (package / "api.py").write_text("from app import domain\n")
    (package / "domain.py").write_text("VALUE = 1\n")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_packages =\n    app\n\n"
        "[importlinter:contract:api]\nname = API\ntype = forbidden\n"
        "source_modules =\n    app.api\nforbidden_modules =\n    app.domain\n"
    )
    (tmp_path / "sitecustomize.py").write_text(
        "import grimp, os\n"
        "_build = grimp.build_graph\n"
        "def build_graph(*args, **kwargs):\n"
        "    with open(os.environ['BOB_GRAPH_LOG'], 'a') as log:\n"
        "        log.write('built\\n')\n"
        "    return _build(*args, **kwargs)\n"
        "grimp.build_graph = build_graph\n"
    )
    log = tmp_path / "graphs.log"
    monkeypatch.setenv("BOB_GRAPH_LOG", str(log))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    real_run = subprocess.run
    spawned: list[object] = []

    def run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        spawned.append(args[0])
        return real_run(*args, **kwargs)

    monkeypatch.setattr("bob_quality.deps_gate.subprocess.run", run)
    result, code, versions, rows = run_deps_gate(
        tmp_path, Config(languages=("python",)), {"src/app/api.py"}
    )

    assert len(spawned) == 1
    assert log.read_text() == "built\n"
    assert (code, result.status) == (1, "failed")
    assert versions["import-linter"] == "2.15"
    assert sorted((item.origin, item.destination, item.in_diff) for item in rows) == [
        ("app.api", "app.domain", True),
        ("app.b", "app.a", False),
    ]


def test_node_env_puts_the_pinned_bin_first_and_drops_pytest_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")

    env = _node_env(tmp_path)

    assert env["PATH"] == str(tmp_path / "node_modules" / ".bin") + os.pathsep + "/usr/bin"
    assert "PYTEST_ADDOPTS" not in env
