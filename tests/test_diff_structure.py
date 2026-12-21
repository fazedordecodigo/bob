"""O escopo de diff segue a estrutura do `git diff`: conteúdo nunca vira cabeçalho nem some."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bob_quality import diff
from bob_quality.coverage_gate import _write_patch
from bob_quality.diff import changed_lines, parse_diff_hunks, parse_unified_diff, unquote_c_path
from bob_quality.mutation_scope import mutation_lines
from helpers import commit_on_branch, commit_on_main, init_python_repo

FILE = "src/app/hidden.py"
BASE = "".join(f"line_{index} = {index}\n" for index in range(1, 11))


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=repo, check=True)


def _header_lookalike_repo(tmp_path: Path, lookalike: str) -> Path:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, FILE, BASE, "base")
    lines = BASE.splitlines(keepends=True)
    lines.insert(1, f"{lookalike}\n")
    lines.append("def backdoor():\n    return 'segredo'\n")
    commit_on_branch(repo, "work", FILE, "".join(lines), "branch")
    return repo


def test_an_added_line_that_looks_like_a_dev_null_header_keeps_the_next_hunk(
    tmp_path: Path,
) -> None:
    repo = _header_lookalike_repo(tmp_path, "++ /dev/null")

    assert changed_lines(repo, "main") == {FILE: {2, 12, 13}}


def test_an_added_line_that_looks_like_another_file_header_keeps_the_next_hunk(
    tmp_path: Path,
) -> None:
    repo = _header_lookalike_repo(tmp_path, "++ b/outro.py")

    assert changed_lines(repo, "main") == {FILE: {2, 12, 13}}


def test_a_removed_line_that_looks_like_a_header_is_content(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, FILE, "-- a/x\n" + BASE, "base")
    commit_on_branch(repo, "work", FILE, BASE + "tail = 1\n", "branch")

    assert changed_lines(repo, "main") == {FILE: {0, 11}}


def test_mutation_scope_reads_the_hunks_after_a_header_lookalike(tmp_path: Path) -> None:
    repo = _header_lookalike_repo(tmp_path, "++ /dev/null")
    lines = changed_lines(repo, "main")

    assert mutation_lines(repo, "main", lines, ()) == {FILE: {2, 12, 13}}


def test_a_new_file_with_a_non_ascii_name_keeps_its_real_path(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    _git(repo, "config", "core.quotePath", "true")
    commit_on_branch(repo, "work", "src/relatório.py", "a = 1\nb = 2\n", "branch")

    assert changed_lines(repo, "main") == {"src/relatório.py": {1, 2}}


def test_a_file_marked_minus_diff_still_shows_its_lines(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "src/util.py", BASE, "base")
    commit_on_branch(repo, "work", ".gitattributes", "src/util.py -diff\n", "attrs")
    commit_on_branch(repo, "work", "src/util.py", BASE + "tail = 1\n", "branch")

    lines = changed_lines(repo, "main")

    assert lines["src/util.py"] == {11}


def test_the_coverage_patch_keeps_files_marked_minus_diff_and_non_ascii_names(
    tmp_path: Path,
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "src/util.py", BASE, "base")
    commit_on_branch(repo, "work", ".gitattributes", "src/util.py -diff\n", "attrs")
    commit_on_branch(repo, "work", "src/util.py", BASE + "tail = 1\n", "util")
    commit_on_branch(repo, "work", "src/relatório.py", "a = 1\n", "relatório")
    patch = tmp_path / "patch.diff"

    _write_patch(repo, "main", patch)

    text = patch.read_text(encoding="utf-8")
    assert "Binary files" not in text
    assert "+++ b/src/util.py" in text
    assert "+++ b/src/relatório.py" in text


def test_the_parser_ignores_header_lookalikes_inside_a_hunk() -> None:
    patch = (
        "diff --git a/x.py b/x.py\n"
        "--- a/x.py\n"
        "+++ b/x.py\n"
        "@@ -1,0 +2,2 @@\n"
        "+++ /dev/null\n"
        "+--- a/y.py\n"
        "@@ -5,0 +7 @@\n"
        "+hidden = 1\n"
    )

    assert parse_unified_diff(patch) == {"x.py": {2, 3, 7}}
    assert [hunk.new for hunk in parse_diff_hunks(patch)["x.py"]] == [range(2, 4), range(7, 8)]


def test_a_file_without_hunks_does_not_take_the_next_file_lines() -> None:
    patch = (
        "diff --git a/m.sh b/m.sh\n"
        "old mode 100644\n"
        "new mode 100755\n"
        "diff --git a/x.py b/x.py\n"
        "--- a/x.py\n"
        "+++ b/x.py\n"
        "@@ -0,0 +1 @@\n"
        "+x\n"
        "diff --git a/n.sh b/n.sh\n"
        "old mode 100644\n"
        "new mode 100755\n"
    )

    assert parse_unified_diff(patch) == {"x.py": {1}}


def test_a_header_outside_a_file_section_is_ignored() -> None:
    patch = "+++ b/ghost.py\n@@ -0,0 +1 @@\n+x\n"

    assert parse_diff_hunks(patch) == {}


def test_a_deleted_file_has_no_new_side() -> None:
    patch = (
        "diff --git a/gone.py b/gone.py\n"
        "deleted file mode 100644\n"
        "--- a/gone.py\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-x\n"
    )

    assert parse_diff_hunks(patch) == {}


def test_a_quoted_target_path_is_decoded() -> None:
    patch = (
        "diff --git \"a/caf\\303\\251.py\" \"b/caf\\303\\251.py\"\n"
        "--- \"a/caf\\303\\251.py\"\n"
        "+++ \"b/caf\\303\\251.py\"\n"
        "@@ -1 +1 @@\n"
        "-x\n"
        "+y\n"
    )

    assert parse_unified_diff(patch) == {"café.py": {1}}


def test_a_target_path_with_a_space_drops_the_trailing_tab() -> None:
    patch = "diff --git a/a b.py b/a b.py\n--- a/a b.py\t\n+++ b/a b.py\t\n@@ -0,0 +1 @@\n+x\n"

    assert parse_unified_diff(patch) == {"a b.py": {1}}


def test_unquote_c_path_handles_the_git_escapes() -> None:
    assert unquote_c_path('"\\a\\b\\t\\n\\v\\f\\r\\"\\\\"') == '\a\b\t\n\v\f\r"\\'
    assert unquote_c_path('"b/relat\\303\\263rio.py"') == "b/relatório.py"
    assert unquote_c_path('"b/\\001x\\177"') == "b/\x01x\x7f"


def test_a_truncated_hunk_keeps_what_it_declared() -> None:
    patch = "diff --git a/x.py b/x.py\n+++ b/x.py\n@@ -1,0 +1,3 @@\n+a"

    assert parse_unified_diff(patch) == {"x.py": {1, 2, 3}}


def test_lines_after_the_first_hunk_never_become_a_header() -> None:
    patch = (
        "diff --git a/x.py b/x.py\n"
        "+++ b/x.py\n"
        "@@ -1,2 +1,3 @@\n"
        "\n"
        "+++ /dev/null\n"
        " b\n"
        "@@ -9 +10 @@\n"
        "-old\n"
        "\\ No newline at end of file\n"
        "+new\n"
    )

    assert parse_unified_diff(patch) == {"x.py": {1, 2, 3, 10}}


def test_unified_diff_pins_the_git_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_git_raw(cwd: Path, *args: str) -> bytes:
        calls.append(args)
        return "+++ b/relatório.py\n".encode()

    monkeypatch.setattr(diff, "_git_raw", fake_git_raw)

    assert diff.unified_diff(tmp_path, "main...HEAD") == "+++ b/relatório.py\n"
    assert calls == [
        (
            "-c",
            "core.quotePath=false",
            "diff",
            "--unified=0",
            "--text",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--no-relative",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "--end-of-options",
            "main...HEAD",
        )
    ]
