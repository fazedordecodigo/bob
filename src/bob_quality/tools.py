"""Invoca as ferramentas pinadas (nunca copia o código delas)."""

from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bob_quality.messages import Text, msg


class ToolError(Exception):
    """Ferramenta pinada ausente ou falhou de forma inesperada."""


def clean_env(
    drop: Iterable[str] = (),
    extra: Mapping[str, str] | None = None,
    prefix: Path | None = None,
) -> dict[str, str]:
    """Copia `os.environ` sem PYTEST_* (nem `drop`), aplica `extra` e, com
    `prefix`, põe `prefix/node_modules/.bin` na frente do PATH.

    O pytest do usuário não pode vazar para os subprocessos das ferramentas.
    """
    dropped = frozenset(drop)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("PYTEST_") and key not in dropped
    }
    if extra is not None:
        env.update(extra)
    if prefix is not None:
        bindir = prefix / "node_modules" / ".bin"
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    return env


# Arquivos de comando do runner do GitHub Actions. A suíte do PR não pode
# gravar neles para mudar o ambiente ou os outputs dos passos seguintes.
_RUNNER_COMMAND_FILES = frozenset(
    {"GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY"}
)


# A suíte roda o código do projeto, nunca um mutante do bob. Herdar a marca do
# mutmut faria um mutante que dispara a suíte real disparar outra dentro dela.
_MUTMUT_MARK = "MUTANT_UNDER_TEST"


def suite_env(
    extra_drop: frozenset[str] = frozenset(),
    extra: Mapping[str, str] | None = None,
    prefix: Path | None = None,
) -> dict[str, str]:
    """Ambiente da suíte do projeto: o de `clean_env`, sem a marca do mutmut e sem os arquivos de comando do runner."""
    return clean_env(
        drop=_RUNNER_COMMAND_FILES | {_MUTMUT_MARK} | extra_drop, extra=extra, prefix=prefix
    )


def run_suite(
    args: Sequence[str],
    cwd: Path | None,
    env: dict[str, str],
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Roda a suíte num grupo de processos próprio e mata o grupo ao final.

    Um processo deixado pela suíte não sobrevive ao `bob check` para reescrever
    arquivos que os passos seguintes leem.
    """
    with subprocess.Popen(
        list(args),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        preexec_fn=_die_with_parent_hook(),
    ) as process:
        # No timeout, o TimeoutExpired original (com a saída parcial) sobe sem
        # esperar EOF nos pipes: um serviço que a suíte pôs em outra sessão pode
        # mantê-los abertos. O `with` fecha os pipes e só espera o filho direto.
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        finally:
            _kill_group(process.pid)
    return subprocess.CompletedProcess(list(args), process.returncode, stdout, stderr)


_PR_SET_PDEATHSIG = 1


def _die_with_parent_hook() -> Callable[[], None] | None:
    """No Linux, o filho morre junto se o bob morrer antes do `finally` (SIGKILL, timeout do mutmut)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        prctl = ctypes.CDLL(None).prctl
    except (OSError, AttributeError):
        return None
    sigkill = int(signal.SIGKILL)

    def hook() -> None:
        prctl(_PR_SET_PDEATHSIG, sigkill)

    return hook


_CAN_KILL_GROUP = hasattr(os, "killpg") and hasattr(signal, "SIGKILL")


def _kill_group(pgid: int) -> None:
    if not _CAN_KILL_GROUP:
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return


def spawn_clean(
    cwd: Path,
    args: Sequence[str],
    prefix: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = clean_env(prefix=prefix)
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=env,
    )


def tool_version(module: str, pattern: str) -> str:
    raw = _run([sys.executable, "-m", module, "--version"], cwd=None)
    match = re.search(pattern, raw)
    if not match:
        return raw.splitlines()[0].strip() if raw.strip() else "unknown"
    return match.group(1)


def run_lizard_csv(
    cwd: Path,
    include: list[str],
    exclude: list[str],
    language: str = "python",
) -> str:
    args = [sys.executable, "-m", "lizard", "--csv", "-l", language]
    for pattern in exclude:
        args.extend(["-x", f"{pattern}/*"])
    args.extend(include or ["."])
    return _run(args, cwd)


_LIZARD_FILES = (
    "import json, sys, lizard\n"
    "paths, exclude, languages = json.loads(sys.argv[1])\n"
    "print(json.dumps(list(lizard.get_all_source_files(paths, exclude, languages))))\n"
)


def lizard_source_files(
    cwd: Path,
    include: Sequence[str],
    exclude: Sequence[str],
    language: str = "python",
) -> list[str]:
    """Os arquivos que `run_lizard_csv` mediria, na mesma ordem, sem tokenizar nenhum."""
    patterns = [f"{pattern}/*" for pattern in exclude]
    selection = json.dumps([list(include) or ["."], patterns, [language]])
    raw = _run([sys.executable, "-c", _LIZARD_FILES, selection], cwd)
    try:
        listed = json.loads(raw)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return [str(item) for item in listed]


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TAIL_LIMIT = 400


@dataclass(frozen=True)
class SuiteRun:
    code: int
    tail: str = ""


def output_tail(stdout: str | None, stderr: str | None) -> str:
    """Resumo de uma linha do fim da saída. O stdout vem por último: o pytest termina nele."""
    blob = _ANSI.sub("", f"{stderr or ''}\n{stdout or ''}")
    compact = " ".join(line.strip() for line in blob.splitlines() if line.strip())
    if len(compact) > _TAIL_LIMIT:
        return "…" + compact[-_TAIL_LIMIT:]
    return compact


@dataclass(frozen=True)
class PythonStarted:
    pytest_code: int | None
    rc: Path
    tail: str = ""


def start_python_coverage(
    cwd: Path,
    include: Sequence[str],
    work: Path,
    coverage_file: Path | None,
) -> PythonStarted:
    if coverage_file is not None:
        return PythonStarted(pytest_code=None, rc=coverage_file)
    rc = _coverage_rc(work, include, cwd)
    # coverage apaga COVERAGE_PROCESS_START no processo medido. O conftest
    # do repo copia BOB_COVERAGE_RC para os subprocessos (a CLI sob teste).
    env = suite_env(extra={"BOB_COVERAGE_RC": str(rc)})
    pytest_run = run_suite(
        [sys.executable, "-m", "coverage", "run", "--rcfile", str(rc), "-m", "pytest"],
        cwd,
        env,
    )
    return PythonStarted(
        pytest_code=pytest_run.returncode,
        rc=rc,
        tail=output_tail(pytest_run.stdout, _without_coverage_warnings(pytest_run.stderr)),
    )


def _without_coverage_warnings(stderr: str | None) -> str:
    """O coverage avisa no stderr depois do pytest. O aviso tomaria o lugar do erro no resumo."""
    lines = (stderr or "").splitlines()
    return "\n".join(
        line
        for line in lines
        if "CoverageWarning" not in line and not line.lstrip().startswith("self._warn(")
    )


def export_coverage_json(cwd: Path, started: PythonStarted, dest: Path) -> None:
    _export_coverage(cwd, started, dest, "json")


def export_coverage_xml(cwd: Path, started: PythonStarted, dest: Path) -> None:
    _export_coverage(cwd, started, dest, "xml")


def _export_coverage(cwd: Path, started: PythonStarted, dest: Path, kind: str) -> None:
    if started.pytest_code is None:
        _run(
            [sys.executable, "-m", "coverage", kind, "-o", str(dest)],
            cwd,
            extra_env={"COVERAGE_FILE": str(started.rc)},
        )
        return
    _ensure_combined(cwd, started)
    _run(
        [sys.executable, "-m", "coverage", kind, "--rcfile", str(started.rc), "-o", str(dest)],
        cwd,
    )


def _ensure_combined(cwd: Path, started: PythonStarted) -> None:
    marker = started.rc.parent / ".coverage-combined"
    if marker.is_file():
        return
    _run([sys.executable, "-m", "coverage", "combine", "--rcfile", str(started.rc)], cwd)
    marker.write_text("")


def _coverage_rc(work: Path, include: Sequence[str], cwd: Path) -> Path:
    data_file = work / "coverage.data"
    rc = work / "coverage.rc"
    lines = ["[run]", "parallel = true", f"data_file = {data_file}", "source ="]
    for item in include or ["."]:
        path = Path(item)
        if not path.is_absolute():
            path = cwd / path
        lines.append(f"    {path.resolve()}")
    rc.write_text("\n".join(lines) + "\n")
    return rc


def _run(
    args: list[str],
    cwd: Path | None,
    extra_env: dict[str, str] | None = None,
) -> str:
    # Herda o ambiente sem filtrar PYTEST_*: daqui só saem lizard e os
    # comandos de exportação do coverage, que não rodam o pytest.
    env = None
    if extra_env is not None:
        env = {**os.environ, **extra_env}
    try:
        completed = subprocess.run(
            args,
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
    except FileNotFoundError as exc:
        raise ToolError(msg("tool.missing", tool=args[0])) from exc
    except subprocess.CalledProcessError as exc:
        failed = msg(
            "tool.failed",
            tool=_command_label(args),
            code=exc.returncode,
            detail=_failure_detail(exc.stderr or exc.stdout or ""),
        )
        raise ToolError(failed) from exc
    return completed.stdout + completed.stderr


_DETAIL_LIMIT = 400


def _command_label(args: Sequence[str]) -> str:
    """`python -m coverage json ...` vira `coverage json`; o resto cita o executável."""
    if len(args) >= 3 and args[1] == "-m":
        head = [args[2]]
        rest = args[3:]
    else:
        head = [Path(args[0]).name]
        rest = args[1:]
    if rest and not rest[0].startswith("-"):
        head.append(rest[0])
    return " ".join(head)


def _failure_detail(output: str) -> Text:
    compact = " ".join(output.split())
    if not compact:
        return msg("tool.no_output")
    if len(compact) > _DETAIL_LIMIT:
        return "…" + compact[-_DETAIL_LIMIT:]
    return compact
