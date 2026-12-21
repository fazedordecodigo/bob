"""Escopo de classe que o CSV do lizard não fornece."""

from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

from bob_quality.npm_tools import npm_prefix
from bob_quality.tools import ToolError, clean_env


class ClassScope(NamedTuple):
    first: int
    last: int
    names: tuple[str, ...]


def enclosing_class(spans: Sequence[ClassScope], line: int) -> tuple[str, ...] | None:
    names: tuple[str, ...] = ()
    for scope in spans:
        if not scope.first <= line <= scope.last:
            continue
        if scope.names[: len(names)] != names:
            return None
        names = scope.names
    return names


def class_scopes(cwd: Path, files: list[str], lang: str) -> dict[str, list[ClassScope]]:
    if not files:
        return {}
    if lang == "typescript":
        return _typescript_scopes(cwd, files)
    found: dict[str, list[ClassScope]] = {}
    for file in files:
        try:
            tree = ast.parse((cwd / file).read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue
        found[file] = list(_python_scopes(tree))
    return found


def _python_scopes(node: ast.AST, names: tuple[str, ...] = ()) -> Iterator[ClassScope]:
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        names = (*names, node.name)
    if isinstance(node, ast.ClassDef):
        yield ClassScope(node.lineno, node.end_lineno or node.lineno, names)
    for child in ast.iter_child_nodes(node):
        yield from _python_scopes(child, names)


def _typescript_scopes(cwd: Path, files: list[str]) -> dict[str, list[ClassScope]]:
    script = Path(__file__).resolve().parents[1] / "js" / "class-scope.mjs"
    try:
        env = clean_env(extra={"NODE_PATH": str(npm_prefix() / "node_modules")})
        run = subprocess.run(
            ["node", str(script)], cwd=cwd, input=json.dumps(files),
            capture_output=True, text=True, check=True, env=env,
        )
        return {
            file: [ClassScope(first, last, tuple(names)) for first, last, names in spans]
            for file, spans in json.loads(run.stdout).items()
        }
    except (OSError, subprocess.CalledProcessError, ValueError, ToolError):
        return {}
