from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from bob_quality.config import Config, ConfigError, load_config
from bob_quality.messages import msg, reason, render
from bob_quality.models import GateResult, Report, SecretLedger, SecretRow, WaivedSecret
from bob_quality.report import to_json, to_markdown
from bob_quality.secrets_gate import judge_secrets, secret_digest, secret_waiver_id
from bob_quality.waivers import WaiverError
from helpers import commit_on_branch, in_both, init_python_repo, run_bob

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "src/bob_quality/schemas/report_v1.json").read_text()
)
_SENTINEL = "super-secret-value"
_PATH_SENTINEL = "path-only-sentinel"
_FAKE_KEY = "AKIABOBFAKEKEY2W3X4Y"

_DIGEST = "0123456789ab"


def test_judge_secrets_blocks_only_the_changed_unwaived_line() -> None:
    judgment = judge_secrets(
        (
            SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),
            SecretRow("src/app.py", 12, "aws-access-token", _DIGEST),
        ),
        {"src/app.py": {12}},
        {},
    )

    assert judgment.exit_code == 1
    assert judgment.result.name == "secrets"
    assert judgment.result.status == "failed"
    assert in_both(judgment.result.reason) == (
        "1 new secret in the diff; 1 secret outside the diff",
        "1 segredo novo no diff; 1 segredo fora do diff",
    )
    assert judgment.ledger.blocking == (SecretRow("src/app.py", 12, "aws-access-token", _DIGEST),)
    assert judgment.ledger.outside_diff == (SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),)


def test_judge_secrets_keeps_an_outside_row_without_failing() -> None:
    judgment = judge_secrets(
        (SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),),
        {"src/app.py": {12}},
        {},
    )

    assert judgment.exit_code == 0
    assert judgment.result.name == "secrets"
    assert judgment.result.status == "passed"
    assert in_both(judgment.result.reason) == (
        "1 secret outside the diff",
        "1 segredo fora do diff",
    )
    assert judgment.ledger.blocking == ()
    assert judgment.ledger.outside_diff == (SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),)


def test_judge_secrets_drops_only_a_whole_secret_waiver_id() -> None:
    row = SecretRow("src/app.py", 12, "aws-access-token", _DIGEST)
    diff = {"src/app.py": {12}}

    waived = judge_secrets(
        (row,),
        diff,
        {"secret:aws-access-token:src/app.py:12:0123456789ab": "fixture key"},
    )
    mutant = judge_secrets((row,), diff, {"app.billing.x_charge__mutmut_2": "x"})
    sast = judge_secrets(
        (row,),
        diff,
        {"sast:bandit:hardcoded-password:src/app.py:12": "x"},
    )

    assert waived.exit_code == 0
    assert waived.result.status == "passed"
    assert waived.result.reason is None
    assert waived.ledger.blocking == ()
    assert waived.ledger.outside_diff == ()
    assert waived.ledger.waived == (WaivedSecret(row, "fixture key", True),)
    assert mutant.exit_code == 1
    assert mutant.result.status == "failed"
    assert mutant.ledger.blocking == (row,)
    assert sast.exit_code == 1
    assert sast.result.status == "failed"
    assert sast.ledger.blocking == (row,)


@pytest.mark.parametrize(
    "waiver_id",
    [
        "secret:aws-access-token:src/app.py:12",
        "secret:aws-access-token:src/app.py:12:ba9876543210",
    ],
    ids=["no digest", "other content"],
)
def test_judge_secrets_blocks_new_content_under_an_old_waiver(waiver_id: str) -> None:
    row = SecretRow("src/app.py", 12, "aws-access-token", _DIGEST)

    judgment = judge_secrets((row,), {"src/app.py": {12}}, {waiver_id: "placeholder"})

    assert judgment.exit_code == 1
    assert judgment.result.status == "failed"
    assert judgment.ledger.blocking == (row,)
    assert judgment.ledger.waived == ()


def test_judge_secrets_records_a_waived_row_outside_the_diff() -> None:
    row = SecretRow("src/old.py", 2, "generic-api-key", _DIGEST)

    judgment = judge_secrets((row,), {"src/app.py": {12}}, {row.waiver_id(): "old fixture"})

    assert judgment.exit_code == 0
    assert judgment.ledger.outside_diff == ()
    assert judgment.ledger.waived == (WaivedSecret(row, "old fixture", False),)


def test_secret_digest_follows_the_line_text() -> None:
    content = b"a = 1\r\ntoken = 'x'\nb = 2\n"

    first = secret_digest(content, 2, 2)

    assert first is not None
    assert len(first) == 12
    assert secret_digest(content.replace(b"'x'", b"'y'"), 2, 2) != first
    assert secret_digest(b"line\n" + content, 3, 3) == first
    assert secret_digest(content, 1, 1) == secret_digest(b"a = 1\n", 1, 1)
    assert secret_digest(content, 2, 3) != first
    assert secret_digest(content, 2, 3) == hashlib.sha256(b"token = 'x'\nb = 2").hexdigest()[:12]
    assert secret_digest(content, 0, 1) is None
    assert secret_digest(content, 2, 1) is None
    assert secret_digest(content, 5, 5) is None


def test_judge_secrets_keeps_a_later_row_when_the_first_is_waived() -> None:
    waived = SecretRow("src/app.py", 1, "aws-access-token", _DIGEST)
    later = SecretRow("src/app.py", 2, "aws-access-token", _DIGEST)

    judgment = judge_secrets(
        (waived, later),
        {"src/app.py": {1, 2}},
        {waived.waiver_id(): "fixture key"},
    )

    assert judgment.exit_code == 1
    assert judgment.ledger.blocking == (later,)
    assert judgment.ledger.outside_diff == ()


def test_judge_secrets_counts_every_new_and_outside_row() -> None:
    blocking = (
        SecretRow("src/a.py", 1, "aws-access-token", _DIGEST),
        SecretRow("src/a.py", 2, "aws-access-token", _DIGEST),
    )
    outside = (
        SecretRow("src/b.py", 1, "generic-api-key", _DIGEST),
        SecretRow("src/b.py", 2, "generic-api-key", _DIGEST),
    )

    judgment = judge_secrets((*blocking, *outside), {"src/a.py": {1, 2}}, {})

    assert judgment.exit_code == 1
    assert judgment.ledger.blocking == blocking
    assert judgment.ledger.outside_diff == outside
    assert in_both(judgment.result.reason) == (
        "2 new secrets in the diff; 2 secrets outside the diff",
        "2 segredos novos no diff; 2 segredos fora do diff",
    )


def test_secret_ledger_rejects_unsorted_rows() -> None:
    with pytest.raises(ValueError, match="^secret rows are unsorted$"):
        SecretLedger(
            blocking=(
                SecretRow("src/b.py", 1, "aws-access-token", _DIGEST),
                SecretRow("src/a.py", 1, "aws-access-token", _DIGEST),
            )
        )


@pytest.mark.parametrize("end_line", [0, 11])
def test_secret_row_rejects_an_end_line_before_its_line(end_line: int) -> None:
    with pytest.raises(ValueError, match="^secret end line$"):
        SecretRow("src/a.py", 12, "aws-access-token", _DIGEST, end_line)

    assert SecretRow("src/a.py", 12, "aws-access-token", _DIGEST, 12).last_line() == 12
    assert SecretRow("src/a.py", 12, "aws-access-token", _DIGEST, 14).last_line() == 14


def test_load_config_accepts_an_empty_secrets_mapping(tmp_path: Path) -> None:
    assert load_config(None, tmp_path) == Config()
    for text in ("secrets: {}\n", "secrets:\n", "secrets: null\n"):
        (tmp_path / "bob.yaml").write_text(text)
        assert load_config(None, tmp_path) == Config()


@pytest.mark.parametrize(
    ("text", "stderr"),
    [
        ("secrets: true\n", "bob.yaml: secrets must be a mapping\n"),
        ("secrets:\n  threshold: 1\n", "bob.yaml: unknown key secrets.threshold\n"),
    ],
)
def test_load_config_rejects_a_secrets_scalar_or_child(
    tmp_path: Path, text: str, stderr: str
) -> None:
    (tmp_path / "bob.yaml").write_text(text)

    with pytest.raises(ConfigError) as caught:
        load_config(None, tmp_path)

    assert render(reason(caught.value), "en") == stderr.rstrip("\n")
    result = run_bob(tmp_path, "check", "--gates", "secrets")
    assert result.returncode == 4
    assert result.stderr == stderr
    assert result.stdout == ""
    assert not (tmp_path / ".bob").exists()


def test_report_omits_the_secret_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_branch(repo, "leak", "src/app/added.py", "print('ok')\n", "add file")
    added = repo / "src/app/added.py"
    body = json.dumps(
        [
            {
                "File": str(added.resolve()),
                "StartLine": 1,
                "RuleID": "aws-access-token",
                "Secret": _SENTINEL,
            },
            {
                "File": str(added.resolve()),
                "StartLine": 0,
                "RuleID": "path-only",
                "Secret": _PATH_SENTINEL,
            },
        ]
    )
    _use_stub(tmp_path, monkeypatch, [(body, 1)])

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    report_json = (repo / ".bob" / "report.json").read_text()
    report_md = (repo / ".bob" / "report.md").read_text()
    payload = json.loads(report_json)

    assert result.returncode == 1
    assert _SENTINEL not in report_json
    assert _SENTINEL not in report_md
    assert _PATH_SENTINEL not in report_json
    assert _PATH_SENTINEL not in report_md
    assert sorted(path.name for path in (repo / ".bob").iterdir()) == ["report.json", "report.md"]
    assert payload["secrets"] == [
        {
            "file": "src/app/added.py",
            "line": 1,
            "end_line": 1,
            "rule_id": "aws-access-token",
            "waiver_id": _target("src/app/added.py"),
        }
    ]
    assert payload["secrets_waived"] == []
    assert payload["gates"] == [
        {"name": "secrets", "status": "failed", "reason": "1 new secret in the diff"}
    ]


def test_json_secrets_array_is_the_blocking_rows_only() -> None:
    payload = to_json(_secrets_report())

    assert payload["secrets"] == [
        {
            "file": "src/app.py",
            "line": 12,
            "end_line": 12,
            "rule_id": "aws-access-token",
            "waiver_id": "secret:aws-access-token:src/app.py:12",
        }
    ]
    assert payload["secrets_waived"] == [
        {
            "file": "src/app.py",
            "line": 13,
            "end_line": 13,
            "rule_id": "aws-access-token",
            "waiver_id": "secret:aws-access-token:src/app.py:13",
            "in_diff": True,
            "reason": "placeholder | test",
        }
    ]
    keys = list(payload)
    assert keys[keys.index("mutation") + 1] == "secrets"
    assert keys[keys.index("secrets") + 1] == "secrets_waived"
    assert keys[keys.index("secrets_waived") + 1] == "churn"
    assert keys[keys.index("churn") + 1] == "reproduce"
    Draft202012Validator(SCHEMA).validate(payload)
    leaked = {
        **payload,
        "secrets": [
            {
                "file": "src/app.py",
                "line": 12,
                "end_line": 12,
                "rule_id": "aws-access-token",
                "waiver_id": "secret:aws-access-token:src/app.py:12",
                "secret": _SENTINEL,
            }
        ],
    }
    zero = {
        **payload,
        "secrets": [
            {
                "file": "src/app.py",
                "line": 0,
                "end_line": 0,
                "rule_id": "aws-access-token",
                "waiver_id": "secret:aws-access-token:src/app.py:0",
            }
        ],
    }
    digested = {
        **payload,
        "secrets": [
            {
                "file": "src/app.py",
                "line": 12,
                "end_line": 12,
                "rule_id": "aws-access-token",
                "waiver_id": "secret:aws-access-token:src/app.py:12:0123456789ab",
            }
        ],
    }
    with pytest.raises(ValidationError):
        Draft202012Validator(SCHEMA).validate(leaked)
    with pytest.raises(ValidationError):
        Draft202012Validator(SCHEMA).validate(zero)
    with pytest.raises(ValidationError):
        Draft202012Validator(SCHEMA).validate(digested)


def test_markdown_puts_segredos_between_uncovered_mutants_and_reproduce() -> None:
    markdown = to_markdown(_secrets_report(), "pt-BR")
    uncovered = markdown.index("## Mutantes sem teste")
    secrets = markdown.index("## Segredos")
    outside = markdown.index("Fora do diff; não bloqueia.")
    old = markdown.index("src/old.py")
    reproduce = markdown.index("## Como reproduzir")

    assert uncovered < secrets < outside < old < reproduce
    assert "\n\n## Segredos\n\n| Alvo | Arquivo | Linha | Regra |\n|---|---|---:|---|\n" in markdown
    assert "\n\nFora do diff; não bloqueia.\n\n| Alvo | Arquivo | Linha | Regra |\n|---|---|---:|---|\n" in markdown
    assert (
        "| `secret:aws-access-token:src/app.py:12` | src/app.py | 12 | aws-access-token |"
        in markdown
    )
    assert (
        "| `secret:generic-api-key:src/old.py:2` | src/old.py | 2 | generic-api-key |"
        in markdown
    )
    waived = markdown.index("Dispensados; não bloqueiam.")
    assert old < waived < reproduce
    assert (
        "\n\nDispensados; não bloqueiam.\n\n"
        "| Alvo | Arquivo | Linha | Regra | Diff | Waiver |\n|---|---|---:|---|---|---|\n"
        "| `secret:aws-access-token:src/app.py:13` | src/app.py | 13 "
        "| aws-access-token | linha alterada | placeholder \\| test |\n"
    ) in markdown
    english = to_markdown(_secrets_report(), "en")
    assert "| aws-access-token | changed line | placeholder \\| test |" in english

    empty = to_markdown(_outside_only_report(), "en")
    assert "\n\n## Secrets\n\nNo new secret in the diff.\n" in empty
    assert "\n\nOutside the diff; does not block.\n\n| Target | File | Line | Rule |\n|---|---|---:|---|\n" in empty


def test_empty_gitleaks_array_is_a_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = init_python_repo(tmp_path / "repo")
    _use_stub(tmp_path, monkeypatch, [("[]", 1)])

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 0
    assert payload["exit_code"] == 0
    assert payload["secrets"] == []
    assert payload["gates"] == [{"name": "secrets", "status": "passed", "reason": None}]
    assert "No new secret in the diff." in (repo / ".bob" / "report.md").read_text()


def test_gitleaks_null_is_exit_4_and_still_writes_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    _use_stub(tmp_path, monkeypatch, [("null", 0)])

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 4
    assert payload["exit_code"] == 4
    assert "secrets" not in payload
    assert payload["gates"] == [
        {
            "name": "secrets",
            "status": "not_run",
            "reason": (
                "gitleaks report is not the JSON list this gate parses: top level is not a list"
            ),
        }
    ]
    assert (repo / ".bob" / "report.md").is_file()


def test_gitleaksignore_stops_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "src" / ".gitleaksignore").write_text("src/app/safe.py\n")
    marker = tmp_path / "spawned"
    _use_stub(tmp_path, monkeypatch, [("[]", 0)], marker)

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 4
    assert not marker.exists()
    assert "secrets" not in payload
    assert payload["gates"] == [
        {
            "name": "secrets",
            "status": "not_run",
            "reason": "move .gitleaksignore entries to .bob/waivers.yaml",
        }
    ]


def test_a_directory_named_b_stays_in_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_branch(repo, "leak", "b/added.py", "print('ok')\n", "add file")
    _use_stub(
        tmp_path,
        monkeypatch,
        [(json.dumps([{"File": "b/added.py", "StartLine": 1, "RuleID": "aws-access-token"}]), 1)],
    )

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 1
    assert payload["secrets"] == [
        {
            "file": "b/added.py",
            "line": 1,
            "end_line": 1,
            "rule_id": "aws-access-token",
            "waiver_id": _target("b/added.py"),
        }
    ]


def test_one_bad_include_discards_partial_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "extra").mkdir()
    (repo / "bob.yaml").write_text("base: main\npaths:\n  include: [src, extra]\n")
    commit_on_branch(repo, "leak", "src/app/added.py", "print('ok')\n", "add file")
    added = (repo / "src/app/added.py").resolve()
    first = json.dumps(
        [{"File": str(added), "StartLine": 1, "RuleID": "aws-access-token", "Secret": _SENTINEL}]
    )
    _use_stub(tmp_path, monkeypatch, [(first, 1), ("null", 0)])

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    report_json = (repo / ".bob" / "report.json").read_text()
    payload = json.loads(report_json)

    assert result.returncode == 4
    assert "secrets" not in payload
    assert _SENTINEL not in report_json
    assert _SENTINEL not in (repo / ".bob" / "report.md").read_text()


@pytest.mark.parametrize("parent", [".", "tests", "it'''s"])
def test_real_gitleaks_fails_a_new_synthetic_key_and_hides_it(tmp_path: Path, parent: str) -> None:
    repo = init_python_repo(tmp_path / parent / "repo")
    commit_on_branch(
        repo,
        "leak",
        "src/app/leak.py",
        f'token = "{_FAKE_KEY}"\n',
        "add synthetic key",
    )

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    report_json = (repo / ".bob" / "report.json").read_text()
    report_md = (repo / ".bob" / "report.md").read_text()
    payload = json.loads(report_json)

    assert _FAKE_KEY not in report_json
    assert _FAKE_KEY not in report_md
    assert result.returncode == 1
    assert payload["tool_versions"]["gitleaks"] == "8.30.1"
    assert payload["secrets"] == [
        {
            "file": "src/app/leak.py",
            "line": 1,
            "end_line": 1,
            "rule_id": "aws-access-token",
            "waiver_id": _target("src/app/leak.py"),
        }
    ]
    assert payload["gates"][0]["name"] == "secrets"
    assert payload["gates"][0]["status"] == "failed"


@pytest.mark.parametrize("parent", ["tests", "it'''s"])
def test_real_gitleaks_still_skips_an_excluded_dir_under_the_repo(
    tmp_path: Path, parent: str
) -> None:
    repo = init_python_repo(tmp_path / parent / "repo")
    commit_on_branch(
        repo,
        "leak",
        "src/tests/leak.py",
        f'token = "{_FAKE_KEY}"\n',
        "add synthetic key under an excluded dir",
    )

    result = run_bob(repo, "check", "--gates", "secrets", "--base", "main")
    payload = json.loads((repo / ".bob" / "report.json").read_text())

    assert result.returncode == 0
    assert payload["secrets"] == []
    assert payload["gates"][0]["status"] == "passed"


def _outside_only_report() -> Report:
    report = _secrets_report()
    return Report(
        schema_version=report.schema_version,
        commit=report.commit,
        base=report.base,
        generated_at=report.generated_at,
        tool_versions=report.tool_versions,
        gates=[GateResult("secrets", "passed", msg("secrets.outside_one"))],
        focus=report.focus,
        top_crap=report.top_crap,
        reproduce=report.reproduce,
        exit_code=0,
        mutation=report.mutation,
        secrets=SecretLedger(outside_diff=(SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),)),
    )


def _secrets_report() -> Report:
    return Report(
        schema_version=1,
        commit="abc",
        base="main",
        generated_at="2026-10-11T00:00:00+00:00",
        tool_versions={"gitleaks": "8.30.1"},
        gates=[GateResult("secrets", "failed", msg("secrets.new_one"))],
        focus=[],
        top_crap=[],
        reproduce="bob check --gates secrets",
        exit_code=1,
        mutation={"no_coverage": {"total": 0, "functions": []}},
        secrets=SecretLedger(
            blocking=(SecretRow("src/app.py", 12, "aws-access-token", _DIGEST),),
            outside_diff=(SecretRow("src/old.py", 2, "generic-api-key", _DIGEST),),
            waived=(
                WaivedSecret(
                    SecretRow("src/app.py", 13, "aws-access-token", _DIGEST),
                    "placeholder | test",
                    True,
                ),
            ),
        ),
    )


def _target(file: str) -> str:
    return f"secret:aws-access-token:{file}:1"


def _use_stub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reports: list[tuple[str, int]],
    marker: Path | None = None,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir, reports, marker)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])


def _write_stub(bin_dir: Path, reports: list[tuple[str, int]], marker: Path | None) -> None:
    payload = json.dumps([{"body": body, "code": code} for body, code in reports])
    marker_literal = "None" if marker is None else repr(str(marker))
    script = f"""#!{sys.executable}
import json
import sys
from pathlib import Path
marker = {marker_literal}
if marker is not None:
    Path(marker).write_text("ran")
if sys.argv[1:2] == ["--version"]:
    print("8.30.1")
    raise SystemExit(0)
state = Path({str(bin_dir / "state")!r})
index = int(state.read_text()) if state.is_file() else 0
state.write_text(str(index + 1))
chosen = json.loads({payload!r})[min(index, {len(reports) - 1})]
report = ""
args = sys.argv[1:]
for offset, arg in enumerate(args):
    if arg == "--report-path" and offset + 1 < len(args):
        report = args[offset + 1]
Path(report).write_text(chosen["body"])
raise SystemExit(chosen["code"])
"""
    path = bin_dir / "gitleaks"
    path.write_text(script)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _saved(tmp_path: Path, payload: object) -> Path:
    out = tmp_path / ".bob"
    out.mkdir(exist_ok=True)
    (out / "report.json").write_text(json.dumps(payload))
    return out


def test_secret_waiver_id_adds_the_digest_of_the_reported_lines(tmp_path: Path) -> None:
    content = b"a = 1\ntoken = 'x'\nb = 2\nc = 3\n"
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_bytes(content)
    row = {"file": "src/app.py", "line": 2, "rule_id": "aws-access-token"}
    out = _saved(
        tmp_path,
        {
            "secrets": [{**row, "end_line": 3, "waiver_id": "secret:aws-access-token:src/app.py:2"}],
            "secrets_waived": [{**row, "line": 4, "waiver_id": "secret:aws-access-token:src/app.py:4"}],
        },
    )

    blocking = secret_waiver_id(tmp_path, out, " secret:aws-access-token:src/app.py:2 ")
    waived = secret_waiver_id(tmp_path, out, "secret:aws-access-token:src/app.py:4")

    assert blocking == f"secret:aws-access-token:src/app.py:2:{secret_digest(content, 2, 3)}"
    assert waived == f"secret:aws-access-token:src/app.py:4:{secret_digest(content, 4, 4)}"


def test_secret_waiver_id_refuses_a_reported_row_it_cannot_read(tmp_path: Path) -> None:
    target = "secret:aws-access-token:src/gone.py:2"
    out = _saved(tmp_path, {"secrets": [{"file": "src/gone.py", "line": 2, "waiver_id": target}]})

    with pytest.raises(WaiverError) as raised:
        secret_waiver_id(tmp_path, out, target)

    assert render(reason(raised.value), "en") == (
        f"cannot read the lines of {target}: run bob check again"
    )


def test_secret_waiver_id_refuses_a_file_written_after_the_report(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    source = tmp_path / "src" / "app.py"
    source.write_text("a = 1\ntoken = 'x'\n")
    target = "secret:aws-access-token:src/app.py:2"
    out = _saved(tmp_path, {"secrets": [{"file": "src/app.py", "line": 2, "waiver_id": target}]})
    written = (out / "report.json").stat().st_mtime_ns
    source.write_text("a = 1\ntoken = 'y'\n")
    os.utime(source, ns=(written + 1, written + 1))

    with pytest.raises(WaiverError) as raised:
        secret_waiver_id(tmp_path, out, target)

    assert render(reason(raised.value), "en") == (
        f"the file of {target} changed after the last report: run bob check again"
    )
    os.utime(source, ns=(written, written))
    assert secret_waiver_id(tmp_path, out, target).startswith(f"{target}:")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {"secrets": "nope"},
        {"secrets": ["nope"]},
        {"secrets": [{"file": "src/app.py", "line": 2, "waiver_id": "secret:other:src/app.py:2"}]},
        {"secrets": [{"file": 1, "line": 2, "waiver_id": "secret:x:src/app.py:2"}]},
        {"secrets": [{"file": "src/app.py", "line": "2", "waiver_id": "secret:x:src/app.py:2"}]},
        {"secrets": [{"file": "src/app.py", "line": True, "waiver_id": "secret:x:src/app.py:2"}]},
        {
            "secrets": [
                {"file": "src/app.py", "line": 2, "end_line": "3", "waiver_id": "secret:x:src/app.py:2"}
            ]
        },
    ],
)
def test_secret_waiver_id_refuses_a_target_the_report_does_not_list(
    tmp_path: Path, payload: object
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("a = 1\ntoken = 'x'\nb = 2\n")
    out = _saved(tmp_path, payload)

    with pytest.raises(WaiverError) as raised:
        secret_waiver_id(tmp_path, out, " secret:x:src/app.py:2 ")

    assert render(reason(raised.value), "en") == (
        "secret:x:src/app.py:2 is not in .bob/report.json: run bob check with JSON output in this directory"
    )
    assert secret_waiver_id(tmp_path, out, " coverage:src/app.py ") == " coverage:src/app.py "


def test_secret_waiver_id_refuses_a_secret_target_without_a_readable_report(tmp_path: Path) -> None:
    out = tmp_path / ".bob"
    out.mkdir()
    (out / "report.json").write_bytes(b"\xff{")

    for folder in (out, tmp_path / "none"):
        with pytest.raises(WaiverError):
            secret_waiver_id(tmp_path, folder, "secret:x:src/app.py:2")
    assert secret_waiver_id(tmp_path, tmp_path / "none", "sast:bandit:B101") == "sast:bandit:B101"
