"""CRAP na base para funções alteradas: lê blobs do merge-base e mede CC com lizard."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from bob_quality.adapters.lizard import LizardParseError, parse_lizard_csv
from bob_quality.crap import calculate_crap
from bob_quality.diff import GitError, git_text, verify_base
from bob_quality.models import CyclomaticFunction, FunctionMetric
from bob_quality.tools import ToolError, run_lizard_csv


def base_crap_by_function(
    cwd: Path,
    base: str,
    metrics: Sequence[FunctionMetric],
) -> dict[tuple[str, str], float]:
    """CRAP estimado na base para cada função alterada que já existia no merge-base."""
    changed = [item for item in metrics if item.changed]
    if not changed:
        return {}
    try:
        commit = verify_base(cwd, base)
        ancestor = git_text(cwd, "merge-base", "--end-of-options", commit, "HEAD").strip()
    except GitError:
        return {}
    base_cc = _measure_base_cc(cwd, ancestor, _files_by_lang(changed))
    return _base_crap_map(changed, base_cc)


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
) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    with tempfile.TemporaryDirectory(prefix="bob-crap-base-") as tmp:
        stage = Path(tmp)
        for lang, files in by_lang.items():
            written = _stage_blobs(cwd, ancestor, stage, files)
            if not written:
                continue
            found.update(_unique_cc(stage, _lizard_on_stage(stage, written, lang)))
    return found


def _stage_blobs(cwd: Path, rev: str, stage: Path, files: Sequence[str]) -> list[str]:
    written: list[str] = []
    for rel in files:
        if Path(rel).is_absolute() or ".." in Path(rel).parts:
            continue
        blob = _git_blob(cwd, rev, rel)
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
) -> dict[tuple[str, str], int]:
    seen: dict[tuple[str, str], int | None] = {}
    root = stage.resolve()
    for item in functions:
        rel = _stage_relative(root, item.file)
        if rel is None:
            continue
        key = (rel, item.name)
        seen[key] = None if key in seen else item.cc
    return {key: cc for key, cc in seen.items() if cc is not None}


def _stage_relative(root: Path, raw: str) -> str | None:
    try:
        return (root / raw).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def _base_crap_map(
    changed: Sequence[FunctionMetric],
    base_cc: dict[tuple[str, str], int],
) -> dict[tuple[str, str], float]:
    result: dict[tuple[str, str], float] = {}
    for item in changed:
        cc = base_cc.get((item.file, item.name))
        if cc is not None:
            result[(item.file, item.name)] = calculate_crap(cc, item.coverage)
    return result
