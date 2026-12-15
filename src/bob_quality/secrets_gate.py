from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from bob_quality import user_dirs
from bob_quality.config import Config
from bob_quality.diff import function_is_changed, repo_relative
from bob_quality.exit_codes import CONFIG_OR_TOOL, GATE_FAILED, PASSED
from bob_quality.messages import Text, msg, reason
from bob_quality.models import SECRET_PREFIX, GateResult, SecretLedger, SecretRow, WaivedSecret
from bob_quality.tools import clean_env
from bob_quality.waivers import WaiverError, load_waivers

_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?")
_DIGEST_LENGTH = 12
_DROPPED_ENV = frozenset({"GITLEAKS_CONFIG", "GITLEAKS_CONFIG_TOML"})


@dataclass(frozen=True)
class SecretsJudgment:
    ledger: SecretLedger
    result: GateResult
    exit_code: int

    def __post_init__(self) -> None:
        blocked = bool(self.ledger.blocking)
        if self.result.name != "secrets":
            raise ValueError("secrets")
        if blocked:
            if self.exit_code != GATE_FAILED or self.result.status != "failed":
                raise ValueError("blocking rows are exit 1")
            return
        if self.exit_code != PASSED or self.result.status != "passed":
            raise ValueError("no blocking rows is exit 0")


def judge_secrets(
    findings: tuple[SecretRow, ...],
    diff_lines: dict[str, set[int]],
    waivers: Mapping[str, str],
) -> SecretsJudgment:
    applicable = {key: value for key, value in waivers.items() if key.startswith(SECRET_PREFIX)}
    blocking: list[SecretRow] = []
    outside: list[SecretRow] = []
    waived: list[WaivedSecret] = []
    for row in _deduped(findings):
        in_diff = function_is_changed(row.file, row.line, row.line, diff_lines)
        reason_text = applicable.get(row.waiver_id())
        if reason_text is not None:
            waived.append(WaivedSecret(row, reason_text, in_diff))
        elif in_diff:
            blocking.append(row)
        else:
            outside.append(row)
    blocked = bool(blocking)
    return SecretsJudgment(
        SecretLedger(tuple(blocking), tuple(outside), tuple(waived)),
        GateResult(
            "secrets",
            "failed" if blocked else "passed",
            _reason(len(blocking), len(outside)),
        ),
        GATE_FAILED if blocked else PASSED,
    )


def secret_digest(content: bytes, start: int, end: int) -> str | None:
    lines = content.split(b"\n")
    if content.endswith(b"\n"):
        lines.pop()
    if start < 1 or end < start or end > len(lines):
        return None
    text = b"\n".join(line.removesuffix(b"\r") for line in lines[start - 1 : end])
    return hashlib.sha256(text).hexdigest()[:_DIGEST_LENGTH]


def secret_waiver_id(cwd: Path, out_dir: Path, target: str) -> str:
    """Append the digest of the current lines to a target from the last report.

    The report shows only `secret:<rule>:<file>:<line>`, so a reader without the
    file cannot check a guessed credential against it. A file written after the
    report may hold other text than the reviewed row, so it is refused. A secret
    target missing from the JSON report has no lines to hash, so it is refused too.
    """
    wanted = target.strip()
    report = out_dir / "report.json"
    row = _saved_secret(report, wanted)
    if row is None and wanted.startswith(SECRET_PREFIX):
        raise WaiverError(msg("waiver.secret_not_reported", target=wanted))
    if row is None:
        return target
    file, start, end = row
    try:
        digest = _line_digest(cwd / file, start, end)
        stale = (cwd / file).stat().st_mtime_ns > report.stat().st_mtime_ns
    except (GitleaksParseError, OSError):
        raise WaiverError(msg("waiver.secret_unreadable", target=wanted)) from None
    if stale:
        raise WaiverError(msg("waiver.secret_stale", target=wanted))
    return f"{wanted}:{digest}"


def _saved_secret(path: Path, target: str) -> tuple[str, int, int] | None:
    try:
        payload = json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    for row in (*_saved_rows(payload, "secrets"), *_saved_rows(payload, "secrets_waived")):
        if row.get("waiver_id") == target:
            return _saved_position(row)
    return None


def _saved_rows(payload: dict[str, object], key: str) -> list[dict[str, object]]:
    rows = payload.get(key)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _saved_position(row: dict[str, object]) -> tuple[str, int, int] | None:
    file = row.get("file")
    start = row.get("line")
    end = row.get("end_line", start)
    if not isinstance(file, str) or not _is_line(start) or not _is_line(end):
        return None
    return file, start, end


def _is_line(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _deduped(findings: tuple[SecretRow, ...]) -> tuple[SecretRow, ...]:
    chosen: dict[str, SecretRow] = {}
    for row in findings:
        chosen.setdefault(row.target(), row)
    return tuple(sorted(chosen.values(), key=lambda row: (row.file, row.line, row.rule_id)))


def _reason(blocking: int, outside: int) -> Text | None:
    new = _count_reason(blocking, "secrets.new_one", "secrets.new_many")
    old = _count_reason(outside, "secrets.outside_one", "secrets.outside_many")
    if new is None:
        return old
    if old is None:
        return new
    return msg("probe.joined", first=new, second=old)


def _count_reason(count: int, one: str, many: str) -> Text | None:
    if count == 0:
        return None
    if count == 1:
        return msg(one)
    return msg(many, count=count)


@dataclass(frozen=True)
class SecretsRun:
    result: GateResult
    ledger: SecretLedger | None
    exit_code: int
    versions: dict[str, str]

    def __post_init__(self) -> None:
        if self.result.name != "secrets":
            raise ValueError("secrets")
        if self.ledger is None:
            if self.exit_code != CONFIG_OR_TOOL or self.result.status != "not_run":
                raise ValueError("unmeasured secrets is exit 4")
            return
        SecretsJudgment(self.ledger, self.result, self.exit_code)


class GitleaksParseError(Exception):
    pass


def run_secrets_gate(
    cwd: Path,
    config: Config,
    diff_lines: dict[str, set[int]],
) -> SecretsRun:
    roots = _roots(cwd, config)
    if isinstance(roots, Text):
        return _unmeasured(roots)
    if _gitleaks_ignore(roots):
        return _unmeasured(msg("secrets.gitleaksignore"))
    binary = user_dirs.locate_binary("gitleaks")
    if binary is None:
        return _unmeasured(msg("tool.missing", tool="gitleaks"))
    version = _read_version(binary)
    if version is None:
        return _unmeasured(msg("secrets.version"))
    versions = {"gitleaks": version}
    waivers = {item.id: item.reason for item in load_waivers(cwd)}
    with tempfile.TemporaryDirectory(prefix="bob-gitleaks-") as tmp:
        found = _scan_roots(Path(tmp), binary, roots, cwd, config)
    if not isinstance(found, tuple):
        return _unmeasured(found, versions)
    judgment = judge_secrets(found, diff_lines, waivers)
    return SecretsRun(judgment.result, judgment.ledger, judgment.exit_code, versions)


def _unmeasured(why: Text, versions: dict[str, str] | None = None) -> SecretsRun:
    return SecretsRun(
        GateResult("secrets", "not_run", why),
        None,
        CONFIG_OR_TOOL,
        versions or {},
    )


def _roots(cwd: Path, config: Config) -> list[Path] | Text:
    missing: list[str] = []
    roots: list[Path] = []
    for name in config.include:
        root = (cwd / name).resolve()
        if not root.is_dir():
            missing.append(name)
            continue
        roots.append(root)
    if missing:
        return msg("secrets.include_missing", paths=", ".join(missing))
    return roots


def _gitleaks_ignore(roots: list[Path]) -> bool:
    for root in roots:
        if (root / ".gitleaksignore").is_file():
            return True
    return False


def _read_version(binary: str) -> str | None:
    try:
        completed = subprocess.run(
            [binary, "--version"],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=_child_env(),
        )
    except OSError:
        return None
    match = _VERSION.search(completed.stdout + "\n" + completed.stderr)
    if match is None:
        return None
    return match.group(0)


def _scan_roots(
    tmp: Path,
    binary: str,
    roots: list[Path],
    cwd: Path,
    config: Config,
) -> tuple[SecretRow, ...] | Text:
    config_file = tmp / "scope.toml"
    config_file.write_text(_scope_toml(config, cwd.resolve()))
    ignore_dir = tmp / "ignore"
    ignore_dir.mkdir()
    report = tmp / "gitleaks.json"
    rows: list[SecretRow] = []
    for source in roots:
        found = _scan(binary, source, report, config_file, ignore_dir, cwd)
        if not isinstance(found, tuple):
            if len(roots) == 1:
                return found
            return msg("secrets.at_root", root=_shown_root(source, cwd), why=found)
        rows.extend(found)
    return tuple(rows)


def _shown_root(source: Path, cwd: Path) -> str:
    return Path(os.path.relpath(source, cwd.resolve())).as_posix()


def _scan(
    binary: str,
    source: Path,
    report: Path,
    config_file: Path,
    ignore_dir: Path,
    cwd: Path,
) -> tuple[SecretRow, ...] | Text:
    if report.exists():
        report.unlink()
    try:
        completed = subprocess.run(
            _argv(binary, source, report, config_file, ignore_dir),
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=_child_env(),
        )
    except OSError as exc:
        return msg("secrets.start", detail=exc.strerror or type(exc).__name__)
    raw = _read_report(report)
    return _classify(completed.returncode, raw, cwd)


def _argv(
    binary: str,
    source: Path,
    report: Path,
    config_file: Path,
    ignore_dir: Path,
) -> list[str]:
    return [
        binary,
        "detect",
        "--no-git",
        "--source",
        str(source),
        "--config",
        str(config_file),
        "--report-format",
        "json",
        "--report-path",
        str(report),
        "--exit-code",
        "1",
        "--redact",
        "--no-banner",
        "--ignore-gitleaks-allow",
        "--gitleaks-ignore-path",
        str(ignore_dir),
    ]


def _read_report(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text()
    except UnicodeDecodeError:
        return None


def _classify(code: int, raw: str | None, cwd: Path) -> tuple[SecretRow, ...] | Text:
    if code not in {0, 1}:
        return msg("secrets.bad_exit", code=code)
    if raw is None:
        return msg("secrets.no_report")
    try:
        return _parse_gitleaks_json(raw, cwd)
    except GitleaksParseError as exc:
        return msg("secrets.unparsed", detail=reason(exc))


def _parse_gitleaks_json(raw: str, cwd: Path) -> tuple[SecretRow, ...]:
    body = _json_array(raw)
    rows: list[SecretRow] = []
    for item in body:
        row = _finding_row(item, cwd)
        if row is not None:
            rows.append(row)
    return tuple(rows)


def _json_array(raw: str) -> list[object]:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise GitleaksParseError(msg("secrets.parse_json")) from None
    if not isinstance(body, list):
        raise GitleaksParseError(msg("secrets.parse_list"))
    return body


def _finding_row(item: object, cwd: Path) -> SecretRow | None:
    if not isinstance(item, dict):
        raise GitleaksParseError(msg("secrets.parse_item"))
    file_name = _required_text(item, "File")
    rule_id = _required_text(item, "RuleID")
    start = _start_line(item)
    if start is None:
        return None
    shown = _repo_file(file_name, cwd)
    end = _end_line(item, start)
    return SecretRow(shown, start, rule_id, _line_digest(cwd / shown, start, end), end)


def _end_line(item: dict[str, object], start: int) -> int:
    end = item.get("EndLine", start)
    if isinstance(end, bool) or not isinstance(end, int):
        raise GitleaksParseError(msg("secrets.parse_field", field="EndLine"))
    return max(end, start)


def _line_digest(path: Path, start: int, end: int) -> str:
    try:
        content = path.read_bytes()
    except OSError:
        raise GitleaksParseError(msg("secrets.parse_unreadable")) from None
    digest = secret_digest(content, start, end)
    if digest is None:
        raise GitleaksParseError(msg("secrets.parse_lines"))
    return digest


def _required_text(item: dict[str, object], key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or value == "":
        raise GitleaksParseError(msg("secrets.parse_field", field=key))
    return value


def _start_line(item: dict[str, object]) -> int | None:
    if "StartLine" not in item:
        raise GitleaksParseError(msg("secrets.parse_field", field="StartLine"))
    start = item["StartLine"]
    if isinstance(start, bool) or not isinstance(start, int):
        raise GitleaksParseError(msg("secrets.parse_field", field="StartLine"))
    if start < 1:
        return None
    return start


def _repo_file(name: str, cwd: Path) -> str:
    relative = repo_relative(cwd, name.replace("\\", "/"))
    if relative is None:
        raise GitleaksParseError(msg("secrets.parse_outside"))
    return relative


def _child_env() -> dict[str, str]:
    return clean_env(drop=_DROPPED_ENV)


def _scope_toml(config: Config, root: Path) -> str:
    names: list[str] = []
    for name in (*config.exclude, ".git", ".bob"):
        if name not in names:
            names.append(name)
    # gitleaks matches these against absolute paths; anchor them at the repo root.
    anchor = _toml_regex(re.escape(root.as_posix().removesuffix("/")))
    parts = [f"'''^{anchor}/(.*/)?{_toml_regex(re.escape(name))}(/|$)'''" for name in names]
    return "[extend]\nuseDefault = true\n[[allowlists]]\npaths = [ " + " , ".join(parts) + " ]\n"


def _toml_regex(pattern: str) -> str:
    return pattern.replace("'", r"\x27")
