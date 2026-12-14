"""Packaging regression tests: runtime assets must ship in the built wheel.

The API serves ``app/api/static/*`` at runtime and the diagnostics engine reads
``app/services/diagnostics/rules.json``. Both were missing from the wheel
because only HTML files were declared as package data, so an installed copy
served a broken ``/ui`` and raised ``FileNotFoundError`` on fault correlation.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"

REQUIRED_ASSETS = {
    "app.api": (
        "static/index.html",
        "static/styles.css",
        "static/app.js",
        "static/dead_phone.html",
        "static/hardware.html",
        "static/remote_workstation.html",
    ),
    "app.services.diagnostics": ("rules.json",),
    "app": (
        "resources/hardware_intelligence/catalogue.json",
        "resources/board_references/registry.json",
    ),
}

WHEEL_MEMBERS = {
    f"{package.replace('.', '/')}/{asset}"
    for package, assets in REQUIRED_ASSETS.items()
    for asset in assets
}

COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "venv",
    "data",
    "build",
    "dist",
    "node_modules",
    "__pycache__",
    "*.egg-info",
    ".pytest_cache",
    ".ruff_cache",
)


def _declared_package_data():
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return config["tool"]["setuptools"]["package-data"]


def test_runtime_assets_exist_and_are_declared_as_package_data():
    declared = _declared_package_data()
    problems = []
    for package, assets in REQUIRED_ASSETS.items():
        source_root = ROOT / package.replace(".", "/")
        patterns = declared.get(package, [])
        for asset in assets:
            if not (source_root / asset).is_file():
                problems.append(f"missing source file: {package}/{asset}")
            if not any(fnmatch.fnmatch(asset, pattern) for pattern in patterns):
                problems.append(
                    f"{package}/{asset} is not matched by package-data {patterns}"
                )
    assert not problems, "\n".join(problems)


@pytest.mark.skipif(
    importlib.util.find_spec("setuptools") is None
    or importlib.util.find_spec("wheel") is None
    or importlib.util.find_spec("pip") is None,
    reason="setuptools, wheel and pip are required to build a wheel offline",
)
def test_built_wheel_contains_runtime_assets(tmp_path):
    project = tmp_path / "project"
    shutil.copytree(ROOT, project, ignore=COPY_IGNORE)
    wheel_dir = tmp_path / "wheel"
    wheel_dir.mkdir()

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            str(project),
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(wheel_dir),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]

    wheels = list(wheel_dir.glob("*.whl"))
    assert len(wheels) == 1, wheels
    with zipfile.ZipFile(wheels[0]) as archive:
        members = set(archive.namelist())

    missing = sorted(WHEEL_MEMBERS - members)
    assert not missing, f"wheel is missing runtime assets: {missing}"
