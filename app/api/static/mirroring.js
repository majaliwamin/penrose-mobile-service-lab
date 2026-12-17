import { $, api, sessionToken } from "./core.js";

export function createMirroring() {
  const mirrorState = { timer: null, serial: "", url: "", busy: false, press: null, controlEnabled: false };
  const MIRROR_KEYS = [
    ["back", "Back"], ["home", "Home"], ["recents", "Recents"],
    ["enter", "Enter"], ["delete", "Delete"], ["tab", "Tab"],
    ["menu", "Menu"], ["notifications", "Notifications"],
    ["volume_up", "Vol +"], ["volume_down", "Vol -"],
    ["power", "Power"], ["wakeup", "Wake"],
  ];
    function mirrorStatus(text, isError) {
      const element = $("#mirror-status");
      element.textContent = text;
      element.classList.toggle("dash-error", Boolean(isError));
    }

    function mirrorLog(text) {
      $("#mirror-log").textContent = text;
    }

    async function mirrorLoadDevices() {
      const data = await api("/api/mirror");
      const select = $("#mirror-device");
      const current = mirrorState.serial || select.value;
      select.replaceChildren(new Option("No device detected", ""));
      (data.devices || []).forEach((device) => {
        select.appendChild(new Option(`${device.serial_masked} — ${device.model}`, device.serial));
      });
      select.value = (data.devices || []).some((device) => device.serial === current) ? current : "";
      if (!data.available) {
        mirrorStatus(data.error || "ADB is not available.", true);
      } else {
        mirrorStatus(`${(data.devices || []).length} device(s) ready for mirroring.`, false);
      }
      return data;
    }

    async function mirrorFrame() {
      if (!mirrorState.serial || mirrorState.busy) return;
      mirrorState.busy = true;
      try {
        const token = sessionToken();
        const response = await fetch(`/api/mirror/frame?serial=${encodeURIComponent(mirrorState.serial)}`, {
          headers: token ? { "X-Session-Token": token } : {},
        });
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.error || `HTTP ${response.status}`);
        }
        const url = URL.createObjectURL(await response.blob());
        if (mirrorState.url) URL.revokeObjectURL(mirrorState.url);
        mirrorState.url = url;
        $("#mirror-screen").src = url;
        $("#mirror-screen").hidden = false;
        $("#mirror-placeholder").hidden = true;
      } catch (error) {
        mirrorStatus(`Mirroring stopped: ${error.message}`, true);
        mirrorStop();
      } finally {
        mirrorState.busy = false;
      }
    }

    function mirrorStart() {
      const serial = $("#mirror-device").value;
      if (!serial) {
        mirrorStatus("Select a device first.", true);
        return;
      }
      mirrorStop();
      mirrorState.serial = serial;
      $("#mirror-start").disabled = true;
      $("#mirror-stop").disabled = false;
      mirrorStatus("View-only mirroring active. The screen refreshes approximately once per second.", false);
      mirrorFrame();
      mirrorState.timer = setInterval(mirrorFrame, 1100);
    }

    function mirrorStop() {
      const activeSerial = mirrorState.serial;
      const wasControlEnabled = mirrorState.controlEnabled;
      if (activeSerial && wasControlEnabled) {
        api("/api/mirror/control", {
          method: "POST",
          body: JSON.stringify({ serial: activeSerial, enabled: false }),
        }).catch(() => {});
      }
      if (mirrorState.timer) clearInterval(mirrorState.timer);
      mirrorState.timer = null;
      mirrorState.serial = "";
      mirrorState.press = null;
      mirrorState.controlEnabled = false;
      const control = $("#mirror-control-enable");
      if (control) control.checked = false;
      mirrorSetControlState();
      $("#mirror-start").disabled = false;
      $("#mirror-stop").disabled = true;
      if (mirrorState.url) {
        URL.revokeObjectURL(mirrorState.url);
        mirrorState.url = "";
      }
      const image = $("#mirror-screen");
      image.removeAttribute("src");
      image.hidden = true;
      $("#mirror-placeholder").hidden = false;
    }

    function mirrorPoint(event) {
      const image = $("#mirror-screen");
      const rect = image.getBoundingClientRect();
      if (!rect.width || !rect.height || !image.naturalWidth) return null;
      const x = Math.round(((event.clientX - rect.left) / rect.width) * image.naturalWidth);
      const y = Math.round(((event.clientY - rect.top) / rect.height) * image.naturalHeight);
      return {
        x: Math.max(0, Math.min(x, image.naturalWidth - 1)),
        y: Math.max(0, Math.min(y, image.naturalHeight - 1)),
      };
    }

    async function mirrorInput(payload, label) {
      if (!mirrorState.serial || !mirrorState.controlEnabled) {
        mirrorLog("Control is disabled. Enable touch and keyboard control explicitly first.");
        return;
      }
      try {
        await api("/api/mirror/input", {
          method: "POST",
          body: JSON.stringify({ serial: mirrorState.serial, ...payload }),
        });
        mirrorLog(`${label} sent.`);
        mirrorFrame();
      } catch (error) {
        mirrorLog(`${label} failed: ${error.message}`);
      }
    }

    function mirrorRenderKeys() {
      const container = $("#mirror-keys");
      container.replaceChildren();
      MIRROR_KEYS.forEach(([key, label]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "secondary";
        button.textContent = label;
        button.disabled = !mirrorState.controlEnabled;
        button.addEventListener("click", () => mirrorInput({ action: "key", key }, `Key ${label}`));
        container.appendChild(button);
      });
    }

    function mirrorBindScreen() {
      const image = $("#mirror-screen");
      image.addEventListener("pointerdown", (event) => {
        if (!mirrorState.serial || !mirrorState.controlEnabled) return;
        const point = mirrorPoint(event);
        if (!point) return;
        event.preventDefault();
        mirrorState.press = { ...point, at: Date.now(), moved: false };
        image.setPointerCapture(event.pointerId);
      });
      image.addEventListener("pointermove", (event) => {
        const press = mirrorState.press;
        if (!press) return;
        const point = mirrorPoint(event);
        if (!point) return;
        if (Math.abs(point.x - press.x) > 12 || Math.abs(point.y - press.y) > 12) press.moved = true;
      });
      image.addEventListener("pointerup", (event) => {
        const press = mirrorState.press;
        if (!press) return;
        mirrorState.press = null;
        const end = mirrorPoint(event) || press;
        const held = Date.now() - press.at;
        if (press.moved) {
          mirrorInput({ action: "swipe", x1: press.x, y1: press.y, x2: end.x, y2: end.y, duration: 220 }, "Swipe");
        } else if (held > 650) {
          mirrorInput({ action: "longpress", x: press.x, y: press.y }, "Long press");
        } else {
          mirrorInput({ action: "tap", x: press.x, y: press.y }, "Tap");
        }
      });
      image.addEventListener("pointercancel", () => { mirrorState.press = null; });
    }

    function mirrorSetControlState() {
      const enabled = mirrorState.controlEnabled && Boolean(mirrorState.serial);
      $("#mirror-text").disabled = !enabled;
      $("#mirror-text-send").disabled = !enabled;
      $("#mirror-keys").querySelectorAll("button").forEach((button) => {
        button.disabled = !enabled;
      });
    }

    function mirrorBindControl() {
      const control = $("#mirror-control-enable");
      if (!control) return;
      control.checked = false;
      control.addEventListener("change", async () => {
        const serial = mirrorState.serial;
        if (!serial) {
          control.checked = false;
          mirrorState.controlEnabled = false;
          mirrorSetControlState();
          return;
        }
        control.disabled = true;
        try {
          await api("/api/mirror/control", {
            method: "POST",
            body: JSON.stringify({
              serial,
              enabled: Boolean(control.checked),
              consent: true,
            }),
          });
          mirrorState.controlEnabled = Boolean(control.checked);
          mirrorSetControlState();
          if (mirrorState.controlEnabled) {
            mirrorStatus("Input control explicitly enabled for this device for up to 15 minutes.", false);
          } else {
            mirrorState.press = null;
            mirrorStatus("View-only mode. Touch, keyboard and text input are disabled.", false);
          }
        } catch (error) {
          control.checked = false;
          mirrorState.controlEnabled = false;
          mirrorSetControlState();
          mirrorStatus("Could not change device control permission: " + error.message, true);
        } finally {
          control.disabled = false;
        }
      });
      mirrorSetControlState();
    }

    function mirrorSendText() {
      const input = $("#mirror-text");
      if (!mirrorState.controlEnabled) {
        mirrorLog("Text input is disabled. Enable touch and keyboard control explicitly first.");
        return;
      }
      const text = input.value.trim();
      if (!text) return;
      mirrorInput({ action: "text", text }, "Text");
      input.value = "";
    }


  return {
    mirrorStatus,
    mirrorLog,
    mirrorLoadDevices,
    mirrorFrame,
    mirrorStart,
    mirrorStop,
    mirrorPoint,
    mirrorInput,
    mirrorRenderKeys,
    mirrorBindScreen,
    mirrorBindControl,
    mirrorSendText,
  };
}
