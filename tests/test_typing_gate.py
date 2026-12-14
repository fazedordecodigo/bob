from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from helpers import (
    commit_on_branch,
    commit_on_main,
    init_python_repo,
    init_ts_repo,
    run_bob,
    run_bob_subprocess,
)
from jsonschema import Draft202012Validator

from bob_quality import typing_gate
from bob_quality.config import Config
from bob_quality.messages import msg, render
from bob_quality.models import GateResult, Report
from bob_quality.report import to_markdown
from bob_quality.typing_gate import (
    _CHECKERS,
    _CheckerSpec,
    Absent,
    Blocked,
    Blocking,
    CheckerName,
    Clear,
    CheckerRun,
    Configured,
    Diagnostic,
    DiagnosticCode,
    Escape,
    Measured,
    NoConfig,
    NothingMeasured,
    OffDiff,
    Unmeasured,
    Unscanned,
    Waived,
    _checker_rows,
    _diagnostic as parse_diagnostic,
    _CHECKERS,
    _diagnostic as parse_diagnostic,
    _heading,
    _miss_text,
    _os_error_detail,
    _spawn,
    _python_tokens,
    _scan_escapes,
    _scanner,
    _subject_key,
    _typescript_text,
    _unscanned_text,
    typing_verdict,
    waiver_id,
)

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "src/bob_quality/schemas/report_v1.json").read_text()
)

_CHECKER = """\
#!/usr/bin/env python3
import pathlib
import sys

root = pathlib.Path.cwd()
name = pathlib.Path(sys.argv[0]).name
if "--version" in sys.argv:
    sys.stdout.write(name + " 1.8.0\\n")
    raise SystemExit(0)
(root / (name + "-argv.txt")).write_text("\\n".join(sys.argv))
stdout = root / (name + "-stdout.txt")
stderr = root / (name + "-stderr.txt")
code = root / (name + "-exit.txt")
if stdout.is_file():
    sys.stdout.write(stdout.read_text())
if stderr.is_file():
    sys.stderr.write(stderr.read_text())
raise SystemExit(int(code.read_text().strip()) if code.is_file() else 0)
"""


def _diagnostic(
    file: str, line: int, code: str, tool: CheckerName = "mypy"
) -> Diagnostic:
    return Diagnostic(file, line, DiagnosticCode(code), tool)


def test_verdict_without_a_configured_slot_is_not_run_even_with_an_escape() -> None:
    verdict = typing_verdict(
        (Absent("python"), Absent("typescript")),
        (Escape("src/app.py", 1, "Any"),),
        {"src/app.py": {1}},
        frozenset(),
    )

    assert verdict == NoConfig()
    assert verdict.status == "not_run"
    assert verdict.exit_code == 0


def test_verdict_ignores_escapes_when_every_checker_missed() -> None:
    first = Unmeasured("mypy", "missing_executable")
    second = Unmeasured("pyright", "crashed")
    verdict = typing_verdict(
        (Configured("python", first, (second,)),),
        (Escape("src/app.py", 1, "Any"),),
        {"src/app.py": {1}},
        frozenset(),
    )

    assert verdict == NothingMeasured(first, (second,))
    assert verdict.misses() == (first, second)
    assert verdict.status == "not_run"
    assert verdict.exit_code == 4

    unknown = Configured("python", cast(CheckerRun, object()))
    with pytest.raises(AssertionError, match="object object"):
        typing_verdict((unknown,), (), {}, frozenset())


def test_verdict_blocks_on_an_unwaived_diff_diagnostic() -> None:
    blocking = _diagnostic("src/b.py", 2, "assignment")
    waived = _diagnostic("src/a.py", 1, "assignment")
    off_pyright = _diagnostic("src/c.py", 3, "assignment", "pyright")
    off_mypy = _diagnostic("src/c.py", 3, "assignment", "mypy")
    miss = Unmeasured("pyright", "missing_executable")
    escape = Escape("src/b.py", 9, "Any")
    waived_escape = Escape("src/a.py", 4, "type: ignore")
    same_escape = Escape("src/a.py", 8, "Any")
    same_diagnostic = _diagnostic("src/a.py", 8, "Any")
    assert _subject_key(same_escape) == ("src/a.py", 8, "Any", "")
    assert _subject_key(same_diagnostic) == ("src/a.py", 8, "Any", "mypy")
    verdict = typing_verdict(
        (
            Configured(
                "python",
                Measured(
                    "mypy",
                    (off_pyright, blocking, waived, off_mypy, same_diagnostic),
                ),
                (miss,),
            ),
        ),
        (escape, waived_escape, same_escape),
        {"src/a.py": {1, 4, 8}, "src/b.py": {2, 9}},
        frozenset(
            {
                "typing:src/a.py:1:assignment",
                "typing:src/a.py:4:type: ignore",
                "typing:src/a.py:8:Any",
            }
        ),
    )

    assert verdict == Blocked(
        Blocking(blocking),
        (
            Waived(waived),
            Waived(waived_escape),
            Waived(same_escape),
            Waived(same_diagnostic),
        ),
        (OffDiff(off_mypy), OffDiff(off_pyright)),
        (miss,),
        (Blocking(escape),),
    )
    assert verdict.status == "failed"
    assert verdict.exit_code == 1


def test_verdict_waives_an_exact_id_and_keeps_a_sibling_miss() -> None:
    diagnostic = _diagnostic("src/app.py", 12, "assignment")
    miss = Unmeasured("pyright", "missing_executable")
    verdict = typing_verdict(
        (Configured("python", Measured("mypy", (diagnostic,)), (miss,)),),
        (),
        {"src/app.py": {12}},
        frozenset({"typing:src/app.py:12:assignment"}),
    )

    assert waiver_id("src/app.py", 12, "assignment") == "typing:src/app.py:12:assignment"
    assert verdict == Clear((Waived(diagnostic),), (), (miss,))
    assert verdict.status == "passed"
    assert verdict.exit_code == 0


def test_verdict_stores_an_off_diff_diagnostic_even_when_the_id_is_waived() -> None:
    diagnostic = _diagnostic("src/app.py", 4, "assignment")
    verdict = typing_verdict(
        (Configured("python", Measured("mypy", (diagnostic,))),),
        (),
        {"src/app.py": {9}},
        frozenset({waiver_id("src/app.py", 4, "assignment")}),
    )

    assert verdict == Clear((), (OffDiff(diagnostic),), ())
    assert verdict.status == "passed"
    assert verdict.exit_code == 0


def test_verdict_orders_blocking_findings_by_file_line_code_and_tool() -> None:
    later = _diagnostic("src/b.py", 1, "assignment")
    earlier = _diagnostic("src/a.py", 3, "attr-defined", "pyright")
    verdict = typing_verdict(
        (
            Configured(
                "python",
                Measured("pyright", (later, earlier)),
            ),
        ),
        (),
        {"src/a.py": {3}, "src/b.py": {1}},
        frozenset(),
    )

    assert verdict == Blocked(Blocking(earlier), (), (), (), (Blocking(later),))
    assert verdict.blocking() == (Blocking(earlier), Blocking(later))
    assert verdict.exit_code == 1


def test_unmeasured_keeps_a_code_only_for_an_exit_outside_measurement() -> None:
    kept = Unmeasured("mypy", "exit_outside_measurement", 2)

    assert kept.code == 2
    with pytest.raises(ValueError, match="exit_outside_measurement"):
        Unmeasured("mypy", "exit_outside_measurement")
    with pytest.raises(ValueError, match="crashed"):
        Unmeasured("mypy", "crashed", 2)


def test_unmeasured_keeps_a_detail_only_for_a_crash() -> None:
    kept = Unmeasured("mypy", "crashed", detail="Permission denied")

    assert kept.detail == "Permission denied"
    with pytest.raises(ValueError, match="missing_executable"):
        Unmeasured("mypy", "missing_executable", detail="Permission denied")


def test_os_error_detail_prefers_strerror_and_falls_back_to_the_type() -> None:
    assert _os_error_detail(PermissionError(13, "Permission denied")) == "Permission denied"
    assert _os_error_detail(ChildProcessError()) == "ChildProcessError"
    assert _os_error_detail(OSError(8, "")) == "OSError"


def test_miss_text_names_each_reason() -> None:
    assert _miss_text(Unmeasured("mypy", "missing_executable")) == msg(
        "typing.missing_executable", tool="mypy"
    )
    assert _miss_text(Unmeasured("tsc", "unparseable_output")) == msg(
        "typing.unparseable", tool="tsc"
    )
    assert _miss_text(Unmeasured("pyright", "exit_outside_measurement", 3)) == msg(
        "typing.exited", tool="pyright", code=3
    )
    assert _miss_text(Unmeasured("mypy", "crashed")) == msg("typing.crashed", tool="mypy")
    assert _miss_text(Unmeasured("tsc", "crashed", detail="Permission denied")) == msg(
        "typing.crashed_detail", tool="tsc", detail="Permission denied"
    )


def test_checker_rows_carry_the_detail_only_when_present() -> None:
    slot = Configured(
        "python",
        Measured("mypy", ()),
        (
            Unmeasured("pyright", "crashed", detail="Exec format error"),
            Unmeasured("pyright", "crashed"),
            Unmeasured("mypy", "exit_outside_measurement", 2),
        ),
    )

    assert _checker_rows(slot) == [
        {"language": "python", "tool": "mypy", "outcome": "measured"},
        {
            "language": "python",
            "tool": "pyright",
            "outcome": "unmeasured",
            "reason": "crashed",
            "detail": "Exec format error",
        },
        {"language": "python", "tool": "pyright", "outcome": "unmeasured", "reason": "crashed"},
        {
            "language": "python",
            "tool": "mypy",
            "outcome": "unmeasured",
            "reason": "exit_outside_measurement",
        },
    ]


def _mypy_spec() -> _CheckerSpec:
    return next(spec for spec in typing_gate._CHECKERS if spec.tool == "mypy")


def test_spawn_without_the_executable_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    assert _spawn(tmp_path, Config(), _mypy_spec()) == (
        Unmeasured("mypy", "missing_executable"),
        None,
    )


@pytest.mark.parametrize(
    ("error", "run"),
    [
        (FileNotFoundError(2, "No such file or directory"), Unmeasured("mypy", "missing_executable")),
        (PermissionError(13, "Permission denied"), Unmeasured("mypy", "crashed", detail="Permission denied")),
        (OSError(), Unmeasured("mypy", "crashed", detail="OSError")),
    ],
)
def test_spawn_maps_an_os_error_from_the_checker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError, run: Unmeasured
) -> None:
    path = _install(tmp_path, "mypy")
    monkeypatch.setenv("PATH", path)

    def boom(*_args: object) -> subprocess.CompletedProcess[str]:
        raise error

    monkeypatch.setattr(typing_gate, "_invoke", boom)

    assert _spawn(tmp_path, Config(), _mypy_spec()) == (run, None)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shebang checker")
def test_spawn_measures_in_scope_diagnostics_and_reads_the_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _install(tmp_path, "mypy")
    monkeypatch.setenv("PATH", path)
    _checker_output(
        tmp_path,
        "mypy",
        "src/app/bad.py:1: error: bad [assignment]\nlib/x.py:2: error: off [misc]",
        1,
        "src/app/other.py:3: error: worse [arg-type]\nsrc/skip/y.py:4: error: no [misc]\n",
    )
    config = Config(include=("src", "lib"), exclude=("skip",))

    run, version = _spawn(tmp_path, config, _mypy_spec())

    assert run == Measured(
        "mypy",
        (
            _diagnostic("src/app/bad.py", 1, "assignment"),
            _diagnostic("lib/x.py", 2, "misc"),
            _diagnostic("src/app/other.py", 3, "arg-type"),
        ),
    )
    assert version == "mypy 1.8.0"
    argv = (tmp_path / "mypy-argv.txt").read_text().splitlines()
    assert argv[0] == str(tmp_path / "fake-bin" / "mypy")
    assert argv[-2:] == ["src", "lib"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec format error")
def test_spawn_keeps_the_strerror_of_a_checker_that_cannot_exec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _install(tmp_path, "mypy")
    (tmp_path / "fake-bin" / "mypy").write_bytes(b"\x00\x01not an executable\n")
    monkeypatch.setenv("PATH", path)

    assert _spawn(tmp_path, Config(), _mypy_spec()) == (
        Unmeasured("mypy", "crashed", detail="Exec format error"),
        None,
    )


def test_checker_spec_rejects_an_exit_in_both_sets() -> None:
    with pytest.raises(ValueError, match="1"):
        _CheckerSpec(
            "mypy",
            frozenset({0, 1}),
            frozenset({1}),
            re.compile("x"),
            re.compile("y"),
            None,
            lambda _cwd: "absent",
            lambda *_args: ("mypy",),
            False,
        )


@pytest.mark.parametrize(
    ("raw", "file"),
    [
        (" .\\src\\app\\bad.py ", "src/app/bad.py"),
        ("..\\other\\bad.py", "../other/bad.py"),
    ],
)
def test_diagnostic_keeps_the_repo_path_or_the_normalized_raw_path(
    tmp_path: Path, raw: str, file: str
) -> None:
    mypy = next(spec for spec in _CHECKERS if spec.tool == "mypy")
    match = mypy.diagnostic.match(f"{raw}:7: error: bad [assignment]")
    assert match is not None

    assert parse_diagnostic(mypy, match, tmp_path) == Diagnostic(
        file, 7, DiagnosticCode("assignment"), "mypy"
    )


def test_diagnostic_turns_an_absolute_path_inside_the_repo_relative(tmp_path: Path) -> None:
    pyright = next(spec for spec in _CHECKERS if spec.tool == "pyright")
    line = f"{tmp_path / 'src' / 'bad.py'}:3:5 - error: bad (reportGeneralTypeIssues)"
    match = pyright.diagnostic.match(line)
    assert match is not None

    assert parse_diagnostic(pyright, match, tmp_path) == Diagnostic(
        "src/bad.py", 3, DiagnosticCode("reportGeneralTypeIssues"), "pyright"
    )


def test_types_section_follows_uncovered_mutants_and_precedes_reproduce() -> None:
    report = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-12T00:00:00+00:00",
        tool_versions={"mypy": "mypy 1.8.0"},
        gates=[GateResult("typing", "passed", None)],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates typing",
        exit_code=0,
        mutation={"no_coverage": {"total": 0, "functions": []}},
        typing={
            "absent": [],
            "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
            "findings": [
                {
                    "kind": "diagnostic",
                    "disposition": "off_diff",
                    "file": "src/a|b.py",
                    "line": 4,
                    "code": "assignment",
                    "tool": "mypy",
                    "waiver_id": "typing:src/a|b.py:4:assignment",
                }
            ],
        },
    )

    english = to_markdown(report, "en")
    portuguese = to_markdown(report, "pt-BR")

    assert (
        english.index("## Mutants without tests")
        < english.index("## Types")
        < english.index("## How to reproduce")
    )
    assert (
        "\n\n## Types\n\n| File | Line | Code | Disposition | Waiver |\n"
        "|---|---:|---|---|---|\n"
        "| `src/a\\|b.py` | 4 | `assignment` | off_diff | `typing:src/a\\|b.py:4:assignment` |"
    ) in english
    assert "\n\n## Tipos\n\n" in portuguese
    assert (
        portuguese.index("## Mutantes sem teste")
        < portuguese.index("## Tipos")
        < portuguese.index("## Como reproduzir")
    )
    assert "off_diff" in portuguese
    assert "No type findings." not in english

    empty = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-12T00:00:00+00:00",
        tool_versions={},
        gates=[GateResult("typing", "passed", "checker missing")],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates typing",
        exit_code=0,
        typing={"findings": []},
    )
    passed = to_markdown(empty, "en")
    assert "No type findings." in passed
    assert "- checker missing" not in passed

    skipped = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-12T00:00:00+00:00",
        tool_versions={},
        gates=[GateResult("typing", "not_run", "checker missing")],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates typing",
        exit_code=0,
        typing={"findings": []},
    )
    skipped_text = to_markdown(skipped, "en")
    assert "- checker missing" in skipped_text
    assert "No type findings." not in skipped_text

    silent = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-12T00:00:00+00:00",
        tool_versions={},
        gates=[GateResult("typing", "not_run", None)],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates typing",
        exit_code=0,
        typing={"findings": []},
    )
    assert "No type findings." in to_markdown(silent, "en")
    assert "- None" not in to_markdown(silent, "en")

    without_gate = Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-12T00:00:00+00:00",
        tool_versions={},
        gates=[],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates typing",
        exit_code=0,
        typing={"findings": []},
    )
    assert "No type findings." in to_markdown(without_gate, "en")


def _path(home: Path, *bindirs: Path) -> str:
    isolated = home / "path-only"
    isolated.mkdir(exist_ok=True)
    git = shutil.which("git")
    assert git is not None
    _link(isolated / "git", Path(git))
    _link(isolated / "python3", Path(sys.executable))
    return os.pathsep.join([*(str(directory) for directory in bindirs), str(isolated)])


def _link(link: Path, target: Path) -> None:
    if link.exists() or link.is_symlink():
        return
    link.symlink_to(target)


def _install(repo: Path, *names: str) -> str:
    bindir = repo / "fake-bin"
    bindir.mkdir()
    for name in names:
        path = bindir / name
        path.write_text(_CHECKER)
        path.chmod(0o755)
    return _path(repo, bindir)


def _checker_output(repo: Path, name: str, stdout: str, exit_code: int, stderr: str = "") -> None:
    (repo / f"{name}-stdout.txt").write_text(stdout)
    (repo / f"{name}-exit.txt").write_text(f"{exit_code}\n")
    if stderr:
        (repo / f"{name}-stderr.txt").write_text(stderr)


def _bob(repo: Path, *args: str, path: str, lang: str | None = None) -> subprocess.CompletedProcess[str]:
    return run_bob(repo, *args, bob_lang=lang, env={**os.environ, "PATH": path})
    return run_bob_subprocess(repo, *args, bob_lang=lang, env={**os.environ, "PATH": path})


def _json(repo: Path) -> dict[str, object]:
    return json.loads((repo / ".bob" / "report.json").read_text())


def test_no_checker_config_is_not_run_and_exit_0(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=_path(repo))

    assert result.returncode == 0
    assert result.stderr == ""
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["schema_version"] == 1
    assert payload["exit_code"] == 0
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "no checker config"}
    ]
    assert payload["typing"] == {"absent": ["python"], "checkers": [], "findings": []}
    assert "mypy" not in payload["tool_versions"]
    assert "## Types\n\n- no checker config\n" in (repo / ".bob" / "report.md").read_text()


def test_no_checker_config_heading_is_tipos_in_portuguese(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")

    result = _bob(
        repo,
        "check",
        "--lang",
        "pt-BR",
        "--gates",
        "typing",
        "--base",
        "main",
        path=_path(repo),
        lang="pt-BR",
    )

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "no checker config"}
    ]
    markdown = (repo / ".bob" / "report.md").read_text()
    assert "## Tipos\n\n- sem configuração de checker\n" in markdown
    assert "## Types" not in markdown


def test_mypy_error_on_a_diff_line_exits_1(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(repo, "mypy", "src/app/bad.py:1: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["exit_code"] == 1
    assert payload["gates"] == [
        {
            "name": "typing",
            "status": "failed",
            "reason": "typing:src/app/bad.py:1:assignment",
        }
    ]
    assert payload["tool_versions"] == {"mypy": "mypy 1.8.0"}
    argv = (repo / "mypy-argv.txt").read_text().splitlines()
    cache = argv[argv.index("--cache-dir") + 1]
    assert argv[1:] == [
        "--show-error-codes",
        "--no-error-summary",
        "--no-pretty",
        "--no-color-output",
        "--hide-error-context",
        "--no-incremental",
        "--cache-dir",
        cache,
        "src",
    ]
    assert Path(cache).is_absolute()
    assert not Path(cache).is_relative_to(repo.resolve())
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/app/bad.py",
                "line": 1,
                "code": "assignment",
                "tool": "mypy",
                "waiver_id": "typing:src/app/bad.py:1:assignment",
            }
        ],
    }


def test_mypy_column_form_keeps_the_line_and_not_the_column(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(repo, "mypy", "src/app/bad.py:1:4: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["gates"] == [
        {
            "name": "typing",
            "status": "failed",
            "reason": "typing:src/app/bad.py:1:assignment",
        }
    ]
    assert payload["typing"]["findings"] == [
        {
            "kind": "diagnostic",
            "disposition": "blocking",
            "file": "src/app/bad.py",
            "line": 1,
            "code": "assignment",
            "tool": "mypy",
            "waiver_id": "typing:src/app/bad.py:1:assignment",
        }
    ]


def test_the_same_mypy_id_waived_exits_0(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(repo, "mypy", "src/app/bad.py:1: error: bad [assignment]\n", 1)
    waiver = repo / ".bob"
    waiver.mkdir()
    (waiver / "waivers.yaml").write_text(
        "waivers:\n"
        "  - id: \"typing:src/app/bad.py:1:assignment\"\n"
        "    reason: kept\n"
        "    author: ada\n"
        "    date: \"2026-10-12\"\n"
    )

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [{"name": "typing", "status": "passed", "reason": None}]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "waived",
                "file": "src/app/bad.py",
                "line": 1,
                "code": "assignment",
                "tool": "mypy",
                "waiver_id": "typing:src/app/bad.py:1:assignment",
            }
        ],
    }


def test_mypy_config_without_the_executable_exits_4(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=_path(repo))

    assert result.returncode == 4
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["exit_code"] == 4
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "mypy missing from PATH"}
    ]
    assert payload["tool_versions"] == {}
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {
                "language": "python",
                "tool": "mypy",
                "outcome": "unmeasured",
                "reason": "missing_executable",
            }
        ],
        "findings": [],
    }


def test_off_diff_diagnostic_is_stored_and_exits_0(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_main(repo, "src/app/old.py", "kept = 1\nchanged = 2\n", "base file")
    commit_on_branch(repo, "edit", "src/app/old.py", "kept = 1\nchanged = 3\n", "edit line")
    _checker_output(repo, "mypy", "src/app/old.py:1: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [{"name": "typing", "status": "passed", "reason": None}]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "off_diff",
                "file": "src/app/old.py",
                "line": 1,
                "code": "assignment",
                "tool": "mypy",
                "waiver_id": "typing:src/app/old.py:1:assignment",
            }
        ],
    }


def test_new_any_blocks_when_setup_cfg_configures_mypy(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "setup.cfg").write_text("[mypy]\nstrict = True\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "any", "src/app/loose.py", "from typing import Any\n", "add Any")
    _checker_output(repo, "mypy", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["exit_code"] == 1
    assert payload["gates"] == [
        {"name": "typing", "status": "failed", "reason": "typing:src/app/loose.py:1:Any"}
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            {
                "kind": "escape",
                "disposition": "blocking",
                "file": "src/app/loose.py",
                "line": 1,
                "code": "Any",
                "waiver_id": "typing:src/app/loose.py:1:Any",
            }
        ],
    }


def test_new_type_ignore_stores_the_normalized_code(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "pyproject.toml").write_text("[tool.mypy]\npretty = false\n")
    path = _install(repo, "mypy")
    source = 'value: int = "no"  # type:ignore[arg-type]\n'
    commit_on_branch(repo, "ignore", "src/app/ignored.py", source, "add ignore")
    _checker_output(repo, "mypy", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            {
                "kind": "escape",
                "disposition": "blocking",
                "file": "src/app/ignored.py",
                "line": 1,
                "code": "type: ignore",
                "waiver_id": "typing:src/app/ignored.py:1:type: ignore",
            }
        ],
    }


def test_ts_ignore_inside_a_string_does_not_block(tmp_path: Path) -> None:
    repo = init_ts_repo(tmp_path / "repo")
    (repo / "tsconfig.json").write_text("{}\n")
    path = _install(repo, "tsc")
    source = (
        'const label = "@ts-ignore @ts-expect-error";\n'
        'const hidden = "as any";\n'
        "// @ts-ignore\n"
        "export const value = 1 as  any;\n"
        "// @ts-expect-error\n"
    )
    commit_on_branch(repo, "escape", "src/escaped.ts", source, "add escapes")
    _checker_output(repo, "tsc", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["exit_code"] == 1
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "typescript", "tool": "tsc", "outcome": "measured"}],
        "findings": [
            {
                "kind": "escape",
                "disposition": "blocking",
                "file": "src/escaped.ts",
                "line": 3,
                "code": "@ts-ignore",
                "waiver_id": "typing:src/escaped.ts:3:@ts-ignore",
            },
            {
                "kind": "escape",
                "disposition": "blocking",
                "file": "src/escaped.ts",
                "line": 4,
                "code": "as any",
                "waiver_id": "typing:src/escaped.ts:4:as any",
            },
            {
                "kind": "escape",
                "disposition": "blocking",
                "file": "src/escaped.ts",
                "line": 5,
                "code": "@ts-expect-error",
                "waiver_id": "typing:src/escaped.ts:5:@ts-expect-error",
            },
        ],
    }


def test_missing_root_tsconfig_leaves_typescript_not_run(tmp_path: Path) -> None:
    repo = init_ts_repo(tmp_path / "repo")

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=_path(repo))

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "no checker config"}
    ]
    assert payload["typing"] == {"absent": ["typescript"], "checkers": [], "findings": []}
    assert payload["tool_versions"] == {}


def test_a_measured_checker_keeps_its_exit_when_a_sibling_is_missing(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    (repo / "pyrightconfig.json").write_text("{}\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(repo, "mypy", "src/app/bad.py:1: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["exit_code"] == 1
    assert payload["gates"] == [
        {
            "name": "typing",
            "status": "failed",
            "reason": "typing:src/app/bad.py:1:assignment",
        }
    ]
    assert payload["tool_versions"] == {"mypy": "mypy 1.8.0"}
    assert "pyright" not in payload["tool_versions"]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {"language": "python", "tool": "mypy", "outcome": "measured"},
            {
                "language": "python",
                "tool": "pyright",
                "outcome": "unmeasured",
                "reason": "missing_executable",
            },
        ],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/app/bad.py",
                "line": 1,
                "code": "assignment",
                "tool": "mypy",
                "waiver_id": "typing:src/app/bad.py:1:assignment",
            }
        ],
    }


def test_mypy_exit_2_is_outside_measurement(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / ".mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    _checker_output(repo, "mypy", "src/app/bad.py:1: error: bad [assignment]\n", 2)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 4
    payload = _json(repo)
    assert payload["exit_code"] == 4
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "mypy exited 2"}
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {
                "language": "python",
                "tool": "mypy",
                "outcome": "unmeasured",
                "reason": "exit_outside_measurement",
            }
        ],
        "findings": [],
    }
    assert payload["tool_versions"] == {"mypy": "mypy 1.8.0"}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec format error")
@pytest.mark.parametrize(
    ("lang", "line"),
    [("en", "- mypy crashed: Exec format error\n"), ("pt-BR", "- mypy quebrou: Exec format error\n")],
)
def test_mypy_os_error_keeps_the_strerror(tmp_path: Path, lang: str, line: str) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    (repo / "fake-bin" / "mypy").write_bytes(b"\x00\x01not an executable\n")

    result = _bob(
        repo, "check", "--lang", lang, "--gates", "typing", "--base", "main", path=path, lang=lang
    )

    assert result.returncode == 4
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "mypy crashed: Exec format error"}
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {
                "language": "python",
                "tool": "mypy",
                "outcome": "unmeasured",
                "reason": "crashed",
                "detail": "Exec format error",
            }
        ],
        "findings": [],
    }
    assert line in (repo / ".bob" / "report.md").read_text()


def test_clean_mypy_exit_with_an_error_line_is_unparseable(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    _checker_output(repo, "mypy", "other/a.py:1: error: bad [assignment]\n", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 4
    payload = _json(repo)
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "mypy output was unparseable"}
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {
                "language": "python",
                "tool": "mypy",
                "outcome": "unmeasured",
                "reason": "unparseable_output",
            }
        ],
        "findings": [],
    }


def test_out_of_scope_error_on_a_failing_mypy_stays_a_measurement(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    _checker_output(repo, "mypy", "other/a.py:1: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [{"name": "typing", "status": "passed", "reason": None}]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [],
    }


def test_unreadable_setup_cfg_does_not_spawn_mypy(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "setup.cfg").write_text("[mypy\n")
    path = _install(repo, "mypy")
    _checker_output(repo, "mypy", "src/app/bad.py:1: error: bad [assignment]\n", 1)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 4
    payload = _json(repo)
    assert payload["exit_code"] == 4
    assert payload["gates"] == [
        {"name": "typing", "status": "not_run", "reason": "mypy output was unparseable"}
    ]
    assert payload["tool_versions"] == {}
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {
                "language": "python",
                "tool": "mypy",
                "outcome": "unmeasured",
                "reason": "unparseable_output",
            }
        ],
        "findings": [],
    }


def test_tsc_diagnostic_on_a_diff_line_exits_1(tmp_path: Path) -> None:
    repo = init_ts_repo(tmp_path / "repo")
    (repo / "tsconfig.json").write_text("{}\n")
    path = _install(repo, "tsc")
    commit_on_branch(repo, "bad", "src/bad.ts", "export const value: number = 1;\n", "add")
    _checker_output(
        repo,
        "tsc",
        "src/bad.ts(1,14): error TS2322: Type 'number' is not assignable.\n",
        2,
    )

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert (repo / "tsc-argv.txt").read_text().splitlines()[1:] == [
        "--noEmit",
        "--pretty",
        "false",
        "--incremental",
        "false",
        "-p",
        "tsconfig.json",
    ]
    assert payload["exit_code"] == 1
    assert payload["gates"] == [
        {"name": "typing", "status": "failed", "reason": "typing:src/bad.ts:1:TS2322"}
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "typescript", "tool": "tsc", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/bad.ts",
                "line": 1,
                "code": "TS2322",
                "tool": "tsc",
                "waiver_id": "typing:src/bad.ts:1:TS2322",
            }
        ],
    }


def test_a_clean_measurement_keeps_exit_0_when_a_sibling_is_missing(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    (repo / "pyrightconfig.json").write_text("{}\n")
    path = _install(repo, "mypy")
    _checker_output(repo, "mypy", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [{"name": "typing", "status": "passed", "reason": None}]
    assert payload["tool_versions"] == {"mypy": "mypy 1.8.0"}
    assert payload["typing"] == {
        "absent": [],
        "checkers": [
            {"language": "python", "tool": "mypy", "outcome": "measured"},
            {
                "language": "python",
                "tool": "pyright",
                "outcome": "unmeasured",
                "reason": "missing_executable",
            },
        ],
        "findings": [],
    }
    assert "No type findings." in (repo / ".bob" / "report.md").read_text()


def test_mypy_diagnostic_on_stderr_still_blocks(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(repo, "mypy", "", 1, stderr="src/app/bad.py:1: error: bad [assignment]\n")

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["gates"] == [
        {
            "name": "typing",
            "status": "failed",
            "reason": "typing:src/app/bad.py:1:assignment",
        }
    ]
    assert payload["typing"]["findings"] == [
        {
            "kind": "diagnostic",
            "disposition": "blocking",
            "file": "src/app/bad.py",
            "line": 1,
            "code": "assignment",
            "tool": "mypy",
            "waiver_id": "typing:src/app/bad.py:1:assignment",
        }
    ]


def test_sourceless_tsc_line_does_not_drop_a_source_diagnostic(tmp_path: Path) -> None:
    repo = init_ts_repo(tmp_path / "repo")
    (repo / "tsconfig.json").write_text("{}\n")
    path = _install(repo, "tsc")
    commit_on_branch(repo, "bad", "src/bad.ts", "export const value: number = 1;\n", "add")
    _checker_output(
        repo,
        "tsc",
        "error TS5058: The specified path does not exist.\n"
        "src/bad.ts(1,14): error TS2322: no\n",
        1,
    )

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["exit_code"] == 1
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "typescript", "tool": "tsc", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/bad.ts",
                "line": 1,
                "code": "TS2322",
                "tool": "tsc",
                "waiver_id": "typing:src/bad.ts:1:TS2322",
            }
        ],
    }


def test_pyright_diagnostic_on_a_diff_line_exits_1(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "pyrightconfig.json").write_text("{}\n")
    path = _install(repo, "pyright")
    commit_on_branch(repo, "bad", "src/app/bad.py", 'value: int = "no"\n', "add bad")
    _checker_output(
        repo,
        "pyright",
        "src/app/bad.py:1:1 - error: bad (reportGeneralTypeIssues)\n",
        1,
    )

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert (repo / "pyright-argv.txt").read_text().splitlines()[1:] == ["src"]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "pyright", "outcome": "measured"}],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/app/bad.py",
                "line": 1,
                "code": "reportGeneralTypeIssues",
                "tool": "pyright",
                "waiver_id": "typing:src/app/bad.py:1:reportGeneralTypeIssues",
            }
        ],
    }


def test_include_is_a_path_prefix_and_exclude_matches_any_segment(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "hidden", "src/tests/hidden.py", "x = 1\n", "add hidden")
    _checker_output(
        repo,
        "mypy",
        "src/tests/hidden.py:1: error: bad [assignment]\n"
        "src2/a.py:1: error: bad [assignment]\n",
        1,
    )

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    assert payload["exit_code"] == 0
    assert payload["gates"] == [{"name": "typing", "status": "passed", "reason": None}]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [],
    }


def test_heading_reads_utf8_and_classifies_the_stripped_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_bytes("  [tool.mypy]\né\n".encode())
    seen: list[object] = []
    real = Path.read_text

    def wrapped(self: Path, *args: object, **kwargs: object) -> str:
        if self == path:
            seen.append(kwargs.get("encoding", args[0] if args else None))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", wrapped)

    assert _heading(path, "[tool.mypy]") == "present"
    assert seen == ["utf-8"]
    assert _heading(path, "[tool.pyright]") == "absent"
    assert _heading(tmp_path, "[tool.mypy]") == "broken"
    broken = tmp_path / "broken.toml"
    broken.write_bytes(b"\xff")
    assert _heading(broken, "[tool.mypy]") == "broken"


def test_a_token_error_still_blocks_an_escape_on_the_diff_line(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "pyproject.toml").write_text("[tool.mypy]\npretty = false\n")
    path = _install(repo, "mypy")
    commit_on_main(repo, "src/app/broken.py", "old: Any = 1\n", "seed a line outside the diff")
    commit_on_branch(
        repo,
        "escape",
        "src/app/broken.py",
        "old: Any = 1\nvalue = 1\nlabel = \"Any\"\nfresh: Any = 2  # type: ignore[code]\n(\n",
        "leave the tokenizer short",
    )
    _checker_output(repo, "mypy", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [
            _escape("src/app/broken.py", 4, "Any"),
            _escape("src/app/broken.py", 4, "type: ignore"),
        ],
        "unscanned": [{"file": "src/app/broken.py", "reason": "tokenize_error"}],
    }


def test_template_text_hides_an_escape_and_a_hole_does_not(tmp_path: Path) -> None:
    repo = init_ts_repo(tmp_path / "repo")
    (repo / "tsconfig.json").write_text("{}\n")
    path = _install(repo, "tsc")
    source = (
        'const escaped = "say \\" as any";\n'
        "const hole = `pre ${1 as any} post`;\n"
        "const nested = `a ${`b ${1 as any}`} c`;\n"
        "const comment = `a ${\n"
        "  // @ts-ignore\n"
        "  1 as any\n"
        "} b`;\n"
        "const block = `a ${ /* @ts-expect-error */ 1} b`;\n"
        'const inner = `a ${"as any"} b`;\n'
        "const braces = `a ${{ value: 1 as any }} b`;\n"
        "const ignored = `as any @ts-ignore`;\n"
        "const open = `a ${1 as any`;\n"
    )
    commit_on_branch(repo, "escape", "src/escaped.ts", source, "add template escapes")
    _checker_output(repo, "tsc", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 1
    payload = _json(repo)
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "typescript", "tool": "tsc", "outcome": "measured"}],
        "findings": [
            _escape("src/escaped.ts", 2, "as any"),
            _escape("src/escaped.ts", 3, "as any"),
            _escape("src/escaped.ts", 5, "@ts-ignore"),
            _escape("src/escaped.ts", 6, "as any"),
            _escape("src/escaped.ts", 8, "@ts-expect-error"),
            _escape("src/escaped.ts", 10, "as any"),
            _escape("src/escaped.ts", 12, "as any"),
        ],
    }


def _escape(file: str, line: int, code: str) -> dict[str, object]:
    return {
        "kind": "escape",
        "disposition": "blocking",
        "file": file,
        "line": line,
        "code": code,
        "waiver_id": f"typing:{file}:{line}:{code}",
    }


def test_a_non_utf8_file_is_unscanned_and_warns(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "mypy.ini").write_text("[mypy]\n")
    path = _install(repo, "mypy")
    commit_on_branch(repo, "latin", "src/app/latin.py", "label = 'cafe'\n", "add label")
    (repo / "src" / "app" / "latin.py").write_bytes(b"label = 'caf\xe9'  # type: ignore\n")
    _checker_output(repo, "mypy", "", 0)

    result = _bob(repo, "check", "--gates", "typing", "--base", "main", path=path)

    assert result.returncode == 0
    payload = _json(repo)
    Draft202012Validator(SCHEMA).validate(payload)
    assert payload["gates"] == [
        {
            "name": "typing",
            "status": "warn",
            "reason": "1 changed file(s) not scanned for escapes: src/app/latin.py",
        }
    ]
    assert payload["typing"] == {
        "absent": [],
        "checkers": [{"language": "python", "tool": "mypy", "outcome": "measured"}],
        "findings": [],
        "unscanned": [{"file": "src/app/latin.py", "reason": "unreadable"}],
    }


def test_unscanned_reason_renders_in_portuguese() -> None:
    text = _unscanned_text(
        (Unscanned("src/a.py", "unreadable"), Unscanned("web/b.ts", "unreadable"))
    )

    assert render(text, "pt-BR") == (
        "2 arquivo(s) alterado(s) sem varredura de escapes: src/a.py, web/b.ts"
    )


def test_scanner_needs_the_suffix_and_the_configured_language() -> None:
    assert _scanner(".py", frozenset({"python"})) is _python_tokens
    assert _scanner(".ts", frozenset({"typescript"})) is _typescript_text
    assert _scanner(".ts", frozenset({"python"})) is None
    assert _scanner(".py", frozenset({"typescript"})) is None


def test_unscanned_files_come_sorted_by_path(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    for name in ("b.py", "a.py"):
        (tmp_path / "src" / name).write_bytes(b"x = 'caf\xe9'\n")

    escapes, unscanned = _scan_escapes(
        tmp_path,
        Config(),
        {"src/b.py": {1}, "src/a.py": {1}},
        frozenset({"python"}),
    )

    assert escapes == ()
    assert unscanned == (
        Unscanned("src/a.py", "unreadable"),
        Unscanned("src/b.py", "unreadable"),
    )


def _mypy_diagnostic(cwd: Path, line: str) -> Diagnostic:
    match = _CHECKERS[0].diagnostic.match(line)
    assert match is not None
    return parse_diagnostic(_CHECKERS[0], match, cwd)


def test_diagnostic_keys_a_backslash_path_by_its_repo_relative_posix_path(tmp_path: Path) -> None:
    found = _mypy_diagnostic(tmp_path, " .\\src\\app.py:7: error: bad  [arg-type]")

    assert found == Diagnostic(
        file="src/app.py", line=7, code=DiagnosticCode("arg-type"), tool="mypy"
    )


def test_diagnostic_outside_the_repo_keeps_the_raw_path_with_forward_slashes(
    tmp_path: Path,
) -> None:
    found = _mypy_diagnostic(tmp_path, "..\\lib\\other.py:2:5: error: bad  [misc]")

    assert found == Diagnostic(
        file="../lib/other.py", line=2, code=DiagnosticCode("misc"), tool="mypy"
    )
