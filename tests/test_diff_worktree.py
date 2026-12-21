"""`worktree_lines`: as linhas do diff da branch na árvore de trabalho, num repositório Git."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bob_quality import diff
from bob_quality.diff import (
    GitError,
    WorktreeDiff,
    _pathspec_batches,
    changed_lines,
    current_commit,
    git_literal,
    verify_base,
    working_changed_lines,
    worktree_lines,
)
from bob_quality.messages import reason, render
from helpers import RISKY_SOURCE, commit_on_branch, commit_on_main, init_python_repo, run_bob

FILE = "src/app/flow.py"
FLOW = "def flow(n: int) -> bool:\n    x = n\n    print(x)\n    # positive\n    return x > 0\n"


def _branch(tmp_path: Path, main: str | None, branch: str, local: str | bytes) -> Path:
    repo = init_python_repo(tmp_path / "repo")
    if main is not None:
        commit_on_main(repo, FILE, main, "main")
    commit_on_branch(repo, "work", FILE, branch, "branch")
    target = repo / FILE
    target.write_bytes(local) if isinstance(local, bytes) else target.write_text(local)
    return repo


def _projected(repo: Path) -> set[int]:
    return worktree_lines(repo, changed_lines(repo, "main")).get(FILE, set())


def test_an_insertion_above_moves_the_branch_lines_down(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "# note\na = 1\nb = 2\n")
    subprocess.run(["git", "add", FILE], cwd=repo, check=True)

    assert _projected(repo) == {2, 3}
    assert worktree_lines(repo, {}) == {}
    assert worktree_lines(repo, {"src/app/y.py": {4}}) == {"src/app/y.py": {4}}


def test_a_clean_tree_keeps_the_branch_lines(tmp_path: Path) -> None:
    repo = _branch(tmp_path, FLOW, FLOW.replace("x > 0", "x > 1"), FLOW.replace("x > 0", "x > 1"))

    assert _projected(repo) == {5}


def test_a_local_edit_next_to_a_committed_one_widens_the_scope_to_the_new_block(
    tmp_path: Path,
) -> None:
    branch = FLOW.replace("# positive", "# above zero")
    local = FLOW.replace("# positive", "# strictly above zero").replace("x > 0", "x > 1")
    repo = _branch(tmp_path, FLOW, branch, local)

    assert _projected(repo) == {4, 5}


def test_a_changed_function_swapped_with_a_comment_follows_the_function(tmp_path: Path) -> None:
    repo = _branch(
        tmp_path,
        "def f(): return 1\n# old note\n",
        "def f(): return 2\n# old note\n",
        "# a brand new note\ndef f(): return 3\n",
    )

    assert _projected(repo) == {1, 2}


def test_an_ambiguous_replacement_keeps_the_whole_new_block(tmp_path: Path) -> None:
    repo = _branch(tmp_path, "a = 1\nb = 2\n", "a = 10\nb = 2\n", "zzz()\nqqq()\nrrr()\nb = 2\n")

    assert _projected(repo) == {1, 2, 3}


def test_a_committed_removal_stays_in_scope_when_its_anchor_is_deleted_locally(
    tmp_path: Path,
) -> None:
    branch = FLOW.replace("    print(x)\n", "")
    repo = _branch(tmp_path, FLOW, branch, branch.replace("    x = n\n", ""))

    assert changed_lines(repo, "main") == {FILE: {2}}
    assert _projected(repo) == {1}


def test_a_branch_function_deleted_locally_leaves_its_neighbour_out(tmp_path: Path) -> None:
    old = "def old():\n    return 1\n"
    repo = _branch(tmp_path, old, old + "\n\ndef new():\n    return 2\n", old)

    assert _projected(repo) == set()


def test_inter_hunk_context_does_not_merge_local_edits(tmp_path: Path) -> None:
    main = "# one\n# two\ndef f(): return 1\n"
    repo = _branch(tmp_path, main, main.replace("1", "2"), "# uno\n# two\ndef f(): return 2\n# tail\n")
    subprocess.run(["git", "config", "diff.interHunkContext", "10"], cwd=repo, check=True)

    assert _projected(repo) == {3}


def test_a_line_separator_inside_a_line_is_not_a_new_line(tmp_path: Path) -> None:
    text = "s = 'a\u2028+b'\nt = 1\n"
    repo = _branch(tmp_path, None, text, "# top\n" + text)

    assert _projected(repo) == {2, 3}


def test_a_latin1_edit_outside_python_does_not_break_the_projection(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_branch(repo, "work", "docs/notes.txt", "cafe\n", "notes")
    commit_on_branch(repo, "work", FILE, "a = 1\n", "add flow")
    (repo / "docs" / "notes.txt").write_bytes("café\n".encode("latin-1"))

    assert worktree_lines(repo, changed_lines(repo, "main")) == {"docs/notes.txt": {1}, FILE: {1}}


def test_a_moved_line_inside_a_hunk_keeps_its_own_position(tmp_path: Path) -> None:
    main = "a = 1\nb = 2\nc = 3\nd = 4\n"
    repo = _branch(tmp_path, main, main.replace("c = 3", "c = 30"), "x = 0\nb = 2\nc = 30\n")

    assert _projected(repo) == {3}


def test_deleted_lines_after_a_kept_one_anchor_on_it(tmp_path: Path) -> None:
    main = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"
    repo = _branch(tmp_path, main, main.replace("d = 4\n", ""), "a = 1\nz = 9\nc = 3\n")

    assert changed_lines(repo, "main") == {FILE: {3}}
    assert _projected(repo) == {3}
    repo_two = _branch(tmp_path / "two", main, main.replace("e = 5\n", ""), "a = 1\nb = 2\nz = 9\n")
    assert _projected(repo_two) == {3}


def test_hostile_git_config_does_not_change_the_projection(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "# note\na = 1\nb = 2\n")
    branch = changed_lines(repo, "main")
    for key, value in {
        "color.diff": "always",
        "diff.noprefix": "true",
        "diff.external": "false",
        "diff.top.textconv": "sh -c 'echo top; cat \"$1\"' -",
    }.items():
        subprocess.run(["git", "config", key, value], cwd=repo, check=True)
    (repo / ".gitattributes").write_text("*.py diff=top\n")

    assert worktree_lines(repo, branch) == {FILE: {2, 3}}


def test_several_local_hunks_above_add_up(tmp_path: Path) -> None:
    main = "".join(f"v{n} = {n}\n" for n in range(1, 13))
    branch = main.replace("v9 = 9", "v9 = 90")
    local = branch.replace("v1 = 1\n", "top = 0\nv1 = 1\n").replace("v3 = 3\n", "v3 = 30\nv3b = 31\n")
    local = local.replace("v5 = 5\n", "").replace("v8 = 8\n", "v8 = 8\nmid = 0\n")
    local = local.replace("v9 = 90\n", "v9 = 90\nafter = 0\n")
    repo = _branch(tmp_path, main, branch, local)

    assert _projected(repo) == {11}


def test_a_deleted_first_line_anchor_falls_back_to_line_one(tmp_path: Path) -> None:
    repo = _branch(tmp_path, "a = 1\nb = 2\nc = 3\n", "a = 1\nc = 3\n", "c = 3\n")

    assert changed_lines(repo, "main") == {FILE: {1}}
    assert _projected(repo) == {1}


def test_a_plain_set_is_projected_like_changed_lines(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "# note\na = 1\nb = 2\n")

    assert worktree_lines(repo, {FILE: {2}}) == {FILE: {3}}


def test_a_branch_file_deleted_locally_leaves_the_scope(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "")
    (repo / FILE).unlink()

    assert _projected(repo) == set()


def test_outside_a_repository_the_projection_fails_with_the_git_stderr(tmp_path: Path) -> None:
    with pytest.raises(GitError) as caught:
        worktree_lines(tmp_path, {FILE: {1}})

    text = render(reason(caught.value), "en")
    assert text.startswith("git diff failed: ")
    assert "not a git repository" in text.lower()
    assert text.endswith(" (exit 129)")


def test_a_missing_base_fails_before_the_diff_runs(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")

    with pytest.raises(GitError) as caught:
        changed_lines(repo, "origin/missing")

    assert render(reason(caught.value), "en") == "base is not a commit: origin/missing"


def test_a_failed_git_command_keeps_the_git_stderr_and_exit(tmp_path: Path) -> None:
    outside = tmp_path / "not-a-repo"
    outside.mkdir()

    with pytest.raises(GitError) as caught:
        current_commit(outside)

    assert render(reason(caught.value), "pt-BR").startswith("git rev-parse falhou: fatal: ")
    assert render(reason(caught.value), "en").endswith(" (exit 128)")


def test_without_git_the_diff_fails_as_a_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(GitError) as caught:
        current_commit(tmp_path)

    assert render(reason(caught.value), "en") == "missing tool: git"


def test_without_git_the_projection_fails_as_a_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(GitError) as caught:
        worktree_lines(tmp_path, {FILE: {1}})

    assert render(reason(caught.value), "en") == "missing tool: git"


@pytest.mark.parametrize(
    ("stderr", "stdout", "detail"),
    [
        (b"fatal: bad \xff\n", None, "fatal: bad \ufffd"),
        ("", "fatal: on stdout\n", "fatal: on stdout"),
        (None, None, "Command '['git', 'show']' returned non-zero exit status 2."),
    ],
)
def test_a_git_failure_keeps_its_output_and_exit(
    stderr: str | bytes | None, stdout: str | None, detail: str
) -> None:
    failure = subprocess.CalledProcessError(2, ["git", "show"], output=stdout, stderr=stderr)

    error = diff._command_failed(("show", "HEAD"), failure)

    assert render(reason(error), "en") == f"git show failed: {detail} (exit 2)"


def test_a_last_line_that_only_gains_its_newline_keeps_its_own_line(tmp_path: Path) -> None:
    repo = _branch(
        tmp_path,
        "def f(n):\n    return n > 0",
        "def f(n):\n    return n > 1",
        "def f(n):\n    return n > 1\n\n\ndef g(n):\n    return n < 0\n",
    )

    assert _projected(repo) == {2}


def test_a_path_with_brackets_takes_only_its_own_local_edits(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    pattern, plain = "src/[ab]/app/flow.py", "src/a/app/flow.py"
    commit_on_main(repo, pattern, "def f(n):\n    return n > 0\n", "pattern")
    commit_on_main(repo, plain, "def f(n):\n    return n > 0\n", "plain")
    commit_on_branch(repo, "work", pattern, "def f(n):\n    return n > 1\n", "branch")
    (repo / plain).write_text("# note\ndef f(n):\n    return n > 0\n")

    assert worktree_lines(repo, changed_lines(repo, "main")) == {pattern: {2}}


def test_an_edited_last_line_whose_old_text_reappears_below_takes_the_whole_block(
    tmp_path: Path,
) -> None:
    repo = _branch(
        tmp_path,
        "def f(n):\n    return n > 0",
        "def f(n):\n    return n > 1",
        "def f(n):\n    return n > 2\n\n\ndef g(n):\n    return n > 1\n",
    )

    assert _projected(repo) == {2, 3, 4, 5, 6}


@pytest.mark.parametrize(
    "mode",
    ["GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS"],
)
def test_a_pathspec_mode_in_the_environment_does_not_change_the_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    pattern, plain = "src/[ab]/app/flow.py", "src/a/app/flow.py"
    commit_on_main(repo, pattern, "def f(n):\n    return n > 0\n", "pattern")
    commit_on_main(repo, plain, "def f(n):\n    return n > 0\n", "plain")
    commit_on_branch(repo, "work", pattern, "def f(n):\n    return n > 1\n", "branch")
    commit_on_branch(repo, "work", FILE, "def f(n):\n    return n > 1\n", "flow")
    (repo / plain).write_text("# note\ndef f(n):\n    return n > 0\n")
    (repo / FILE).write_text("# one\n# two\ndef f(n):\n    return n > 1\n")
    lines = changed_lines(repo, "main")
    monkeypatch.setenv(mode, "1")

    assert worktree_lines(repo, lines) == {pattern: {2}, FILE: {3, 4}}


def test_a_diff_with_more_paths_than_fit_in_a_command_line_is_still_projected(
    tmp_path: Path,
) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "# note\na = 1\nb = 2\n")
    lines = {f"docs/{'x' * 200}/{index}.md": {1} for index in range(20_000)}

    projected = worktree_lines(repo, {**lines, FILE: {2}})

    assert projected[FILE] == {3}


def test_a_file_renamed_locally_leaves_the_scope(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, FLOW, FLOW)
    subprocess.run(["git", "mv", FILE, "src/app/moved.py"], cwd=repo, check=True)

    assert _projected(repo) == set()


def test_a_local_edit_to_a_file_outside_the_diff_leaves_it_out(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2\n", "# note\na = 1\nb = 2\n")
    commit_on_branch(repo, "work", "src/app/other.py", "c = 3\n", "other")
    lines = changed_lines(repo, "main")
    (repo / "src" / "app" / "other.py").write_text("c = 4\n")

    assert worktree_lines(repo, {FILE: lines[FILE]}) == {FILE: {2, 3}}


def test_a_one_letter_last_line_that_changes_takes_the_whole_block(tmp_path: Path) -> None:
    repo = _branch(tmp_path, "x = 0", "a", "b\nc\n")

    assert _projected(repo) == {1, 2}


def test_the_newline_exception_keeps_the_position_of_a_later_last_line(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\nb = 2", "a = 9\nb = 2\nc = 3\n")

    assert _projected(repo) == {1, 2, 3}


def test_a_last_line_that_loses_its_newline_takes_the_whole_block(tmp_path: Path) -> None:
    repo = _branch(tmp_path, "a = 1\nb = 1\n", "a = 1\nb = 2\n", "a = 9\nb = 2")

    assert _projected(repo) == {1, 2}


def test_a_file_moved_under_a_directory_with_its_name_leaves_the_scope(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, FLOW, FLOW)
    (repo / FILE).unlink()
    (repo / FILE).mkdir()
    (repo / FILE / "flow.py").write_text(FLOW)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    assert _projected(repo) == set()


def test_code_appended_to_a_file_still_without_final_newline_stays_out(tmp_path: Path) -> None:
    repo = _branch(
        tmp_path,
        "def f(n):\n    return n > 0",
        "def f(n):\n    return n > 1",
        "def f(n):\n    return n > 1\n\n\ndef g(n):\n    return n",
    )

    assert _projected(repo) == {2}


@pytest.mark.parametrize(
    ("base", "english"),
    [
        ("--output=../escaped", "base must not start with -: --output=../escaped"),
        ("-p", "base must not start with -: -p"),
        ("no-such-branch", "base is not a commit: no-such-branch"),
        ("main:src", "base is not a commit: main:src"),
        ("main^{tree}", "base is not a commit: main^{tree}"),
        (":/no such message", "base is not a commit: :/no such message"),
    ],
)
def test_changed_lines_rejects_a_base_that_is_not_a_commit(
    tmp_path: Path, base: str, english: str
) -> None:
    repo = _branch(tmp_path, FLOW, FLOW.replace("x > 0", "x > 1"), FLOW.replace("x > 0", "x > 1"))

    with pytest.raises(GitError) as caught:
        changed_lines(repo, base)

    assert render(reason(caught.value), "en") == english
    assert list(tmp_path.glob("escaped*")) == []


def test_verify_base_accepts_a_commit(tmp_path: Path) -> None:
    repo = _branch(tmp_path, FLOW, FLOW.replace("x > 0", "x > 1"), FLOW.replace("x > 0", "x > 1"))

    main = subprocess.run(
        ["git", "rev-parse", "main"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "tag", "-a", "-m", "v1", "v1", "main"], cwd=repo, check=True)

    assert verify_base(repo, "main") == main
    assert verify_base(repo, "HEAD~1") == main
    assert verify_base(repo, "v1") == main


def test_changed_lines_accepts_a_commit_message_search(tmp_path: Path) -> None:
    repo = _branch(tmp_path, FLOW, FLOW.replace("x > 0", "x > 1"), FLOW.replace("x > 0", "x > 1"))
    subprocess.run(["git", "commit", "--allow-empty", "-m", "prepare release"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-m", "later"], cwd=repo, check=True)

    assert verify_base(repo, ":/prepare release") == verify_base(repo, "HEAD~1")
    assert changed_lines(repo, ":/prepare release") == {}
    assert changed_lines(repo, ":/^main") == {FILE: {5}}


def test_changed_lines_puts_the_base_after_end_of_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import bob_quality.diff as diff

    calls: list[tuple[str, ...]] = []

    def spy_git(cwd: Path, *args: str) -> str:
        calls.append(args)
        return "c0ffee\n"

    def spy_git_raw(cwd: Path, *args: str) -> bytes:
        calls.append(args)
        return b""

    monkeypatch.setattr(diff, "git_text", spy_git)
    monkeypatch.setattr(diff, "_git_raw", spy_git_raw)

    assert changed_lines(tmp_path, "main") == {}
    assert calls[:2] == [
        ("rev-parse", "--verify", "--quiet", "--end-of-options", "main"),
        ("rev-parse", "--verify", "--quiet", "--end-of-options", "c0ffee^{commit}"),
    ]
    assert calls[2][-2:] == ("--end-of-options", "c0ffee...HEAD")
    assert len(calls) == 3


def _edit_several(tmp_path: Path, files: list[str]) -> Path:
    repo = init_python_repo(tmp_path / "repo")
    for index, file in enumerate(files):
        commit_on_branch(repo, "work", file, f"-- {index}\na = {index}\n", file)
        (repo / file).write_text(f"# note\n# more\na = {index}\n")
    return repo


def test_every_locally_edited_file_comes_from_one_git_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = ["src/app/a b.py", "src/app/caf\u00e9.py", 'src/app/q"t.py', "src/app/t\tb.py", FILE]
    repo = _edit_several(tmp_path, files)
    lines = {file: {1, 2} for file in files}
    calls: list[list[str]] = []
    run = subprocess.run

    def counting(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv)
        return run(argv, **kwargs)  # type: ignore[call-overload,no-any-return]

    monkeypatch.setattr(subprocess, "run", counting)

    assert worktree_lines(repo, lines) == {file: {1, 2, 3} for file in files}
    assert len(calls) == 2
    assert calls[1][-len(files) - 1 :] == ["--", *sorted(files)]


def test_the_pathspecs_split_into_batches_that_fit_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [f"src/app/m{index}.py" for index in range(5)]
    repo = _edit_several(tmp_path, files)
    lines = changed_lines(repo, "main")
    monkeypatch.setattr("bob_quality.diff._PATHSPEC_BUDGET", 40)

    assert worktree_lines(repo, lines) == {file: {1, 2, 3} for file in files}


def test_a_batch_takes_paths_until_their_length_reaches_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("bob_quality.diff._PATHSPEC_BUDGET", 10)

    assert _pathspec_batches(["aaaa", "bbbb", "c", "dddddddd"]) == [
        ["aaaa", "bbbb"],
        ["c"],
        ["dddddddd"],
    ]
    assert _pathspec_batches([]) == []


def test_a_binary_file_edited_locally_keeps_its_lines(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\n", "# note\na = 1\n")
    binary = "src/app/blob.bin"
    commit_on_branch(repo, "work", binary, "x", "blob")
    (repo / binary).write_bytes(b"\0\1\2")

    assert worktree_lines(repo, {binary: {1}, FILE: {1}}) == {binary: {1}, FILE: {2}}


def test_a_file_added_locally_is_read_from_its_new_side(tmp_path: Path) -> None:
    repo = _branch(tmp_path, None, "a = 1\n", "a = 1\n")
    subprocess.run(["git", "rm", "-q", FILE], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "drop"], cwd=repo, check=True)
    (repo / FILE).write_text("a = 1\nb = 2\n")
    subprocess.run(["git", "add", FILE], cwd=repo, check=True)

    assert worktree_lines(repo, {FILE: {1}}) == {FILE: {3}}



def test_git_literal_ignores_pathspec_modes_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "[a].txt", "glob\n", "glob")
    commit_on_main(repo, "a.txt", "plain\n", "plain")
    monkeypatch.setenv("GIT_GLOB_PATHSPECS", "1")
    monkeypatch.setenv("GIT_ICASE_PATHSPECS", "1")

    assert git_literal(repo, "log", "--format=%s", "--", "[a].txt") == "glob\n"
    with pytest.raises(GitError):
        git_literal(repo, "log", "no-such-ref")


def test_working_changed_lines_includes_staged_unstaged_and_untracked(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, FILE, FLOW, "main")
    (repo / ".gitignore").write_text("ignored.py\n")
    commit_on_main(repo, ".gitignore", "ignored.py\n", "ignore")

    staged = repo / "src/app/staged.py"
    staged.write_text("a = 1\nb = 2\n")
    subprocess.run(["git", "add", "src/app/staged.py"], cwd=repo, check=True)

    (repo / FILE).write_text(FLOW.replace("x > 0", "x > 1"))
    (repo / "src/app/untracked.py").write_text("def u():\n    return 1\n")
    (repo / "src/app/binary.bin").write_bytes(b"\x00\x01\x02")
    (repo / "ignored.py").write_text("x = 1\n")
    (repo / ".bob").mkdir()
    (repo / ".bob/report.json").write_text("{}\n")

    lines = working_changed_lines(repo, "main")

    assert isinstance(lines, WorktreeDiff)
    assert lines == {
        FILE: {5},
        "src/app/staged.py": {1, 2},
        "src/app/untracked.py": {1, 2},
    }


def test_bob_check_crap_catches_uncommitted_risky_function(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    (repo / "src/app/risky.py").write_text(RISKY_SOURCE)

    result = run_bob(repo, "check", "--gates", "crap", "--base", "main")

    assert result.returncode == 1, result.stderr
    report = (repo / ".bob" / "report.md").read_text()
    assert "messy" in report


def test_working_changed_lines_detects_local_rename_without_git_add(tmp_path: Path) -> None:
    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "src/app/old_name.py", RISKY_SOURCE, "base")
    subprocess.run(["git", "config", "diff.renames", "false"], cwd=repo, check=True)
    index_before = (repo / ".git" / "index").read_bytes()

    (repo / "src/app/old_name.py").rename(repo / "src/app/new_name.py")

    assert working_changed_lines(repo, "main") == {}
    assert (repo / ".git" / "index").read_bytes() == index_before

    edited = RISKY_SOURCE.replace("return 0", "return 99")
    (repo / "src/app/new_name.py").write_text(edited)

    changed = working_changed_lines(repo, "main")
    assert list(changed) == ["src/app/new_name.py"]
    assert len(changed["src/app/new_name.py"]) == 1
    assert (repo / ".git" / "index").read_bytes() == index_before


def test_working_changed_lines_does_not_pass_sparse_in_normal_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    repo = init_python_repo(tmp_path / "repo")
    (repo / "src/app/new_file.py").write_text("x = 1\n")
    add_calls: list[tuple[str, ...]] = []
    index_files: list[str] = []
    real_raw = diff_mod._git_raw_with_env

    def spy(cwd: Path, env: dict[str, str], *args: str) -> bytes:
        if args and args[0] == "add":
            index_files.append(env["GIT_INDEX_FILE"])
            add_calls.append(args)
        return real_raw(cwd, env, *args)

    monkeypatch.setattr(diff_mod, "_git_raw_with_env", spy)

    assert working_changed_lines(repo, "main") == {"src/app/new_file.py": {1}}
    assert add_calls == [("add", "-N", "--", "src/app/new_file.py")]
    assert all(Path(path).name == "index" for path in index_files)


def test_working_changed_lines_handles_untracked_file_outside_sparse_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    repo = init_python_repo(tmp_path / "repo")
    commit_on_main(repo, "inside/a.py", "x = 1\n", "inside")
    commit_on_main(repo, "outside/b.py", "y = 1\n", "outside")
    subprocess.run(["git", "sparse-checkout", "init", "--cone"], cwd=repo, check=True)
    subprocess.run(["git", "sparse-checkout", "set", "inside"], cwd=repo, check=True)

    (repo / "outside").mkdir(exist_ok=True)
    (repo / "outside/new_file.py").write_text("z = 1\n")
    add_calls: list[tuple[str, ...]] = []
    real_raw = diff_mod._git_raw_with_env

    def spy(cwd: Path, env: dict[str, str], *args: str) -> bytes:
        if args and args[0] == "add":
            add_calls.append(args)
        return real_raw(cwd, env, *args)

    monkeypatch.setattr(diff_mod, "_git_raw_with_env", spy)

    changed = working_changed_lines(repo, "main")

    assert changed.get("outside/new_file.py") == {1}
    assert add_calls == [
        ("add", "-N", "--", "outside/new_file.py"),
        ("add", "--sparse", "-N", "--", "outside/new_file.py"),
    ]


def test_merge_base_passes_end_of_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(diff_mod, "verify_base", lambda cwd, base: "abc123")

    def fake_git_text(cwd: Path, *args: str) -> str:
        calls.append(args)
        return "deadbeef\n"

    monkeypatch.setattr(diff_mod, "git_text", fake_git_text)

    assert diff_mod.merge_base(tmp_path, "main") == "deadbeef"
    assert calls == [("merge-base", "--end-of-options", "abc123", "HEAD")]


def test_working_unified_diff_tolerates_missing_index_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    repo = init_python_repo(tmp_path / "repo")
    (repo / "src/app/new_file.py").write_text("x = 1\n")
    monkeypatch.setattr(diff_mod, "_git_index_path", lambda cwd: None)

    assert "new_file.py" in diff_mod.working_unified_diff(repo, diff_mod.merge_base(repo, "main"))


def test_is_nonempty_text_rejects_symlinks_directories_unreadable_and_nul_within_8kb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    real_file = tmp_path / "real.py"
    real_file.write_text("x = 1\n")
    link = tmp_path / "link.py"
    link.symlink_to(real_file)
    folder = tmp_path / "folder"
    folder.mkdir()
    nul_inside = tmp_path / "nul_inside.bin"
    nul_inside.write_bytes(b"a" * 8191 + b"\x00")
    nul_after = tmp_path / "nul_after.txt"
    nul_after.write_bytes(b"a" * 8192 + b"\x00")
    empty = tmp_path / "empty.py"
    empty.write_bytes(b"")

    assert diff_mod._is_nonempty_text(real_file) is True
    assert diff_mod._is_nonempty_text(link) is False
    assert diff_mod._is_nonempty_text(folder) is False
    assert diff_mod._is_nonempty_text(empty) is False
    assert diff_mod._is_nonempty_text(nul_inside) is False
    assert diff_mod._is_nonempty_text(nul_after) is True

    def boom(self: Path) -> bytes:
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_bytes", boom)
    assert diff_mod._is_nonempty_text(real_file) is False


def test_git_index_path_returns_none_for_empty_rev_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bob_quality import diff as diff_mod

    monkeypatch.setattr(diff_mod, "_git_raw", lambda *_args: b"\n")
    assert diff_mod._git_index_path(tmp_path) is None
