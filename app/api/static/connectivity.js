import { $, state, pretty, api } from "./core.js";

export function createConnectivity(dependencies) {
  const { fillTable } = dependencies;

  // Keep this module self-contained; dashboard helpers are private to dashboard.js.
  function connEscape(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[char]));
  }

  function connTime(value) {
    if (!value) return "Unknown";
    const date = new Date(value);
    return Number.isNaN(date.valueOf())
      ? String(value)
      : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  }

    function connStatus(message, isError = false) {
      const element = $("#conn-status");
      element.textContent = message;
      element.classList.toggle("dash-error", Boolean(isError));
    }

    function connBadge(text, status) {
      const safeStatus = String(status || "unavailable").toLowerCase().replace(/[^a-z_]/g, "");
      const known = ["detected", "passed", "available", "authorized", "connected", "paired",
        "manual", "inferred", "warning", "partial", "unavailable", "unsupported",
        "error", "failed", "offline", "pairing_required", "disconnected"];
      const cls = known.includes(safeStatus) ? safeStatus : "unavailable";
      return `<span class="badge ${cls}" title="${connEscape(text || "")}">${connEscape(status || "unknown")}</span>`;
    }

    function connRenderTransports(transports) {
      const container = $("#conn-transports");
      container.replaceChildren();
      if (!(transports || []).length) {
        container.innerHTML = '<span class="muted">No transport information available.</span>';
        return;
      }
      container.innerHTML = transports.map((item) =>
        `${connBadge(`${item.transport}: ${item.detail || ""}`, item.status)} <span class="muted">${connEscape(item.transport)}</span>`
      ).join("");
    }

    function connRenderDetails(device) {
      if (!device) {
        $("#conn-details").textContent = "Select an endpoint row to view masked evidence.";
        return;
      }
      const masked = { ...device };
      delete masked.target;
      $("#conn-details").textContent = pretty(masked);
    }

    function connRenderDevices(devices) {
      state.connectivity.devices = devices || [];
      const body = $("#conn-devices");
      body.replaceChildren();
      if (!state.connectivity.devices.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 5;
        cell.textContent = "No endpoints detected. Connect a device or scan mDNS services.";
        row.appendChild(cell);
        body.appendChild(row);
        state.connectivity.selected = null;
        connRenderDetails(null);
        return;
      }
      state.connectivity.devices.forEach((device) => {
        const row = document.createElement("tr");
        row.className = "conn-row";
        row.dataset.deviceId = device.id || "";
        [
          device.transport, device.connection_state, device.endpoint_masked,
          device.discovery_source, (device.notes || []).join(" ") || "—",
        ].forEach((value) => {
          const cell = document.createElement("td");
          cell.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
          row.appendChild(cell);
        });
        row.addEventListener("click", () => {
          state.connectivity.selected = device;
          document.querySelectorAll("#conn-devices tr").forEach((item) => item.classList.remove("selected"));
          row.classList.add("selected");
          connRenderDetails(device);
        });
        body.appendChild(row);
      });
      const selected = state.connectivity.devices.find(
        (item) => state.connectivity.selected && item.id === state.connectivity.selected.id
      );
      state.connectivity.selected = selected || null;
      connRenderDetails(selected || null);
    }

    function connRenderAudit(events) {
      fillTable($("#conn-audit"), (events || []).map((event) => [
        connTime(event.timestamp), event.action, event.outcome, event.target_id || "—",
      ]));
    }

    function connRenderToolchain(tools) {
      const lines = (tools || []).map((tool) => {
        const version = tool.version || (tool.version_status === "not_run" ? "version not checked" : "version unavailable");
        return `${tool.name}: ${tool.status} via ${tool.source}\n  path: ${tool.resolved_path || "—"}\n  version: ${version}\n  detail: ${tool.detail || "—"}`;
      });
      $("#conn-toolchain").textContent = lines.join("\n\n") || "No toolchain diagnostics available.";
    }

    function connBluetoothSummary(data) {
      const bluetooth = (data.transports || []).find(
        (item) => item.transport === "bluetooth"
      );
      if (!bluetooth) {
        return "Bluetooth status: unknown.";
      }
      return bluetooth.supported
        ? `Bluetooth transport: ${bluetooth.status}.`
        : `Bluetooth support: not available yet (${bluetooth.status}).`;
    }

    function connRenderUsb(data) {
      const lines = [`Checked: ${data.generated_at || "unknown"}`];
      const adb = data.adb || {};
      const fastboot = data.fastboot || {};
      lines.push(`ADB: ${adb.summary || "unknown"} — ${adb.detail || "No detail."}`);
      (adb.devices || []).forEach((item) => {
        const props = Object.entries(item.properties || {})
          .map(([key, value]) => `${key}:${value}`).join(" ");
        lines.push(`  ${item.state || "unknown"} ${item.serial_masked || ""} ${props}`.trim());
      });
      (adb.evidence || []).forEach((line) => lines.push(`  evidence: ${line}`));
      if (adb.error) lines.push(`  ADB error: ${adb.error}`);
      lines.push(`Fastboot: ${fastboot.summary || "unknown"} — ${fastboot.detail || "No detail."}`);
      (fastboot.devices || []).forEach((item) => {
        lines.push(`  ${item.state || "unknown"} ${item.serial_masked || ""}`.trim());
      });
      (fastboot.evidence || []).forEach((line) => lines.push(`  evidence: ${line}`));
      if (fastboot.error) lines.push(`  Fastboot error: ${fastboot.error}`);
      const physical = data.physical_usb || {};
      lines.push(`Windows Plug-and-Play: ${physical.status || "not checked"} — ${physical.detail || "No detail."}`);
      (physical.devices || []).forEach((item) => {
        const identity = item.identification || {};
        const usbId = identity.vendor_id ? `VID:PID ${identity.vendor_id}:${identity.product_id || "????"}` : "USB ID unavailable";
        const manufacturer = identity.manufacturer || "Unknown vendor";
        const mode = identity.usb_mode || "usb_device";
        lines.push(`  ${item.name || "Phone USB device"} [${item.class || "unknown"} / ${item.status || "unknown"}] ${usbId} · ${manufacturer} · ${mode} · ${item.instance_id_masked || ""}`.trim());
      });
      lines.push("Guidance:");
      (data.guidance || []).forEach((item) => lines.push(`  - ${item}`));
      $("#conn-usb").textContent = lines.join("\n");
    }

    async function connCheckUsb() {
      try {
        const data = await api("/api/connectivity/usb");
        connRenderUsb(data);
        return data;
      } catch (error) {
        $("#conn-usb").textContent = `USB detection check failed: ${error.message}`;
        throw error;
      }
    }

    async function connRunDeviceDiagnostics() {
      const output = $("#conn-device-diagnostics-report");
      const selected = state.connectivity.selected;
      if (!selected || !selected.target ||
          !["usb_adb", "wifi_adb"].includes(selected.transport) ||
          !["authorized", "connected"].includes(selected.connection_state)) {
        output.textContent = "Select a currently authorised USB ADB or Wi-Fi ADB endpoint in the Observed endpoints table first.";
        return;
      }
      output.textContent = "Refreshing ADB authorisation and collecting read-only device health evidence…";
      try {
        const report = await api("/api/connectivity/device-diagnostics", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            serial: selected.target,
            sections: ["device_info", "battery", "storage"],
          }),
        });
        output.textContent = pretty(report);
        connStatus("Device health snapshot completed. Review each section and its stated limitations.", false);
        return report;
      } catch (error) {
        output.textContent = `Device health check failed: ${error.message}\nNo repair or device modification was attempted.`;
        connStatus(`Device health check failed: ${error.message}`, true);
        throw error;
      }
    }

    async function connRunVerification() {
      const output = $("#conn-verification-report");
      output.textContent = "Running read-only USB, Windows and Wi-Fi checks…";
      connStatus("Guided verification running…");
      try {
        const report = await api("/api/connectivity/verification", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        output.textContent = pretty(report);
        const count = Object.values(report.counts || {}).reduce((sum, value) => sum + Number(value || 0), 0);
        connStatus(`Verification complete: ${report.overall_status || "unknown"}; ${count} observations/counts. Review the report guidance.`, false);
        return report;
      } catch (error) {
        output.textContent = `Verification failed: ${error.message}\nA failed scan is not evidence that the phone is absent.`;
        connStatus(`Guided verification failed: ${error.message}`, true);
        throw error;
      }
    }

    async function connRefresh() {
      try {
        const data = await api("/api/connectivity");
        state.connectivity.data = data;
        connRenderTransports(data.transports || []);
        connRenderDevices(data.devices || []);
        connRenderToolchain(data.toolchain || []);
        $("#conn-setting-tcpip-port").value = data.settings?.tcpip_port ?? "";
        $("#conn-setting-max-attempts").value = data.settings?.max_attempts_per_minute ?? "";
        $("#conn-setting-adb-path").value = data.settings?.adb_path ?? "";
        $("#conn-setting-fastboot-path").value = data.settings?.fastboot_path ?? "";
        $("#conn-settings").textContent = pretty(data.settings || {});
        try {
          const audit = await api("/api/connectivity/audit?limit=50");
          connRenderAudit(audit.events || []);
        } catch (_e) {
          /* Audit requires permission; connectivity view should still render. */
        }
        const errors = (data.errors || []).filter(Boolean);
        const suffix = errors.length ? ` Discovery errors: ${errors.join(" | ")}` : "";
        connStatus(`${(data.devices || []).length} endpoint(s) observed. ${connBluetoothSummary(data)}${suffix}`, false);
        connCheckUsb().catch(() => {});
        return data;
      } catch (error) {
        const message = error && error.message ? error.message : String(error);
        if (/Session expired|sign in again|authentication is required/i.test(message)) {
          connStatus("Sign in required to load connectivity workspace.", false);
          return null;
        }
        connStatus(`Connectivity unavailable: ${message}`, true);
        throw error;
      }
    }

    async function connAction(path, payload, label) {
      connStatus(`${label}…`);
      try {
        const result = await api(path, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        await connRefresh();
        connStatus(`${label} completed. ${result.detail || result.status || ""}`.trim());
        return result;
      } catch (error) {
        connStatus(`${label} failed: ${error.message}`, true);
        throw error;
      }
    }

    // ---------------------------------------------------------- remote device
    function connRemote(text, isError) {
      const element = $("#conn-remote");
      element.textContent = typeof text === "string" ? text : pretty(text);
      element.classList.toggle("dash-error", Boolean(isError));
    }

    async function connRemoteScan() {
      connRemote("Reading this computer private network…", false);
      try {
        const data = await api("/api/connectivity/remote");
        const select = $("#conn-remote-target");
        select.replaceChildren(new Option("No device found", ""));
        (data.peers || []).forEach((item) => {
          const parts = [item.name, item.ip_masked];
          if (!item.online) parts.push("offline");
          if (!item.android) parts.push(item.os || "not Android");
          select.appendChild(new Option(parts.join(" · "), item.ip));
        });
        if (!data.available) {
          const lines = [data.detail || "No private network found."];
          (data.setup || []).forEach((step) => lines.push(`- ${step}`));
          connRemote(lines.join("\n"), true);
          return data;
        }
        const peers = data.peers || [];
        const ready = peers.filter((item) => item.android && item.online);
        const lines = [
          `${peers.length} private device(s) found, ${ready.length} online Android device(s).`,
        ];
        if (data.self && data.self.ip) lines.push(`This computer private address: ${data.self.ip}`);
        if (!ready.length) lines.push("Turn on the Tailscale app on the phone, then scan again.");
        else select.selectedIndex = peers.findIndex((item) => item.android && item.online) + 1;
        connRemote(lines.join("\n"), false);
        return data;
      } catch (error) {
        connRemote(`Private network check failed: ${error.message}`, true);
        throw error;
      }
    }

    function connRemotePayload() {
      const endpoint = $("#conn-remote-endpoint").value.trim();
      const peer = endpoint ? "" : $("#conn-remote-target").value;
      if (!endpoint && !peer) {
        connRemote("Select a device, or type its private address.", true);
        return null;
      }
      return { endpoint, peer };
    }

    function connRemoteProgressStart() {
      const timer = setInterval(async () => {
        try {
          const state = await api("/api/connectivity/remote/progress");
          if (!state.active) return;
          const percent = state.total ? ` (${state.percent}%)` : "";
          connRemote(`${state.message}${percent} — ${state.seconds}s`, false);
        } catch (error) {
          // A missed progress read must not stop the search.
        }
      }, 800);
      return timer;
    }

    async function connRemoteConnect() {
      const payload = connRemotePayload();
      if (!payload) return;
      connRemote("Trying the known ports first…", false);
      const timer = connRemoteProgressStart();
      try {
        const result = await api("/api/connectivity/remote/connect", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        if (result.success) {
          connRemote(`Connected to ${result.endpoint_masked}. Open the Screen Mirroring tab to view the phone.`, false);
          await connRefresh().catch(() => {});
        } else {
          const tried = (result.attempts || []).map((item) => `port ${item.port}: ${item.state}`);
          const lines = [result.detail || "No ADB port answered."];
          if (tried.length) lines.push(`Tried ${tried.join(", ")}`);
          connRemote(lines.join("\n"), true);
        }
      } catch (error) {
        connRemote(`Remote connect failed: ${error.message}`, true);
      } finally {
        clearInterval(timer);
      }
    }

    async function connRemotePair() {
      const payload = connRemotePayload();
      if (!payload) return;
      const code = $("#conn-remote-code").value.trim();
      if (!code) {
        connRemote("Type the six-digit code shown on the phone.", true);
        return;
      }
      connRemote("Searching for the pairing port…", false);
      const timer = connRemoteProgressStart();
      try {
        const result = await api("/api/connectivity/remote/pair", {
          method: "POST",
          body: JSON.stringify({ ...payload, pairing_code: code }),
        });
        $("#conn-remote-code").value = "";
        if (result.success) {
          connRemote(`Paired and connected to ${result.connect.endpoint_masked}. Open the Screen Mirroring tab to view the phone.`, false);
          await connRefresh().catch(() => {});
        } else {
          const lines = [result.detail || "Pairing did not finish."];
          (result.attempts || []).forEach((item) => lines.push(`port ${item.port}: ${item.detail || "no reply"}`));
          connRemote(lines.join("\n"), true);
        }
      } catch (error) {
        connRemote(`Remote pairing failed: ${error.message}`, true);
      } finally {
        clearInterval(timer);
      }
    }

    // ---------------------------------------------------------- wireless setup
    function connWireless(text, isError) {
      const element = $("#conn-wireless");
      element.textContent = typeof text === "string" ? text : pretty(text);
      element.classList.toggle("dash-error", Boolean(isError));
    }

    async function connWirelessScan() {
      connWireless("Looking for wireless debugging services…", false);
      try {
        const data = await api("/api/connectivity/wireless/discover", { method: "POST", body: "{}" });
        const select = $("#conn-wireless-target");
        select.replaceChildren(new Option("No pairing service found", ""));
        (data.pairing || []).forEach((item) => {
          select.appendChild(new Option(`${item.name} · port ${item.port}`, item.endpoint));
        });
        if ((data.pairing || []).length === 1) select.selectedIndex = 1;
        const lines = [];
        lines.push(`${(data.pairing || []).length} pairing service(s) and ${(data.connect || []).length} connection service(s) found.`);
        if (!(data.pairing || []).length) {
          lines.push("Open Wireless debugging on the phone and keep that screen open, then scan again.");
        }
        if ((data.usb || []).length) {
          lines.push(`USB device ready: ${data.usb[0].serial_masked}. The cable button skips pairing.`);
        }
        if (data.detail) lines.push(data.detail);
        connWireless(lines.join("\n"), false);
        return data;
      } catch (error) {
        connWireless(`Wireless scan failed: ${error.message}`, true);
        throw error;
      }
    }

    async function connWirelessPair() {
      const code = $("#conn-wireless-code").value.trim();
      const endpoint = $("#conn-wireless-target").value;
      if (!code) {
        connWireless("Type the six-digit code shown on the phone.", true);
        return;
      }
      connWireless("Pairing…", false);
      try {
        const result = await api("/api/connectivity/wireless/pair", {
          method: "POST",
          body: JSON.stringify({ pairing_code: code, endpoint }),
        });
        $("#conn-wireless-code").value = "";
        const connected = Boolean(result.connect && result.connect.success);
        if (connected) {
          connWireless(`Paired and connected to ${result.connect.endpoint_masked}. The device is ready.`, false);
          await connRefresh().catch(() => {});
        } else {
          const pairingDetail = (result.pairing && result.pairing.detail) || "pairing failed";
          const connectDetail = (result.connect && result.connect.detail) || "";
          connWireless(`Pairing result: ${pairingDetail}. ${connectDetail}`.trim(), true);
        }
      } catch (error) {
        connWireless(`Pairing failed: ${error.message}`, true);
      }
    }

    async function connWirelessHandover() {
      connWireless("Reading the phone Wi-Fi address and turning on ADB over TCP…", false);
      try {
        const result = await api("/api/connectivity/wireless/handover", { method: "POST", body: "{}" });
        if (result.success) {
          connWireless(`Connected over Wi-Fi at ${result.endpoint_masked}. You can remove the USB cable.`, false);
          await connRefresh().catch(() => {});
        } else {
          connWireless(`Wireless setup did not finish. ${result.detail || "Check that the phone is on Wi-Fi."}`, true);
        }
      } catch (error) {
        connWireless(`Wireless setup failed: ${error.message}`, true);
      }
    }

    async function connWirelessConnect() {
      connWireless("Looking for an already paired device…", false);
      try {
        const result = await api("/api/connectivity/wireless/connect", { method: "POST", body: "{}" });
        const connected = (result.connected || []).length > 0;
        if (connected) {
          connWireless(`Connected to ${result.connected[0].endpoint_masked}.`, false);
        } else {
          const first = (result.attempts || [])[0] || {};
          connWireless(`No device connected. ${first.detail || "Pair first, or turn Wireless debugging on again."}`, true);
        }
        await connRefresh().catch(() => {});
      } catch (error) {
        connWireless(`Connect failed: ${error.message}`, true);
      }
    }


  return {
    connStatus,
    connBadge,
    connRenderTransports,
    connRenderDetails,
    connRenderDevices,
    connRenderAudit,
    connRenderToolchain,
    connBluetoothSummary,
    connRenderUsb,
    connCheckUsb,
    connRunDeviceDiagnostics,
    connRunVerification,
    connRefresh,
    connAction,
    connRemote,
    connRemoteScan,
    connRemotePayload,
    connRemoteProgressStart,
    connRemoteConnect,
    connRemotePair,
    connWireless,
    connWirelessScan,
    connWirelessPair,
    connWirelessHandover,
    connWirelessConnect,
  };
}
