"""Invoca as ferramentas pinadas (nunca copia o código delas)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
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
    env = clean_env(extra={"BOB_COVERAGE_RC": str(rc)})
    pytest_run = subprocess.run(
        [sys.executable, "-m", "coverage", "run", "--rcfile", str(rc), "-m", "pytest"],
        cwd=cwd,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=env,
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
