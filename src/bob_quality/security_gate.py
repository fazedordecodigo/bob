from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from bob_quality.adapters.bandit import BanditParseError
from bob_quality.adapters.semgrep import SemgrepParseError
from bob_quality.config import Config
from bob_quality.diff import GitError, WorktreeDiff, changed_lines, function_is_changed
from bob_quality.exit_codes import CONFIG_OR_TOOL, GATE_FAILED, PASSED
from bob_quality.messages import Text, joined, msg, reason
from bob_quality.models import (
    Fail,
    Finding,
    GateResult,
    GateStatus,
    Judged,
    Measured,
    OffDiff,
    SecurityReport,
    Severity,
    Unmeasured,
    Waived,
    Warn,
)
from bob_quality.security_scanners import (
    DetachedHead,
    InPlace,
    ScanContext,
    Scanner,
    distribution_version,
    scanners_for,
)
from bob_quality.waivers import Waiver, load_waivers

_SCAN_TIMEOUT = 180
_SCAN_DETAIL_LIMIT = 400
_PARSE_ERRORS = (BanditParseError, SemgrepParseError)


@dataclass(frozen=True)
class _JudgedRow:
    kind: type[Judged]
    status: GateStatus
    rank: int


_JUDGED: tuple[_JudgedRow, ...] = (
    _JudgedRow(Fail, "failed", 2),
    _JudgedRow(Warn, "warn", 1),
    _JudgedRow(Waived, "passed", 0),
    _JudgedRow(OffDiff, "passed", 0),
)
_RANK = {row.kind: row.rank for row in _JUDGED}
_STATUS_BY_RANK = {row.rank: row.status for row in _JUDGED}


@dataclass(frozen=True)
class FailSeverities:
    values: frozenset[Severity]

    def fails(self, severity: Severity) -> bool:
        return severity in self.values


class _PrepError(Exception):
    def __init__(self, detail: str) -> None:
        self.detail = detail


@dataclass(frozen=True)
class _DiffScope:
    worktree: dict[str, set[int]]
    head: dict[str, set[int]]
    detached: frozenset[str] = frozenset()

    def for_tool(self, tool: str) -> dict[str, set[int]]:
        return self.head if tool in self.detached else self.worktree


def run_security_gate(
    cwd: Path,
    config: Config,
    base: str,
    diff_lines: dict[str, set[int]],
) -> tuple[GateResult, int, dict[str, str], SecurityReport]:
    waivers = tuple(load_waivers(cwd))
    policy = FailSeverities(frozenset(Severity(label) for label in config.fail_severities))
    rows = scanners_for(config.languages)
    baseline, baseline_error = _baseline(cwd, base, rows)
    scans = tuple(_scan_row(cwd, config, row, baseline, baseline_error) for row in rows)
    detached_tools = frozenset(row.tool for row in rows if isinstance(row.root, DetachedHead))
    scope = _DiffScope(diff_lines, _head_diff_lines(cwd, base, diff_lines, detached_tools), detached_tools)
    return _fold(scans, diff_lines, policy, waivers, scope=scope)


def _head_diff_lines(
    cwd: Path,
    base: str,
    diff_lines: dict[str, set[int]],
    detached_tools: frozenset[str],
) -> dict[str, set[int]]:
    if not detached_tools or not isinstance(diff_lines, WorktreeDiff):
        return diff_lines
    try:
        return changed_lines(cwd, base)
    except GitError:
        return diff_lines


def judge(
    finding: Finding,
    diff_lines: dict[str, set[int]],
    policy: FailSeverities,
    waivers: tuple[Waiver, ...],
) -> Judged:
    start = min(finding.line, finding.end_line)
    end = max(finding.line, finding.end_line)
    on_diff = function_is_changed(finding.file, start, end, diff_lines)
    specific = _waiver(waivers, _specific_id(finding))
    if specific is not None:
        return Waived(finding, specific.reason)
    if not on_diff:
        return OffDiff(finding)
    broad = _waiver(waivers, _broad_id(finding))
    if broad is not None:
        return Waived(finding, broad.reason)
    if policy.fails(finding.severity):
        return Fail(finding)
    return Warn(finding)


def security_verdict(judged: tuple[Judged, ...]) -> tuple[GateResult, int]:
    if not judged:
        return GateResult("security", "passed"), PASSED
    worst = max(_RANK[type(item)] for item in judged)
    status = _STATUS_BY_RANK[worst]
    exit_code = GATE_FAILED if status == "failed" else PASSED
    return GateResult("security", status, _verdict_reason(judged, status)), exit_code


def _verdict_reason(judged: tuple[Judged, ...], status: GateStatus) -> Text | None:
    if status == "failed":
        return msg("security.failed", count=sum(isinstance(item, Fail) for item in judged))
    if status == "warn":
        return msg("security.warn", count=sum(isinstance(item, Warn) for item in judged))
    return None


def _broad_id(finding: Finding) -> str:
    return f"sast:{finding.tool}:{finding.rule}"


def _specific_id(finding: Finding) -> str:
    return f"{_broad_id(finding)}:{finding.file}:{finding.line}"


def _waiver(waivers: tuple[Waiver, ...], waiver_id: str) -> Waiver | None:
    for waiver in waivers:
        if waiver.id == waiver_id:
            return waiver
    return None


def _baseline(
    cwd: Path, base: str, rows: tuple[Scanner, ...]
) -> tuple[str | None, Text | None]:
    if not any(row.needs_baseline for row in rows):
        return None, None
    try:
        return _merge_base(cwd, base), None
    except _PrepError as exc:
        return None, msg("security.worktree_failed", detail=exc.detail)


def _merge_base(cwd: Path, base: str) -> str:
    completed = _git(cwd, "merge-base", "--end-of-options", base, "HEAD")
    if completed.returncode != 0:
        raise _PrepError(_git_detail(completed))
    return completed.stdout.strip()


def _scan_row(
    cwd: Path,
    config: Config,
    row: Scanner,
    baseline: str | None,
    baseline_error: Text | None,
) -> Measured | Unmeasured:
    if not row.installed():
        if row.runner is None:
            return Unmeasured(row.tool, msg("tool.missing", tool=row.tool))
        return Unmeasured(row.tool, msg("security.runner_missing", runner=row.runner))
    if row.needs_baseline and baseline is None:
        return Unmeasured(row.tool, baseline_error or msg("security.worktree_failed", detail=""))
    opened = _scan_root(row.root, cwd)
    try:
        try:
            root = next(opened)
        except _PrepError as exc:
            return Unmeasured(row.tool, msg("security.worktree_failed", detail=exc.detail))
        return _scan_at(root, config, row, baseline or "")
    finally:
        opened.close()


def _scan_root(plan: InPlace | DetachedHead, cwd: Path) -> Iterator[Path]:
    yield from _ROOT_OPEN[type(plan)](cwd)


def _in_place(cwd: Path) -> Iterator[Path]:
    yield cwd


def _detached(cwd: Path) -> Iterator[Path]:
    parent = Path(tempfile.mkdtemp(prefix="bob-semgrep-")).resolve()
    root = parent / "head"
    try:
        completed = _git(cwd, "worktree", "add", "--detach", str(root), "HEAD")
        if completed.returncode != 0:
            raise _PrepError(_git_detail(completed))
        try:
            yield root
        finally:
            _git(cwd, "worktree", "remove", "--force", str(root))
            _git(cwd, "worktree", "prune")
    finally:
        shutil.rmtree(parent, ignore_errors=True)


_ROOT_OPEN = {
    InPlace: _in_place,
    DetachedHead: _detached,
}


def _tool_version(row: Scanner) -> str:
    return row.pinned_version or distribution_version(row.distribution) or ""


def _scan_at(root: Path, config: Config, row: Scanner, baseline: str) -> Measured | Unmeasured:
    targets = _targets(root, config.include)
    blocked = _blocked(root, row, targets)
    if blocked is not None:
        return Unmeasured(row.tool, blocked)
    version = _tool_version(row)
    if not targets:
        return Measured(row.tool, version, ())
    with _empty_ini() as ini:
        ctx = ScanContext(
            exclude=tuple(config.exclude),
            targets=targets,
            merge_base=baseline,
            scan_root=root,
            empty_ini=ini,
            suffixes=row.suffixes or (),
        )
        try:
            completed = subprocess.run(
                row.argv(ctx),
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=_SCAN_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Unmeasured(row.tool, msg("tool.detail", tool=row.tool, detail=str(exc)))
    if completed.returncode not in row.measurement_exits:
        return Unmeasured(
            row.tool,
            msg("tool.detail", tool=row.tool, detail=_scan_exit_detail(completed, root)),
        )
    try:
        findings = row.parse(completed.stdout, root)
    except _PARSE_ERRORS as exc:
        return Unmeasured(row.tool, reason(exc))
    return Measured(row.tool, version, findings)


def _rules_ready(directory: Path) -> bool:
    return directory.is_dir() and any(
        path.is_file() and path.suffix in {".yml", ".yaml"} for path in directory.rglob("*")
    )


def _blocked(root: Path, row: Scanner, targets: tuple[str, ...]) -> Text | None:
    if row.rules_dir is not None and not _rules_ready(root / row.rules_dir):
        return msg("security.rules_missing")
    if row.ignore_file is not None and _ignore_file_present(root, targets, row.ignore_file):
        return msg("security.ignore_file", file=row.ignore_file)
    return None


def _ignore_file_present(root: Path, targets: tuple[str, ...], name: str) -> bool:
    nested = (path for target in targets for path in (root / target).rglob(name))
    return (root / name).is_file() or any(path.is_file() for path in nested)


def _targets(root: Path, include: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(item for item in include if (root / item).exists())


@contextmanager
def _empty_ini() -> Iterator[Path]:
    parent = Path(tempfile.mkdtemp(prefix="bob-bandit-"))
    path = parent / "empty.ini"
    path.write_text("#\n")
    try:
        yield path
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def _fold(
    scans: tuple[Measured | Unmeasured, ...],
    diff_lines: dict[str, set[int]],
    policy: FailSeverities,
    waivers: tuple[Waiver, ...],
    *,
    scope: _DiffScope | None = None,
) -> tuple[GateResult, int, dict[str, str], SecurityReport]:
    measured, missed = _partition(scans)
    if not measured:
        return _nothing_measured(missed)
    active = scope if scope is not None else _DiffScope(diff_lines, diff_lines)
    judged = _ordered(_judge_all(measured, active, policy, waivers))
    result, code = security_verdict(judged)
    if missed:
        result, code = _note_dropped(result, code, [item.reason for item in missed])
    return result, code, _versions(measured), SecurityReport(judged, _tool_names(missed))


def _partition(
    scans: tuple[Measured | Unmeasured, ...],
) -> tuple[tuple[Measured, ...], tuple[Unmeasured, ...]]:
    measured = tuple(item for item in scans if isinstance(item, Measured))
    missed = tuple(item for item in scans if isinstance(item, Unmeasured))
    return measured, missed


def _nothing_measured(
    missed: tuple[Unmeasured, ...],
) -> tuple[GateResult, int, dict[str, str], SecurityReport]:
    return (
        GateResult("security", "not_run", _join([item.reason for item in missed])),
        CONFIG_OR_TOOL,
        {},
        SecurityReport((), _tool_names(missed)),
    )


def _judge_all(
    measured: tuple[Measured, ...],
    scope: _DiffScope,
    policy: FailSeverities,
    waivers: tuple[Waiver, ...],
) -> list[Judged]:
    return [
        judge(finding, scope.for_tool(item.tool), policy, waivers)
        for item in measured
        for finding in item.findings
    ]


def _versions(measured: tuple[Measured, ...]) -> dict[str, str]:
    return {item.tool: item.version for item in measured if item.version}


def _tool_names(missed: tuple[Unmeasured, ...]) -> tuple[str, ...]:
    return tuple(item.tool for item in missed)


def _ordered(judged: list[Judged]) -> tuple[Judged, ...]:
    return tuple(
        sorted(judged, key=lambda item: (-_RANK[type(item)], item.finding.file, item.finding.line))
    )


def _note_dropped(
    result: GateResult, code: int, skipped: list[Text]
) -> tuple[GateResult, int]:
    note = _join(skipped)
    if result.status == "failed":
        detail = msg("probe.joined", first=result.reason, second=note) if result.reason else note
        return GateResult("security", "failed", detail), code
    if code != PASSED:
        return result, code
    return GateResult("security", "warn", note), code


def _join(parts: list[Text]) -> Text:
    if not parts:
        return msg("tool.missing", tool="security")
    return joined(parts)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _last_line(text: str) -> str:
    lines = text.strip().splitlines()
    return lines[-1].strip() if lines else ""


def _git_detail(completed: subprocess.CompletedProcess[str]) -> str:
    return _last_line(completed.stderr or completed.stdout) or f"exit {completed.returncode}"


def _scan_exit_detail(completed: subprocess.CompletedProcess[str], root: Path) -> str:
    detail = f"exit {completed.returncode}"
    cause = _scanner_error(completed.stdout) or _last_line(completed.stderr or "")
    cause = cause.replace(f"{root}{os.sep}", "")
    if not cause:
        return detail
    if len(cause) > _SCAN_DETAIL_LIMIT:
        cause = cause[:_SCAN_DETAIL_LIMIT] + "…"
    return f"{detail}: {cause}"


def _scanner_error(stdout: str | None) -> str:
    """Primeiro item de `errors` do JSON do scanner; o stderr do semgrep só traz o log do uvx."""
    try:
        payload = json.loads(stdout)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    errors = payload.get("errors") if isinstance(payload, dict) else None
    first = errors[0] if isinstance(errors, list) and errors else None
    if not isinstance(first, dict):
        return ""
    text = first.get("message") or first.get("reason")
    return " ".join(text.split()) if isinstance(text, str) else ""
