"""Fronteira com o subprocesso das ferramentas pinadas."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from bob_quality.tools import (
    PythonStarted,
    ToolError,
    _coverage_rc,
    _ensure_combined,
    _run,
    clean_env,
)
from helpers import in_both


def test_missing_executable_names_the_tool(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope")

    with pytest.raises(ToolError) as caught:
        _run([missing], cwd=None)

    assert in_both(caught.value) == (f"missing tool: {missing}", f"ferramenta ausente: {missing}")


def test_failure_prefers_stderr_over_stdout() -> None:
    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", "print('out'); raise SystemExit('err')"], cwd=None)

    assert str(caught.value) == "err\n"


def test_failure_without_stderr_keeps_stdout() -> None:
    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", "print('out'); raise SystemExit(3)"], cwd=None)

    assert str(caught.value) == "out\n"


def test_silent_failure_names_the_command_and_exit_status() -> None:
    args = [sys.executable, "-c", "raise SystemExit(3)"]

    with pytest.raises(ToolError) as caught:
        _run(args, cwd=None)

    assert str(caught.value) == f"Command '{args}' returned non-zero exit status 3."


def test_success_runs_in_cwd_with_the_extra_env_and_joins_both_streams(tmp_path: Path) -> None:
    script = "import os, sys; print(os.getcwd()); print(os.environ['BOB_PROBE'], file=sys.stderr)"

    out = _run([sys.executable, "-c", script], tmp_path, extra_env={"BOB_PROBE": "seen"})

    assert out == f"{tmp_path.resolve()}\nseen\n"


def test_combine_marker_is_named_and_written_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc = tmp_path / "coverage.rc"
    rc.write_text("x\n")
    started = PythonStarted(0, rc)
    calls: list[tuple[object, ...]] = []

    def record(args: list[str], cwd: Path | None, extra_env: dict[str, str] | None = None) -> str:
        calls.append((args, cwd, extra_env))
        return ""

    monkeypatch.setattr("bob_quality.tools._run", record)

    _ensure_combined(tmp_path, started)
    _ensure_combined(tmp_path, started)

    marker = tmp_path / ".coverage-combined"
    assert marker.read_text() == ""
    assert calls == [
        (
            [sys.executable, "-m", "coverage", "combine", "--rcfile", str(rc)],
            tmp_path,
            None,
        )
    ]


def test_empty_include_uses_the_working_directory(tmp_path: Path) -> None:
    rc = _coverage_rc(tmp_path, [], tmp_path)

    text = rc.read_text()

    assert rc.name == "coverage.rc"
    assert "data_file = " + str(tmp_path / "coverage.data") in text
    assert "    " + str(tmp_path.resolve()) in text
    assert "XX" not in text


def test_clean_env_drops_pytest_vars_and_the_given_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    monkeypatch.setenv("MUTANT_UNDER_TEST", "m")
    monkeypatch.setenv("KEEP_ME", "1")

    env = clean_env(drop={"MUTANT_UNDER_TEST"}, extra={"BOB_SKIP_MUTMUT_DOGFOOD": "1"})

    assert not [key for key in env if key.startswith("PYTEST_")]
    assert "MUTANT_UNDER_TEST" not in env
    assert env["KEEP_ME"] == "1"
    assert env["BOB_SKIP_MUTMUT_DOGFOOD"] == "1"
    assert os.environ["MUTANT_UNDER_TEST"] == "m"


def test_clean_env_extra_overrides_and_prefix_leads_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NODE_PATH", "stale")
    monkeypatch.setenv("PATH", "/usr/bin")

    env = clean_env(extra={"NODE_PATH": "fresh"}, prefix=tmp_path)

    assert env["NODE_PATH"] == "fresh"
    assert env["PATH"] == str(tmp_path / "node_modules" / ".bin") + os.pathsep + "/usr/bin"
    assert clean_env()["PATH"] == "/usr/bin"
