"""Escopo de classe que o CSV do lizard não fornece."""

from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from bob_quality.npm_tools import npm_prefix
from bob_quality.tools import ToolError, clean_env


class ClassScope(NamedTuple):
    first: int
    last: int
    names: tuple[str, ...]


class FunctionScope(NamedTuple):
    owner: tuple[str, ...]
    kind: str = ""


class _Declaration(NamedTuple):
    last: int
    scope: FunctionScope | None


_Declarations = dict[tuple[int, str], list[_Declaration]]


class SourceScopes(NamedTuple):
    classes: list[ClassScope]
    functions: _Declarations

    def function_scope(self, first: int, last: int, name: str) -> FunctionScope | None:
        candidates = self.functions.get((first, name)) or self.functions.get(
            (first, name.rsplit(".", 1)[-1])
        )
        if candidates:
            if len(candidates) == 1:
                return candidates[0].scope
            matches = [item.scope for item in candidates if item.last == last]
            return matches[0] if len(matches) == 1 else None
        owner = _enclosing_class(self.classes, first)
        return None if owner is None else FunctionScope(owner)


def _enclosing_class(spans: Sequence[ClassScope], line: int) -> tuple[str, ...] | None:
    names: tuple[str, ...] = ()
    for scope in spans:
        if not scope.first <= line <= scope.last:
            continue
        if scope.names[: len(names)] != names:
            return None
        names = scope.names
    return names


def class_scopes(cwd: Path, files: list[str], lang: str) -> dict[str, SourceScopes]:
    if not files:
        return {}
    if lang == "typescript":
        return _typescript_scopes(cwd, files)
    found: dict[str, SourceScopes] = {}
    for file in files:
        try:
            tree = ast.parse((cwd / file).read_bytes())
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        found[file] = _python_scopes(tree)
    return found


def _python_scopes(tree: ast.Module) -> SourceScopes:
    classes: list[ClassScope] = []
    functions: _Declarations = {}
    stack: list[tuple[ast.AST, tuple[str, ...], tuple[str, ...]]] = [(tree, (), ())]
    while stack:
        node, names, owner = stack.pop()
        if isinstance(node, ast.ClassDef):
            names = owner = (*names, node.name)
            classes.append(ClassScope(node.lineno, node.end_lineno or node.lineno, owner))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = FunctionScope(owner, _accessor_kind(node))
            functions[node.lineno, node.name] = [_Declaration(node.end_lineno or node.lineno, scope)]
            names = (*names, node.name)
        stack.extend((child, names, owner) for child in reversed(list(ast.iter_child_nodes(node))))
    return SourceScopes(classes, functions)


def _accessor_kind(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Attribute) and decorator.attr in {"setter", "deleter"}:
            return decorator.attr
    return ""


def _typescript_scopes(cwd: Path, files: list[str]) -> dict[str, SourceScopes]:
    script = Path(__file__).resolve().parents[1] / "js" / "class-scope.mjs"
    try:
        env = clean_env(extra={"NODE_PATH": str(npm_prefix() / "node_modules")})
        run = subprocess.run(
            ["node", str(script)], cwd=cwd, input=json.dumps(files),
            capture_output=True, text=True, check=True, env=env,
        )
        return {
            file: SourceScopes(
                [ClassScope(first, last, tuple(names)) for first, last, names in classes],
                _typescript_functions(functions),
            )
            for file, (classes, functions) in json.loads(run.stdout).items()
        }
    except (OSError, subprocess.CalledProcessError, ValueError, ToolError):
        return {}


def _typescript_functions(rows: list[tuple[int, int, str, list[str] | None]]) -> _Declarations:
    found: _Declarations = {}
    for first, last, name, owner in rows:
        scope = None if owner is None else FunctionScope(tuple(owner))
        found.setdefault((first, name), []).append(_Declaration(last, scope))
    return found
