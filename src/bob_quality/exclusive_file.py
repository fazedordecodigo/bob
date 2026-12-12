"""Temporário exclusivo: nome aleatório, O_EXCL e sem seguir link simbólico."""

import os
import secrets
from pathlib import Path

_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)


def create_exclusive(directory: Path, prefix: str) -> tuple[int, Path]:
    path = directory / f"{prefix}{secrets.token_hex(8)}"
    return os.open(path, _FLAGS, 0o666), path
