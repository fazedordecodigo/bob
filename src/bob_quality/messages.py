"""Catálogo i18n. A mensagem viaja como dado e vira texto só na saída."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Union

Language = Literal["en", "pt-BR"]
LANGUAGES: tuple[Language, ...] = ("en", "pt-BR")
DEFAULT_LANGUAGE: Language = "en"


@dataclass(frozen=True)
class Message:
    key: str
    params: tuple[tuple[str, object], ...] = ()


Text = Union[Message, str]


def msg(key: str, /, **params: object) -> Message:
    return Message(key, tuple(params.items()))


def render(text: Text, lang: Language) -> str:
    """Texto cru (saída de ferramenta) passa como veio; Message usa o catálogo."""
    if isinstance(text, str):
        return text
    values = {name: _rendered(value, lang) for name, value in text.params}
    return CATALOG[lang][text.key].format(**values)


def _rendered(value: object, lang: Language) -> object:
    if isinstance(value, Message):
        return render(value, lang)
    return value


def joined(parts: Sequence[Text]) -> Text:
    """Junta os motivos com probe.joined. Lista vazia é erro: o fallback fica com quem chama."""
    if not parts:
        raise ValueError("joined() needs at least one part")
    folded = parts[0]
    for part in parts[1:]:
        folded = msg("probe.joined", first=folded, second=part)
    return folded


def baseline_failed(tool: str, code: int, detail: str = "") -> Message:
    if detail:
        return msg("probe.baseline_failed_detail", tool=tool, code=code, detail=detail)
    return msg("probe.baseline_failed", tool=tool, code=code)


def t(lang: Language, key: str, /, **params: object) -> str:
    return render(msg(key, **params), lang)


def reason(exc: BaseException) -> Text:
    if exc.args and isinstance(exc.args[0], Message):
        return exc.args[0]
    return str(exc)


_EN: dict[str, str] = {
    "cli.description": "Quality gates for agents.",
    "cli.lang": "Output language: en or pt-BR (default: en)",
    "cli.check": "Run the requested gates and write .bob/",
    "cli.gates": "Comma-separated list (default: crap,dry,deps)",
    "cli.crap": "Measure CRAP of the changed functions",
    "cli.dry": "Report new clones in the diff; blocks only in fail mode",
    "cli.max_new_clones_negative": "--max-new-clones must be at least 0",
    "cli.base_option": "--base must not start with -: {base}",
    "cli.unknown_gates": "unknown gate: {gates} (available: {available})",
    "cli.deps": "Check dependency cycles and rules",
    "cli.mutate": "Mutate the changed functions with mutmut or Stryker",
    "cli.since_last_run": "Remutate only functions whose text changed since the last recorded run",
    "cli.waive": "Record a waiver with a one-line reason",
    "cli.waive_target": (
        "file::function, or a Target from the mutation report; "
        "for other gates use a prefixed waiver ID (e.g. coverage:file:line)"
    ),
    "cli.doctor": "Check the pinned tools and the installed versions",
    "cli.report": "Render report.json from a directory as Markdown",
    "cli.install": "Install the npm tools with npm ci in the package (or in a user cache)",
    "cli.setup": "Set up bob in this project (npm tools, gitleaks, skills, bob.yaml, pre-push hook) and check setup tools",
    "cli.update": "Update bob and this project to the latest published release",
    "cli.version": "Show the bob version and the project skills version",
    "config.not_found": "config file not found: {path}",
    "config.not_mapping": "bob.yaml must be a mapping",
    "config.invalid_language": "invalid language: {value} (use en or pt-BR)",
    "config.invalid_yaml": "invalid YAML in {path}: {detail}",
    "config.key_mapping": "{path}: {key} must be a mapping",
    "config.key_number": "{path}: {key} must be a number",
    "config.key_string": "{path}: {key} must be a string",
    "config.key_string_list": "{path}: {key} must be a list of strings",
    "config.key_integer": "{path}: {key} must be an integer",
    "config.key_between": "{path}: {key} must be an integer from {low} to {high}",
    "config.key_finite": "{path}: {key} must be finite",
    "config.key_greater_than": "{path}: {key} must be greater than {bound}",
    "config.key_at_least": "{path}: {key} must be at least {bound}",
    "config.key_at_most": "{path}: {key} must be at most {bound}",
    "config.key_non_empty": "{path}: {key} must not be empty",
    "config.key_one_of": "{path}: {key} must be {left} or {right}",
    "config.key_only_true": "{path}: {key} accepts only true",
    "config.key_vocabulary": "{path}: {key} must be one of {allowed}",
    "config.key_revision": "{path}: {key} must not start with -",
    "config.repeated_member": "{path}: {key} repeats {value}",
    "config.include_missing": "{path}: paths.include does not exist: {missing}",
    "file.unknown_key": "{path}: unknown key {key}",
    "check.gate_not_implemented": "gate not implemented in this slice",
    "check.no_code": "no code to measure",
    "tool.missing": "missing tool: {tool}",
    "tool.failed": "{tool} exited {code}: {detail}",
    "tool.no_output": "no output",
    "tool.detail": "{tool}: {detail}",
    "git.ls_files_failed": "git ls-files failed: {detail}",
    "git.command_failed": "git {command} failed: {detail}",
    "git.base_option": "base must not start with -: {base}",
    "git.base_not_commit": "base is not a commit: {base}",
    "git.exit_detail": "{detail} (exit {code})",
    "suite.pyproject_unreadable": "unreadable pyproject.toml: {detail}",
    "suite.setup_cfg_unreadable": "unreadable setup.cfg: {detail}",
    "probe.baseline_failed": "baseline tests failed before measuring ({tool} exit {code})",
    "probe.baseline_failed_detail": (
        "baseline tests failed before measuring ({tool} exit {code}): {detail}"
    ),
    "probe.c8_no_report": "c8 did not write coverage-final.json",
    "probe.typescript_skipped": "TypeScript skipped: {reason}",
    "probe.joined": "{first}; {second}",
    "npm.node_missing": "Node missing: install Node.js to measure TypeScript (c8 and vitest via npx)",
    "npm.manifest_missing": (
        "plugin package.json (bob-quality-tools) not found; c8 and vitest are pinned in it"
    ),
    "npm.deps_missing": "plugin npm dependencies missing: {hint}",
    "npm.cache_fallback": "{command} failed with {code}; installing in the user cache {cache}",
    "npm.cache_unavailable": "could not prepare the user cache {cache}: {detail}",
    "npm.unreadable_version": "unreadable {package} version",
    "npm.c8_failed": "c8/vitest failed",
    "npm.pin_source": "package.json: could not read {path} ({detail}). Reinstall bob.",
    "npm.pin_not_json": "invalid JSON: {detail}",
    "npm.pin_not_object": "{field} is not an object",
    "npm.pin_not_exact": "{field} = {value} is not X.Y.Z",
    "npm.pin_bad_node_range": "engines.node = {value} must have one or two ascending >=A.B.C <N ranges with N = A + 1",
    "dry.node_missing": "Node missing: install Node.js to run jscpd",
    "dry.deps_missing": (
        "plugin npm dependencies missing: bob doctor --install (#19; jscpd pinned in package.json)"
    ),
    "dead.one": "{count} unused symbol in the diff",
    "dead.many": "{count} unused symbols in the diff",
    "dead.no_language": "dead_code: no language selected",
    "dead.node_missing": "Node missing: install Node.js to run knip",
    "dead.unreadable": "{tool}: output could not be parsed",
    "dead.include_missing": "{tool}: include path missing: {paths}",
    "dry.clone": "{count} new clone in the diff",
    "dry.clones": "{count} new clones in the diff",
    "dry.exceeded_one": "1 new clone exceeds duplication.max_new_clones {limit}",
    "dry.exceeded_many": "{count} new clones exceed duplication.max_new_clones {limit}",
    "dry.include_missing": "jscpd: include path missing: {paths}",
    "secrets.new_one": "1 new secret in the diff",
    "secrets.new_many": "{count} new secrets in the diff",
    "secrets.outside_one": "1 secret outside the diff",
    "secrets.outside_many": "{count} secrets outside the diff",
    "secrets.start": "gitleaks failed to start: {detail}",
    "secrets.bad_exit": "gitleaks exited {code}",
    "secrets.no_report": "gitleaks wrote no readable UTF-8 report",
    "secrets.unparsed": "gitleaks report is not the JSON list this gate parses: {detail}",
    "secrets.parse_json": "invalid JSON",
    "secrets.parse_list": "top level is not a list",
    "secrets.parse_item": "an item is not an object",
    "secrets.parse_field": "invalid {field}",
    "secrets.parse_outside": "File is not a file inside the repo",
    "secrets.parse_unreadable": "File is not readable",
    "secrets.parse_lines": "StartLine to EndLine are not lines of File",
    "secrets.at_root": "{root}: {why}",
    "secrets.include_missing": "gitleaks: include path missing: {paths}",
    "secrets.gitleaksignore": "move .gitleaksignore entries to .bob/waivers.yaml",
    "secrets.version": "unreadable gitleaks version",
    "dry.no_report": "jscpd did not write the JSON",
    "test_smells.one": "{count} test smell in the diff",
    "test_smells.many": "{count} test smells in the diff",
    "test_smells.nothing_measured": "no language measured test smells",
    "test_smells.with_detail": "{head} {detail}",
    "test_smells.eslint_missing": "eslint is not installed in the target repo",
    "test_smells.eslint_start": "eslint failed to start",
    "test_smells.eslint_bad_exit": "eslint exited {code}",
    "test_smells.eslint_unparsed": "eslint output is not the JSON list this gate parses",
    "test_smells.python_unparsed": "{count} changed test file(s) not analyzed: {files}",
    "cognitive.over": "{count} function at or above the cognitive limit",
    "cognitive.overs": "{count} functions at or above the cognitive limit",
    "cognitive.tool_missing": "{tool} is not installed",
    "cognitive.tool_bad": "{tool} failed: {detail}",
    "cognitive.language_skipped": "language skipped: {reason}",
    "deps.node_missing": (
        "Node missing: install Node.js for the dependency gate (dependency-cruiser via npx)"
    ),
    "deps.grimp_failed": "grimp could not build the graph: {detail}",
    "deps.grimp_unreadable": "grimp returned an unreadable graph",
    "deps.contract_broken": "broken contract: {name}",
    "deps.tool_failed": "dependency tool failed",
    "deps.cycle_rule": "Forbidden dependency cycle",
    "deps.unnamed": "dependency",
    "deps.cruiser_no_list": "dependency-cruiser: JSON without a violations list",
    "deps.linter_not_empty": "import-linter: output is not an empty report",
    "mutate.cache_invalid": "invalid mutation cache: {detail}",
    "mutate.workdir_failed": "could not prepare the mutmut workdir {path}: {detail}",
    "mutate.unwaived": "survivor without waiver: {mutants}",
    "mutate.uncovered_one": "{count} mutant without a test",
    "mutate.uncovered_many": "{count} mutants without a test",
    "mutate.projection_failed": "worktree projection skipped, measuring the committed lines: {reason}",
    "mutmut.baseline_timeout": "baseline pytest timed out after {seconds}s",
    "mutate.show_failed_one": (
        "mutmut show failed for {count} mutant (first: {first}); file, line and operator unavailable"
    ),
    "mutate.show_failed_many": (
        "mutmut show failed for {count} mutants (first: {first}); file, line and operator unavailable"
    ),
    "mutmut.unreadable_version": "unreadable mutmut version: {raw}",
    "mutmut.timeout": "{command} timed out after {seconds}s",
    "mutmut.unknown_status": "unknown mutmut status: {label!r}",
    "stryker.unknown_status": "unknown Stryker status: {label!r}",
    "stryker.bad_report": "invalid Stryker report: {detail}",
    "stryker.no_report": "Stryker did not write the report",
    "stryker.timeout": "Stryker timed out after {seconds}s",
    "mutmut.bad_id": "mutant id outside the contract: {mutant_id}",
    "mutmut.unreadable_source": "cannot parse {file}:{line}: {detail}",
    "mutmut.unmatched_method": (
        "lizard function {name} at {file}:{line} is inside a class and matches no def"
    ),
    "mutmut.suite_fails_in_mutants": (
        "the suite passes in the repository and fails inside mutants/;"
        " check also_copy and the [mutmut] configuration: {detail}"
    ),
    "waiver.no_reason": "waiver without a reason: pass --reason with one line",
    "waiver.invalid_yaml": "invalid YAML in {path}: {detail}",
    "waiver.file_not_mapping": "{path} must be a mapping",
    "waiver.list_required": "{path}: {field} must be a list",
    "waiver.entry_mapping": "{path}: {field} must be a mapping",
    "waiver.field_string": "{path}: {field} must be a string",
    "waiver.reason_line": "{path}: {field} must be one non-empty line",
    "waiver.no_target": "waiver without a target",
    "waiver.not_a_test": "waiver does not cover a mutant without a test: {target}",
    "waiver.unknown_target": (
        "no survivor matches {target}: copy file::function or a Target from the last mutation report"
    ),
    "waiver.duplicate_id": "{path}: {field} repeats {earlier}",
    "waiver.secret_unreadable": "cannot read the lines of {target}: run bob check again",
    "waiver.secret_stale": "the file of {target} changed after the last report: run bob check again",
    "waiver.secret_not_reported": "{target} is not in .bob/report.json: run bob check with JSON output in this directory",
    "coverage.invalid_json": "invalid coverage.json",
    "coverage.no_files": "coverage.json without a files key",
    "coverage.invalid_entry": "invalid entry for {path}",
    "coverage.no_xml": "coverage.py did not write coverage.xml",
    "coverage.no_lcov": "c8 did not write lcov.info",
    "coverage.unreadable": "diff-cover returned an unreadable report",
    "coverage.skipped": "{language} skipped: {reason}",
    "istanbul.invalid_json": "invalid coverage-final.json",
    "istanbul.not_object": "coverage-final.json must be an object of files",
    "istanbul.invalid_entry": "invalid istanbul entry for {path}",
    "istanbul.invalid_map": "invalid statement map `s`",
    "istanbul.invalid_statement": "invalid statement: {key}",
    "jscpd.invalid_json": "jscpd: invalid JSON",
    "jscpd.no_duplicates": "jscpd: JSON without the duplicates list",
    "jscpd.malformed": "jscpd: malformed duplicate",
    "jscpd.no_size": "jscpd: duplicate without lines or tokens",
    "jscpd.invalid_similarity": "jscpd: invalid similarity",
    "jscpd.missing_side": "jscpd: duplicate without {key}",
    "jscpd.side_no_name": "jscpd: {key} without name",
    "jscpd.side_no_lines": "jscpd: {key} without lines",
    "lizard.unexpected_row": "unexpected CSV row: {row!r}",
    "lizard.invalid_row": "invalid CSV row: {row!r}",
    "doctor.version": "{name} expected {expected} found {found}",
    "doctor.missing": "missing",
    "doctor.missing_because": "missing ({detail})",
    "doctor.semgrep_exit": "exit {code}",
    "doctor.semgrep_exit_stderr": "exit {code}: {stderr}",
    "doctor.semgrep_timeout": "timed out after {seconds} s",
    "doctor.semgrep_not_found": "{runner} not found on PATH",
    "doctor.semgrep_not_utf8": "output is not UTF-8",
    "doctor.semgrep_empty_output": "empty output",
    "doctor.semgrep_unexpected_output": "unexpected output: {output}",
    "doctor.install_node": "Install Node.js {version} ({url})",
    "doctor.install_gitleaks": "install gitleaks {version} from {url} (sha256 {sha256})",
    "doctor.install_semgrep": "Install uv if needed (https://docs.astral.sh/uv/getting-started/installation/), then run: {command}",
    "doctor.error": "bob doctor: {reason}",
    "doctor.bob_home_relative": "BOB_HOME={value} must be absolute. Use an absolute path.",
    "version.skills": "project skills: {state}",
    "version.at": "{version} (.agents/skills)",
    "version.not_installed": "not installed",
    "version.mixed": "mixed ({versions})",
    "version.mixed_missing": "mixed ({versions}, not installed)",
    "version.bob": "bob {version}",
    "update.error": "bob update: {reason}",
    "update.up_to_date": "bob update: already on the newest release ({tag}).",
    "update.project_only": "bob update: updating the project to {tag}.",
    "update.upgrading": "bob update: updating from v{old} to {tag}.",
    "update.api_failed": "versão: could not read the latest release ({status}). Try again.",
    "update.public_release_failed": (
        "The GitHub API denied or rate-limited the request, and the public release could not be resolved. "
        "Set GITHUB_TOKEN or GH_TOKEN to a valid token and try again."
    ),
    "update.bad_response": "invalid response",
    "update.url_not_allowed": (
        "versão: BOB_RELEASES_URL={url} is not allowed. "
        "Use https://, or http:// only on 127.0.0.1 or localhost."
    ),
    "update.tmp_failed": "download: could not create a temporary folder ({detail}).",
    "update.download_failed": (
        "download: {url} failed ({status}). Check the network and try again."
    ),
    "update.download_missing": (
        "download: release {tag} is incomplete ({asset} missing). Open an issue."
    ),
    "update.integrity": (
        "integridade: the sha256 of {file} does not match. "
        "Nothing was installed. Try again."
    ),
    "update.install_failed": "instalar: could not run sh ({detail}).",
    "status.passed": "passed",
    "status.warn": "warning",
    "status.failed": "failed",
    "status.not_run": "not run",
    "report.input_missing": "report file not found: {path}",
    "report.input_invalid_field": "invalid report: {path}: {field} ({detail})",
    "report.input_invalid_detail": "invalid report: {path} ({detail})",
    "report.json_position": "line {line}, column {column}",
    "report.not_utf8": "not UTF-8",
    "report.field_missing": "missing",
    "report.must_have_keys": "must have the keys {keys}",
    "report.must_be_object": "must be an object",
    "report.must_be_list": "must be a list",
    "report.must_be_text": "must be a string",
    "report.must_be_integer": "must be an integer",
    "report.must_be_number": "must be a number",
    "report.must_be_boolean": "must be a boolean",
    "report.must_be_null": "must be null",
    "report.must_be_date": "must be an ISO date",
    "report.must_be_positive": "must be positive",
    "report.must_be_percent": "must be an integer from 0 to 100",
    "report.must_be_one_of": "must be one of {choices}",
    "report.unexpected_value": "unexpected value",
    "report.output_failed": "could not write report: {path} ({detail})",
    "report.title": "# bob report",
    "report.date": "- Date: {value}",
    "report.tools": "- Tools: {value}",
    "report.verdict": "## Verdict",
    "report.gate": "- {mark} `{name}`: {status}",
    "report.gate_reason": "- {mark} `{name}`: {status} ({reason})",
    "report.focus": "## Where to focus the review",
    "report.no_focus": "- No changed file with CRAP risk.",
    "report.focus_item": "- `{file}` (risk {risk})",
    "report.focus_item_clone": "- `{file}` (risk {risk}, clone)",
    "report.top_crap": "## Top 5 functions by CRAP (diff)",
    "report.no_top_crap": "No changed function measured.",
    "report.crap_header": "| Function | File | CC | Coverage | CRAP | Delta |",
    "report.old_debt": "## Information (old debt)",
    "report.old_debt_item": "- `{name}` at `{loc}` CRAP {crap} (outside the diff; does not block)",
    "report.survivors": "## Surviving mutants",
    "report.no_survivors": "No surviving mutants.",
    "report.survivor_header": "| Target | Function | Location | Operator | Waiver |",
    "report.cognitive": "## Cognitive complexity",
    "report.cognitive_none": "No changed function at or above the cognitive limit.",
    "report.cognitive_not_run": "Not run ({reason}).",
    "report.cognitive_header": "| Function | File | Score | Language | Waiver |",
    "report.cognitive_row": "| `{name}` | `{loc}` | {score} | {language} | `{waiver}` |",
    "report.survivor_outside_diff": "{location} (outside the diff; does not block)",
    "report.no_coverage": "## Mutants without tests",
    "report.test_smells": "## Diff tests",
    "report.no_test_smells": "No smells in the changed tests.",
    "report.test_smell_header": "| Id | Reason |",
    "report.secrets": "## Secrets",
    "report.no_secrets": "No new secret in the diff.",
    "report.secrets_outside": "Outside the diff; does not block.",
    "report.secrets_header": "| Target | File | Line | Rule |",
    "report.secrets_waived": "Waived; does not block.",
    "report.secrets_waived_header": "| Target | File | Line | Rule | Diff | Waiver |",
    "report.secrets_waived_row": "| `{target}` | {file} | {line} | {rule} | {diff} | {reason} |",
    "report.secrets_in_diff": "changed line",
    "report.secrets_off_diff": "outside the diff",
    "report.no_uncovered": "No mutants without tests.",
    "report.uncovered_total": "❌ Total: {total}. Blocks.",
    "report.uncovered_header": "| Function | File | Mutants |",
    "report.no_waivers": "No waivers.",
    "report.waiver_header": "| Target | Reason | Author | Date |",
    "report.dependencies": "## Dependency violations and cycles",
    "report.dependency_edge": "- `{origin} → {destination}` ({rule})",
    "report.deps_not_run": "- Gate not run.",
    "report.deps_failed": "- {reason}",
    "report.no_violations": "- No dependency violations.",
    "report.old_dependencies": "## Information (dependencies outside the diff)",
    "report.old_dependency_item": "{item} (outside the diff; does not block)",
    "report.clones": "## New clones",
    "report.no_clones": "No new clones in the diff.",
    "report.clones_not_run_reason": "Not run ({reason}).",
    "report.clones_not_run": "Not run.",
    "report.clone_item": (
        "- {left} ↔ {right} — {lines} lines, {tokens} tokens, similarity {similarity}"
    ),
    "report.exact": "exact",
    "report.churn": "## Churn",
    "report.churn_unavailable": "Churn counts are unavailable. The exit code is unchanged.",
    "report.churn_window": "Window: {days} days ending {date}.",
    "report.churn_diffusion": "Diffusion: {files} files, {modules} modules.",
    "report.churn_modules": "Modules: {names}.",
    "report.churn_no_files": "No changed file inside the include paths.",
    "report.churn_file_header": "| File | Commits | Relative |",
    "report.churn_file_row": "| `{path}` | {commits} | {relative} |",
    "report.churn_relative_missing": "n/a",
    "report.churn_hotspot_header": "| Function | File | CC | Commits | Hotspot |",
    "report.churn_no_hotspots": "No changed function to score.",
    "report.security": "## Security",
    "report.security_none": "No findings.",
    "report.security_header": "| Tool | Rule | Location | Severity | Disposition | Waiver |",
    "report.security_row": "| {tool} | {rule} | {location} | {severity} | {disposition} | {waiver} |",
    "security.failed": "{count} findings in security.fail_severities",
    "security.warn": "{count} findings outside security.fail_severities",
    "security.runner_missing": "semgrep runner missing: {runner}",
    "security.rules_missing": "missing rules directory: .semgrep",
    "security.ignore_file": "move {file} entries to .bob/waivers.yaml",
    "security.worktree_failed": "semgrep worktree failed: {detail}",
    "security.effect.fail": "fail",
    "security.effect.warn": "warn",
    "security.effect.waived": "waived",
    "security.effect.off_diff": "off diff",
    "bandit.invalid_json": "bandit: invalid JSON",
    "bandit.no_results": "bandit: JSON without a results list",
    "bandit.malformed": "bandit: malformed result",
    "semgrep.invalid_json": "semgrep: invalid JSON",
    "semgrep.no_results": "semgrep: JSON without a results list",
    "semgrep.malformed": "semgrep: malformed result",
    "report.types": "## Types",
    "report.types_header": "| File | Line | Code | Disposition | Waiver |",
    "report.types_line": "- {reason}",
    "report.types_none": "No type findings.",
    "report.dead": "## Dead code",
    "report.no_dead": "No unused symbol in the diff.",
    "report.dead_not_run": "Not run ({reason}).",
    "report.dead_item": "- `{loc}` {kind} `{name}`{suffix}",
    "report.dead_kind.attribute": "attribute",
    "report.dead_kind.class": "class",
    "report.dead_kind.function": "function",
    "report.dead_kind.import": "import",
    "report.dead_kind.method": "method",
    "report.dead_kind.property": "property",
    "report.dead_kind.variable": "variable",
    "report.dead_kind.unreachable_code": "unreachable_code",
    "report.dead_kind.export": "export",
    "report.dead_kind.type": "type",
    "report.dead_kind.enum_member": "enum_member",
    "report.dead_kind.namespace_member": "namespace_member",
    "report.dead_kind.ns_export": "ns_export",
    "report.dead_kind.ns_type": "ns_type",
    "report.reproduce": "## How to reproduce",
    "report.diff_coverage": "## Diff coverage",
    "report.diff_header": "| Language | Percent |",
    "typing.crashed": "{tool} crashed",
    "typing.crashed_detail": "{tool} crashed: {detail}",
    "typing.escapes_unscanned": "{count} changed file(s) not scanned for escapes: {files}",
    "typing.exited": "{tool} exited {code}",
    "typing.missing_executable": "{tool} missing from PATH",
    "typing.no_config": "no checker config",
    "typing.unparseable": "{tool} output was unparseable",
    "action.truncated": "\n\n_…report truncated to fit in the GitHub comment._\n",
    "action.required": "repo, pr, and token are required",
    "action.report_missing": "`{path}` was not generated.",
    "action.comments_invalid": "invalid comment list",
    "action.comment_forbidden": (
        "GitHub API {status} on {method} {path}: could not comment on PR #{pr} in {repo}."
        " Grant the token `pull-requests: write`. The report went to the job summary."
    ),
    "action.summary_missing": (
        "GITHUB_STEP_SUMMARY is not set: the bob report was not published anywhere."
    ),
    "supply.block_missing": "missing {index} package {name} at {file}:{line}",
    "supply.block_undeclared": "undeclared import {module} at {file}:{line}",
    "supply.block_advisory": "{severity} advisory {advisory} on {name} at {file}:{line}",
    "supply.warn_one": "1 warning",
    "supply.warn_many": "{count} warnings",
    "supply.unmeasured": "no configured language produced a measurement",
    "supply.deptry_json": "deptry did not write parseable JSON",
    "supply.knip_json": "knip did not write parseable JSON",
    "supply.manifest_unread": "manifest {file} not checked: {detail}",
    "report.supply": "## New dependencies",
    "report.supply_none": "No new dependency in the diff.",
    "report.supply_skipped": "{language} did not measure.",
    "report.supply_header": "| Name | Where | What | Effect |",
    "report.supply_row": "| {name} | {where} | {what} | {effect} |",
    "report.supply_missing": "missing on {index}",
    "report.supply_missing_waived": "missing on {index}, waived as `{waiver}`",
    "report.supply_undeclared": "undeclared import",
    "report.supply_undeclared_waived": "undeclared, waived as `{waiver}`",
    "report.supply_advisory": "{severity} advisory {advisory}",
    "report.supply_advisory_waived": "{severity} advisory {advisory}, waived as `{waiver}`",
    "report.supply_unverified_timeout": "registry timeout, left unverified",
    "report.supply_unverified_dns": "registry DNS failure, left unverified",
    "report.supply_unverified_undecided": "registry did not decide, left unverified",
    "report.supply_unverified_advisory": "advisory {advisory} left unverified ({cause})",
    "report.supply_no_severity": "advisory {advisory}, no severity published",
    "report.supply_cause_timeout": "timeout",
    "report.supply_cause_dns": "DNS failure",
    "report.supply_cause_undecided": "undecided answer",
    "report.supply_effect_block": "blocks",
    "report.supply_effect_warn": "warns",
    "report.supply_effect_waived": "waived",
    "gitleaks.platform": (
        "gitleaks: {system}/{machine} is not in the table. "
        "Supported: linux x64/arm64, darwin x64/arm64."
    ),
    "gitleaks.url_not_allowed": (
        "gitleaks: BOB_GITLEAKS_BASE_URL={value} is not allowed "
        "(https, or http only on 127.0.0.1/localhost). Fix the variable."
    ),
    "gitleaks.download": (
        "gitleaks: download of {url} failed ({status}). Check the network and try again."
    ),
    "gitleaks.integrity": (
        "gitleaks: the sha256 of {asset} does not match. Nothing was installed. Try again."
    ),
    "gitleaks.extract": (
        "gitleaks: {asset} does not have the expected gitleaks binary. "
        "Nothing was installed. Open an issue."
    ),
    "gitleaks.write": (
        "gitleaks: could not write {path} ({detail}). Check the permissions."
    ),
    "setup.step_ok": "bob setup: {step}: ok",
    "setup.warning_line": "bob setup: {step}: warning: {text}",
    "setup.error": "bob setup: {reason}",
    "setup.summary": "bob setup: summary",
    "setup.installed": "  installed: {items}",
    "setup.nothing": "nothing",
    "setup.preserved": "  preserved: {item}",
    "setup.warnings": "  warnings: {text}",
    "setup.tools": "  setup tools: {code}",
    "setup.tools_not_run": "not run",
    "setup.profile": "  shell profile: {text}",
    "setup.profile_added": (
        "added ~/.local/bin to PATH in {path}. Open a new terminal or run: . {path}"
    ),
    "setup.profile_on_path": "~/.local/bin is already on PATH; nothing changed",
    "setup.profile_marked": "{path} already has the bob line; nothing changed",
    "setup.profile_failed": "could not write {path}; see the warning above",
    "setup.internal_error": "{step}: internal error ({kind}) at {where}. Open an issue.",
    "setup.step_reason": "{step}: {reason}",
    "setup.git_missing": "projeto: git not found. Install git and run again.",
    "setup.not_git_root": (
        "projeto: {path} is not the root of a git repository. Run in the project root."
    ),
    "setup.bob_home_relative": (
        "projeto: BOB_HOME={value} must be absolute. Use an absolute path."
    ),
    "setup.python_floor_bad": "runtimes: Requires-Python = {value} is not >=A.B. Reinstall bob.",
    "setup.python_old": (
        "runtimes: found Python {found}, required >={floor}. Install Python {floor} or newer."
    ),
    "setup.node_missing": (
        "runtimes: node not found, required {range}. "
        "Install Node {floor} or newer from the {major} line."
    ),
    "setup.node_out": (
        "runtimes: found node {found}, required {range}. "
        "Install Node {floor} or newer from the {major} line."
    ),
    "setup.npm_failed": "npm: npm ci failed. See the output above and run bob setup again.",
    "setup.skills_source": "skills: {detail}. Reinstall bob.",
    "setup.skills_write": "skills: could not write {path} ({detail}). Check the permissions.",
    "setup.item_npm": "npm tools",
    "setup.item_gitleaks": "gitleaks {version} in BOB_HOME/bin",
    "setup.item_skills": "skills ({names}) in .agents/skills",
    "setup.preserved_no_marker": "{path} (no .bob-version)",
    "setup.preserved_symlink": "{path} (symlink)",
    "setup.preserved_file": "{path} (file)",
    "setup.preserved_foreign": "{path} (not from bob)",
    "setup.warn_no_marker": (
        "{path} has no .bob-version and was left as is. "
        "If it is bob's, delete the folder and run bob setup again."
    ),
    "setup.warn_duplicate": (
        "found a copy of bob in {path}. bob now uses only .agents/skills; "
        "delete {path} if you do not need it."
    ),
    "setup.item_bob_yaml": "bob.yaml",
    "setup.preserved_bob_yaml": "bob.yaml (already exists; not changed)",
    "setup.preserved_waivers": ".bob/waivers.yaml (bob does not change it)",
    "setup.warn_no_code": 'no code folder found; paths.include: ["."].',
    "setup.bob_yaml_invalid": (
        "bob.yaml: the generated file is invalid ({detail}). Open an issue."
    ),
    "setup.bob_yaml_write": (
        "bob.yaml: could not write bob.yaml ({detail}). Check the permissions."
    ),
    "setup.item_hook": "pre-push hook ({path})",
    "setup.item_hook_updated": "pre-push hook ({path}; updated)",
    "setup.preserved_hook": "{path} (pre-push hook without the bob marker)",
    "setup.preserved_hookspath": "core.hooksPath={value} (bob does not write there)",
    "setup.warn_hook_foreign": (
        "existing pre-push hook preserved ({path}). To use bob's, add: {bob} check "
        "--gates crap,dry,deps."
    ),
    "setup.warn_hookspath": (
        "core.hooksPath={value}; hook not installed. Add to your hook manager: "
        "{bob} check --gates crap,dry,deps."
    ),
    "setup.hook_bad_path": (
        "hook: the hook cannot call {path} (the path must be absolute, "
        'without ", $, \\, ` or a line break). '
        "Set BOB_HOME to another folder and run the install again."
    ),
    "setup.hook_write": "hook: could not write {path} ({detail}). Check the permissions.",
    "skills.manifest_missing": (
        "plugin manifest not found: {path}. Pass --source with the bob plugin root."
    ),
    "skills.invalid_json": "invalid JSON in {path}: {detail}",
    "skills.manifest_not_object": "manifest is not a JSON object: {path}",
    "skills.manifest_invalid": "invalid manifest (skills must be a list of folders): {path}",
    "skills.no_skill_md": "skill folder without SKILL.md: {path} (listed in {manifest})",
    "skills.no_license": (
        "warning: skill {name} has no LICENSE between its folder and the plugin root "
        "{source}; installed without a license."
    ),
    "skills.kept": "warning: {path} was left in place, because {reason}.",
    "skills.kept_not_folder": "it is a file or a symbolic link",
    "skills.kept_other_notice": "its NOTICE is not the one from the old install",
    "skills.kept_symlink": "it is a symbolic link",
    "skills.kept_file": "it is a file",
    "skills.installed": "{count} skills in {dest}",
}

_PT_BR: dict[str, str] = {
    "cli.description": "Gates de qualidade para agentes.",
    "cli.lang": "Idioma da saída: en ou pt-BR (padrão: en)",
    "cli.check": "Roda os gates pedidos e grava .bob/",
    "cli.gates": "Lista separada por vírgula (padrão: crap,dry,deps)",
    "cli.crap": "Mede CRAP das funções alteradas",
    "cli.dry": "Reporta clones novos no diff; só bloqueia no modo fail",
    "cli.max_new_clones_negative": "--max-new-clones deve ser no mínimo 0",
    "cli.base_option": "--base não pode começar com -: {base}",
    "cli.unknown_gates": "gate desconhecido: {gates} (disponíveis: {available})",
    "cli.deps": "Verifica ciclos e regras de dependência",
    "cli.mutate": "Muta funções alteradas com mutmut ou Stryker",
    "cli.since_last_run": "Remuta só funções cujo texto mudou desde a última execução registrada",
    "cli.waive": "Registra um waiver com motivo de uma linha",
    "cli.waive_target": (
        "arquivo::função, ou um Alvo do relatório de mutação; "
        "para outros gates, use um id de waiver com prefixo (ex.: coverage:arquivo:linha)"
    ),
    "cli.doctor": "Verifica as ferramentas pinadas e as versões instaladas",
    "cli.report": "Renderiza o report.json de uma pasta como Markdown",
    "cli.install": "Instala as ferramentas npm com npm ci no pacote (ou num cache do usuário)",
    "cli.setup": "Prepara o bob neste projeto (ferramentas npm, gitleaks, skills, bob.yaml, hook pre-push) e verifica as ferramentas do setup",
    "cli.update": "Atualiza o bob e este projeto para a última release publicada",
    "cli.version": "Mostra a versão do bob e a das skills do projeto",
    "config.not_found": "arquivo de configuração não encontrado: {path}",
    "config.not_mapping": "bob.yaml deve ser um mapeamento",
    "config.invalid_language": "idioma inválido: {value} (use en ou pt-BR)",
    "config.invalid_yaml": "YAML inválido em {path}: {detail}",
    "config.key_mapping": "{path}: {key} deve ser um mapeamento",
    "config.key_number": "{path}: {key} deve ser um número",
    "config.key_string": "{path}: {key} deve ser um texto",
    "config.key_string_list": "{path}: {key} deve ser uma lista de textos",
    "config.key_integer": "{path}: {key} deve ser um inteiro",
    "config.key_between": "{path}: {key} deve ser um inteiro de {low} a {high}",
    "config.key_finite": "{path}: {key} deve ser finito",
    "config.key_greater_than": "{path}: {key} deve ser maior que {bound}",
    "config.key_at_least": "{path}: {key} deve ser no mínimo {bound}",
    "config.key_at_most": "{path}: {key} deve ser no máximo {bound}",
    "config.key_non_empty": "{path}: {key} não deve ser vazio",
    "config.key_one_of": "{path}: {key} deve ser {left} ou {right}",
    "config.key_only_true": "{path}: {key} aceita apenas true",
    "config.key_vocabulary": "{path}: {key} deve ser um de {allowed}",
    "config.key_revision": "{path}: {key} não pode começar com -",
    "config.repeated_member": "{path}: {key} repete {value}",
    "config.include_missing": "{path}: paths.include não existe: {missing}",
    "file.unknown_key": "{path}: chave desconhecida {key}",
    "check.gate_not_implemented": "gate não implementado nesta fatia",
    "check.no_code": "nenhum código a medir",
    "tool.missing": "ferramenta ausente: {tool}",
    "tool.failed": "{tool} saiu com código {code}: {detail}",
    "tool.no_output": "sem saída",
    "tool.detail": "{tool}: {detail}",
    "git.ls_files_failed": "git ls-files falhou: {detail}",
    "git.command_failed": "git {command} falhou: {detail}",
    "git.base_option": "base não pode começar com -: {base}",
    "git.base_not_commit": "base não é um commit: {base}",
    "git.exit_detail": "{detail} (saída {code})",
    "suite.pyproject_unreadable": "pyproject.toml ilegível: {detail}",
    "suite.setup_cfg_unreadable": "setup.cfg ilegível: {detail}",
    "probe.baseline_failed": "testes da baseline falharam antes de medir ({tool} saiu com {code})",
    "probe.baseline_failed_detail": (
        "testes da baseline falharam antes de medir ({tool} saiu com {code}): {detail}"
    ),
    "probe.c8_no_report": "c8 não gravou coverage-final.json",
    "probe.typescript_skipped": "TypeScript pulado: {reason}",
    "probe.joined": "{first}; {second}",
    "npm.node_missing": "Node ausente: instale Node.js para medir TypeScript (c8 e vitest via npx)",
    "npm.manifest_missing": (
        "package.json do plugin (bob-quality-tools) não encontrado; c8 e vitest ficam fixados nele"
    ),
    "npm.deps_missing": "dependências npm do plugin ausentes: {hint}",
    "npm.cache_fallback": "{command} falhou com {code}; instalando no cache do usuário {cache}",
    "npm.cache_unavailable": "não foi possível preparar o cache do usuário {cache}: {detail}",
    "npm.unreadable_version": "versão de {package} ilegível",
    "npm.c8_failed": "c8/vitest falhou",
    "npm.pin_source": "package.json: não consegui ler {path} ({detail}). Reinstale o bob.",
    "npm.pin_not_json": "JSON inválido: {detail}",
    "npm.pin_not_object": "{field} não é um objeto",
    "npm.pin_not_exact": "{field} = {value} não é X.Y.Z",
    "npm.pin_bad_node_range": "engines.node = {value} deve ter uma ou duas faixas crescentes >=A.B.C <N com N = A + 1",
    "dry.node_missing": "Node ausente: instale Node.js para rodar o jscpd",
    "dry.deps_missing": (
        "dependências npm do plugin ausentes: bob doctor --install "
        "(#19; jscpd fixado no package.json)"
    ),
    "dead.one": "{count} símbolo morto no diff",
    "dead.many": "{count} símbolos mortos no diff",
    "dead.no_language": "dead_code: nenhuma linguagem selecionada",
    "dead.node_missing": "Node ausente: instale o Node.js para rodar o knip",
    "dead.unreadable": "{tool}: saída ilegível",
    "dead.include_missing": "{tool}: caminho de include ausente: {paths}",
    "dry.clone": "{count} clone novo no diff",
    "dry.clones": "{count} clones novos no diff",
    "dry.exceeded_one": "1 clone novo excede duplication.max_new_clones {limit}",
    "dry.exceeded_many": "{count} clones novos excedem duplication.max_new_clones {limit}",
    "dry.include_missing": "jscpd: caminho de include ausente: {paths}",
    "secrets.new_one": "1 segredo novo no diff",
    "secrets.new_many": "{count} segredos novos no diff",
    "secrets.outside_one": "1 segredo fora do diff",
    "secrets.outside_many": "{count} segredos fora do diff",
    "secrets.start": "o gitleaks não chegou a iniciar: {detail}",
    "secrets.bad_exit": "o gitleaks saiu com {code}",
    "secrets.no_report": "o gitleaks não gravou um relatório UTF-8 legível",
    "secrets.unparsed": "o relatório do gitleaks não é a lista JSON que este gate lê: {detail}",
    "secrets.parse_json": "JSON inválido",
    "secrets.parse_list": "o topo não é uma lista",
    "secrets.parse_item": "um item não é um objeto",
    "secrets.parse_field": "{field} inválido",
    "secrets.parse_outside": "File não é um arquivo dentro do repositório",
    "secrets.parse_unreadable": "File não pode ser lido",
    "secrets.parse_lines": "StartLine a EndLine não são linhas de File",
    "secrets.at_root": "{root}: {why}",
    "secrets.include_missing": "gitleaks: caminho include ausente: {paths}",
    "secrets.gitleaksignore": "mova as entradas de .gitleaksignore para .bob/waivers.yaml",
    "secrets.version": "versão do gitleaks ilegível",
    "dry.no_report": "jscpd não gravou o JSON",
    "test_smells.one": "{count} cheiro de teste no diff",
    "test_smells.many": "{count} cheiros de teste no diff",
    "test_smells.nothing_measured": "nenhuma linguagem mediu os testes",
    "test_smells.with_detail": "{head} {detail}",
    "test_smells.eslint_missing": "eslint não está instalado no repositório alvo",
    "test_smells.eslint_start": "eslint não chegou a iniciar",
    "test_smells.eslint_bad_exit": "eslint saiu com {code}",
    "test_smells.eslint_unparsed": "a saída do eslint não é a lista JSON que este gate lê",
    "test_smells.python_unparsed": "{count} arquivo(s) de teste não analisado(s): {files}",
    "cognitive.over": "{count} função no limite de complexidade cognitiva ou acima",
    "cognitive.overs": "{count} funções no limite de complexidade cognitiva ou acima",
    "cognitive.tool_missing": "{tool} não está instalado",
    "cognitive.tool_bad": "{tool} falhou: {detail}",
    "cognitive.language_skipped": "linguagem pulada: {reason}",
    "deps.node_missing": (
        "Node ausente: instale Node.js para o gate de dependências (dependency-cruiser via npx)"
    ),
    "deps.grimp_failed": "grimp não montou o grafo: {detail}",
    "deps.grimp_unreadable": "grimp devolveu um grafo ilegível",
    "deps.contract_broken": "contrato quebrado: {name}",
    "deps.tool_failed": "ferramenta de dependência falhou",
    "deps.cycle_rule": "Proibido ciclo de dependência",
    "deps.unnamed": "dependência",
    "deps.cruiser_no_list": "dependency-cruiser: JSON sem a lista violations",
    "deps.linter_not_empty": "import-linter: saída não é um relatório vazio",
    "mutate.cache_invalid": "cache de mutação inválido: {detail}",
    "mutate.workdir_failed": "não foi possível preparar o diretório do mutmut {path}: {detail}",
    "mutate.unwaived": "sobrevivente sem waiver: {mutants}",
    "mutate.uncovered_one": "{count} mutante sem teste",
    "mutate.uncovered_many": "{count} mutantes sem teste",
    "mutate.projection_failed": "projeção na worktree ignorada, medindo as linhas do commit: {reason}",
    "mutmut.baseline_timeout": "pytest da baseline excedeu o tempo limite de {seconds}s",
    "mutate.show_failed_one": (
        "mutmut show falhou para {count} mutante (primeiro: {first}); arquivo, linha e operador indisponíveis"
    ),
    "mutate.show_failed_many": (
        "mutmut show falhou para {count} mutantes (primeiro: {first}); arquivo, linha e operador indisponíveis"
    ),
    "mutmut.unreadable_version": "versão do mutmut ilegível: {raw}",
    "mutmut.timeout": "{command} excedeu o tempo limite de {seconds}s",
    "mutmut.unknown_status": "status desconhecido do mutmut: {label!r}",
    "stryker.unknown_status": "status desconhecido do Stryker: {label!r}",
    "stryker.bad_report": "relatório do Stryker inválido: {detail}",
    "stryker.no_report": "o Stryker não gravou o relatório",
    "stryker.timeout": "o Stryker excedeu o tempo limite de {seconds}s",
    "mutmut.bad_id": "id de mutante fora do contrato: {mutant_id}",
    "mutmut.unreadable_source": "não foi possível analisar {file}:{line}: {detail}",
    "mutmut.unmatched_method": (
        "a função {name} do lizard em {file}:{line} está dentro de uma classe"
        " e não casa com nenhum def"
    ),
    "mutmut.suite_fails_in_mutants": (
        "a suíte passa no repositório e falha dentro de mutants/;"
        " confira also_copy e a configuração [mutmut]: {detail}"
    ),
    "waiver.no_reason": "waiver sem motivo: informe --reason com uma linha",
    "waiver.invalid_yaml": "YAML inválido em {path}: {detail}",
    "waiver.file_not_mapping": "{path} deve ser um mapeamento",
    "waiver.list_required": "{path}: {field} deve ser uma lista",
    "waiver.entry_mapping": "{path}: {field} deve ser um mapeamento",
    "waiver.field_string": "{path}: {field} deve ser um texto",
    "waiver.reason_line": "{path}: {field} deve ser uma linha não vazia",
    "waiver.no_target": "waiver sem alvo",
    "waiver.not_a_test": "waiver não cobre mutante sem teste: {target}",
    "waiver.unknown_target": (
        "nenhum sobrevivente casa com {target}:"
        " copie arquivo::função ou um Alvo do último relatório de mutação"
    ),
    "waiver.duplicate_id": "{path}: {field} repete {earlier}",
    "waiver.secret_unreadable": "não foi possível ler as linhas de {target}: rode o bob check de novo",
    "waiver.secret_stale": "o arquivo de {target} mudou depois do último relatório: rode o bob check de novo",
    "waiver.secret_not_reported": "{target} não está em .bob/report.json: rode o bob check com saída JSON neste diretório",
    "coverage.invalid_json": "coverage.json inválido",
    "coverage.no_files": "coverage.json sem chave files",
    "coverage.invalid_entry": "entrada inválida para {path}",
    "coverage.no_xml": "coverage.py não gravou coverage.xml",
    "coverage.no_lcov": "c8 não gravou lcov.info",
    "coverage.unreadable": "diff-cover devolveu um relatório ilegível",
    "coverage.skipped": "{language} pulado: {reason}",
    "istanbul.invalid_json": "coverage-final.json inválido",
    "istanbul.not_object": "coverage-final.json deve ser um objeto de arquivos",
    "istanbul.invalid_entry": "entrada istanbul inválida para {path}",
    "istanbul.invalid_map": "mapa de statements `s` inválido",
    "istanbul.invalid_statement": "statement inválido: {key}",
    "jscpd.invalid_json": "jscpd: JSON inválido",
    "jscpd.no_duplicates": "jscpd: JSON sem a lista duplicates",
    "jscpd.malformed": "jscpd: duplicata fora do formato",
    "jscpd.no_size": "jscpd: duplicata sem lines ou tokens",
    "jscpd.invalid_similarity": "jscpd: similarity inválida",
    "jscpd.missing_side": "jscpd: duplicata sem {key}",
    "jscpd.side_no_name": "jscpd: {key} sem name",
    "jscpd.side_no_lines": "jscpd: {key} sem linhas",
    "lizard.unexpected_row": "linha CSV inesperada: {row!r}",
    "lizard.invalid_row": "linha CSV inválida: {row!r}",
    "doctor.version": "{name} esperada {expected} encontrada {found}",
    "doctor.missing": "ausente",
    "doctor.missing_because": "ausente ({detail})",
    "doctor.semgrep_exit": "código de saída {code}",
    "doctor.semgrep_exit_stderr": "código de saída {code}: {stderr}",
    "doctor.semgrep_timeout": "tempo esgotado após {seconds} s",
    "doctor.semgrep_not_found": "{runner} não encontrado no PATH",
    "doctor.semgrep_not_utf8": "a saída não é UTF-8",
    "doctor.semgrep_empty_output": "saída vazia",
    "doctor.semgrep_unexpected_output": "saída inesperada: {output}",
    "doctor.install_node": "Instale Node.js {version} ({url})",
    "doctor.install_gitleaks": "instale o gitleaks {version} em {url} (sha256 {sha256})",
    "doctor.install_semgrep": "Instale o uv se necessário (https://docs.astral.sh/uv/getting-started/installation/), depois rode: {command}",
    "doctor.error": "bob doctor: {reason}",
    "doctor.bob_home_relative": "BOB_HOME={value} precisa ser absoluto. Use um caminho absoluto.",
    "version.skills": "skills do projeto: {state}",
    "version.at": "{version} (.agents/skills)",
    "version.not_installed": "não instaladas",
    "version.mixed": "misturadas ({versions})",
    "version.mixed_missing": "misturadas ({versions}, não instaladas)",
    "version.bob": "bob {version}",
    "update.error": "bob update: {reason}",
    "update.up_to_date": "bob update: já está na release mais nova ({tag}).",
    "update.project_only": "bob update: atualizando o projeto para {tag}.",
    "update.upgrading": "bob update: atualizando de v{old} para {tag}.",
    "update.api_failed": "versão: não consegui ler a última release ({status}). Tente de novo.",
    "update.public_release_failed": (
        "A API do GitHub negou ou limitou a requisição, e não consegui localizar a release pública. "
        "Defina GITHUB_TOKEN ou GH_TOKEN com um token válido e tente de novo."
    ),
    "update.bad_response": "resposta inválida",
    "update.url_not_allowed": (
        "versão: BOB_RELEASES_URL={url} não é permitida. "
        "Use https://, ou http:// só em 127.0.0.1 ou localhost."
    ),
    "update.tmp_failed": "download: não consegui criar uma pasta temporária ({detail}).",
    "update.download_failed": "download: {url} falhou ({status}). Confira a rede e tente de novo.",
    "update.download_missing": (
        "download: a release {tag} está incompleta ({asset} ausente). Abra uma issue."
    ),
    "update.integrity": (
        "integridade: o sha256 de {file} não confere. Nada foi instalado. Tente de novo."
    ),
    "update.install_failed": "instalar: não consegui rodar o sh ({detail}).",
    "status.passed": "passou",
    "status.warn": "aviso",
    "status.failed": "falhou",
    "status.not_run": "não executado",
    "report.input_missing": "arquivo de relatório não encontrado: {path}",
    "report.input_invalid_field": "relatório inválido: {path}: {field} ({detail})",
    "report.input_invalid_detail": "relatório inválido: {path} ({detail})",
    "report.json_position": "linha {line}, coluna {column}",
    "report.not_utf8": "não é UTF-8",
    "report.field_missing": "ausente",
    "report.must_have_keys": "deve ter as chaves {keys}",
    "report.must_be_object": "deve ser um objeto",
    "report.must_be_list": "deve ser uma lista",
    "report.must_be_text": "deve ser um texto",
    "report.must_be_integer": "deve ser um inteiro",
    "report.must_be_number": "deve ser um número",
    "report.must_be_boolean": "deve ser um booleano",
    "report.must_be_null": "deve ser null",
    "report.must_be_date": "deve ser uma data ISO",
    "report.must_be_positive": "deve ser positivo",
    "report.must_be_percent": "deve ser um inteiro de 0 a 100",
    "report.must_be_one_of": "deve ser um de {choices}",
    "report.unexpected_value": "valor inesperado",
    "report.output_failed": "não foi possível gravar o relatório: {path} ({detail})",
    "report.title": "# Relatório bob",
    "report.date": "- Data: {value}",
    "report.tools": "- Ferramentas: {value}",
    "report.verdict": "## Veredito",
    "report.gate": "- {mark} `{name}`: {status}",
    "report.gate_reason": "- {mark} `{name}`: {status} ({reason})",
    "report.focus": "## Onde focar o review",
    "report.no_focus": "- Nenhum arquivo alterado com risco de CRAP.",
    "report.focus_item": "- `{file}` (risco {risk})",
    "report.focus_item_clone": "- `{file}` (risco {risk}, clone)",
    "report.top_crap": "## Top 5 funções por CRAP (diff)",
    "report.no_top_crap": "Nenhuma função alterada medida.",
    "report.crap_header": "| Função | Arquivo | CC | Cobertura | CRAP | Delta |",
    "report.old_debt": "## Informação (dívida antiga)",
    "report.old_debt_item": "- `{name}` em `{loc}` CRAP {crap} (fora do diff; não bloqueia)",
    "report.survivors": "## Mutantes sobreviventes",
    "report.no_survivors": "Nenhum mutante sobrevivente.",
    "report.survivor_header": "| Alvo | Função | Local | Operador | Waiver |",
    "report.cognitive": "## Complexidade cognitiva",
    "report.cognitive_none": "Nenhuma função alterada no limite de complexidade cognitiva ou acima.",
    "report.cognitive_not_run": "Não executado ({reason}).",
    "report.cognitive_header": "| Função | Arquivo | Score | Idioma | Waiver |",
    "report.cognitive_row": "| `{name}` | `{loc}` | {score} | {language} | `{waiver}` |",
    "report.survivor_outside_diff": "{location} (fora do diff; não bloqueia)",
    "report.no_coverage": "## Mutantes sem teste",
    "report.test_smells": "## Testes do diff",
    "report.no_test_smells": "Nenhum cheiro nos testes alterados.",
    "report.test_smell_header": "| Id | Motivo |",
    "report.secrets": "## Segredos",
    "report.no_secrets": "Nenhum segredo novo no diff.",
    "report.secrets_outside": "Fora do diff; não bloqueia.",
    "report.secrets_header": "| Alvo | Arquivo | Linha | Regra |",
    "report.secrets_waived": "Dispensados; não bloqueiam.",
    "report.secrets_waived_header": "| Alvo | Arquivo | Linha | Regra | Diff | Waiver |",
    "report.secrets_waived_row": "| `{target}` | {file} | {line} | {rule} | {diff} | {reason} |",
    "report.secrets_in_diff": "linha alterada",
    "report.secrets_off_diff": "fora do diff",
    "report.no_uncovered": "Nenhum mutante sem teste.",
    "report.uncovered_total": "❌ Total: {total}. Bloqueia.",
    "report.uncovered_header": "| Função | Arquivo | Mutantes |",
    "report.no_waivers": "Nenhum waiver.",
    "report.waiver_header": "| Alvo | Motivo | Autor | Data |",
    "report.dependencies": "## Violações e ciclos de dependência",
    "report.dependency_edge": "- `{origin} → {destination}` ({rule})",
    "report.deps_not_run": "- Gate não executado.",
    "report.deps_failed": "- {reason}",
    "report.no_violations": "- Nenhuma violação de dependência.",
    "report.old_dependencies": "## Informação (dependências fora do diff)",
    "report.old_dependency_item": "{item} (fora do diff; não bloqueia)",
    "report.clones": "## Clones novos",
    "report.no_clones": "Nenhum clone novo no diff.",
    "report.clones_not_run_reason": "Não executado ({reason}).",
    "report.clones_not_run": "Não executado.",
    "report.clone_item": (
        "- {left} ↔ {right} — {lines} linhas, {tokens} tokens, similaridade {similarity}"
    ),
    "report.exact": "exata",
    "report.churn": "## Rotatividade",
    "report.churn_unavailable": "Contagens de rotatividade indisponíveis. O código de saída não muda.",
    "report.churn_window": "Janela: {days} dias terminando em {date}.",
    "report.churn_diffusion": "Difusão: {files} arquivos, {modules} módulos.",
    "report.churn_modules": "Módulos: {names}.",
    "report.churn_no_files": "Nenhum arquivo alterado dentro dos caminhos incluídos.",
    "report.churn_file_header": "| Arquivo | Commits | Relativo |",
    "report.churn_file_row": "| `{path}` | {commits} | {relative} |",
    "report.churn_relative_missing": "n/d",
    "report.churn_hotspot_header": "| Função | Arquivo | CC | Commits | Hotspot |",
    "report.churn_no_hotspots": "Nenhuma função alterada para pontuar.",
    "report.security": "## Segurança",
    "report.security_none": "Nenhum achado.",
    "report.security_header": "| Ferramenta | Regra | Local | Severidade | Disposição | Waiver |",
    "report.security_row": "| {tool} | {rule} | {location} | {severity} | {disposition} | {waiver} |",
    "security.failed": "{count} achados em security.fail_severities",
    "security.warn": "{count} achados fora de security.fail_severities",
    "security.runner_missing": "executor do semgrep ausente: {runner}",
    "security.rules_missing": "diretório de regras ausente: .semgrep",
    "security.ignore_file": "mova as entradas de {file} para .bob/waivers.yaml",
    "security.worktree_failed": "worktree do semgrep falhou: {detail}",
    "security.effect.fail": "falha",
    "security.effect.warn": "aviso",
    "security.effect.waived": "dispensado",
    "security.effect.off_diff": "fora do diff",
    "bandit.invalid_json": "bandit: JSON inválido",
    "bandit.no_results": "bandit: JSON sem a lista results",
    "bandit.malformed": "bandit: resultado fora do formato",
    "semgrep.invalid_json": "semgrep: JSON inválido",
    "semgrep.no_results": "semgrep: JSON sem a lista results",
    "semgrep.malformed": "semgrep: resultado fora do formato",
    "report.types": "## Tipos",
    "report.types_header": "| Arquivo | Linha | Código | Disposição | Waiver |",
    "report.types_line": "- {reason}",
    "report.types_none": "Nenhum achado de tipo.",
    "report.dead": "## Código morto",
    "report.no_dead": "Nenhum símbolo morto no diff.",
    "report.dead_not_run": "Não executado ({reason}).",
    "report.dead_item": "- `{loc}` {kind} `{name}`{suffix}",
    "report.dead_kind.attribute": "atributo",
    "report.dead_kind.class": "classe",
    "report.dead_kind.function": "função",
    "report.dead_kind.import": "importação",
    "report.dead_kind.method": "método",
    "report.dead_kind.property": "propriedade",
    "report.dead_kind.variable": "variável",
    "report.dead_kind.unreachable_code": "código inalcançável",
    "report.dead_kind.export": "exportação",
    "report.dead_kind.type": "tipo",
    "report.dead_kind.enum_member": "membro de enum",
    "report.dead_kind.namespace_member": "membro de namespace",
    "report.dead_kind.ns_export": "exportação de namespace",
    "report.dead_kind.ns_type": "tipo de namespace",
    "report.reproduce": "## Como reproduzir",
    "report.diff_coverage": "## Cobertura do diff",
    "report.diff_header": "| Linguagem | Percentual |",
    "typing.crashed": "{tool} quebrou",
    "typing.crashed_detail": "{tool} quebrou: {detail}",
    "typing.escapes_unscanned": "{count} arquivo(s) alterado(s) sem varredura de escapes: {files}",
    "typing.exited": "{tool} saiu com {code}",
    "typing.missing_executable": "{tool} ausente no PATH",
    "typing.no_config": "sem configuração de checker",
    "typing.unparseable": "saída de {tool} fora do formato",
    "action.truncated": "\n\n_…relatório truncado para caber no comentário do GitHub._\n",
    "action.required": "repo, pr e token são obrigatórios",
    "action.report_missing": "`{path}` não foi gerado.",
    "action.comments_invalid": "lista de comentários inválida",
    "action.comment_forbidden": (
        "GitHub API {status} em {method} {path}: não foi possível comentar no PR #{pr}"
        " de {repo}. Dê ao token a permissão `pull-requests: write`. O relatório foi"
        " para o resumo do job."
    ),
    "action.summary_missing": (
        "GITHUB_STEP_SUMMARY não está definido: o relatório do bob não foi publicado"
        " em lugar nenhum."
    ),
    "supply.block_missing": "pacote {name} ausente no {index} em {file}:{line}",
    "supply.block_undeclared": "import não declarado {module} em {file}:{line}",
    "supply.block_advisory": "advisory {severity} {advisory} em {name} em {file}:{line}",
    "supply.warn_one": "1 aviso",
    "supply.warn_many": "{count} avisos",
    "supply.unmeasured": "nenhuma linguagem configurada produziu medição",
    "supply.deptry_json": "deptry não gravou JSON legível",
    "supply.knip_json": "knip não gravou JSON legível",
    "supply.manifest_unread": "manifesto {file} não verificado: {detail}",
    "report.supply": "## Dependências novas",
    "report.supply_none": "Nenhuma dependência nova no diff.",
    "report.supply_skipped": "{language} não mediu.",
    "report.supply_header": "| Nome | Onde | O quê | Efeito |",
    "report.supply_row": "| {name} | {where} | {what} | {effect} |",
    "report.supply_missing": "ausente no {index}",
    "report.supply_missing_waived": "ausente no {index}, dispensado como `{waiver}`",
    "report.supply_undeclared": "import não declarado",
    "report.supply_undeclared_waived": "não declarado, dispensado como `{waiver}`",
    "report.supply_advisory": "advisory {severity} {advisory}",
    "report.supply_advisory_waived": "advisory {severity} {advisory}, dispensado como `{waiver}`",
    "report.supply_unverified_timeout": "timeout do registro, ficou não verificado",
    "report.supply_unverified_dns": "falha de DNS do registro, ficou não verificado",
    "report.supply_unverified_undecided": "o registro não decidiu, ficou não verificado",
    "report.supply_unverified_advisory": "advisory {advisory} ficou não verificado ({cause})",
    "report.supply_no_severity": "advisory {advisory}, sem severidade publicada",
    "report.supply_cause_timeout": "timeout",
    "report.supply_cause_dns": "falha de DNS",
    "report.supply_cause_undecided": "resposta sem decisão",
    "report.supply_effect_block": "bloqueia",
    "report.supply_effect_warn": "avisa",
    "report.supply_effect_waived": "dispensado",
    "gitleaks.platform": (
        "gitleaks: {system}/{machine} não está na tabela. "
        "Suportadas: linux x64/arm64, darwin x64/arm64."
    ),
    "gitleaks.url_not_allowed": (
        "gitleaks: BOB_GITLEAKS_BASE_URL={value} não é permitida "
        "(https, ou http só em 127.0.0.1/localhost). Corrija a variável."
    ),
    "gitleaks.download": (
        "gitleaks: download de {url} falhou ({status}). Confira a rede e tente de novo."
    ),
    "gitleaks.integrity": (
        "gitleaks: o sha256 de {asset} não confere. Nada foi instalado. Tente de novo."
    ),
    "gitleaks.extract": (
        "gitleaks: {asset} não tem o binário gitleaks esperado. "
        "Nada foi instalado. Abra uma issue."
    ),
    "gitleaks.write": (
        "gitleaks: não consegui gravar {path} ({detail}). Confira as permissões."
    ),
    "setup.step_ok": "bob setup: {step}: ok",
    "setup.warning_line": "bob setup: {step}: aviso: {text}",
    "setup.error": "bob setup: {reason}",
    "setup.summary": "bob setup: resumo",
    "setup.installed": "  instalado: {items}",
    "setup.nothing": "nada",
    "setup.preserved": "  preservado: {item}",
    "setup.warnings": "  avisos: {text}",
    "setup.tools": "  ferramentas do setup: {code}",
    "setup.tools_not_run": "não rodou",
    "setup.profile": "  perfil do shell: {text}",
    "setup.profile_added": (
        "acrescentei ~/.local/bin ao PATH em {path}. Abra um terminal novo ou rode: . {path}"
    ),
    "setup.profile_on_path": "~/.local/bin já está no PATH; nada mudou",
    "setup.profile_marked": "{path} já tem a linha do bob; nada mudou",
    "setup.profile_failed": "não consegui gravar {path}; veja o aviso acima",
    "setup.internal_error": "{step}: erro interno ({kind}) em {where}. Abra uma issue.",
    "setup.step_reason": "{step}: {reason}",
    "setup.git_missing": "projeto: git não encontrado. Instale o git e rode de novo.",
    "setup.not_git_root": (
        "projeto: {path} não é a raiz de um repositório git. Rode na raiz do projeto."
    ),
    "setup.bob_home_relative": (
        "projeto: BOB_HOME={value} precisa ser absoluto. Use um caminho absoluto."
    ),
    "setup.python_floor_bad": "runtimes: Requires-Python = {value} não é >=A.B. Reinstale o bob.",
    "setup.python_old": (
        "runtimes: encontrado Python {found}, exigido >={floor}. "
        "Instale um Python {floor} ou mais novo."
    ),
    "setup.node_missing": (
        "runtimes: node não encontrado, exigido {range}. "
        "Instale o Node {floor} ou mais novo da linha {major}."
    ),
    "setup.node_out": (
        "runtimes: encontrado node {found}, exigido {range}. "
        "Instale o Node {floor} ou mais novo da linha {major}."
    ),
    "setup.npm_failed": "npm: npm ci falhou. Veja a saída acima e rode bob setup de novo.",
    "setup.skills_source": "skills: {detail}. Reinstale o bob.",
    "setup.skills_write": (
        "skills: não consegui gravar {path} ({detail}). Confira as permissões."
    ),
    "setup.item_npm": "ferramentas npm",
    "setup.item_gitleaks": "gitleaks {version} em BOB_HOME/bin",
    "setup.item_skills": "skills ({names}) em .agents/skills",
    "setup.preserved_no_marker": "{path} (sem .bob-version)",
    "setup.preserved_symlink": "{path} (link simbólico)",
    "setup.preserved_file": "{path} (arquivo)",
    "setup.preserved_foreign": "{path} (não é do bob)",
    "setup.warn_no_marker": (
        "{path} não tem .bob-version e ficou como está. "
        "Se ela é do bob, apague a pasta e rode bob setup de novo."
    ),
    "setup.warn_duplicate": (
        "achei uma cópia do bob em {path}. O bob agora usa só .agents/skills; "
        "apague {path} se não precisar dela."
    ),
    "setup.item_bob_yaml": "bob.yaml",
    "setup.preserved_bob_yaml": "bob.yaml (já existe; sem mudanças)",
    "setup.preserved_waivers": ".bob/waivers.yaml (o bob não altera)",
    "setup.warn_no_code": 'nenhuma pasta de código encontrada; paths.include: ["."].',
    "setup.bob_yaml_invalid": (
        "bob.yaml: o arquivo gerado é inválido ({detail}). Abra uma issue."
    ),
    "setup.bob_yaml_write": (
        "bob.yaml: não consegui gravar bob.yaml ({detail}). Confira as permissões."
    ),
    "setup.item_hook": "hook pre-push ({path})",
    "setup.item_hook_updated": "hook pre-push ({path}; atualizado)",
    "setup.preserved_hook": "{path} (hook pre-push sem a marca do bob)",
    "setup.preserved_hookspath": "core.hooksPath={value} (o bob não grava lá)",
    "setup.warn_hook_foreign": (
        "hook pre-push existente preservado ({path}). Para usar o do bob, "
        "acrescente: {bob} check --gates crap,dry,deps."
    ),
    "setup.warn_hookspath": (
        "core.hooksPath={value}; hook não instalado. Acrescente ao seu gerenciador "
        "de hooks: {bob} check --gates crap,dry,deps."
    ),
    "setup.hook_bad_path": (
        "hook: o hook não consegue chamar {path} (o caminho precisa ser "
        'absoluto, sem ", $, \\, ` nem quebra de linha). '
        "Defina BOB_HOME em outra pasta e rode a instalação de novo."
    ),
    "setup.hook_write": (
        "hook: não consegui gravar {path} ({detail}). Confira as permissões."
    ),
    "skills.manifest_missing": (
        "manifesto não encontrado: {path}. Passe --source com a raiz do plugin bob."
    ),
    "skills.invalid_json": "JSON inválido em {path}: {detail}",
    "skills.manifest_not_object": "manifesto não é objeto JSON: {path}",
    "skills.manifest_invalid": "manifesto inválido (skills deve ser uma lista de pastas): {path}",
    "skills.no_skill_md": "pasta de skill sem SKILL.md: {path} (listada em {manifest})",
    "skills.no_license": (
        "aviso: a skill {name} não tem LICENSE entre a pasta dela e a raiz do plugin "
        "{source}; instalada sem licença."
    ),
    "skills.kept": "aviso: {path} ficou, porque {reason}.",
    "skills.kept_not_folder": "é um arquivo ou um link simbólico",
    "skills.kept_other_notice": "o NOTICE não é o da instalação antiga",
    "skills.kept_symlink": "é um link simbólico",
    "skills.kept_file": "é um arquivo",
    "skills.installed": "{count} skills em {dest}",
}

CATALOG: dict[Language, dict[str, str]] = {"en": _EN, "pt-BR": _PT_BR}
