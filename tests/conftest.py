"""O fixture Python tem os próprios testes; a suíte do plugin não os coleta."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

collect_ignore = ["fixtures"]

# `coverage run` não mede o subprocesso da CLI. O rc fica em BOB_COVERAGE_RC.
_coverage_rc = os.environ.get("BOB_COVERAGE_RC")
if _coverage_rc:
    os.environ["COVERAGE_PROCESS_START"] = _coverage_rc


@pytest.fixture(scope="session")
def wheel_build_enabled() -> None:
    if os.environ.get("MUTANT_UNDER_TEST") or os.environ.get("BOB_SKIP_MUTMUT_DOGFOOD"):
        pytest.skip("o build do wheel não participa da execução do mutmut")
    if os.environ.get("BOB_COVERAGE_RC"):
        pytest.skip("o build do wheel leva minutos sob o coverage do gate CRAP")


@pytest.fixture(scope="session")
def bob_wheel(tmp_path_factory: pytest.TempPathFactory, wheel_build_enabled: None) -> Path:
    dist = tmp_path_factory.mktemp("bob-dist")
    build = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    [wheel] = dist.glob("*.whl")
    return wheel
