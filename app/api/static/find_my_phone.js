import { $, api } from "./core.js";

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function createFindMyPhone() {
  const output = $("#fmp-devices");
  const registerButton = $("#fmp-register");
  const registerStatus = $("#fmp-register-status");

  async function refresh() {
    if (!output) return;
    output.textContent = "Loading registered phones…";
    try {
      const result = await api("/api/find-my-phone/devices");
      output.replaceChildren();
      if (!result.devices?.length) {
        output.append(make("p", "No phones registered yet. Register a phone you own to begin pairing.", "muted"));
        return;
      }
      result.devices.forEach((device) => {
        const card = make("article", undefined, "panel");
        card.style.marginBottom = "10px";
        const heading = make("div", undefined, "filters");
        heading.style.justifyContent = "space-between";
        heading.append(make("strong", device.label));
        heading.append(make("span", String(device.status || "unknown").replaceAll("_", " "), "status-pill"));
        card.append(heading);
        card.append(make("p", [device.manufacturer, device.model].filter(Boolean).join(" ") || "Android device", "muted"));

        if (device.last_location) {
          const location = device.last_location;
          const lat = Number(location.latitude), lon = Number(location.longitude);
          if (Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) {
            card.append(make("p", "Last location: " + lat.toFixed(6) + ", " + lon.toFixed(6) + " · accuracy " + (location.accuracy_metres ?? "unknown") + " m"));
            const map = make("a", "Open last location in OpenStreetMap");
            map.href = "https://www.openstreetmap.org/?mlat=" + lat + "&mlon=" + lon + "#map=16/" + lat + "/" + lon;
            map.target = "_blank";
            map.rel = "noopener noreferrer";
            card.append(map);
          }
          card.append(make("p", "Location recorded: " + new Date(location.recorded_at * 1000).toLocaleString(), "muted"));
        } else {
          card.append(make("p", "No location received yet."));
        }
        const seen = device.last_seen_at ? new Date(device.last_seen_at * 1000).toLocaleString() : "Never";
        card.append(make("p", "Last contact: " + seen + " · Android location permission: " + (device.location_permission ? "Granted" : "Not confirmed"), "muted"));
        const actions = make("div", undefined, "actions");
        const remove = make("button", "Remove device and revoke pairing", "danger secondary");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!window.confirm("Remove " + device.label + " and revoke its Penrose pairing?")) return;
          remove.disabled = true;
          try {
            await api("/api/find-my-phone/devices/" + encodeURIComponent(device.device_id) + "/remove", {
              method: "POST", body: JSON.stringify({}),
            });
            await refresh();
          } catch (error) {
            remove.disabled = false;
            registerStatus.textContent = error.message;
          }
        });
        actions.append(remove);
        card.append(actions);
        output.append(card);
      });
    } catch (error) {
      output.textContent = error.message;
    }
  }

  async function register() {
    registerButton.disabled = true;
    registerStatus.textContent = "Registering device…";
    try {
      const result = await api("/api/find-my-phone/devices", {
        method: "POST",
        body: JSON.stringify({
          label: $("#fmp-label").value.trim(),
          manufacturer: $("#fmp-manufacturer").value.trim(),
          model: $("#fmp-model").value.trim(),
        }),
      });
      registerStatus.replaceChildren();
      registerStatus.append(make("strong", "Device registered. One-time pairing code: "));
      const code = make("strong", result.pairing_code);
      code.style.fontSize = "22px";
      code.style.letterSpacing = "3px";
      registerStatus.append(code);
      registerStatus.append(make("p", result.pairing_instructions));
      registerStatus.append(make("p", "Code expires at " + new Date(result.pairing_expires_at * 1000).toLocaleTimeString() + "."));
      registerStatus.append(make("p", "Enter the code in Penrose Find My Phone on the Android agent. Then approve Android location permission on the phone."));
      await refresh();
    } catch (error) {
      registerStatus.textContent = error.message;
    } finally {
      registerButton.disabled = false;
    }
  }

  registerButton?.addEventListener("click", () => register());
  $("#fmp-refresh")?.addEventListener("click", () => refresh());
  return { refresh };
}
