"""Fronteira com o subprocesso das ferramentas pinadas."""

from __future__ import annotations

import os
import subprocess
import signal
import sys
import time
from pathlib import Path

import pytest

from bob_quality.tools import (
    PythonStarted,
    ToolError,
    _command_label,
    _coverage_rc,
    _ensure_combined,
    _failure_detail,
    _run,
    clean_env,
    output_tail,
    run_suite,
    start_python_coverage,
    suite_env,
)
from bob_quality import tools
from helpers import in_both, suite_runner


def test_missing_executable_names_the_tool(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope")

    with pytest.raises(ToolError) as caught:
        _run([missing], cwd=None)

    assert in_both(caught.value) == (f"missing tool: {missing}", f"ferramenta ausente: {missing}")


def test_failure_names_the_tool_and_exit_code_and_prefers_stderr() -> None:
    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", "print('out'); raise SystemExit('err')"], cwd=None)

    tool = Path(sys.executable).name
    assert in_both(caught.value) == (
        f"{tool} exited 1: err",
        f"{tool} saiu com código 1: err",
    )


def test_failure_without_stderr_keeps_stdout() -> None:
    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", "print('out'); raise SystemExit(3)"], cwd=None)

    assert in_both(caught.value)[0] == f"{Path(sys.executable).name} exited 3: out"


def test_silent_failure_still_names_the_command_and_exit_code() -> None:
    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", "raise SystemExit(3)"], cwd=None)

    tool = Path(sys.executable).name
    assert in_both(caught.value) == (
        f"{tool} exited 3: no output",
        f"{tool} saiu com código 3: sem saída",
    )


def test_python_module_failure_names_the_module_and_subcommand(tmp_path: Path) -> None:
    rc = tmp_path / "missing.rc"

    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-m", "coverage", "json", "--rcfile", str(rc)], cwd=tmp_path)

    assert in_both(caught.value)[0].startswith("coverage json exited ")


def test_long_failure_output_keeps_only_the_tail() -> None:
    script = "import sys; sys.stderr.write('x' * 1000 + ' END'); raise SystemExit(2)"

    with pytest.raises(ToolError) as caught:
        _run([sys.executable, "-c", script], cwd=None)

    detail = in_both(caught.value)[0].split(": ", 1)[1]
    assert detail.startswith("…")
    assert detail.endswith(" END")
    assert len(detail) == 401


@pytest.mark.parametrize(
    ("args", "label"),
    [
        (["/usr/bin/python3", "-m", "lizard"], "lizard"),
        (["/usr/bin/python3", "-m", "lizard", "--csv", "src"], "lizard"),
        (["/usr/bin/python3", "-m", "coverage", "combine", "--rcfile", "x"], "coverage combine"),
        (["/opt/bin/git", "ls-files", "-z"], "git ls-files"),
        (["/opt/bin/tool", "--version"], "tool"),
        (["tool"], "tool"),
    ],
)
def test_command_label_names_the_tool_and_its_subcommand(args: list[str], label: str) -> None:
    assert _command_label(args) == label


def test_failure_detail_keeps_output_up_to_the_limit_whole() -> None:
    assert _failure_detail("a  b\n" + "x" * 396) == "a b " + "x" * 396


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


def test_output_tail_keeps_the_end_of_stdout_on_one_line() -> None:
    stdout = "\x1b[31mF\x1b[0m [100%]\r\n\nFAILED tests/test_a.py::test_a - assert 1 == 2\n1 failed in 0.01s\n"

    assert output_tail(stdout, "warning\n") == (
        "warning F [100%] FAILED tests/test_a.py::test_a - assert 1 == 2 1 failed in 0.01s"
    )
    assert output_tail(None, None) == ""


def test_output_tail_truncates_from_the_start() -> None:
    tail = output_tail("x" * 1000 + " end", "")

    assert tail.startswith("…")
    assert tail.endswith(" end")
    assert len(tail) == 401


def test_output_tail_keeps_a_tail_of_exactly_the_limit() -> None:
    assert output_tail("x" * 400, "") == "x" * 400


def test_python_coverage_keeps_the_pytest_tail_without_coverage_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = (
        "ERROR: usage: pytest --no-such-flag\n"
        "  inifile: None\n"
        "/venv/coverage/inorout.py:1: CoverageWarning: No data was collected.\n"
        '  self._warn("No data was collected.", slug="no-data-collected")\n'
    )

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 4, stdout="", stderr=stderr)

    monkeypatch.setattr(tools, "run_suite", suite_runner(fake_run))

    started = start_python_coverage(tmp_path, ["src"], tmp_path, None)

    assert started.pytest_code == 4
    assert started.tail == "ERROR: usage: pytest --no-such-flag inifile: None"


def test_python_coverage_tail_without_stderr_is_the_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="1 failed in 0.01s\n", stderr=None)

    monkeypatch.setattr(tools, "run_suite", suite_runner(fake_run))

    assert start_python_coverage(tmp_path, ["src"], tmp_path, None).tail == "1 failed in 0.01s"


def test_suite_env_drops_the_runner_command_files(monkeypatch: pytest.MonkeyPatch) -> None:
    command_files = ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY")
    for name in command_files:
        monkeypatch.setenv(name, f"/tmp/{name}")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "fazedordecodigo/bob")
    monkeypatch.setenv("KEEP_ME", "yes")
    # Mantém o valor que o mutmut deixou, para o trampolim seguir no mesmo mutante.
    monkeypatch.setenv("MUTANT_UNDER_TEST", os.environ.get("MUTANT_UNDER_TEST", ""))

    env = suite_env(frozenset({"GITHUB_REPOSITORY"}))

    assert not set(command_files) & set(env)
    assert "GITHUB_REPOSITORY" not in env
    assert "MUTANT_UNDER_TEST" not in env
    assert not any(key.startswith("PYTEST_") for key in env)
    assert env["KEEP_ME"] == "yes"


def test_suite_env_puts_the_prefix_bin_first_and_applies_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")

    env = suite_env(extra={"NODE_PATH": "fresh"}, prefix=tmp_path)

    assert env["PATH"] == str(tmp_path / "node_modules" / ".bin") + os.pathsep + "/usr/bin"
    assert env["NODE_PATH"] == "fresh"


def _alive(pid: int) -> bool:
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except (FileNotFoundError, ProcessLookupError):
        # O processo pode sumir entre abrir e ler o arquivo (ESRCH).
        return False
    return "\nState:\tZ" not in status


def test_run_suite_runs_in_cwd_and_returns_its_args(tmp_path: Path) -> None:
    args = [sys.executable, "-c", "import os; print(os.getcwd())"]

    completed = run_suite(args, tmp_path, dict(os.environ), timeout=30)

    assert completed.args == args
    assert Path(completed.stdout.strip()).resolve() == tmp_path.resolve()


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="precisa de /proc")
def test_run_suite_never_hands_bob_stdin_to_the_suite() -> None:
    read_end, write_end = os.pipe()
    saved = os.dup(0)
    os.dup2(read_end, 0)
    try:
        completed = run_suite(
            [sys.executable, "-c", "import os; print(os.readlink('/proc/self/fd/0'))"],
            None,
            dict(os.environ),
            timeout=30,
        )
    finally:
        os.dup2(saved, 0)
        for fd in (saved, read_end, write_end):
            os.close(fd)

    assert completed.stdout == "/dev/null\n"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG é do Linux")
def test_run_suite_child_is_marked_to_die_with_bob() -> None:
    script = (
        "import ctypes\n"
        "sig = ctypes.c_int(0)\n"
        "ctypes.CDLL(None).prctl(2, ctypes.byref(sig))\n"
        "print(sig.value)\n"
    )

    completed = run_suite([sys.executable, "-c", script], None, dict(os.environ), timeout=30)

    assert completed.stdout == f"{int(signal.SIGKILL)}\n"


def test_run_suite_timeout_kills_the_suite(tmp_path: Path) -> None:
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        run_suite([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, dict(os.environ), timeout=0.5)

    assert time.monotonic() - started < 30


def test_run_suite_timeout_does_not_wait_for_a_service_holding_its_pipes(tmp_path: Path) -> None:
    pid_file = tmp_path / "service.pid"
    script = (
        "import subprocess, sys, time\n"
        "service = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
        " start_new_session=True)\n"
        f"open({str(pid_file)!r}, 'w').write(str(service.pid))\n"
        "print('parcial', flush=True)\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired) as caught:
            run_suite([sys.executable, "-c", script], tmp_path, dict(os.environ), timeout=2)
        elapsed = time.monotonic() - started
    finally:
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass

    assert elapsed < 30
    assert caught.value.timeout == 2
    assert caught.value.output == b"parcial\n"


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="precisa de /proc")
def test_run_suite_kills_processes_left_behind_by_the_suite(tmp_path: Path) -> None:
    pid_file = tmp_path / "orphan.pid"
    script = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
        " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "print('done')\n"
    )

    completed = run_suite([sys.executable, "-c", script], tmp_path, dict(os.environ), timeout=30)

    assert completed.returncode == 0
    assert completed.stdout == "done\n"
    orphan = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while _alive(orphan) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(orphan)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG é do Linux")
def test_run_suite_child_dies_when_bob_is_killed(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    child = f"import time; open({str(pid_file)!r}, 'w').write('ok'); time.sleep(60)"
    script = (
        "import os, sys\n"
        "from bob_quality.tools import run_suite\n"
        f"run_suite([sys.executable, '-c', {child!r}], None, dict(os.environ))\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", script])
    try:
        deadline = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.exists()
        children = Path(f"/proc/{parent.pid}/task/{parent.pid}/children").read_text().split()
        assert len(children) == 1
        grandchild = int(children[0])
    finally:
        parent.kill()
        parent.wait()

    deadline = time.monotonic() + 5
    while _alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(grandchild)
