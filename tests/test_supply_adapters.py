import io
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from helpers import git
from bob_quality.adapters.deptry import (
    DeptryViolation,
    parse_deptry_json,
    run_deptry,
)
from bob_quality.adapters.knip import KnipHit, knip_command, parse_knip_report, run_knip
from bob_quality.adapters.manifests import AddedPackage, _git_show, added_packages
from bob_quality.adapters.registries import (
    AdvisoriesFound,
    AdvisoriesUndecided,
    DecidedAdvisory,
    HttpFault,
    HttpOk,
    PackageExists,
    PackageMissing,
    PackageUndecided,
    UndecidedRecord,
    probe_advisories,
    probe_existence,
    probe_existences,
)
from bob_quality.adapters.runner import ProcessExit, ProcessFault
from bob_quality.diff import changed_lines, normalize_include_root
from bob_quality.messages import msg, render
from bob_quality.npm_tools import npm_prefix, pinned_npm_versions
from bob_quality.tools import ToolError

RAW = Path(__file__).parent / "fixtures" / "raw"
VULNS = RAW / "osv"
DEPTRY = (RAW / "deptry.json").read_text()
KNIP = (RAW / "knip.json").read_text()
OSV = (RAW / "osv-batch.json").read_bytes()
_VULN = "https://api.osv.dev/v1/vulns/"


def test_normalize_include_root_keeps_relative_paths_relative() -> None:
    assert normalize_include_root(Path("src/nested/..")) == Path("src")


def test_parse_deptry_json_keeps_every_code_and_a_null_line() -> None:
    assert parse_deptry_json(DEPTRY) == (
        DeptryViolation("DEP001", "requests", "src/app.py", 3),
        DeptryViolation("DEP003", "pkg_resources", "src/app.py", None),
        DeptryViolation("DEP002", "unused", "pyproject.toml", 10),
    )


def test_parse_deptry_json_rejects_a_document_that_is_not_a_list() -> None:
    assert parse_deptry_json('{"violations": []}') is None


def test_run_deptry_returns_exit_1_and_ignores_dep002_not_dep003(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        assert timeout == 30
        if args[-1] == "--version":
            return ProcessExit(0, "deptry 0.25.1\n", "")
        assert args[1:3] == ["-m", "deptry"]
        assert args[3:5] == ["src", "lib"]
        assert args[args.index("--ignore") + 1] == "DEP002,DEP004,DEP005"
        Path(args[args.index("--json-output") + 1]).write_text(DEPTRY)
        return ProcessExit(1, "", "")

    capture = run_deptry(tmp_path, ("src", "lib"), 30, runner)

    assert capture.exit_code == 1
    assert capture.parsed is True
    assert capture.document is not None
    assert capture.document.version == "0.25.1"
    assert capture.document.violations[0] == DeptryViolation("DEP001", "requests", "src/app.py", 3)


def test_run_deptry_keeps_the_exit_when_the_json_does_not_parse(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit | ProcessFault:
        if args[-1] == "--version":
            return ProcessExit(0, "deptry 0.25.1\n", "")
        Path(args[args.index("--json-output") + 1]).write_text("not-json")
        return ProcessExit(1, "", "")

    capture = run_deptry(tmp_path, ("src",), 30, runner)

    assert capture.exit_code == 1
    assert capture.parsed is False
    assert capture.document is None
    assert render(capture.detail, "en") == "deptry did not write parseable JSON"


def test_run_deptry_has_no_exit_when_the_process_times_out(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit | ProcessFault:
        if args[-1] == "--version":
            return ProcessExit(0, "deptry 0.25.1\n", "")
        return ProcessFault(msg("tool.detail", tool="deptry", detail="timed out"))

    capture = run_deptry(tmp_path, ("src",), 30, runner)

    assert capture.exit_code is None
    assert capture.parsed is False
    assert render(capture.detail, "en") == "deptry: timed out"


def test_parse_knip_report_keeps_unlisted_unresolved_and_a_missing_line() -> None:
    document = parse_knip_report(KNIP)

    assert document[0].file == "src/app.ts"
    assert document[0].by_type["unlisted"] == (KnipHit("left-pad", 4),)
    assert document[0].by_type["unresolved"] == (
        KnipHit("missing-pkg", 8),
        KnipHit("./local", 9),
    )
    assert document[0].by_type["dependencies"] == (KnipHit("unused-dep", 1),)
    assert document[0].by_type["duplicates"] == (KnipHit("twin", 2),)
    assert document[1].by_type["unlisted"] == (KnipHit("lodash", None),)


def test_run_knip_returns_exit_1_without_an_include_filter(tmp_path: Path) -> None:
    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        assert "knip" in args
        assert "--include" not in args
        assert "--cache" not in args
        assert args == knip_command(npm_prefix())
        return ProcessExit(1, KNIP, "")

    capture = run_knip(tmp_path, 30, runner, include=("src",), exclude=())

    assert capture.exit_code == 1
    assert capture.parsed is True
    assert capture.document is not None
    assert capture.document.version == pinned_npm_versions()["knip"]
    assert capture.document.files[0].by_type["unlisted"] == (KnipHit("left-pad", 4),)


@pytest.mark.parametrize(
    ("file", "include", "exclude", "expected"),
    [
        ("src/app.ts", (".",), (".",), ()),
        ("linked/app.ts", ("linked",), ("./linked/",), ()),
        ("linked/app.ts", ("linked",), (), ("linked/app.ts",)),
        ("src/app.ts", ("linked",), (), ()),
        ("linked/app.ts", ("src",), (), ()),
        ("src/app.ts", ("linked/..",), (), ("src/app.ts",)),
        ("real/app.ts", ("deep/..",), (), ("real/app.ts",)),
        ("src/app.ts", ("deep/..",), (), ()),
        ("real/alias/app.ts", ("deep/../alias",), (), ("real/alias/app.ts",)),
        ("src/app.ts", ("deep/../alias",), (), ()),
        ("linked/app.ts", ("linked/subdir/..",), (), ("linked/app.ts",)),
        ("src/app.ts", ("linked/subdir/..",), (), ()),
        ("external/app.ts", (".",), (), ()),
        ("src/../linked/app.ts", (".",), (), ()),
        ("", (".",), (), ()),
    ],
)
def test_run_knip_scopes_the_reported_path_without_following_aliases(
    tmp_path: Path,
    file: str,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    expected: tuple[str, ...],
) -> None:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src/app.ts").touch()
    (repo / "src/subdir").mkdir()
    (repo / "linked").symlink_to("src", target_is_directory=True)
    (repo / "real/inner").mkdir(parents=True)
    (repo / "real/app.ts").touch()
    (repo / "real/alias").symlink_to("../src", target_is_directory=True)
    (repo / "deep").symlink_to("real/inner", target_is_directory=True)
    (repo / "external").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "app.ts").touch()
    report = json.dumps({"issues": [{"file": file, "unresolved": [{"name": "left-pad"}]}]})

    def runner(args: list[str], cwd: Path, timeout: int) -> ProcessExit:
        return ProcessExit(1, report, "")

    capture = run_knip(repo, 30, runner, include=include, exclude=exclude)

    assert capture.exit_code == 1
    assert capture.document is not None
    assert tuple(item.file for item in capture.document.files) == expected


def test_probe_existence_reads_404_200_and_an_undecided_status() -> None:
    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk:
        assert method == "GET"
        assert body is None
        assert timeout == 30
        if url == "https://pypi.org/pypi/cool-pkg/json":
            return HttpOk(404, b"missing")
        if url == "https://registry.npmjs.org/@scope%2Fleft-pad":
            return HttpOk(200, b'{"name":"@scope/left-pad"}')
        if url == "https://pypi.org/pypi/requests/json":
            return HttpOk(200, b'{"info":{"name":"requests"}}')
        return HttpOk(500, b"{}")

    missing = probe_existence(AddedPackage("pypi", "Cool_Pkg", None, "pyproject.toml", 4), 30, transport)
    scoped = probe_existence(AddedPackage("npm", "@scope/left-pad", "1.2.3", "package.json", 2), 30, transport)
    present = probe_existence(AddedPackage("pypi", "requests", "2.32.3", "pyproject.toml", 5), 30, transport)
    other = probe_existence(AddedPackage("npm", "odd", None, "package.json", 3), 30, transport)

    assert missing == PackageMissing()
    assert scoped == PackageExists()
    assert present == PackageExists()
    assert other == PackageUndecided("undecided")


def test_default_transport_maps_http_timeout_and_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: int) -> object:
        seen.append(request)
        assert timeout == 9
        if request.full_url.endswith("/left-pad"):
            return _Body(200, b'{"name":"left-pad"}')
        if request.full_url.endswith("/missing/json"):
            raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, io.BytesIO(b"no"))
        if request.full_url.endswith("/slow"):
            raise TimeoutError("timed out")
        if request.full_url.endswith("/ghost"):
            raise urllib.error.URLError(socket.gaierror(8, "dns"))
        if request.data is not None:
            assert request.get_header("Content-type") == "application/json"
            return _Body(200, b'{"results":[{"vulns":[]}]}')
        raise urllib.error.URLError(OSError("reset"))

    monkeypatch.setattr("bob_quality.adapters.registries.urllib.request.urlopen", urlopen)

    assert probe_existence(AddedPackage("npm", "left-pad", None, "package.json", 1), 9) == PackageExists()
    assert probe_existence(AddedPackage("pypi", "missing", None, "pyproject.toml", 2), 9) == PackageMissing()
    assert probe_existence(AddedPackage("npm", "slow", None, "package.json", 3), 9) == PackageUndecided("timeout")
    assert probe_existence(AddedPackage("npm", "ghost", None, "package.json", 4), 9) == PackageUndecided("dns")
    assert probe_existence(AddedPackage("npm", "reset", None, "package.json", 5), 9) == PackageUndecided("undecided")
    assert probe_advisories((AddedPackage("npm", "left-pad", "1.2.3", "package.json", 1),), 9) == (
        AdvisoriesFound(()),
    )
    assert seen[-1].data is not None


class _Body:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Body":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


def test_probe_existence_keeps_timeout_and_dns_as_undecided() -> None:
    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpFault:
        if "slow" in url:
            return HttpFault("timeout")
        return HttpFault("dns")

    assert probe_existence(AddedPackage("npm", "slow", None, "package.json", 1), 30, transport) == (
        PackageUndecided("timeout")
    )
    assert probe_existence(AddedPackage("npm", "ghost", None, "package.json", 1), 30, transport) == (
        PackageUndecided("dns")
    )


def test_probe_advisories_posts_one_batch_per_index_and_skips_an_unpinned_name() -> None:
    calls: list[tuple[str, str, int, object]] = []

    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk:
        if method == "GET":
            assert body is None
            calls.append((method, url, timeout, None))
            name = url.removeprefix(_VULN)
            return HttpOk(200, (VULNS / f"{name}.json").read_bytes())
        assert body is not None
        payload = json.loads(body)
        calls.append((method, url, timeout, payload))
        ecosystem = payload["queries"][0]["package"]["ecosystem"]
        if ecosystem == "PyPI":
            return HttpOk(200, OSV)
        return HttpOk(200, b'{"results":[{"vulns":[]}]}')

    packages = (
        AddedPackage("pypi", "requests", "2.32.3", "pyproject.toml", 4),
        AddedPackage("pypi", "flask", "3.0.0", "pyproject.toml", 5),
        AddedPackage("pypi", "bare", None, "pyproject.toml", 6),
        AddedPackage("npm", "left-pad", "1.2.3", "package.json", 8),
    )

    probes = probe_advisories(packages, 30, transport)

    assert [call for call in calls if call[0] == "POST"] == [
        (
            "POST",
            "https://api.osv.dev/v1/querybatch",
            30,
            {
                "queries": [
                    {"package": {"name": "requests", "ecosystem": "PyPI"}, "version": "2.32.3"},
                    {"package": {"name": "flask", "ecosystem": "PyPI"}, "version": "3.0.0"},
                ]
            },
        ),
        (
            "POST",
            "https://api.osv.dev/v1/querybatch",
            30,
            {
                "queries": [
                    {"package": {"name": "left-pad", "ecosystem": "npm"}, "version": "1.2.3"},
                ]
            },
        ),
    ]
    assert sorted(call for call in calls if call[0] == "GET") == sorted(
        [
            ("GET", f"{_VULN}CVE-2024-0001", 30, None),
            ("GET", f"{_VULN}GHSA-aaaa-bbbb-cccc", 30, None),
            ("GET", f"{_VULN}PYSEC-1", 30, None),
            ("GET", f"{_VULN}GHSA-0000-0000-0000", 30, None),
        ]
    )
    assert probes[0] == AdvisoriesFound(
        (
            DecidedAdvisory("GHSA-1111-2222-3333", "CRITICAL"),
            DecidedAdvisory("GHSA-aaaa-bbbb-cccc", "MODERATE"),
            DecidedAdvisory("PYSEC-1", "HIGH"),
            UndecidedRecord("no_severity", "GHSA-0000-0000-0000"),
        )
    )
    assert probes[1] == AdvisoriesFound(())
    assert probes[2] == AdvisoriesUndecided("undecided")
    assert probes[3] == AdvisoriesFound(())


def test_probe_advisories_fetches_a_shared_advisory_once_and_keeps_the_order() -> None:
    gets: list[str] = []
    documents = {
        "GHSA-crit-0000-0001": (VULNS / "GHSA-crit-0000-0001.json").read_bytes(),
        "GHSA-0000-0000-0000": (VULNS / "GHSA-0000-0000-0000.json").read_bytes(),
    }

    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk:
        if method == "GET":
            gets.append(url.removeprefix(_VULN))
            return HttpOk(200, documents[url.removeprefix(_VULN)])
        shared = {"id": "GHSA-crit-0000-0001", "modified": "2024-06-01T00:00:00Z"}
        other = {"id": "GHSA-0000-0000-0000", "modified": "2024-01-04T00:00:00Z"}
        count = len(json.loads(body or b"{}")["queries"])
        results = [{"vulns": [shared, other]}, {"vulns": [other, shared]}][:count]
        return HttpOk(200, json.dumps({"results": results}).encode())

    packages = (
        AddedPackage("npm", "left", "1.0.0", "package.json", 2),
        AddedPackage("npm", "right", "2.0.0", "package.json", 3),
        AddedPackage("pypi", "flask", "3.0.0", "pyproject.toml", 4),
    )

    assert probe_advisories(packages, 30, transport) == (
        AdvisoriesFound(
            (
                DecidedAdvisory("GHSA-crit-0000-0001", "CRITICAL"),
                UndecidedRecord("no_severity", "GHSA-0000-0000-0000"),
            )
        ),
        AdvisoriesFound(
            (
                UndecidedRecord("no_severity", "GHSA-0000-0000-0000"),
                DecidedAdvisory("GHSA-crit-0000-0001", "CRITICAL"),
            )
        ),
        AdvisoriesFound(
            (
                DecidedAdvisory("GHSA-crit-0000-0001", "CRITICAL"),
                UndecidedRecord("no_severity", "GHSA-0000-0000-0000"),
            )
        ),
    )
    assert sorted(gets) == ["GHSA-0000-0000-0000", "GHSA-crit-0000-0001"]


def test_probe_existences_keeps_the_package_order() -> None:
    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk | HttpFault:
        assert (method, body, timeout) == ("GET", None, 7)
        if url.endswith("/ghost"):
            return HttpOk(404, b"")
        if url.endswith("/slow"):
            return HttpFault("timeout")
        return HttpOk(200, b'{"name":"left-pad"}')

    packages = (
        AddedPackage("npm", "ghost", None, "package.json", 1),
        AddedPackage("npm", "left-pad", None, "package.json", 2),
        AddedPackage("npm", "slow", None, "package.json", 3),
    )

    assert probe_existences(packages, 7, transport) == (
        PackageMissing(),
        PackageExists(),
        PackageUndecided("timeout"),
    )
    assert probe_existences((), 7, transport) == ()


def test_probe_advisories_leaves_the_id_undecided_when_the_vuln_document_fails() -> None:
    answers: dict[str, HttpOk | HttpFault] = {
        "GHSA-fail-0000-0001": HttpFault("timeout"),
        "GHSA-fail-0000-0002": HttpFault("dns"),
        "GHSA-fail-0000-0003": HttpOk(500, b"no"),
        "GHSA-fail-0000-0004": HttpOk(200, b"not-json"),
        "GHSA-fail-0000-0005": HttpOk(200, b"[]"),
        "GHSA-fail-0000-0006": HttpOk(200, b"{}"),
    }

    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk | HttpFault:
        assert timeout == 11
        if method == "POST":
            payload = {
                "results": [
                    {"vulns": [{"id": name, "modified": "2024-01-01T00:00:00Z"}]}
                    for name in answers
                ]
            }
            return HttpOk(200, json.dumps(payload).encode())
        return answers[url.removeprefix(_VULN)]

    packages = tuple(
        AddedPackage("pypi", f"pkg-{index}", "1.0.0", "pyproject.toml", 4 + index)
        for index, _name in enumerate(answers)
    )

    assert probe_advisories(packages, 11, transport) == (
        AdvisoriesFound((UndecidedRecord("timeout", "GHSA-fail-0000-0001"),)),
        AdvisoriesFound((UndecidedRecord("dns", "GHSA-fail-0000-0002"),)),
        AdvisoriesFound((UndecidedRecord("undecided", "GHSA-fail-0000-0003"),)),
        AdvisoriesFound((UndecidedRecord("undecided", "GHSA-fail-0000-0004"),)),
        AdvisoriesFound((UndecidedRecord("undecided", "GHSA-fail-0000-0005"),)),
        AdvisoriesFound((UndecidedRecord("undecided", "GHSA-fail-0000-0006"),)),
    )


def test_probe_advisories_keeps_the_batch_id_when_the_alias_has_no_severity() -> None:
    documents = {
        "GHSA-crit-0000-0001": (VULNS / "GHSA-crit-0000-0001.json").read_bytes(),
        "PYSEC-9": json.dumps(
            {"id": "PYSEC-9", "modified": "2024-06-02T00:00:00Z", "aliases": ["GHSA-crit-0000-0001"]}
        ).encode(),
    }

    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk:
        assert timeout == 30
        if method == "GET":
            return HttpOk(200, documents[url.removeprefix(_VULN)])
        payload = {
            "results": [
                {
                    "vulns": [
                        {"id": "GHSA-crit-0000-0001", "modified": "2024-06-01T00:00:00Z"},
                        {"id": "PYSEC-9", "modified": "2024-06-02T00:00:00Z"},
                    ]
                }
            ]
        }
        return HttpOk(200, json.dumps(payload).encode())

    probes = probe_advisories(
        (AddedPackage("pypi", "left", "1.0.0", "pyproject.toml", 4),), 30, transport
    )

    assert probes == (
        AdvisoriesFound(
            (
                DecidedAdvisory("GHSA-crit-0000-0001", "CRITICAL"),
                UndecidedRecord("no_severity", "PYSEC-9"),
            )
        ),
    )


def test_probe_advisories_marks_the_whole_batch_when_the_body_is_not_aligned() -> None:
    def transport(method: str, url: str, body: bytes | None, timeout: int) -> HttpOk | HttpFault:
        if body is not None and b"flask" in body:
            return HttpFault("timeout")
        return HttpOk(200, b'{"results":[]}')

    packages = (
        AddedPackage("pypi", "requests", "2.32.3", "pyproject.toml", 4),
        AddedPackage("npm", "flask", "3.0.0", "package.json", 5),
    )

    assert probe_advisories(packages, 12, transport) == (
        AdvisoriesUndecided("undecided"),
        AdvisoriesUndecided("timeout"),
    )


def test_git_show_reads_an_option_like_base_as_a_revision(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "pyproject.toml").write_text(_PYPROJECT_BASE)
    _commit(repo, "base")

    with pytest.raises(ToolError):
        _git_show(repo, "--output=../escaped", "pyproject.toml")
    assert list(tmp_path.glob("escaped*")) == []


def test_added_packages_keeps_a_new_root_pin_and_ignores_a_version_bump(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "pyproject.toml").write_text(_PYPROJECT_BASE)
    (repo / "requirements.txt").write_text("legacy==1.0.0\n")
    _commit(repo, "base")
    git(repo, "checkout", "-b", "head")
    (repo / "pyproject.toml").write_text(_PYPROJECT_HEAD)
    (repo / "requirements.txt").write_text("legacy==2.0.0\nflask>=2\n")
    (repo / "poetry.lock").write_text('[[package]]\nname = "flask"\nversion = "3.0.1"\n')
    _commit(repo, "head")

    found = added_packages(repo, "main", changed_lines(repo, "main"), "pypi", ("src",), ("vendor",))

    assert found == (
        AddedPackage("pypi", "requests", "2.32.3", "pyproject.toml", 4),
        AddedPackage("pypi", "cool-pkg", None, "pyproject.toml", 6),
        AddedPackage("pypi", "pinned", "1.2.3", "pyproject.toml", 19),
        AddedPackage("pypi", "bare", None, "pyproject.toml", 20),
        AddedPackage("pypi", "flask", "3.0.1", "requirements.txt", 2),
    )


def test_added_packages_counts_every_name_in_a_manifest_the_base_does_not_have(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    (repo / "README.md").write_text("base\n")
    _commit(repo, "base")
    git(repo, "checkout", "-b", "head")
    (repo / "requirements.txt").write_text("added==1.2.3\n")
    _commit(repo, "head")

    found = added_packages(repo, "main", changed_lines(repo, "main"), "pypi", ("src",), ())

    assert found == (AddedPackage("pypi", "added", "1.2.3", "requirements.txt", 1),)


def test_added_packages_reads_npm_locks_and_skips_an_excluded_manifest(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "package.json").write_text("{}\n")
    _commit(repo, "base")
    git(repo, "checkout", "-b", "head")
    (repo / "package.json").write_text(_PACKAGE_HEAD)
    (repo / "package-lock.json").write_text(_LOCK)
    vendor = repo / "vendor"
    vendor.mkdir()
    (vendor / "package.json").write_text('{"dependencies":{"secret":"1.0.0"}}\n')
    _commit(repo, "head")

    found = added_packages(
        repo, "main", changed_lines(repo, "main"), "npm", (".",), ("vendor",)
    )

    assert found == (
        AddedPackage("npm", "left-pad", "1.2.3", "package.json", 3),
        AddedPackage("npm", "@scope/pkg", "1.2.3", "package.json", 6),
        AddedPackage("npm", "ranged", "4.5.6", "package.json", 7),
    )


_PYPROJECT_BASE = """\
[project]
name = "demo"
dependencies = [
  "Flask==1.0.0",
]

[project.optional-dependencies]
dev = [
  "pytest==8.0.0",
]

[tool.poetry.dependencies]
python = "^3.10"
rich = "12.0.0"
"""

_PYPROJECT_HEAD = """\
[project]
name = "demo"
dependencies = [
  "requests==2.32.3",
  "Flask==2.0.0",
  "Cool_Pkg",
  "local @ git+https://example.com/local.git",
]

[project.optional-dependencies]
dev = [
  "pytest==9.1.1",
]

[tool.poetry.dependencies]
python = "^3.10"
rich = "13.0.0"
skipped = { path = "../skipped" }
pinned = { version = "1.2.3" }
bare = { extras = ["docs"] }
"""

_PACKAGE_HEAD = """\
{
  "dependencies": {
    "left-pad": "1.2.3"
  },
  "devDependencies": {
    "@scope/pkg": "1.2.3",
    "ranged": "^4.0.0"
  },
  "optionalDependencies": {
    "local": "file:../local"
  }
}
"""

_LOCK = """\
{
  "packages": {
    "node_modules/ranged": {"version": "4.5.6"},
    "node_modules/left-pad": {"version": "9.9.9"}
  }
}
"""


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "bob-test@example.com")
    git(repo, "config", "user.name", "bob-test")
    return repo


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", ".")
    git(repo, "commit", "-m", message)
