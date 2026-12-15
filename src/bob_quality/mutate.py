"""Gate de mutação diferencial em Python (mutmut) e cache de funções."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path

from bob_quality.adapters.lizard import LizardParseError, parse_lizard_csv
from bob_quality.adapters.mutmut import (
    MutmutParseError,
    id_matches_function,
    ids_for_show,
    mutants_from_raw,
    mutation_targets,
    mutmut_id_prefix,
    mutmut_run_patterns,
)
from bob_quality.config import Config
from bob_quality.diff import GitError, function_is_changed, worktree_lines
from bob_quality.exit_codes import (
    BASELINE_BROKEN,
    CONFIG_OR_TOOL,
    PASSED,
    UNWAIVED_SURVIVOR,
    pytest_passed,
)
from bob_quality.messages import Text, msg, reason
from bob_quality.models import CyclomaticFunction, FocusRow, GateResult, Mutant, MutantStatus, WaiverRow
from bob_quality.mutmut_tool import (
    mutmut_results,
    mutmut_show,
    mutmut_version,
    pytest_exit_code,
    run_mutmut,
)
from bob_quality.probe import relative_path
from bob_quality.suite_fingerprint import source_fingerprint, suite_fingerprint
from bob_quality.tools import ToolError, lizard_source_files, run_lizard_csv
from bob_quality.waivers import (
    SurvivorTargets,
    Waiver,
    WaiverError,
    apply_waivers,
    load_waivers,
    survivor_targets,
)

CACHE_NAME = "mutation-cache.json"
STRYKER_MUTANTS_NAME = "stryker-mutants.json"
_WORKDIR = "mutmut"
_NEVER_LINKED = frozenset({".git", "mutants"})


@dataclass
class MutationOutcome:
    result: GateResult
    exit_code: int
    versions: dict[str, str]
    waivers: list[WaiverRow]
    survivors: list[dict[str, object]]
    summary: dict[str, object]
    notes: tuple[Text, ...] = ()


_SINCE_LAST_RUN: ContextVar[bool] = ContextVar("since_last_run", default=False)


@contextmanager
def since_last_run(enabled: bool) -> Iterator[None]:
    """Com `enabled`, sobreviventes de função com texto igual são reusados se o código Python fora da suíte não mudou.

    Quem chama o gate direto, sem `bob mutate`, abre este contexto para ter o modo incremental.
    """
    token = _SINCE_LAST_RUN.set(enabled)
    try:
        yield
    finally:
        _SINCE_LAST_RUN.reset(token)


def run_mutation_gate(
    cwd: Path,
    config: Config,
    diff_lines: dict[str, set[int]],
    out_dir: Path,
    max_workers: int | None = None,
    baseline: int | None = None,
) -> MutationOutcome:
    """`baseline` é o exit do pytest que o gate crap já rodou. Sem ele, o gate roda o pytest."""
    diff_lines, projection = _local_diff(cwd, diff_lines)
    outcome = _measure(cwd, config, diff_lines, out_dir, max_workers, baseline)
    return outcome if projection is None else _with_projection_note(outcome, projection)


def _measure(
    cwd: Path,
    config: Config,
    diff_lines: dict[str, set[int]],
    out_dir: Path,
    max_workers: int | None,
    baseline: int | None,
) -> MutationOutcome:
    prepared = _prepare_mutation(cwd, config, diff_lines, out_dir)
    if isinstance(prepared, MutationOutcome):
        return prepared
    versions, waivers, waiver_rows, cache, plan = prepared
    if not plan.remutate:
        _write_cache(cache, _publish_body(plan, {}))
        return finish_outcome(
            plan.reused_mutants,
            diff_lines,
            plan.remutated_labels,
            plan.reused_labels,
            versions,
            waiver_rows,
        )
    blocked = _baseline_outcome(cwd, baseline, versions, waiver_rows)
    if blocked is not None:
        return blocked
    fresh = _collect_fresh(
        cwd, config, out_dir, plan.remutate, max_workers, versions, waiver_rows, waivers
    )
    if isinstance(fresh, MutationOutcome):
        return fresh
    mutants, unshown = fresh
    _write_cache(cache, _publish_body(plan, _cache_body(cwd, plan.remutate, mutants, plan.source)))
    return finish_outcome(
        mutants + plan.reused_mutants,
        diff_lines,
        plan.remutated_labels,
        plan.reused_labels,
        versions,
        waiver_rows,
        unshown,
    )


@dataclass(frozen=True)
class _Cache:
    path: Path
    key: dict[str, str]


@dataclass(frozen=True)
class _CacheView:
    held: dict[str, dict[str, object]]
    may_reuse: bool
    source: str | None = None


class _CacheLineError(ValueError):
    pass


@dataclass
class _Plan:
    remutate: list[CyclomaticFunction]
    reuse: list[tuple[str, dict[str, object]]]
    reused_mutants: list[Mutant]
    remutated_labels: list[str]
    reused_labels: list[str]
    carried: dict[str, dict[str, object]]
    source: str | None = None


def _local_diff(
    cwd: Path, diff_lines: dict[str, set[int]]
) -> tuple[dict[str, set[int]], Text | None]:
    try:
        return worktree_lines(cwd, diff_lines), None
    except GitError as exc:
        return diff_lines, reason(exc)


def _with_projection_note(outcome: MutationOutcome, failure: Text) -> MutationOutcome:
    """Sem a projeção na worktree, o gate mede as linhas do commit e avisa por quê."""
    note = msg("mutate.projection_failed", reason=failure)
    result = outcome.result
    if result.status == "passed":
        noted = GateResult("mutate", "warn", note)
    elif result.reason is None:
        noted = GateResult("mutate", result.status, note)
    else:
        noted = GateResult(
            "mutate", result.status, msg("probe.joined", first=result.reason, second=note)
        )
    return replace(outcome, result=noted)


def _source_or_none(cwd: Path) -> str | None:
    """Sem a impressão, nenhum sobrevivente é reusado por ela: o gate mede de novo."""
    try:
        return source_fingerprint(cwd)
    except (ToolError, OSError):
        return None


def _prepare_mutation(
    cwd: Path,
    config: Config,
    diff_lines: dict[str, set[int]],
    out_dir: Path,
) -> MutationOutcome | tuple[dict[str, str], list[Waiver], list[WaiverRow], _Cache, _Plan]:
    versions, missing = _mutmut_versions()
    if missing is not None:
        return missing
    waivers, invalid = _loaded_waivers(cwd, versions)
    if invalid is not None:
        return invalid
    waiver_rows = [item.as_dict() for item in waivers]
    cache, cached = _readable_cache(out_dir, cwd, versions, waiver_rows)
    wanted = _wanted_files(diff_lines, cached)
    measured, failed = _safe_measured(cwd, config, wanted, versions, waiver_rows)
    if failed is not None:
        return failed
    if isinstance(cache, MutationOutcome):
        return cache
    return versions, waivers, waiver_rows, cache, _plan_functions(
        measured, diff_lines, cached, cwd, waivers
    )


def _readable_cache(
    out_dir: Path, cwd: Path, versions: dict[str, str], waiver_rows: list[WaiverRow]
) -> tuple[_Cache | MutationOutcome, _CacheView]:
    suite = _safe_fingerprint(cwd, versions, waiver_rows)
    if isinstance(suite, MutationOutcome):
        return suite, _CacheView({}, False)
    cache = _Cache(out_dir / CACHE_NAME, {"mutmut": versions["mutmut"], "suite": suite})
    cached, broken = _safe_cache(cache, versions, waiver_rows)
    return (cache if broken is None else broken), cached


def _wanted_files(diff_lines: dict[str, set[int]], view: _CacheView) -> frozenset[str]:
    """Só funções desses arquivos viram candidatas ou saem do cache: o resto não é medido."""
    return frozenset(diff_lines) | {key.rpartition("::")[0] for key in view.held}


def _mutmut_versions() -> tuple[dict[str, str], MutationOutcome | None]:
    versions: dict[str, str] = {}
    try:
        versions["mutmut"] = mutmut_version()
    except ToolError as exc:
        return versions, mutation_outcome(
            GateResult("mutate", "not_run", msg("tool.missing", tool=reason(exc))),
            CONFIG_OR_TOOL,
            versions,
        )
    return versions, None


def _loaded_waivers(
    cwd: Path, versions: dict[str, str]
) -> tuple[list[Waiver], MutationOutcome | None]:
    try:
        return load_waivers(cwd), None
    except WaiverError as exc:
        return [], mutation_outcome(GateResult("mutate", "not_run", reason(exc)), CONFIG_OR_TOOL, versions)


def _safe_measured(
    cwd: Path,
    config: Config,
    wanted: frozenset[str],
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
) -> tuple[list[CyclomaticFunction], MutationOutcome | None]:
    try:
        return _measured_functions(cwd, config, wanted), None
    except (ToolError, OSError, LizardParseError) as exc:
        return [], _tool_outcome(reason(exc), versions, waiver_rows)


def _safe_fingerprint(
    cwd: Path, versions: dict[str, str], waiver_rows: list[WaiverRow]
) -> str | MutationOutcome:
    try:
        return suite_fingerprint(cwd)
    except ToolError as exc:
        return _tool_outcome(reason(exc), versions, waiver_rows)


def _safe_cache(
    cache: _Cache,
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
) -> tuple[_CacheView, MutationOutcome | None]:
    try:
        return _read_cache(cache), None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, _CacheLineError) as exc:
        broken = msg("mutate.cache_invalid", detail=str(exc))
        return _CacheView({}, False), _tool_outcome(broken, versions, waiver_rows)


def _plan_functions(
    measured: list[CyclomaticFunction],
    diff_lines: dict[str, set[int]],
    view: _CacheView,
    cwd: Path,
    waivers: list[Waiver],
) -> _Plan:
    view = replace(view, source=_source_or_none(cwd))
    remutate, reuse = _split_functions(measured, diff_lines, view, cwd, waivers)
    by_key = {f"{item.file}::{item.name}": item for item in measured}
    return _Plan(
        remutate=remutate,
        reuse=reuse,
        reused_mutants=apply_waivers(_mutants_from_cache(reuse, by_key), waivers),
        remutated_labels=[f"{item.file}::{item.name}" for item in remutate],
        reused_labels=[key for key, _entry in reuse],
        carried=_carried_rows(view, by_key, waivers),
        source=view.source,
    )


def _carried_rows(
    view: _CacheView,
    by_key: dict[str, CyclomaticFunction],
    waivers: list[Waiver],
) -> dict[str, dict[str, object]]:
    return {
        name: entry if view.may_reuse else {**entry, "stale": True}
        for name, entry in view.held.items()
        if name in by_key and _carry(entry, waivers)
    }


def _baseline_outcome(
    cwd: Path,
    baseline: int | None,
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
) -> MutationOutcome | None:
    try:
        code = pytest_exit_code(cwd) if baseline is None else baseline
    except ToolError as exc:
        return _tool_outcome(reason(exc), versions, waiver_rows)
    if pytest_passed(code):
        return None
    return mutation_outcome(
        GateResult("mutate", "not_run", msg("probe.baseline_failed")),
        BASELINE_BROKEN,
        versions,
        waivers=waiver_rows,
    )


def _collect_fresh(
    cwd: Path,
    config: Config,
    out_dir: Path,
    remutate: list[CyclomaticFunction],
    max_workers: int | None,
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
    waivers: list[Waiver],
) -> tuple[list[Mutant], list[str]] | MutationOutcome:
    try:
        work = _mutmut_workdir(cwd, out_dir, config.include)
    except OSError as exc:
        failed = msg("mutate.workdir_failed", path=str(out_dir / _WORKDIR), detail=str(exc))
        return _tool_outcome(failed, versions, waiver_rows)
    parsed, failed, unshown = _run_and_parse(work, remutate, max_workers, versions, waiver_rows)
    if failed is not None:
        return failed
    index = _index_functions(remutate)
    return apply_waivers([item for item in parsed if _owners(index, item)], waivers), unshown


def _run_and_parse(
    cwd: Path,
    remutate: list[CyclomaticFunction],
    max_workers: int | None,
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
) -> tuple[list[Mutant], MutationOutcome | None, list[str]]:
    patterns = [
        pattern for item in remutate for pattern in mutmut_run_patterns(item.file, item.name)
    ]
    try:
        run_mutmut(cwd, patterns, max_workers)
        raw_results = mutmut_results(cwd)
        parsed = mutants_from_raw(raw_results, {})
    except (ToolError, MutmutParseError) as exc:
        return [], _tool_outcome(reason(exc), versions, waiver_rows), []
    index = _index_functions(remutate)
    belonging = [item for item in parsed if _owners(index, item)]
    shows, unshown = _shows_for(cwd, ids_for_show(belonging), max_workers)
    try:
        return _located(mutants_from_raw(raw_results, shows), index), None, unshown
    except MutmutParseError as exc:
        return [], _tool_outcome(reason(exc), versions, waiver_rows), unshown


def _with_file_lines(mutants: list[Mutant], functions: list[CyclomaticFunction]) -> list[Mutant]:
    return _located(mutants, _index_functions(functions))


def _located(mutants: list[Mutant], index: _FunctionIndex) -> list[Mutant]:
    """O diff do mutmut 3.8 começa na função. A linha do arquivo é start_line + relativa - 1."""
    located: list[Mutant] = []
    for mutant in mutants:
        start = _indexed_start_line(index, mutant)
        if start is None or mutant.line <= 0:
            located.append(mutant)
            continue
        located.append(replace(mutant, line=start + mutant.line - 1))
    return located


def _start_line(mutant: Mutant, functions: list[CyclomaticFunction]) -> int | None:
    return _indexed_start_line(_index_functions(functions), mutant)


def _indexed_start_line(index: _FunctionIndex, mutant: Mutant) -> int | None:
    owners = _owners(index, mutant)
    if not owners:
        return None
    return index.functions[owners[0]].start_line


def _shows_for(
    cwd: Path, mutant_ids: list[str], max_workers: int | None
) -> tuple[dict[str, str], list[str]]:
    """Devolve os shows e, em ordem, os ids cujo `mutmut show` falhou.

    Cada `mutmut show` é um processo novo. Em paralelo, o custo fixo não soma por mutante.
    """
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        shown = list(pool.map(lambda mutant_id: _one_show(cwd, mutant_id), mutant_ids))
    shows = {mutant_id: diff for mutant_id, diff in zip(mutant_ids, shown) if diff is not None}
    unshown = [mutant_id for mutant_id, diff in zip(mutant_ids, shown) if diff is None]
    return shows, unshown


def _one_show(cwd: Path, mutant_id: str) -> str | None:
    try:
        return mutmut_show(cwd, mutant_id)
    except ToolError:
        return None


def _tool_outcome(
    why: Text, versions: dict[str, str], waiver_rows: list[WaiverRow]
) -> MutationOutcome:
    return mutation_outcome(
        GateResult("mutate", "not_run", why), CONFIG_OR_TOOL, versions, waivers=waiver_rows
    )


def _split_functions(
    measured: list[CyclomaticFunction],
    diff_lines: dict[str, set[int]],
    view: _CacheView,
    cwd: Path,
    waivers: list[Waiver],
) -> tuple[list[CyclomaticFunction], list[tuple[str, dict[str, object]]]]:
    by_key = {f"{item.file}::{item.name}": item for item in measured}
    survivor_keys = frozenset(
        name for name, entry in view.held.items() if _has_unwaived_survivor(entry, waivers)
    )
    keys = _candidate_keys(measured, diff_lines, survivor_keys, by_key)
    remutate: list[CyclomaticFunction] = []
    reuse: list[tuple[str, dict[str, object]]] = []
    lines = _line_reader(cwd)
    for key in sorted(keys):
        item = by_key[key]
        entry = _reusable_entry(view, key)
        digest = _function_hash(lines(item.file), item.start_line, item.end_line)
        if entry is not None and not _needs_remutation(entry, digest, waivers, view.source):
            reuse.append((key, entry))
        else:
            remutate.append(item)
    return remutate, reuse


def _reusable_entry(view: _CacheView, key: str) -> dict[str, object] | None:
    if not view.may_reuse:
        return None
    return view.held.get(key)


def _candidate_keys(
    measured: list[CyclomaticFunction],
    diff_lines: dict[str, set[int]],
    survivor_keys: frozenset[str],
    by_key: dict[str, CyclomaticFunction],
) -> set[str]:
    keys = {
        f"{item.file}::{item.name}"
        for item in measured
        if function_is_changed(item.file, item.start_line, item.end_line, diff_lines)
    }
    keys.update(name for name in survivor_keys if name in by_key)
    return keys


def _needs_remutation(
    entry: dict[str, object], digest: str, waivers: list[Waiver], source: str | None
) -> bool:
    if entry.get("hash") != digest or entry.get("stale") is True:
        return True
    if not _has_unwaived_survivor(entry, waivers):
        return False
    return not _SINCE_LAST_RUN.get() or source is None or entry.get("source") != source


def _has_unwaived_survivor(entry: dict[str, object], waivers: list[Waiver]) -> bool:
    current = apply_waivers(_cached_mutants(entry), waivers)
    return any(item.status == "survived" and not item.waiver for item in current)


def _carry(entry: dict[str, object], waivers: list[Waiver]) -> bool:
    survived = [
        item for item in apply_waivers(_cached_mutants(entry), waivers) if item.status == "survived"
    ]
    return bool(survived) and all(item.waiver for item in survived)


def _cached_mutants(entry: dict[str, object]) -> list[Mutant]:
    mutants = entry.get("mutants")
    if not isinstance(mutants, list):
        return []
    return [
        _mutant_from_row(item)
        for item in mutants
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]


def _read_cache(cache: _Cache) -> _CacheView:
    if not cache.path.is_file():
        return _CacheView({}, True)
    return _view_cache(json.loads(cache.path.read_bytes().decode()), cache.key)


def _view_cache(raw: object, key: dict[str, str]) -> _CacheView:
    if not isinstance(raw, dict):
        return _CacheView({}, True)
    functions = raw.get("functions")
    held = (
        {str(name): value for name, value in functions.items() if isinstance(value, dict)}
        if isinstance(functions, dict)
        else {}
    )
    for entry in held.values():
        _cached_mutants(entry)
    may_reuse = all(raw.get(field) == key[field] for field in key)
    return _CacheView(held, may_reuse)


def _mutants_from_cache(
    reuse: list[tuple[str, dict[str, object]]],
    functions: dict[str, CyclomaticFunction] | None = None,
) -> list[Mutant]:
    mutants: list[Mutant] = []
    for key, entry in reuse:
        rows = entry.get("mutants")
        if not isinstance(rows, list):
            continue
        start = _reuse_start(key, entry, functions or {})
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                mutants.append(_mutant_from_row(row, start))
    return mutants


def _reuse_start(
    key: str, entry: dict[str, object], functions: dict[str, CyclomaticFunction]
) -> int | None:
    current = functions.get(key)
    if entry.get("line_base") == "file":
        return _file_shift(entry, current)
    if current is not None and current.start_line > 0:
        return current.start_line
    return _cached_start(entry)


def _file_shift(entry: dict[str, object], current: CyclomaticFunction | None) -> int | None:
    recorded = entry.get("start_line")
    if current is None or not isinstance(recorded, int) or min(current.start_line, recorded) <= 0:
        return None
    return current.start_line - recorded + 1


def _cached_start(entry: dict[str, object]) -> int | None:
    if entry.get("line_base") == "file":
        return None
    start = entry.get("start_line")
    if isinstance(start, int) and start > 0:
        return start
    return None


def _mutant_line(row: dict[str, object]) -> int:
    try:
        return int(row.get("line") or 0)
    except (ValueError, TypeError) as exc:
        raise _CacheLineError(str(exc))


def _mutant_from_row(row: dict[str, object], file_start: int | None = None) -> Mutant:
    waiver = row.get("waiver")
    line = _mutant_line(row)
    if file_start is not None and line > 0:
        line = file_start + line - 1
    return Mutant(
        id=str(row["id"]),
        function=str(row.get("function") or ""),
        file=str(row.get("file") or ""),
        line=line,
        operator=str(row.get("operator") or ""),
        status=_status_from_cache(row.get("status")),
        waiver=waiver if isinstance(waiver, str) and waiver else None,
    )


def _status_from_cache(value: object) -> MutantStatus:
    if value == "killed":
        return "killed"
    if value == "timeout":
        return "timeout"
    if value == "no_coverage":
        return "no_coverage"
    return "survived"


def _blocks(mutant: Mutant, diff_lines: dict[str, set[int]]) -> bool:
    if mutant.status != "survived" or mutant.waiver:
        return False
    if not mutant.file or mutant.line <= 0:
        return True
    return mutant.line in diff_lines.get(mutant.file, ())


def _blocking_mutants(judged: list[tuple[Mutant, bool]]) -> list[Mutant]:
    return [item for item, blocking in judged if blocking]


def finish_outcome(
    mutants: list[Mutant],
    diff_lines: dict[str, set[int]],
    remutated: list[str],
    reused: list[str],
    versions: dict[str, str],
    waiver_rows: list[WaiverRow],
    unshown: list[str] | None = None,
) -> MutationOutcome:
    notes = _show_notes(unshown or [])
    visible = [item for item in mutants if item.status == "survived"]
    targets = survivor_targets(mutants)
    judged = [(item, _blocks(item, diff_lines)) for item in visible]
    rows = [_reported_survivor(item, blocking, targets) for item, blocking in judged]
    blockers = _blocking_mutants(judged)
    uncovered = no_coverage_summary(mutants, [*remutated, *reused])
    summary = {"remutated": remutated, "reused": reused, "no_coverage": uncovered}
    if not blockers:
        result = _passing_result(int(uncovered["total"]))
        code = UNWAIVED_SURVIVOR if result.status == "failed" else PASSED
        return mutation_outcome(
            with_notes(result, notes),
            code,
            versions,
            waivers=waiver_rows,
            survivors=rows,
            summary=summary,
            notes=notes,
        )
    listed = ", ".join(f"{item.function}@{item.file}:{item.line}" for item in blockers)
    return mutation_outcome(
        with_notes(GateResult("mutate", "failed", msg("mutate.unwaived", mutants=listed)), notes),
        UNWAIVED_SURVIVOR,
        versions,
        waivers=waiver_rows,
        survivors=rows,
        summary=summary,
        notes=notes,
    )


def _show_notes(unshown: list[str]) -> tuple[Text, ...]:
    if not unshown:
        return ()
    key = "mutate.show_failed_one" if len(unshown) == 1 else "mutate.show_failed_many"
    return (msg(key, count=len(unshown), first=unshown[0]),)


def with_notes(result: GateResult, notes: tuple[Text, ...]) -> GateResult:
    """Anexa avisos ao motivo sem mudar o status do gate."""
    reason_text = result.reason
    for note in notes:
        reason_text = note if not reason_text else msg("probe.joined", first=reason_text, second=note)
    return replace(result, reason=reason_text)


def no_coverage_summary(mutants: list[Mutant], labels: list[str]) -> dict[str, object]:
    """O mutmut deixa `file` vazio sem `show`, então o id casa o prefixo.

    O Stryker preenche arquivo e função, e o id não tem esse prefixo.
    """
    counts = [row for row in (_label_count(mutants, label) for label in labels) if row]
    counts.sort(key=_count_order)
    return {
        "total": sum(count for count, _file, _function in counts),
        "functions": [_count_row(row) for row in counts],
    }


def _label_count(mutants: list[Mutant], label: str) -> tuple[int, str, str] | None:
    file, function = label.split("::", 1)
    count = sum(1 for item in mutants if _uncovered(item, file, function))
    if not count:
        return None
    return count, file, function


def _uncovered(item: Mutant, file: str, function: str) -> bool:
    if item.status != "no_coverage":
        return False
    if item.file == file and item.function == function:
        return True
    return id_matches_function(item.id, file, function)


def _count_order(row: tuple[int, str, str]) -> tuple[int, str, str]:
    count, file, function = row
    return -count, file, function


def _count_row(row: tuple[int, str, str]) -> dict[str, object]:
    count, file, function = row
    return {"file": file, "function": function, "count": count}


def _passing_result(uncovered: int) -> GateResult:
    if not uncovered:
        return GateResult("mutate", "passed")
    key = "mutate.uncovered_one" if uncovered == 1 else "mutate.uncovered_many"
    return GateResult("mutate", "failed", msg(key, count=uncovered))


def focus_with_survivors(
    focus: list[FocusRow], survivors: list[dict[str, object]]
) -> list[FocusRow]:
    scores: dict[str, float] = {str(item["file"]): float(item["risk"]) for item in focus}
    for item in survivors:
        if not item.get("blocking"):
            continue
        file = str(item["file"])
        if not file:
            continue
        scores[file] = scores.get(file, 0.0) + 100.0
    ordered = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    extras = {str(item["file"]): item for item in focus}
    rows: list[FocusRow] = []
    for file, risk in ordered:
        row: FocusRow = {"file": file, "risk": risk}
        source = extras.get(file)
        if source is not None and source.get("clone"):
            row["clone"] = True
        rows.append(row)
    return rows


_LIZARD_BATCH = 200
"""Um diff grande vai ao lizard em lotes para não estourar o limite de argumentos do sistema."""


def _lizard_functions(
    cwd: Path, paths: list[str], exclude: tuple[str, ...]
) -> list[CyclomaticFunction]:
    batches = [
        paths[start : start + _LIZARD_BATCH] for start in range(0, len(paths), _LIZARD_BATCH)
    ] or [paths]
    return [item for batch in batches for item in parse_lizard_csv(run_lizard_csv(cwd, batch, exclude))]


def _measured_functions(
    cwd: Path, config: Config, wanted: frozenset[str] | None = None
) -> list[CyclomaticFunction]:
    """Com `wanted`, o lizard e o parse só leem esses arquivos do `include`."""
    paths = list(config.include)
    if wanted is not None:
        paths = [
            path
            for path in lizard_source_files(cwd, config.include, config.exclude)
            if relative_path(cwd, path) in wanted
        ]
        if not paths:
            return []
    functions = _lizard_functions(cwd, paths, config.exclude)
    measured: list[CyclomaticFunction] = []
    for item in functions:
        measured.append(
            CyclomaticFunction(
                file=relative_path(cwd, item.file),
                name=item.name,
                start_line=item.start_line,
                end_line=item.end_line,
                cc=item.cc,
            )
        )
    return _named_for_mutmut(cwd, measured)


def _named_for_mutmut(cwd: Path, measured: list[CyclomaticFunction]) -> list[CyclomaticFunction]:
    """O nome do cache é o qualname. A linha inicial é a que o `mutmut show` imprime."""
    try:
        targets = mutation_targets(measured, _read_sources(cwd, measured))
    except MutmutParseError as exc:
        raise ToolError(*exc.args) from exc
    named: list[CyclomaticFunction] = []
    for row, target in zip(measured, targets):
        named.append(replace(row, name=target.qualname(), start_line=target.start_line))
    return named


def _read_sources(cwd: Path, measured: list[CyclomaticFunction]) -> dict[str, str]:
    sources: dict[str, str] = {}
    for item in measured:
        try:
            sources[item.file] = (cwd / item.file).read_text()
        except UnicodeDecodeError as exc:
            raise ToolError(msg("tool.detail", tool=item.file, detail=str(exc))) from exc
    return sources


_ID_END = re.compile(r"__mutmut(?=_|\Z)")


@dataclass(frozen=True)
class _FunctionIndex:
    """Posições das funções pelo prefixo do id do mutmut, calculado uma vez por função."""

    functions: list[CyclomaticFunction]
    by_prefix: dict[str, list[int]]


def _index_functions(functions: list[CyclomaticFunction]) -> _FunctionIndex:
    by_prefix: dict[str, list[int]] = {}
    for position, item in enumerate(functions):
        by_prefix.setdefault(mutmut_id_prefix(item.file, item.name), []).append(position)
    return _FunctionIndex(functions, by_prefix)


def _owners(index: _FunctionIndex, mutant: Mutant) -> list[int]:
    """Posições, em ordem, das funções cujo prefixo casa com o id, como `id_matches_function`.

    Todo prefixo termina em `__mutmut`, e o id casa quando é o prefixo ou segue com `_`.
    Cada `__mutmut` seguido de `_` ou do fim do id dá um candidato, buscado no dicionário.
    """
    mutant_id = mutant.id
    found: list[int] = []
    for cut in _ID_END.finditer(mutant_id):
        found.extend(index.by_prefix.get(mutant_id[: cut.end()], ()))
    return sorted(found)


def _belongs(mutant: Mutant, functions: list[CyclomaticFunction]) -> bool:
    return bool(_owners(_index_functions(functions), mutant))


def _mutants_by_function(
    functions: list[CyclomaticFunction], mutants: list[Mutant]
) -> list[list[Mutant]]:
    index = _index_functions(functions)
    grouped: list[list[Mutant]] = [[] for _ in functions]
    for mutant in mutants:
        for position in _owners(index, mutant):
            grouped[position].append(mutant)
    return grouped


def _cache_body(
    cwd: Path, functions: list[CyclomaticFunction], mutants: list[Mutant], source: str | None = None
) -> dict[str, object]:
    body: dict[str, object] = {}
    lines = _line_reader(cwd)
    for item, own in zip(functions, _mutants_by_function(functions, mutants)):
        key = f"{item.file}::{item.name}"
        body[key] = {
            "hash": _function_hash(lines(item.file), item.start_line, item.end_line),
            "file": item.file,
            "name": item.name,
            "start_line": item.start_line,
            "end_line": item.end_line,
            "line_base": "file",
            "source": source,
            "mutants": [_mutant_row(mutant) for mutant in own],
        }
    return body


def _line_reader(cwd: Path) -> Callable[[str], list[str]]:
    """Lê e divide cada arquivo uma vez por chamada, para as funções do mesmo arquivo."""
    read: dict[str, list[str]] = {}

    def lines(file: str) -> list[str]:
        if file not in read:
            read[file] = (cwd / file).read_text().splitlines()
        return read[file]

    return lines


def _function_hash(lines: list[str], start: int, end: int) -> str:
    text = "\n".join(lines[start - 1 : end])
    return hashlib.sha256(text.encode()).hexdigest()


def _publish_body(plan: _Plan, fresh: dict[str, object]) -> dict[str, object]:
    body: dict[str, object] = dict(plan.carried)
    body.update(dict(plan.reuse))
    body.update(fresh)
    return body


def _write_cache(cache: _Cache, functions: dict[str, object]) -> None:
    _write_json(cache.path, {**cache.key, "functions": functions})


def write_stryker_mutants(out_dir: Path, mutants: list[Mutant]) -> None:
    _write_json(out_dir / STRYKER_MUTANTS_NAME, {"mutants": [_mutant_row(item) for item in mutants]})


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    fd, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def waivable_targets(out_dir: Path) -> frozenset[str]:
    """Alvos de mutação dos sobreviventes do último relatório Python e TypeScript."""
    mutants = [
        *_read_mutants(out_dir / CACHE_NAME, _cache_mutants),
        *_read_mutants(out_dir / STRYKER_MUTANTS_NAME, _cached_mutants),
    ]
    found: set[str] = set()
    for targets in survivor_targets(mutants).values():
        found.add(targets.function)
        if targets.exact is not None:
            found.add(targets.exact)
    return frozenset(found)


def untested_targets(out_dir: Path) -> frozenset[str]:
    mutants = [
        *_read_mutants(out_dir / CACHE_NAME, _labeled_cache_mutants),
        *_read_mutants(out_dir / STRYKER_MUTANTS_NAME, _cached_mutants),
    ]
    return frozenset(
        f"{item.file}::{item.function}"
        for item in mutants
        if item.status == "no_coverage" and item.file and item.function
    )


def _labeled_cache_mutants(raw: dict[str, object]) -> list[Mutant]:
    view = _view_cache(raw, {})
    found: list[Mutant] = []
    for key, entry in view.held.items():
        file, function = _label_from_key(key)
        for item in _cached_mutants(entry):
            found.append(_fill_missing_location(item, file, function))
    return found


def _label_from_key(key: str) -> tuple[str, str]:
    if "::" not in key:
        return "", ""
    file, function = key.split("::", 1)
    return file, function


def _fill_missing_location(mutant: Mutant, file: str, function: str) -> Mutant:
    if mutant.file or not file:
        return mutant
    if mutant.function:
        return replace(mutant, file=file)
    return replace(mutant, file=file, function=function)


def _read_mutants(
    path: Path, rows: Callable[[dict[str, object]], list[Mutant]]
) -> list[Mutant]:
    try:
        raw = json.loads(path.read_bytes().decode())
        return rows(raw) if isinstance(raw, dict) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise WaiverError(msg("mutate.cache_invalid", detail=f"{path.name}: {exc}")) from exc


def _cache_mutants(raw: dict[str, object]) -> list[Mutant]:
    return [item for entry in _view_cache(raw, {}).held.values() for item in _cached_mutants(entry)]


def _reported_survivor(
    mutant: Mutant, blocking: bool, targets: dict[str, SurvivorTargets]
) -> dict[str, object]:
    found = targets.get(mutant.id)
    exact = None if found is None else found.exact
    return {**_mutant_row(mutant), "blocking": blocking, "target": exact}


def _mutant_row(mutant: Mutant) -> dict[str, object]:
    return {
        "id": mutant.id,
        "function": mutant.function,
        "file": mutant.file,
        "line": mutant.line,
        "operator": mutant.operator,
        "status": mutant.status,
        "waiver": mutant.waiver,
    }


def prepare_mutmut_workspace(cwd: Path) -> None:
    """Aponta `mutants/node_modules` para o diretório real. Não copia."""
    source = cwd / "node_modules"
    if not source.is_dir():
        return
    dest_root = cwd / "mutants"
    dest_root.mkdir(parents=True, exist_ok=True)
    dest = dest_root / "node_modules"
    if dest.is_symlink() or dest.exists():
        return
    dest.symlink_to(source.resolve(), target_is_directory=True)


def _mutmut_workdir(cwd: Path, out_dir: Path, source_paths: list[str]) -> Path:
    """O mutmut grava `mutants/` e lê `setup.cfg` no cwd.

    Com o cwd aqui, o repo só é lido, e um kill não deixa nada para restaurar.
    """
    work = out_dir / _WORKDIR
    work.mkdir(parents=True, exist_ok=True)
    config = _mutmut_setup_cfg(cwd, source_paths)
    skip = _NEVER_LINKED | _holder(cwd, work)
    if config is not None:
        skip = skip | {"setup.cfg"}
    for entry in work.iterdir():
        if entry.is_symlink() or entry.name == "setup.cfg":
            entry.unlink()
    for entry in cwd.resolve().iterdir():
        if entry.name not in skip:
            (work / entry.name).symlink_to(entry)
    if config is not None:
        (work / "setup.cfg").write_text(config)
    prepare_mutmut_workspace(work)
    return work


def _holder(cwd: Path, work: Path) -> frozenset[str]:
    """A entrada de topo do repo que contém `work`. O link dela faria um ciclo."""
    try:
        return frozenset({work.resolve().relative_to(cwd.resolve()).parts[0]})
    except ValueError:
        return frozenset()


def _mutmut_setup_cfg(cwd: Path, source_paths: list[str]) -> str | None:
    if _has_mutmut_config(cwd):
        return None
    setup = cwd / "setup.cfg"
    original = setup.read_text() if setup.is_file() else ""
    lines = ["[mutmut]", "source_paths ="]
    lines.extend(f"    {path}" for path in source_paths or ["src"])
    lines.extend(["also_copy =", "    pytest.ini", ""])
    block = "\n".join(lines)
    if original:
        return original.rstrip() + "\n\n" + block
    return block


def _has_mutmut_config(cwd: Path) -> bool:
    pyproject = cwd / "pyproject.toml"
    if pyproject.is_file() and "[tool.mutmut]" in pyproject.read_text():
        return True
    setup = cwd / "setup.cfg"
    return setup.is_file() and "[mutmut]" in setup.read_text()


def mutation_outcome(
    result: GateResult,
    exit_code: int,
    versions: dict[str, str],
    waivers: list[WaiverRow] | None = None,
    survivors: list[dict[str, object]] | None = None,
    summary: dict[str, object] | None = None,
    notes: tuple[Text, ...] = (),
) -> MutationOutcome:
    return MutationOutcome(
        result=result,
        exit_code=exit_code,
        versions=versions,
        waivers=waivers or [],
        survivors=survivors or [],
        summary=summary or {"remutated": [], "reused": []},
        notes=notes,
    )
