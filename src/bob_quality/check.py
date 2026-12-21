"""Orquestra gates → relatório → exit code. A medição mora nos probes."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from bob_quality.churn import ChurnSection, measure_churn
from bob_quality.cognitive_gate import run_cognitive_gate
from bob_quality.config import Config, ConfigError, detect_languages, load_config
from bob_quality.core import files_by_risk, informational_debt, top_changed_crap
from bob_quality.coverage_gate import run_coverage_gate
from bob_quality.crap_gate import run_crap_gate
from bob_quality.dead_code import WarningOnly, run_dead_code_gate
from bob_quality.deps_gate import run_deps_gate
from bob_quality.diff import GitError, current_commit, working_changed_lines
from bob_quality.dry_gate import run_dry_gate
from bob_quality.typing_gate import run_typing_gate
from bob_quality.exit_codes import CONFIG_OR_TOOL, PASSED
from bob_quality.messages import DEFAULT_LANGUAGE, Language, Text, msg, reason
from bob_quality.models import (
    Clone,
    CognitiveFunction,
    DeadSection,
    DepViolation,
    DiffCoverage,
    FunctionMetric,
    GateResult,
    Report,
    SecretLedger,
    SecurityReport,
    SupplyReport,
    SurvivorRow,
    TestSmell,
    TypingJson,
    WaiverRow,
)
from bob_quality.mutate import MutationOutcome, focus_with_survivors
from bob_quality.mutate_gate import run_mutate_gate
from bob_quality.mutation_scope import mutation_lines
from bob_quality.report import metric_row, violation_rows, write_report
from bob_quality.secrets_gate import run_secrets_gate
from bob_quality.security_gate import run_security_gate
from bob_quality.suite_memo import SuiteMemo
from bob_quality.supply import run_supply_gate
from bob_quality.test_smells import run_test_smells_gate
from bob_quality.tools import SuiteRun
from bob_quality.waivers import WaiverError, load_waivers, reject_waiver_syntax

DEFAULT_GATES = ("crap", "dry", "deps")
_NEEDS_CODE = ("crap", "coverage")


def run_check(
    cwd: Path,
    base: str | None = None,
    gates: list[str] | None = None,
    config_path: Path | None = None,
    out_dir: Path | None = None,
    fmt: str = "both",
    threshold: float | None = None,
    coverage_file: Path | None = None,
    reproduce: str | None = None,
    max_workers: int | None = None,
    lang: Language = DEFAULT_LANGUAGE,
    dry_fail: bool = False,
    max_new_clones: int | None = None,
) -> int:
    chosen_gates = gates or list(DEFAULT_GATES)
    chosen_out = out_dir or (cwd / ".bob")
    command = reproduce or "bob check"
    opened = _open(cwd, base, config_path, threshold, command, chosen_gates)
    if isinstance(opened, Report):
        return _written(opened, chosen_out, fmt, lang)
    config, chosen_base, max_crap, commit, diff_lines = opened
    context = _CheckContext(
        cwd=cwd,
        config=config,
        base=chosen_base,
        diff_lines=diff_lines,
        max_crap=max_crap,
        coverage_file=coverage_file,
        out_dir=chosen_out,
        max_workers=max_workers,
        dry_fail=dry_fail,
        max_new_clones=max_new_clones,
    )
    measured = _measure(context, chosen_gates)
    if measured.mutation is None:
        loaded = _load_idle_waivers(cwd, chosen_base, command, chosen_gates)
        if isinstance(loaded, Report):
            return _written(loaded, chosen_out, fmt, lang)
        measured.loaded_waivers = loaded
    section = measure_churn(
        cwd,
        commit,
        config.window_days,
        diff_lines,
        config.include,
        measured.metrics,
    )
    return _written(
        _assemble(measured, commit, chosen_base, diff_lines, max_crap, command, section),
        chosen_out,
        fmt,
        lang,
    )


def _written(report: Report, out_dir: Path, fmt: str, lang: Language) -> int:
    write_report(report, out_dir, fmt, lang)
    return report.exit_code


def _open(
    cwd: Path,
    base: str | None,
    config_path: Path | None,
    threshold: float | None,
    command: str,
    gates: list[str],
) -> tuple[Config, str, float, str, dict[str, set[int]]] | Report:
    try:
        config = load_config(config_path, cwd)
    except ConfigError as exc:
        return _fail_early(CONFIG_OR_TOOL, reason(exc), base, command, gates)
    chosen_base = base or config.base
    try:
        reject_waiver_syntax(cwd)
    except WaiverError as exc:
        return _fail_early(CONFIG_OR_TOOL, reason(exc), chosen_base, command, gates)
    bad = unknown_gates(gates)
    if bad:
        return _fail_early(CONFIG_OR_TOOL, _unknown_gates_msg(bad), chosen_base, command, gates)
    max_crap = config.max_crap if threshold is None else threshold
    try:
        commit = current_commit(cwd)
        diff_lines = working_changed_lines(cwd, chosen_base)
    except GitError as exc:
        return _fail_early(CONFIG_OR_TOOL, reason(exc), chosen_base, command, gates)
    return config, chosen_base, max_crap, commit, diff_lines


@dataclass
class _Measured:
    versions: dict[str, str] = field(default_factory=dict)
    gates: list[GateResult] = field(default_factory=list)
    metrics: list[FunctionMetric] = field(default_factory=list)
    clones: list[Clone] = field(default_factory=list)
    violations: list[DepViolation] = field(default_factory=list)
    exit_code: int = PASSED
    mutation: MutationOutcome | None = None
    secrets: SecretLedger | None = None
    loaded_waivers: list[WaiverRow] = field(default_factory=list)
    baseline: SuiteRun | None = None
    diff_coverage: DiffCoverage | None = None
    test_smells: tuple[TestSmell, ...] | None = None
    cognitive: list[CognitiveFunction] = field(default_factory=list)
    supply: SupplyReport | None = None
    security: SecurityReport | None = None
    typing: TypingJson | None = None
    dead_code: DeadSection | None = None
    memo: SuiteMemo = field(default_factory=lambda: SuiteMemo(False))


@dataclass(frozen=True)
class _CheckContext:
    """O que todo gate pode ler: vem do `run_check` e não muda entre gates."""

    cwd: Path
    config: Config
    base: str
    diff_lines: dict[str, set[int]]
    max_crap: float
    coverage_file: Path | None
    out_dir: Path
    max_workers: int | None
    dry_fail: bool
    max_new_clones: int | None


def _measure(context: _CheckContext, gates: list[str]) -> _Measured:
    state = _Measured()
    memo = SuiteMemo(want_lcov="coverage" in gates, want_json="crap" in gates)
    state.memo = memo
    try:
        for gate in gates:
            if _skipped_without_code(state, gate, context.cwd, context.config):
                continue
            _absorb(state, gate, context)
    finally:
        memo.close()
    return state


def _skipped_without_code(state: _Measured, gate: str, cwd: Path, config: Config) -> bool:
    """Sem código no include, crap e coverage não têm o que medir: ⏭️ e exit 0."""
    if gate not in _NEEDS_CODE:
        return False
    if detect_languages(cwd, config.include, config.exclude):
        return False
    _record(state, GateResult(gate, "not_run", msg("check.no_code")), PASSED, {})
    return True


def _absorb(state: _Measured, gate: str, context: _CheckContext) -> None:
    handler = _HANDLERS.get(gate)
    if handler is None:
        _record(
            state,
            GateResult(gate, "not_run", _unknown_gates_msg((gate,))),
            CONFIG_OR_TOOL,
            {},
        )
        return
    handler(state, context)


def _absorb_crap(state: _Measured, context: _CheckContext) -> None:
    result, metrics, code, versions, baseline = run_crap_gate(
        cwd=context.cwd,
        config=context.config,
        diff_lines=context.diff_lines,
        max_crap=context.max_crap,
        coverage_file=context.coverage_file,
        memo=state.memo,
        base=context.base,
    )
    state.metrics = metrics
    state.baseline = baseline
    _record(state, result, code, versions)


def _absorb_dry(state: _Measured, context: _CheckContext) -> None:
    result, found, code, versions = run_dry_gate(
        cwd=context.cwd,
        config=context.config,
        diff_lines=context.diff_lines,
        dry_fail=context.dry_fail,
        max_new_clones=context.max_new_clones,
    )
    state.clones = found
    _record(state, result, code, versions)


def _absorb_test_smells(state: _Measured, context: _CheckContext) -> None:
    result, smells, code, versions = run_test_smells_gate(
        context.cwd, context.config, context.diff_lines
    )
    state.test_smells = smells
    _record(state, result, code, versions)


def _absorb_deps(state: _Measured, context: _CheckContext) -> None:
    result, code, versions, found = run_deps_gate(
        context.cwd, context.config, set(context.diff_lines)
    )
    state.violations = found
    _record(state, result, code, versions)


def _absorb_mutate(state: _Measured, context: _CheckContext) -> None:
    mutation = run_mutate_gate(
        cwd=context.cwd,
        config=context.config,
        diff_lines=mutation_lines(
            context.cwd,
            context.base,
            context.diff_lines,
            context.config.runtime_annotation_globs,
        ),
        out_dir=context.out_dir,
        max_workers=context.max_workers,
        baseline=state.baseline,
    )
    state.mutation = mutation
    _record(state, mutation.result, mutation.exit_code, mutation.versions)


def _absorb_coverage(state: _Measured, context: _CheckContext) -> None:
    outcome = run_coverage_gate(
        context.cwd, context.config, context.base, context.coverage_file, state.memo
    )
    state.diff_coverage = outcome.diff_coverage
    _record(state, outcome.result, outcome.exit_code, outcome.versions)


def _absorb_cognitive(state: _Measured, context: _CheckContext) -> None:
    result, found, code, versions = run_cognitive_gate(
        context.cwd, context.config, context.diff_lines
    )
    state.cognitive = found
    _record(state, result, code, versions)


def _absorb_supply(state: _Measured, context: _CheckContext) -> None:
    result, code, versions, supply = run_supply_gate(
        context.cwd, context.config, context.diff_lines, context.base
    )
    state.supply = supply
    _record(state, result, code, versions)


def _absorb_security(state: _Measured, context: _CheckContext) -> None:
    result, code, versions, security = run_security_gate(
        context.cwd, context.config, context.base, context.diff_lines
    )
    state.security = security
    _record(state, result, code, versions)


def _absorb_typing(state: _Measured, context: _CheckContext) -> None:
    result, code, versions, found = run_typing_gate(
        context.cwd, context.config, context.diff_lines
    )
    state.typing = found
    _record(state, result, code, versions)


def _absorb_secrets(state: _Measured, context: _CheckContext) -> None:
    outcome = run_secrets_gate(
        cwd=context.cwd, config=context.config, diff_lines=context.diff_lines
    )
    state.secrets = outcome.ledger
    _record(state, outcome.result, outcome.exit_code, outcome.versions)


def _absorb_dead_code(state: _Measured, context: _CheckContext) -> None:
    _record_dead(state, run_dead_code_gate(context.cwd, context.config, context.diff_lines))


_HANDLERS: dict[str, Callable[[_Measured, _CheckContext], None]] = {
    "crap": _absorb_crap,
    "dry": _absorb_dry,
    "test_smells": _absorb_test_smells,
    "deps": _absorb_deps,
    "mutate": _absorb_mutate,
    "coverage": _absorb_coverage,
    "cognitive": _absorb_cognitive,
    "supply": _absorb_supply,
    "security": _absorb_security,
    "typing": _absorb_typing,
    "secrets": _absorb_secrets,
    "dead_code": _absorb_dead_code,
}

KNOWN_GATES: tuple[str, ...] = tuple(_HANDLERS)


def unknown_gates(gates: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(gate for gate in gates if gate not in _HANDLERS))


def _unknown_gates_msg(bad: tuple[str, ...]) -> Text:
    shown = ", ".join('""' if gate == "" else gate for gate in bad)
    return msg("cli.unknown_gates", gates=shown, available=", ".join(KNOWN_GATES))


def _record_dead(state: _Measured, advisory: WarningOnly) -> None:
    state.gates.append(advisory.as_gate())
    state.versions.update(dict(advisory.versions))
    state.dead_code = advisory.section


def _record(
    state: _Measured,
    result: GateResult,
    code: int,
    versions: dict[str, str],
) -> None:
    state.gates.append(result)
    state.versions.update(versions)
    state.exit_code = _worse(state.exit_code, code)


def _assemble(
    measured: _Measured,
    commit: str,
    base: str,
    diff_lines: dict[str, set[int]],
    max_crap: float,
    command: str,
    churn: ChurnSection,
) -> Report:
    focus = files_by_risk(measured.metrics, measured.clones, set(diff_lines))
    survivors: list[SurvivorRow] = []
    summary = None
    waivers = measured.loaded_waivers
    if measured.mutation is not None:
        survivors = measured.mutation.survivors
        summary = measured.mutation.summary
        waivers = measured.mutation.waivers
        focus = focus_with_survivors(focus, survivors)
    return Report(
        schema_version=1,
        commit=commit,
        base=base,
        generated_at=datetime.now(timezone.utc).isoformat(),
        tool_versions=measured.versions,
        gates=measured.gates,
        focus=focus,
        top_crap=[metric_row(item) for item in top_changed_crap(measured.metrics)],
        old_debt=[metric_row(item) for item in informational_debt(measured.metrics, max_crap)],
        dependencies=violation_rows(measured.violations, in_diff=True),
        old_dependencies=violation_rows(measured.violations, in_diff=False),
        clones=measured.clones,
        reproduce=command,
        exit_code=measured.exit_code,
        waivers=waivers,
        survivors=survivors,
        mutation=summary,
        diff_coverage=measured.diff_coverage,
        test_smells=measured.test_smells,
        cognitive=measured.cognitive,
        churn=churn,
        supply=measured.supply,
        security=measured.security,
        typing=measured.typing,
        secrets=measured.secrets,
        dead_code=measured.dead_code,
    )


def _load_idle_waivers(
    cwd: Path,
    base: str,
    command: str,
    gates: list[str],
) -> list[WaiverRow] | Report:
    try:
        return [item.as_dict() for item in load_waivers(cwd)]
    except WaiverError as exc:
        return _fail_early(CONFIG_OR_TOOL, reason(exc), base, command, gates)


def _worse(current: int, incoming: int) -> int:
    return incoming if incoming > current else current


def _fail_early(
    exit_code: int,
    why: Text,
    base: str | None,
    reproduce: str,
    gates: list[str],
) -> Report:
    return Report(
        schema_version=1,
        commit="",
        base=base or "",
        generated_at=datetime.now(timezone.utc).isoformat(),
        tool_versions={},
        gates=[GateResult(name, "not_run", why) for name in gates],
        focus=[],
        top_crap=[],
        reproduce=reproduce,
        exit_code=exit_code,
    )
