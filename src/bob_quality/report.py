"""Renderiza o relatório schema v1 em `.bob/report.md` e `report.json`."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import cast, get_args

from bob_quality.churn import (
    ChurnMeasured,
    ChurnSection,
    ChurnUnavailable,
    ChurnWindow,
    FileChurn,
    Hotspot,
)
from bob_quality.config import ConfigError
from bob_quality.exit_codes import (
    BASELINE_BROKEN,
    CONFIG_OR_TOOL,
    GATE_FAILED,
    PASSED,
    UNWAIVED_SURVIVOR,
)
from bob_quality.messages import Language, Message, Text, msg, render
from bob_quality.models import (
    Advisory,
    Clone,
    CognitiveFunction,
    DeadSection,
    DebtRow,
    DepViolation,
    DiagnosticFindingJson,
    DiffCoverage,
    DiffLine,
    EscapeFindingJson,
    Fail,
    Finding,
    FocusRow,
    FunctionMetric,
    GateResult,
    GateStatus,
    Judged,
    KnipKind,
    LanguageDiff,
    LedgerRow,
    MetricRow,
    MissingPackage,
    MutantStatus,
    MutationSummary,
    NoCoverage,
    OffDiff,
    PythonDead,
    Report,
    RowBlock,
    RowWarn,
    RowWaived,
    SavedTyping,
    SecretLedger,
    SecretRow,
    SecurityReport,
    Severity,
    SupplyFinding,
    SupplyReport,
    SupplyRow,
    SurvivorRow,
    TestSmell,
    TypeScriptDead,
    TypingJson,
    TypingFindingRow,
    UncoveredFunction,
    UndeclaredImport,
    UnverifiedAdvisory,
    UnverifiedExistence,
    VultureKind,
    Warn,
    Waived,
    WaivedSecret,
    WaiverRow,
    flatten_uncovered,
)
from bob_quality.test_smells import waiver_id

JSON_LANGUAGE: Language = "en"
_VULTURE_KIND: dict[str, VultureKind] = {kind: kind for kind in get_args(VultureKind)}
_KNIP_KIND: dict[str, KnipKind] = {kind: kind for kind in get_args(KnipKind)}
_GATE_STATUS: dict[str, GateStatus] = {status: status for status in get_args(GateStatus)}
_MUTANT_STATUS: dict[str, MutantStatus] = {status: status for status in get_args(MutantStatus)}

GATE_MARK: dict[GateStatus, str] = {
    "passed": "✅",
    "warn": "⚠️",
    "failed": "❌",
    "not_run": "⏭️",
}

STATUS_LABEL: dict[GateStatus, Message] = {
    "passed": msg("status.passed"),
    "warn": msg("status.warn"),
    "failed": msg("status.failed"),
    "not_run": msg("status.not_run"),
}


def write_report(report: Report, out_dir: Path, fmt: str, lang: Language) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    if fmt in {"json", "both"}:
        (out_dir / "report.json").write_text(json.dumps(to_json(report), indent=2) + "\n")
    if fmt in {"md", "both"}:
        (out_dir / "report.md").write_text(to_markdown(report, lang))


def to_json(report: Report) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": report.schema_version,
        "commit": report.commit,
        "base": report.base,
        "generated_at": report.generated_at,
        "tool_versions": report.tool_versions,
        "gates": [
            {"name": gate.name, "status": gate.status, "reason": _json_reason(gate.reason)}
            for gate in report.gates
        ],
        "focus": report.focus,
        "top_crap": report.top_crap,
        "old_debt": report.old_debt,
        "dependencies": _json_dependencies(report.dependencies),
        "old_dependencies": _json_dependencies(report.old_dependencies),
        "clones": [clone_row(clone) for clone in report.clones],
        "waivers": report.waivers,
        "survivors": report.survivors,
        "mutation": report.mutation,
        **_smell_field(report),
        **_supply_field(report),
    }
    _put_diff_reports(payload, report)
    _json_tail(payload, report)
    return payload


def _smell_field(report: Report) -> dict[str, object]:
    if report.test_smells is None:
        return {}
    return {"test_smells": [smell_row(smell) for smell in report.test_smells]}


def _secrets_fields(report: Report) -> dict[str, object]:
    if report.secrets is None:
        return {}
    return {
        "secrets": [secret_row(row) for row in report.secrets.blocking],
        "secrets_waived": [waived_secret_row(item) for item in report.secrets.waived],
    }


def _json_tail(payload: dict[str, object], report: Report) -> None:
    if report.typing is not None:
        payload["typing"] = report.typing
    payload.update(_secrets_fields(report))
    if _cognitive_requested(report):
        payload["cognitive"] = [cognitive_row(item) for item in report.cognitive]
    if report.dead_code is not None:
        payload["dead_code"] = {"symbols": [dead_row(row) for row in report.dead_code.rows]}
    if report.security is not None:
        payload["security"] = _security_json(report.security)
    payload["churn"] = _churn_json(report.churn)
    payload["reproduce"] = report.reproduce
    payload["exit_code"] = report.exit_code


def _put_diff_reports(payload: dict[str, object], report: Report) -> None:
    if report.diff_coverage is not None:
        payload["diff_coverage"] = _diff_coverage_json(report.diff_coverage)


def _diff_coverage_json(coverage: DiffCoverage) -> dict[str, object]:
    payload: dict[str, object] = {}
    for item in coverage.languages:
        payload[item.language] = item.percent
    payload["uncovered"] = [
        {"file": row.file, "line": row.line} for row in flatten_uncovered(coverage)
    ]
    return payload


def _json_reason(reason: Text | None) -> str | None:
    if reason is None:
        return None
    return render(reason, JSON_LANGUAGE)


def _json_dependencies(items: list[dict[str, object]]) -> list[dict[str, object]]:
    return [_json_dependency(item) for item in items]


def _json_dependency(item: dict[str, object]) -> dict[str, object]:
    row = dict(item)
    rule = row.get("rule")
    if isinstance(rule, Message):
        row["rule"] = render(rule, JSON_LANGUAGE)
    return row


def to_markdown(report: Report, lang: Language) -> str:
    lines: list[Text] = [msg("report.title"), ""]
    if report.waivers or report.mutation is not None:
        lines.extend(_waiver_section(report.waivers))
    lines.extend(_header(report))
    lines.extend(_verdict_lines(report))
    lines.extend(_focus_lines(report))
    lines.extend(_crap_lines(report))
    lines.extend(_debt_lines(report))
    lines.extend(_dependency_lines(report))
    lines.extend(["", msg("report.clones"), ""])
    lines.extend(_clone_lines(report))
    lines.extend(_survivor_lines(report, lang))
    lines.extend(_no_coverage_lines(report))
    lines.extend(_diff_coverage_lines(report))
    lines.extend(_test_smell_lines(report))
    lines.extend(supply_lines(report))
    lines.extend(_types_lines(report))
    lines.extend(_secrets_lines(report))
    lines.extend(_cognitive_lines(report))
    lines.extend(_dead_lines(report))
    lines.extend(_security_lines(report))
    lines.extend(_churn_lines(report.churn))
    lines.extend(_footer(report, lang))
    return "\n".join(render(line, lang) for line in lines)


def _header(report: Report) -> list[Text]:
    return [
        f"- Commit: `{report.commit}`",
        f"- Base: `{report.base}`",
        msg("report.date", value=report.generated_at),
        msg("report.tools", value=_tools(report.tool_versions)),
        "",
    ]


def _verdict_lines(report: Report) -> list[Text]:
    lines: list[Text] = [msg("report.verdict"), ""]
    for gate in report.gates:
        lines.append(_verdict_line(gate))
    return lines


def _verdict_line(gate: GateResult) -> Message:
    mark = GATE_MARK[gate.status]
    status = STATUS_LABEL[gate.status]
    if gate.reason:
        return msg(
            "report.gate_reason", mark=mark, name=gate.name, status=status, reason=gate.reason
        )
    return msg("report.gate", mark=mark, name=gate.name, status=status)


def _focus_lines(report: Report) -> list[Text]:
    lines: list[Text] = ["", msg("report.focus"), ""]
    if not report.focus:
        lines.append(msg("report.no_focus"))
        return lines
    for item in report.focus:
        key = "report.focus_item_clone" if item.get("clone") else "report.focus_item"
        lines.append(msg(key, file=item["file"], risk=item["risk"]))
    return lines


def _crap_lines(report: Report) -> list[Text]:
    lines: list[Text] = ["", msg("report.top_crap"), ""]
    if not report.top_crap:
        lines.append(msg("report.no_top_crap"))
        return lines
    lines.append(msg("report.crap_header"))
    lines.append("|---|---|---:|---:|---:|---|")
    lines.extend(_crap_row(fn) for fn in report.top_crap)
    return lines


def _crap_row(fn: MetricRow) -> str:
    loc = f"{fn['file']}:{fn['start_line']}"
    cov = f"{float(fn['coverage']) * 100:.0f}%"
    delta = "—" if fn.get("delta") is None else fn["delta"]
    return f"| {fn['name']} | {loc} | {fn['cc']} | {cov} | {fn['crap']} | {delta} |"


def _debt_lines(report: Report) -> list[Text]:
    if not report.old_debt:
        return []
    lines: list[Text] = ["", msg("report.old_debt"), ""]
    for fn in report.old_debt:
        loc = f"{fn['file']}:{fn['start_line']}"
        lines.append(msg("report.old_debt_item", name=fn["name"], loc=loc, crap=fn["crap"]))
    return lines


def _survivor_lines(report: Report, lang: Language) -> list[Text]:
    if report.mutation is None:
        return []
    lines: list[Text] = ["", msg("report.survivors"), ""]
    if not report.survivors:
        lines.append(msg("report.no_survivors"))
        return lines
    lines.append(msg("report.survivor_header"))
    lines.append("|---|---|---|---|---|")
    for item in report.survivors:
        lines.append(_survivor_row(item, lang))
    return lines


def _no_coverage_lines(report: Report) -> list[Text]:
    uncovered = report.mutation.get("no_coverage") if report.mutation else None
    if uncovered is None:
        return []
    lines: list[Text] = ["", msg("report.no_coverage"), ""]
    if not uncovered["functions"]:
        lines.append(msg("report.no_uncovered"))
        return lines
    lines.extend([msg("report.uncovered_total", total=uncovered["total"]), ""])
    lines.extend([msg("report.uncovered_header"), "|---|---|---:|"])
    for row in uncovered["functions"]:
        lines.append(f"| {row['function']} | {row['file']} | {row['count']} |")
    return lines


def _diff_coverage_lines(report: Report) -> list[Text]:
    gate = _gate_named(report, "coverage")
    if gate is None:
        return []
    lines: list[Text] = ["", msg("report.diff_coverage"), ""]
    coverage = report.diff_coverage
    if coverage is None or not coverage.languages:
        if gate.reason:
            lines.append(gate.reason)
        return lines
    lines.extend([msg("report.diff_header"), "|---|---:|"])
    for item in coverage.languages:
        lines.append(f"| {item.language} | {item.percent:.2f}% |")
    for row in flatten_uncovered(coverage):
        lines.append(f"- `{row.file}:{row.line}`")
    return lines


def _survivor_row(item: SurvivorRow, lang: Language) -> str:
    target = item.get("target")
    first = "`" + target.replace("|", "\\|") + "`" if target else "—"
    waiver = item.get("waiver") or "—"
    operator = (item.get("operator") or "—").replace("|", "\\|")
    return (
        f"| {first} | {item['function']} | {render(_survivor_location(item), lang)} | {operator} | {waiver} |"
    )


def _survivor_location(item: SurvivorRow) -> Text:
    location = f"{item['file']}:{item['line']}"
    if item.get("blocking") is False and not item.get("waiver"):
        return msg("report.survivor_outside_diff", location=location)
    return location


def _waiver_section(waivers: list[WaiverRow]) -> list[Text]:
    lines: list[Text] = ["## Waivers", ""]
    if not waivers:
        lines.append(msg("report.no_waivers"))
        lines.append("")
        return lines
    lines.append(msg("report.waiver_header"))
    lines.append("|---|---|---|---|")
    for item in waivers:
        target = _md_code(item.get("id", ""))
        reason = _md_text(item.get("reason", ""))
        author = _md_text(item.get("author", ""))
        when = _md_text(item.get("date", ""))
        lines.append(f"| {target} | {reason} | {author} | {when} |")
    lines.append("")
    return lines


def _test_smell_lines(report: Report) -> list[Text]:
    if report.test_smells is None:
        return []
    lines: list[Text] = ["", msg("report.test_smells"), ""]
    if report.test_smells:
        lines.append(msg("report.test_smell_header"))
        lines.append("|---|---|")
        lines.extend(_test_smell_row(smell) for smell in report.test_smells)
        return lines
    gate = _gate_named(report, "test_smells")
    if gate is not None and gate.status == "not_run" and gate.reason:
        lines.append(gate.reason)
        return lines
    lines.append(msg("report.no_test_smells"))
    return lines


def _test_smell_row(smell: TestSmell) -> str:
    reason = (smell.waiver or "—").replace("|", "\\|")
    return f"| `{waiver_id(smell)}` | {reason} |"


def _cognitive_lines(report: Report) -> list[Text]:
    if not _cognitive_requested(report):
        return []
    lines: list[Text] = ["", msg("report.cognitive"), ""]
    lines.extend(_cognitive_body(report))
    return lines


def _cognitive_body(report: Report) -> list[Text]:
    gate = _gate_named(report, "cognitive")
    if gate is not None and gate.status == "not_run":
        return [msg("report.cognitive_not_run", reason=gate.reason or "")]
    if not report.cognitive:
        return [msg("report.cognitive_none")]
    lines: list[Text] = [msg("report.cognitive_header"), "|---|---|---:|---|---|"]
    lines.extend(_cognitive_row(item) for item in report.cognitive)
    return lines


def _cognitive_row(item: CognitiveFunction) -> Message:
    return msg(
        "report.cognitive_row",
        name=item.name,
        loc=f"{item.file}:{item.start_line}-{item.end_line}",
        score=item.score,
        language=item.language,
        waiver=item.waiver_id(),
    )


def _churn_json(section: ChurnSection) -> dict[str, object]:
    if isinstance(section, ChurnUnavailable):
        return {"kind": "unavailable"}
    if isinstance(section, ChurnMeasured):
        return {
            "kind": "measured",
            "window_days": section.window.days,
            "ends_on": section.window.ends_on.isoformat(),
            "files": [
                {"path": item.path, "commits": item.commits, "relative": item.changed_ratio}
                for item in section.files
            ],
            "hotspots": [
                {
                    "file": row.file,
                    "function": row.function,
                    "start_line": row.start_line,
                    "cc": row.cc,
                    "commits": row.commits,
                    "hotspot": row.hotspot,
                }
                for row in section.hotspots
            ],
            "diffusion": {"files": section.file_count(), "modules": section.module_count()},
        }
    raise AssertionError(type(section))


def _churn_lines(section: ChurnSection) -> list[Text]:
    if isinstance(section, ChurnUnavailable):
        return ["", msg("report.churn"), "", msg("report.churn_unavailable")]
    if isinstance(section, ChurnMeasured):
        return _measured_churn_lines(section)
    raise AssertionError(type(section))


def _measured_churn_lines(section: ChurnMeasured) -> list[Text]:
    lines: list[Text] = [
        "",
        msg("report.churn"),
        "",
        msg(
            "report.churn_window",
            days=section.window.days,
            date=section.window.ends_on.isoformat(),
        ),
        msg(
            "report.churn_diffusion",
            files=section.file_count(),
            modules=section.module_count(),
        ),
    ]
    names = section.module_names()
    if names:
        shown = ", ".join(f"`{name}`" for name in names)
        lines.append(msg("report.churn_modules", names=shown))
    lines.append("")
    if section.files:
        lines.append(msg("report.churn_file_header"))
        lines.append("|---|---:|---:|")
        lines.extend(
            msg(
                "report.churn_file_row",
                path=item.path,
                commits=item.commits,
                relative=_changed_ratio_text(item.changed_ratio),
            )
            for item in section.files
        )
    else:
        lines.append(msg("report.churn_no_files"))
    lines.append("")
    if section.hotspots:
        lines.append(msg("report.churn_hotspot_header"))
        lines.append("|---|---|---:|---:|---:|")
        lines.extend(_hotspot_row(row) for row in section.hotspots)
    else:
        lines.append(msg("report.churn_no_hotspots"))
    return lines


def _changed_ratio_text(value: float | None) -> Text:
    if value is None:
        return msg("report.churn_relative_missing")
    return f"{value:.4f}"


def _hotspot_row(row: Hotspot) -> str:
    return (
        f"| `{row.function}` | `{row.file}:{row.start_line}` | {row.cc} | "
        f"{row.commits} | {row.hotspot} |"
    )


_SECURITY_EFFECT = {
    "fail": "security.effect.fail",
    "warn": "security.effect.warn",
    "waived": "security.effect.waived",
    "off_diff": "security.effect.off_diff",
}


def _security_json(security: SecurityReport) -> dict[str, object]:
    return {
        "findings": [_security_finding(item) for item in security.findings],
        "unmeasured": list(security.unmeasured),
    }


def _security_finding(item: Judged) -> dict[str, object]:
    finding = item.finding
    waiver = item.reason if isinstance(item, Waived) else None
    return {
        "tool": finding.tool,
        "rule": finding.rule,
        "file": finding.file,
        "line": finding.line,
        "end_line": finding.end_line,
        "severity": finding.severity,
        "disposition": item.kind,
        "waiver": waiver,
    }


def _security_lines(report: Report) -> list[Text]:
    security = report.security
    if security is None:
        return []
    lines: list[Text] = ["", msg("report.security"), ""]
    if security.findings:
        lines.append(msg("report.security_header"))
        lines.append("|---|---|---|---|---|---|")
        lines.extend(_security_row(item) for item in security.findings)
        return lines
    if security.unmeasured:
        gate = _gate_named(report, "security")
        if gate is not None and gate.reason is not None:
            lines.append(gate.reason)
            return lines
    lines.append(msg("report.security_none"))
    return lines


def _security_row(item: Judged) -> Message:
    finding = item.finding
    if finding.line == finding.end_line:
        location = f"{finding.file}:{finding.line}"
    else:
        location = f"{finding.file}:{finding.line}-{finding.end_line}"
    waiver = "—"
    if isinstance(item, Waived):
        waiver = item.reason.replace("|", "\\|")
    return msg(
        "report.security_row",
        tool=_cell(finding.tool),
        rule=_cell(finding.rule),
        location=_cell(location),
        severity=finding.severity,
        disposition=msg(_SECURITY_EFFECT[item.kind]),
        waiver=waiver,
    )


def _types_lines(report: Report) -> list[Text]:
    found = report.typing
    if found is None:
        return []
    lines: list[Text] = ["", msg("report.types"), ""]
    lines.extend(_type_body(report, found))
    return lines


def _type_body(report: Report, found: TypingJson | SavedTyping) -> list[Text]:
    skipped = _not_run_line(report)
    if skipped is not None:
        return [skipped]
    return _finding_table(found["findings"])


def _not_run_line(report: Report) -> Text | None:
    gate = _gate_named(report, "typing")
    if gate is None or gate.status != "not_run" or gate.reason is None:
        return None
    return msg("report.types_line", reason=gate.reason)


_TypingRow = TypingFindingRow | DiagnosticFindingJson | EscapeFindingJson


def _finding_table(findings: Sequence[_TypingRow]) -> list[Text]:
    if not findings:
        return [msg("report.types_none")]
    rows: list[Text] = [msg("report.types_header"), "|---|---:|---|---|---|"]
    rows.extend(_finding_row(item) for item in findings)
    return rows


def _finding_row(item: _TypingRow) -> str:
    file = _cell(item["file"])
    code = _cell(item["code"])
    waiver = _cell(item["waiver_id"])
    disposition = _cell(item["disposition"])
    return f"| `{file}` | {item['line']} | `{code}` | {disposition} | `{waiver}` |"


_MD_TEXT_ESCAPES = str.maketrans(
    {"\\": "\\\\", "|": "\\|", "`": "\\`", "<": "&lt;", ">": "&gt;"}
)


def _md_line(value: object) -> str:
    return " ".join(str(value).splitlines()).strip()


def _md_text(value: object) -> str:
    """Valor do repositório numa célula de tabela: uma linha, sem pipe, crase nem HTML."""
    return _md_line(value).translate(_MD_TEXT_ESCAPES)


def _md_code(value: object) -> str:
    """Valor do repositório num code span de célula: a cerca é maior que toda sequência de crases."""
    text = _md_line(value).replace("|", "\\|")
    if not text:
        return "``"
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|")


def _secrets_lines(report: Report) -> list[Text]:
    ledger = report.secrets
    if ledger is None:
        return []
    lines: list[Text] = ["", msg("report.secrets"), ""]
    if ledger.blocking:
        lines.extend(_secret_table(ledger.blocking))
    else:
        lines.append(msg("report.no_secrets"))
    if ledger.outside_diff:
        lines.extend(["", msg("report.secrets_outside"), ""])
        lines.extend(_secret_table(ledger.outside_diff))
    if ledger.waived:
        lines.extend(["", msg("report.secrets_waived"), ""])
        lines.extend(_waived_secret_table(ledger.waived))
    return lines


def _secret_table(rows: tuple[SecretRow, ...]) -> list[Text]:
    lines: list[Text] = [msg("report.secrets_header"), "|---|---|---:|---|"]
    lines.extend(_secret_table_row(row) for row in rows)
    return lines


def _secret_table_row(row: SecretRow) -> str:
    return f"| `{row.target()}` | {row.file} | {row.line} | {row.rule_id} |"


def _waived_secret_table(items: tuple[WaivedSecret, ...]) -> list[Text]:
    lines: list[Text] = [msg("report.secrets_waived_header"), "|---|---|---:|---|---|---|"]
    lines.extend(_waived_secret_table_row(item) for item in items)
    return lines


def _waived_secret_table_row(item: WaivedSecret) -> Text:
    row = item.row
    return msg(
        "report.secrets_waived_row",
        target=row.target(),
        file=row.file,
        line=row.line,
        rule=row.rule_id,
        diff=msg("report.secrets_in_diff" if item.in_diff else "report.secrets_off_diff"),
        reason=_cell(item.reason),
    )


def secret_row(row: SecretRow) -> dict[str, object]:
    return {
        "file": row.file,
        "line": row.line,
        "end_line": row.last_line(),
        "rule_id": row.rule_id,
        "waiver_id": row.target(),
    }


def waived_secret_row(item: WaivedSecret) -> dict[str, object]:
    return {**secret_row(item.row), "in_diff": item.in_diff, "reason": item.reason}


def _dead_lines(report: Report) -> list[Text]:
    if report.dead_code is None:
        return []
    lines: list[Text] = ["", msg("report.dead"), ""]
    lines.extend(_dead_body(report, _gate_named(report, "dead_code")))
    return lines


def _dead_body(report: Report, gate: GateResult | None) -> list[Text]:
    if gate is not None and gate.status == "not_run":
        return [msg("report.dead_not_run", reason=gate.reason or "")]
    section = report.dead_code
    if section is None or not section.rows:
        return _dead_empty(gate)
    return [_dead_item(row) for row in section.rows]


def _dead_empty(gate: GateResult | None) -> list[Text]:
    lines = [msg("report.no_dead")]
    if gate is not None and gate.reason:
        lines.append(gate.reason)
    return lines


def _dead_item(row: LedgerRow) -> Message:
    symbol = row.symbol
    return msg(
        "report.dead_item",
        loc=f"{symbol.file}:{symbol.line}",
        kind=msg(f"report.dead_kind.{symbol.kind}"),
        name=symbol.name,
        suffix=_dead_suffix(row),
    )


def _dead_suffix(row: LedgerRow) -> str:
    symbol = row.symbol
    if isinstance(symbol, PythonDead):
        suffix = f" {symbol.confidence}%"
    elif isinstance(symbol, TypeScriptDead):
        suffix = ""
    else:
        raise TypeError(type(symbol).__name__)
    if row.waiver is not None:
        suffix += f" waiver `{row.waiver}`"
    return suffix


def dead_row(row: LedgerRow) -> dict[str, object]:
    symbol = row.symbol
    if isinstance(symbol, PythonDead):
        language = "python"
        confidence: int | None = symbol.confidence
    elif isinstance(symbol, TypeScriptDead):
        language = "typescript"
        confidence = None
    else:
        raise TypeError(type(symbol).__name__)
    return {
        "file": symbol.file,
        "line": symbol.line,
        "name": symbol.name,
        "kind": symbol.kind,
        "language": language,
        "confidence": confidence,
        "waiver": row.waiver,
    }


def _footer(report: Report, lang: Language) -> list[Text]:
    command = f"{report.reproduce} --lang {lang}" if report.reproduce else ""
    return ["", msg("report.reproduce"), "", "```", command, "```", ""]


def smell_row(smell: TestSmell) -> dict[str, object]:
    return {"file": smell.file, "line": smell.line, "rule": smell.rule, "waiver": smell.waiver}


def cognitive_row(item: CognitiveFunction) -> dict[str, object]:
    return {
        "file": item.file,
        "name": item.name,
        "start_line": item.start_line,
        "end_line": item.end_line,
        "score": item.score,
        "language": item.language,
        "waiver_id": item.waiver_id(),
    }


def _cognitive_requested(report: Report) -> bool:
    return any(gate.name == "cognitive" for gate in report.gates)


def clone_row(clone: Clone) -> dict[str, object]:
    return {
        "first_file": clone.first_file,
        "first_start": clone.first_start,
        "first_end": clone.first_end,
        "second_file": clone.second_file,
        "second_start": clone.second_start,
        "second_end": clone.second_end,
        "lines": clone.lines,
        "tokens": clone.tokens,
        "similarity": clone.similarity,
        "kind": clone.kind,
    }


def _dependency_lines(report: Report) -> list[Text]:
    lines: list[Text] = ["", msg("report.dependencies"), ""]
    lines.extend(_dependency_items(report))
    lines.extend(_old_dependency_lines(report))
    return lines


def _dependency_items(report: Report) -> list[Text]:
    gate = _gate_named(report, "deps")
    if gate is None or gate.status == "not_run":
        return [msg("report.deps_not_run")]
    if gate.status == "failed" and not report.dependencies:
        return [msg("report.deps_failed", reason=gate.reason)]
    if not report.dependencies:
        return [msg("report.no_violations")]
    return [_dependency_item(item) for item in report.dependencies]


def _dependency_item(item: dict[str, object]) -> Message:
    return msg(
        "report.dependency_edge",
        origin=item["origin"],
        destination=item["destination"],
        rule=item["rule"],
    )


def _gate_named(report: Report, name: str) -> GateResult | None:
    for gate in report.gates:
        if gate.name == name:
            return gate
    return None


def _old_dependency_lines(report: Report) -> list[Text]:
    if not report.old_dependencies:
        return []
    lines: list[Text] = ["", msg("report.old_dependencies"), ""]
    for item in report.old_dependencies:
        lines.append(msg("report.old_dependency_item", item=_dependency_item(item)))
    return lines


def violation_rows(items: list[DepViolation], *, in_diff: bool) -> list[dict[str, object]]:
    return [violation_row(item) for item in items if item.in_diff is in_diff]


def violation_row(item: DepViolation) -> dict[str, object]:
    return {"origin": item.origin, "destination": item.destination, "rule": item.rule}


def metric_row(metric: FunctionMetric) -> MetricRow:
    return {
        "lang": metric.lang,
        "module": metric.module,
        "name": metric.name,
        "file": metric.file,
        "start_line": metric.start_line,
        "end_line": metric.end_line,
        "cc": metric.cc,
        "coverage": metric.coverage,
        "crap": metric.crap,
        "changed": metric.changed,
        "delta": metric.delta,
    }


def _clone_lines(report: Report) -> list[Text]:
    if report.clones:
        return [_clone_line(clone) for clone in report.clones]
    return [_clone_absent(report)]


def _clone_absent(report: Report) -> Message:
    dry = next((gate for gate in report.gates if gate.name == "dry"), None)
    if dry is not None and dry.status == "passed":
        return msg("report.no_clones")
    if dry is not None and dry.reason:
        return msg("report.clones_not_run_reason", reason=dry.reason)
    return msg("report.clones_not_run")


def _clone_line(clone: Clone) -> Message:
    return msg(
        "report.clone_item",
        left=f"`{clone.first_file}:{clone.first_start}-{clone.first_end}`",
        right=f"`{clone.second_file}:{clone.second_start}-{clone.second_end}`",
        lines=clone.lines,
        tokens=clone.tokens,
        similarity=_similarity(clone),
    )


def _similarity(clone: Clone) -> Text:
    if clone.similarity is not None:
        return f"{clone.similarity * 100:.0f}%"
    if clone.kind == "exact":
        return msg("report.exact")
    if clone.kind:
        return clone.kind
    return "—"


def _tools(versions: dict[str, str]) -> str:
    if not versions:
        return "—"
    return ", ".join(f"{name} {ver}" for name, ver in versions.items())


_SAVED_EXIT_CODES = frozenset(
    {PASSED, GATE_FAILED, BASELINE_BROKEN, UNWAIVED_SURVIVOR, CONFIG_OR_TOOL}
)
_CLONE_TEXT = ("first_file", "second_file")
_CLONE_INT = ("first_start", "first_end", "second_start", "second_end", "lines", "tokens")
_REQUIRED_SAVED = (
    "schema_version",
    "commit",
    "base",
    "generated_at",
    "tool_versions",
    "gates",
    "focus",
    "top_crap",
    "reproduce",
    "exit_code",
)


def write_saved_markdown(source: Path, destination: Path, lang: Language) -> int:
    text, code = render_saved(source, lang)
    _replace_text(destination, text)
    return code


def render_saved(source: Path, lang: Language) -> tuple[str, int]:
    report = load_saved_report(source)
    return to_markdown(report, lang), report.exit_code


def load_saved_report(directory: Path) -> Report:
    path = directory / "report.json"
    payload = _saved_object(_read_saved(path), path, None)
    _require_saved(payload, path)
    _schema_version(payload["schema_version"], path)
    return _saved_report(payload, path)


def _read_saved(path: Path) -> object:
    if not path.is_file():
        raise ConfigError(msg("report.input_missing", path=path))
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        where = msg("report.json_position", line=exc.lineno, column=exc.colno)
        raise _invalid_saved(path, where, exc.msg) from None
    except UnicodeError:
        raise _invalid_saved(path, None, msg("report.not_utf8")) from None
    except OSError as exc:
        raise _invalid_saved(path, None, _os_detail(exc)) from None


def _saved_object(payload: object, path: Path, field: str | None) -> dict[str, object]:
    if isinstance(payload, dict):
        return payload
    raise _invalid_saved(path, field, msg("report.must_be_object"))


def _require_saved(payload: dict[str, object], path: Path) -> None:
    for key in _REQUIRED_SAVED:
        if key not in payload:
            raise _invalid_saved(path, key, msg("report.field_missing"))


def _schema_version(value: object, path: Path) -> None:
    if type(value) is not int or value != 1:
        raise _invalid_saved(path, "schema_version", msg("report.must_be_one_of", choices="1"))


def _saved_report(payload: dict[str, object], path: Path) -> Report:
    return Report(
        schema_version=1,
        commit=_text(payload["commit"], path, "commit"),
        base=_text(payload["base"], path, "base"),
        generated_at=_text(payload["generated_at"], path, "generated_at"),
        tool_versions=_versions(payload["tool_versions"], path),
        gates=_gates(payload["gates"], path),
        focus=_focus_rows(payload["focus"], path),
        top_crap=_metric_rows(payload["top_crap"], path),
        old_debt=_debt_rows(payload.get("old_debt", []), path),
        dependencies=_edge_rows(payload.get("dependencies", []), path, "dependencies"),
        old_dependencies=_edge_rows(payload.get("old_dependencies", []), path, "old_dependencies"),
        clones=_clones(payload.get("clones", []), path),
        reproduce=_text(payload["reproduce"], path, "reproduce"),
        exit_code=_exit_code(payload["exit_code"], path),
        waivers=_waiver_rows(payload.get("waivers", []), path),
        survivors=_survivor_rows(payload.get("survivors", []), path),
        mutation=_optional_mutation(payload, path),
        diff_coverage=_saved_diff_coverage(payload, path),
        test_smells=_saved_test_smells(payload, path),
        dead_code=_dead_section(payload, path),
        secrets=_secrets(payload, path),
        security=_security(payload, path),
        typing=_typing(payload, path),
        supply=_supply(payload, path),
        cognitive=_cognitive(payload, path),
        churn=_churn(payload, path),
    )


def _saved_diff_coverage(payload: dict[str, object], path: Path) -> DiffCoverage | None:
    if "diff_coverage" not in payload:
        return None
    value = _saved_object(payload["diff_coverage"], path, "diff_coverage")
    uncovered = tuple(
        _saved_uncovered_line(row, path)
        for row in _dicts(value.get("uncovered"), path, "uncovered")
    )
    languages = tuple(
        LanguageDiff(_one_of(key, _LANGUAGE, path, "diff_coverage"), _number(percent, path, key), ())
        for key, percent in value.items()
        if key != "uncovered"
    )
    return DiffCoverage(languages, unattributed=uncovered)


def _saved_uncovered_line(row: dict[str, object], path: Path) -> DiffLine:
    if row.keys() != {"file", "line"}:
        raise _invalid_saved(path, "uncovered", msg("report.must_have_keys", keys="file, line"))
    return DiffLine(_text(row["file"], path, "file"), _integer(row["line"], path, "line"))


def _saved_test_smells(payload: dict[str, object], path: Path) -> tuple[TestSmell, ...] | None:
    if "test_smells" not in payload:
        return None
    return tuple(_saved_smell(row, path) for row in _dicts(payload["test_smells"], path, "test_smells"))


def _saved_smell(row: dict[str, object], path: Path) -> TestSmell:
    if "waiver" not in row:
        raise _invalid_saved(path, "waiver", msg("report.field_missing"))
    waiver = row["waiver"]
    return TestSmell(
        _text(row.get("file"), path, "file"),
        _integer(row.get("line"), path, "line"),
        _text(row.get("rule"), path, "rule"),
        _text(waiver, path, "waiver") if waiver is not None else None,
    )


def _cognitive(payload: dict[str, object], path: Path) -> list[CognitiveFunction]:
    if "cognitive" not in payload:
        return []
    return [_cognitive_item(row, path) for row in _dicts(payload["cognitive"], path, "cognitive")]


def _cognitive_item(row: dict[str, object], path: Path) -> CognitiveFunction:
    try:
        return CognitiveFunction(
            _text(row.get("file"), path, "file"),
            _text(row.get("name"), path, "name"),
            _integer(row.get("start_line"), path, "start_line"),
            _integer(row.get("end_line"), path, "end_line"),
            _integer(row.get("score"), path, "score"),
            _one_of(_text(row.get("language"), path, "language"), _LANGUAGE, path, "language"),
        )
    except ValueError as exc:
        raise _invalid_saved(path, "cognitive", str(exc))


def _churn(payload: dict[str, object], path: Path) -> ChurnSection:
    if "churn" not in payload:
        return ChurnUnavailable()
    value = payload["churn"]
    if not isinstance(value, dict) or "kind" not in value:
        raise _invalid_saved(path, "churn", msg("report.must_have_keys", keys="kind"))
    if value["kind"] == "unavailable":
        return ChurnUnavailable()
    if value["kind"] == "measured":
        return _measured_churn(value, path)
    raise _invalid_saved(
        path, "churn.kind", msg("report.must_be_one_of", choices="measured, unavailable")
    )


def _measured_churn(value: dict[str, object], path: Path) -> ChurnMeasured:
    try:
        return ChurnMeasured(
            _churn_window(value, path),
            tuple(_file_churn(row, path) for row in _dicts(value.get("files"), path, "files")),
            tuple(_hotspot(row, path) for row in _dicts(value.get("hotspots"), path, "hotspots")),
        )
    except ValueError as exc:
        raise _invalid_saved(path, f"churn.{exc}", msg("report.unexpected_value"))


def _churn_window(value: dict[str, object], path: Path) -> ChurnWindow:
    try:
        ends_on = date.fromisoformat(_text(value.get("ends_on"), path, "ends_on"))
    except ValueError:
        raise _invalid_saved(path, "ends_on", msg("report.must_be_date"))
    return ChurnWindow(_integer(value.get("window_days"), path, "window_days"), ends_on)


def _file_churn(row: dict[str, object], path: Path) -> FileChurn:
    return FileChurn(
        _text(row.get("path"), path, "path"),
        _integer(row.get("commits"), path, "commits"),
        _optional_number(row, "relative", path),
    )


def _hotspot(row: dict[str, object], path: Path) -> Hotspot:
    return Hotspot(
        _text(row.get("file"), path, "file"),
        _text(row.get("function"), path, "function"),
        _integer(row.get("start_line"), path, "start_line"),
        _integer(row.get("cc"), path, "cc"),
        _integer(row.get("commits"), path, "commits"),
    )


_JUDGED = {"fail": Fail, "warn": Warn, "off_diff": OffDiff}


def _security(payload: dict[str, object], path: Path) -> SecurityReport | None:
    if "security" not in payload:
        return None
    value = payload["security"]
    if not isinstance(value, dict) or "findings" not in value or "unmeasured" not in value:
        raise _invalid_saved(
            path, "security", msg("report.must_have_keys", keys="findings, unmeasured")
        )
    findings = tuple(_judged(row, path) for row in _dicts(value["findings"], path, "findings"))
    return SecurityReport(findings, tuple(_string_list(value["unmeasured"], path, "unmeasured")))


def _judged(row: dict[str, object], path: Path) -> Judged:
    finding = Finding(
        _text(row.get("tool"), path, "tool"),
        _text(row.get("rule"), path, "rule"),
        _text(row.get("file"), path, "file"),
        _integer(row.get("line"), path, "line"),
        _integer(row.get("end_line"), path, "end_line"),
        Severity(_text(row.get("severity"), path, "severity")),
    )
    disposition = row.get("disposition")
    waiver = row.get("waiver")
    if disposition == "waived":
        if not isinstance(waiver, str) or waiver == "":
            raise _invalid_saved(path, "waiver", msg("report.must_be_text"))
        return Waived(finding, waiver)
    kind = _JUDGED.get(disposition) if isinstance(disposition, str) else None
    if kind is None:
        raise _invalid_saved(
            path, "disposition", msg("report.must_be_one_of", choices="fail, warn, off_diff, waived")
        )
    if waiver is not None:
        raise _invalid_saved(path, "waiver", msg("report.must_be_null"))
    return kind(finding)


def _typing(payload: dict[str, object], path: Path) -> SavedTyping | None:
    if "typing" not in payload:
        return None
    value = payload["typing"]
    if not isinstance(value, dict) or "findings" not in value:
        raise _invalid_saved(path, "typing", msg("report.must_have_keys", keys="findings"))
    for row in _dicts(value.get("unscanned", []), path, "unscanned"):
        _text(row.get("file"), path, "file")
        _text(row.get("reason"), path, "reason")
    for row in _dicts(value["findings"], path, "findings"):
        _typing_finding(row, path)
    return cast(SavedTyping, value)


def _typing_finding(row: dict[str, object], path: Path) -> TypingFindingRow:
    return {
        "file": _text(row.get("file"), path, "file"),
        "line": _integer(row.get("line"), path, "line"),
        "code": _text(row.get("code"), path, "code"),
        "disposition": _text(row.get("disposition"), path, "disposition"),
        "waiver_id": _text(row.get("waiver_id"), path, "waiver_id"),
    }


def _string_list(value: object, path: Path, field: str) -> list[str]:
    if not isinstance(value, list):
        raise _invalid_saved(path, field, msg("report.must_be_list"))
    return [_text(item, path, f"{field}[{index}]") for index, item in enumerate(value)]


_LANGUAGE = frozenset({"python", "typescript"})
_INDEX = frozenset({"pypi", "npm"})
_SEVERITY = frozenset({"CRITICAL", "HIGH", "MODERATE", "LOW"})
_EXISTENCE_CAUSE = frozenset({"timeout", "dns", "undecided"})
_ADVISORY_GAP = _EXISTENCE_CAUSE | {"no_severity"}


def _supply(payload: dict[str, object], path: Path) -> SupplyReport | None:
    if "supply" not in payload:
        return None
    value = payload["supply"]
    if not isinstance(value, dict):
        raise _invalid_saved(path, "supply", msg("report.must_be_object"))
    for key in ("measured", "skipped", "findings"):
        if key not in value:
            raise _invalid_saved(path, f"supply.{key}", msg("report.field_missing"))
    measured = tuple(
        _one_of(item, _LANGUAGE, path, "supply.measured")
        for item in _string_list(value["measured"], path, "supply.measured")
    )
    skipped = tuple(
        _one_of(item, _LANGUAGE, path, "supply.skipped")
        for item in _string_list(value["skipped"], path, "supply.skipped")
    )
    rows = tuple(_saved_supply_row(row, path) for row in _dicts(value["findings"], path, "findings"))
    return SupplyReport(measured, skipped, rows)


def _saved_supply_row(row: dict[str, object], path: Path) -> SupplyRow:
    finding = _supply_finding(row, path)
    effect = row.get("effect")
    waiver = row.get("waiver")
    if effect == "waived":
        return _waived_supply(finding, waiver, path)
    return _open_supply(finding, effect, waiver, path)


def _waived_supply(finding: SupplyFinding, waiver: object, path: Path) -> RowWaived:
    if not isinstance(waiver, str) or waiver == "":
        raise _invalid_saved(path, "waiver", msg("report.must_be_text"))
    if not _can_waive(finding):
        raise _invalid_saved(path, "effect", msg("report.unexpected_value"))
    return RowWaived(finding, waiver)


def _open_supply(finding: SupplyFinding, effect: object, waiver: object, path: Path) -> SupplyRow:
    if waiver is not None:
        raise _invalid_saved(path, "waiver", msg("report.must_be_null"))
    if effect not in {"block", "warn"}:
        raise _invalid_saved(path, "effect", msg("report.must_be_one_of", choices="block, warn, waived"))
    if effect == "block":
        return _blocked_supply(finding, path)
    return _warned_supply(finding, path)


def _blocked_supply(finding: SupplyFinding, path: Path) -> RowBlock:
    if not _can_waive(finding):
        raise _invalid_saved(path, "effect", msg("report.unexpected_value"))
    return RowBlock(finding)


def _warned_supply(finding: SupplyFinding, path: Path) -> RowWarn:
    if not _can_warn(finding):
        raise _invalid_saved(path, "effect", msg("report.unexpected_value"))
    return RowWarn(finding)


def _can_waive(finding: SupplyFinding) -> bool:
    return isinstance(finding, (MissingPackage, UndeclaredImport, Advisory))


def _can_warn(finding: SupplyFinding) -> bool:
    return isinstance(finding, (UnverifiedExistence, UnverifiedAdvisory, Advisory))


def _supply_finding(row: dict[str, object], path: Path) -> SupplyFinding:
    kind = row.get("kind")
    if kind == "missing":
        return MissingPackage(
            _one_of(_text(row.get("index"), path, "index"), _INDEX, path, "index"),
            _text(row.get("name"), path, "name"),
            _text(row.get("file"), path, "file"),
            _integer(row.get("line"), path, "line"),
        )
    if kind == "undeclared":
        return UndeclaredImport(
            _text(row.get("file"), path, "file"),
            _text(row.get("module"), path, "module"),
            _integer(row.get("line"), path, "line"),
        )
    if kind == "advisory":
        return Advisory(
            _text(row.get("advisory"), path, "advisory"),
            _one_of(_text(row.get("index"), path, "index"), _INDEX, path, "index"),
            _text(row.get("name"), path, "name"),
            _one_of(_text(row.get("severity"), path, "severity"), _SEVERITY, path, "severity"),
            _text(row.get("file"), path, "file"),
            _integer(row.get("line"), path, "line"),
        )
    if kind == "unverified":
        return _unverified(row, path)
    raise _invalid_saved(
        path, "kind", msg("report.must_be_one_of", choices="missing, undeclared, advisory, unverified")
    )


def _unverified(row: dict[str, object], path: Path) -> UnverifiedExistence | UnverifiedAdvisory:
    question = row.get("question")
    index = _one_of(_text(row.get("index"), path, "index"), _INDEX, path, "index")
    name = _text(row.get("name"), path, "name")
    file = _text(row.get("file"), path, "file")
    line = _integer(row.get("line"), path, "line")
    if question == "existence":
        cause = _one_of(_text(row.get("cause"), path, "cause"), _EXISTENCE_CAUSE, path, "cause")
        return UnverifiedExistence(index, name, file, line, cause)
    if question == "advisory":
        return _advisory_gap(row, index, name, file, line, path)
    raise _invalid_saved(path, "question", msg("report.must_be_one_of", choices="existence, advisory"))


def _advisory_gap(
    row: dict[str, object],
    index: str,
    name: str,
    file: str,
    line: int,
    path: Path,
) -> UnverifiedAdvisory:
    cause = _one_of(_text(row.get("cause"), path, "cause"), _ADVISORY_GAP, path, "cause")
    advisory = row.get("advisory")
    if advisory is None:
        if cause == "no_severity":
            raise _invalid_saved(path, "advisory", msg("report.field_missing"))
        return UnverifiedAdvisory(index, name, file, line, cause)
    return UnverifiedAdvisory(index, name, file, line, cause, _text(advisory, path, "advisory"))


def _one_of(value: str, allowed: frozenset[str], path: Path, field: str) -> str:
    if value not in allowed:
        choices = ", ".join(sorted(allowed))
        raise _invalid_saved(path, field, msg("report.must_be_one_of", choices=choices))
    return value


def _secrets(payload: dict[str, object], path: Path) -> SecretLedger | None:
    if "secrets" not in payload:
        return None
    try:
        rows = tuple(_secret_row(row, path) for row in _dicts(payload["secrets"], path, "secrets"))
        waived = tuple(
            _waived_secret(row, path)
            for row in _dicts(payload.get("secrets_waived", []), path, "secrets_waived")
        )
        return SecretLedger(rows, waived=waived)
    except ValueError as exc:
        raise _invalid_saved(path, "secrets", str(exc)) from None


def _secret_row(row: dict[str, object], path: Path) -> SecretRow:
    """A v1 report written before `end_line` and `waiver_id` still loads."""
    file = _text(row.get("file"), path, "file")
    line = _integer(row.get("line"), path, "line")
    rule_id = _text(row.get("rule_id"), path, "rule_id")
    end_line = _integer(row.get("end_line", line), path, "end_line")
    secret = SecretRow(file, line, rule_id, end_line=end_line)
    if _text(row.get("waiver_id", secret.target()), path, "waiver_id") != secret.target():
        raise _invalid_saved(path, "waiver_id", msg("report.must_be_one_of", choices=secret.target()))
    return secret


def _waived_secret(row: dict[str, object], path: Path) -> WaivedSecret:
    in_diff = _flag(row.get("in_diff"), path, "in_diff")
    return WaivedSecret(_secret_row(row, path), _text(row.get("reason"), path, "reason"), in_diff)


def _dead_section(payload: dict[str, object], path: Path) -> DeadSection | None:
    if "dead_code" not in payload:
        return None
    value = payload["dead_code"]
    if not isinstance(value, dict) or "symbols" not in value:
        raise _invalid_saved(path, "dead_code", msg("report.must_have_keys", keys="symbols"))
    rows = tuple(_ledger_row(row, path) for row in _dicts(value["symbols"], path, "symbols"))
    return DeadSection(rows)


def _ledger_row(row: dict[str, object], path: Path) -> LedgerRow:
    file = _text(row.get("file"), path, "file")
    line = _integer(row.get("line"), path, "line")
    if line < 1:
        raise _invalid_saved(path, "line", msg("report.must_be_positive"))
    return LedgerRow(_dead_symbol(row, file, line, path), _symbol_waiver(row, path))


def _symbol_waiver(row: dict[str, object], path: Path) -> str | None:
    if "waiver" not in row or row["waiver"] is None:
        return None
    return _text(row["waiver"], path, "waiver")


def _dead_symbol(
    row: dict[str, object], file: str, line: int, path: Path
) -> PythonDead | TypeScriptDead:
    name = _text(row.get("name"), path, "name")
    kind = row.get("kind")
    if not isinstance(kind, str):
        raise _invalid_saved(path, "kind", msg("report.must_be_text"))
    language = row.get("language")
    if language == "python":
        found = _VULTURE_KIND.get(kind)
        if found is None:
            raise _invalid_saved(path, "kind", msg("report.unexpected_value"))
        return PythonDead(file, line, name, found, _confidence(row, path))
    if language == "typescript":
        found = _KNIP_KIND.get(kind)
        if found is None:
            raise _invalid_saved(path, "kind", msg("report.unexpected_value"))
        if row.get("confidence") is not None:
            raise _invalid_saved(path, "confidence", msg("report.must_be_null"))
        return TypeScriptDead(file, line, name, found)
    raise _invalid_saved(path, "language", msg("report.must_be_one_of", choices="python, typescript"))


def _confidence(row: dict[str, object], path: Path) -> int:
    value = row.get("confidence")
    if type(value) is int and 0 <= value <= 100:
        return value
    raise _invalid_saved(path, "confidence", msg("report.must_be_percent"))


def _exit_code(value: object, path: Path) -> int:
    if type(value) is int and value in _SAVED_EXIT_CODES:
        return value
    choices = ", ".join(str(code) for code in sorted(_SAVED_EXIT_CODES))
    raise _invalid_saved(path, "exit_code", msg("report.must_be_one_of", choices=choices))


def _versions(value: object, path: Path) -> dict[str, str]:
    if not isinstance(value, dict):
        raise _invalid_saved(path, "tool_versions", msg("report.must_be_object"))
    versions: dict[str, str] = {}
    for key, item in value.items():
        versions[key] = _text(item, path, f"tool_versions.{key}")
    return versions


def _gates(value: object, path: Path) -> list[GateResult]:
    return [_gate(row, path) for row in _dicts(value, path, "gates")]


def _gate(row: dict[str, object], path: Path) -> GateResult:
    reason = row.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise _invalid_saved(path, "reason", msg("report.must_be_text"))
    return GateResult(_text(row.get("name"), path, "name"), _status(row.get("status"), path), reason)


def _status(value: object, path: Path) -> GateStatus:
    found = _GATE_STATUS.get(value) if isinstance(value, str) else None
    if found is None:
        raise _invalid_saved(
            path, "status", msg("report.must_be_one_of", choices="passed, warn, failed, not_run")
        )
    return found


def _focus_rows(value: object, path: Path) -> list[FocusRow]:
    return [_focus_row(row, path) for row in _dicts(value, path, "focus")]


def _focus_row(row: dict[str, object], path: Path) -> FocusRow:
    if "risk" not in row:
        raise _invalid_saved(path, "risk", msg("report.field_missing"))
    focus: FocusRow = {"file": _text(row.get("file"), path, "file"), "risk": _risk(row["risk"], path)}
    if "clone" in row:
        focus["clone"] = _flag(row["clone"], path, "clone")
    return focus


def _risk(value: object, path: Path) -> float | str:
    """Relatórios antigos gravam rótulos como `"high"`; o schema publicado pede número."""
    if isinstance(value, str):
        return value
    return _raw_number(value, path, "risk")


def _flag(value: object, path: Path, field: str) -> bool:
    if isinstance(value, bool):
        return value
    raise _invalid_saved(path, field, msg("report.must_be_boolean"))


def _metric_rows(value: object, path: Path) -> list[MetricRow]:
    return [_metric_row(row, path) for row in _dicts(value, path, "top_crap")]


def _metric_row(row: dict[str, object], path: Path) -> MetricRow:
    metric: MetricRow = {
        "name": _text(row.get("name"), path, "name"),
        "file": _text(row.get("file"), path, "file"),
        "start_line": _integer(row.get("start_line"), path, "start_line"),
        "coverage": _raw_number(row.get("coverage"), path, "coverage"),
        "cc": _raw_number(row.get("cc"), path, "cc"),
        "crap": _raw_number(row.get("crap"), path, "crap"),
    }
    _add_metric_details(metric, row, path)
    return metric


def _add_metric_details(metric: DebtRow, row: dict[str, object], path: Path) -> None:
    if "lang" in row:
        metric["lang"] = _text(row["lang"], path, "lang")
    if "module" in row:
        metric["module"] = _text(row["module"], path, "module")
    if "end_line" in row:
        metric["end_line"] = _integer(row["end_line"], path, "end_line")
    if "changed" in row:
        metric["changed"] = _flag(row["changed"], path, "changed")
    if "delta" in row:
        metric["delta"] = None if row["delta"] is None else _raw_number(row["delta"], path, "delta")


def _debt_rows(value: object, path: Path) -> list[DebtRow]:
    return [_debt_row(row, path) for row in _dicts(value, path, "old_debt")]


def _debt_row(row: dict[str, object], path: Path) -> DebtRow:
    debt: DebtRow = {
        "name": _text(row.get("name"), path, "name"),
        "file": _text(row.get("file"), path, "file"),
        "start_line": _integer(row.get("start_line"), path, "start_line"),
        "crap": _raw_number(row.get("crap"), path, "crap"),
    }
    if "cc" in row:
        debt["cc"] = _raw_number(row["cc"], path, "cc")
    if "coverage" in row:
        debt["coverage"] = _raw_number(row["coverage"], path, "coverage")
    _add_metric_details(debt, row, path)
    return debt


def _waiver_rows(value: object, path: Path) -> list[WaiverRow]:
    return [_waiver_row(row, path) for row in _dicts(value, path, "waivers")]


def _waiver_row(row: dict[str, object], path: Path) -> WaiverRow:
    return {
        "id": _text(row.get("id"), path, "id"),
        "reason": _text(row.get("reason"), path, "reason"),
        "author": _text(row.get("author"), path, "author"),
        "date": _text(row.get("date"), path, "date"),
    }


def _edge_rows(value: object, path: Path, field: str) -> list[dict[str, object]]:
    rows = _dicts(value, path, field)
    for row in rows:
        _text(row.get("origin"), path, "origin")
        _text(row.get("destination"), path, "destination")
        _text(row.get("rule"), path, "rule")
    return rows


def _clones(value: object, path: Path) -> list[Clone]:
    return [_clone(row, path) for row in _dicts(value, path, "clones")]


def _clone(row: dict[str, object], path: Path) -> Clone:
    texts = {key: _text(row.get(key), path, key) for key in _CLONE_TEXT}
    ints = {key: _integer(row.get(key), path, key) for key in _CLONE_INT}
    return Clone(
        first_file=texts["first_file"],
        first_start=ints["first_start"],
        first_end=ints["first_end"],
        second_file=texts["second_file"],
        second_start=ints["second_start"],
        second_end=ints["second_end"],
        lines=ints["lines"],
        tokens=ints["tokens"],
        similarity=_optional_number(row, "similarity", path),
        kind=_optional_text(row, "kind", path),
    )


def _survivor_rows(value: object, path: Path) -> list[SurvivorRow]:
    return [_survivor(row, path) for row in _dicts(value, path, "survivors")]


def _survivor(row: dict[str, object], path: Path) -> SurvivorRow:
    survivor: SurvivorRow = {
        "id": _text(row.get("id"), path, "id"),
        "function": _text(row.get("function"), path, "function"),
        "file": _text(row.get("file"), path, "file"),
        "line": _integer(row.get("line"), path, "line"),
    }
    if "operator" in row:
        survivor["operator"] = _optional_label(row["operator"], path, "operator")
    if "status" in row:
        survivor["status"] = _mutant_status(row["status"], path)
    if "waiver" in row:
        survivor["waiver"] = _optional_label(row["waiver"], path, "waiver")
    if "target" in row:
        survivor["target"] = _optional_label(row["target"], path, "target")
    if "blocking" in row:
        survivor["blocking"] = _flag(row["blocking"], path, "blocking")
    return survivor


def _mutant_status(value: object, path: Path) -> MutantStatus:
    found = _MUTANT_STATUS.get(_text(value, path, "status"))
    if found is None:
        choices = ", ".join(get_args(MutantStatus))
        raise _invalid_saved(path, "status", msg("report.must_be_one_of", choices=choices))
    return found


def _optional_label(value: object, path: Path, field: str) -> str | None:
    return None if value is None else _text(value, path, field)


def _optional_mutation(payload: dict[str, object], path: Path) -> MutationSummary | None:
    if "mutation" not in payload or payload["mutation"] is None:
        return None
    value = payload["mutation"]
    if not isinstance(value, dict):
        raise _invalid_saved(path, "mutation", msg("report.must_be_object"))
    summary: MutationSummary = {}
    if "remutated" in value:
        summary["remutated"] = _string_list(value["remutated"], path, "remutated")
    if "reused" in value:
        summary["reused"] = _string_list(value["reused"], path, "reused")
    if "no_coverage" in value:
        summary["no_coverage"] = _no_coverage(value["no_coverage"], path)
    return summary


def _no_coverage(value: object, path: Path) -> NoCoverage:
    if not isinstance(value, dict):
        raise _invalid_saved(path, "no_coverage", msg("report.must_be_object"))
    functions = _dicts(value.get("functions"), path, "functions")
    return {
        "total": _integer(value.get("total"), path, "total"),
        "functions": [_uncovered_function(row, path) for row in functions],
    }


def _uncovered_function(row: dict[str, object], path: Path) -> UncoveredFunction:
    return {
        "file": _text(row.get("file"), path, "file"),
        "function": _text(row.get("function"), path, "function"),
        "count": _integer(row.get("count"), path, "count"),
    }


def _dicts(value: object, path: Path, field: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise _invalid_saved(path, field, msg("report.must_be_list"))
    rows: list[dict[str, object]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise _invalid_saved(path, f"{field}[{index}]", msg("report.must_be_object"))
        rows.append(item)
    return rows


def _optional_number(row: dict[str, object], key: str, path: Path) -> float | None:
    if key not in row or row[key] is None:
        return None
    return _number(row[key], path, key)


def _optional_text(row: dict[str, object], key: str, path: Path) -> str:
    if key not in row:
        return ""
    return _text(row[key], path, key)


def _text(value: object, path: Path, field: str) -> str:
    if isinstance(value, str):
        return value
    raise _invalid_saved(path, field, msg("report.must_be_text"))


def _integer(value: object, path: Path, field: str) -> int:
    if type(value) is int:
        return value
    raise _invalid_saved(path, field, msg("report.must_be_integer"))


def _number(value: object, path: Path, field: str) -> float:
    return float(_raw_number(value, path, field))


def _raw_number(value: object, path: Path, field: str) -> float:
    """Mantém `int` como `int`, para o Markdown escrever `12` e não `12.0`."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    raise _invalid_saved(path, field, msg("report.must_be_number"))


def _replace_text(destination: Path, text: str) -> None:
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(text)
        os.replace(temporary, destination)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        detail = _os_detail(exc)
        raise ConfigError(msg("report.output_failed", path=destination, detail=detail)) from None


def _os_detail(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _invalid_saved(path: Path, field: Text | None, detail: Text) -> ConfigError:
    if field is None:
        return ConfigError(msg("report.input_invalid_detail", path=path, detail=detail))
    return ConfigError(msg("report.input_invalid_field", path=path, field=field, detail=detail))


def _supply_field(report: Report) -> dict[str, object]:
    if report.supply is None:
        return {}
    return {"supply": supply_json(report.supply)}


def supply_json(supply: SupplyReport) -> dict[str, object]:
    return {
        "measured": list(supply.measured),
        "skipped": list(supply.skipped),
        "findings": [_finding_json(row) for row in supply.rows],
    }


def supply_lines(report: Report) -> list[Text]:
    supply = report.supply
    if supply is None:
        return []
    lines: list[Text] = ["", msg("report.supply"), ""]
    lines.extend(_supply_body(report, supply))
    return lines


_EXISTENCE_WHAT = {
    "timeout": "report.supply_unverified_timeout",
    "dns": "report.supply_unverified_dns",
    "undecided": "report.supply_unverified_undecided",
}
_ADVISORY_CAUSE = {
    "timeout": "report.supply_cause_timeout",
    "dns": "report.supply_cause_dns",
    "undecided": "report.supply_cause_undecided",
}
_SUPPLY_EFFECT = {
    "block": "report.supply_effect_block",
    "warn": "report.supply_effect_warn",
    "waived": "report.supply_effect_waived",
}
_INDEX_LABEL = {"pypi": "PyPI", "npm": "npm"}


def _supply_body(report: Report, supply: SupplyReport) -> list[Text]:
    if not supply.measured:
        return [_unmeasured_line(report)]
    lines = _measured_lines(supply)
    lines.extend(msg("report.supply_skipped", language=language) for language in supply.skipped)
    return lines


def _unmeasured_line(report: Report) -> Text:
    gate = _gate_named(report, "supply")
    if gate is not None and gate.reason is not None:
        return gate.reason
    return msg("supply.unmeasured")


def _measured_lines(supply: SupplyReport) -> list[Text]:
    if not supply.rows:
        return [msg("report.supply_none")]
    lines: list[Text] = [msg("report.supply_header"), "|---|---|---|---|"]
    lines.extend(_supply_row(row) for row in supply.rows)
    return lines


def _supply_row(row: SupplyRow) -> Message:
    return msg(
        "report.supply_row",
        name=_cell(_row_name(row)),
        where=_cell(_row_where(row)),
        what=_row_what(row),
        effect=msg(_SUPPLY_EFFECT[row.effect]),
    )


def _row_name(row: SupplyRow) -> str:
    finding = row.finding
    if isinstance(finding, UndeclaredImport):
        return f"`{finding.module}`"
    return f"`{finding.name}`"


def _row_where(row: SupplyRow) -> str:
    finding = row.finding
    return f"`{finding.file}:{finding.line}`"


def _row_what(row: SupplyRow) -> Text:
    finding = row.finding
    if isinstance(finding, MissingPackage):
        return _missing_what(finding, row)
    if isinstance(finding, UndeclaredImport):
        return _undeclared_what(row)
    if isinstance(finding, Advisory):
        return _advisory_what(finding, row)
    if isinstance(finding, UnverifiedExistence):
        return msg(_EXISTENCE_WHAT[finding.cause])
    return _unverified_advisory_what(finding)


def _missing_what(finding: MissingPackage, row: SupplyRow) -> Text:
    index = _INDEX_LABEL[finding.index]
    waiver = _waiver(row)
    if waiver is None:
        return msg("report.supply_missing", index=index)
    return msg("report.supply_missing_waived", index=index, waiver=waiver)


def _undeclared_what(row: SupplyRow) -> Text:
    waiver = _waiver(row)
    if waiver is None:
        return msg("report.supply_undeclared")
    return msg("report.supply_undeclared_waived", waiver=waiver)


def _advisory_what(finding: Advisory, row: SupplyRow) -> Text:
    waiver = _waiver(row)
    if waiver is None:
        return msg(
            "report.supply_advisory",
            severity=finding.severity,
            advisory=finding.advisory_id,
        )
    return msg(
        "report.supply_advisory_waived",
        severity=finding.severity,
        advisory=finding.advisory_id,
        waiver=waiver,
    )


def _unverified_advisory_what(finding: UnverifiedAdvisory) -> Text:
    if finding.advisory_id is None:
        return msg(_EXISTENCE_WHAT[finding.cause])
    if finding.cause == "no_severity":
        return msg("report.supply_no_severity", advisory=finding.advisory_id)
    return msg(
        "report.supply_unverified_advisory",
        advisory=finding.advisory_id,
        cause=msg(_ADVISORY_CAUSE[finding.cause]),
    )


def _waiver(row: SupplyRow) -> str | None:
    if isinstance(row, RowWaived):
        return row.waiver_id
    return None


def _finding_json(row: SupplyRow) -> dict[str, object]:
    finding = row.finding
    payload = _kind_json(finding)
    payload["effect"] = row.effect
    payload["waiver"] = _waiver(row)
    return payload


def _kind_json(finding: SupplyFinding) -> dict[str, object]:
    if isinstance(finding, MissingPackage):
        return _missing_json(finding)
    if isinstance(finding, UndeclaredImport):
        return _undeclared_json(finding)
    if isinstance(finding, Advisory):
        return _advisory_json(finding)
    if isinstance(finding, UnverifiedExistence):
        return _existence_json(finding)
    return _advisory_gap_json(finding)


def _missing_json(finding: MissingPackage) -> dict[str, object]:
    return {
        "kind": "missing",
        "index": finding.index,
        "name": finding.name,
        "file": finding.file,
        "line": finding.line,
    }


def _undeclared_json(finding: UndeclaredImport) -> dict[str, object]:
    return {
        "kind": "undeclared",
        "file": finding.file,
        "module": finding.module,
        "line": finding.line,
    }


def _advisory_json(finding: Advisory) -> dict[str, object]:
    return {
        "kind": "advisory",
        "advisory": finding.advisory_id,
        "index": finding.index,
        "name": finding.name,
        "severity": finding.severity,
        "file": finding.file,
        "line": finding.line,
    }


def _existence_json(finding: UnverifiedExistence) -> dict[str, object]:
    return {
        "kind": "unverified",
        "question": "existence",
        "index": finding.index,
        "name": finding.name,
        "file": finding.file,
        "line": finding.line,
        "cause": finding.cause,
    }


def _advisory_gap_json(finding: UnverifiedAdvisory) -> dict[str, object]:
    return {
        "kind": "unverified",
        "question": "advisory",
        "advisory": finding.advisory_id,
        "index": finding.index,
        "name": finding.name,
        "file": finding.file,
        "line": finding.line,
        "cause": finding.cause,
    }
