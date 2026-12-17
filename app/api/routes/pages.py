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
        # Phone-side QR connect page (no auth; token proves possession).
        if path.startswith("/remote/connect/"):
            parts = path.strip("/").split("/")
            attempt_id = parts[2] if len(parts) > 2 else ""
            self._send_html(self._remote_connect_page(attempt_id))
            return True
        return False

    def _remote_connect_page(self, attempt_id: str) -> str:
        safe = "".join(ch for ch in str(attempt_id or "") if ch.isalnum() or ch in "-_")[:40]
        # Minimal self-contained page. Token is read from the URL query in JS and
        # never rendered into the HTML. It is sent only to the redeem/status endpoints.
        return f"""<!doctype html>
<html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<link rel='icon' href='data:,'>
<title>Penrose Remote Connect</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#0b1220;color:#e5e7eb;margin:0;padding:24px;}}
.card{{max-width:560px;margin:0 auto;background:#121b2e;border:1px solid #26324a;border-radius:14px;padding:20px;}}
h1{{font-size:20px;margin:0 0 8px;}} p{{color:#b8c3d9;line-height:1.5;}}
button{{background:#1f9d6a;color:#fff;border:0;border-radius:10px;padding:12px 16px;font-size:16px;font-weight:600;cursor:pointer;width:100%;}}
button:disabled{{opacity:.55;cursor:default;}}
.muted{{font-size:13px;color:#93a0b8;}} .status{{margin-top:14px;padding:12px;border-radius:10px;background:#0b1426;border:1px solid #26324a;}}
.ok{{color:#7ee2a8;}} .bad{{color:#fca5a5;}} .warn{{color:#fcd34d;}}
code{{word-break:break-all;}}
</style></head><body>
<div class='card'>
  <h1>Connect this phone to Penrose</h1>
  <p>This confirms a <strong>short-lived, one-time</strong> connection request created by a signed-in technician on the Penrose workstation.</p>
  <p class='muted'>It does <strong>not</strong> bypass Android permissions. To actually mirror/control the device, USB/Wireless debugging must already be authorized and the phone will still show its own system permission prompts (USB debugging / screen capture) when required.</p>
  <p class='muted'>Request: <code id='aid'></code></p>
  <button id='confirmBtn'>Confirm connection request</button>
  <div id='status' class='status'>Waiting for confirmation.</div>
  <div id='details' class='muted' style='margin-top:10px'></div>
</div>
<script>
const attemptId = {safe!r};
document.getElementById('aid').textContent = attemptId || '(missing)';
const params = new URLSearchParams(location.search);
const token = params.get('t') || '';
const statusEl = document.getElementById('status');
const detailsEl = document.getElementById('details');
const btn = document.getElementById('confirmBtn');
function setStatus(msg, cls){{ statusEl.className = 'status ' + (cls||''); statusEl.textContent = msg; }}
function esc(s){{ return String(s??'').replace(/[&<>"']/g, c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c])); }}
async function poll(){{
  if(!attemptId || !token) return;
  try {{
    const r = await fetch(`/api/remote/qr/${{encodeURIComponent(attemptId)}}/public-status?t=${{encodeURIComponent(token)}}`);
    const d = await r.json().catch(()=>({{}}));
    if(!r.ok) {{ setStatus(d.error || 'This QR code is not valid.', 'bad'); btn.disabled = true; return; }}
    render(d);
  }} catch(e) {{ /* network retry */ }}
}}
function render(d){{
  const st = d.state;
  if(st === 'connected') {{
    setStatus('Connected. The workstation session is active.', 'ok');
    detailsEl.innerHTML = `Device: <code>${{esc(d.device_model||'')}} ${{esc(d.device_serial_masked||'')}}</code>`;
    btn.disabled = true; return;
  }}
  if(st === 'waiting_for_device' || st === 'connecting') {{
    setStatus('Confirmed. Waiting for the workstation to detect the authorized device and open the session...', 'warn');
    btn.disabled = true;
  }} else if(st === 'expired') {{ setStatus('This QR code expired. Ask the technician to generate a new one.', 'bad'); btn.disabled = true; }}
  else if(st === 'cancelled') {{ setStatus('This QR code was cancelled. Ask the technician to generate a new one.', 'bad'); btn.disabled = true; }}
  else if(st === 'failed') {{ setStatus('Connection failed: ' + (d.failure_reason || 'unknown error') + '. Ask the technician to try again.', 'bad'); btn.disabled = true; }}
  else if(st === 'pending') {{ setStatus('Ready to confirm. This will only confirm the request; the workstation completes the actual connection.', ''); btn.disabled = false; }}
}}
btn.addEventListener('click', async ()=>{{
  if(!attemptId || !token) {{ setStatus('Missing or invalid QR code. Scan a new QR code from the workstation.', 'bad'); return; }}
  btn.disabled = true; setStatus('Confirming request...', 'warn');
  try {{
    const r = await fetch(`/api/remote/qr/${{encodeURIComponent(attemptId)}}/redeem`, {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{token}})}});
    const d = await r.json().catch(()=>({{}}));
    if(!r.ok) {{ setStatus(d.error || 'Could not confirm this QR code.', 'bad'); btn.disabled = false; return; }}
    render(d);
  }} catch(e) {{ setStatus('Network error while confirming. Check Wi-Fi/network and try again.', 'bad'); btn.disabled = false; }}
}});
if(!token || !attemptId) {{ setStatus('Missing or invalid QR code. Scan a new QR code from the workstation.', 'bad'); btn.disabled = true; }}
poll(); setInterval(poll, 2000);
</script></body></html>"""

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
