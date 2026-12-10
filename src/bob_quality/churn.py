from __future__ import annotations

import posixpath
import re
import subprocess
from collections.abc import Iterator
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
_HEADER = re.compile(r"\x01([0-9a-f]{40}) (\d+) ((?:[0-9a-f]{40} ?)*)\x01")
# Orçamento de caracteres de caminho por comando, abaixo do limite de linha
# de comando do Windows (32767).
_PATHSPEC_BUDGET = 8000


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
        return _batched_counts(cwd, commit, since, until, paths)
    except _GitFailed:
        return None
    except _Diverged:
        return _per_file_counts(cwd, commit, since, until, paths)


class _GitFailed(Exception):
    pass


class _Diverged(Exception):
    pass


class _Commit(NamedTuple):
    stamp: int
    parents: tuple[str, ...]
    touched: frozenset[str]


def _batched_counts(
    cwd: Path, commit: str, since: str, until: str, paths: tuple[str, ...]
) -> dict[str, int]:
    commits = _window_commits(cwd, commit, since, paths)
    sides = _merge_sides(cwd, commits, paths)
    limit = _timestamp(until)
    return {path: _walk_count(commit, commits, sides, path, limit) for path in paths}


def _walk_count(
    tip: str,
    commits: Mapping[str, _Commit],
    sides: Mapping[str, tuple[frozenset[str], ...]],
    path: str,
    limit: int,
) -> int:
    pending = [tip]
    seen: set[str] = set()
    total = 0
    while pending:
        sha = pending.pop()
        if sha in seen or sha not in commits:
            continue
        seen.add(sha)
        shown, followed = _step(commits[sha], sides.get(sha, ()), path)
        if shown and commits[sha].stamp <= limit:
            total += 1
        pending.extend(followed)
    return total


def _step(
    item: _Commit, sides: tuple[frozenset[str], ...], path: str
) -> tuple[bool, tuple[str, ...]]:
    # Simplificação padrão de `git log -- <path>`: num merge, segue só o
    # primeiro pai TREESAME para o caminho. Sem pai TREESAME, segue todos e
    # o merge aparece.
    if len(item.parents) < 2:
        return path in item.touched, item.parents
    same = [path not in side for side in sides]
    if True in same:
        return False, (item.parents[same.index(True)],)
    return True, item.parents


def _window_commits(
    cwd: Path, commit: str, since: str, paths: tuple[str, ...]
) -> dict[str, _Commit]:
    # O walk sem simplificação (--full-history --sparse) lista todo commit da
    # janela com pais e caminhos tocados. O --until fica fora, porque o walk
    # por caminho também atravessa commits depois do fim da janela.
    merged: dict[str, _Commit] = {}
    for index, chunk in enumerate(_chunks(paths)):
        parsed = _parse_window(_run(cwd, _window_argv(commit, since, chunk)), chunk)
        if index and parsed.keys() != merged.keys():
            raise _Diverged()
        for sha, item in parsed.items():
            known = merged.get(sha, item)
            merged[sha] = item._replace(touched=item.touched | known.touched)
    return merged


def _window_argv(commit: str, since: str, chunk: tuple[str, ...]) -> tuple[str, ...]:
    return _GIT + (
        "log",
        "--no-notes",
        "--no-color",
        "--no-renames",
        "--no-relative",
        "--root",
        "--full-history",
        "--sparse",
        "--name-only",
        "-z",
        "--format=%x01%H %ct %P%x01",
        f"--since={since}",
        commit,
        "--",
        *chunk,
    )


def _parse_window(stdout: bytes, chunk: tuple[str, ...]) -> dict[str, _Commit]:
    commits: dict[str, _Commit] = {}
    for header, names in _records(stdout):
        parents = tuple(header.group(3).split())
        if names and len(parents) > 1:
            raise _Diverged()
        commits[header.group(1)] = _Commit(
            int(header.group(2)), parents, _touched(names, chunk)
        )
    return commits


def _records(stdout: bytes) -> list[tuple[re.Match[str], list[str]]]:
    records: list[tuple[re.Match[str], list[str]]] = []
    for token in _tokens(stdout):
        header = _HEADER.fullmatch(token)
        if header is not None:
            records.append((header, []))
        elif records:
            # Com -z, o git separa o cabeçalho do primeiro nome com um \n.
            records[-1][1].append(token.removeprefix("\n"))
        else:
            raise _Diverged()
    return records


def _merge_sides(
    cwd: Path, commits: Mapping[str, _Commit], paths: tuple[str, ...]
) -> dict[str, tuple[frozenset[str], ...]]:
    # Um diff-tree lê todos os pares (merge, pai) e diz, por pai, quais
    # caminhos diferem do merge.
    pairs = [
        (sha, parent)
        for sha, item in commits.items()
        if len(item.parents) > 1
        for parent in item.parents
    ]
    sides: dict[tuple[str, str], frozenset[str]] = dict.fromkeys(pairs, frozenset())
    feed = "".join(f"{sha} {parent}\n" for sha, parent in pairs).encode()
    for chunk in _chunks(paths) if pairs else ():
        stdout = _run(cwd, _sides_argv(chunk), feed)
        for pair, touched in zip(pairs, _parse_sides(stdout, pairs, chunk)):
            sides[pair] |= touched
    merged: dict[str, list[frozenset[str]]] = {}
    for (sha, _), touched in sides.items():
        merged.setdefault(sha, []).append(touched)
    return {sha: tuple(found) for sha, found in merged.items()}


def _sides_argv(chunk: tuple[str, ...]) -> tuple[str, ...]:
    return _GIT + (
        "diff-tree",
        "--stdin",
        "--always",
        "--no-color",
        "--no-renames",
        "--no-relative",
        "-r",
        "--name-only",
        "-z",
        "--",
        *chunk,
    )


def _parse_sides(
    stdout: bytes, pairs: list[tuple[str, str]], chunk: tuple[str, ...]
) -> list[frozenset[str]]:
    groups: list[list[str]] = []
    for token in _tokens(stdout):
        if len(groups) < len(pairs) and token == pairs[len(groups)][0]:
            groups.append([])
        elif groups:
            groups[-1].append(token)
        else:
            raise _Diverged()
    if len(groups) != len(pairs):
        raise _Diverged()
    return [_touched(names, chunk) for names in groups]


def _touched(names: list[str], chunk: tuple[str, ...]) -> frozenset[str]:
    found: set[str] = set()
    for name in names:
        owners = {path for path in chunk if name == path or name.startswith(path + "/")}
        if not owners:
            raise _Diverged()
        found |= owners
    return frozenset(found)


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


def _tokens(stdout: bytes) -> Iterator[str]:
    for raw in stdout.split(b"\0"):
        if raw:
            yield raw.decode("utf-8", "replace")


def _chunks(paths: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    chunk: list[str] = []
    size = 0
    for path in paths:
        if chunk and size + len(path) > _PATHSPEC_BUDGET:
            yield tuple(chunk)
            chunk, size = [], 0
        chunk.append(path)
        size += len(path) + 1
    if chunk:
        yield tuple(chunk)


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


def _run(cwd: Path, argv: tuple[str, ...], feed: bytes | None = None) -> bytes:
    try:
        completed = subprocess.run(argv, cwd=cwd, capture_output=True, input=feed)
    except OSError as exc:
        raise _GitFailed() from exc
    if completed.returncode != 0:
        raise _GitFailed()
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
