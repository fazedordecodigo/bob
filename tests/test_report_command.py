from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from helpers import run_bob

from bob_quality.churn import ChurnUnavailable
from bob_quality.report import _os_detail, load_saved_report, to_json


_COGNITIVE = {
    "file": "src/app.py",
    "name": "add",
    "start_line": 2,
    "end_line": 9,
    "score": 16,
    "language": "python",
}
_CHURN_FILE = {"path": "src/app.py", "commits": 3, "relative": 0.5}
_HOTSPOT = {
    "file": "src/app.py",
    "function": "add",
    "start_line": 4,
    "cc": 2,
    "commits": 3,
}
_MEASURED_CHURN = {
    "kind": "measured",
    "window_days": 14,
    "ends_on": "2026-10-14",
    "files": [_CHURN_FILE],
    "hotspots": [_HOTSPOT],
}
_MINIMAL = {
    "schema_version": 1,
    "commit": "abc",
    "base": "main",
    "generated_at": "2026-10-12T00:00:00Z",
    "tool_versions": {"lizard": "1.24.1"},
    "gates": [{"name": "crap", "status": "passed", "reason": None}],
    "focus": [],
    "top_crap": [],
    "reproduce": "bob check",
    "exit_code": 0,
}

_EN = """# bob report

- Commit: `abc`
- Base: `main`
- Date: 2026-10-12T00:00:00Z
- Tools: lizard 1.24.1

## Verdict

- ✅ `crap`: passed

## Where to focus the review

- No changed file with CRAP risk.

## Top 5 functions by CRAP (diff)

No changed function measured.

## Dependency violations and cycles

- Gate not run.

## New clones

Not run.

## Churn

Churn counts are unavailable. The exit code is unchanged.

## How to reproduce

```
bob check --lang en
```
"""

_PT = """# Relatório bob

- Commit: `abc`
- Base: `main`
- Data: 2026-10-12T00:00:00Z
- Ferramentas: lizard 1.24.1

## Veredito

- ✅ `crap`: passou

## Onde focar o review

- Nenhum arquivo alterado com risco de CRAP.

## Top 5 funções por CRAP (diff)

Nenhuma função alterada medida.

## Violações e ciclos de dependência

- Gate não executado.

## Clones novos

Não executado.

## Rotatividade

Contagens de rotatividade indisponíveis. O código de saída não muda.

## Como reproduzir

```
bob check --lang pt-BR
```
"""


def _save(repo: Path, payload: object, folder: str = ".bob") -> Path:
    directory = repo / folder
    directory.mkdir(parents=True)
    path = directory / "report.json"
    path.write_text(json.dumps(payload) + "\n")
    return path


def test_report_renders_the_saved_json_and_keeps_the_exit_code(tmp_path: Path) -> None:
    saved = _save(tmp_path, _MINIMAL)
    before = saved.read_bytes()

    result = run_bob(tmp_path, "report")

    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout == ""
    assert (tmp_path / ".bob" / "report.md").read_text() == _EN
    loaded = load_saved_report(tmp_path / ".bob")
    assert loaded.schema_version == 1
    assert loaded.cognitive == []
    assert loaded.churn == ChurnUnavailable()
    assert saved.read_bytes() == before
    assert not (tmp_path / ".bob" / "report.md.tmp").exists()


def test_report_follows_the_language_flag(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL)

    result = run_bob(tmp_path, "report", "--lang", "pt-BR")

    assert result.returncode == 0
    assert (tmp_path / ".bob" / "report.md").read_text() == _PT


def test_report_restores_diff_coverage_and_test_smells(tmp_path: Path) -> None:
    coverage = {
        "typescript": 85.5,
        "python": 100,
        "uncovered": [{"file": "src/app.ts", "line": 12}],
    }
    smells = [
        {"file": "tests/app.test.ts", "line": 7, "rule": "no-conditional-expect", "waiver": None},
        {"file": "tests/test_app.py", "line": 10, "rule": "assert-true", "waiver": "legacy test"},
    ]
    _save(
        tmp_path,
        {
            **_MINIMAL,
            "gates": [
                {"name": "coverage", "status": "passed"},
                {"name": "test_smells", "status": "warn"},
            ],
            "diff_coverage": coverage,
            "test_smells": smells,
        },
    )

    result = run_bob(tmp_path, "report")

    assert result.returncode == 0, result.stderr
    markdown = (tmp_path / ".bob" / "report.md").read_text()
    assert "## Diff coverage\n" in markdown
    assert "| typescript | 85.50% |\n| python | 100.00% |\n- `src/app.ts:12`" in markdown
    assert "## Diff tests\n" in markdown
    assert "| `tests:tests/app.test.ts:7:no-conditional-expect` | — |" in markdown
    assert "| `tests:tests/test_app.py:10:assert-true` | legacy test |" in markdown
    reserialized = to_json(load_saved_report(tmp_path / ".bob"))
    assert reserialized["diff_coverage"] == coverage
    assert reserialized["test_smells"] == smells


def test_report_keeps_an_empty_test_smells_section(tmp_path: Path) -> None:
    _save(tmp_path, {**_MINIMAL, "test_smells": []})

    result = run_bob(tmp_path, "report")

    assert result.returncode == 0, result.stderr
    assert "## Diff tests\n\nNo smells in the changed tests." in (
        tmp_path / ".bob" / "report.md"
    ).read_text()


def test_report_language_before_the_command(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL)

    result = run_bob(tmp_path, "--lang", "pt-BR", "report")

    assert result.returncode == 0
    assert (tmp_path / ".bob" / "report.md").read_text() == _PT


def test_report_help_follows_the_language(tmp_path: Path) -> None:
    english = run_bob(tmp_path, "report", "--help")
    portuguese = run_bob(tmp_path, "report", "--lang", "pt-BR", "--help")

    assert english.returncode == 0
    assert "Render report.json from a directory as Markdown" in english.stdout
    assert portuguese.returncode == 0
    assert "Renderiza o report.json de uma pasta como Markdown" in portuguese.stdout
    assert not (tmp_path / ".bob").exists()


def test_report_reads_another_directory_and_writes_another_file(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL, folder="saved")

    result = run_bob(tmp_path, "report", "--in", "saved", "--out", "out/nested/summary.md")

    assert result.returncode == 0
    assert (tmp_path / "out" / "nested" / "summary.md").read_text() == _EN
    assert not (tmp_path / ".bob").exists()
    assert not (tmp_path / "saved" / "report.md").exists()


def test_report_is_idempotent(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL)
    first = run_bob(tmp_path, "report")
    written = (tmp_path / ".bob" / "report.md").read_bytes()

    second = run_bob(tmp_path, "report")

    assert first.returncode == 0
    assert second.returncode == 0
    assert (tmp_path / ".bob" / "report.md").read_bytes() == written


@pytest.mark.parametrize("code", [0, 1, 2, 3, 4])
def test_report_returns_the_stored_exit_code(tmp_path: Path, code: int) -> None:
    payload = dict(_MINIMAL)
    payload["exit_code"] = code
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")

    assert result.returncode == code
    assert (tmp_path / ".bob" / "report.md").read_text().startswith("# bob report\n")


def test_report_renders_legacy_focus_risk_labels(tmp_path: Path) -> None:
    payload = {
        **_MINIMAL,
        "focus": [
            {"file": "first.py", "risk": "high", "clone": False},
            {"file": "second.py", "risk": "low"},
        ],
    }
    _save(tmp_path, payload)

    assert run_bob(tmp_path, "report").returncode == 0

    markdown = (tmp_path / ".bob" / "report.md").read_text()
    assert "- `first.py` (risk high)\n" in markdown
    assert "- `second.py` (risk low)\n" in markdown


def test_report_renders_a_failed_gate_a_clone_and_a_metric(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["exit_code"] = 1
    payload["gates"] = [
        {"name": "crap", "status": "failed", "reason": "over the limit"},
        {"name": "dry", "status": "warn"},
        {"name": "deps", "status": "failed", "reason": "tool missing"},
        {"name": "mutate", "status": "not_run"},
    ]
    payload["focus"] = [{"file": "app.py", "risk": 12, "clone": True}]
    payload["top_crap"] = [
        {
            "name": "add",
            "file": "app.py",
            "start_line": 4,
            "coverage": 0.5,
            "cc": 2,
            "crap": 2.25,
            "delta": 1.5,
        },
        {
            "name": "old",
            "file": "old.py",
            "start_line": 9,
            "coverage": 1,
            "cc": 1,
            "crap": 1,
            "delta": None,
        },
    ]
    payload["clones"] = [
        {
            "first_file": "a.py",
            "first_start": 1,
            "first_end": 2,
            "second_file": "b.py",
            "second_start": 3,
            "second_end": 4,
            "lines": 2,
            "tokens": 10,
            "similarity": 1,
        }
    ]
    payload["dependencies"] = [
        {"origin": "app", "destination": "core", "rule": "Forbidden dependency cycle"}
    ]
    payload["old_dependencies"] = [
        {"origin": "legacy", "destination": "util", "rule": "old rule"}
    ]
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 1
    assert "- ❌ `crap`: failed (over the limit)" in markdown
    assert "- ⚠️ `dry`: warning" in markdown
    assert "- ❌ `deps`: failed (tool missing)" in markdown
    assert "- ⏭️ `mutate`: not run" in markdown
    assert "- `app.py` (risk 12, clone)" in markdown
    assert "| add | app.py:4 | 2 | 50% | 2.25 | 1.5 |" in markdown
    assert "| old | old.py:9 | 1 | 100% | 1 | — |" in markdown
    assert (
        "- `a.py:1-2` ↔ `b.py:3-4` — 2 lines, 10 tokens, similarity 100%" in markdown
    )
    assert "- `app → core` (Forbidden dependency cycle)" in markdown
    assert "- `legacy → util` (old rule) (outside the diff; does not block)" in markdown


def test_report_renders_an_exact_clone_and_old_debt(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["old_debt"] = [
        {"name": "legacy", "file": "old.py", "start_line": 9, "crap": 30}
    ]
    payload["clones"] = [
        {
            "first_file": "a.py",
            "first_start": 1,
            "first_end": 2,
            "second_file": "b.py",
            "second_start": 3,
            "second_end": 4,
            "lines": 2,
            "tokens": 10,
            "kind": "exact",
        },
        {
            "first_file": "c.py",
            "first_start": 1,
            "first_end": 2,
            "second_file": "d.py",
            "second_start": 3,
            "second_end": 4,
            "lines": 2,
            "tokens": 10,
        },
    ]
    payload["mutation"] = {
        "no_coverage": {"total": 1, "functions": [{"file": "app.py", "function": "add", "count": 1}]}
    }
    payload["survivors"] = [
        {
            "id": "app.add__mutmut_1",
            "function": "add",
            "file": "app.py",
            "line": 4,
            "operator": "ROR",
            "target": "app.py::add::ROR",
        }
    ]
    payload["waivers"] = [
        {"id": "fn", "reason": "because", "author": "ada", "date": "2026-10-11"}
    ]
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "legacy" in markdown
    assert "old.py:9" in markdown
    assert "similarity exact" in markdown
    assert "similarity —" in markdown
    assert "`app.py::add::ROR`" in markdown
    assert "| `fn` | because | ada | 2026-10-11 |" in markdown
    assert "| add | app.py | 1 |" in markdown


def test_report_reloads_the_typed_sections_without_changing_the_json(tmp_path: Path) -> None:
    sections = {
        "focus": [{"file": "app.py", "risk": 12.5, "clone": False}, {"file": "old.py", "risk": "high"}],
        "top_crap": [
            _metric(lang="python", module="app", end_line=9, changed=True, delta=None),
            _metric(name="sub", cc=3.0, delta=-1),
        ],
        "old_debt": [
            {"name": "legacy", "file": "old.py", "start_line": 9, "crap": 30},
            {**_metric(name="older", lang="typescript", module="old", end_line=20, changed=False)},
        ],
        "waivers": [{"id": "fn", "reason": "because", "author": "ada", "date": "2026-10-11"}],
        "survivors": [
            {
                "id": "app.add__mutmut_1",
                "function": "add",
                "file": "app.py",
                "line": 4,
                "operator": None,
                "status": "survived",
                "waiver": None,
                "blocking": True,
                "target": "app.py::add::ROR",
            },
            {"id": "app.sub__mutmut_2", "function": "sub", "file": "app.py", "line": 8, "waiver": "ok", "blocking": False},
        ],
        "mutation": {
            "remutated": ["app.py::add"],
            "reused": [],
            "no_coverage": {"total": 1, "functions": [{"file": "app.py", "function": "add", "count": 1}]},
        },
        "typing": {
            "findings": [
                {"file": "app.py", "line": 3, "code": "arg-type", "disposition": "blocking", "waiver_id": "types:app.py:3"}
            ]
        },
    }
    _save(tmp_path, {**_MINIMAL, **sections})

    reserialized = to_json(load_saved_report(tmp_path / ".bob"))

    assert {key: reserialized[key] for key in sections} == sections
    assert json.dumps(reserialized["top_crap"]) == json.dumps(sections["top_crap"])


def test_missing_report_exits_4_and_writes_nothing(tmp_path: Path) -> None:
    result = run_bob(tmp_path, "report", "--lang", "pt-BR")
    missing = tmp_path / ".bob" / "report.json"

    assert result.returncode == 4
    assert result.stderr == f"report file not found: {missing}\n"
    assert result.stdout == ""
    assert "baseline" not in result.stderr.lower()
    assert not (tmp_path / ".bob").exists()
    assert not (tmp_path / "out").exists()


def test_invalid_report_does_not_truncate_an_existing_file(tmp_path: Path) -> None:
    saved = _save(tmp_path, [])
    destination = tmp_path / ".bob" / "report.md"
    destination.write_text("keep\n")

    result = run_bob(tmp_path, "report")

    assert result.returncode == 4
    assert result.stderr == f"invalid report: {saved} (must be an object)\n"
    assert destination.read_text() == "keep\n"
    assert not (tmp_path / ".bob" / "report.md.tmp").exists()


_CLONE = {
    "first_file": "a.py",
    "first_start": 1,
    "first_end": 2,
    "second_file": "b.py",
    "second_start": 3,
    "second_end": 4,
    "lines": 2,
    "tokens": 10,
}


def _metric(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "name": "add",
        "file": "app.py",
        "start_line": 4,
        "coverage": 0.5,
        "cc": 2,
        "crap": 2.25,
    }
    row.update(overrides)
    return row


def _supply_item(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "kind": "missing",
        "index": "pypi",
        "name": "left",
        "file": "pyproject.toml",
        "line": 14,
        "effect": "block",
        "waiver": None,
    }
    row.update(overrides)
    return row


def _finding(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "tool": "bandit",
        "rule": "B602",
        "file": "src/app.py",
        "line": 4,
        "end_line": 4,
        "severity": "HIGH",
        "disposition": "fail",
        "waiver": None,
    }
    row.update(overrides)
    return row


def _secret(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "file": "src/app.py",
        "line": 12,
        "rule_id": "aws-access-token",
    }
    row.update(overrides)
    row.setdefault(
        "waiver_id", f"secret:{row['rule_id']}:{row['file']}:{row['line']}"
    )
    return row


def _dead(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "file": "app.py",
        "line": 4,
        "name": "add",
        "kind": "function",
        "language": "python",
        "confidence": 60,
        "waiver": None,
    }
    row.update(overrides)
    return row


_DEAD_KINDS = (
    ("python", "attribute", 0),
    ("python", "class", 100),
    ("python", "function", 60),
    ("python", "import", 1),
    ("python", "method", 50),
    ("python", "property", 40),
    ("python", "variable", 30),
    ("python", "unreachable_code", 90),
    ("typescript", "export", None),
    ("typescript", "type", None),
    ("typescript", "enum_member", None),
    ("typescript", "namespace_member", None),
    ("typescript", "ns_export", None),
    ("typescript", "ns_type", None),
)


@pytest.mark.parametrize(("language", "kind", "confidence"), _DEAD_KINDS)
def test_report_renders_a_saved_dead_symbol(
    tmp_path: Path, language: str, kind: str, confidence: int | None
) -> None:
    payload = dict(_MINIMAL)
    payload["dead_code"] = {"symbols": [_dead(language=language, kind=kind, confidence=confidence)]}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert f"- `app.py:4` {kind} `add`" in markdown
    if confidence is None:
        assert "- `app.py:4` " + kind + " `add`" in markdown
        assert "%" not in markdown.split("## Dead code", 1)[1]
    else:
        assert f"- `app.py:4` {kind} `add` {confidence}%" in markdown


def test_report_renders_a_waived_dead_symbol(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["gates"] = [{"name": "dead_code", "status": "passed", "reason": "vulture quiet"}]
    payload["dead_code"] = {
        "symbols": [_dead(waiver="dead:app.py:4:add", confidence=60)]
    }
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "- `app.py:4` function `add` 60% waiver `dead:app.py:4:add`" in markdown


def test_report_renders_an_empty_dead_section_with_its_reason(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["gates"] = [{"name": "dead_code", "status": "passed", "reason": "vulture quiet"}]
    payload["dead_code"] = {"symbols": []}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "No unused symbol in the diff." in markdown
    assert "vulture quiet" in markdown


def test_report_renders_dead_code_that_did_not_run(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["gates"] = [{"name": "dead_code", "status": "not_run", "reason": "no files"}]
    payload["dead_code"] = {"symbols": []}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "## Dead code" in markdown
    assert "Not run (no files)." in markdown


def test_report_renders_a_dead_symbol_on_the_first_line(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["dead_code"] = {"symbols": [_dead(line=1)]}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "- `app.py:1` function `add` 60%" in markdown


def test_report_renders_a_dead_symbol_without_a_waiver_key(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    symbol = _dead()
    del symbol["waiver"]
    payload["dead_code"] = {"symbols": [symbol]}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "- `app.py:4` function `add` 60%" in markdown
    assert "waiver" not in markdown


def test_report_renders_saved_secrets(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["secrets"] = [
        _secret(),
        _secret(file="src/old.py", line=2, rule_id="generic-api-key"),
    ]
    payload["secrets_waived"] = [
        {**_secret(line=13), "in_diff": False, "reason": "placeholder"},
        {**_secret(line=14), "in_diff": True, "reason": "fixture"},
    ]
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "\n\n## Secrets\n\n| Target | File | Line | Rule |\n|---|---|---:|---|\n" in markdown
    assert (
        "| `secret:aws-access-token:src/app.py:12` | src/app.py | 12 | aws-access-token |"
        in markdown
    )
    assert (
        "| `secret:generic-api-key:src/old.py:2` | src/old.py | 2 | generic-api-key |"
        in markdown
    )
    assert "\n\nWaived; does not block.\n\n" in markdown
    assert (
        "| `secret:aws-access-token:src/app.py:13` | src/app.py | 13 "
        "| aws-access-token | outside the diff | placeholder |"
    ) in markdown
    assert (
        "| `secret:aws-access-token:src/app.py:14` | src/app.py | 14 "
        "| aws-access-token | changed line | fixture |"
    ) in markdown


def test_report_renders_a_v1_secret_row_without_end_line_or_waiver_id(tmp_path: Path) -> None:
    payload = {**_MINIMAL, "exit_code": 1}
    payload["gates"] = [{"name": "secrets", "status": "failed", "reason": "1 new secret in the diff"}]
    payload["secrets"] = [{"file": "src/app.py", "line": 12, "rule_id": "aws-access-token"}]
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 1, result.stderr
    assert "| `secret:aws-access-token:src/app.py:12` | src/app.py | 12 | aws-access-token |" in markdown


def test_report_renders_saved_security_and_types(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["security"] = {
        "findings": [
            {
                "tool": "bandit",
                "rule": "B602",
                "file": "src/app.py",
                "line": 4,
                "end_line": 6,
                "severity": "HIGH",
                "disposition": "fail",
                "waiver": None,
            },
            {
                "tool": "bandit",
                "rule": "B404",
                "file": "src/app.py",
                "line": 1,
                "end_line": 1,
                "severity": "LOW",
                "disposition": "warn",
                "waiver": None,
            },
            {
                "tool": "semgrep",
                "rule": "rule",
                "file": "src/app.py",
                "line": 2,
                "end_line": 2,
                "severity": "MEDIUM",
                "disposition": "waived",
                "waiver": "because",
            },
            {
                "tool": "semgrep",
                "rule": "other",
                "file": "src/old.py",
                "line": 9,
                "end_line": 9,
                "severity": "INFO",
                "disposition": "off_diff",
                "waiver": None,
            },
        ],
        "unmeasured": ["semgrep"],
    }
    payload["typing"] = {
        "absent": [],
        "checkers": [],
        "findings": [
            {
                "kind": "diagnostic",
                "disposition": "blocking",
                "file": "src/app.py",
                "line": 4,
                "code": "assignment",
                "tool": "mypy",
                "waiver_id": "typing:src/app.py:4:assignment",
            }
        ],
        "unscanned": [{"file": "src/old.py", "reason": "unreadable"}],
    }
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "| bandit | B602 | src/app.py:4-6 | HIGH | fail | — |" in markdown
    assert "| bandit | B404 | src/app.py:1 | LOW | warn | — |" in markdown
    assert "| semgrep | rule | src/app.py:2 | MEDIUM | waived | because |" in markdown
    assert "| semgrep | other | src/old.py:9 | INFO | off diff | — |" in markdown
    assert "| `src/app.py` | 4 | `assignment` | blocking | `typing:src/app.py:4:assignment` |" in markdown


def test_report_accepts_saved_typing_without_unscanned(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["typing"] = {"absent": [], "checkers": [], "findings": []}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")

    assert result.returncode == 0
    assert result.stderr == ""


def test_report_renders_an_empty_security_report(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["security"] = {"findings": [], "unmeasured": []}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "\n\n## Security\n\nNo findings.\n" in markdown


def test_report_renders_saved_supply(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["supply"] = {
        "measured": ["python"],
        "skipped": ["typescript"],
        "findings": [
            _supply_item(
                name="no|such",
                effect="waived",
                waiver="supply:missing:pypi:no|such",
            ),
            {
                "kind": "undeclared",
                "file": "src/app.py",
                "module": "requests",
                "line": 3,
                "effect": "block",
                "waiver": None,
            },
            {
                "kind": "advisory",
                "advisory": "GHSA-1111",
                "index": "npm",
                "name": "left-pad",
                "severity": "HIGH",
                "file": "package.json",
                "line": 8,
                "effect": "block",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "advisory",
                "advisory": "GHSA-9",
                "index": "npm",
                "name": "left-pad",
                "file": "package.json",
                "line": 9,
                "cause": "dns",
                "effect": "warn",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "advisory",
                "advisory": "GHSA-0000-0000-0000",
                "index": "pypi",
                "name": "left",
                "file": "pyproject.toml",
                "line": 5,
                "cause": "no_severity",
                "effect": "warn",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "existence",
                "index": "pypi",
                "name": "left",
                "file": "pyproject.toml",
                "line": 6,
                "cause": "dns",
                "effect": "warn",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "advisory",
                "advisory": None,
                "index": "npm",
                "name": "orphan",
                "file": "package.json",
                "line": 2,
                "cause": "timeout",
                "effect": "warn",
                "waiver": None,
            },
        ],
    }
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "typescript did not measure." in markdown
    assert (
        "| `no\\|such` | `pyproject.toml:14` | missing on PyPI, waived as "
        "`supply:missing:pypi:no|such` | waived |"
    ) in markdown
    assert "| `requests` | `src/app.py:3` | undeclared import | blocks |" in markdown
    assert "| `left-pad` | `package.json:8` | HIGH advisory GHSA-1111 | blocks |" in markdown
    assert (
        "| `left-pad` | `package.json:9` | advisory GHSA-9 left unverified (DNS failure) | warns |"
    ) in markdown
    assert (
        "| `left` | `pyproject.toml:5` | advisory GHSA-0000-0000-0000, no severity published | warns |"
    ) in markdown
    assert (
        "| `left` | `pyproject.toml:6` | registry DNS failure, left unverified | warns |"
    ) in markdown
    assert (
        "| `orphan` | `package.json:2` | registry timeout, left unverified | warns |"
    ) in markdown


def test_saved_supply_keeps_the_index(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["supply"] = {
        "measured": ["python"],
        "skipped": [],
        "findings": [
            _supply_item(),
            {
                "kind": "advisory",
                "advisory": "GHSA-1111",
                "index": "npm",
                "name": "left-pad",
                "severity": "HIGH",
                "file": "package.json",
                "line": 8,
                "effect": "block",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "existence",
                "index": "pypi",
                "name": "left",
                "file": "pyproject.toml",
                "line": 6,
                "cause": "dns",
                "effect": "warn",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "advisory",
                "advisory": "GHSA-9",
                "index": "npm",
                "name": "left-pad",
                "file": "package.json",
                "line": 9,
                "cause": "dns",
                "effect": "warn",
                "waiver": None,
            },
            {
                "kind": "unverified",
                "question": "advisory",
                "advisory": None,
                "index": "npm",
                "name": "orphan",
                "file": "package.json",
                "line": 2,
                "cause": "timeout",
                "effect": "warn",
                "waiver": None,
            },
        ],
    }
    _save(tmp_path, payload)

    report = load_saved_report(tmp_path / ".bob")

    assert report.supply is not None
    assert [row.finding.index for row in report.supply.rows] == [
        "pypi",
        "npm",
        "pypi",
        "npm",
        "npm",
    ]


def test_report_renders_an_unmeasured_supply_section(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["supply"] = {"measured": [], "skipped": [], "findings": []}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "\n\n## New dependencies\n\nno configured language produced a measurement\n" in markdown


def test_report_renders_saved_churn(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["churn"] = {
        "kind": "measured",
        "window_days": 14,
        "ends_on": "2026-10-14",
        "files": [
            {"path": "src/app.py", "commits": 3, "relative": 0.5},
            {"path": "src/lib.py", "commits": 1},
            {"path": "src/z.py", "commits": 1, "relative": None},
        ],
        "hotspots": [
            {
                "file": "src/app.py",
                "function": "add",
                "start_line": 4,
                "cc": 2,
                "commits": 3,
            }
        ],
    }
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()
    loaded = load_saved_report(tmp_path / ".bob")

    assert result.returncode == 0
    assert (
        "## Churn\n"
        "\n"
        "Window: 14 days ending 2026-10-14.\n"
        "Diffusion: 3 files, 1 modules.\n"
        "Modules: `src`.\n"
        "\n"
        "| File | Commits | Relative |\n"
        "|---|---:|---:|\n"
        "| `src/app.py` | 3 | 0.5000 |\n"
        "| `src/lib.py` | 1 | n/a |\n"
        "| `src/z.py` | 1 | n/a |\n"
        "\n"
        "| Function | File | CC | Commits | Hotspot |\n"
        "|---|---|---:|---:|---:|\n"
        "| `add` | `src/app.py:4` | 2 | 3 | 6 |\n"
    ) in markdown
    assert [item.changed_ratio for item in loaded.churn.files] == [0.5, None, None]


def test_report_renders_saved_cognitive(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["gates"] = [
        {"name": "crap", "status": "passed", "reason": None},
        {"name": "cognitive", "status": "failed", "reason": None},
    ]
    payload["cognitive"] = [
        {
            "file": "src/app.py",
            "name": "add",
            "start_line": 2,
            "end_line": 9,
            "score": 16,
            "language": "python",
            "waiver_id": "cognitive:src/app.py:add",
        }
    ]
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()
    loaded = load_saved_report(tmp_path / ".bob")

    assert result.returncode == 0
    assert (
        "| `add` | `src/app.py:2-9` | 16 | python | `cognitive:src/app.py:add` |"
        in markdown
    )
    assert loaded.cognitive[0].language == "python"
    assert loaded.cognitive[0].score == 16


def test_report_renders_unavailable_churn(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["churn"] = {"kind": "unavailable"}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")

    assert result.returncode == 0
    assert "Churn counts are unavailable. The exit code is unchanged." in (
        tmp_path / ".bob" / "report.md"
    ).read_text()


def test_report_renders_an_empty_secrets_list(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["secrets"] = []
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "\n\n## Secrets\n\nNo new secret in the diff.\n" in markdown


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        ("not-json", "line 1, column 1 (Expecting value)"),
        ({"schema_version": 2}, "commit (missing)"),
        ({**_MINIMAL, "schema_version": True}, "schema_version (must be one of 1)"),
        ({**_MINIMAL, "exit_code": 9}, "exit_code (must be one of 0, 1, 2, 3, 4)"),
        ({**_MINIMAL, "exit_code": True}, "exit_code (must be one of 0, 1, 2, 3, 4)"),
        ({**_MINIMAL, "exit_code": 1.5}, "exit_code (must be one of 0, 1, 2, 3, 4)"),
        ({key: value for key, value in _MINIMAL.items() if key != "commit"}, "commit (missing)"),
        ({**_MINIMAL, "gates": [{"name": "crap", "status": "nope"}]}, "status (must be one of passed, warn, failed, not_run)"),
        ({**_MINIMAL, "gates": [{"name": "crap", "status": ["passed"]}]}, "status (must be one of passed, warn, failed, not_run)"),
        ({**_MINIMAL, "gates": [{"name": "crap", "status": None}]}, "status (must be one of passed, warn, failed, not_run)"),
        ({**_MINIMAL, "gates": [{"name": 1, "status": "passed"}]}, "name (must be a string)"),
        ({**_MINIMAL, "gates": [{"status": "passed"}]}, "name (must be a string)"),
        ({**_MINIMAL, "gates": "crap"}, "gates (must be a list)"),
        ({**_MINIMAL, "focus": [{"risk": 1}]}, "file (must be a string)"),
        ({**_MINIMAL, "top_crap": [{"name": "add"}]}, "file (must be a string)"),
        ({**_MINIMAL, "clones": [{"first_file": "a.py"}]}, "second_file (must be a string)"),
        ({**_MINIMAL, "tool_versions": {"lizard": 1}}, "tool_versions.lizard (must be a string)"),
        ({**_MINIMAL, "mutation": []}, "mutation (must be an object)"),
        ({**_MINIMAL, "mutation": {"no_coverage": {"total": "1", "functions": []}}}, "total (must be an integer)"),
        ({**_MINIMAL, "dependencies": [{"origin": "app"}]}, "destination (must be a string)"),
        ({**_MINIMAL, "old_debt": [{"name": "legacy"}]}, "file (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x"}]}, "function (must be a string)"),
        ({**_MINIMAL, "focus": [{"file": "app.py"}]}, "risk (missing)"),
        ({**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": "false"}]}, "clone (must be a boolean)"),
        ({**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": 0}]}, "clone (must be a boolean)"),
        ({**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": None}]}, "clone (must be a boolean)"),
        ({**_MINIMAL, "gates": [{"name": "crap", "status": "passed", "reason": 1}]}, "reason (must be a string)"),
        ({**_MINIMAL, "gates": [1]}, "gates[0] (must be an object)"),
        ({**_MINIMAL, "top_crap": [_metric(coverage=True)]}, "coverage (must be a number)"),
        ({**_MINIMAL, "top_crap": [_metric(cc="2")]}, "cc (must be a number)"),
        ({**_MINIMAL, "top_crap": [_metric(crap=None)]}, "crap (must be a number)"),
        ({**_MINIMAL, "top_crap": [_metric(delta="up")]}, "delta (must be a number)"),
        ({**_MINIMAL, "top_crap": [_metric(start_line=True)]}, "start_line (must be an integer)"),
        ({**_MINIMAL, "old_debt": [{"name": "legacy", "file": "old.py", "start_line": 9}]}, "crap (must be a number)"),
        ({**_MINIMAL, "dependencies": [{"origin": "app", "destination": "core"}]}, "rule (must be a string)"),
        ({**_MINIMAL, "clones": [{**_CLONE, "tokens": "10"}]}, "tokens (must be an integer)"),
        ({**_MINIMAL, "clones": [{**_CLONE, "similarity": "high"}]}, "similarity (must be a number)"),
        ({**_MINIMAL, "clones": [{**_CLONE, "kind": None}]}, "kind (must be a string)"),
        ({**_MINIMAL, "mutation": {"no_coverage": 1}}, "no_coverage (must be an object)"),
        ({**_MINIMAL, "mutation": {"no_coverage": {"total": 1, "functions": [{"file": "a.py"}]}}}, "function (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py"}]}, "line (must be an integer)"),
        ({**_MINIMAL, "tool_versions": []}, "tool_versions (must be an object)"),
        ({**_MINIMAL, "dead_code": "nope"}, "dead_code (must have the keys symbols)"),
        ({**_MINIMAL, "secrets": "nope"}, "secrets (must be a list)"),
        ({**_MINIMAL, "security": "nope"}, "security (must have the keys findings, unmeasured)"),
        ({**_MINIMAL, "security": {}}, "security (must have the keys findings, unmeasured)"),
        ({**_MINIMAL, "security": {"findings": []}}, "security (must have the keys findings, unmeasured)"),
        ({**_MINIMAL, "security": {"unmeasured": []}}, "security (must have the keys findings, unmeasured)"),
        ({**_MINIMAL, "security": {"findings": [], "unmeasured": [1]}}, "unmeasured[0] (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [], "unmeasured": "nope"}}, "unmeasured (must be a list)"),
        ({**_MINIMAL, "security": {"findings": {}, "unmeasured": []}}, "findings (must be a list)"),
        ({**_MINIMAL, "security": {"findings": [_finding(disposition="nope")], "unmeasured": []}}, "disposition (must be one of fail, warn, off_diff, waived)"),
        ({**_MINIMAL, "security": {"findings": [_finding(waiver="because")], "unmeasured": []}}, "waiver (must be null)"),
        ({**_MINIMAL, "security": {"findings": [_finding(disposition="waived", waiver="")], "unmeasured": []}}, "waiver (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(disposition="waived", waiver=None)], "unmeasured": []}}, "waiver (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(line="4")], "unmeasured": []}}, "line (must be an integer)"),
        ({**_MINIMAL, "security": {"findings": [_finding(tool=1)], "unmeasured": []}}, "tool (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(rule=1)], "unmeasured": []}}, "rule (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(file=1)], "unmeasured": []}}, "file (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(end_line="4")], "unmeasured": []}}, "end_line (must be an integer)"),
        ({**_MINIMAL, "security": {"findings": [_finding(severity=1)], "unmeasured": []}}, "severity (must be a string)"),
        ({**_MINIMAL, "security": {"findings": [_finding(disposition=["fail"])], "unmeasured": []}}, "disposition (must be one of fail, warn, off_diff, waived)"),
        ({**_MINIMAL, "supply": "nope"}, "supply (must be an object)"),
        ({**_MINIMAL, "supply": {}}, "supply.measured (missing)"),
        ({**_MINIMAL, "supply": {"measured": [], "skipped": []}}, "supply.findings (missing)"),
        ({**_MINIMAL, "supply": {"measured": [], "findings": []}}, "supply.skipped (missing)"),
        ({**_MINIMAL, "supply": {"skipped": [], "findings": []}}, "supply.measured (missing)"),
        ({**_MINIMAL, "supply": {"measured": "python", "skipped": [], "findings": []}}, "supply.measured (must be a list)"),
        ({**_MINIMAL, "supply": {"measured": [1], "skipped": [], "findings": []}}, "supply.measured[0] (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["nope"], "skipped": [], "findings": []}}, "supply.measured (must be one of python, typescript)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [1], "findings": []}}, "supply.skipped[0] (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": [], "skipped": ["nope"], "findings": []}}, "supply.skipped (must be one of python, typescript)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": {}}}, "findings (must be a list)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(kind="nope")]}}, "kind (must be one of missing, undeclared, advisory, unverified)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="warn")]}}, "effect (unexpected value)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="waived", waiver="")]}}, "waiver (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="waived", waiver=None)]}}, "waiver (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(waiver="because")]}}, "waiver (must be null)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(name=1)]}}, "name (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(index="crates")]}}, "index (must be one of npm, pypi)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(index=1)]}}, "index (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(file=1)]}}, "file (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(line="14")]}}, "line (must be an integer)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": 1, "module": "requests", "line": 3, "effect": "block", "waiver": None}]}}, "file (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": "src/app.py", "module": 1, "line": 3, "effect": "block", "waiver": None}]}}, "module (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": "src/app.py", "module": "requests", "line": "3", "effect": "block", "waiver": None}]}}, "line (must be an integer)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": 1, "index": "npm", "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "advisory (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": 1, "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "index (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "crates", "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "index (must be one of npm, pypi)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": 1, "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "name (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": 1, "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "severity (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "EXTREME", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}}, "severity (must be one of CRITICAL, HIGH, LOW, MODERATE)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "HIGH", "file": 1, "line": 8, "effect": "block", "waiver": None}]}}, "file (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "HIGH", "file": "package.json", "line": "8", "effect": "block", "waiver": None}]}}, "line (must be an integer)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "nope", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}}, "question (must be one of existence, advisory)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": 1, "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}}, "index (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "crates", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}}, "index (must be one of npm, pypi)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": 1, "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}}, "name (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": 1, "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}}, "file (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": "6", "cause": "dns", "effect": "warn", "waiver": None}]}}, "line (must be an integer)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": 1, "effect": "warn", "waiver": None}]}}, "cause (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "nope", "effect": "warn", "waiver": None}]}}, "cause (must be one of dns, timeout, undecided)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "no_severity", "effect": "warn", "waiver": None}]}}, "cause (must be one of dns, timeout, undecided)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": 1, "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": "dns", "effect": "warn", "waiver": None}]}}, "advisory (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": "GHSA-9", "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": 1, "effect": "warn", "waiver": None}]}}, "cause (must be a string)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": "GHSA-9", "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": "nope", "effect": "warn", "waiver": None}]}}, "cause (must be one of dns, no_severity, timeout, undecided)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": None, "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "no_severity", "effect": "warn", "waiver": None}]}}, "advisory (missing)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "block", "waiver": None}]}}, "effect (unexpected value)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "waived", "waiver": "ok"}]}}, "effect (unexpected value)"),
        ({**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": "src/app.py", "module": "requests", "line": 3, "effect": "nope", "waiver": None}]}}, "effect (must be one of block, warn, waived)"),
        ({**_MINIMAL, "typing": "nope"}, "typing (must have the keys findings)"),
        ({**_MINIMAL, "typing": {}}, "typing (must have the keys findings)"),
        ({**_MINIMAL, "typing": {"findings": [{"file": 1, "line": 4, "code": "assignment", "disposition": "blocking", "waiver_id": "typing:x"}]}}, "file (must be a string)"),
        ({**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": "4", "code": "assignment", "disposition": "blocking", "waiver_id": "typing:x"}]}}, "line (must be an integer)"),
        ({**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": 1, "disposition": "blocking", "waiver_id": "typing:x"}]}}, "code (must be a string)"),
        ({**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": "assignment", "disposition": 1, "waiver_id": "typing:x"}]}}, "disposition (must be a string)"),
        ({**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": "assignment", "disposition": "blocking", "waiver_id": 1}]}}, "waiver_id (must be a string)"),
        ({**_MINIMAL, "typing": {"findings": "nope"}}, "findings (must be a list)"),
        ({**_MINIMAL, "typing": {"findings": [], "unscanned": "nope"}}, "unscanned (must be a list)"),
        ({**_MINIMAL, "typing": {"findings": [], "unscanned": [1]}}, "unscanned[0] (must be an object)"),
        (
            {**_MINIMAL, "typing": {"findings": [], "unscanned": [{"file": 1, "reason": "unreadable"}]}},
            "file (must be a string)",
        ),
        (
            {**_MINIMAL, "typing": {"findings": [], "unscanned": [{"file": "src/a.py", "reason": 1}]}},
            "reason (must be a string)",
        ),
        ({**_MINIMAL, "secrets": [1]}, "secrets[0] (must be an object)"),
        ({**_MINIMAL, "secrets": [_secret(line=0)]}, "secrets (secret line)"),
        ({**_MINIMAL, "secrets": [_secret(line="12")]}, "line (must be an integer)"),
        ({**_MINIMAL, "secrets": [_secret(file=1)]}, "file (must be a string)"),
        ({**_MINIMAL, "secrets": [_secret(rule_id=1)]}, "rule_id (must be a string)"),
        (
            {
                **_MINIMAL,
                "secrets": [
                    _secret(file="src/old.py", line=2, rule_id="generic-api-key"),
                    _secret(),
                ],
            },
            "secrets (secret rows are unsorted)",
        ),
        ({**_MINIMAL, "secrets": [_secret(), _secret()]}, "secrets (duplicate secret row)"),
        ({**_MINIMAL, "secrets": [_secret(waiver_id="secret:aws-access-token:src/app.py:12:0123456789ab")]}, "waiver_id (must be one of secret:aws-access-token:src/app.py:12)"),
        ({**_MINIMAL, "secrets": [_secret(end_line="12")]}, "end_line (must be an integer)"),
        ({**_MINIMAL, "secrets": [_secret(end_line=11)]}, "secrets (secret line)"),
        (
            {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(end_line=11), "in_diff": True, "reason": "x"}]},
            "secrets (secret line)",
        ),
        ({**_MINIMAL, "secrets": [_secret(waiver_id="secret:aws-access-token:src/app.py:13")]}, "waiver_id (must be one of secret:aws-access-token:src/app.py:12)"),
        ({**_MINIMAL, "secrets": [_secret(waiver_id=1)]}, "waiver_id (must be a string)"),
        ({**_MINIMAL, "secrets": [_secret(waiver_id="0123456789ab")]}, "waiver_id (must be one of secret:aws-access-token:src/app.py:12)"),
        ({**_MINIMAL, "secrets": [], "secrets_waived": "nope"}, "secrets_waived (must be a list)"),
        (
            {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(waiver_id="secret:x"), "in_diff": True, "reason": "x"}]},
            "waiver_id (must be one of secret:aws-access-token:src/app.py:12)",
        ),
        ({**_MINIMAL, "secrets": [], "secrets_waived": [_secret()]}, "in_diff (must be a boolean)"),
        (
            {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(), "in_diff": 1, "reason": "x"}]},
            "in_diff (must be a boolean)",
        ),
        (
            {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(), "in_diff": True, "reason": 1}]},
            "reason (must be a string)",
        ),
        (
            {**_MINIMAL, "secrets": [_secret()], "secrets_waived": [{**_secret(), "in_diff": True, "reason": "x"}]},
            "secrets (duplicate secret row)",
        ),
        ({**_MINIMAL, "dead_code": {}}, "dead_code (must have the keys symbols)"),
        ({**_MINIMAL, "dead_code": {"symbols": "nope"}}, "symbols (must be a list)"),
        ({**_MINIMAL, "dead_code": {"symbols": [1]}}, "symbols[0] (must be an object)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(file=1)]}}, "file (must be a string)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(kind=1)]}}, "kind (must be a string)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(line=0)]}}, "line (must be positive)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(line="4")]}}, "line (must be an integer)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(name=1)]}}, "name (must be a string)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(kind="export")]}}, "kind (unexpected value)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(language="ruby")]}}, "language (must be one of python, typescript)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=None)]}}, "confidence (must be an integer from 0 to 100)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=101)]}}, "confidence (must be an integer from 0 to 100)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=-1)]}}, "confidence (must be an integer from 0 to 100)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=True)]}}, "confidence (must be an integer from 0 to 100)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(language="typescript", kind="function")]}}, "kind (unexpected value)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(language="typescript", kind="export", confidence=60)]}}, "confidence (must be null)"),
        ({**_MINIMAL, "dead_code": {"symbols": [_dead(waiver=1)]}}, "waiver (must be a string)"),
        ({**_MINIMAL, "commit": 1}, "commit (must be a string)"),
        ({**_MINIMAL, "base": 1}, "base (must be a string)"),
        ({**_MINIMAL, "generated_at": 1}, "generated_at (must be a string)"),
        ({**_MINIMAL, "reproduce": 1}, "reproduce (must be a string)"),
        ({**_MINIMAL, "waivers": "nope"}, "waivers (must be a list)"),
        ({**_MINIMAL, "focus": "nope"}, "focus (must be a list)"),
        ({**_MINIMAL, "top_crap": "nope"}, "top_crap (must be a list)"),
        ({**_MINIMAL, "top_crap": [_metric(name=1)]}, "name (must be a string)"),
        ({**_MINIMAL, "old_debt": "nope"}, "old_debt (must be a list)"),
        ({**_MINIMAL, "old_debt": [{"name": 1, "file": "old.py", "start_line": 9, "crap": 30}]}, "name (must be a string)"),
        (
            {
                **_MINIMAL,
                "old_debt": [{"name": "legacy", "file": "old.py", "start_line": "9", "crap": 30}],
            },
            "start_line (must be an integer)",
        ),
        ({**_MINIMAL, "dependencies": "nope"}, "dependencies (must be a list)"),
        ({**_MINIMAL, "dependencies": [{"origin": 1, "destination": "core", "rule": "cycle"}]}, "origin (must be a string)"),
        ({**_MINIMAL, "old_dependencies": "nope"}, "old_dependencies (must be a list)"),
        ({**_MINIMAL, "clones": "nope"}, "clones (must be a list)"),
        ({**_MINIMAL, "survivors": "nope"}, "survivors (must be a list)"),
        ({**_MINIMAL, "survivors": [{"id": 1, "function": "add", "file": "app.py", "line": 4}]}, "id (must be a string)"),
        (
            {
                **_MINIMAL,
                "survivors": [{"id": "x", "function": "add", "file": 1, "line": 4}],
            },
            "file (must be a string)",
        ),
        ({**_MINIMAL, "mutation": {"no_coverage": {"total": 1, "functions": "nope"}}}, "functions (must be a list)"),
        pytest.param(
            {**_MINIMAL, "diff_coverage": []},
            "diff_coverage (must be an object)",
            id="diff-coverage-object",
        ),
        "not-json",
        {"schema_version": 2},
        {**_MINIMAL, "schema_version": True},
        {**_MINIMAL, "exit_code": 9},
        {**_MINIMAL, "exit_code": True},
        {**_MINIMAL, "exit_code": 1.5},
        {key: value for key, value in _MINIMAL.items() if key != "commit"},
        {**_MINIMAL, "gates": [{"name": "crap", "status": "nope"}]},
        {**_MINIMAL, "gates": [{"name": 1, "status": "passed"}]},
        {**_MINIMAL, "gates": [{"status": "passed"}]},
        {**_MINIMAL, "gates": "crap"},
        {**_MINIMAL, "focus": [{"risk": 1}]},
        {**_MINIMAL, "top_crap": [{"name": "add"}]},
        {**_MINIMAL, "clones": [{"first_file": "a.py"}]},
        {**_MINIMAL, "tool_versions": {"lizard": 1}},
        {**_MINIMAL, "mutation": []},
        {**_MINIMAL, "mutation": {"no_coverage": {"total": "1", "functions": []}}},
        {**_MINIMAL, "dependencies": [{"origin": "app"}]},
        {**_MINIMAL, "old_debt": [{"name": "legacy"}]},
        {**_MINIMAL, "survivors": [{"id": "x"}]},
        {**_MINIMAL, "focus": [{"file": "app.py"}]},
        {**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": "false"}]},
        {**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": 0}]},
        {**_MINIMAL, "focus": [{"file": "app.py", "risk": 12, "clone": None}]},
        {**_MINIMAL, "gates": [{"name": "crap", "status": "passed", "reason": 1}]},
        {**_MINIMAL, "gates": [1]},
        {**_MINIMAL, "top_crap": [_metric(coverage=True)]},
        {**_MINIMAL, "top_crap": [_metric(cc="2")]},
        {**_MINIMAL, "top_crap": [_metric(crap=None)]},
        {**_MINIMAL, "top_crap": [_metric(delta="up")]},
        {**_MINIMAL, "top_crap": [_metric(start_line=True)]},
        {**_MINIMAL, "old_debt": [{"name": "legacy", "file": "old.py", "start_line": 9}]},
        {**_MINIMAL, "dependencies": [{"origin": "app", "destination": "core"}]},
        {**_MINIMAL, "clones": [{**_CLONE, "tokens": "10"}]},
        {**_MINIMAL, "clones": [{**_CLONE, "similarity": "high"}]},
        {**_MINIMAL, "clones": [{**_CLONE, "kind": None}]},
        {**_MINIMAL, "mutation": {"no_coverage": 1}},
        {**_MINIMAL, "mutation": {"no_coverage": {"total": 1, "functions": [{"file": "a.py"}]}}},
        {**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py"}]},
        {**_MINIMAL, "tool_versions": []},
        {**_MINIMAL, "dead_code": "nope"},
        {**_MINIMAL, "secrets": "nope"},
        {**_MINIMAL, "security": "nope"},
        {**_MINIMAL, "security": {}},
        {**_MINIMAL, "security": {"findings": []}},
        {**_MINIMAL, "security": {"unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [], "unmeasured": [1]}},
        {**_MINIMAL, "security": {"findings": [], "unmeasured": "nope"}},
        {**_MINIMAL, "security": {"findings": {}, "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(disposition="nope")], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(waiver="because")], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(disposition="waived", waiver="")], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(disposition="waived", waiver=None)], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(line="4")], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(tool=1)], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(rule=1)], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(file=1)], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(end_line="4")], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(severity=1)], "unmeasured": []}},
        {**_MINIMAL, "security": {"findings": [_finding(disposition=["fail"])], "unmeasured": []}},
        {**_MINIMAL, "supply": "nope"},
        {**_MINIMAL, "supply": {}},
        {**_MINIMAL, "supply": {"measured": [], "skipped": []}},
        {**_MINIMAL, "supply": {"measured": [], "findings": []}},
        {**_MINIMAL, "supply": {"skipped": [], "findings": []}},
        {**_MINIMAL, "supply": {"measured": "python", "skipped": [], "findings": []}},
        {**_MINIMAL, "supply": {"measured": [1], "skipped": [], "findings": []}},
        {**_MINIMAL, "supply": {"measured": ["nope"], "skipped": [], "findings": []}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [1], "findings": []}},
        {**_MINIMAL, "supply": {"measured": [], "skipped": ["nope"], "findings": []}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": {}}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(kind="nope")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="warn")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="waived", waiver="")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(effect="waived", waiver=None)]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(waiver="because")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(name=1)]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(index="crates")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(index=1)]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(file=1)]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [_supply_item(line="14")]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": 1, "module": "requests", "line": 3, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": "src/app.py", "module": 1, "line": 3, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "undeclared", "file": "src/app.py", "module": "requests", "line": "3", "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": 1, "index": "npm", "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": 1, "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "crates", "name": "left", "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": 1, "severity": "HIGH", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": 1, "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "EXTREME", "file": "package.json", "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "HIGH", "file": 1, "line": 8, "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "advisory", "advisory": "GHSA-1", "index": "npm", "name": "left", "severity": "HIGH", "file": "package.json", "line": "8", "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "nope", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": 1, "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "crates", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": 1, "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": 1, "line": 6, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": "6", "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": 1, "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "nope", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "no_severity", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": 1, "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": "dns", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": "GHSA-9", "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": 1, "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": "GHSA-9", "index": "npm", "name": "left", "file": "package.json", "line": 9, "cause": "nope", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "advisory", "advisory": None, "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "no_severity", "effect": "warn", "waiver": None}]}},
        {**_MINIMAL, "supply": {"measured": ["python"], "skipped": [], "findings": [{"kind": "unverified", "question": "existence", "index": "pypi", "name": "left", "file": "pyproject.toml", "line": 6, "cause": "dns", "effect": "block", "waiver": None}]}},
        {**_MINIMAL, "typing": "nope"},
        {**_MINIMAL, "typing": {}},
        {**_MINIMAL, "typing": {"findings": [{"file": 1, "line": 4, "code": "assignment", "disposition": "blocking", "waiver_id": "typing:x"}]}},
        {**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": "4", "code": "assignment", "disposition": "blocking", "waiver_id": "typing:x"}]}},
        {**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": 1, "disposition": "blocking", "waiver_id": "typing:x"}]}},
        {**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": "assignment", "disposition": 1, "waiver_id": "typing:x"}]}},
        {**_MINIMAL, "typing": {"findings": [{"file": "src/app.py", "line": 4, "code": "assignment", "disposition": "blocking", "waiver_id": 1}]}},
        {**_MINIMAL, "typing": {"findings": "nope"}},
        {**_MINIMAL, "secrets": [1]},
        {**_MINIMAL, "secrets": [_secret(line=0)]},
        {**_MINIMAL, "secrets": [_secret(line="12")]},
        {**_MINIMAL, "secrets": [_secret(file=1)]},
        {**_MINIMAL, "secrets": [_secret(rule_id=1)]},
        {**_MINIMAL, "secrets": [_secret(waiver_id="secret:aws-access-token:src/app.py:12:0123456789ab")]},
        {**_MINIMAL, "secrets": [_secret(end_line="12")]},
        {**_MINIMAL, "secrets": [_secret(end_line=11)]},
        {**_MINIMAL, "secrets": [_secret(end_line=0)]},
        {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(end_line=11), "in_diff": True, "reason": "x"}]},
        {**_MINIMAL, "secrets": [_secret(waiver_id="secret:aws-access-token:src/app.py:13")]},
        {**_MINIMAL, "secrets": [_secret(waiver_id=1)]},
        {**_MINIMAL, "secrets": [_secret(waiver_id="0123456789ab")]},
        {**_MINIMAL, "secrets": [], "secrets_waived": "nope"},
        {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(waiver_id="secret:x"), "in_diff": True, "reason": "x"}]},
        {**_MINIMAL, "secrets": [], "secrets_waived": [_secret()]},
        {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(), "in_diff": 1, "reason": "x"}]},
        {**_MINIMAL, "secrets": [], "secrets_waived": [{**_secret(), "in_diff": True, "reason": 1}]},
        {**_MINIMAL, "secrets": [_secret()], "secrets_waived": [{**_secret(), "in_diff": True, "reason": "x"}]},
        {
            **_MINIMAL,
            "secrets": [
                _secret(file="src/old.py", line=2, rule_id="generic-api-key"),
                _secret(),
            ],
        },
        {**_MINIMAL, "secrets": [_secret(), _secret()]},
        {**_MINIMAL, "dead_code": {}},
        {**_MINIMAL, "dead_code": {"symbols": "nope"}},
        {**_MINIMAL, "dead_code": {"symbols": [1]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(file=1)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(kind=1)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(line=0)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(line="4")]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(name=1)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(kind="export")]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(language="ruby")]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=None)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=101)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=-1)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(confidence=True)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(language="typescript", kind="function")]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(language="typescript", kind="export", confidence=60)]}},
        {**_MINIMAL, "dead_code": {"symbols": [_dead(waiver=1)]}},
        {**_MINIMAL, "commit": 1},
        {**_MINIMAL, "base": 1},
        {**_MINIMAL, "generated_at": 1},
        {**_MINIMAL, "reproduce": 1},
        {**_MINIMAL, "waivers": "nope"},
        {**_MINIMAL, "focus": "nope"},
        {**_MINIMAL, "top_crap": "nope"},
        {**_MINIMAL, "top_crap": [_metric(name=1)]},
        {**_MINIMAL, "old_debt": "nope"},
        {**_MINIMAL, "old_debt": [{"name": 1, "file": "old.py", "start_line": 9, "crap": 30}]},
        {
            **_MINIMAL,
            "old_debt": [{"name": "legacy", "file": "old.py", "start_line": "9", "crap": 30}],
        },
        {**_MINIMAL, "dependencies": "nope"},
        {**_MINIMAL, "dependencies": [{"origin": 1, "destination": "core", "rule": "cycle"}]},
        {**_MINIMAL, "old_dependencies": "nope"},
        {**_MINIMAL, "clones": "nope"},
        {**_MINIMAL, "survivors": "nope"},
        {**_MINIMAL, "survivors": [{"id": 1, "function": "add", "file": "app.py", "line": 4}]},
        {
            **_MINIMAL,
            "survivors": [{"id": "x", "function": "add", "file": 1, "line": 4}],
        },
        {**_MINIMAL, "mutation": {"no_coverage": {"total": 1, "functions": "nope"}}},
        pytest.param({**_MINIMAL, "diff_coverage": []}, id="diff-coverage-object"),
        pytest.param(
            {**_MINIMAL, "diff_coverage": {"python": "85", "uncovered": []}},
            "python (must be a number)",
            id="diff-coverage-percent",
        ),
        pytest.param(
            {**_MINIMAL, "diff_coverage": {"java": 85, "uncovered": []}},
            "diff_coverage (must be one of python, typescript)",
            id="diff-coverage-language",
        ),
        pytest.param(
            {**_MINIMAL, "diff_coverage": {"python": 85, "uncovered": None}},
            "uncovered (must be a list)",
            id="diff-coverage-uncovered-list",
        ),
        pytest.param(
            {**_MINIMAL, "diff_coverage": {"python": 85, "uncovered": [{"file": 1, "line": 2}]}},
            "file (must be a string)",
            id="diff-coverage-uncovered-file",
        ),
        pytest.param(
            {**_MINIMAL, "diff_coverage": {"python": 85, "uncovered": [{"file": "a.py", "line": "2"}]}},
            "line (must be an integer)",
            id="diff-coverage-uncovered-line",
        ),
        pytest.param(
            {
                **_MINIMAL,
                "diff_coverage": {
                    "python": 85,
                    "uncovered": [{"file": "a.py", "line": 2, "extra": True}],
                },
            },
            "uncovered (must have the keys file, line)",
            id="diff-coverage-uncovered-extra-field",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": None},
            "test_smells (must be a list)",
            id="test-smells-list",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": [{"file": 1, "line": 2, "rule": "smell", "waiver": None}]},
            "file (must be a string)",
            id="test-smell-file",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": [{"file": "a.py", "line": "2", "rule": "smell", "waiver": None}]},
            "line (must be an integer)",
            id="test-smell-line",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": [{"file": "a.py", "line": 2, "rule": None, "waiver": None}]},
            "rule (must be a string)",
            id="test-smell-rule",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": [{"file": "a.py", "line": 2, "rule": "smell", "waiver": 1}]},
            "waiver (must be a string)",
            id="test-smell-waiver",
        ),
        pytest.param(
            {**_MINIMAL, "test_smells": [{"file": "a.py", "line": 2, "rule": "smell"}]},
            "waiver (missing)",
            id="test-smell-missing-waiver",
        ),
        (
            {
                **_MINIMAL,
                "mutation": {
                    "no_coverage": {"total": 1, "functions": [{"file": 1, "function": "add", "count": 1}]}
                },
            },
            "file (must be a string)",
        ),
        (
            {
                **_MINIMAL,
                "mutation": {
                    "no_coverage": {
                        "total": 1,
                        "functions": [{"file": "a.py", "function": "add", "count": "1"}],
                    }
                },
            },
            "count (must be an integer)",
        ),
        ({**_MINIMAL, "cognitive": "nope"}, "cognitive (must be a list)"),
        ({**_MINIMAL, "cognitive": [1]}, "cognitive[0] (must be an object)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "file": 1}]}, "file (must be a string)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "name": 1}]}, "name (must be a string)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "start_line": "2"}]}, "start_line (must be an integer)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "end_line": "9"}]}, "end_line (must be an integer)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "score": "16"}]}, "score (must be an integer)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "language": 1}]}, "language (must be a string)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "language": "ruby"}]}, "language (must be one of python, typescript)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "file": "../app.py"}]}, "cognitive (file must not contain ..)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "name": ""}]}, "cognitive (name must not be empty)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "start_line": 0}]}, "cognitive (start_line must be positive)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "end_line": 1}]}, "cognitive (end_line must not precede start_line)"),
        ({**_MINIMAL, "cognitive": [{**_COGNITIVE, "score": -1}]}, "cognitive (score must not be negative)"),
        ({**_MINIMAL, "churn": []}, "churn (must have the keys kind)"),
        ({**_MINIMAL, "churn": {}}, "churn (must have the keys kind)"),
        ({**_MINIMAL, "churn": {"kind": "nope"}}, "churn.kind (must be one of measured, unavailable)"),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "window_days": "14"}}, "window_days (must be an integer)"),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "ends_on": 1}}, "ends_on (must be a string)"),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "ends_on": "nope"}}, "ends_on (must be an ISO date)"),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "files": "nope"}}, "files (must be a list)"),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "files": [1]}}, "files[0] (must be an object)"),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "files": [{**_CHURN_FILE, "path": 1}],
                },
            },
            "path (must be a string)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "files": [{**_CHURN_FILE, "commits": "3"}],
                },
            },
            "commits (must be an integer)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "files": [{**_CHURN_FILE, "relative": "high"}],
                },
            },
            "relative (must be a number)",
        ),
        ({**_MINIMAL, "churn": {**_MEASURED_CHURN, "hotspots": "nope"}}, "hotspots (must be a list)"),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "file": 1}],
                },
            },
            "file (must be a string)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "function": 1}],
                },
            },
            "function (must be a string)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "start_line": "4"}],
                },
            },
            "start_line (must be an integer)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "cc": "2"}],
                },
            },
            "cc (must be an integer)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "commits": "3"}],
                },
            },
            "commits (must be an integer)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "files": [
                        {"path": "src/b.py", "commits": 1, "relative": 0.5},
                        {"path": "src/a.py", "commits": 1, "relative": 0.5},
                    ],
                    "hotspots": [],
                },
            },
            "churn.files (unexpected value)",
        ),
        (
            {
                **_MINIMAL,
                "churn": {
                    **_MEASURED_CHURN,
                    "hotspots": [{**_HOTSPOT, "commits": 9}],
                },
            },
            "churn.hotspots (unexpected value)",
        ),
        ({**_MINIMAL, "waivers": [{"id": "fn", "author": "ada", "date": "2026-10-11"}]}, "reason (must be a string)"),
        ({**_MINIMAL, "waivers": [{"id": "fn", "reason": 1, "author": "ada", "date": "2026-10-11"}]}, "reason (must be a string)"),
        ({**_MINIMAL, "waivers": [{"id": 1, "reason": "because", "author": "ada", "date": "2026-10-11"}]}, "id (must be a string)"),
        ({**_MINIMAL, "waivers": [{"id": "fn", "reason": "because", "author": None, "date": "2026-10-11"}]}, "author (must be a string)"),
        ({**_MINIMAL, "waivers": [{"id": "fn", "reason": "because", "author": "ada", "date": 20261011}]}, "date (must be a string)"),
        ({**_MINIMAL, "focus": [{"file": "app.py", "risk": None}]}, "risk (must be a number)"),
        ({**_MINIMAL, "focus": [{"file": "app.py", "risk": True}]}, "risk (must be a number)"),
        ({**_MINIMAL, "top_crap": [_metric(lang=1)]}, "lang (must be a string)"),
        ({**_MINIMAL, "top_crap": [_metric(module=None)]}, "module (must be a string)"),
        ({**_MINIMAL, "top_crap": [_metric(end_line="9")]}, "end_line (must be an integer)"),
        ({**_MINIMAL, "top_crap": [_metric(changed="yes")]}, "changed (must be a boolean)"),
        ({**_MINIMAL, "old_debt": [{"name": "legacy", "file": "old.py", "start_line": 9, "crap": 30, "cc": "2"}]}, "cc (must be a number)"),
        ({**_MINIMAL, "old_debt": [{"name": "legacy", "file": "old.py", "start_line": 9, "crap": 30, "coverage": None}]}, "coverage (must be a number)"),
        ({**_MINIMAL, "old_debt": [{"name": "legacy", "file": "old.py", "start_line": 9, "crap": 30, "changed": 1}]}, "changed (must be a boolean)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "operator": 1}]}, "operator (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "status": "alive"}]}, "status (must be one of killed, survived, timeout, no_coverage)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "status": None}]}, "status (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "waiver": 1}]}, "waiver (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "target": 1}]}, "target (must be a string)"),
        ({**_MINIMAL, "survivors": [{"id": "x", "function": "add", "file": "app.py", "line": 4, "blocking": "no"}]}, "blocking (must be a boolean)"),
        ({**_MINIMAL, "mutation": {"remutated": "app.py::add"}}, "remutated (must be a list)"),
        ({**_MINIMAL, "mutation": {"reused": [1]}}, "reused[0] (must be a string)"),
        ({**_MINIMAL, "mutation": {"no_coverage": {"functions": []}}}, "total (must be an integer)"),
    ],
)
def test_invalid_saved_report_exits_4(tmp_path: Path, payload: object, problem: str) -> None:
    if isinstance(payload, str):
        directory = tmp_path / ".bob"
        directory.mkdir()
        saved = directory / "report.json"
        saved.write_text(payload)
    else:
        saved = _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")

    assert result.returncode == 4
    assert result.stderr == f"invalid report: {saved}: {problem}\n"
    assert not (tmp_path / ".bob" / "report.md").exists()


def test_invalid_json_cites_the_line_and_column(tmp_path: Path) -> None:
    directory = tmp_path / ".bob"
    directory.mkdir()
    saved = directory / "report.json"
    saved.write_text('{\n  "commit":\n}\n')

    result = run_bob(tmp_path, "report")

    assert result.returncode == 4
    assert result.stderr == f"invalid report: {saved}: line 3, column 1 (Expecting value)\n"


def test_unreadable_report_cites_the_os_error(tmp_path: Path) -> None:
    directory = tmp_path / ".bob"
    directory.mkdir()
    saved = directory / "report.json"
    saved.write_text("{}")
    saved.chmod(0)
    if os.access(saved, os.R_OK):
        pytest.skip("the user reads files without permission")

    result = run_bob(tmp_path, "report")

    assert result.returncode == 4
    assert result.stderr == f"invalid report: {saved} (Permission denied)\n"


def test_os_error_without_strerror_falls_back_to_its_type() -> None:
    assert _os_detail(PermissionError(13, "Permission denied")) == "Permission denied"
    assert _os_detail(IsADirectoryError()) == "IsADirectoryError"


def test_report_accepts_a_null_mutation_and_empty_tools(tmp_path: Path) -> None:
    payload = dict(_MINIMAL)
    payload["mutation"] = None
    payload["tool_versions"] = {}
    _save(tmp_path, payload)

    result = run_bob(tmp_path, "report")
    markdown = (tmp_path / ".bob" / "report.md").read_text()

    assert result.returncode == 0
    assert "- Tools: —" in markdown
    assert "## Surviving mutants" not in markdown


def test_report_rejects_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    directory = tmp_path / ".bob"
    directory.mkdir()
    saved = directory / "report.json"
    saved.write_bytes(b"\xff")

    result = run_bob(tmp_path, "report")

    assert result.returncode == 4
    assert result.stderr == f"invalid report: {saved} (not UTF-8)\n"
    assert not (directory / "report.md").exists()


def test_report_rejects_an_output_parent_that_is_a_file(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL, folder="saved")
    blocked = tmp_path / "out"
    blocked.write_text("keep\n")
    destination = blocked / "report.md"

    result = run_bob(tmp_path, "report", "--in", "saved", "--out", "out/report.md")

    assert result.returncode == 4
    assert result.stderr == f"could not write report: {destination} (File exists)\n"
    assert blocked.read_text() == "keep\n"


def test_report_does_not_replace_a_directory_at_the_output_path(tmp_path: Path) -> None:
    _save(tmp_path, _MINIMAL, folder="saved")
    blocked = tmp_path / "out"
    blocked.mkdir()
    sentinel = tmp_path / "out.tmp"
    sentinel.write_text("sentinel\n")

    result = run_bob(tmp_path, "report", "--in", "saved", "--out", "out")

    assert result.returncode == 4
    assert result.stderr == f"could not write report: {blocked} (Is a directory)\n"
    assert blocked.is_dir()
    assert list(blocked.iterdir()) == []
    assert not sentinel.exists()
