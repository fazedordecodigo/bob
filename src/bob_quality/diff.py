"""Escopo de diff: `git diff <base>...HEAD` → arquivos e linhas alteradas."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from bob_quality.messages import msg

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


class DiffHunk(NamedTuple):
    old: range
    new: range

    @property
    def new_lines(self) -> range:
        return self.new or range(self.new.start, self.new.start + 1)


class GitError(Exception):
    """Falha ao ler o git do repositório alvo."""


def current_commit(cwd: Path) -> str:
    return git_text(cwd, "rev-parse", "HEAD").strip()


def is_option_like(revision: str) -> bool:
    """Uma revisão que começa com `-` seria lida pelo git como opção."""
    return revision.startswith("-")


def verify_base(cwd: Path, base: str) -> str:
    """O commit que `base` nomeia, resolvido antes de entrar no argv de outro git.

    `base` é resolvido sozinho e só o objeto encontrado é descascado: um `^{commit}`
    colado em `:/<padrão>` entraria no padrão da busca.
    """
    if is_option_like(base):
        raise GitError(msg("git.base_option", base=base))
    try:
        found = _rev_parse(cwd, base)
        return _rev_parse(cwd, f"{found}^{{commit}}")
    except GitError as exc:
        raise GitError(msg("git.base_not_commit", base=base)) from exc


def _rev_parse(cwd: Path, revision: str) -> str:
    return git_text(cwd, "rev-parse", "--verify", "--quiet", "--end-of-options", revision).strip()


class WorktreeDiff(dict[str, set[int]]):
    """Linhas alteradas na árvore de trabalho (commits + staged + unstaged + untracked)."""


_UNTRACKED_SKIP = frozenset({".bob", "mutants"})


def merge_base(cwd: Path, base: str) -> str:
    """Merge-base entre `base` (validado como commit) e HEAD."""
    commit = verify_base(cwd, base)
    return git_text(cwd, "merge-base", "--end-of-options", commit, "HEAD").strip()


def changed_lines(cwd: Path, base: str) -> dict[str, set[int]]:
    """Linhas do lado novo por arquivo relativo ao root."""
    commit = verify_base(cwd, base)
    return parse_unified_diff(unified_diff(cwd, f"{commit}...HEAD"))


def working_changed_lines(cwd: Path, base: str) -> WorktreeDiff:
    """Linhas alteradas entre o merge-base com `base` e a árvore de trabalho."""
    ancestor = merge_base(cwd, base)
    return WorktreeDiff(parse_unified_diff(working_unified_diff(cwd, ancestor)))


def working_unified_diff(cwd: Path, ancestor: str) -> str:
    """Diff de `ancestor` até a árvore de trabalho, com arquivos untracked via índice temporário."""
    untracked = _untracked_files(cwd)
    relative_flag = "--relative" if _in_subdirectory(cwd) else "--no-relative"
    if not untracked:
        return os.fsdecode(_diff_raw(cwd, literal_git_env(), ancestor, relative_flag))
    index_path = _git_index_path(cwd)
    with tempfile.TemporaryDirectory(prefix="bob-index-") as tmp:
        temp_index = Path(tmp) / "index"
        if index_path is not None and index_path.is_file():
            shutil.copy2(index_path, temp_index)
        env = {**literal_git_env(), "GIT_INDEX_FILE": str(temp_index)}
        for batch in _pathspec_batches(untracked):
            _git_raw_with_env(cwd, env, "add", "--sparse", "-N", "--", *batch)
        return os.fsdecode(_diff_raw(cwd, env, ancestor, relative_flag, "-M"))


def _in_subdirectory(cwd: Path) -> bool:
    return bool(os.fsdecode(_git_raw(cwd, "rev-parse", "--show-prefix")).strip())


def _diff_raw(
    cwd: Path,
    env: Mapping[str, str],
    ancestor: str,
    relative_flag: str,
    *extra: str,
) -> bytes:
    return _git_raw_with_env(
        cwd,
        env,
        "-c",
        "core.quotePath=false",
        "diff",
        *extra,
        "--unified=0",
        "--text",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        relative_flag,
        "--dst-prefix=b/",
        "--end-of-options",
        ancestor,
    )


def _git_index_path(cwd: Path) -> Path | None:
    raw = _git_raw(cwd, "rev-parse", "--git-path", "index")
    text = os.fsdecode(raw).strip()
    if not text:
        return None
    path = Path(text)
    return path if path.is_absolute() else cwd / path


def _untracked_files(cwd: Path) -> list[str]:
    raw = _git_raw(cwd, "ls-files", "--others", "--exclude-standard", "-z")
    found: list[str] = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        rel = os.fsdecode(entry)
        if _skip_untracked(rel):
            continue
        if _text_line_count(cwd / rel) > 0:
            found.append(rel)
    return found


def _skip_untracked(rel: str) -> bool:
    parts = Path(rel).parts
    return not parts or parts[0] in _UNTRACKED_SKIP


def _text_line_count(path: Path) -> int:
    try:
        if path.is_symlink() or not path.is_file():
            return 0
        data = path.read_bytes()
    except OSError:
        return 0
    if b"\x00" in data[:8192]:
        return 0
    return len(data.splitlines())


def unified_diff(cwd: Path, revisions: str) -> str:
    """`git diff --unified=0` com saída fixa: texto, sem cor, sem driver externo e sem aspas."""
    patch = _git_raw(
        cwd,
        "-c",
        "core.quotePath=false",
        "diff",
        "--unified=0",
        "--text",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--no-relative",
        "--dst-prefix=b/",
        "--end-of-options",
        revisions,
    )
    return os.fsdecode(patch)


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
        raw = unquote_c_path(raw)
    return raw[2:]


def _gained_newline(index: int, hunk: _Hunk) -> bool:
    """A última linha de HEAD, sem quebra final, que segue com o mesmo texto na mesma posição."""
    return (
        hunk.old_lacks_newline
        and index == len(hunk.old_text) - 1
        and hunk.new_text[index : index + 1] == hunk.old_text[index:]
    )


def git_literal(cwd: Path, *args: str) -> str:
    """`git --literal-pathspecs`: um glob no caminho não amplia a seleção."""
    return os.fsdecode(_git_raw(cwd, *args))


def literal_git_env() -> dict[str, str]:
    """O ambiente sem as variáveis que mudam o modo das pathspecs."""
    return {key: value for key, value in os.environ.items() if key not in _PATHSPEC_MODES}


def _git_raw(cwd: Path, *args: str) -> bytes:
    return _git_raw_with_env(cwd, literal_git_env(), *args)


def _git_raw_with_env(cwd: Path, env: Mapping[str, str], *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "--literal-pathspecs", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            env=env,
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise _command_failed(args, exc) from exc
    except OSError as exc:
        raise GitError(msg("tool.missing", tool="git")) from exc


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
    """Hunks por arquivo, lidos pela estrutura do diff.

    O alvo vem do primeiro `+++ ` depois de `diff --git`, antes do primeiro `@@`. Depois dele,
    toda linha de conteúdo começa com ` `, `-`, `+` ou `\\`, então nunca vira cabeçalho nem
    abre um hunk.
    """
    files: dict[str, list[DiffHunk]] = {}
    current: str | None = None
    lines = iter(patch.split("\n"))
    for line in lines:
        if line.startswith("diff --git "):
            current = _file_target(lines)
        elif (match := FULL_HUNK_RE.match(line)) and current is not None:
            counts = (int(group or "1") for group in match.groups())
            old_start, old_count, new_start, new_count = counts
            old = range(old_start, old_start + old_count)
            new = range(new_start, new_start + new_count)
            files.setdefault(current, []).append(DiffHunk(old, new))
    return files


def _file_target(lines: Iterator[str]) -> str | None:
    for line in lines:
        if line.startswith("+++ "):
            return _target_path(line[4:])
    return None


def _target_path(raw: str) -> str | None:
    target = raw.removesuffix("\t")
    if target.startswith('"'):
        target = unquote_c_path(target)
    if target == "/dev/null":
        return None
    return target.removeprefix("b/")


_C_ESCAPES = {b"a": 7, b"b": 8, b"t": 9, b"n": 10, b"v": 11, b"f": 12, b"r": 13}
_C_ESCAPE_RE = re.compile(rb"\\([0-7]{3}|.)", re.DOTALL)


def unquote_c_path(quoted: str) -> str:
    """Desfaz o quoting C do Git (`"caf\\303\\251.py"` → `café.py`)."""
    return os.fsdecode(_C_ESCAPE_RE.sub(_c_escape, os.fsencode(quoted[1:-1])))


def _c_escape(match: re.Match[bytes]) -> bytes:
    token = match.group(1)
    if len(token) == 3:
        return bytes([int(token, 8)])
    return bytes([_C_ESCAPES.get(token, token[0])])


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
    if ".." in Path(raw).parts:
        return None
    relative = _resolved_relative(cwd, raw)
    if relative is None:
        return None
    return relative.as_posix()


def repo_relative(cwd: Path, raw: str) -> str | None:
    """Caminho POSIX relativo ao repo, ou None fora do repo e na raiz."""
    relative = _resolved_relative(cwd, raw)
    if relative is None or not relative.parts:
        return None
    return relative.as_posix()


def _resolved_relative(cwd: Path, raw: str) -> Path | None:
    root = cwd.resolve()
    try:
        return (root / raw).resolve().relative_to(root)
    except (ValueError, OSError, RuntimeError):
        return None


def git_text(cwd: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise _command_failed(args, exc) from exc
    except OSError as exc:
        raise GitError(msg("tool.missing", tool="git")) from exc
    return completed.stdout


def _command_failed(args: tuple[str, ...], exc: subprocess.CalledProcessError) -> GitError:
    """O stderr do git (`fatal: ...`) é o motivo; o `str(exc)` só traz o argv e o exit."""
    output = exc.stderr or exc.stdout or ""
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    detail = output.strip() or str(exc)
    return GitError(
        msg(
            "git.command_failed",
            command=args[0],
            detail=msg("git.exit_detail", detail=detail, code=exc.returncode),
        )
    )
