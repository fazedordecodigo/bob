from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from bob_quality import exclusive_file
from bob_quality.exclusive_file import create_exclusive


def test_creates_an_empty_writable_file_with_the_prefix(tmp_path: Path) -> None:
    fd, path = create_exclusive(tmp_path, "x.tmp-")
    with os.fdopen(fd, "wb") as handle:
        handle.write(b"ok")
    assert path.parent == tmp_path
    assert path.name.startswith("x.tmp-")
    assert len(path.name) == len("x.tmp-") + 16
    assert path.read_bytes() == b"ok"


def test_names_are_random(tmp_path: Path) -> None:
    names = set()
    for _ in range(5):
        fd, path = create_exclusive(tmp_path, "x.tmp-")
        os.close(fd)
        names.add(path.name)
    assert len(names) == 5


@pytest.mark.skipif(sys.platform == "win32", reason="umask POSIX")
def test_mode_follows_the_umask(tmp_path: Path) -> None:
    old = os.umask(0o022)
    try:
        fd, path = create_exclusive(tmp_path, "x.tmp-")
    finally:
        os.umask(old)
    os.close(fd)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_an_existing_name_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "x.tmp-fixed").write_text("keep")
    monkeypatch.setattr(exclusive_file.secrets, "token_hex", lambda _n: "fixed")
    with pytest.raises(FileExistsError):
        create_exclusive(tmp_path, "x.tmp-")
    assert (tmp_path / "x.tmp-fixed").read_text() == "keep"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks POSIX")
def test_a_link_with_the_name_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = tmp_path / "victim"
    victim.write_text("keep")
    os.symlink(victim, tmp_path / "x.tmp-fixed")
    monkeypatch.setattr(exclusive_file.secrets, "token_hex", lambda _n: "fixed")
    with pytest.raises(FileExistsError):
        create_exclusive(tmp_path, "x.tmp-")
    assert victim.read_text() == "keep"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks POSIX")
def test_a_dangling_link_with_the_name_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.symlink(tmp_path / "missing", tmp_path / "x.tmp-fixed")
    monkeypatch.setattr(exclusive_file.secrets, "token_hex", lambda _n: "fixed")
    with pytest.raises(FileExistsError):
        create_exclusive(tmp_path, "x.tmp-")
    assert not (tmp_path / "missing").exists()


def test_flags_are_exclusive_and_do_not_follow_links() -> None:
    flags = exclusive_file._FLAGS
    assert flags & os.O_WRONLY
    assert flags & os.O_CREAT
    assert flags & os.O_EXCL
    assert flags & getattr(os, "O_NOFOLLOW", 0) == getattr(os, "O_NOFOLLOW", 0)
    assert not flags & os.O_TRUNC
