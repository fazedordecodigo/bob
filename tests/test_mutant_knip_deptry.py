from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from bob_quality.adapters.deptry import (
    DeptryCapture,
    DeptryRun,
    DeptryViolation,
    parse_deptry_json,
    run_deptry,
)
from bob_quality.adapters.knip import (
    KnipCapture,
    KnipDocument,
    KnipFile,
    KnipHit,
    KnipParseError,
    knip_command,
    parse_knip_report,
    run_knip,
)
from bob_quality.adapters.runner import ProcessExit, ProcessFault
from bob_quality.messages import msg, render
from bob_quality.npm_tools import npm_prefix
from bob_quality.tools import ToolError

_ONE = json.dumps(
    {"issues": [{"file": "src/app.ts", "unlisted": [{"name": "left-pad", "line": 4, "col": 1}]}]}
)
_ONE_FILES = (KnipFile("src/app.ts", {"unlisted": (KnipHit("left-pad", 4),)}),)
_VALID = {
    "error": {"code": "DEP001"},
    "module": "requests",
    "location": {"file": "src/app.py", "line": 3},
}


def test_run_deptry_passes_the_version_argv_cwd_and_timeout(tmp_path: Path) -> None:
    calls: list[tuple[list[str], Path, int]] = []
    outputs: list[tuple[str, str]] = []

    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        calls.append((list(args), cwd, timeout))
        if args[-1] == "--version":
            return ProcessExit(0, "deptry 0.25.1\n", "")
        output = Path(args[args.index("--json-output") + 1])
        outputs.append((output.name, output.parent.name))
        output.write_text("[]")
        return ProcessExit(0, "", "")

    capture = run_deptry(tmp_path, ("src",), 17, runner)

    assert calls[0] == ([sys.executable, "-m", "deptry", "--version"], tmp_path, 17)
    assert calls[1][1:] == (tmp_path, 17)
    assert outputs[0][0] == "deptry.json"
    assert outputs[0][1].startswith("bob-deptry-")
    assert capture == DeptryCapture(0, True, DeptryRun("0.25.1", ()), "")


def test_run_deptry_reads_unknown_when_the_banner_has_no_digits(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        if args[-1] == "--version":
            return ProcessExit(0, "deptry\n", "preview")
        Path(args[args.index("--json-output") + 1]).write_text("[]")
        return ProcessExit(1, "", "")

    capture = run_deptry(tmp_path, ("src",), 17, runner)

    assert capture == DeptryCapture(1, True, DeptryRun("unknown", ()), "")


def test_run_deptry_reads_the_version_from_stderr(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        if args[-1] == "--version":
            return ProcessExit(0, "", "deptry 0.25.1\n")
        Path(args[args.index("--json-output") + 1]).write_text("[]")
        return ProcessExit(0, "", "")

    capture = run_deptry(tmp_path, ("src",), 17, runner)

    assert capture.document is not None
    assert capture.document.version == "0.25.1"


def test_run_deptry_reads_unknown_when_the_version_probe_fails(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit | ProcessFault:
        if args[-1] == "--version":
            return ProcessFault("down")
        Path(args[args.index("--json-output") + 1]).write_text("[]")
        return ProcessExit(0, "", "")

    capture = run_deptry(tmp_path, ("src",), 17, runner)

    assert capture == DeptryCapture(0, True, DeptryRun("unknown", ()), "")


def test_parse_deptry_json_keeps_a_bool_line_out_of_the_violation() -> None:
    raw = json.dumps(
        [
            {
                "error": {"code": "DEP001"},
                "module": "requests",
                "location": {"file": "src/app.py", "line": True},
            },
            {
                "error": {"code": "DEP003"},
                "module": "pkg_resources",
                "location": {"file": "src/app.py", "line": 8},
            },
        ]
    )

    assert parse_deptry_json(raw) == (
        DeptryViolation("DEP001", "requests", "src/app.py", None),
        DeptryViolation("DEP003", "pkg_resources", "src/app.py", 8),
    )


def test_parse_deptry_json_rejects_a_partial_violation() -> None:
    assert parse_deptry_json(json.dumps([_VALID])) == (
        DeptryViolation("DEP001", "requests", "src/app.py", 3),
    )
    assert parse_deptry_json(json.dumps([{**_VALID, "location": "src/app.py"}])) is None
    assert parse_deptry_json(json.dumps([{**_VALID, "error": "DEP001"}])) is None
    assert parse_deptry_json(json.dumps([{**_VALID, "error": {"code": 1}}])) is None
    assert parse_deptry_json(json.dumps([{**_VALID, "module": 1}])) is None


def _issue(**keys: object) -> str:
    return json.dumps({"issues": [{"file": "src/app.ts", **keys}]})


def test_parse_knip_report_reads_an_empty_and_a_single_issue_list() -> None:
    assert parse_knip_report('{"issues": []}') == ()
    assert parse_knip_report(_ONE) == _ONE_FILES


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        '{"issues": {}}',
        '{"issues": [1]}',
        '{"issues": [{"file": 3}]}',
        _issue(unlisted={"name": "left-pad"}),
        _issue(unlisted=["left-pad"]),
        _issue(unlisted=[{"name": 1, "line": 4}]),
        _issue(unlisted=[{"name": "left-pad", "line": True}]),
        _issue(unlisted=[{"name": "left-pad", "line": 0}]),
        _issue(unlisted=[{"name": "left-pad", "line": 1.5}]),
        _issue(unlisted=[{"name": "left-pad", "line": "4"}]),
        _issue(unlisted=[[{"name": "nested", "line": 1}]]),
        _issue(unlisted=[{"name": "left-pad", "namespace": 1}]),
        _issue(duplicates=[{"name": "twin", "line": 2}]),
        _issue(duplicates=[[{"name": 1}]]),
        _issue(cycles=["src/app.ts"]),
        _issue(exports=[{"name": "orphan"}]),
        _issue(nsTypes=[{"name": "Mode", "line": None}]),
    ],
)
def test_parse_knip_report_rejects_a_broken_document(raw: str) -> None:
    with pytest.raises(KnipParseError):
        parse_knip_report(raw)


def test_parse_knip_report_skips_file_and_owners() -> None:
    raw = _issue(owners=[{"name": "@team"}], unlisted=[])

    assert parse_knip_report(raw) == (KnipFile("src/app.ts", {"unlisted": ()}),)


def test_parse_knip_report_keeps_a_missing_or_null_line_out_of_the_hit() -> None:
    raw = _issue(
        unlisted=[
            {"name": "left-pad", "col": 2},
            {"name": "pkg", "line": None},
            {"name": "after", "line": 4, "col": 8},
        ]
    )

    assert parse_knip_report(raw) == (
        KnipFile(
            "src/app.ts",
            {"unlisted": (KnipHit("left-pad", None), KnipHit("pkg", None), KnipHit("after", 4))},
        ),
    )


def test_parse_knip_report_flattens_duplicates_and_cycles() -> None:
    raw = _issue(
        duplicates=[[{"name": "a", "line": 1}, {"name": "b", "line": 2}], []],
        cycles=[[{"name": "src/b.ts"}]],
    )

    assert parse_knip_report(raw) == (
        KnipFile(
            "src/app.ts",
            {
                "duplicates": (KnipHit("a", 1), KnipHit("b", 2)),
                "cycles": (KnipHit("src/b.ts", None),),
            },
        ),
    )


def test_parse_knip_report_keeps_the_namespace_and_drops_an_empty_one() -> None:
    raw = _issue(
        enumMembers=[
            {"name": "Red", "namespace": "Colors", "line": 8},
            {"name": "Blue", "namespace": "", "line": 9},
            {"name": "Green", "namespace": None, "line": 10},
        ]
    )

    assert parse_knip_report(raw)[0].by_type["enumMembers"] == (
        KnipHit("Red", 8, "Colors"),
        KnipHit("Blue", 9),
        KnipHit("Green", 10),
    )


def test_knip_command_asks_for_the_json_reporter_without_progress(tmp_path: Path) -> None:
    assert knip_command(tmp_path) == [
        "npx",
        "--no-install",
        "--prefix",
        str(tmp_path),
        "knip",
        "--reporter",
        "json",
        "--no-progress",
    ]


def test_run_knip_passes_the_argv_cwd_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = npm_prefix()
    calls: list[tuple[list[str], Path, int]] = []
    versions: list[tuple[Path, str]] = []

    def version(found: Path, package: str) -> str:
        versions.append((found, package))
        return "6.41.0"

    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        calls.append((list(args), cwd, timeout))
        return ProcessExit(1, _ONE, "")

    monkeypatch.setattr("bob_quality.adapters.knip.installed_npm_version", version)

    capture = run_knip(tmp_path, 17, runner, include=("src",), exclude=())

    assert versions == [(prefix, "knip")]
    assert calls == [(knip_command(prefix), tmp_path, 17)]
    assert capture == KnipCapture(1, True, KnipDocument("6.41.0", _ONE_FILES), "")


def test_run_knip_reads_unknown_when_the_version_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_prefix: Path, package: str) -> str:
        raise ToolError(msg("npm.unreadable_version", package=package))

    monkeypatch.setattr("bob_quality.adapters.knip.installed_npm_version", broken)

    capture = run_knip(
        tmp_path, 17, lambda *_: ProcessExit(0, _ONE, ""), include=("src",), exclude=()
    )

    assert capture == KnipCapture(0, True, KnipDocument("unknown", _ONE_FILES), "")


def test_run_knip_reports_a_process_fault(tmp_path: Path) -> None:
    capture = run_knip(
        tmp_path, 17, lambda *_: ProcessFault("knip missing"), include=("src",), exclude=()
    )

    assert capture == KnipCapture(None, False, None, "knip missing")


def test_run_knip_reports_unparseable_json(tmp_path: Path) -> None:
    capture = run_knip(
        tmp_path, 17, lambda *_: ProcessExit(2, "not-json", ""), include=("src",), exclude=()
    )

    assert capture == KnipCapture(2, False, None, msg("supply.knip_json"))
    assert render(capture.detail, "en") == "knip did not write parseable JSON"


def test_run_knip_reports_a_document_the_parser_rejects(tmp_path: Path) -> None:
    raw = _issue(unlisted=[{"name": "left-pad", "line": 0}])

    capture = run_knip(
        tmp_path, 17, lambda *_: ProcessExit(1, raw, ""), include=("src",), exclude=()
    )

    assert capture == KnipCapture(1, False, None, msg("supply.knip_json"))


def test_run_knip_returns_the_first_tool_error_arg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = msg("npm.manifest_missing")

    def missing() -> None:
        raise ToolError(message, "extra")

    monkeypatch.setattr("bob_quality.adapters.knip.npm_prefix", missing)

    capture = run_knip(tmp_path, 17, _unused_runner, include=("src",), exclude=())

    assert capture == KnipCapture(None, False, None, message)
    assert render(capture.detail, "en") == (
        "plugin package.json (bob-quality-tools) not found; c8 and vitest are pinned in it"
    )


def test_run_knip_stringifies_a_tool_error_without_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing() -> None:
        raise ToolError()

    monkeypatch.setattr("bob_quality.adapters.knip.npm_prefix", missing)

    capture = run_knip(tmp_path, 17, _unused_runner, include=("src",), exclude=())

    assert capture == KnipCapture(None, False, None, "")


def _unused_runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
    raise AssertionError((args, cwd, timeout))
