"""Idioma da saída na CLI: --lang, BOB_LANG, `language` no bob.yaml e padrão en."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from helpers import (
    BAD_LANGUAGE_YAML,
    LANGUAGE_CASES,
    LanguageCase,
    RISKY_SOURCE,
    commit_on_branch,
    init_python_repo,
    run_bob,
)

EN = "en"
PT = "pt-BR"

EXPECTED_MARKDOWN = {
    EN: """\
# bob report

- Commit: `<sha>`
- Base: `main`
- Date: <date>
- Tools: —

## Verdict

- ⏭️ `typing`: not run (no checker config)

## Where to focus the review

- No changed file with CRAP risk.

## Top 5 functions by CRAP (diff)

No changed function measured.

## Dependency violations and cycles

- Gate not run.

## New clones

Not run.

## Types

- no checker config

## Churn

Window: 90 days ending <date>.
Diffusion: 0 files, 0 modules.

No changed file inside the include paths.

No changed function to score.

## How to reproduce

```
bob check --base main --gates typing --lang en
```
""",
    PT: """\
# Relatório bob

- Commit: `<sha>`
- Base: `main`
- Data: <date>
- Ferramentas: —

## Veredito

- ⏭️ `typing`: não executado (sem configuração de checker)

## Onde focar o review

- Nenhum arquivo alterado com risco de CRAP.

## Top 5 funções por CRAP (diff)

Nenhuma função alterada medida.

## Violações e ciclos de dependência

- Gate não executado.

## Clones novos

Não executado.

## Tipos

- sem configuração de checker

## Rotatividade

Janela: 90 dias terminando em <date>.
Difusão: 0 arquivos, 0 módulos.

Nenhum arquivo alterado dentro dos caminhos incluídos.

Nenhuma função alterada para pontuar.

## Como reproduzir

```
bob check --base main --gates typing --lang pt-BR
```
""",
}


def _repo(tmp_path: Path, language: str | None = None) -> Path:
    repo = init_python_repo(tmp_path / "repo")
    if language is not None:
        config = repo / "bob.yaml"
        config.write_text(config.read_text() + f"language: {language}\n")
    return repo


def _markdown(repo: Path) -> str:
    text = (repo / ".bob" / "report.md").read_text()
    text = re.sub(r"- Commit: `[0-9a-f]+`", "- Commit: `<sha>`", text)
    text = re.sub(r"- (Date|Data): .+", r"- \1: <date>", text)
    return re.sub(r"(ending |terminando em )\d{4}-\d{2}-\d{2}", r"\1<date>", text)


@pytest.mark.parametrize("case", LANGUAGE_CASES)
def test_report_md_follows_flag_then_env_then_yaml_then_en(
    tmp_path: Path, case: LanguageCase
) -> None:
    repo = _repo(tmp_path, case.configured)
    lang_args = ["--lang", case.flag] if case.flag else []

    result = run_bob(
        repo, "check", *lang_args, "--gates", "typing", "--base", "main", bob_lang=case.env
    )

    assert result.returncode == 0, result.stderr
    assert _markdown(repo) == EXPECTED_MARKDOWN[case.expected]


def test_lang_flag_also_works_before_the_command(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    result = run_bob(repo, "--lang", PT, "check", "--gates", "typing", "--base", "main")

    assert result.returncode == 0, result.stderr
    assert _markdown(repo) == EXPECTED_MARKDOWN[PT]


def test_report_json_is_byte_identical_across_languages(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    commit_on_branch(repo, "risky", "src/app/risky.py", RISKY_SOURCE, "add untested messy")
    raw: dict[str, bytes] = {}

    for lang in (EN, PT):
        result = run_bob(repo, "check", "--lang", lang, "--gates", "crap,typing", "--base", "main")
        assert result.returncode == 1, result.stderr
        report = (repo / ".bob" / "report.json").read_bytes()
        raw[lang] = re.sub(rb'"generated_at": "[^"]+"', b'"generated_at": ""', report)

    assert raw[EN] == raw[PT]
    english = json.loads(raw[EN])
    assert english["gates"] == [
        {"name": "crap", "status": "failed", "reason": "CRAP >= 10.0: messy@src/app/risky.py:1"},
        {"name": "typing", "status": "not_run", "reason": "no checker config"},
    ]
    assert english["reproduce"] == "bob check --base main --gates crap,typing"


@pytest.mark.parametrize(
    ("args", "env", "shown"),
    [
        (("--lang", "fr"), None, "fr"),
        (("--lang", "5"), None, "5"),
        ((), "pt-br", "pt-br"),
        ((), "5", "5"),
    ],
)
def test_invalid_flag_or_env_exits_4_before_running(
    tmp_path: Path, args: tuple[str, ...], env: str | None, shown: str
) -> None:
    repo = _repo(tmp_path)

    result = run_bob(repo, "check", *args, "--gates", "typing", "--base", "main", bob_lang=env)

    assert result.returncode == 4
    assert result.stderr == f"invalid language: {shown} (use en or pt-BR)\n"
    assert result.stdout == ""
    assert not (repo / ".bob").exists()


_COMMANDS = (
    ("check", "--gates", "typing", "--base", "main"),
    ("crap", "--base", "main"),
    ("dry", "--base", "main"),
    ("deps", "--base", "main"),
    ("mutate", "--base", "main"),
    ("report",),
    ("doctor",),
    ("waive", "app.x_add__mutmut_1", "--reason", "because"),
)


@pytest.mark.parametrize("command", _COMMANDS)
@pytest.mark.parametrize(("text", "stderr"), BAD_LANGUAGE_YAML)
@pytest.mark.parametrize("lang", [None, "pt-BR"])
def test_bad_bob_yaml_exits_4_on_stderr_and_writes_nothing(
    tmp_path: Path,
    command: tuple[str, ...],
    text: str,
    stderr: str,
    lang: str | None,
) -> None:
    repo = _repo(tmp_path)
    (repo / "bob.yaml").write_text(text)
    args = ("--lang", lang, *command) if lang is not None else command

    result = run_bob(repo, *args)

    assert result.returncode == 4
    assert result.stderr == stderr
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    assert not (repo / ".bob" / "report.md").exists()
    assert not (repo / ".bob" / "report.json").exists()
    assert not (repo / ".bob" / "waivers.yaml").exists()


def test_valid_flag_does_not_hide_an_invalid_yaml_language(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "fr")

    result = run_bob(repo, "check", "--lang", EN, "--gates", "typing", "--base", "main")

    assert result.returncode == 4
    assert result.stderr == "bob.yaml: language must be en or pt-BR\n"
    assert result.stdout == ""
    assert not (repo / ".bob" / "report.json").exists()


@pytest.mark.parametrize("command", [item for item in _COMMANDS if item[0] != "mutate"])
@pytest.mark.parametrize("source", ["flag", "env"])
def test_empty_lang_flag_or_env_exits_4(
    tmp_path: Path, command: tuple[str, ...], source: str
) -> None:
    repo = _repo(tmp_path, PT)
    if source == "flag":
        result = run_bob(repo, "--lang", "", *command)
    else:
        result = run_bob(repo, *command, bob_lang="")

    assert result.returncode == 4
    assert result.stderr == 'invalid language: "" (use en or pt-BR)\n'
    assert result.stdout == ""
    assert not (repo / ".bob" / "report.md").exists()
    assert not (repo / ".bob" / "waivers.yaml").exists()


@pytest.mark.parametrize("lang", [None, PT])
def test_invalid_duplication_exits_4_in_english_and_writes_no_report(
    tmp_path: Path, lang: str | None
) -> None:
    repo = _repo(tmp_path, PT)
    config = repo / "bob.yaml"
    config.write_text(config.read_text() + "duplication: [1]\n")
    args = ("check", "--gates", "typing", "--base", "main")
    if lang is not None:
        args = ("--lang", lang, *args)

    result = run_bob(repo, *args)

    assert result.returncode == 4
    assert result.stderr == "bob.yaml: duplication must be a mapping\n"
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    assert not (repo / ".bob" / "report.md").exists()
    assert not (repo / ".bob" / "report.json").exists()


@pytest.mark.parametrize(
    ("args", "env", "expected"),
    [
        (("--help",), None, ["Quality gates for agents.", "Output language: en or pt-BR"]),
        (
            ("--lang", PT, "--help"),
            None,
            ["Gates de qualidade para agentes.", "Roda os gates pedidos e grava .bob/"],
        ),
        (
            ("--lang", PT, "-h"),
            None,
            ["Gates de qualidade para agentes.", "Roda os gates pedidos e grava .bob/"],
        ),
        (
            ("check", "--help"),
            PT,
            ["Lista separada por vírgula (padrão: crap,dry,deps)", "Idioma da saída: en ou pt-BR"],
        ),
        (("doctor", "--help"), None, ["Install the npm tools with npm ci in the package"]),
    ],
)
def test_help_follows_the_chosen_language(
    tmp_path: Path, args: tuple[str, ...], env: str | None, expected: list[str]
) -> None:
    result = run_bob(_repo(tmp_path), *args, bob_lang=env)
    flattened = " ".join(result.stdout.split())

    assert result.returncode == 0
    assert [text for text in expected if text not in flattened] == []


@pytest.mark.parametrize(
    ("lang", "shown"),
    [
        (EN, "waiver without a reason: pass --reason with one line\n"),
        (PT, "waiver sem motivo: informe --reason com uma linha\n"),
    ],
)
def test_waive_error_follows_the_chosen_language(tmp_path: Path, lang: str, shown: str) -> None:
    result = run_bob(_repo(tmp_path), "waive", "app.x_add__mutmut_1", "--lang", lang)

    assert result.returncode == 4
    assert result.stderr == shown
