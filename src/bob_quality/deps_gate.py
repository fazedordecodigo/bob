"""Gate de dependências: regras do repo + proibição de ciclo."""

from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bob_quality.adapters.dependency_cruiser import CruiserParseError, parse_dependency_cruiser
from bob_quality.adapters.import_linter import broken_contract_name, is_empty_report, parse_import_linter
from bob_quality.config import Config
from bob_quality.core import deps_verdict, unique_violations
from bob_quality.cycles import strongly_connected
from bob_quality.exit_codes import CONFIG_OR_TOOL, GATE_FAILED, PASSED
from bob_quality.messages import DEFAULT_LANGUAGE, Text, msg, reason, t
from bob_quality.models import DepViolation, GateResult
from bob_quality.npm_tools import node_missing_message, npm_prefix
from bob_quality.tools import ToolError

_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_NODE_MISSING = msg("deps.node_missing")
_CRUISER_MISSING = msg("tool.missing", tool="dependency-cruiser")
_PYTHON_RUNNER = """\
import contextlib, io, json, os, sys, traceback
for entry in sys.argv[1].split(os.pathsep):
    if entry and entry not in sys.path:
        sys.path.insert(0, entry)
roots = json.loads(sys.argv[2])
configs = json.loads(sys.argv[3])
result = {}
graphs = {}


def emit():
    sys.stdout.write(json.dumps(result))
    raise SystemExit(0)


if roots:
    try:
        import grimp
        graph = grimp.build_graph(*roots, cache_dir=None)
    except Exception:
        result["graph_error"] = traceback.format_exc()
        emit()
    graphs[(tuple(roots), False, False)] = graph
    result["edges"] = {
        module: [
            name
            for name in graph.find_modules_directly_imported_by(module)
            if name in graph.modules
        ]
        for module in graph.modules
    }
try:
    import importlinter
    from importlinter.application.app_config import settings
    from importlinter.cli import lint_imports
    result["version"] = importlinter.__version__
except Exception:
    result["import_linter_missing"] = True
    emit()
builder = settings.GRAPH_BUILDER


class SharedGraphs:
    def build(
        self,
        root_package_names,
        cache_dir,
        include_external_packages=False,
        exclude_type_checking_imports=False,
    ):
        key = (
            tuple(root_package_names),
            bool(include_external_packages),
            bool(exclude_type_checking_imports),
        )
        if cache_dir is not None or key not in graphs:
            built = builder.build(
                root_package_names=root_package_names,
                cache_dir=cache_dir,
                include_external_packages=include_external_packages,
                exclude_type_checking_imports=exclude_type_checking_imports,
            )
            if cache_dir is not None:
                return built
            graphs[key] = built
        return graphs[key]


settings.configure(GRAPH_BUILDER=SharedGraphs())
runs = []
for path in configs:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = lint_imports(config_filename=path, no_cache=True, no_logo=True)
        except SystemExit as exc:
            code = exc.code
            if code is None:
                code = 0
            elif not isinstance(code, int):
                print(code, file=sys.stderr)
                code = 1
        except Exception:
            traceback.print_exc()
            code = 1
    runs.append({"returncode": code, "stdout": out.getvalue(), "stderr": err.getvalue()})
result["runs"] = runs
emit()
"""


@dataclass(frozen=True)
class _Package:
    name: str
    source_root: Path


def run_deps_gate(
    cwd: Path,
    config: Config,
    changed_files: set[str] | None = None,
) -> tuple[GateResult, int, dict[str, str], list[DepViolation]]:
    violations: list[DepViolation] = []
    versions: dict[str, str] = {}
    python_measured = "python" in config.languages
    packages = _discover_packages(cwd, config.include)
    components: list[frozenset[str]] = []
    try:
        if python_measured:
            components, found = _python_measurement(
                cwd, config, packages, versions, t(DEFAULT_LANGUAGE, "deps.cycle_rule")
            )
            violations.extend(found)
        skip = _collect_typescript(
            enabled="typescript" in config.languages,
            python_measured=python_measured,
            measure=lambda: _typescript_violations(cwd, config, versions),
            sink=violations,
        )
    except ToolError as exc:
        return GateResult("deps", "not_run", reason(exc)), CONFIG_OR_TOOL, versions, []
    except UnparsedBreak as exc:
        return GateResult("deps", "failed", exc.reason), GATE_FAILED, versions, []
    marked = _mark_diff(
        violations,
        changed_files or set(),
        components,
        _source_roots(cwd, packages),
    )
    verdict, code = deps_verdict(marked)
    verdict, code = _note_typescript_skipped(verdict, code, skip)
    return verdict, code, versions, marked


def _collect_typescript(
    *,
    enabled: bool,
    python_measured: bool,
    measure: Callable[[], list[DepViolation]],
    sink: list[DepViolation],
) -> Text | None:
    """Mede o TypeScript. Sem Node, e com Python no repo, devolve o motivo do pulo."""
    if not enabled:
        return None
    try:
        sink.extend(measure())
    except NodeMissing as exc:
        if not python_measured:
            raise
        return reason(exc)
    return None


def _note_typescript_skipped(
    result: GateResult,
    code: int,
    skipped: Text | None,
) -> tuple[GateResult, int]:
    """Aviso no veredito. Exit 1 continua 1; o passe vira aviso e não sai 4."""
    if not skipped:
        return result, code
    note = msg("probe.typescript_skipped", reason=skipped)
    if result.status == "failed":
        detail = msg("probe.joined", first=result.reason, second=note) if result.reason else note
        return GateResult("deps", "failed", detail), code
    if code != PASSED:
        return result, code
    return GateResult("deps", "warn", note), code


def _mark_diff(
    violations: list[DepViolation],
    changed_files: set[str],
    components: list[frozenset[str]],
    source_roots: list[str],
) -> list[DepViolation]:
    by_module = _components_by_module(components)
    return [
        DepViolation(
            item.origin,
            item.destination,
            item.rule,
            _edge_in_diff(item, changed_files, by_module, source_roots),
        )
        for item in violations
    ]


def _components_by_module(components: list[frozenset[str]]) -> dict[str, frozenset[str]]:
    indexed: dict[str, frozenset[str]] = {}
    for component in components:
        for module in component:
            indexed[module] = component
    return indexed


def _edge_in_diff(
    item: DepViolation,
    changed_files: set[str],
    components: dict[str, frozenset[str]],
    source_roots: list[str],
) -> bool:
    if _endpoint_in_diff(item.origin, changed_files, source_roots) or _endpoint_in_diff(
        item.destination, changed_files, source_roots
    ):
        return True
    return _component_in_diff(item, changed_files, components, source_roots)


def _component_in_diff(
    item: DepViolation,
    changed_files: set[str],
    components: dict[str, frozenset[str]],
    source_roots: list[str],
) -> bool:
    component = components.get(item.origin)
    if component is None or item.destination not in component:
        return False
    return any(
        _endpoint_in_diff(module, changed_files, source_roots) for module in component
    )


def _parse_edges(data: object) -> dict[str, list[str]]:
    if not isinstance(data, dict):
        raise ValueError("grafo ilegível")
    edges: dict[str, list[str]] = {}
    for origin, destinations in data.items():
        if not isinstance(destinations, list):
            raise ValueError("grafo ilegível")
        edges[str(origin)] = [str(item) for item in destinations]
    return edges


def _endpoint_in_diff(endpoint: str, changed_files: set[str], source_roots: list[str]) -> bool:
    path = endpoint.replace("\\", "/")
    if path in changed_files:
        return True
    if "/" in path:
        return False
    return any(candidate in changed_files for candidate in _module_paths(path, source_roots))


def _module_paths(module: str, source_roots: list[str]) -> list[str]:
    relative = module.replace(".", "/")
    names = (f"{relative}.py", f"{relative}/__init__.py")
    paths: list[str] = []
    for root in source_roots:
        prefix = root.strip("/")
        for name in names:
            paths.append(f"{prefix}/{name}" if prefix else name)
    return paths


def _source_roots(cwd: Path, packages: list[_Package]) -> list[str]:
    found: list[str] = []
    for package in packages:
        relative = _relative_root(cwd, package.source_root)
        if relative not in found:
            found.append(relative)
    return found or [""]


def _relative_root(cwd: Path, source_root: Path) -> str:
    try:
        relative = source_root.resolve().relative_to(cwd.resolve()).as_posix()
    except ValueError:
        return source_root.as_posix()
    return "" if relative == "." else relative


def _python_measurement(
    cwd: Path,
    config: Config,
    packages: list[_Package],
    versions: dict[str, str],
    cycle_rule: str,
) -> tuple[list[frozenset[str]], list[DepViolation]]:
    """Mede o Python num só processo: um grafo grimp para as arestas e os contratos."""
    user = _resolve(cwd, config.python_deps_config)
    has_user = user.is_file()
    roots = _python_roots(cwd, config, packages)
    with tempfile.TemporaryDirectory(prefix="bob-import-linter-") as tmp:
        configs: list[Path] = [user] if has_user else []
        if roots:
            cycle = Path(tmp) / ".importlinter"
            cycle.write_text(_cycle_ini(roots, cycle_rule), encoding="utf-8")
            configs.append(cycle)
        probe = _probe_python(cwd, _python_env(cwd, packages), roots, configs)
    components = strongly_connected(_probe_edges(probe))
    if probe.get("import_linter_missing"):
        raise ToolError(msg("tool.missing", tool="import-linter"))
    versions["import-linter"] = str(probe.get("version", "")).strip()
    runs = _probe_runs(probe, len(configs))
    found: list[DepViolation] = []
    if has_user:
        found.extend(_import_linter_violations(runs.pop(0)))
    if roots:
        found.extend(_cycle_named(item) for item in _import_linter_violations(runs.pop(0)))
    return components, unique_violations(found)


def _probe_python(
    cwd: Path, env: dict[str, str], roots: list[str], configs: list[Path]
) -> dict[str, object]:
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            _PYTHON_RUNNER,
            env.get("PYTHONPATH", ""),
            json.dumps(roots),
            json.dumps([str(path) for path in configs]),
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=env,
    )
    if completed.returncode != 0:
        raise ToolError(_short(completed.stderr or completed.stdout))
    try:
        probe = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ToolError(_short(completed.stderr or completed.stdout)) from exc
    if not isinstance(probe, dict):
        raise ToolError(msg("deps.tool_failed"))
    return probe


def _probe_edges(probe: dict[str, object]) -> dict[str, list[str]]:
    error = probe.get("graph_error")
    if error is not None:
        raise ToolError(msg("deps.grimp_failed", detail=_short(str(error))))
    if "edges" not in probe:
        return {}
    try:
        return _parse_edges(probe["edges"])
    except ValueError as exc:
        raise ToolError(msg("deps.grimp_unreadable")) from exc


def _probe_runs(
    probe: dict[str, object], expected: int
) -> list[subprocess.CompletedProcess[str]]:
    raw = probe.get("runs", [])
    if not isinstance(raw, list) or len(raw) != expected:
        raise ToolError(msg("deps.tool_failed"))
    runs: list[subprocess.CompletedProcess[str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ToolError(msg("deps.tool_failed"))
        code = item.get("returncode")
        runs.append(
            subprocess.CompletedProcess(
                args=[],
                returncode=code if isinstance(code, int) else 1,
                stdout=str(item.get("stdout", "")),
                stderr=str(item.get("stderr", "")),
            )
        )
    return runs


def _typescript_violations(
    cwd: Path,
    config: Config,
    versions: dict[str, str],
) -> list[DepViolation]:
    if node_missing_message() is not None:
        raise NodeMissing(_NODE_MISSING)
    prefix = npm_prefix()
    versions["dependency-cruiser"] = _cruiser_version(prefix)
    patterns = _cruise_patterns(cwd, config.include)
    if not patterns:
        return []
    user = _resolve(cwd, config.typescript_deps_config)
    with tempfile.TemporaryDirectory(prefix="bob-deps-") as tmp:
        config_path = Path(tmp) / "deps.cjs"
        config_path.write_text(_cruiser_config(user), encoding="utf-8")
        return _cruise(cwd, config, prefix, config_path, patterns)


class NodeMissing(ToolError):
    """Node não está disponível; o TypeScript deste gate não pode ser medido."""


class UnparsedBreak(Exception):
    """import-linter saiu quebrado e o texto não trouxe aresta origem → destino."""

    def __init__(self, reason: Text) -> None:
        self.reason = reason
        super().__init__(reason)


def _import_linter_violations(completed: subprocess.CompletedProcess[str]) -> list[DepViolation]:
    text = f"{completed.stdout}\n{completed.stderr}"
    if _linter_failed(text, completed.returncode):
        raise ToolError(_short(completed.stderr or completed.stdout))
    parsed = parse_import_linter(completed.stdout)
    if completed.returncode == 1 and not parsed:
        name = broken_contract_name(completed.stdout) or "import-linter"
        raise UnparsedBreak(msg("deps.contract_broken", name=name))
    if completed.returncode == 0 and not parsed and not is_empty_report(completed.stdout):
        raise ToolError(msg("deps.linter_not_empty"))
    return parsed


def _cruiser_version(prefix: Path) -> str:
    pkg = prefix / "node_modules" / "dependency-cruiser" / "package.json"
    if not pkg.is_file():
        raise ToolError(_CRUISER_MISSING)
    try:
        return str(json.loads(pkg.read_text())["version"])
    except (json.JSONDecodeError, KeyError) as exc:
        raise ToolError(_CRUISER_MISSING) from exc


def _linter_failed(text: str, code: int) -> bool:
    if "Traceback (most recent call last)" in text or "not configured correctly" in text:
        return True
    if "Could not import" in text and "->" not in text:
        return True
    return code not in {0, 1}


def _python_roots(cwd: Path, config: Config, packages: list[_Package]) -> list[str]:
    user = _resolve(cwd, config.python_deps_config)
    if user.is_file():
        declared = _ini_roots(user)
        if declared:
            return declared
    return [package.name for package in packages]


def _ini_roots(path: Path) -> list[str]:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding=sys.getdefaultencoding())
    if not parser.has_section("importlinter"):
        return []
    options = dict(parser.items("importlinter"))
    raw = options.get("root_packages", "")
    if not raw.strip():
        raw = options.get("root_package", "")
    return [part.strip() for part in raw.replace(",", "\n").splitlines() if part.strip()]


def _discover_packages(cwd: Path, include: list[str]) -> list[_Package]:
    found: list[_Package] = []
    for raw in include:
        root = cwd / raw
        if root.is_dir():
            found.extend(_packages_under(root))
    return found


def _packages_under(root: Path) -> list[_Package]:
    if (root / "__init__.py").is_file():
        return [_Package(root.name, root.parent)]
    return [
        _Package(child.name, root)
        for child in sorted(root.iterdir())
        if child.is_dir() and (child / "__init__.py").is_file()
    ]


def _cycle_named(item: DepViolation) -> DepViolation:
    return DepViolation(item.origin, item.destination, msg("deps.cycle_rule"), item.in_diff)


def _cycle_ini(roots: list[str], cycle_rule: str) -> str:
    packages = "\n".join(f"    {name}" for name in roots)
    return (
        "[importlinter]\n"
        "root_packages =\n"
        f"{packages}\n"
        "\n"
        "[importlinter:contract:bob-no-cycles]\n"
        f"name = {cycle_rule}\n"
        "type = acyclic_siblings\n"
        "ancestors =\n"
        f"{packages}\n"
    )


def _python_env(cwd: Path, packages: list[_Package]) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    roots = [str(cwd.resolve())]
    roots.extend(str(package.source_root.resolve()) for package in packages)
    previous = env.get("PYTHONPATH", "")
    if previous:
        roots.append(previous)
    env["PYTHONPATH"] = os.pathsep.join(roots)
    env["NO_COLOR"] = "1"
    return env


def _cruise(
    cwd: Path,
    config: Config,
    prefix: Path,
    config_path: Path,
    patterns: list[str],
) -> list[DepViolation]:
    args = [
        "npx",
        "--prefix",
        str(prefix),
        "--no-install",
        "dependency-cruiser",
        "--config",
        str(config_path),
        "--output-type",
        "json",
        "--no-progress",
    ]
    exclude = _exclude_pattern(config.exclude)
    if exclude:
        args.extend(["--exclude", exclude])
    args.append("--")
    args.extend(patterns)
    completed = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=_node_env(prefix),
    )
    return _cruise_violations(completed)


def _cruise_violations(completed: subprocess.CompletedProcess[str]) -> list[DepViolation]:
    try:
        return parse_dependency_cruiser(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ToolError(_short(completed.stderr or completed.stdout)) from exc
    except CruiserParseError as exc:
        raise ToolError(reason(exc)) from exc


def _cruiser_config(user: Path) -> str:
    if user.is_file():
        return _cruiser_wrapper(user)
    return _cruiser_base()


def _cruiser_base() -> str:
    extensions = ", ".join(json.dumps(ext) for ext in _TS_EXTENSIONS)
    return f"""\
module.exports = {{
  forbidden: [
    {{ name: "bob-no-circular", severity: "error", from: {{}}, to: {{ circular: true }} }},
  ],
  options: {{
    doNotFollow: {{ path: "node_modules" }},
    enhancedResolveOptions: {{
      extensions: [{extensions}],
    }},
  }},
}};
"""


def _cruiser_wrapper(user: Path) -> str:
    quoted = json.dumps(str(user.resolve()))
    extensions = ", ".join(json.dumps(ext) for ext in _TS_EXTENSIONS)
    return f"""\
const user = require({quoted});
const cycle = {{
  name: "bob-no-circular",
  severity: "error",
  from: {{}},
  to: {{ circular: true }},
}};
const forbidden = Array.isArray(user.forbidden) ? user.forbidden.concat([cycle]) : [cycle];
const options = {{ ...(user.options || {{}}) }};
const resolve = {{ ...(options.enhancedResolveOptions || {{}}) }};
const extensions = new Set(resolve.extensions || []);
for (const ext of [{extensions}]) extensions.add(ext);
resolve.extensions = Array.from(extensions);
options.enhancedResolveOptions = resolve;
if (!options.doNotFollow) options.doNotFollow = {{ path: "node_modules" }};
module.exports = {{ ...user, forbidden, options }};
"""


def _cruise_patterns(cwd: Path, include: list[str]) -> list[str]:
    patterns: list[str] = []
    for raw in include:
        if (cwd / raw).is_dir():
            patterns.extend(f"{raw}/**/*{ext}" for ext in _TS_EXTENSIONS)
    return patterns


def _exclude_pattern(exclude: list[str]) -> str:
    parts = [re.escape(name.strip("/")) for name in exclude if name.strip("/")]
    if not parts:
        return ""
    return "|".join(f"(^|/){part}(/|$)" for part in parts)


def _node_env(prefix: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    bindir = prefix / "node_modules" / ".bin"
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    return env


def _resolve(cwd: Path, configured: str) -> Path:
    path = Path(configured)
    if path.is_absolute():
        return path
    return cwd / path


def _short(text: str) -> Text:
    compact = " ".join(text.split())
    if not compact:
        return msg("deps.tool_failed")
    return compact[:300]
