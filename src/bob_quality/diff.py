"""Escopo de diff: `git diff <base>...HEAD` → arquivos e linhas alteradas."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

FULL_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_NO_NEWLINE = chr(92)
_PATHSPEC_MODES = ("GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")
# Folga abaixo do limite de 32 767 caracteres da linha de comando do Windows.
_PATHSPEC_BUDGET = 16_000
_LOCAL_DIFF = (
    "diff",
    "--unified=0",
    "--inter-hunk-context=0",
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "HEAD",
)
_DIFF_HEADER_RE = re.compile(r"^diff --git .*$", re.MULTILINE)
_PATCH_PATH_RE = re.compile(r'(?:---|\+\+\+) "?[ab]/')
_C_ESCAPE_RE = re.compile(rb"\\([0-7]{3}|.)", re.DOTALL)
_C_ESCAPES = {
    b"a": b"\a",
    b"b": b"\b",
    b"t": b"\t",
    b"n": b"\n",
    b"v": b"\v",
    b"f": b"\f",
    b"r": b"\r",
}


class DiffHunk(NamedTuple):
    old: range
    new: range

    @property
    def new_lines(self) -> range:
        return self.new or range(self.new.start, self.new.start + 1)


class GitError(Exception):
    """Falha ao ler o git do repositório alvo."""


def current_commit(cwd: Path) -> str:
    return _git(cwd, "rev-parse", "HEAD").strip()


def changed_lines(cwd: Path, base: str) -> dict[str, set[int]]:
    """Linhas do lado novo por arquivo relativo ao root."""
    patch = _git(cwd, "diff", "--unified=0", f"{base}...HEAD")
    return parse_unified_diff(patch)


class ChangedLines(set[int]):
    """Linhas do lado novo de um arquivo. `anchors` são as que só marcam uma remoção do commit."""

    anchors: frozenset[int] = frozenset()


@dataclass
class _Hunk:
    old: int
    removed: int
    new: int
    added: int
    old_text: list[str] = field(default_factory=list)
    new_text: list[str] = field(default_factory=list)
    old_lacks_newline: bool = False

    def take(self, line: str) -> None:
        if line.startswith("+"):
            self.new_text.append(line[1:])
        elif line.startswith("-"):
            self.old_text.append(line[1:])
        elif line.startswith(_NO_NEWLINE):
            self.old_lacks_newline |= not self.new_text


def worktree_lines(cwd: Path, lines: dict[str, set[int]]) -> dict[str, set[int]]:
    """Leva as linhas do diff de HEAD para a árvore de trabalho, que é onde o gate mede.

    Uma linha fora dos hunks locais só se move. Uma linha que um hunk local substitui vale o
    bloco novo inteiro, a não ser que seja a última do arquivo e só tenha ganhado a quebra
    final. Uma linha apagada localmente sai do escopo, a não ser que marque uma remoção do
    commit: aí a âncora vai para a linha anterior que sobrou.
    """
    names = _git_raw(cwd, "diff", "--name-only", "-z", "--no-renames", "HEAD").split(b"\0")
    edited = sorted({os.fsdecode(name) for name in names} & lines.keys())
    local = _local_hunks(cwd, edited)
    projected = dict(lines)
    for file in edited:
        projected[file] = _shift(lines[file], local.get(file, []))
    return projected


def _local_hunks(cwd: Path, files: list[str]) -> dict[str, list[_Hunk]]:
    hunks: dict[str, list[_Hunk]] = {}
    for batch in _pathspec_batches(files):
        patch = _git_raw(cwd, *_LOCAL_DIFF, "--", *batch)
        hunks.update(_parse_local_patch(os.fsdecode(patch)))
    return hunks


def _pathspec_batches(files: list[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    size = _PATHSPEC_BUDGET
    for file in files:
        size += len(file) + 1
        if size > _PATHSPEC_BUDGET:
            batches.append([])
            size = len(file) + 1
        batches[-1].append(file)
    return batches


def _parse_local_patch(patch: str) -> dict[str, list[_Hunk]]:
    """Os hunks de cada arquivo, pelo `--- a/` ou `+++ b/` do cabeçalho, antes do primeiro `@@`."""
    files: dict[str, list[_Hunk]] = {}
    for section in _DIFF_HEADER_RE.split(patch):
        head, _, body = section.partition("\n@@")
        hunks = _parse_hunks("@@" + body)
        for line in head.split("\n"):
            if _PATCH_PATH_RE.match(line):
                files[_patch_path(line[4:])] = hunks
    return files


def _parse_hunks(patch: str) -> list[_Hunk]:
    hunks: list[_Hunk] = []
    for line in patch.split("\n"):
        if match := FULL_HUNK_RE.match(line):
            old, old_count, new, new_count = (int(group or "1") for group in match.groups())
            hunks.append(_Hunk(old, old_count, new, new_count))
        elif hunks:
            hunks[-1].take(line)
    return hunks


def _patch_path(raw: str) -> str:
    """O caminho sem o prefixo, sem as aspas do git e sem o tab que ele põe quando há espaço."""
    raw = raw.removesuffix("\t")
    if raw.startswith('"'):
        raw = os.fsdecode(_C_ESCAPE_RE.sub(_unescape, os.fsencode(raw[1:-1])))
    return raw[2:]


def _unescape(match: re.Match[bytes]) -> bytes:
    code = match.group(1)
    return bytes([int(code, 8)]) if len(code) == 3 else _C_ESCAPES.get(code, code)


def _gained_newline(index: int, hunk: _Hunk) -> bool:
    """A última linha de HEAD, sem quebra final, que segue com o mesmo texto na mesma posição."""
    return (
        hunk.old_lacks_newline
        and index == len(hunk.old_text) - 1
        and hunk.new_text[index : index + 1] == hunk.old_text[index:]
    )


def _git_raw(cwd: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if key not in _PATHSPEC_MODES}
    try:
        return subprocess.run(
            ["git", "--literal-pathspecs", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            env=env,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GitError(str(exc)) from exc


def _shift(touched: set[int], hunks: list[_Hunk]) -> set[int]:
    anchors = getattr(touched, "anchors", frozenset())
    moved: set[int] = set()
    for line in touched:
        moved.update(_shift_line(line, hunks, line in anchors))
    return moved


def _shift_line(line: int, hunks: list[_Hunk], anchor: bool) -> set[int]:
    delta = 0
    for hunk in hunks:
        if line < hunk.old + (hunk.removed == 0):
            break
        if line < hunk.old + hunk.removed:
            return _replaced(line - hunk.old, hunk, anchor)
        delta += hunk.added - hunk.removed
    return {line + delta}


def _replaced(index: int, hunk: _Hunk, anchor: bool) -> set[int]:
    if _gained_newline(index, hunk):
        return {hunk.new + index}
    if hunk.added:
        return set(range(hunk.new, hunk.new + hunk.added))
    return {max(hunk.new, 1)} if anchor else set()


def parse_unified_diff(patch: str) -> dict[str, set[int]]:
    files: dict[str, set[int]] = {}
    for file, hunks in parse_diff_hunks(patch).items():
        touched = ChangedLines(line for hunk in hunks for line in hunk.new_lines)
        touched.anchors = frozenset(hunk.new.start for hunk in hunks if not hunk.new)
        files[file] = touched
    return files


def parse_diff_hunks(patch: str) -> dict[str, list[DiffHunk]]:
    files: dict[str, list[DiffHunk]] = {}
    current: str | None = None
    for line in patch.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                current = None
                continue
            if target.startswith("b/"):
                target = target[2:]
            current = target
            continue
        if current is None:
            continue
        match = FULL_HUNK_RE.match(line)
        if not match:
            continue
        old_start, old_count, new_start, new_count = match.groups()
        old = range(int(old_start), int(old_start) + int(old_count or "1"))
        anchor = int(new_start)
        new = range(anchor, anchor + int(new_count or "1"))
        files.setdefault(current, []).append(DiffHunk(old, new))
    return files


def function_is_changed(file: str, start: int, end: int, lines: dict[str, set[int]]) -> bool:
    touched = lines.get(file)
    if not touched:
        return False
    return any(start <= line <= end for line in touched)


def line_is_changed(file: str, line: int, changed: Mapping[str, Set[int]]) -> bool:
    return line in changed.get(file, ())


def path_is_excluded(relative: Path, exclude: tuple[str, ...]) -> bool:
    text = relative.as_posix()
    for item in exclude:
        pattern = item.strip("/")
        if text == pattern or text.startswith(pattern + "/"):
            return True
        if pattern in relative.parts:
            return True
    return False


def normalize_include_root(path: Path) -> Path:
    anchor = Path(path.anchor)
    prefix = Path("/") if path.anchor == "//" else anchor
    for part in path.relative_to(anchor).parts:
        if part == "..":
            # Resolve only the symlink being popped, not aliases left in the path.
            prefix = (prefix.resolve() if prefix.is_symlink() else prefix).parent
        else:
            prefix /= part
    return prefix


def as_diff_path(cwd: Path, raw: str) -> str | None:
    if raw == "":
        return None
    path = Path(raw)
    if ".." in path.parts:
        return None
    root = cwd.resolve()
    if path.is_absolute():
        candidate = path
    else:
        candidate = root / path
    try:
        relative = candidate.resolve().relative_to(root)
    except ValueError:
        return None
    return relative.as_posix()


def _git(cwd: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GitError(str(exc)) from exc
    return completed.stdout
