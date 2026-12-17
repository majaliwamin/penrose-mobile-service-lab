import { $, api, pretty } from "./core.js";

function escapeText(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
}

export function createFindMyPhone() {
  async function refresh() {
    const output = $("#fmp-devices");
    if (!output) return;
    output.textContent = "Loading registered phones…";
    try {
      const result = await api("/api/find-my-phone/devices");
      if (!result.devices.length) {
        output.innerHTML = '<p class="muted">No phones registered yet. Register a phone you own to begin pairing.</p>';
        return;
      }
      output.innerHTML = result.devices.map((device) => {
        const location = device.last_location
          ? `Last location: ${device.last_location.latitude.toFixed(6)}, ${device.last_location.longitude.toFixed(6)} · accuracy ${device.last_location.accuracy_metres ?? "unknown"} m`
          : "No location received yet.";
        const seen = device.last_seen_at
          ? new Date(device.last_seen_at * 1000).toLocaleString()
          : "Never";
        return `<article class="panel" style="margin-bottom:10px">
          <div class="filters" style="justify-content:space-between">
            <strong>${escapeText(device.label)}</strong>
            <span class="status-pill">${escapeText(device.status.replaceAll("_", " "))}</span>
          </div>
          <p class="muted">${escapeText([device.manufacturer, device.model].filter(Boolean).join(" ") || "Android device")}</p>
          <p>${escapeText(location)}</p>
          <p class="muted">Last contact: ${escapeText(seen)} · Location permission: ${device.location_permission ? "Granted" : "Not confirmed"}</p>
        </article>`;
      }).join("");
    } catch (error) {
      output.textContent = error.message;
    }
  }

  async function register() {
    const button = $("#fmp-register");
    const status = $("#fmp-register-status");
    button.disabled = true;
    status.textContent = "Registering device…";
    try {
      const result = await api("/api/find-my-phone/devices", {
        method: "POST",
        body: JSON.stringify({
          label: $("#fmp-label").value.trim(),
          manufacturer: $("#fmp-manufacturer").value.trim(),
          model: $("#fmp-model").value.trim(),
        }),
      });
      status.innerHTML = `<strong>Device registered.</strong><br>Pairing code: <strong style="font-size:22px;letter-spacing:3px">${escapeText(result.pairing_code)}</strong><br>${escapeText(result.pairing_instructions)}<br>Expires: ${new Date(result.pairing_expires_at * 1000).toLocaleTimeString()}.`;
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  $("#fmp-register").addEventListener("click", () => register());
  $("#fmp-refresh").addEventListener("click", () => refresh());
  return { refresh };
}
