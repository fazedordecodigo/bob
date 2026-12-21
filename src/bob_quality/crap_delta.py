"""CRAP na base para funções alteradas: lê blobs do merge-base e mede CC com lizard."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from bob_quality.adapters.class_scope import FunctionScope, SourceScopes, class_scopes
from bob_quality.adapters.lizard import LizardParseError, parse_lizard_csv
from bob_quality.crap import calculate_crap
from bob_quality.diff import GitError, git_literal, git_text, verify_base
from bob_quality.models import CyclomaticFunction, FunctionMetric
from bob_quality.tools import ToolError, run_lizard_csv

_Identity = tuple[str, FunctionScope, str]


def base_crap_by_function(
    cwd: Path,
    base: str,
    metrics: Sequence[FunctionMetric],
) -> dict[FunctionMetric, float]:
    """CRAP estimado na base para cada função alterada que já existia no merge-base."""
    changed = [item for item in metrics if item.changed]
    if not changed:
        return {}
    try:
        commit = verify_base(cwd, base)
        ancestor = git_text(cwd, "merge-base", "--end-of-options", commit, "HEAD").strip()
    except GitError:
        return {}
    by_lang = _files_by_lang(changed)
    base_cc = _measure_base_cc(cwd, ancestor, by_lang, _renamed_paths(cwd, ancestor))
    return _base_crap_map(cwd, by_lang, metrics, base_cc)


def _renamed_paths(cwd: Path, ancestor: str) -> dict[str, str]:
    try:
        raw = git_literal(
            cwd, "diff", "--find-renames", "--diff-filter=R", "--name-status",
            "-z", "--no-relative", ancestor, "HEAD", "--",
        )
    except GitError:
        return {}
    fields = raw.split("\0")
    return dict(zip(fields[2::3], fields[1::3]))


def _files_by_lang(changed: Sequence[FunctionMetric]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for item in changed:
        files = grouped.setdefault(item.lang, [])
        if item.file not in files:
            files.append(item.file)
    return grouped


def _measure_base_cc(
    cwd: Path,
    ancestor: str,
    by_lang: dict[str, list[str]],
    renamed: dict[str, str],
) -> dict[_Identity, int]:
    found: dict[_Identity, int] = {}
    with tempfile.TemporaryDirectory(prefix="bob-crap-base-") as tmp:
        stage = Path(tmp)
        for lang, files in by_lang.items():
            written = _stage_blobs(cwd, ancestor, stage, files, renamed)
            if not written:
                continue
            scopes = class_scopes(stage, written, lang)
            found.update(_unique_cc(stage, _lizard_on_stage(stage, written, lang), scopes))
    return found


def _stage_blobs(
    cwd: Path, rev: str, stage: Path, files: Sequence[str], renamed: dict[str, str]
) -> list[str]:
    written: list[str] = []
    for rel in files:
        if Path(rel).is_absolute() or ".." in Path(rel).parts:
            continue
        blob = _git_blob(cwd, rev, renamed.get(rel, rel))
        if blob is None:
            continue
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
        written.append(rel)
    return written


def _git_blob(cwd: Path, rev: str, rel: str) -> bytes | None:
    try:
        completed = subprocess.run(
            ["git", "show", f"{rev}:{rel}"],
            cwd=cwd,
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def _lizard_on_stage(stage: Path, files: list[str], lang: str) -> list[CyclomaticFunction]:
    try:
        raw = run_lizard_csv(stage, files, [], language=lang)
        return parse_lizard_csv(raw)
    except (ToolError, OSError, LizardParseError):
        return []


def _unique_cc(
    stage: Path,
    functions: Sequence[CyclomaticFunction],
    scopes: dict[str, SourceScopes],
) -> dict[_Identity, int]:
    seen: dict[_Identity, int | None] = {}
    root = stage.resolve()
    for item in functions:
        rel = _stage_relative(root, item.file)
        if rel is None:
            continue
        key = _identity(scopes, rel, item)
        if key is not None:
            seen[key] = None if key in seen else item.cc
    return {key: cc for key, cc in seen.items() if cc is not None}


def _stage_relative(root: Path, raw: str) -> str | None:
    try:
        return (root / raw).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def _base_crap_map(
    cwd: Path,
    by_lang: dict[str, list[str]],
    metrics: Sequence[FunctionMetric],
    base_cc: dict[_Identity, int],
) -> dict[FunctionMetric, float]:
    scopes = _scopes_with_base(cwd, by_lang, {file for file, _, _ in base_cc})
    matches: dict[_Identity, FunctionMetric | None] = {}
    for item in metrics:
        key = _identity(scopes, item.file, item)
        if key is not None and key in base_cc:
            matches[key] = None if key in matches else item
    return {
        item: calculate_crap(base_cc[key], item.coverage)
        for key, item in matches.items()
        if item is not None and item.changed
    }


def _scopes_with_base(
    cwd: Path,
    by_lang: dict[str, list[str]],
    base_files: set[str],
) -> dict[str, SourceScopes]:
    scopes: dict[str, SourceScopes] = {}
    for lang, files in by_lang.items():
        scopes.update(class_scopes(cwd, [file for file in files if file in base_files], lang))
    return scopes


def _identity(
    scopes: dict[str, SourceScopes],
    file: str,
    item: CyclomaticFunction | FunctionMetric,
) -> _Identity | None:
    source = scopes.get(file)
    if source is None:
        return None
    scope = source.function_scope(item.start_line, item.end_line, item.name)
    return None if scope is None else (file, scope, item.name)
