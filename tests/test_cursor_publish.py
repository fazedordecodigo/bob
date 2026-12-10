from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
import yaml

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_cursor_plugin.py"
SCHEMA = ROOT / "scripts" / "cursor_plugin.schema.json"
SCHEMA_SHA256 = "31db124b1c7e43c22abb13ebf7e7c74556482e480fd492b80638d815c85b96b1"

EMPTY_MANIFEST_STDOUT = """[
  {
    "code": "schema",
    "subject": "/",
    "message": "'name' is a required property"
  },
  {
    "code": "name",
    "subject": "name",
    "message": "name must be bob"
  },
  {
    "code": "description",
    "subject": "description",
    "message": "description must be a non-empty string"
  },
  {
    "code": "version",
    "subject": "version",
    "message": "manifest <missing>, pyproject <missing>"
  },
  {
    "code": "logo",
    "subject": "assets/logo.svg",
    "message": "logo must be assets/logo.svg"
  },
  {
    "code": "readme",
    "subject": "README.md",
    "message": "README.md must be a regular file"
  }
]
"""


def _pyproject_version(root: Path = ROOT) -> str:
    loaded = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = loaded["project"]
    version = project["version"]
    if not isinstance(version, str) or not version:
        raise AssertionError("pyproject version is missing")
    return version


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _manifest(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "bob",
        "description": "Quality gates for coding agents.",
        "version": "0.1.0",
        "logo": "assets/logo.svg",
    }
    data.update(overrides)
    return data


def _tree(tmp_path: Path, manifest: dict[str, object] | None = None) -> Path:
    root = tmp_path / "plugin"
    (root / ".cursor-plugin").mkdir(parents=True)
    (root / "assets").mkdir()
    payload = _manifest() if manifest is None else manifest
    (root / ".cursor-plugin" / "plugin.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    (root / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
    (root / "README.md").write_text(
        "## Usage\n\nIn a Python repository with `bob.yaml` and pytest:\n\nbob check --base main\n",
        encoding="utf-8",
    )
    (root / "assets" / "logo.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg>\n',
        encoding="utf-8",
    )
    return root


def test_schema_bytes_match_the_pinned_cursor_plugins_commit() -> None:
    digest = hashlib.sha256(SCHEMA.read_bytes()).hexdigest()
    assert digest == SCHEMA_SHA256


def test_real_tree_with_the_current_tag_prints_an_empty_list() -> None:
    tag = "v" + _pyproject_version()
    result = _run("--root", str(ROOT), "--tag", tag)
    assert (result.returncode, result.stdout, result.stderr) == (0, "[]\n", "")


def test_real_tree_without_a_tag_prints_an_empty_list() -> None:
    result = _run("--root", str(ROOT))
    assert (result.returncode, result.stdout, result.stderr) == (0, "[]\n", "")


def test_a_different_tag_names_the_three_versions() -> None:
    result = _run("--root", str(ROOT), "--tag", "v9.9.9")
    assert (result.returncode, result.stdout, result.stderr) == (
        1,
        json.dumps(
            [
                {
                    "code": "version",
                    "subject": "version",
                    "message": "manifest 0.1.0, pyproject 0.1.0, tag v9.9.9",
                }
            ],
            indent=2,
        )
        + "\n",
        "",
    )


def test_a_tag_without_the_v_prefix_is_rejected() -> None:
    result = _run("--root", str(ROOT), "--tag", "0.1.0")
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "code": "version",
            "subject": "version",
            "message": "manifest 0.1.0, pyproject 0.1.0, tag 0.1.0 is not v plus a semantic version",
        }
    ]


def test_an_empty_manifest_lists_every_missing_piece(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    (root / ".cursor-plugin").mkdir(parents=True)
    (root / ".cursor-plugin" / "plugin.json").write_text("{}\n", encoding="utf-8")
    result = _run("--root", str(root))
    assert (result.returncode, result.stdout, result.stderr) == (1, EMPTY_MANIFEST_STDOUT, "")


def test_bad_argv_prints_usage_and_no_stdout() -> None:
    result = _run("--tag", "v0.1.0")
    assert (result.returncode, result.stdout, result.stderr) == (
        2,
        "",
        "usage: validate_cursor_plugin.py --root ROOT [--tag TAG]\n",
    )


def test_a_missing_root_is_exit_2(tmp_path: Path) -> None:
    missing = tmp_path / "absent"
    result = _run("--root", str(missing))
    assert (result.returncode, result.stdout, result.stderr) == (
        2,
        "",
        f"root is not a directory: {missing}\n",
    )


def test_an_http_uri_with_a_host_is_accepted(tmp_path: Path) -> None:
    cases = (
        {
            "homepage": "http://example.com/bob",
            "repository": "HTTPS://github.com/fazedordecodigo/bob",
        },
        {
            "homepage": "https://[::1]/bob",
            "repository": "http://example.com:443/bob",
        },
    )
    for index, fields in enumerate(cases):
        root = _tree(tmp_path / str(index), _manifest(**fields))
        result = _run("--root", str(root))
        assert (result.returncode, result.stdout, result.stderr) == (0, "[]\n", ""), fields


def test_a_uri_needs_http_or_https_and_a_host(tmp_path: Path) -> None:
    cases = (
        ("homepage", "not a url"),
        ("homepage", "ftp://example.com/plugin"),
        ("homepage", "https://"),
        ("homepage", "https://[::1"),
        ("repository", "javascript:alert(1)"),
        ("repository", "https:///missing-host"),
        ("repository", "http://"),
        ("homepage", "http:// /x"),
        ("homepage", "https://%20/"),
        ("homepage", " http://example.com/bob"),
        ("homepage", "http://example.com/bob "),
        ("homepage", "\thttps://example.com/bob"),
        ("homepage", "https://example.com/bob\t"),
        ("repository", "http://example.com:99999/bob"),
        ("repository", "HTTPS://user:secret@github.com/fazedordecodigo/bob"),
        ("repository", "https://user@github.com/fazedordecodigo/bob"),
        ("repository", "https://:secret@github.com/fazedordecodigo/bob"),
    )
    for index, (field, value) in enumerate(cases):
        root = _tree(tmp_path / str(index), _manifest(**{field: value}))
        result = _run("--root", str(root))
        assert result.returncode == 1, value
        assert result.stderr == "", value
        assert json.loads(result.stdout) == [
            {
                "code": "uri",
                "subject": field,
                "message": f"{field} must be an http or https URI with a host",
            }
        ]


def test_homepage_and_repository_uris_fail_independently(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        _manifest(homepage="not a url", repository="ftp://example.com"),
    )
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "code": "uri",
            "subject": "homepage",
            "message": "homepage must be an http or https URI with a host",
        },
        {
            "code": "uri",
            "subject": "repository",
            "message": "repository must be an http or https URI with a host",
        },
    ]


def test_optimized_python_accepts_the_real_tree() -> None:
    tag = "v" + _pyproject_version()
    result = subprocess.run(
        [sys.executable, "-O", str(SCRIPT), "--root", str(ROOT), "--tag", tag],
        check=False,
        capture_output=True,
        text=True,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, "[]\n", "")


def _validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_cursor_plugin", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _expect_runtime(
    problems: list[str],
    label: str,
    call: Callable[[], object],
    expected: str,
) -> None:
    try:
        call()
    except RuntimeError as exc:
        if str(exc) != expected:
            problems.append(f"{label}: {exc!r} != {expected!r}")
        return
    except Exception as exc:
        problems.append(f"{label}: {type(exc).__name__}: {exc}")
        return
    problems.append(f"{label}: no RuntimeError")


def _runtime_error_problems(root: Path) -> list[str]:
    module = _validator()
    problems: list[str] = []
    schema_path = module.SCHEMA_PATH
    invalid_json = f"schema file is not valid JSON: {schema_path}"
    no_name = f"schema file has no name pattern: {schema_path}"
    _expect_runtime(
        problems,
        "schema mapping",
        lambda: module._schema_mapping([], "schema file is not valid JSON"),
        invalid_json,
    )
    _expect_runtime(
        problems,
        "schema text",
        lambda: module._schema_text(None, "schema file has no name pattern"),
        no_name,
    )
    _expect_validate_schema_errors(problems, module, root)
    return problems


def _expect_validate_schema_errors(
    problems: list[str], module: ModuleType, root: Path
) -> None:
    original = module.SCHEMA_PATH
    named = {"properties": {"name": {"pattern": "^[a-z]+$"}}}
    written = (
        ("broken-schema.json", "{", "schema file is not valid JSON"),
        ("array-schema.json", "[]\n", "schema file is not valid JSON"),
        ("text-schema.json", '"schema"\n', "schema file is not valid JSON"),
        ("empty-schema.json", "{}\n", "schema file has no name pattern"),
        (
            "name-properties-list-schema.json",
            json.dumps({"properties": []}),
            "schema file has no name pattern",
        ),
        (
            "name-node-schema.json",
            json.dumps({"properties": {"name": "bob"}}),
            "schema file has no name pattern",
        ),
        (
            "name-type-schema.json",
            json.dumps({"properties": {"name": {"pattern": 1}}}),
            "schema file has no name pattern",
        ),
        (
            "semver-missing-schema.json",
            json.dumps(named),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-defs-list-schema.json",
            json.dumps({**named, "$defs": []}),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-node-schema.json",
            json.dumps({**named, "$defs": {"semver": "nope"}}),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-bare-schema.json",
            json.dumps({**named, "$defs": {"semver": {"pattern": "1.2.3"}}}),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-caret-schema.json",
            json.dumps({**named, "$defs": {"semver": {"pattern": "^1"}}}),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-dollar-schema.json",
            json.dumps({**named, "$defs": {"semver": {"pattern": "1$"}}}),
            "schema semver pattern is not anchored",
        ),
        (
            "semver-type-schema.json",
            json.dumps({**named, "$defs": {"semver": {"pattern": 1}}}),
            "schema semver pattern is not anchored",
        ),
    )
    try:
        missing = root / "missing-schema.json"
        module.SCHEMA_PATH = missing
        _expect_runtime(
            problems,
            "validate missing schema",
            lambda: module.validate(root, None),
            f"schema file not found: {missing}",
        )
        for filename, payload, detail in written:
            path = root / filename
            path.write_text(payload, encoding="utf-8")
            module.SCHEMA_PATH = path
            _expect_runtime(
                problems,
                f"validate {filename}",
                lambda: module.validate(root, None),
                f"{detail}: {path}",
            )
    finally:
        module.SCHEMA_PATH = original


def test_main_reports_a_schema_error_once_on_stderr_with_exit_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _validator()
    path = tmp_path / "semver-caret-schema.json"
    path.write_text(
        json.dumps(
            {
                "properties": {"name": {"pattern": "^[a-z]+$"}},
                "$defs": {"semver": {"pattern": "^1"}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "SCHEMA_PATH", path)
    code = module.main(["--root", str(_tree(tmp_path))])
    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (
        2,
        "",
        f"schema semver pattern is not anchored: {path}\n",
    )


def test_every_runtime_error_branch_holds_under_optimized_python(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert _runtime_error_problems(root) == []
    env = os.environ.copy()
    tests = str(ROOT / "tests")
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = tests if not previous else tests + os.pathsep + previous
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from test_cursor_publish import _runtime_error_problems\n"
        "sys.stdout.write('debug=%s\\n' % __debug__)\n"
        "problems = _runtime_error_problems(Path(sys.argv[1]))\n"
        "if problems:\n"
        "    sys.stderr.write('\\n'.join(problems) + '\\n')\n"
        "    raise SystemExit(1)\n"
    )
    result = subprocess.run(
        [sys.executable, "-O", "-c", code, str(root)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout == "debug=False\n"
    assert result.stderr == ""


def test_an_extra_manifest_key_is_the_schema_message(tmp_path: Path) -> None:
    root = _tree(tmp_path, _manifest(extra=True))
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "code": "schema",
            "subject": "/",
            "message": "Additional properties are not allowed ('extra' was unexpected)",
        }
    ]


def test_a_blank_description_fails_after_the_schema(tmp_path: Path) -> None:
    root = _tree(tmp_path, _manifest(description="  "))
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert json.loads(result.stdout) == [
        {
            "code": "description",
            "subject": "description",
            "message": "description must be a non-empty string",
        }
    ]


def test_a_parent_path_is_rejected(tmp_path: Path) -> None:
    root = _tree(tmp_path, _manifest(skills=["../secret"]))
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "code": "path",
            "subject": "../secret",
            "message": "path must be relative, start with ./, and contain no ..",
        }
    ]


def test_skill_frontmatter_name_must_match_the_folder(tmp_path: Path) -> None:
    root = _tree(tmp_path, _manifest(skills=["./skills/bob-check"]))
    skill = root / "skills" / "bob-check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: Bob_Check\ndescription: used when reviewing\n---\n\n# bob-check\n",
        encoding="utf-8",
    )
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "code": "frontmatter",
            "subject": "./skills/bob-check",
            "message": "name must be bob-check and kebab-case",
        }
    ]


def test_a_logo_left_out_of_head_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    logo = root / "assets" / "logo.svg"
    logo.unlink()
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "bob@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "bob"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-m", "without logo"], cwd=root, check=True, capture_output=True)
    logo.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>\n', encoding="utf-8")
    result = _run("--root", str(root))
    assert result.returncode == 1
    assert json.loads(result.stdout) == [
        {
            "code": "logo",
            "subject": "assets/logo.svg",
            "message": "logo file is not in HEAD",
        }
    ]


def test_publish_workflow_validates_and_does_not_upload() -> None:
    text = (ROOT / ".github" / "workflows" / "publish-plugins.yml").read_text(encoding="utf-8")
    assert "\n  cursor:\n" in text
    assert '- "v*"' in text
    assert "types:\n      - published\n" in text
    assert "dry_run:" in text
    assert "python scripts/validate_cursor_plugin.py" in text
    assert "contents: read" in text
    assert "secrets." not in text
    assert "marketplace/publish" not in text
    assert "jq " not in text
    assert "persist-credentials: false" in text
    loaded = yaml.safe_load(text)
    checkout = loaded["jobs"]["cursor"]["steps"][0]
    assert str(checkout["uses"]).startswith("actions/checkout@")
    assert checkout["with"]["persist-credentials"] is False
