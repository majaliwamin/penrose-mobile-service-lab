"""Browser pages and static assets served by the local HTTP API."""

from pathlib import Path

from app.api.errors import APIError

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"

# Only these assets are exposed. An allowlist avoids directory traversal and
# accidental publication of data files if the static directory grows.
STATIC_ASSETS = {
    "styles.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "core.js": "text/javascript; charset=utf-8",
    "dashboard.js": "text/javascript; charset=utf-8",
    "connectivity.js": "text/javascript; charset=utf-8",
    "quality.js": "text/javascript; charset=utf-8",
    "security.js": "text/javascript; charset=utf-8",
    "pilot.js": "text/javascript; charset=utf-8",
    "diagnostics.js": "text/javascript; charset=utf-8",
    "repair.js": "text/javascript; charset=utf-8",
    "mirroring.js": "text/javascript; charset=utf-8",
    "intelligence.js": "text/javascript; charset=utf-8",
    "repository.js": "text/javascript; charset=utf-8",
    "maintenance.js": "text/javascript; charset=utf-8",
}

PAGES = {
    "/dead-phone": ("dead_phone.html", "dead-phone laboratory UI"),
    "/hardware": ("hardware.html", "hardware intelligence UI"),
    "/remote-workstation": ("remote_workstation.html", "remote workstation UI"),
    "/find-phone": ("find_phone.html", "Find My Phone recovery UI"),
}


class PageRoutes:
    """Serve HTML pages, split browser assets and remote stream responses."""

    @staticmethod
    def _read_static(name, label):
        try:
            return (STATIC_DIR / name).read_text(encoding="utf-8")
        except OSError as exc:
            raise APIError(500, f"{label} is unavailable") from exc

    def _serve_page(self, method, path):
        if method != "GET":
            return False
        if path == "/ui" or (path == "/" and self._wants_html()):
            self._send_html(self._read_static("index.html", "web UI"))
            return True
        page = PAGES.get(path)
        if page is not None:
            filename, label = page
            self._send_html(self._read_static(filename, label))
            return True
        return False

    def _serve_static_asset(self, path):
        name = path[len("/static/"):]
        content_type = STATIC_ASSETS.get(name)
        if content_type is None:
            raise APIError(404, "static asset not found")
        try:
            body = (STATIC_DIR / name).read_bytes()
        except OSError as exc:
            raise APIError(404, "static asset not found") from exc
        self._send_bytes(200, content_type, body)

    def _serve_remote_stream(self, method, path, query):
        """Dispatch streaming responses that write their own HTTP response."""
        if method != "GET":
            return False
        if path.startswith("/api/remote/sessions/") and path.endswith("/stream"):
            self._remote_websocket(path, query)
            return True
        if path.startswith("/api/remote/evidence/") and path.endswith("/file"):
            self._remote_evidence_file(path, query)
            return True
        return False
