from __future__ import annotations

from pathlib import Path

import pytest

from bob_quality.cognitive_gate import _relative as cognitive_relative
from bob_quality.diff import as_diff_path, repo_relative
from bob_quality.dry_gate import _relative as dry_relative
from bob_quality.messages import msg
from bob_quality.probe import relative_path
from bob_quality.secrets_gate import GitleaksParseError, _repo_file
from bob_quality.stryker_gate import _relative as stryker_relative
from bob_quality.supply import _relative as supply_relative


def _aliased_repo(tmp_path: Path) -> tuple[Path, Path]:
    real = tmp_path / "real"
    (real / "src").mkdir(parents=True)
    (real / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    return real, alias


def test_repo_relative_keeps_a_plain_relative_path(tmp_path: Path) -> None:
    assert repo_relative(tmp_path, "src/app.py") == "src/app.py"


def test_repo_relative_drops_a_leading_dot_slash(tmp_path: Path) -> None:
    assert repo_relative(tmp_path, "./src/app.py") == "src/app.py"


def test_repo_relative_drops_the_cwd_from_an_absolute_path(tmp_path: Path) -> None:
    assert repo_relative(tmp_path, str(tmp_path / "src" / "app.py")) == "src/app.py"


def test_repo_relative_matches_an_absolute_path_through_a_symlinked_cwd(tmp_path: Path) -> None:
    real, alias = _aliased_repo(tmp_path)

    assert repo_relative(alias, str(real / "src" / "app.py")) == "src/app.py"
    assert repo_relative(real, str(alias / "src" / "app.py")) == "src/app.py"


def test_repo_relative_is_none_outside_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    assert repo_relative(repo, str(tmp_path / "other.py")) is None
    assert repo_relative(repo, "../other.py") is None


def test_repo_relative_is_none_at_the_repo_root(tmp_path: Path) -> None:
    assert repo_relative(tmp_path, ".") is None
    assert repo_relative(tmp_path, str(tmp_path)) is None


def test_as_diff_path_still_keeps_the_root_and_rejects_parent_segments(tmp_path: Path) -> None:
    assert as_diff_path(tmp_path, ".") == "."
    assert as_diff_path(tmp_path, "src/../app.py") is None
    assert repo_relative(tmp_path, "src/../app.py") == "app.py"


def test_supply_matches_through_a_symlink_and_keeps_outside_paths(tmp_path: Path) -> None:
    real, alias = _aliased_repo(tmp_path)
    outside = str(tmp_path / "other.py")

    assert supply_relative(alias, str(real / "src" / "app.py")) == "src/app.py"
    assert supply_relative(alias, outside) == outside


def test_dry_matches_through_a_symlink_and_keeps_outside_paths_absolute(tmp_path: Path) -> None:
    real, alias = _aliased_repo(tmp_path)
    outside = str(tmp_path / "other.py")

    assert dry_relative(alias, str(real / "src" / "app.py")) == "src/app.py"
    assert dry_relative(alias, "./src/app.py") == "src/app.py"
    assert dry_relative(alias, outside) == outside


def test_cognitive_rejects_an_absolute_path_outside_the_repo(tmp_path: Path) -> None:
    real, alias = _aliased_repo(tmp_path)

    assert cognitive_relative(alias, str(real / "src" / "app.py")) == "src/app.py"
    assert cognitive_relative(alias, "../other.ts") == "../other.ts"
    with pytest.raises(ValueError, match="outside the repo"):
        cognitive_relative(alias, str(tmp_path / "other.ts"))


def test_secrets_normalizes_backslashes_and_rejects_the_outside(tmp_path: Path) -> None:
    assert _repo_file(".\\src\\app.py", tmp_path) == "src/app.py"
    for outside in ("../other.py", "."):
        with pytest.raises(GitleaksParseError) as raised:
            _repo_file(outside, tmp_path)
        assert raised.value.args == (msg("secrets.parse_outside"),)


def test_stryker_and_probe_keep_their_outside_fallbacks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "other.json"

    assert stryker_relative(repo, repo / "out" / "report.json") == "out/report.json"
    assert stryker_relative(repo, outside) == str(outside.resolve())
    assert relative_path(repo, str(repo / "src" / "app.py")) == "src/app.py"
    assert relative_path(repo, str(outside)) == outside.as_posix()
