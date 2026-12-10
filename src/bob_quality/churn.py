from __future__ import annotations

import os
import posixpath
import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Mapping, NamedTuple, Protocol, Sequence

__all__ = (
    "ChurnSection",
    "ChurnMeasured",
    "ChurnUnavailable",
    "ChurnWindow",
    "FileChurn",
    "Hotspot",
    "MetricView",
    "measure_churn",
)

# --literal-pathspecs impede que um caractere de glob no caminho do diff
# amplie a listagem.
_GIT = ("git", "--literal-pathspecs")
_CI_LINE = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) ([+-]\d{4})")
_COMMIT_LINE = re.compile(r"[0-9a-f]{40}")


class MetricView(Protocol):
    changed: bool
    file: str
    name: str
    start_line: int
    cc: int


@dataclass(frozen=True)
class ChurnWindow:
    days: int
    ends_on: date


@dataclass(frozen=True)
class FileChurn:
    path: str
    commits: int
    relative: float | None


@dataclass(frozen=True)
class Hotspot:
    file: str
    function: str
    start_line: int
    cc: int
    commits: int

    @property
    def hotspot(self) -> int:
        return self.commits * self.cc


@dataclass(frozen=True)
class ChurnMeasured:
    window: ChurnWindow
    files: tuple[FileChurn, ...]
    hotspots: tuple[Hotspot, ...]

    def __post_init__(self) -> None:
        paths = [item.path for item in self.files]
        if paths != sorted(paths) or len(set(paths)) != len(paths):
            raise ValueError("files")
        counts = {item.path: item.commits for item in self.files}
        ordered = tuple(
            sorted(
                self.hotspots,
                key=lambda row: (-row.hotspot, row.file, row.function, row.start_line),
            )
        )
        if self.hotspots != ordered:
            raise ValueError("hotspots")
        for row in self.hotspots:
            if counts.get(row.file) != row.commits:
                raise ValueError("hotspots")

    def file_count(self) -> int:
        return len(self.files)

    def module_names(self) -> tuple[str, ...]:
        return tuple(sorted({posixpath.dirname(item.path) or "." for item in self.files}))

    def module_count(self) -> int:
        return len(self.module_names())


@dataclass(frozen=True)
class ChurnUnavailable:
    pass


ChurnSection = ChurnMeasured | ChurnUnavailable


def measure_churn(
    cwd: Path,
    commit: str,
    window_days: int,
    changed_lines: Mapping[str, set[int]],
    include: tuple[str, ...],
    metrics: Sequence[MetricView],
) -> ChurnSection:
    paths = _included_paths(changed_lines, include)
    dated = _git_stdout(cwd, _date_argv(commit))
    if dated is None:
        return ChurnUnavailable()
    parsed = _commit_date(dated)
    if parsed is None:
        return ChurnUnavailable()
    ends_on, offset = parsed
    start = ends_on - timedelta(days=window_days - 1)
    since = f"{start.isoformat()} 00:00:00 {offset}"
    # O walker inclui o segundo exato de --until, então o fim do dia é
    # 23:59:59 e não a meia-noite seguinte.
    until = f"{ends_on.isoformat()} 23:59:59 {offset}"
    counts = _path_counts(cwd, commit, since, until, paths)
    if counts is None:
        return ChurnUnavailable()
    counted = [
        FileChurn(path, counts[path], _relative(cwd, path, changed_lines[path]))
        for path in paths
    ]
    return ChurnMeasured(
        ChurnWindow(window_days, ends_on),
        tuple(counted),
        _hotspots(tuple(counted), metrics),
    )


def _date_argv(commit: str) -> tuple[str, ...]:
    return _GIT + ("log", "-1", "--no-notes", "--format=%ci", commit)


def _file_log_argv(commit: str, since: str, until: str, path: str) -> tuple[str, ...]:
    return _GIT + (
        "log",
        "--no-notes",
        "--format=%H",
        f"--since={since}",
        f"--until={until}",
        commit,
        "--",
        path,
    )


def _path_counts(
    cwd: Path, commit: str, since: str, until: str, paths: tuple[str, ...]
) -> dict[str, int] | None:
    try:
        commits = _window_commits(cwd, commit, since, paths)
    except _Diverged:
        return _per_file_counts(cwd, commit, since, until, paths)
    limit = _timestamp(until)
    return {path: _walk_count(commit, commits, path, limit) for path in paths}


class _Diverged(Exception):
    pass


class _Commit(NamedTuple):
    stamp: int
    parents: tuple[str, ...]
    sides: tuple[frozenset[str], ...]


def _walk_count(
    tip: str, commits: Mapping[str, _Commit], path: str, limit: int
) -> int:
    # O for percorre a lista enquanto ela cresce. Cada commit expande uma vez,
    # então o walk termina, e o total não depende da ordem da visita.
    order = [tip]
    seen: set[str] = set()
    total = 0
    for sha in order:
        if sha in seen or sha not in commits:
            continue
        seen.add(sha)
        item = commits[sha]
        shown, followed = _step(item, path)
        total += shown and item.stamp <= limit
        order.extend(followed)
    return total


def _step(item: _Commit, path: str) -> tuple[bool, tuple[str, ...]]:
    # Simplificação padrão de `git log -- <path>`: segue só o primeiro pai
    # TREESAME para o caminho, e o commit não aparece. Sem pai TREESAME, o
    # commit aparece e o walk segue todos os pais. Um commit raiz tem um lado
    # só, contra a árvore vazia, e nenhum pai.
    same = [path not in side for side in item.sides]
    if True in same:
        index = same.index(True)
        return False, item.parents[index : index + 1]
    return True, item.parents


def _window_commits(
    cwd: Path, commit: str, since: str, paths: tuple[str, ...]
) -> dict[str, _Commit]:
    # Um log sem pathspec lista os commits da janela com seus pais, e um
    # diff-tree lê todos os pares (commit, pai) e diz quais caminhos mudam em
    # cada lado. O --until fica fora, porque o walk por caminho também
    # atravessa commits depois do fim da janela.
    listed = [
        line.split()
        for line in _run(cwd, _window_argv(commit, since)).decode().splitlines()
    ]
    feeds = [_feed(sha, parents) for sha, _, *parents in listed]
    feed = [line for lines in feeds for line in lines]
    sides = iter(_parse_sides(_run(cwd, _sides_argv(paths), feed), feed, paths))
    return {
        sha: _Commit(int(stamp), tuple(parents), tuple(next(sides) for _ in lines))
        for (sha, stamp, *parents), lines in zip(listed, feeds)
    }


def _feed(sha: str, parents: list[str]) -> list[str]:
    # Um commit raiz entra sozinho, e o --root compara com a árvore vazia.
    return [f"{sha} {parent}" for parent in parents] or [sha]


def _window_argv(commit: str, since: str) -> tuple[str, ...]:
    return _GIT + ("log", "--format=%H %ct %P", f"--since={since}", commit, "--")


def _sides_argv(paths: tuple[str, ...]) -> tuple[str, ...]:
    return _GIT + (
        "diff-tree",
        "--stdin",
        "--always",
        "--root",
        "--no-renames",
        "-r",
        "--name-only",
        "-z",
        "--",
        *paths,
    )


def _parse_sides(
    stdout: bytes, feed: list[str], paths: tuple[str, ...]
) -> list[frozenset[str]]:
    # Com --always, cada linha da entrada abre um grupo com o sha do commit,
    # mesmo sem caminho alterado.
    heads = [line.partition(" ")[0] for line in feed]
    groups: list[set[str]] = []
    for name in os.fsdecode(stdout).split("\0")[:-1]:
        if len(groups) < len(heads) and name == heads[len(groups)]:
            groups.append(set())
        elif groups:
            groups[-1].add(name)
        else:
            raise _Diverged()
    if len(groups) != len(heads) or not set().union(*groups) <= set(paths):
        raise _Diverged()
    return [frozenset(group) for group in groups]


def _per_file_counts(
    cwd: Path, commit: str, since: str, until: str, paths: tuple[str, ...]
) -> dict[str, int] | None:
    counts: dict[str, int] = {}
    for path in paths:
        logged = _git_stdout(cwd, _file_log_argv(commit, since, until, path))
        if logged is None:
            return None
        counts[path] = _commit_count(logged)
    return counts


def _timestamp(moment: str) -> int:
    return int(datetime.strptime(moment, "%Y-%m-%d %H:%M:%S %z").timestamp())


def _included_paths(
    changed_lines: Mapping[str, set[int]], include: tuple[str, ...]
) -> tuple[str, ...]:
    roots = tuple(PurePosixPath(entry) for entry in include)
    chosen = [path for path in changed_lines if _matches(path, roots)]
    return tuple(sorted(chosen))


def _matches(path: str, roots: tuple[PurePosixPath, ...]) -> bool:
    key = PurePosixPath(path)
    if key.is_absolute():
        return False
    for root in roots:
        if key == root or root in key.parents:
            return True
    return False


def _commit_date(stdout: str) -> tuple[date, str] | None:
    found = [
        match
        for line in stdout.splitlines()
        if (match := _CI_LINE.fullmatch(line)) is not None
    ]
    if len(found) != 1:
        return None
    match = found[0]
    day, clock, offset = match.group(1), match.group(2), match.group(3)
    try:
        datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return date.fromisoformat(day), offset


def _commit_count(stdout: str) -> int:
    return sum(1 for line in stdout.splitlines() if _COMMIT_LINE.fullmatch(line))


def _relative(cwd: Path, path: str, changed: set[int]) -> float | None:
    try:
        text = (cwd / path).read_bytes().decode()
    except (OSError, UnicodeError):
        return None
    size = len(text.splitlines())
    if size == 0:
        return None
    return len(changed) / size


def _hotspots(
    files: tuple[FileChurn, ...], metrics: Sequence[MetricView]
) -> tuple[Hotspot, ...]:
    counts = {item.path: item.commits for item in files}
    seen: set[tuple[str, str, int]] = set()
    rows: list[Hotspot] = []
    for metric in metrics:
        if not metric.changed or metric.file not in counts:
            continue
        key = (metric.file, metric.name, metric.start_line)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            Hotspot(
                file=metric.file,
                function=metric.name,
                start_line=metric.start_line,
                cc=metric.cc,
                commits=counts[metric.file],
            )
        )
    rows.sort(key=lambda row: (-row.hotspot, row.file, row.function, row.start_line))
    return tuple(rows)


def _run(cwd: Path, argv: tuple[str, ...], feed: list[str] | None = None) -> bytes:
    # Qualquer falha do caminho em lote, inclusive uma linha de comando longa
    # demais, cai no log por arquivo, que decide se o churn fica indisponível.
    stdin = None if feed is None else "".join(f"{line}\n" for line in feed).encode()
    try:
        completed = subprocess.run(argv, cwd=cwd, capture_output=True, input=stdin)
    except OSError as exc:
        raise _Diverged() from exc
    if completed.returncode != 0:
        raise _Diverged()
    return completed.stdout


def _git_stdout(cwd: Path, argv: tuple[str, ...]) -> str | None:
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout
