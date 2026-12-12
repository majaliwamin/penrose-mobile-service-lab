"""Enforce the documented modular-monolith dependency boundaries."""

import ast
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

FORBIDDEN = {
    "app/core": ("app.services", "app.api", "app.ui"),
    "app/models": ("app.services", "app.api", "app.ui"),
    "app/services": ("app.api", "app.ui"),
    "app/engines": ("app.api", "app.ui"),
    "app/api": ("app.ui",),
    "app/ui": ("app.api",),
}


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_python_layer_import_boundaries():
    violations = []
    for layer, forbidden_prefixes in FORBIDDEN.items():
        directory = ROOT / layer
        if not directory.exists():
            continue
        for path in directory.rglob("*.py"):
            for imported in _imports(path):
                for prefix in forbidden_prefixes:
                    if imported == prefix or imported.startswith(prefix + "."):
                        violations.append(
                            f"{path.relative_to(ROOT)} imports forbidden {imported}"
                        )
    assert not violations, "\\n".join(violations)


def test_api_handler_is_separate_from_server_composition():
    server = (APP / "api" / "server.py").read_text(encoding="utf-8")
    application = (APP / "api" / "application.py").read_text(encoding="utf-8")
    handler = (APP / "api" / "handler.py").read_text(encoding="utf-8")
    assert "from app.api.application import FirmwareAPIServer, build_server" in server
    assert "from app.api.handler import FirmwareAPIHandler" in application
    assert "class FirmwareAPIServer" in application
    assert "class FirmwareAPIHandler" in handler
    assert "app.api.server" not in handler


def test_browser_shared_core_is_an_es_module():
    core = (APP / "api" / "static" / "core.js").read_text(encoding="utf-8")
    entry = (APP / "api" / "static" / "app.js").read_text(encoding="utf-8")
    assert "export { $, state, sessionToken, setSessionToken, pretty, api };" in core
    assert 'from "./core.js"' in entry
    assert 'from "./dashboard.js"' in entry
    assert 'from "./connectivity.js"' in entry
    assert 'from "./quality.js"' in entry
    assert 'from "./security.js"' in entry
    assert 'from "./pilot.js"' in entry
    assert 'from "./diagnostics.js"' in entry
    assert 'from "./repair.js"' in entry
    assert 'from "./mirroring.js"' in entry
    assert 'from "./intelligence.js"' in entry
    assert 'from "./repository.js"' in entry
    assert 'from "./maintenance.js"' in entry
    maintenance = (APP / "api" / "static" / "maintenance.js").read_text(encoding="utf-8")
    assert "export function createMaintenance" in maintenance
    repository = (APP / "api" / "static" / "repository.js").read_text(encoding="utf-8")
    assert "export function createRepository" in repository
    intelligence = (APP / "api" / "static" / "intelligence.js").read_text(encoding="utf-8")
    assert "export function createIntelligence" in intelligence
    mirroring = (APP / "api" / "static" / "mirroring.js").read_text(encoding="utf-8")
    assert "export function createMirroring" in mirroring
    repair = (APP / "api" / "static" / "repair.js").read_text(encoding="utf-8")
    assert "export function createRepair" in repair
    diagnostics = (APP / "api" / "static" / "diagnostics.js").read_text(encoding="utf-8")
    assert "export function createDiagnostics" in diagnostics
    pilot = (APP / "api" / "static" / "pilot.js").read_text(encoding="utf-8")
    assert "export function createPilot" in pilot
    security = (APP / "api" / "static" / "security.js").read_text(encoding="utf-8")
    assert "export function createSecurity" in security
    quality = (APP / "api" / "static" / "quality.js").read_text(encoding="utf-8")
    assert "export function createQuality" in quality
    connectivity = (APP / "api" / "static" / "connectivity.js").read_text(encoding="utf-8")
    assert "export function createConnectivity" in connectivity
    dashboard = (APP / "api" / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "export function createDashboard" in dashboard


def test_browser_assets_are_allowlisted_and_packaged():
    pages = (APP / "api" / "routes" / "pages.py").read_text(encoding="utf-8")
    assert '"core.js": "text/javascript; charset=utf-8"' in pages
    assert '"dashboard.js": "text/javascript; charset=utf-8"' in pages
    assert '"connectivity.js": "text/javascript; charset=utf-8"' in pages
    assert '"quality.js": "text/javascript; charset=utf-8"' in pages
    assert '"security.js": "text/javascript; charset=utf-8"' in pages
    assert '"pilot.js": "text/javascript; charset=utf-8"' in pages
    assert '"diagnostics.js": "text/javascript; charset=utf-8"' in pages
    assert '"repair.js": "text/javascript; charset=utf-8"' in pages
    assert '"mirroring.js": "text/javascript; charset=utf-8"' in pages
    assert '"intelligence.js": "text/javascript; charset=utf-8"' in pages
    assert '"repository.js": "text/javascript; charset=utf-8"' in pages
    assert '"maintenance.js": "text/javascript; charset=utf-8"' in pages
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = project["tool"]["setuptools"]["package-data"]["app.api"]
    assert "static/*.html" in package_data
    assert "static/*.css" in package_data
    assert "static/*.js" in package_data
