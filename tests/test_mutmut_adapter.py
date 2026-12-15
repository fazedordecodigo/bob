"""Adaptador mutmut: saída bruta da versão pinada → Mutant.

Seam secundário da SPEC: o adaptador não importa mutmut; só lê o texto
gravado de `mutmut results --all true` e `mutmut show` (mutmut==3.8.0).
"""

from pathlib import Path

import pytest

from bob_quality.adapters.lizard import parse_lizard_csv
from bob_quality.adapters.mutmut import MutmutParseError, mutants_from_raw, mutation_targets
from bob_quality.config import Config
from bob_quality.models import CyclomaticFunction, MutationTarget
from bob_quality import mutate
from bob_quality.mutate import _measured_functions, _named_for_mutmut
from bob_quality.tools import ToolError, lizard_source_files, run_lizard_csv
from helpers import in_both

RAW = Path(__file__).parent / "fixtures" / "raw"
# box.py e o CSV que o lizard 1.24.1 gravou para ele. O mutmut 3.8 só gera
# mutantes para `open`, `make` e `helped` de `Box`, e para `outer` e `build`.
BOX = (RAW / "box.py").read_text()
BOX_ROWS = parse_lizard_csv((RAW / "lizard-box.csv").read_text())


def test_mutmut_adapter_reads_pinned_results_and_show() -> None:
    results = (RAW / "mutmut-results.txt").read_text()
    show = (RAW / "mutmut-show.txt").read_text()
    mutants = mutants_from_raw(
        results,
        {"app.weak.x_classify__mutmut_1": show},
    )
    by_id = {item.id: item for item in mutants}

    survivor = by_id["app.weak.x_classify__mutmut_1"]
    assert survivor.status == "survived"
    assert survivor.function == "classify"
    assert survivor.file == "src/app/weak.py"
    assert survivor.line == 2
    assert survivor.operator == "if n > 0: -> if n >= 0:"
    assert by_id["app.safe.x_add__mutmut_1"].status == "killed"
    assert by_id["app.safe.x_add__mutmut_1"].function == "add"
    assert by_id["app.safe.x_add__mutmut_1"].file == ""
    assert by_id["app.safe.x_add__mutmut_1"].line == 0
    assert by_id["app.safe.x_add__mutmut_1"].operator == ""
    assert sum(1 for item in mutants if item.status == "survived") == 3


def test_results_keep_later_mutants_after_noise_and_non_mutant_rows() -> None:
    raw = "\n".join(
        [
            "header",
            "    plain: killed",
            "    app.weak.x_classify__mutmut_1: survived",
        ]
    )

    mutants = mutants_from_raw(raw, {})

    assert [item.id for item in mutants] == ["app.weak.x_classify__mutmut_1"]
    assert mutants[0].status == "survived"


def test_unknown_status_names_the_label() -> None:
    raw = "    app.weak.x_classify__mutmut_1: exploded\n"

    with pytest.raises(MutmutParseError) as caught:
        mutants_from_raw(raw, {})

    assert in_both(caught.value) == (
        "unknown mutmut status: 'exploded'",
        "status desconhecido do mutmut: 'exploded'",
    )


def test_mutant_id_without_the_pinned_shape_is_rejected() -> None:
    raw = "    not_a_mutant_id__mutmut_1: killed\n"

    with pytest.raises(MutmutParseError) as caught:
        mutants_from_raw(raw, {})

    assert in_both(caught.value) == (
        "mutant id outside the contract: not_a_mutant_id__mutmut_1",
        "id de mutante fora do contrato: not_a_mutant_id__mutmut_1",
    )


def test_method_mutant_id_uses_the_method_name() -> None:
    raw = "    pkg.xǁBoxǁopen__mutmut_1: killed\n"

    mutants = mutants_from_raw(raw, {})

    assert mutants[0].function == "Box.open"


def test_mutation_targets_name_each_def_in_a_class_body_by_its_class() -> None:
    targets = mutation_targets(BOX_ROWS, {"src/app/box.py": BOX})

    assert targets == [
        MutationTarget("src/app/box.py", "open", 1, 2),
        MutationTarget("src/app/box.py", "open", 6, 7, owner="Box"),
        MutationTarget("src/app/box.py", "make", 9, 11, owner="Box"),
        MutationTarget("src/app/box.py", "open", 14, 15, owner="Box.Inner"),
        MutationTarget("src/app/box.py", "helped.helper", 18, 19),
        MutationTarget("src/app/box.py", "helped", 17, 21, owner="Box"),
        MutationTarget("src/app/box.py", "maybe", 24, 25, owner="Box.nested"),
        MutationTarget("src/app/box.py", "size", 27, 29, owner="Box"),
        MutationTarget("src/app/box.py", "outer.inner", 33, 34),
        MutationTarget("src/app/box.py", "outer", 32, 36),
        MutationTarget("src/app/box.py", "open", 42, 43, owner="nested.Late"),
        MutationTarget("src/app/box.py", "build.open", 48, 49),
        MutationTarget("src/app/box.py", "build", 46, 51),
    ]
    assert [item.key() for item in targets[:4]] == [
        "src/app/box.py::open",
        "src/app/box.py::Box.open",
        "src/app/box.py::Box.make",
        "src/app/box.py::Box.Inner.open",
    ]


def test_a_bare_name_inside_a_class_that_matches_no_def_is_rejected() -> None:
    row = CyclomaticFunction("src/app/box.py", "open", 7, 7, 1)

    with pytest.raises(MutmutParseError) as caught:
        mutation_targets([row], {"src/app/box.py": BOX})

    assert in_both(caught.value) == (
        "lizard function open at src/app/box.py:7 is inside a class and matches no def",
        "a função open do lizard em src/app/box.py:7 está dentro de uma classe"
        " e não casa com nenhum def",
    )
    assert mutation_targets([row], {"src/app/box.py": "class Box:\n    pass\n"}) == [
        MutationTarget("src/app/box.py", "open", 7, 7)
    ]


def test_the_class_body_stops_at_its_last_line() -> None:
    inside = CyclomaticFunction("src/app/box.py", "open", 2, 2, 1)
    after = CyclomaticFunction("src/app/box.py", "open", 3, 4, 1)
    source = "class Box:\n    pass\ndef open():\n    return 1\n"

    with pytest.raises(MutmutParseError):
        mutation_targets([inside], {"src/app/box.py": source})
    assert mutation_targets([after], {"src/app/box.py": source}) == [
        MutationTarget("src/app/box.py", "open", 3, 4)
    ]


def test_measured_names_join_the_class_and_keep_lizard_bounds(tmp_path: Path) -> None:
    app = tmp_path / "src" / "app"
    app.mkdir(parents=True)
    (app / "box.py").write_text(BOX)
    (tmp_path / "src" / "other.py").write_text("def skip() -> int:\n    return 1\n")

    rows = _measured_functions(tmp_path, Config(include=(str(app),), exclude=("tests",)))

    by_name = {item.name: item for item in rows}
    assert by_name["Box.make"] == CyclomaticFunction("src/app/box.py", "Box.make", 9, 11, 1)
    assert by_name["Box.size"].start_line == 27
    assert by_name["open"].file == "src/app/box.py"
    assert "skip" not in by_name
    assert all(not item.file.startswith("/") for item in rows)


def _scoped_tree(root: Path) -> Config:
    app = root / "src" / "app"
    app.mkdir(parents=True)
    (app / "box.py").write_text(BOX)
    (app / "copy.py").write_text(BOX)
    (app / "other.py").write_text("def skip() -> int:\n    return 1\n")
    (app / "notes.txt").write_text("def text():\n")
    vendor = root / "src" / "vendor"
    vendor.mkdir()
    (vendor / "lib.py").write_text("def hidden() -> int:\n    return 2\n")
    return Config(include=("src",), exclude=("src/vendor",))


def test_scoped_measure_matches_the_full_include_on_the_wanted_files(tmp_path: Path) -> None:
    config = _scoped_tree(tmp_path)
    full = _measured_functions(tmp_path, config)
    wanted = frozenset(
        {"src/app/box.py", "src/app/copy.py", "src/vendor/lib.py", "src/gone.py", "README.md"}
    )

    scoped = _measured_functions(tmp_path, config, wanted)

    assert scoped == [item for item in full if item.file in wanted]
    files = {item.file for item in full}
    assert len(files & {"src/app/box.py", "src/app/copy.py"}) == 1
    assert files - {"src/app/box.py", "src/app/copy.py"} == {"src/app/other.py"}


def test_scoped_measure_lizards_only_the_wanted_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _scoped_tree(tmp_path)
    seen: list[list[str]] = []
    real = mutate.run_lizard_csv

    def spy(cwd: Path, include: list[str], exclude: tuple[str, ...]) -> str:
        seen.append(list(include))
        return real(cwd, include, exclude)

    monkeypatch.setattr(mutate, "run_lizard_csv", spy)

    rows = _measured_functions(tmp_path, config, frozenset({"src/app/other.py"}))

    assert seen == [["src/app/other.py"]]
    assert [item.name for item in rows] == ["skip"]
    assert _measured_functions(tmp_path, config, frozenset({"src/vendor/lib.py"})) == []
    assert seen == [["src/app/other.py"]]


def test_lizard_source_files_lists_what_lizard_measures(tmp_path: Path) -> None:
    config = _scoped_tree(tmp_path)

    listed = lizard_source_files(tmp_path, config.include, config.exclude)

    raw = run_lizard_csv(tmp_path, list(config.include), list(config.exclude))
    measured = [row.file for row in parse_lizard_csv(raw)]
    assert list(dict.fromkeys(measured)) == listed
    assert len(listed) == 2


def test_an_unreadable_measured_source_is_a_tool_error(tmp_path: Path) -> None:
    app = tmp_path / "src" / "app"
    app.mkdir(parents=True)
    (app / "bad.py").write_text("def f(\n")
    row = CyclomaticFunction("src/app/bad.py", "f", 1, 2, 1)

    with pytest.raises(ToolError) as caught:
        _named_for_mutmut(tmp_path, [row])

    assert in_both(caught.value) == (
        "cannot parse src/app/bad.py:1: '(' was never closed",
        "não foi possível analisar src/app/bad.py:1: '(' was never closed",
    )
    (app / "bad.py").write_bytes(b"def f():\n    return '\xff'\n")
    with pytest.raises(ToolError) as undecodable:
        _named_for_mutmut(tmp_path, [row])
    detail = "'utf-8' codec can't decode byte 0xff in position 21: invalid start byte"
    assert in_both(undecodable.value) == (f"src/app/bad.py: {detail}", f"src/app/bad.py: {detail}")


def test_a_source_that_ast_cannot_read_names_the_file_and_line() -> None:
    row = CyclomaticFunction("src/app/bad.py", "f", 1, 2, 1)

    with pytest.raises(MutmutParseError) as caught:
        mutation_targets([row], {"src/app/bad.py": "def f(\n"})

    assert in_both(caught.value) == (
        "cannot parse src/app/bad.py:1: '(' was never closed",
        "não foi possível analisar src/app/bad.py:1: '(' was never closed",
    )


def test_show_reads_a_column_zero_edit_and_a_backslash_line() -> None:
    show = "\n".join(
        [
            "--- src/app/weak.py",
            "+++ src/app/weak.py",
            "@@ -1,3 +2,3 @@",
            " unchanged",
            "\\ No newline at end of file",
            "-return 1",
            "+return 2",
        ]
    )

    mutant = mutants_from_raw(
        "    app.weak.x_classify__mutmut_1: survived\n",
        {"app.weak.x_classify__mutmut_1": show},
    )[0]

    assert mutant.file == "src/app/weak.py"
    assert mutant.line == 3
    assert mutant.operator == "return 1 -> return 2"


def test_show_joins_every_changed_line_and_reads_headers_only_between_hunks() -> None:
    show = "\n".join(
        [
            "--- src/app/a.py",
            "+++ src/app/a.py",
            "@@ -1,2 +1,2 @@",
            "-left",
            "-right",
            "+one",
            "+two",
            "--- src/app/b.py",
            "+++ src/app/b.py",
            "@@ -1 +1 @@",
            "-keep",
            "+keep2",
        ]
    )

    mutant = mutants_from_raw(
        "    app.a.x_touch__mutmut_1: survived\n",
        {"app.a.x_touch__mutmut_1": show},
    )[0]

    assert mutant.file == "src/app/b.py"
    assert mutant.operator == "left ; right ; keep -> one ; two ; keep2"


def test_show_splits_records_only_on_newline_like_mutmut() -> None:
    show = "\n".join(
        [
            "--- src/app/bump.py",
            "+++ src/app/bump.py",
            "@@ -1,3 +1,3 @@",
            " def bump(x=2):",
            " # antes\u2028depois",
            "-return x + 1",
            "+return x - 1",
        ]
    )

    mutant = mutants_from_raw(
        "    app.bump.x_bump__mutmut_1: survived\n",
        {"app.bump.x_bump__mutmut_1": show},
    )[0]

    assert mutant.file == "src/app/bump.py"
    assert mutant.line == 3
    assert mutant.operator == "return x + 1 -> return x - 1"


def test_show_reads_a_removed_line_starting_with_dashes_as_part_of_the_hunk() -> None:
    show = "\n".join(
        [
            "--- src/app/weak.py",
            "+++ src/app/weak.py",
            "@@ -2,3 +2,3 @@",
            " def classify(valor, limite):",
            "--- valor > limite",
            "\\ No newline at end of file",
            "++++ valor",
            "+-- valor >= limite",
            "-+++ valor",
        ]
    )

    mutant = mutants_from_raw(
        "    app.weak.x_classify__mutmut_1: survived\n",
        {"app.weak.x_classify__mutmut_1": show},
    )[0]

    assert mutant.file == "src/app/weak.py"
    assert mutant.line == 3
    assert mutant.operator == "-- valor > limite ; +++ valor -> +++ valor ; -- valor >= limite"


def test_show_ends_each_hunk_at_its_line_counts() -> None:
    show = "\n".join(
        [
            "--- src/app/a.py",
            "+++ src/app/a.py",
            "@@ -1 +1 @@",
            "-a",
            "+b",
            "--- src/app/b.py",
            "+++ src/app/b.py",
            "@@ -1,3 +1,1 @@",
            " ctx",
            "-x",
            "-y",
            "@@ -9,1 +9,3 @@",
            " ctx",
            "+p",
            "+q",
            "@@ -20,2 +20,2 @@",
            "-z",
            "+w",
            " tail",
            "--- src/app/c.py",
            "+++ src/app/c.py",
            "@@ -1 +1 @@",
            "-m",
            "+n",
        ]
    )

    mutant = mutants_from_raw(
        "    app.a.x_touch__mutmut_1: survived\n",
        {"app.a.x_touch__mutmut_1": show},
    )[0]

    assert mutant.file == "src/app/c.py"
    assert mutant.line == 1
    assert mutant.operator == "a ; x ; y ; z ; m -> b ; p ; q ; w ; n"


def test_show_without_an_edit_has_an_empty_operator() -> None:
    show = "\n".join(
        [
            "--- src/app/weak.py",
            "+++ src/app/weak.py",
            "@@ -1 +1 @@",
            " unchanged",
        ]
    )

    mutant = mutants_from_raw(
        "    app.weak.x_classify__mutmut_1: killed\n",
        {"app.weak.x_classify__mutmut_1": show},
    )[0]

    assert mutant.operator == ""


def test_deletion_only_show_keeps_the_removed_line() -> None:
    show = "\n".join(
        [
            "--- src/app/weak.py",
            "+++ src/app/weak.py",
            "@@ -2 +2 @@",
            "-only",
        ]
    )

    mutant = mutants_from_raw(
        "    app.weak.x_classify__mutmut_1: survived\n",
        {"app.weak.x_classify__mutmut_1": show},
    )[0]

    assert mutant.operator == "only -> "


def test_lizard_source_files_with_no_include_lists_the_working_tree(tmp_path: Path) -> None:
    (tmp_path / "top.py").write_text("def f():\n    return 1\n")

    assert lizard_source_files(tmp_path, [], []) == ["./top.py"]


def test_unreadable_lizard_listing_is_a_tool_error_with_the_json_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from bob_quality import tools

    monkeypatch.setattr(tools, "_run", lambda _args, _cwd: "not json")
    with pytest.raises(ValueError) as expected:
        json.loads("not json")

    with pytest.raises(ToolError) as caught:
        lizard_source_files(tmp_path, ["src"], [])

    assert str(caught.value) == str(expected.value)
