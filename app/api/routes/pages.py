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
    "find_my_phone.js": "text/javascript; charset=utf-8",
}

PAGES = {
    "/dead-phone": ("dead_phone.html", "dead-phone laboratory UI"),
    "/hardware": ("hardware.html", "hardware intelligence UI"),
    "/remote-workstation": ("remote_workstation.html", "remote workstation UI"),
    "/mobile-connect": ("mobile_connect.html", "browser-based mobile pairing"),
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
        if path == "/favicon.ico":
            # A small inline SVG avoids a missing-file request and keeps the
            # application icon available without exposing arbitrary static paths.
            icon = (
                b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
                b'<rect width="64" height="64" rx="13" fill="#17212b"/>'
                b'<path d="M17 12h19c10 0 16 6 16 15S46 43 36 43H28v9H17z" '
                b'fill="#42d6c5"/>'
                b'<path d="M28 22v11h8c4 0 6-2 6-6s-2-5-6-5z" fill="#17212b"/>'
                b'</svg>'
            )
            self._send_bytes(200, "image/svg+xml; charset=utf-8", icon)
            return True
        if path == "/ui" or (path == "/" and self._wants_html()):
            self._send_html(self._read_static("index.html", "web UI"))
            return True
        if path == "/remote-workstation/penrose-agent.apk":
            self._serve_agent_apk()
            return True
        page = PAGES.get(path)
        if page is not None:
            filename, label = page
            self._send_html(self._read_static(filename, label))
            return True
        return False

    def _serve_agent_apk(self):
        """Offer the built Android agent APK to a phone on the same network."""
        config = getattr(getattr(self, "remote", None), "config", None)
        if config is None or not getattr(config, "feature_available", False):
            raise APIError(404, "agent APK is unavailable")
        apk = getattr(config, "apk_path", None)
        if apk is None or not apk.is_file():
            raise APIError(404, "the agent APK is not built")
        try:
            body = apk.read_bytes()
        except OSError as exc:
            raise APIError(404, "the agent APK is unavailable") from exc
        self._send_bytes(200, "application/vnd.android.package-archive", body)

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
        if method != "GET" or getattr(self, "_head_only", False):
            return False
        if path.startswith("/api/remote/sessions/") and path.endswith("/stream"):
            self._remote_websocket(path, query)
            return True
        if path.startswith("/api/remote/evidence/") and path.endswith("/file"):
            self._remote_evidence_file(path, query)
            return True
        return False
