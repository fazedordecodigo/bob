from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

from bob_quality.adapters.runner import ProcessFault, Runner, default_runner
from bob_quality.diff import as_diff_path, normalize_include_root, path_is_excluded
from bob_quality.messages import Text, msg
from bob_quality.models import KnipKind, TypeScriptDead
from bob_quality.npm_tools import installed_npm_version, npm_prefix
from bob_quality.tools import ToolError

_SKIP_KEYS = frozenset({"file", "owners"})
_GROUPED_KEYS = frozenset({"duplicates", "cycles"})
_KNIP_KINDS: dict[str, KnipKind] = {
    "exports": "export",
    "types": "type",
    "enumMembers": "enum_member",
    "namespaceMembers": "namespace_member",
    "nsExports": "ns_export",
    "nsTypes": "ns_type",
}


@dataclass(frozen=True)
class KnipHit:
    name: str
    line: int | None
    namespace: str | None = None


@dataclass(frozen=True)
class KnipFile:
    file: str
    by_type: Mapping[str, tuple[KnipHit, ...]]


@dataclass(frozen=True)
class KnipDocument:
    version: str
    files: tuple[KnipFile, ...]


@dataclass(frozen=True)
class KnipCapture:
    exit_code: int | None
    parsed: bool
    document: KnipDocument | None
    detail: Text


class KnipParseError(Exception):
    def __init__(self) -> None:
        super().__init__(msg("dead.unreadable", tool="knip"))


def knip_command(prefix: Path) -> list[str]:
    return [
        "npx",
        "--no-install",
        "--prefix",
        str(prefix),
        "knip",
        "--reporter",
        "json",
        "--no-progress",
    ]


def knip_version(prefix: Path) -> str:
    return installed_npm_version(prefix, "knip")


def parse_knip_report(raw: str) -> tuple[KnipFile, ...]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise KnipParseError() from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("issues"), list):
        raise KnipParseError()
    return tuple(_file(item) for item in payload["issues"])


def run_knip(
    cwd: Path,
    timeout_seconds: int,
    runner: Runner = default_runner,
    *,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
) -> KnipCapture:
    try:
        prefix = npm_prefix()
    except ToolError as exc:
        detail = exc.args[0] if exc.args else str(exc)
        return KnipCapture(None, False, None, detail)
    version = _supply_version(prefix)
    result = runner(knip_command(prefix), cwd, timeout_seconds)
    if isinstance(result, ProcessFault):
        return KnipCapture(None, False, None, result.detail)
    try:
        files = parse_knip_report(result.stdout)
    except KnipParseError:
        return KnipCapture(result.code, False, None, msg("supply.knip_json"))
    scoped = _scoped_files(cwd, files, include, exclude)
    return KnipCapture(result.code, True, KnipDocument(version, scoped), "")


def _scoped_files(
    cwd: Path,
    files: tuple[KnipFile, ...],
    include: tuple[str, ...],
    exclude: tuple[str, ...],
) -> tuple[KnipFile, ...]:
    root = cwd.absolute()
    roots = tuple(normalize_include_root(root / name) for name in include)
    excluded = _normalized_excludes(exclude)
    if "." in excluded:
        return ()
    scoped: list[KnipFile] = []
    for item in files:
        relative = _reported_path(root, item.file)
        if relative is None or path_is_excluded(relative, excluded):
            continue
        if any((root / relative).is_relative_to(allowed) for allowed in roots):
            scoped.append(KnipFile(relative.as_posix(), item.by_type))
    return tuple(scoped)


def _normalized_excludes(exclude: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(Path(name).as_posix() for name in exclude if name)


def _reported_path(root: Path, raw: str) -> Path | None:
    path = root / raw
    if path.is_relative_to(root) and as_diff_path(root, raw) is not None:
        return path.relative_to(root)
    return None


def _supply_version(prefix: Path) -> str:
    try:
        return knip_version(prefix)
    except ToolError:
        return "unknown"


def _file(item: object) -> KnipFile:
    if not isinstance(item, dict) or not isinstance(item.get("file"), str):
        raise KnipParseError()
    by_type = {
        key: _hits(key, value) for key, value in item.items() if key not in _SKIP_KEYS
    }
    return KnipFile(item["file"], by_type)


def _hits(key: str, value: object) -> tuple[KnipHit, ...]:
    items = _grouped(value) if key in _GROUPED_KEYS else _listed(value)
    return tuple(_hit(item, key in _KNIP_KINDS) for item in items)


def _listed(value: object) -> list[object]:
    if not isinstance(value, list):
        raise KnipParseError()
    return value


def _grouped(value: object) -> list[object]:
    return [item for group in _listed(value) for item in _listed(group)]


def _hit(item: object, line_required: bool) -> KnipHit:
    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        raise KnipParseError()
    line = _line(item.get("line"))
    if line is None and line_required:
        raise KnipParseError()
    return KnipHit(item["name"], line, _namespace(item.get("namespace")))


def _line(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    raise KnipParseError()


def _namespace(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise KnipParseError()
    return value


def typescript_symbols(raw: str, cwd: Path) -> tuple[TypeScriptDead, ...]:
    found: list[TypeScriptDead] = []
    for item in parse_knip_report(raw):
        relative = as_diff_path(cwd, item.file)
        if relative is not None:
            found.extend(_file_symbols(relative, item))
    return tuple(found)


def _file_symbols(relative: str, item: KnipFile) -> tuple[TypeScriptDead, ...]:
    return tuple(
        TypeScriptDead(relative, hit.line, _qualified(hit), kind)
        for key, kind in _KNIP_KINDS.items()
        for hit in item.by_type.get(key, ())
        if hit.line is not None
    )


def _qualified(hit: KnipHit) -> str:
    if hit.namespace is None:
        return hit.name
    return f"{hit.namespace}.{hit.name}"


assert set(_KNIP_KINDS.values()) == set(get_args(KnipKind))
