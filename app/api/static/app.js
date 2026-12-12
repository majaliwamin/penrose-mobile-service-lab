    const $ = (selector) => document.querySelector(selector);
    const state = {
      rows: [], diagSelected: null, diagModules: {}, diagCancelToken: null,
      repair: { planId: null, confirmationId: null, selectedStep: null, capabilities: null, reports: [] },
      quality: { reviewId: null, caseId: null, sourceCaseId: null, capabilities: null },
      security: { selectedBackup: null, permissions: new Set() },
      dashboard: { loading: false, updated: null, page: 1, data: null, timer: null, connectivity: null },
      connectivity: { devices: [], selected: null, data: null },
      intelligence: { history: [], context: null, sending: false },
      pilot: { plans: [], runs: [], items: [], feedback: [], blockers: [], limitations: [], readiness: null, manifests: [], packages: [] },
    };

    const SESSION_KEY = "penrose_session_token";
    function sessionToken() { return sessionStorage.getItem(SESSION_KEY) || ""; }
    function setSessionToken(token) {
      if (token) sessionStorage.setItem(SESSION_KEY, token);
      else sessionStorage.removeItem(SESSION_KEY);
    }

    function pretty(value) {
      return typeof value === "string" ? value : JSON.stringify(value, null, 2);
    }

    async function api(path, options = {}) {
      const token = sessionToken();
      const response = await fetch(path, {
        ...options,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { "X-Session-Token": token } : {}),
          ...(options.headers || {}),
        },
      });
      const data = await response.json().catch(() => ({}));
      const message = data.error || `HTTP ${response.status}`;
      if (response.status === 401 || (response.status === 403 && /session is invalid|authentication is required/i.test(message))) {
        setSessionToken(null);
        throw new Error("Session expired or signed out; sign in again.");
      }
      if (!response.ok) throw new Error(message);
      return data;
    }

    function showTab(name) {
      document.querySelectorAll(".tab").forEach((tab) => tab.classList.toggle("active", tab.id === name));
      let navMarked = false;
      document.querySelectorAll(".dash-nav button").forEach((button) => {
        const active = !navMarked && button.dataset.goto === name;
        if (active) navMarked = true;
        button.classList.toggle("active", active);
        if (active) button.setAttribute("aria-current", "page");
        else button.removeAttribute("aria-current");
      });
      $("#dash-sidebar").classList.remove("open");
      if (name === "dashboard") dashRefresh().catch(() => {});
      if (name === "connectivity") connRefresh().catch(showError);
      if (name === "intelligence") aiLoadStatus().catch(showError);
      if (name === "mirror") mirrorLoadDevices().catch(showError);
      else mirrorStop();
      if (name === "pilot") pilotRefresh().catch(pilotLoadError);
      if (name === "maintenance") maintLoad().catch(showError);
      if (name === "about") aboutLoad().catch(showError);
    }

    async function aiLoadStatus() {
      const status = await api("/api/intelligence/status");
      const badge = $("#ai-provider-status");
      badge.textContent = status.cloud_configured ? "Hybrid cloud + local ready" : "Local AI ready · cloud not configured";
      badge.className = "badge " + (status.cloud_configured ? "success" : "instrument");
      $("#ai-provider-details").textContent = status.cloud_configured
        ? "Cloud reasoning is configured on the server. Only the question, bounded conversation history and explicitly attached allowlisted context are sent."
        : "The four local specialists are active. Configure PENROSE_AI_BASE_URL, PENROSE_AI_MODEL and PENROSE_AI_API_KEY in the server environment to enable cloud reasoning.";
      return status;
    }

    function aiAppendMessage(role, content) {
      const row = document.createElement("div");
      row.className = "panel";
      row.style.margin = "0";
      row.style.maxWidth = role === "user" ? "88%" : "100%";
      row.style.alignSelf = role === "user" ? "flex-end" : "stretch";
      const heading = document.createElement("strong");
      heading.textContent = role === "user" ? "You" : "Penrose Intelligence";
      const body = document.createElement("pre");
      body.style.whiteSpace = "pre-wrap";
      body.style.margin = "7px 0 0";
      body.textContent = content;
      row.append(heading, body);
      $("#ai-conversation").appendChild(row);
      $("#ai-conversation").scrollTop = $("#ai-conversation").scrollHeight;
    }

    async function aiSendMessage() {
      if (state.intelligence.sending) return;
      const input = $("#ai-message");
      const message = input.value.trim();
      if (!message) { $("#ai-status").textContent = "Enter a question first."; return; }
      state.intelligence.sending = true;
      $("#ai-send").disabled = true;
      input.disabled = true;
      aiAppendMessage("user", message);
      input.value = "";
      $("#ai-status").textContent = "Penrose Intelligence is analysing your question…";
      try {
        const result = await api("/api/intelligence/chat", {
          method: "POST",
          body: JSON.stringify({
            message,
            history: state.intelligence.history.slice(-8),
            context: state.intelligence.context || {},
          }),
        });
        state.intelligence.history.push({ role: "user", content: message });
        state.intelligence.history.push({ role: "assistant", content: result.answer });
        state.intelligence.history = state.intelligence.history.slice(-8);
        aiAppendMessage("assistant", result.answer);
        $("#ai-analysis").textContent = pretty(result.analysis);
        $("#ai-status").textContent = "Analysis complete · provider: " + result.provider + " · execution: " + result.execution;
      } catch (error) {
        aiAppendMessage("assistant", "I could not complete this request: " + error.message);
        $("#ai-status").textContent = "Assistant request failed: " + error.message;
      } finally {
        state.intelligence.sending = false;
        $("#ai-send").disabled = false;
        input.disabled = false;
        input.focus();
      }
    }

    async function aiAttachDeviceSnapshot() {
      if (!state.security.permissions.has("diagnostics.run")) {
        $("#ai-context-status").textContent = "Your account does not have diagnostics.run permission.";
        return;
      }
      const selected = state.connectivity.selected;
      if (!selected || !selected.target ||
          !["usb_adb", "wifi_adb"].includes(selected.transport) ||
          !["authorized", "connected"].includes(selected.connection_state)) {
        $("#ai-context-status").textContent = "Open Connectivity, refresh devices and select an authorised USB ADB or Wi-Fi ADB endpoint first.";
        return;
      }
      $("#ai-use-device-snapshot").disabled = true;
      $("#ai-context-status").textContent = "Collecting a fresh read-only snapshot. The server will recheck ADB authorisation.";
      try {
        const report = await connRunDeviceDiagnostics();
        if (!report) throw new Error("No device snapshot was returned.");
        state.intelligence.context = {
          device: report.sections?.device_info || {},
          battery: report.sections?.battery || {},
          storage: report.sections?.storage || {},
          connectivity: { transport: report.transport, read_only: report.read_only },
        };
        $("#ai-context-status").textContent = "Fresh authorised device snapshot attached (device identity, battery and /data storage). No raw endpoint is shared with the AI.";
        $("#ai-analysis").textContent = "Snapshot attached. Ask a question to analyse this evidence.";
      } catch (error) {
        $("#ai-context-status").textContent = "Snapshot collection failed: " + error.message;
      } finally {
        $("#ai-use-device-snapshot").disabled = false;
      }
    }

    function fillTable(table, rows) {
      if (!table) return;
      const body = table.tagName === "TBODY" ? table : table.querySelector("tbody");
      if (!body) return;
      body.replaceChildren();
      rows.forEach((values) => {
        const tr = document.createElement("tr");
        values.forEach((value) => {
          const td = document.createElement("td");
          td.textContent = value === null || value === undefined || value === "" ? "-" : String(value);
          tr.appendChild(td);
        });
        body.appendChild(tr);
      });
    }

    function setText(id, value) {
      const element = document.getElementById(id);
      element.textContent = value === null || value === undefined ? "0" : String(value);
    }

    function selectedRow() {
      const tr = $("#repo-table tbody tr.selected");
      if (!tr) return null;
      const index = Array.from(tr.parentElement.rows).indexOf(tr);
      return state.rows[index] || null;
    }

    async function refreshOverview() {
      const data = await api("/api/overview");
      setText("ov-total", data.total);
      setText("ov-verified", data.verified);
      setText("ov-unverified", data.unverified);
      setText("ov-problems", data.corrupted_or_incomplete);
      setText("ov-duplicates", data.duplicate_packages);
      setText("ov-recent-count", (data.recent || []).length);
      fillTable($("#ov-manufacturers"), Object.entries(data.by_manufacturer || {}).map(([key, value]) => [key, value]));
      fillTable($("#ov-assessments"), Object.entries(data.assessments || {}).map(([key, value]) => [key, value]));
      fillTable($("#ov-recent"), (data.recent || []).map((row) => [
        row.imported_at, row.manufacturer, row.exact_model, row.package_format, row.archive_status,
      ]));
    }

    async function refreshRepository() {
      const params = new URLSearchParams();
      const search = $("#repo-search").value.trim();
      const manufacturer = $("#repo-manufacturer").value;
      const android = $("#repo-android").value;
      const region = $("#repo-region").value;
      const format = $("#repo-format").value;
      if (search) params.set("search", search);
      if (manufacturer) params.set("manufacturer", manufacturer);
      if (android) params.set("android_version", android);
      if (region) params.set("region", region);
      if (format) params.set("package_format", format);
      state.rows = await api(`/api/firmware?${params.toString()}`);
      fillTable($("#repo-table"), state.rows.map((row) => [
        row.id, row.manufacturer, row.exact_model, row.codename, row.chipset_model,
        row.android_version, row.build_number, row.region, row.package_format,
        Number(row.file_size || 0).toLocaleString(), row.archive_status, row.sha256,
      ]));

      const androidValues = [...new Set(state.rows.map((row) => row.android_version).filter(Boolean))].sort();
      const regionValues = [...new Set(state.rows.map((row) => row.region).filter(Boolean))].sort();
      for (const [selector, values] of [["#repo-android", androidValues], ["#repo-region", regionValues]]) {
        const select = $(selector);
        const current = select.value;
        select.replaceChildren(new Option(selector.includes("android") ? "All Android versions" : "All regions", ""));
        values.forEach((value) => select.appendChild(new Option(value, value)));
        select.value = values.includes(current) ? current : "";
      }
    }

    async function inspectPackage(id) {
      const data = await api(`/api/firmware/${id}`);
      $("#inspector-title").textContent = `Record #${data.id} — ${data.filename}`;
      $("#inspector-metadata").textContent = pretty(data.metadata);
      $("#inspector-integrity").textContent = pretty(data.integrity);
      $("#inspector-verification").textContent = pretty(data.verification);
      $("#inspector-compatibility").textContent = data.compatibility ? pretty(data.compatibility) : "Not assessed.";
      fillTable($("#inspector-contents"), [...(data.contents || []), ...(data.partitions || [])].map((entry) => [entry]));
      showTab("inspector");
    }

    async function refreshAll() {
      await refreshOverview();
      await refreshRepository();
    }

    $("#repo-table").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr) return;
      tr.parentElement.querySelectorAll("tr").forEach((row) => row.classList.remove("selected"));
      tr.classList.add("selected");
    });
    $("#repo-search-button").addEventListener("click", () => refreshRepository().catch(showError));
    $("#repo-refresh").addEventListener("click", () => refreshAll().catch(showError));
    $("#repo-search").addEventListener("keydown", (event) => {
      if (event.key === "Enter") refreshRepository().catch(showError);
    });
    $("#repo-inspect").addEventListener("click", () => {
      const row = selectedRow();
      if (row) inspectPackage(row.id).catch(showError);
    });
    $("#repo-compare").addEventListener("click", async () => {
      const row = selectedRow();
      if (!row) return showError(new Error("Select a firmware row first."));
      let device;
      try {
        device = JSON.parse($("#device-json").value);
      } catch (error) {
        return showError(new Error(`Device JSON is invalid: ${error.message}`));
      }
      try {
        const result = await api("/api/compare", {
          method: "POST",
          body: JSON.stringify({ package_id: row.id, device_report: device }),
        });
        $("#compare-result").textContent = pretty(result);
        await refreshAll();
        await inspectPackage(row.id);
      } catch (error) {
        showError(error);
      }
    });
    $("#import-run").addEventListener("click", async () => {
      const button = $("#import-run");
      const path = $("#import-path").value.trim();
      if (!path) return showError(new Error("Enter a firmware file path first."));
      const payload = {
        path,
        source_url: $("#import-source").value.trim() || null,
        source_classification: $("#import-classification").value,
        expected_sha256: $("#import-hash").value.trim() || null,
        notes: $("#import-notes").value.trim() || null,
        save: !$("#import-dry-run").checked,
      };
      button.disabled = true;
      button.textContent = "Importing…";
      $("#import-report").textContent = "Running guided import…";
      try {
        const report = await api("/api/import", { method: "POST", body: JSON.stringify(payload) });
        $("#import-report").textContent = pretty(report);
        await refreshAll();
      } catch (error) {
        showError(error);
        $("#import-report").textContent = `Import failed: ${error.message}`;
      } finally {
        button.disabled = false;
        button.textContent = "Run guided import";
      }
    });

    function showError(error) {
      console.error(error);
      alert(error.message || String(error));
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
      return `<span class="badge ${cls}" title="${dashEscape(text || "")}">${dashEscape(status || "unknown")}</span>`;
    }

    function connRenderTransports(transports) {
      const container = $("#conn-transports");
      container.replaceChildren();
      if (!(transports || []).length) {
        container.innerHTML = '<span class="muted">No transport information available.</span>';
        return;
      }
      container.innerHTML = transports.map((item) =>
        `${connBadge(`${item.transport}: ${item.detail || ""}`, item.status)} <span class="muted">${dashEscape(item.transport)}</span>`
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
        dashTime(event.timestamp), event.action, event.outcome, event.target_id || "—",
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
      const audit = await api("/api/connectivity/audit?limit=50");
      connRenderAudit(audit.events || []);
      await dashApplyPermissions();
      const errors = (data.errors || []).filter(Boolean);
      const suffix = errors.length ? ` Discovery errors: ${errors.join(" | ")}` : "";
      connStatus(`${(data.devices || []).length} endpoint(s) observed. ${connBluetoothSummary(data)}${suffix}`, false);
      connCheckUsb().catch(() => {});
      return data;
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

    // ------------------------------------------------------- screen mirroring
    const mirrorState = { timer: null, serial: "", url: "", busy: false, press: null };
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
      mirrorStatus("Mirroring. The screen updates about once per second.", false);
      mirrorFrame();
      mirrorState.timer = setInterval(mirrorFrame, 1100);
    }

    function mirrorStop() {
      if (mirrorState.timer) clearInterval(mirrorState.timer);
      mirrorState.timer = null;
      mirrorState.serial = "";
      mirrorState.press = null;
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
      if (!mirrorState.serial) return;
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
        button.addEventListener("click", () => mirrorInput({ action: "key", key }, `Key ${label}`));
        container.appendChild(button);
      });
    }

    function mirrorBindScreen() {
      const image = $("#mirror-screen");
      image.addEventListener("pointerdown", (event) => {
        if (!mirrorState.serial) return;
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

    function mirrorSendText() {
      const input = $("#mirror-text");
      const text = input.value.trim();
      if (!text) return;
      mirrorInput({ action: "text", text }, "Text");
      input.value = "";
    }

    function diagStatus(text) {
      $("#diag-status").textContent = text;
    }

    function diagEvidenceSummary(test) {
      return (test.observed_evidence || []).map((item) => {
        const value = item.value === null || item.value === undefined ? "unavailable" : item.value;
        return `${item.name}=${typeof value === "object" ? JSON.stringify(value) : value} [${item.status}/${item.source}]`;
      }).join("\n") || "No evidence";
    }

    function renderDiagSession(data) {
      state.diagSelected = data;
      fillTable($("#diag-results"), (data.tests || []).map((test) => [
        test.module, test.title, test.status, diagEvidenceSummary(test),
      ]));
      $("#diag-findings").textContent = pretty(data.findings || []);
      $("#diag-observations").textContent = pretty(data.observations || []);
      $("#diag-reports").textContent = pretty(data.report_artifacts || []);
      $("#diag-status").textContent = `Session ${data.id} · ${data.status} · ${(data.tests || []).length} tests · ${(data.findings || []).length} findings`;
      $("#diag-progress").value = data.status === "cancelled" ? 50 : 100;
      if (data.repair_record) $("#diag-repair-records").textContent = pretty(data.repair_record);
    }

    async function refreshDiagDevices() {
      const data = await api("/api/diagnostics/devices");
      const select = $("#diag-device");
      const current = select.value;
      select.replaceChildren(new Option("No device connected", ""));
      (data.devices || []).forEach((device) => {
        select.appendChild(new Option(`${device.serial} — ${device.mode} (${device.interface})`, device.serial));
      });
      select.value = (data.devices || []).some((device) => device.serial === current) ? current : "";
      $("#diag-status").textContent = `${(data.devices || []).length} device(s) detected. ADB: ${data.capabilities.adb}, Fastboot: ${data.capabilities.fastboot}.`;
      return data;
    }

    async function refreshDiagModules() {
      const modules = await api("/api/diagnostics/modules");
      const container = $("#diag-modules");
      container.replaceChildren();
      Object.entries(modules).forEach(([key, label]) => {
        const wrapper = document.createElement("label");
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = true;
        checkbox.dataset.module = key;
        wrapper.appendChild(checkbox);
        wrapper.appendChild(document.createTextNode(label));
        container.appendChild(wrapper);
        state.diagModules[key] = checkbox;
      });
    }

    async function refreshDiagHistory() {
      const rows = await api("/api/diagnostics/sessions?limit=30");
      fillTable($("#diag-history"), rows.map((row) => [
        row.id, row.created_at, row.device_serial_masked, row.connection_mode, row.status,
      ]));
      if (rows.length && !state.diagSelected) await loadDiagSession(rows[0].id);
    }

    async function loadDiagSession(id) {
      renderDiagSession(await api(`/api/diagnostics/session/${id}`));
    }

    async function refreshDiagInstruments() {
      const rows = await api("/api/diagnostics/instruments");
      $("#diag-instruments").textContent = pretty(rows);
    }

    async function refreshDiagRepairRecords() {
      const rows = await api("/api/diagnostics/repair-records");
      $("#diag-repair-records").textContent = pretty(rows);
    }

    $("#diag-refresh-devices").addEventListener("click", () => {
      refreshDiagDevices().then(refreshDiagInstruments).catch(showError);
    });
    $("#diag-history").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr) return;
      const id = tr.querySelector("td")?.textContent;
      if (id) loadDiagSession(Number(id)).catch(showError);
    });
    $("#diag-run").addEventListener("click", async () => {
      const button = $("#diag-run");
      const cancelButton = $("#diag-cancel");
      const modules = Object.entries(state.diagModules).filter(([, checkbox]) => checkbox.checked).map(([key]) => key);
      const token = globalThis.crypto && crypto.randomUUID ? crypto.randomUUID() : String(Date.now());
      state.diagCancelToken = token;
      const payload = {
        serial: $("#diag-device").value || null,
        modules,
        include_logs: $("#diag-include-logs").checked,
        audio_consent: $("#diag-audio-consent").checked,
        cancel_token: token,
      };
      button.disabled = true;
      cancelButton.disabled = false;
      $("#diag-progress").value = 15;
      diagStatus("Diagnostic suite running on the local API. Results appear when the read-only collection completes.");
      try {
        const data = await api("/api/diagnostics/session", { method: "POST", body: JSON.stringify(payload) });
        renderDiagSession(data);
        await refreshDiagHistory();
      } catch (error) {
        showError(error);
        diagStatus(`Diagnostic run failed: ${error.message}`);
      } finally {
        button.disabled = false;
        cancelButton.disabled = true;
        state.diagCancelToken = null;
      }
    });
    $("#diag-cancel").addEventListener("click", async () => {
      if (!state.diagCancelToken) return;
      try {
        await api("/api/diagnostics/cancel", { method: "POST", body: JSON.stringify({ token: state.diagCancelToken }) });
        diagStatus("Cancellation requested. The active read-only step will finish before the session is saved.");
      } catch (error) {
        showError(error);
      }
    });
    $("#diag-add-observation").addEventListener("click", async () => {
      if (!state.diagSelected) return showError(new Error("Run or select a diagnostic session first."));
      const text = $("#diag-observation-text").value;
      if (!text.trim()) return showError(new Error("Enter an observation first."));
      try {
        await api(`/api/diagnostics/session/${state.diagSelected.id}/observation`, {
          method: "POST",
          body: JSON.stringify({ text, kind: $("#diag-observation-kind").value }),
        });
        $("#diag-observation-text").value = "";
        await loadDiagSession(state.diagSelected.id);
      } catch (error) {
        showError(error);
      }
    });
    $("#diag-create-repair").addEventListener("click", async () => {
      const reference = $("#diag-repair-reference").value.trim();
      if (!reference) return showError(new Error("Enter a repair reference first."));
      try {
        await api("/api/diagnostics/repair-record", {
          method: "POST",
          body: JSON.stringify({ reference, device_identifier: $("#diag-repair-device").value || null }),
        });
        await refreshDiagRepairRecords();
      } catch (error) {
        showError(error);
      }
    });
    $("#diag-link-repair").addEventListener("click", async () => {
      if (!state.diagSelected) return showError(new Error("Run or select a diagnostic session first."));
      const reference = $("#diag-repair-reference").value.trim();
      if (!reference) return showError(new Error("Enter an existing repair reference first."));
      try {
        const records = await api("/api/diagnostics/repair-records");
        const record = records.find((item) => item.reference === reference);
        if (!record) return showError(new Error("Repair record not found. Create it first."));
        await api(`/api/diagnostics/session/${state.diagSelected.id}/link`, {
          method: "POST", body: JSON.stringify({ repair_record_id: record.id }),
        });
        await loadDiagSession(state.diagSelected.id);
      } catch (error) {
        showError(error);
      }
    });
    $("#diag-export-html").addEventListener("click", () => exportDiagReport("html"));
    $("#diag-export-pdf").addEventListener("click", () => exportDiagReport("pdf"));
    async function exportDiagReport(format) {
      if (!state.diagSelected) return showError(new Error("Run or select a diagnostic session first."));
      try {
        const artifact = await api("/api/diagnostics/report", {
          method: "POST",
          body: JSON.stringify({ session_id: state.diagSelected.id, format }),
        });
        $("#diag-reports").textContent = pretty(artifact);
        await loadDiagSession(state.diagSelected.id);
      } catch (error) {
        showError(error);
      }
    }

    async function refreshDiagnostics() {
      await refreshDiagModules();
      await refreshDiagDevices();
      await refreshDiagHistory();
      await refreshDiagInstruments();
      await refreshDiagRepairRecords();
    }

    // Phase 9: controlled technician workspace. The browser never supplies an
    // executable or argument list; it only selects catalog operation IDs.
    function repairStatus(text) {
      $("#repair-status").textContent = text;
    }

    function repairAssertions() {
      return {
        owner_authorised: $("#repair-assert-owner").checked,
        mdm_not_managed: $("#repair-assert-mdm").checked,
        frp_clear: $("#repair-assert-frp").checked,
        backup_complete: $("#repair-assert-backup").checked,
        device_identity_verified: $("#repair-assert-identity").checked,
      };
    }

    function repairOperationIds() {
      return Array.from(document.querySelectorAll("#repair-actions input[data-operation]:checked"))
        .map((checkbox) => ({ operation_id: checkbox.dataset.operation }));
    }

    function repairActor() {
      return $("#repair-actor").value.trim() || "local-technician";
    }

    function repairSerial() {
      return $("#repair-serial").value.trim();
    }

    function requireRepairPlan() {
      if (!state.repair.planId) {
        showError(new Error("Create or select a repair plan first."));
        return null;
      }
      return state.repair.planId;
    }

    function fillRepairSelect(selector, rows, valueKey, labelFn, placeholder, preferred) {
      const select = $(selector);
      const current = preferred || select.value;
      select.replaceChildren(new Option(placeholder, ""));
      rows.forEach((row) => select.appendChild(new Option(labelFn(row), String(row[valueKey]))));
      const values = rows.map((row) => String(row[valueKey]));
      select.value = values.includes(String(current)) ? String(current) : "";
    }

    function renderRepairActions(operations) {
      const container = $("#repair-actions");
      container.replaceChildren();
      operations.filter((item) => item.category === "modifying").forEach((item) => {
        const label = document.createElement("label");
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.dataset.operation = item.id;
        label.appendChild(checkbox);
        label.appendChild(document.createTextNode(`${item.title} [${item.risk}]`));
        container.appendChild(label);
      });
    }

    function syncRepairButtons() {
      const allowed = Boolean(state.repair.capabilities && state.repair.capabilities.modifying_allowed);
      const planId = state.repair.planId;
      const confirmationId = state.repair.confirmationId;
      $("#repair-confirm").disabled = !planId;
      $("#repair-execute").disabled = !allowed || !planId || !confirmationId;
      $("#repair-rollback").disabled = !allowed || !confirmationId || !state.repair.selectedStep;
      $("#repair-verify").disabled = !planId;
      $("#repair-report-html").disabled = !planId;
      $("#repair-report-pdf").disabled = !planId;
      if (!allowed) {
        repairStatus("Modifying repair actions are blocked. Start the service with PENROSE_REPAIR_ALLOW_MODIFYING=1 only after reviewing the warnings.");
      }
    }

    function renderRepairCapabilities(data) {
      state.repair.capabilities = data;
      const tools = data.tools || {};
      const ops = (data.operations || []).filter((item) => item.category === "modifying");
      $("#repair-capabilities").textContent = pretty({
        modifying_allowed: data.modifying_allowed,
        environment_flag: data.environment_flag,
        tools: tools,
        operations: ops.map((item) => ({
          id: item.id, title: item.title, risk: item.risk,
          allowed_modes: item.allowed_modes, requires_firmware: item.requires_firmware,
          warnings: item.warnings,
        })),
        required_assertions: data.required_assertions,
        minimum_battery_percent: data.minimum_battery_percent,
        safety: data.safety,
      });
      renderRepairActions(data.operations || []);
      syncRepairButtons();
    }

    function renderRepairDetail(detail) {
      state.repair.planId = detail.plan.id;
      const active = (detail.confirmations || []).find((item) => item.status === "active");
      state.repair.confirmationId = active ? active.id : null;
      $("#repair-confirm-text").placeholder = `CONFIRM REPAIR ${detail.plan.id}`;
      $("#repair-plan").textContent = pretty(detail);
      $("#repair-preflight-result").textContent = pretty((detail.preflights || [])[0] || { status: "not run" });
      $("#repair-confirmation").textContent = pretty(active || (detail.confirmations || [])[0] || {});
      $("#repair-reports").textContent = pretty(detail.reports || []);
      const body = $("#repair-steps");
      body.replaceChildren();
      (detail.steps || []).forEach((step) => {
        const tr = document.createElement("tr");
        [step.sequence, step.operation_id, step.status, step.actor].forEach((value) => {
          const td = document.createElement("td");
          td.textContent = value === undefined || value === null ? "-" : String(value);
          tr.appendChild(td);
        });
        tr.addEventListener("click", () => {
          body.querySelectorAll("tr").forEach((row) => row.classList.remove("selected"));
          tr.classList.add("selected");
          state.repair.selectedStep = step.id;
          syncRepairButtons();
        });
        body.appendChild(tr);
      });
      state.repair.selectedStep = state.repair.selectedStep || ((detail.steps || [])[0] || {}).id || null;
      syncRepairButtons();
    }

    async function loadRepairPlan(planId) {
      const detail = await api(`/api/repair/plan/${planId}`);
      renderRepairDetail(detail);
      return detail;
    }

    async function refreshRepairSelects() {
      const [records, sessions, firmware] = await Promise.all([
        api("/api/diagnostics/repair-records?limit=100"),
        api("/api/diagnostics/sessions?limit=100"),
        api("/api/firmware?limit=100"),
      ]);
      fillRepairSelect("#repair-record", records, "id", (row) => `${row.reference} (#${row.id})`, "No repair record");
      fillRepairSelect("#repair-session", sessions, "id",
        (row) => `#${row.id} · ${row.device_serial_masked || "masked"} · ${row.status}`, "No diagnostic session");
      fillRepairSelect("#repair-after-session", sessions, "id",
        (row) => `#${row.id} · ${row.device_serial_masked || "masked"} · ${row.status}`, "No after session");
      fillRepairSelect("#repair-firmware", firmware, "id",
        (row) => `#${row.id} · ${row.exact_model || "unknown model"} · ${row.package_format}`, "No firmware package");
    }

    async function refreshRepair() {
      const [capabilities, plans] = await Promise.all([
        api("/api/repair/capabilities"),
        api("/api/repair/plans?limit=20"),
      ]);
      renderRepairCapabilities(capabilities);
      await refreshRepairSelects();
      const preferred = state.repair.planId || (plans[0] || {}).id;
      if (preferred) await loadRepairPlan(preferred);
    }

    async function repairAction(label, work) {
      try {
        repairStatus(`${label}…`);
        const result = await work();
        repairStatus(`${label} completed. Confirmation-bound records are stored in the local audit trail.`);
        return result;
      } catch (error) {
        repairStatus(`${label} failed: ${error.message}`);
        showError(error);
        return null;
      }
    }

    $("#repair-load").addEventListener("click", () => refreshRepair().catch(showError));
    $("#repair-create-plan").addEventListener("click", async () => {
      const actions = repairOperationIds();
      if (!actions.length) return showError(new Error("Select at least one allowed operation."));
      if (!repairSerial()) return showError(new Error("Enter the bench device serial; it is stored only as a mask and digest."));
      const result = await repairAction("Create plan", () => api("/api/repair/plan", {
        method: "POST",
        body: JSON.stringify({
          repair_record_id: Number($("#repair-record").value),
          diagnostic_session_id: Number($("#repair-session").value),
          serial: repairSerial(),
          actions,
          firmware_package_id: $("#repair-firmware").value ? Number($("#repair-firmware").value) : null,
          actor: repairActor(),
        }),
      }));
      if (result) {
        state.repair.planId = result.id;
        $("#repair-confirm-text").value = `CONFIRM REPAIR ${result.id}`;
        await loadRepairPlan(result.id);
      }
    });
    $("#repair-preflight").addEventListener("click", async () => {
      const planId = requireRepairPlan();
      if (!planId) return;
      const result = await repairAction("Preflight", () => api("/api/repair/preflight", {
        method: "POST",
        body: JSON.stringify({ plan_id: planId, serial: repairSerial(), assertions: repairAssertions(), actor: repairActor() }),
      }));
      if (result) {
        $("#repair-preflight-result").textContent = pretty(result);
        repairStatus(result.status === "pass"
          ? "Preflight passed. Review warnings, acknowledge them and type the exact confirmation phrase."
          : `Preflight blocked: ${(result.blockers || []).join("; ")}`);
        await loadRepairPlan(planId);
      }
    });
    $("#repair-confirm").addEventListener("click", async () => {
      const planId = requireRepairPlan();
      if (!planId) return;
      const result = await repairAction("Record confirmation", () => api("/api/repair/confirm", {
        method: "POST",
        body: JSON.stringify({
          plan_id: planId,
          confirmation_text: $("#repair-confirm-text").value,
          warnings_acknowledged: $("#repair-warnings-ack").checked,
          assertions: repairAssertions(),
          actor: repairActor(),
        }),
      }));
      if (result) await loadRepairPlan(planId);
    });
    $("#repair-execute").addEventListener("click", async () => {
      const planId = requireRepairPlan();
      if (!planId) return;
      if (!state.repair.confirmationId) return showError(new Error("Record an explicit confirmation first."));
      const result = await repairAction("Execute confirmed plan", () => api("/api/repair/execute", {
        method: "POST",
        body: JSON.stringify({
          plan_id: planId,
          confirmation_id: state.repair.confirmationId,
          serial: repairSerial(),
          actor: repairActor(),
        }),
      }));
      if (result) {
        renderRepairDetail(result);
        repairStatus(`Execution finished with status ${result.plan.status}. Review steps, rollback records and verification.`);
      }
    });
    $("#repair-rollback").addEventListener("click", async () => {
      const planId = requireRepairPlan();
      if (!planId) return;
      if (!state.repair.selectedStep) return showError(new Error("Select an executed step first."));
      const result = await repairAction("Attempt rollback", () => api("/api/repair/rollback", {
        method: "POST",
        body: JSON.stringify({
          step_id: state.repair.selectedStep,
          confirmation_id: state.repair.confirmationId,
          serial: repairSerial(),
          actor: repairActor(),
          reason: "Manual rollback requested from Technician Workspace.",
        }),
      }));
      if (result) await loadRepairPlan(planId);
    });
    $("#repair-verify").addEventListener("click", async () => {
      const planId = requireRepairPlan();
      if (!planId) return;
      const afterSessionId = Number($("#repair-after-session").value);
      if (!afterSessionId) return showError(new Error("Select an after-repair diagnostic session first."));
      const result = await repairAction("Advisory verification", () => api("/api/repair/verify", {
        method: "POST",
        body: JSON.stringify({ plan_id: planId, after_session_id: afterSessionId, actor: repairActor() }),
      }));
      if (result) {
        $("#repair-verification").textContent = pretty(result);
        await loadRepairPlan(planId);
      }
    });
    async function exportRepairReport(format) {
      const planId = requireRepairPlan();
      if (!planId) return;
      const artifact = await repairAction(`Export ${format.toUpperCase()} report`, () => api("/api/repair/report", {
        method: "POST",
        body: JSON.stringify({ plan_id: planId, format, actor: repairActor() }),
      }));
      if (artifact) {
        $("#repair-reports").textContent = pretty(artifact);
        await loadRepairPlan(planId);
      }
    }
    $("#repair-report-html").addEventListener("click", () => exportRepairReport("html"));
    $("#repair-report-pdf").addEventListener("click", () => exportRepairReport("pdf"));

    // ---------------------------------------------------------------- Phase 10
    function qaStatus(message) {
      $("#qa-status").textContent = message;
    }

    function fillTableWithIds(selector, rows, ids, idKey = "id") {
      const table = $(selector);
      fillTable(table, rows);
      const trs = table.querySelectorAll("tbody tr");
      trs.forEach((tr, index) => {
        if (ids[index] !== undefined && ids[index] !== null) tr.dataset.id = String(ids[index]);
      });
      return trs;
    }

    function qaPayload(extra = {}) {
      return {
        actor: $("#qa-actor").value || "local-technician",
        role: $("#qa-role").value,
        ...extra,
      };
    }

    async function qaAction(label, path, payload) {
      try {
        qaStatus(`${label}…`);
        const result = await api(path, { method: "POST", body: JSON.stringify(payload) });
        qaStatus(`${label} completed.`);
        return result;
      } catch (error) {
        qaStatus(`${label} failed: ${error.message}`);
        showError(error);
        return null;
      }
    }

    async function loadQAQueue() {
      const data = await api(`/api/quality/qa/queue?include_completed=${$("#qa-include-completed").checked}`);
      const rows = data.cases || [];
      const tableRows = fillTableWithIds("#qa-queue", rows.map((row) => [
        `${row.reference} (#${row.repair_record_id})`, row.device || "unidentified",
        row.verification_verdict || "not_run", row.qa_status,
      ]), rows.map((row) => row.qa_review_id || row.repair_record_id));
      tableRows.forEach((tr, index) => {
        tr.dataset.recordId = String(rows[index].repair_record_id);
      });
      qaStatus(data.status === "no_eligible_cases"
        ? "No eligible cases: QA requires a recorded verification or a technician-ready repair record."
        : `QA queue loaded: ${data.count} case(s).`);
      return data;
    }

    function renderChecklist(detail) {
      const host = $("#qa-checklist");
      host.replaceChildren();
      const items = detail.checklist || [];
      if (!items.length) {
        host.textContent = "No checklist was rendered for this review.";
        return;
      }
      const table = document.createElement("table");
      const head = document.createElement("thead");
      head.innerHTML = "<tr><th>Check</th><th>Status</th><th>Evidence</th><th>Notes</th><th></th></tr>";
      const body = document.createElement("tbody");
      items.forEach((item) => {
        const tr = document.createElement("tr");
        tr.dataset.itemId = String(item.id);
        const label = document.createElement("td");
        label.textContent = `${item.key} (${item.category})${item.required ? " *" : ""}`;
        const statusCell = document.createElement("td");
        const select = document.createElement("select");
        ["needs_review", "pass", "fail", "n/a"].forEach((value) => {
          select.appendChild(new Option(value, value, false, item.status === value));
        });
        statusCell.appendChild(select);
        const evidenceCell = document.createElement("td");
        const evidence = document.createElement("input");
        evidence.value = item.evidence_ref || "";
        evidence.placeholder = "evidence reference";
        evidenceCell.appendChild(evidence);
        const notesCell = document.createElement("td");
        const notes = document.createElement("input");
        notes.value = item.notes || "";
        notes.placeholder = "redacted note";
        notesCell.appendChild(notes);
        const actionCell = document.createElement("td");
        const save = document.createElement("button");
        save.textContent = "Save";
        save.className = "secondary";
        save.dataset.saveItem = String(item.id);
        actionCell.appendChild(save);
        tr.append(label, statusCell, evidenceCell, notesCell, actionCell);
        body.appendChild(tr);
      });
      table.append(head, body);
      host.appendChild(table);
      const checklist = detail.checklist_status || {};
      const summary = document.createElement("p");
      summary.className = "muted";
      summary.textContent = `Checklist: ${checklist.status || "unknown"} · score ${checklist.score_percent ?? "n/a"}% · ${checklist.message || "ready for review"}`;
      host.appendChild(summary);
    }

    async function loadQAReview(reviewId) {
      const detail = await api(`/api/quality/qa/review/${reviewId}`);
      state.quality.reviewId = Number(reviewId);
      $("#qa-review-id").value = String(reviewId);
      $("#qa-review").textContent = pretty(detail);
      renderChecklist(detail);
      qaStatus(`QA review #${reviewId} loaded. Checklist evidence is required before a pass signoff.`);
      return detail;
    }

    async function refreshDefects() {
      const defects = await api("/api/quality/defects?limit=50");
      const rows = defects || [];
      const tableRows = fillTableWithIds("#qa-defects", rows.map((row) => [
        row.id, row.repair_record_id, row.severity, row.status, row.reason, "",
      ]), rows.map((row) => row.id));
      tableRows.forEach((tr, index) => {
        if (rows[index].status === "resolved") return;
        const button = document.createElement("button");
        button.textContent = "Resolve";
        button.className = "secondary";
        button.dataset.resolveDefect = String(rows[index].id);
        tr.lastElementChild.appendChild(button);
      });
      if (!rows.length) {
        $("#qa-defects").innerHTML = '<tr><td colspan="6">No defects recorded.</td></tr>';
      }
    }

    function qaReviewId() {
      if (!state.quality.reviewId) {
        showError(new Error("Load or select a QA review first."));
        return null;
      }
      return state.quality.reviewId;
    }

    async function refreshQuality() {
      const capabilities = await api("/api/quality/capabilities");
      state.quality.capabilities = capabilities;
      await loadQAQueue();
      await loadCases();
      await loadExports();
      await loadMetrics();
      await refreshDefects();
      qaStatus(`Quality workspace ready. Audit chain: ${(capabilities.audit_chain || {}).status || "unknown"}. ${capabilities.safety || ""}`);
    }

    function qaDefectPayload() {
      return {
        reason: $("#qa-justification").value,
        severity: $("#qa-severity").value,
        corrective_action: $("#qa-corrective").value,
        evidence_ref: $("#qa-evidence").value || null,
      };
    }

    async function loadCases() {
      const query = new URLSearchParams();
      [["device", "#ci-device"], ["category", "#ci-category"], ["symptom", "#ci-symptom"],
       ["finding", "#ci-finding"], ["action", "#ci-action"],
       ["date_from", "#ci-date-from"], ["date_to", "#ci-date-to"]].forEach(([key, selector]) => {
        const value = $(selector).value.trim();
        if (value) query.set(key, value);
      });
      const data = await api(`/api/quality/cases?${query.toString()}`);
      fillTableWithIds("#ci-results", (data.cases || []).map((row) => [
        `${row.reference || row.id} (#${row.id})`, row.model || row.manufacturer || "unidentified",
        row.category, row.verification_outcome, row.qa_outcome,
      ]), (data.cases || []).map((row) => row.id));
      if (!data.cases || !data.cases.length) {
        $("#ci-results").innerHTML = '<tr><td colspan="5">No indexed cases match the filters.</td></tr>';
      }
      qaStatus(data.status === "no_cases_found"
        ? "No indexed cases found. Index a completed repair record from stored evidence."
        : `Case search loaded: ${data.scope.record_count} case(s).`);
    }

    async function loadCase(caseId) {
      const data = await api(`/api/quality/case/${caseId}`);
      state.quality.caseId = Number(caseId);
      state.quality.sourceCaseId = Number(caseId);
      $("#ci-detail").textContent = pretty(data);
      qaStatus(`Case #${caseId} loaded. Select “Find similar cases” to inspect transparent match reasons.`);
    }

    async function loadSimilar() {
      if (!state.quality.sourceCaseId) {
        showError(new Error("Select a case first."));
        return;
      }
      const data = await api(`/api/quality/case/${state.quality.sourceCaseId}/similar`);
      const host = $("#ci-similar-list");
      host.replaceChildren();
      if (data.status === "insufficient_evidence") {
        host.textContent = data.message;
        return;
      }
      if (!data.suggestions || !data.suggestions.length) {
        host.textContent = data.message || "No similar cases found.";
        return;
      }
      const table = document.createElement("table");
      const head = document.createElement("thead");
      head.innerHTML = "<tr><th>Case</th><th>Score</th><th>Match reasons</th><th>Feedback</th></tr>";
      const body = document.createElement("tbody");
      data.suggestions.forEach((item) => {
        const tr = document.createElement("tr");
        const caseCell = document.createElement("td");
        caseCell.textContent = `${item.reference || item.id} (#${item.id})`;
        const scoreCell = document.createElement("td");
        scoreCell.textContent = `${item.score}%`;
        const reasonsCell = document.createElement("td");
        reasonsCell.textContent = (item.match_reasons || []).join(" · ");
        const feedbackCell = document.createElement("td");
        ["helpful", "not_helpful", "relevant"].forEach((rating) => {
          const button = document.createElement("button");
          button.textContent = rating;
          button.className = "secondary";
          button.dataset.feedbackCase = String(item.id);
          button.dataset.feedbackRating = rating;
          feedbackCell.appendChild(button);
        });
        tr.append(caseCell, scoreCell, reasonsCell, feedbackCell);
        body.appendChild(tr);
      });
      table.append(head, body);
      host.appendChild(table);
      const label = document.createElement("p");
      label.className = "muted";
      label.textContent = data.label || "Historical patterns only; not confirmed diagnoses.";
      host.appendChild(label);
      qaStatus(`Similar cases loaded: ${data.suggestions.length} evidence-linked pattern(s).`);
    }

    async function loadCompliance() {
      const record = Number($("#co-record").value);
      if (!record) {
        showError(new Error("Enter a repair record ID."));
        return;
      }
      const [completeness, timeline] = await Promise.all([
        api(`/api/quality/compliance/completeness/${record}`),
        api(`/api/quality/compliance/timeline/${record}`),
      ]);
      $("#co-completeness").textContent = pretty(completeness);
      $("#co-timeline").textContent = pretty(timeline);
      qaStatus(`Compliance loaded: ${completeness.overall} · ${timeline.record_count} timeline event(s).`);
    }

    async function loadExports() {
      const exports = await api("/api/quality/compliance/exports?limit=20");
      $("#co-exports").textContent = exports.length ? pretty(exports) : "No compliance exports recorded.";
    }

    function analyticsFilters() {
      const params = new URLSearchParams();
      [["date_from", "#an-date-from"], ["date_to", "#an-date-to"], ["device", "#an-device"],
       ["category", "#an-category"], ["outcome", "#an-outcome"], ["qa_status", "#an-qa"]]
        .forEach(([key, selector]) => {
          const value = $(selector).value.trim();
          if (value) params.set(key, value);
        });
      return params;
    }

    async function loadMetrics() {
      const data = await api(`/api/quality/analytics?${analyticsFilters().toString()}`);
      $("#an-metrics").textContent = pretty(data);
      qaStatus(data.status === "insufficient_data"
        ? "Insufficient analytics data for the current filters; no values were inferred."
        : `Analytics loaded from ${data.scope.record_count} case record(s).`);
      return data;
    }

    $("#qa-refresh").addEventListener("click", () => loadQAQueue().catch(showError));
    $("#qa-create-review").addEventListener("click", async () => {
      const recordId = Number($("#qa-record-id").value);
      if (!recordId) return showError(new Error("Enter a repair record ID or select a QA queue row."));
      const result = await qaAction("Create review", "/api/quality/qa/review",
        qaPayload({ repair_record_id: recordId, notes: $("#qa-justification").value || null }));
      if (result) {
        await loadQAQueue().catch(() => {});
        await loadQAReview(result.id);
      }
    });
    $("#qa-load-review").addEventListener("click", () => {
      const value = Number($("#qa-review-id").value);
      if (!value) return showError(new Error("Enter a QA review ID."));
      loadQAReview(value).catch(showError);
    });
    $("#qa-queue").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr || !tr.dataset.id) return;
      if (tr.dataset.recordId) $("#qa-record-id").value = tr.dataset.recordId;
      loadQAReview(tr.dataset.id).catch(showError);
    });
    $("#qa-start-review").addEventListener("click", async () => {
      const id = qaReviewId();
      if (id) {
        const result = await qaAction("Start review", `/api/quality/qa/review/${id}/start`, qaPayload());
        if (result) await loadQAReview(id);
      }
    });
    $("#qa-checklist").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-save-item]");
      if (!button || !state.quality.reviewId) return;
      const tr = button.closest("tr");
      const selects = tr.querySelectorAll("select, input");
      const result = await qaAction("Save checklist item",
        `/api/quality/qa/review/${state.quality.reviewId}/item`,
        qaPayload({
          item_id: Number(button.dataset.saveItem),
          status: selects[0].value,
          evidence_ref: selects[1].value || null,
          notes: selects[2].value || null,
        }));
      if (result) await loadQAReview(state.quality.reviewId);
    });
    $("#qa-signoff").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const decision = $("#qa-decision").value;
      if (!decision) return showError(new Error("Select a QA decision."));
      const payload = qaPayload({
        decision,
        justification: $("#qa-justification").value,
        evidence_ref: $("#qa-evidence").value || null,
      });
      if (decision === "qa_failed" || decision === "qa_conditional") payload.defect = qaDefectPayload();
      const result = await qaAction("Record signoff", `/api/quality/qa/review/${id}/signoff`, payload);
      if (result) {
        await loadQAReview(id);
        await loadQAQueue().catch(() => {});
        await refreshDefects().catch(() => {});
      }
    });
    $("#qa-defect").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const result = await qaAction("Create defect", `/api/quality/qa/review/${id}/defect`,
        qaPayload(qaDefectPayload()));
      if (result) await refreshDefects().catch(() => {});
    });
    $("#qa-reopen").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const result = await qaAction("Reopen case", `/api/quality/qa/review/${id}/reopen`,
        qaPayload(qaDefectPayload()));
      if (result) {
        await loadQAReview(id);
        await refreshDefects().catch(() => {});
      }
    });
    $("#qa-override").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const newStatus = $("#qa-override-status").value;
      if (!newStatus) return showError(new Error("Select an override target status."));
      const result = await qaAction("Record override", `/api/quality/qa/review/${id}/override`,
        qaPayload({ new_status: newStatus, justification: $("#qa-justification").value,
                    evidence_ref: $("#qa-evidence").value || null, role: "qa_lead" }));
      if (result) await loadQAReview(id);
    });
    $("#qa-report").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      await qaAction("Export QA report", `/api/quality/qa/review/${id}/report`,
        qaPayload({ format: "html", role: "qa_lead" }));
    });
    $("#qa-defects").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-resolve-defect]");
      if (!button) return;
      const result = await qaAction("Resolve defect",
        `/api/quality/qa/defect/${button.dataset.resolveDefect}/resolve`,
        qaPayload({ note: "Resolved from QA workspace." }));
      if (result) await refreshDefects().catch(() => {});
    });
    $("#qa-defects-refresh").addEventListener("click", () => refreshDefects().catch(showError));

    $("#ci-search").addEventListener("click", () => loadCases().catch(showError));
    $("#ci-results").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr || !tr.dataset.id) return;
      loadCase(tr.dataset.id).catch(showError);
    });
    $("#ci-index").addEventListener("click", async () => {
      const record = Number($("#ci-index-record").value);
      if (!record) return showError(new Error("Enter a repair record ID to index."));
      const result = await qaAction("Index case", "/api/quality/case/index", qaPayload({ repair_record_id: record }));
      if (result) {
        await loadCases().catch(() => {});
        await loadCase(result.id).catch(() => {});
      }
    });
    $("#ci-similar").addEventListener("click", () => loadSimilar().catch(showError));
    $("#ci-similar-list").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-feedback-case]");
      if (!button || !state.quality.sourceCaseId) return;
      await qaAction("Record feedback", `/api/quality/case/${button.dataset.feedbackCase}/feedback`,
        qaPayload({ source_case_id: state.quality.sourceCaseId, rating: button.dataset.feedbackRating,
                    note: "Feedback recorded from QA workspace." }));
      await loadSimilar().catch(() => {});
    });

    $("#co-load").addEventListener("click", () => loadCompliance().catch(showError));
    $("#co-export").addEventListener("click", async () => {
      if (!$("#co-redaction").checked) {
        return showError(new Error("Confirm redaction acknowledgement before exporting."));
      }
      const formats = ["html", "pdf", "json", "csv"].filter((format) => $(`#co-${format}`).checked);
      if (!formats.length) return showError(new Error("Select at least one export format."));
      const scopeType = $("#co-scope").value;
      const payload = qaPayload({
        scope_type: scopeType,
        scope_value: $("#co-scope-value").value || (scopeType === "case" ? $("#co-record").value : "range"),
        formats,
        redaction_acknowledged: true,
        date_from: $("#co-date-from").value || null,
        date_to: $("#co-date-to").value || null,
        role: "compliance",
      });
      const result = await qaAction("Generate compliance package", "/api/quality/compliance/export", payload);
      if (result) await loadExports().catch(() => {});
    });
    $("#an-load").addEventListener("click", () => loadMetrics().catch(showError));
    $("#an-drill").addEventListener("click", async () => {
      const payload = qaPayload({
        metric_key: $("#an-drill-metric").value,
        value: $("#an-drill-value").value || null,
      });
      try {
        const data = await api("/api/quality/analytics/drilldown", {
          method: "POST", body: JSON.stringify(payload),
        });
        fillTableWithIds("#an-drill-results", (data.cases || []).map((row) => [
          `${row.reference} (#${row.repair_record_id})`, row.device || "unidentified",
          row.status, row.created_at,
        ]), (data.cases || []).map((row) => row.repair_record_id));
        if (!data.cases || !data.cases.length) {
          $("#an-drill-results").innerHTML = '<tr><td colspan="4">No underlying case records available.</td></tr>';
        }
        qaStatus(`Drill-down loaded: ${data.cases?.length || 0} case(s).`);
      } catch (error) {
        qaStatus(`Drill-down unavailable: ${error.message}`);
        showError(error);
      }
    });

    // ---------------------------------------------------------------- Phase 11
    function secStatus(text) { $("#sec-status").textContent = text; }
    function secBackupStatus(text) { $("#sec-backup-status").textContent = text; }

    function applyAdminPermissions(identity) {
      const perms = new Set((identity && identity.permissions) || []);
      state.security.permissions = perms;
      $("#sec-identity").textContent = identity && identity.actor
        ? `Signed in as ${identity.actor} (${identity.role}); auth: ${identity.auth_mode}.`
        : "Session: not authenticated";
      $("#admin").querySelectorAll("[data-permission]").forEach((button) => {
        const permission = button.dataset.permission;
        const allowed = perms.has(permission);
        button.disabled = !allowed;
        button.title = allowed ? "" : `Requires ${permission} permission`;
      });
      return perms;
    }

    async function refreshAuth() {
      const data = await api("/api/auth/status");
      $("#sec-auth-status").textContent = pretty(data);
      const boot = data.bootstrap_allowed === true;
      $("#sec-bootstrap").style.display = boot ? "block" : "none";
      $("#sec-login-box").style.display = boot ? "none" : "block";
      $("#sec-password-box").style.display = (!boot && sessionToken()) ? "block" : "none";
      return data;
    }

    async function refreshUsers() {
      const rows = await api("/api/admin/users");
      fillTable($("#sec-users"), rows.map((row) => [
        row.id, row.username, row.role, row.is_active ? "yes" : "no", row.last_login_at || "never",
      ]));
      return rows;
    }

    async function refreshBackups() {
      const rows = await api("/api/admin/backups");
      const ids = rows.map((row) => row.id);
      fillTableWithIds("#sec-backups", rows.map((row) => [
        row.id, row.created_at, row.status, row.db_version,
      ]), ids);
      if (state.security.selectedBackup && !ids.includes(state.security.selectedBackup)) {
        state.security.selectedBackup = null;
      }
      return rows;
    }

    async function refreshAdmin() {
      applyAdminPermissions(null);
      await refreshAuth();
      try {
        const caps = await api("/api/security/capabilities");
        secStatus(pretty({
          service: caps.service, version: caps.version, app_version: caps.app_version,
          auth_mode: caps.auth_mode, bootstrap_required: caps.bootstrap_required,
          roles: caps.roles, device_modification: caps.device_modification,
          imei_tracking: caps.imei_tracking, password_algorithm: caps.password_algorithm,
          session_token_storage: caps.session_token_storage,
        }));
      } catch (error) {
        secStatus(`Capabilities unavailable: ${error.message}`);
      }
      if (!sessionToken()) {
        secStatus(`${$("#sec-status").textContent}\n\nSign in or bootstrap to load administrative data.`);
        $("#sec-roles").textContent = "Sign in to load roles.";
        $("#sec-settings").textContent = "Sign in to load settings.";
        $("#sec-secrets").textContent = "Sign in to load secret status.";
        $("#sec-health").textContent = "Sign in to run readiness checks.";
        $("#sec-audit").textContent = "Sign in to load audit events.";
        $("#sec-users").innerHTML = '<tr><td colspan="5">Sign in to load users.</td></tr>';
        $("#sec-backups").innerHTML = '<tr><td colspan="4">Sign in to load backups.</td></tr>';
        return;
      }
      try {
        applyAdminPermissions(await api("/api/auth/permissions"));
      } catch (error) {
        secStatus(`${$("#sec-status").textContent}\n\nSession unavailable: ${error.message}`);
        return;
      }
      try {
        const [roles, settings, secrets, health] = await Promise.all([
          api("/api/admin/roles"), api("/api/admin/settings"),
          api("/api/admin/secrets"), api("/api/admin/health"),
        ]);
        $("#sec-roles").textContent = pretty(roles);
        $("#sec-settings").textContent = pretty(settings);
        $("#sec-secrets").textContent = pretty(secrets);
        $("#sec-health").textContent = pretty(health);
        const names = roles.map((item) => item.role);
        for (const selector of ["#sec-new-role", "#sec-new-user-role"]) {
          const el = $(selector);
          const current = el.value;
          el.replaceChildren(...names.map((name) => new Option(name, name)));
          if (names.includes(current)) el.value = current;
        }
        await refreshUsers();
        await refreshBackups();
      } catch (error) {
        secStatus(`${$("#sec-status").textContent}\n\nAdministrative data unavailable: ${error.message}`);
      }
    }

    function adminLoadError(error) {
      secStatus(`Unable to load administration: ${error.message}`);
      showError(error);
    }

    document.querySelector('[data-goto="admin"]').addEventListener("click", () => refreshAdmin().catch(adminLoadError));
    $("#sec-load").addEventListener("click", () => refreshAdmin().catch(adminLoadError));

    $("#sec-boot").addEventListener("click", async () => {
      try {
        const result = await api("/api/auth/bootstrap", {
          method: "POST",
          body: JSON.stringify({
            username: $("#sec-boot-user").value.trim(),
            password: $("#sec-boot-pass").value,
            display_name: "Local Administrator",
          }),
        });
        setSessionToken(result.token);
        $("#sec-boot-pass").value = "";
        $("#sec-boot-user").value = "";
        await refreshAdmin();
        secStatus("Local administrator created and signed in. Store the password securely.");
      } catch (error) { showError(error); }
    });

    $("#sec-login").addEventListener("click", async () => {
      try {
        const result = await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({
            username: $("#sec-login-user").value.trim(),
            password: $("#sec-login-pass").value,
          }),
        });
        setSessionToken(result.token);
        $("#sec-login-pass").value = "";
        await refreshAdmin();
      } catch (error) { showError(error); }
    });

    $("#sec-logout").addEventListener("click", async () => {
      try { await api("/api/auth/logout", { method: "POST", body: "{}" }); } catch (error) { /* local cleanup still applies */ }
      setSessionToken(null);
      state.security.selectedBackup = null;
      await refreshAdmin().catch(() => {});
    });

    $("#sec-pw-change").addEventListener("click", async () => {
      try {
        const result = await api("/api/auth/password", {
          method: "POST",
          body: JSON.stringify({
            current_password: $("#sec-pw-current").value,
            new_password: $("#sec-pw-new").value,
          }),
        });
        $("#sec-pw-current").value = "";
        $("#sec-pw-new").value = "";
        setSessionToken(null);
        secStatus(`Password changed. ${result.sessions_invalidated} session(s) invalidated; sign in again.`);
        await refreshAuth();
      } catch (error) { showError(error); }
    });

    $("#sec-user-create").addEventListener("click", async () => {
      try {
        await api("/api/admin/users", {
          method: "POST",
          body: JSON.stringify({
            username: $("#sec-new-user").value.trim(),
            password: $("#sec-new-pass").value,
            role: $("#sec-new-role").value,
          }),
        });
        $("#sec-new-user").value = "";
        $("#sec-new-pass").value = "";
        await refreshUsers();
      } catch (error) { showError(error); }
    });

    $("#sec-user-role").addEventListener("click", async () => {
      const id = Number($("#sec-target-user").value);
      if (!id) return showError(new Error("Enter a user ID."));
      try {
        await api(`/api/admin/users/${id}/role`, {
          method: "POST",
          body: JSON.stringify({ new_role: $("#sec-new-user-role").value }),
        });
        await refreshUsers();
      } catch (error) { showError(error); }
    });

    async function setUserActive(active) {
      const id = Number($("#sec-target-user").value);
      if (!id) return showError(new Error("Enter a user ID."));
      try {
        await api(`/api/admin/users/${id}/status`, {
          method: "POST",
          body: JSON.stringify({ is_active: active }),
        });
        await refreshUsers();
      } catch (error) { showError(error); }
    }
    $("#sec-user-disable").addEventListener("click", () => setUserActive(false));
    $("#sec-user-enable").addEventListener("click", () => setUserActive(true));

    $("#sec-user-reset").addEventListener("click", async () => {
      const id = Number($("#sec-reset-user").value);
      if (!id) return showError(new Error("Enter a user ID."));
      try {
        const result = await api(`/api/admin/users/${id}/reset-password`, {
          method: "POST",
          body: JSON.stringify({ new_password: $("#sec-reset-pass").value }),
        });
        $("#sec-reset-pass").value = "";
        secStatus(`Password reset for user #${id}; ${result.sessions_invalidated} session(s) invalidated.`);
      } catch (error) { showError(error); }
    });

    $("#sec-perm-set").addEventListener("click", async () => {
      try {
        await api(`/api/admin/roles/${encodeURIComponent($("#sec-perm-role").value.trim())}/permission`, {
          method: "POST",
          body: JSON.stringify({
            permission: $("#sec-perm-name").value.trim(),
            enabled: $("#sec-perm-enabled").checked,
          }),
        });
        $("#sec-roles").textContent = pretty(await api("/api/admin/roles"));
      } catch (error) { showError(error); }
    });

    $("#sec-setting-set").addEventListener("click", async () => {
      const key = $("#sec-setting-key").value.trim();
      const raw = $("#sec-setting-value").value;
      let value = raw;
      if (raw.toLowerCase() === "true") value = true;
      else if (raw.toLowerCase() === "false") value = false;
      else if (raw !== "" && Number.isFinite(Number(raw))) value = Number(raw);
      try {
        await api("/api/admin/settings", {
          method: "POST",
          body: JSON.stringify({ key, value }),
        });
        $("#sec-setting-value").value = "";
        $("#sec-settings").textContent = pretty(await api("/api/admin/settings"));
      } catch (error) { showError(error); }
    });

    $("#sec-support").addEventListener("click", async () => {
      try {
        const result = await api("/api/admin/support-bundle", { method: "POST", body: "{}" });
        secStatus(`${$("#sec-status").textContent}\n\nSupport bundle: ${result.path}`);
      } catch (error) { showError(error); }
    });

    $("#sec-backup-create").addEventListener("click", async () => {
      try {
        secBackupStatus("Creating backup…");
        const result = await api("/api/admin/backups", {
          method: "POST",
          body: JSON.stringify({ label: $("#sec-backup-label").value }),
        });
        $("#sec-backup-label").value = "";
        secBackupStatus(`Backup #${result.id} created.`);
        await refreshBackups();
      } catch (error) { secBackupStatus(`Backup failed: ${error.message}`); showError(error); }
    });

    $("#sec-backups").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr || !tr.dataset.id) return;
      $("#sec-backups").querySelectorAll("tbody tr").forEach((row) => row.classList.remove("selected"));
      tr.classList.add("selected");
      state.security.selectedBackup = Number(tr.dataset.id);
      secBackupStatus(`Selected backup #${state.security.selectedBackup}.`);
    });

    $("#sec-backup-validate").addEventListener("click", async () => {
      if (!state.security.selectedBackup) return secBackupStatus("Select a backup first.");
      try {
        const result = await api(`/api/admin/backups/${state.security.selectedBackup}/validate`, {
          method: "POST", body: "{}",
        });
        secBackupStatus(`Validation: ${result.status}; ${result.checked_files}/${result.expected_files} files checked.${result.issues?.length ? `\nIssues: ${result.issues.join("; ")}` : ""}`);
      } catch (error) { secBackupStatus(`Validation failed: ${error.message}`); showError(error); }
    });

    $("#sec-backup-restore").addEventListener("click", async () => {
      if (!state.security.selectedBackup) return secBackupStatus("Select a backup first.");
      if (!$("#sec-backup-confirm").checked) {
        return secBackupStatus("Restore blocked: explicit confirmation is required.");
      }
      try {
        secBackupStatus("Restoring…");
        const result = await api(`/api/admin/backups/${state.security.selectedBackup}/restore`, {
          method: "POST", body: JSON.stringify({ confirm: true }),
        });
        secBackupStatus(`Restore ${result.status}: ${pretty(result)}`);
        $("#sec-backup-confirm").checked = false;
        await refreshAdmin();
      } catch (error) { secBackupStatus(`Restore failed: ${error.message}`); showError(error); }
    });

    $("#sec-audit-load").addEventListener("click", async () => {
      try { $("#sec-audit").textContent = pretty(await api("/api/admin/audit")); }
      catch (error) { $("#sec-audit").textContent = `Unavailable: ${error.message}`; showError(error); }
    });

    $("#sec-audit-verify").addEventListener("click", async () => {
      try { $("#sec-audit").textContent = pretty(await api("/api/admin/audit/verify")); }
      catch (error) { $("#sec-audit").textContent = `Unavailable: ${error.message}`; showError(error); }
    });

    // ------------------------------------------------------------ dashboard
    const DASH_COLORS = ["#3d8bfd", "#3ed372", "#f5b94c", "#8a6df0", "#d8ad5d", "#5ec6d6", "#ff6b6b"];

    function dashEscape(value) {
      return String(value ?? "").replace(/[&<>"']/g, (char) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
      }[char]));
    }

    async function dashFetch(path, options = {}) {
      try {
        return await api(path, options);
      } catch (error) {
        if (/session expired/i.test(error.message || "")) return await api(path, options);
        throw error;
      }
    }

    function dashTime(value) {
      if (!value) return "Unknown";
      const date = new Date(value);
      return Number.isNaN(date.valueOf())
        ? String(value)
        : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    }

    function dashClock() {
      const now = new Date();
      $("#dash-clock").textContent = now.toLocaleString([], {
        weekday: "short", day: "2-digit", month: "short", year: "numeric",
        hour: "2-digit", minute: "2-digit",
      });
    }

    function dashSetText(id, value) {
      const element = document.getElementById(id);
      if (element) element.textContent = String(value ?? "—");
    }

    function dashPanelMessage(selector, message, error = false) {
      const element = $(selector);
      if (!element) return;
      element.replaceChildren();
      const paragraph = document.createElement("p");
      paragraph.className = error ? "dash-error dash-empty" : "dash-empty";
      paragraph.textContent = message;
      element.appendChild(paragraph);
    }

    async function dashApplyPermissions() {
      try {
        const identity = await dashFetch("/api/auth/permissions");
        state.security.permissions = new Set(identity.permissions || []);
        $("#dash-user").textContent = identity.actor
          ? `${identity.actor} · ${identity.role}` : "Sign in / profile";
      } catch (error) {
        state.security.permissions = new Set();
        $("#dash-user").textContent = "Sign in / profile";
      }
      document.querySelectorAll("[data-dash-permission]").forEach((button) => {
        const allowed = state.security.permissions.has(button.dataset.dashPermission);
        button.disabled = !allowed;
        button.title = allowed ? "" : `Requires ${button.dataset.dashPermission} permission`;
      });
    }

    const DASH_OPEN_PLAN_STATUSES = new Set([
      "planned", "preflight_passed", "blocked", "confirmed", "in_progress",
      "awaiting_verification",
    ]);

    function dashRenderPending(plans, queue) {
      const host = $("#dash-pending-list");
      if (!host) return;
      host.replaceChildren();
      if (plans === null && queue === null) {
        dashSetText("dash-pending-count", "Unavailable");
        return dashPanelMessage("#dash-pending-list", "Open work is not available for your role.", true);
      }
      const openPlans = (plans || []).filter((plan) =>
        DASH_OPEN_PLAN_STATUSES.has(String(plan.status || "").toLowerCase()));
      const cases = (queue && queue.cases) || [];
      const items = [
        ...openPlans.map((plan) => ({
          tab: "repair",
          title: `Repair plan #${plan.id}`,
          detail: `${plan.status} · ${(plan.actions || []).length} action(s) · ${dashTime(plan.created_at)}`,
        })),
        ...cases.map((row) => ({
          tab: "quality",
          title: `QA ${row.reference || `#${row.repair_record_id}`}`,
          detail: `${row.qa_status || "not started"} · ${row.device || "unidentified device"}`,
        })),
      ];
      dashSetText("dash-pending-count", items.length ? `${items.length} open` : "None open");
      if (!items.length) {
        return dashPanelMessage("#dash-pending-list",
          "No open repair plan or QA case. Create a plan in the Technician Workspace.");
      }
      items.slice(0, 6).forEach((item) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "dash-pending-row";
        button.innerHTML = `<b>${dashEscape(item.title)}</b><small>${dashEscape(item.detail)}</small>`;
        button.addEventListener("click", () => showTab(item.tab));
        host.appendChild(button);
      });
      if (items.length > 6) {
        const more = document.createElement("p");
        more.className = "dash-muted";
        more.textContent = `${items.length - 6} more open item(s).`;
        host.appendChild(more);
      }
    }

    function dashRenderKpis(kpis) {
      const map = {
        devices: kpis.connected_devices, firmware: kpis.firmware_packages,
        verified: kpis.verified_files, issues: kpis.issues_found,
        activity: kpis.recent_activity,
      };
      Object.entries(map).forEach(([key, item]) => {
        dashSetText(`dash-kpi-${key}`, item?.value ?? "—");
        dashSetText(`dash-kpi-${key}-sub`, item?.subvalue ?? "Unavailable");
        const card = document.getElementById(`dash-kpi-${key}`)?.closest(".dash-card");
        if (card) card.title = item?.context || "";
      });
    }

    function dashRenderDevice(device) {
      if (!device || !device.connected) {
        dashSetText("dash-device-state", "Disconnected");
        dashSetText("dash-phone-model", "No device");
        dashSetText("dash-phone-sub", "Connect an Android device over USB or Wi-Fi ADB");
        dashPanelMessage(
          "#dash-device-details",
          device?.instructions || "No device is connected over USB or Wi-Fi ADB. No stale device metrics are displayed."
        );
        dashSetText("dash-battery-label", "Not available");
        dashSetText("dash-temp-label", "Not available");
        $("#dash-battery-bar").style.width = "0%";
        $("#dash-temp-bar").style.width = "0%";
        $("#dash-device-diagnostics").disabled = !state.security.permissions.has("diagnostics.run");
        return;
      }
      const info = device.device || {};
      dashSetText("dash-device-state", `Online · ${info.mode || "adb"}`);
      dashSetText("dash-phone-model", `${info.manufacturer || ""} ${info.model || ""}`.trim() || "Connected device");
      dashSetText("dash-phone-sub", "Generic visual · metadata not model-verified");
      const labels = [
        ["Manufacturer", info.manufacturer], ["Model", info.model],
        ["Model ID", info.model_identifier], ["Android", info.android_version],
        ["Build", info.build], ["Security patch", info.security_patch],
        ["Chipset", info.chipset], ["RAM", info.ram], ["Storage", info.storage],
      ];
      $("#dash-device-details").innerHTML = labels.map(([label, value]) => {
        const shown = value === null || value === undefined || value === "" ? "Unavailable" : value;
        return `<div><span>${dashEscape(label)}</span><b title="${dashEscape(value ?? "")}">${dashEscape(shown)}</b></div>`;
      }).join("");
      const battery = String(device.metrics?.battery_level || "").replace("%", "");
      const batteryValue = Number(battery);
      const temperature = Number(device.metrics?.temperature_c);
      dashSetText("dash-battery-label", Number.isFinite(batteryValue) ? `${batteryValue}%` : "Not available");
      dashSetText("dash-temp-label", Number.isFinite(temperature) ? `${temperature} °C` : "Not available");
      $("#dash-battery-bar").style.width = `${Number.isFinite(batteryValue) ? Math.max(0, Math.min(100, batteryValue)) : 0}%`;
      $("#dash-temp-bar").style.width = `${Number.isFinite(temperature) ? Math.max(0, Math.min(100, temperature)) : 0}%`;
    }

    function dashRenderConnectivity(data) {
      state.dashboard.connectivity = data || null;
      const transports = (data && data.transports) || [];
      const devices = (data && data.devices) || [];
      const badges = $("#dash-transport-badges");
      badges.replaceChildren();
      if (!transports.length) {
        dashPanelMessage("#dash-transport-badges", "No transport information.");
      } else {
        badges.innerHTML = transports.map((item) => connBadge(item.status, item.status)).join("");
      }
      dashSetText("dash-connectivity-state", devices.length
        ? `${devices.length} endpoint${devices.length === 1 ? "" : "s"}` : "No endpoint");
      const details = $("#dash-connectivity-details");
      if (!transports.length && !devices.length) {
        dashPanelMessage("#dash-connectivity-details", "No connection evidence is available.");
        return;
      }
      const rows = [
        ["Wi-Fi ADB", transports.find((item) => item.transport === "wifi_adb")?.status || "unknown"],
        ["USB", transports.find((item) => item.transport === "usb")?.status || "unknown"],
        ["Bluetooth", transports.find((item) => item.transport === "bluetooth")?.status || "unknown"],
        ["Endpoints", String(devices.length)],
      ];
      details.innerHTML = rows.map(([label, value]) =>
        `<div><span>${dashEscape(label)}</span><b>${dashEscape(value)}</b></div>`
      ).join("");
    }

    function dashRenderBars(brands) {
      const top = 10, bottom = 22, left = 30, height = 170, width = 520;
      const usable = height - bottom - top;
      const values = (brands || []).slice(0, 8);
      const max = Math.max(1, ...values.map((item) => item.count || 0));
      let markup = `<defs><linearGradient id="dashBarGradient" x1="0" y1="1" x2="0" y2="0"><stop offset="0%" stop-color="#1d5fc4"/><stop offset="100%" stop-color="#5aa4ff"/></linearGradient></defs>`;
      for (let index = 0; index <= 4; index += 1) {
        const y = top + usable * index / 4;
        markup += `<line class="grid" x1="${left}" y1="${y}" x2="${width - 6}" y2="${y}"/>`;
        markup += `<text x="4" y="${y + 3}">${Math.round(max * (4 - index) / 4)}</text>`;
      }
      const slot = (width - left - 10) / Math.max(1, values.length);
      values.forEach((brand, index) => {
        const barHeight = (brand.count / max) * usable;
        const x = left + index * slot + slot * 0.18;
        const y = top + usable - barHeight;
        const label = String(brand.name || "Unknown").slice(0, 9);
        markup += `<rect class="bar" x="${x}" y="${y}" width="${Math.max(8, slot * 0.64)}" height="${barHeight}" rx="3"><title>${dashEscape(brand.name)}: ${brand.count}</title></rect>`;
        markup += `<text x="${x}" y="${Math.max(top + 9, y - 3)}">${brand.count}</text>`;
        markup += `<text x="${x}" y="${height - 6}">${dashEscape(label)}</text>`;
      });
      if (!values.length) markup += `<text x="${width / 2}" y="${height / 2}" text-anchor="middle">No firmware records</text>`;
      const barsChart = $("#dash-brand-bars");
      const barsDesc = $("#dash-brand-bars-desc");
      barsChart.innerHTML = markup;
      if (barsDesc) {
        barsDesc.textContent = values.length
          ? values.map((item) => `${item.name}: ${item.count}`).join(", ")
          : "No firmware records in the selected period.";
        barsChart.appendChild(barsDesc);
      }
    }

    function dashRenderDonut(brands) {
      const values = (brands || []).slice(0, 7);
      const total = values.reduce((sum, item) => sum + (item.count || 0), 0);
      const circumference = 2 * Math.PI * 32;
      let offset = 0;
      let markup = `<circle cx="80" cy="80" r="32" fill="none" stroke="#1a264a" stroke-width="17"/>`;
      values.forEach((brand, index) => {
        const length = total ? (brand.count / total) * circumference : 0;
        markup += `<circle cx="80" cy="80" r="32" fill="none" stroke="${DASH_COLORS[index % DASH_COLORS.length]}" stroke-width="17" stroke-dasharray="${length} ${circumference - length}" stroke-dashoffset="${-offset}" transform="rotate(-90 80 80)"><title>${dashEscape(brand.name)}: ${brand.count}</title></circle>`;
        offset += length;
      });
      markup += `<text x="80" y="78" text-anchor="middle" fill="#e7efff" font-size="15">${total}</text>`;
      markup += `<text x="80" y="90" text-anchor="middle" fill="#8f9dc4" font-size="8">PACKAGES</text>`;
      const donutChart = $("#dash-brand-donut");
      const donutDesc = $("#dash-brand-donut-desc");
      donutChart.innerHTML = markup;
      if (donutDesc) {
        donutDesc.textContent = values.length
          ? values.map((item) => `${item.name}: ${item.percent}%`).join(", ")
          : "No firmware records in the selected period.";
        donutChart.appendChild(donutDesc);
      }
      $("#dash-brand-legend").innerHTML = values.map((brand, index) =>
        `<span><i style="background:${DASH_COLORS[index % DASH_COLORS.length]}"></i>${dashEscape(brand.name)} ${brand.percent}%</span>`
      ).join("");
    }

    function dashRenderAnalytics(analytics) {
      dashSetText("dash-analytics-total", analytics.total ?? 0);
      dashSetText("dash-analytics-status", analytics.status === "no_data" ? (analytics.message || "No data") : "by brand");
      dashRenderBars(analytics.brands || []);
      dashRenderDonut(analytics.brands || []);
      const brandSelect = $("#dash-fw-brand");
      const current = brandSelect.value;
      brandSelect.replaceChildren(new Option("All brands", ""));
      (analytics.brands || []).forEach((brand) => brandSelect.appendChild(new Option(brand.name, brand.name)));
      brandSelect.value = current;
    }

    function dashRenderHealth(health) {
      const score = health.score;
      const status = health.status || "unavailable";
      const ring = $("#dash-health-ring");
      const length = 251.3;
      ring.setAttribute("stroke-dasharray", `${Number.isFinite(score) ? score / 100 * length : 0} ${length}`);
      ring.setAttribute("stroke", status === "healthy" ? "#3ed372" : status === "warning" ? "#f5b94c" : status === "failed" ? "#ff6b6b" : "#65739c");
      dashSetText("dash-health-score", Number.isFinite(score) ? `${score}%` : "—");
      dashSetText("dash-health-label", health.overall_label || "Unavailable");
      dashSetText("dash-health-detail", `${(health.checks || []).filter((item) => item.status === "healthy").length} of ${(health.checks || []).length} checks healthy`);
      dashSetText("dash-health-formula", health.formula || "No scoring information.");
      const ready = $("#dash-ready");
      ready.className = `dash-ready ${status === "healthy" ? "" : status}`;
      ready.lastChild.textContent = status === "healthy" ? "System Ready" : health.overall_label || "System check";
      dashSetText("dash-health-status", status.replace("_", " "));
      const checks = $("#dash-health-checks");
      checks.replaceChildren();
      if (!(health.checks || []).length) return dashPanelMessage("#dash-health-checks", "No checks reported.");
      health.checks.forEach((check) => {
        const row = document.createElement("div");
        row.className = `dash-check ${dashEscape(check.status)}`;
        row.innerHTML = `<i aria-hidden="true"></i><span><b>${dashEscape(check.name)} · ${dashEscape(check.status.replace("_", " "))}</b><small>${dashEscape(check.detail || "")}</small></span>`;
        checks.appendChild(row);
      });
    }

    function dashRenderActivity(activity) {
      if (!(activity.items || []).length) return dashPanelMessage("#dash-activity-feed", activity.message || "No recorded activity.");
      const feed = $("#dash-activity-feed");
      feed.replaceChildren();
      activity.items.forEach((item) => {
        const row = document.createElement("div");
        row.className = `dash-feed-item ${dashEscape(item.severity || "info")}`;
        row.innerHTML = `<i aria-hidden="true"></i><span><b>${dashEscape(item.title)}</b><small>${dashEscape(item.detail || "")} · ${dashEscape(dashTime(item.timestamp))}</small></span>`;
        feed.appendChild(row);
      });
    }

    function dashRenderSummary(summary) {
      dashSetText("dash-summary-passed", summary.passed ?? 0);
      dashSetText("dash-summary-warnings", summary.warnings ?? 0);
      dashSetText("dash-summary-failed", summary.failed ?? 0);
      const box = $("#dash-summary-recommendations");
      box.replaceChildren();
      if (!(summary.recommendations || []).length) {
        return dashPanelMessage("#dash-summary-recommendations", summary.message || "No warning or failed results in this period.");
      }
      summary.recommendations.forEach((item) => {
        const row = document.createElement("div");
        row.className = "dash-recommendation";
        row.innerHTML = `<b>${dashEscape(item.title)}</b><small>${dashEscape(item.action)} · ${dashEscape(item.severity)}</small>`;
        box.appendChild(row);
      });
    }

    function dashRenderPerformance(performance) {
      const series = performance.series || {};
      const keys = [
        ["cpu_usage", "CPU usage", "#3d8bfd"],
        ["memory_usage", "Memory usage", "#3ed372"],
        ["temperature", "Temperature", "#f5b94c"],
      ];
      const populated = keys.some(([key]) => (series[key] || []).length);
      dashSetText("dash-performance-status", populated
        ? "Recorded samples only. CPU/memory are cumulative-since-boot percentages; temperature is °C on the shared axis."
        : (performance.message || "No telemetry samples recorded."));
      $("#dash-performance-legend").innerHTML = keys.map(([, label, color]) =>
        `<span><i style="background:${color}"></i>${label}</span>`).join("")
        + "<span class=\"dash-muted\">shared axis: % / °C</span>";
      const chart = $("#dash-performance-chart");
      const chartDesc = $("#dash-performance-desc");
      if (!populated) {
        chart.innerHTML = `<text x="450" y="100" text-anchor="middle">No recorded telemetry</text>`;
        if (chartDesc) {
          chartDesc.textContent = "No recorded telemetry samples.";
          chart.appendChild(chartDesc);
        }
        return;
      }
      const allPoints = keys.flatMap(([key]) => series[key] || []);
      const times = allPoints.map((item) => new Date(item.timestamp).valueOf())
        .filter((value) => Number.isFinite(value));
      const minTime = times.length ? Math.min(...times) : 0;
      const maxTime = times.length ? Math.max(...times) : 0;
      const xFor = (item) => {
        const time = new Date(item.timestamp).valueOf();
        if (!Number.isFinite(time) || maxTime === minTime) return 38 + 426;
        return 38 + (time - minTime) * 852 / (maxTime - minTime);
      };
      let markup = `<defs><linearGradient id="dashArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#3d8bfd" stop-opacity=".22"/><stop offset="100%" stop-color="#3d8bfd" stop-opacity="0"/></linearGradient></defs>`;
      for (let index = 0; index <= 4; index += 1) {
        const y = 12 + 176 * index / 4;
        markup += `<line class="grid" x1="38" y1="${y}" x2="890" y2="${y}"/>`;
        markup += `<text x="4" y="${y + 3}">${100 - index * 25}</text>`;
      }
      keys.forEach(([key, label, color]) => {
        const points = [...(series[key] || [])].sort(
          (left, right) => String(left.timestamp).localeCompare(String(right.timestamp))
        );
        if (!points.length) return;
        const coordinates = points.map((item) => {
          const x = xFor(item);
          const value = Math.max(0, Math.min(100, Number(item.value) || 0));
          const y = 12 + 176 * (1 - value / 100);
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(" ");
        markup += `<polyline fill="none" stroke="${color}" stroke-width="2" points="${coordinates}"><title>${label}</title></polyline>`;
        points.forEach((item) => {
          const x = xFor(item);
          const value = Math.max(0, Math.min(100, Number(item.value) || 0));
          const y = 12 + 176 * (1 - value / 100);
          markup += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.5" fill="${color}"><title>${dashEscape(label)}: ${item.value} · ${dashEscape(dashTime(item.timestamp))}</title></circle>`;
        });
      });
      const ordered = [...allPoints].sort(
        (left, right) => String(left.timestamp).localeCompare(String(right.timestamp))
      );
      const first = ordered[0];
      const last = ordered.slice(-1)[0];
      markup += `<text x="38" y="196">${dashEscape(first ? dashTime(first.timestamp) : "")}</text>`;
      markup += `<text x="890" y="196" text-anchor="end">${dashEscape(last ? dashTime(last.timestamp) : "")}</text>`;
      chart.innerHTML = markup;
      if (chartDesc) {
        chartDesc.textContent = keys.map(([key, label]) =>
          `${label}: ${(series[key] || []).length} samples`).join(", ");
        chart.appendChild(chartDesc);
      }
    }

    function dashRenderFirmware(table) {
      state.dashboard.page = table.page || 1;
      const body = $("#dash-fw-table");
      body.replaceChildren();
      if (!(table.rows || []).length) {
        body.innerHTML = `<tr><td colspan="7" class="dash-empty">No packages match the current filters.</td></tr>`;
        dashSetText("dash-firmware-count", `${table.total || 0} total`);
        dashSetText("dash-fw-showing", table.showing || "No packages");
        dashSetText("dash-fw-page", `${table.page || 1} / ${table.pages || 1}`);
        $("#dash-fw-prev").disabled = true;
        $("#dash-fw-next").disabled = true;
        return;
      }
      table.rows.forEach((row) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${dashEscape(row.brand)}</td><td>${dashEscape(row.model)}</td>
          <td>${dashEscape(row.android)}</td><td title="${dashEscape(row.build)}">${dashEscape(String(row.build).slice(0, 18))}</td>
          <td>${Number(row.size || 0).toLocaleString()}</td><td>${dashEscape(row.date)}</td>
          <td><span class="dash-badge ${dashEscape(row.status)}">${dashEscape(row.status)}</span></td>`;
        tr.addEventListener("click", () => inspectPackage(row.id).catch(showError));
        body.appendChild(tr);
      });
      dashSetText("dash-firmware-count", `${table.total} total`);
      dashSetText("dash-fw-showing", table.showing);
      dashSetText("dash-fw-page", `${table.page} / ${table.pages}`);
      $("#dash-fw-prev").disabled = table.page <= 1;
      $("#dash-fw-next").disabled = table.page >= table.pages;
    }

    async function dashRefreshFirmware(page = state.dashboard.page) {
      const params = new URLSearchParams({ page: String(page), page_size: "5" });
      const search = $("#dash-fw-search").value.trim();
      const brand = $("#dash-fw-brand").value;
      const android = $("#dash-fw-android").value;
      if (search) params.set("search", search);
      if (brand) params.set("manufacturer", brand);
      if (android) params.set("android_version", android);
      params.set("sort_by", $("#dash-fw-sort").value);
      params.set("order", $("#dash-fw-order").value);
      dashRenderFirmware(await dashFetch(`/api/dashboard/firmware?${params.toString()}`));
    }

    async function dashRefresh() {
      if (state.dashboard.loading) return;
      state.dashboard.loading = true;
      $("#dash-refresh").disabled = true;
      const params = new URLSearchParams({
        days: $("#dash-analytics-period").value,
        performance_days: $("#dash-performance-period").value,
        diagnostic_days: $("#dash-summary-period").value,
        page: String(state.dashboard.page),
        sort_by: $("#dash-fw-sort").value,
        order: $("#dash-fw-order").value,
      });
      try {
        const [snapshot, connectivitySnapshot, , pendingPlans, pendingQueue] = await Promise.all([
          dashFetch(`/api/dashboard?${params.toString()}`),
          dashFetch("/api/connectivity").catch(() => ({
            transports: [], devices: [], errors: ["Connectivity view unavailable."],
          })),
          dashApplyPermissions(),
          dashFetch("/api/repair/plans?limit=20").catch(() => null),
          dashFetch("/api/quality/qa/queue?include_completed=false").catch(() => null),
        ]);
        state.dashboard.data = snapshot;
        dashRenderKpis(snapshot.kpis || {});
        dashRenderDevice(snapshot.device || {});
        dashRenderConnectivity(connectivitySnapshot);
        dashRenderPending(pendingPlans, pendingQueue);
        dashRenderAnalytics(snapshot.firmware_analytics || {});
        dashRenderHealth(snapshot.health || {});
        dashRenderActivity(snapshot.activity || {});
        dashRenderSummary(snapshot.diagnostic_summary || {});
        dashRenderPerformance(snapshot.performance || {});
        dashRenderFirmware(snapshot.firmware_table || {});
        state.dashboard.updated = Date.now();
        dashSetText("dash-updated", `Updated ${new Date().toLocaleTimeString()}`);
      } catch (error) {
        state.dashboard.updated = null;
        dashSetText("dash-updated", `Refresh failed: ${error.message}`);
        $("#dash-ready").className = "dash-ready failed";
        $("#dash-ready").lastChild.textContent = "Refresh failed";
        console.error(error);
      } finally {
        state.dashboard.loading = false;
        $("#dash-refresh").disabled = false;
      }
    }

    function dashQuickStatus(message) {
      $("#dash-quick-status").textContent = message;
    }

    async function dashQuickConnect() {
      showTab("connectivity");
      dashQuickStatus("Connectivity opened. USB / Wi-Fi ADB discovery is refreshing; select a device and use the explicit Connect / Pair controls if needed.");
    }

    function dashDiagnosticSummary(result) {
      const tests = result.tests || [];
      const warnings = tests.filter((test) => test.status === "warning").length;
      const failed = tests.filter((test) => test.status === "failed" || test.status === "error").length;
      return `Session #${result.id ?? "?"} · ${tests.length} checks · ${warnings} warning(s) · ${failed} failed`;
    }

    async function dashQuickDiagnostics() {
      const buttons = [$("#dash-device-diagnostics"), $("#dash-quick-diagnostics")].filter(Boolean);
      const label = $("#dash-device-run-status");
      const results = $("#dash-device-results");
      const setLabel = (message) => { if (label) label.textContent = message; };
      if (!state.security.permissions.has("diagnostics.run")) {
        const message = "Diagnostics permission is required. Sign in with an authorised technician account.";
        setLabel(message);
        dashQuickStatus(message);
        return;
      }
      buttons.forEach((button) => { button.disabled = true; });
      if (results) results.hidden = true;
      showTab("diagnostics");
      setLabel("Refreshing connected-device list…");
      dashQuickStatus("Checking authorised ADB devices before starting diagnostics…");
      try {
        const data = await refreshDiagDevices();
        const devices = data.devices || [];
        if (!devices.length) {
          const message = "No authorised Android ADB device found. Open Connectivity, refresh discovery, then connect or approve the phone.";
          setLabel(message);
          dashQuickStatus(message);
          return;
        }
        let serial = $("#diag-device").value;
        if (!serial && devices.length === 1) {
          serial = devices[0].serial;
          $("#diag-device").value = serial;
        }
        if (!serial || !devices.some((device) => device.serial === serial)) {
          const message = "More than one device is available. Select the intended phone in Device Diagnostics, then press Run Diagnostics again.";
          setLabel(message);
          dashQuickStatus(message);
          return;
        }
        setLabel("Running the read-only diagnostic suite on the selected device…");
        const result = await dashFetch("/api/diagnostics/session", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ serial: serial, include_logs: true, audio_consent: false }),
        });
        renderDiagSession(result);
        setLabel(dashDiagnosticSummary(result));
        if (results) results.hidden = false;
        dashQuickStatus("Diagnostic session #" + (result.id ?? "?") + " recorded (" + (result.status || "completed") + ").");
        await dashRefresh();
      } catch (error) {
        setLabel("Diagnostics failed: " + error.message);
        dashQuickStatus("Diagnostics failed: " + error.message);
        showError(error);
      } finally {
        await dashApplyPermissions();
      }
    }

    async function dashQuickReports() {
      showTab("diagnostics");
      dashQuickStatus("Loading stored diagnostic reports…");
      try {
        const reports = await dashFetch("/api/diagnostics/reports?limit=20");
        const output = $("#diag-reports");
        output.textContent = reports.length
          ? pretty(reports)
          : "No diagnostic reports have been generated yet. Run a diagnostic session first.";
        await refreshDiagHistory().catch(() => {});
        dashQuickStatus(reports.length + " stored report artifact(s) loaded in Device Diagnostics → Reports.");
        return reports;
      } catch (error) {
        $("#diag-reports").textContent = "Report lookup failed: " + error.message;
        dashQuickStatus("Report lookup failed: " + error.message);
        showError(error);
        throw error;
      }
    }

    $("#ai-send").addEventListener("click", () => aiSendMessage());
    $("#ai-message").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); aiSendMessage(); }
    });
    $("#ai-clear-chat").addEventListener("click", () => {
      state.intelligence.history = [];
      state.intelligence.context = null;
      $("#ai-conversation").replaceChildren();
      aiAppendMessage("assistant", "Conversation cleared. No device snapshot is attached.");
      $("#ai-analysis").textContent = "No analysis generated yet.";
      $("#ai-context-status").textContent = "No device data attached.";
    });
    $("#ai-use-device-snapshot").addEventListener("click", () => aiAttachDeviceSnapshot().catch(showError));

    $("#dash-nav-toggle").addEventListener("click", () => $("#dash-sidebar").classList.toggle("open"));
    document.querySelectorAll(".dash-nav button").forEach((button) => {
      button.addEventListener("click", () => showTab(button.dataset.goto));
    });
    $("#dash-refresh").addEventListener("click", () => dashRefresh().catch(showError));
    $("#dash-auto").addEventListener("change", (event) => {
      if (state.dashboard.timer) clearInterval(state.dashboard.timer);
      const seconds = Number(event.target.value || 0);
      state.dashboard.timer = seconds
        ? setInterval(() => { if ($("#dashboard").classList.contains("active")) dashRefresh().catch(() => {}); }, seconds * 1000)
        : null;
    });
    ["#dash-analytics-period", "#dash-performance-period", "#dash-summary-period"].forEach((selector) => {
      $(selector).addEventListener("change", () => dashRefresh().catch(showError));
    });
    $("#dash-fw-apply").addEventListener("click", () => dashRefreshFirmware(1).catch(showError));
    ["#dash-fw-sort", "#dash-fw-order"].forEach((selector) => {
      $(selector).addEventListener("change", () => dashRefreshFirmware(1).catch(showError));
    });
    $("#dash-fw-search").addEventListener("keydown", (event) => {
      if (event.key === "Enter") dashRefreshFirmware(1).catch(showError);
    });
    $("#dash-fw-prev").addEventListener("click", () => dashRefreshFirmware(Math.max(1, state.dashboard.page - 1)).catch(showError));
    $("#dash-fw-next").addEventListener("click", () => dashRefreshFirmware(state.dashboard.page + 1).catch(showError));
    $("#conn-refresh").addEventListener("click", () => connRefresh().catch(showError));
    $("#conn-usb-check").addEventListener("click", () => connCheckUsb().catch(showError));
    $("#conn-verification-run").addEventListener("click", () => connRunVerification().catch(showError));
    $("#conn-device-diagnostics").addEventListener("click", () => connRunDeviceDiagnostics().catch(showError));
    $("#conn-mdns").addEventListener("click", () => connAction("/api/connectivity/mdns", {}, "mDNS scan").catch(showError));
    $("#conn-wireless-scan").addEventListener("click", () => connWirelessScan().catch(() => {}));
    $("#conn-wireless-pair").addEventListener("click", () => connWirelessPair().catch(() => {}));
    $("#conn-wireless-usb").addEventListener("click", () => connWirelessHandover().catch(() => {}));
    $("#conn-wireless-connect").addEventListener("click", () => connWirelessConnect().catch(() => {}));
    $("#conn-remote-scan").addEventListener("click", () => connRemoteScan().catch(() => {}));
    $("#conn-remote-connect").addEventListener("click", () => connRemoteConnect().catch(() => {}));
    $("#conn-remote-pair").addEventListener("click", () => connRemotePair().catch(() => {}));
    $("#conn-connect").addEventListener("click", () => {
      const endpoint = $("#conn-endpoint").value.trim();
      if (!endpoint) {
        connStatus("Enter a host:port endpoint before connecting.", true);
        return;
      }
      connAction("/api/connectivity/connect", { endpoint }, "Connect").catch(showError);
    });
    $("#conn-disconnect").addEventListener("click", () => connAction(
      "/api/connectivity/disconnect", { endpoint: $("#conn-endpoint").value || null }, "Disconnect"
    ).catch(showError));
    $("#conn-tcpip").addEventListener("click", () => connAction(
      "/api/connectivity/tcpip", {
        port: $("#conn-port").value || null, serial: $("#conn-serial").value || null,
      }, "Enable TCP/IP"
    ).catch(showError));
    $("#conn-pair").addEventListener("click", () => {
      const endpoint = $("#conn-endpoint").value.trim();
      const pairingCode = $("#conn-pairing-code").value;
      $("#conn-pairing-code").value = "";
      if (!endpoint) {
        connStatus("Enter a host:port endpoint before pairing.", true);
        return;
      }
      connAction("/api/connectivity/pair", {
        endpoint, pairing_code: pairingCode,
      }, "Pairing").catch(showError);
    });
    $("#conn-settings-save").addEventListener("click", () => connAction("/api/connectivity/settings", {
      values: {
        tcpip_port: $("#conn-setting-tcpip-port").value,
        max_attempts_per_minute: $("#conn-setting-max-attempts").value,
        adb_path: $("#conn-setting-adb-path").value,
        fastboot_path: $("#conn-setting-fastboot-path").value,
      },
    }, "Settings update").catch(showError));

    $("#dash-quick-connect").addEventListener("click", () => dashQuickConnect().catch(() => {}));
    $("#dash-quick-connectivity").addEventListener("click", () => {
      showTab("connectivity");
      dashQuickStatus("Connectivity opened. Device discovery is refreshing.");
    });
    $("#dash-quick-diagnostics").addEventListener("click", () => dashQuickDiagnostics().catch(() => {}));
    // ------------------------------------------------------------- Phase 14
    function pilotSet(id, value) {
      const element = document.getElementById(id);
      if (element) element.textContent = typeof value === "string" ? value : pretty(value);
    }
    function pilotLoadError(error) { pilotSet("pilot-status", `Phase 14 load failed: ${error.message}`); }
    function pilotApplyPermissions(identity) {
      const perms = new Set((identity && identity.permissions) || []);
      state.security.permissions = perms;
      document.querySelectorAll("#pilot [data-permission]").forEach((button) => {
        const permission = button.dataset.permission;
        const allowed = perms.has(permission);
        button.disabled = !allowed;
        button.title = allowed ? "" : `Requires ${permission} permission`;
      });
    }

    function pilotRenderGates(readiness) {
      const gates = (readiness && readiness.gates) || (readiness && readiness.checks) || [];
      fillTable($("#pilot-gates"), gates.map((item) => [item.name, item.status, item.detail]));
      pilotSet("pilot-readiness-status", {
        overall_status: readiness && readiness.overall_status,
        ready: readiness && readiness.ready,
        blocking_checks: (readiness && readiness.blocking_checks) || [],
        incomplete_checks: (readiness && readiness.incomplete_checks) || [],
        generated_at: readiness && readiness.generated_at,
      });
    }

    function pilotRender(snapshot, feedback, readiness, manifests, packages) {
      state.pilot.plans = snapshot.plans || [];
      state.pilot.runs = snapshot.runs || [];
      state.pilot.items = snapshot.items || [];
      state.pilot.blockers = snapshot.blockers || [];
      state.pilot.limitations = snapshot.limitations || [];
      state.pilot.feedback = feedback.feedback || [];
      state.pilot.readiness = readiness;
      state.pilot.manifests = manifests.manifests || [];
      state.pilot.packages = packages.packages || [];
      fillTable($("#pilot-plans"), state.pilot.plans.map((row) => [row.id, row.title, row.scope, row.status]));
      fillTable($("#pilot-runs"), state.pilot.runs.map((row) => [row.id, row.plan_id, row.status, row.actor]));
      fillTable($("#pilot-items"), state.pilot.items.map((row) => [row.id, row.title, row.status, row.evidence_ref]));
      fillTable($("#pilot-blockers"), state.pilot.blockers.map((row) => [row.id, row.title, row.severity, row.status]));
      fillTable($("#pilot-limitations-list"), state.pilot.limitations.map((row) => [row.id, row.title, row.status, row.detail]));
      fillTable($("#pilot-feedback-list"), state.pilot.feedback.map((row) => [row.id, row.source_type, row.rating, row.status, row.note]));
      fillTable($("#pilot-manifests"), state.pilot.manifests.map((row) => [row.id, row.label, row.status, row.checksum_sha256]));
      fillTable($("#pilot-packages"), state.pilot.packages.map((row) => [row.id, row.label, row.status, row.blocker_count]));
      pilotSet("pilot-summary", snapshot.summary || { counts: "no evidence" });
      pilotRenderGates(readiness);
      pilotSet("pilot-status", "Phase 14 workspace loaded. Results come only from stored evidence.");
    }

    async function pilotRefresh() {
      if (!sessionToken()) {
        pilotApplyPermissions(null);
        pilotSet("pilot-status", "Sign in or create the local administrator to load Phase 14 data.");
        return;
      }
      pilotSet("pilot-status", "Loading Phase 14 evidence…");
      pilotApplyPermissions(await api("/api/auth/permissions"));
      const [snapshot, feedback, readiness, manifests, packages] = await Promise.all([
        api("/api/pilot"), api("/api/pilot/feedback"), api("/api/pilot/readiness"),
        api("/api/pilot/manifests"), api("/api/pilot/packages"),
      ]);
      pilotRender(snapshot, feedback, readiness, manifests, packages);
    }

    async function pilotPost(path, body, statusId, refresh = false) {
      const result = await api(path, { method: "POST", body: JSON.stringify(body) });
      pilotSet(statusId, result);
      if (refresh) await pilotRefresh();
      return result;
    }

    $("#pilot-refresh").addEventListener("click", () => pilotRefresh().catch(pilotLoadError));
    $("#pilot-plan-create").addEventListener("click", () => pilotPost("/api/pilot/plans", {
      title: $("#pilot-plan-title").value, scope: $("#pilot-plan-scope").value,
      release_candidate: $("#pilot-plan-rc").value, template: $("#pilot-plan-template").value,
      description: $("#pilot-plan-description").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-run-start").addEventListener("click", () => pilotPost(`/api/pilot/plans/${$("#pilot-plan-id").value}/runs`, {
      environment: { source: "browser" },
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-result-save").addEventListener("click", async () => {
      try {
        const raw = $("#pilot-result-environment").value.trim();
        let environment = {};
        if (raw) {
          environment = JSON.parse(raw);
          if (!environment || typeof environment !== "object" || Array.isArray(environment)) {
            throw new Error("Scope / environment must be a JSON object.");
          }
        }
        await pilotPost(`/api/pilot/items/${$("#pilot-item-id").value}/result`, {
          status: $("#pilot-result-status").value, evidence_ref: $("#pilot-evidence-ref").value,
          observed: $("#pilot-observed").value, notes: $("#pilot-notes").value,
          limitations: $("#pilot-limitations").value, reason: $("#pilot-result-reason").value,
          environment,
        }, "pilot-status", true);
      } catch (error) {
        pilotLoadError(error);
      }
    });
    $("#pilot-evidence-add").addEventListener("click", () => pilotPost(`/api/pilot/runs/${$("#pilot-evidence-run").value}/evidence`, {
      item_id: $("#pilot-evidence-item").value || null,
      reference: $("#pilot-evidence-reference").value, sha256: $("#pilot-evidence-sha").value,
      preview: $("#pilot-evidence-preview").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-signoff-submit").addEventListener("click", () => pilotPost(`/api/pilot/runs/${$("#pilot-signoff-run").value}/signoff`, {
      summary: $("#pilot-signoff-summary").value, unresolved_risks: $("#pilot-signoff-risks").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-blocker-create").addEventListener("click", () => pilotPost("/api/pilot/blockers", {
      title: $("#pilot-blocker-title").value, severity: $("#pilot-blocker-severity").value,
      rationale: $("#pilot-blocker-rationale").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-blocker-resolve").addEventListener("click", () => pilotPost(`/api/pilot/blockers/${$("#pilot-waive-id").value}/resolve`, {
      rationale: $("#pilot-waive-justification").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-blocker-waive").addEventListener("click", () => pilotPost(`/api/pilot/blockers/${$("#pilot-waive-id").value}/waive`, {
      justification: $("#pilot-waive-justification").value, scope: $("#pilot-waive-scope").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-limitation-add").addEventListener("click", () => pilotPost("/api/pilot/limitations", {
      title: $("#pilot-limitation-title").value, detail: $("#pilot-limitation-detail").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-feedback-add").addEventListener("click", () => pilotPost("/api/pilot/feedback", {
      source_id: $("#pilot-feedback-source").value, rating: $("#pilot-feedback-rating").value,
      severity: $("#pilot-feedback-severity").value, note: $("#pilot-feedback-note").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-feedback-link").addEventListener("click", () => pilotPost(`/api/pilot/feedback/${$("#pilot-feedback-id").value}/link`, {
      disposition: $("#pilot-feedback-disposition").value,
      validation_item_id: $("#pilot-feedback-item").value || null,
      blocker_id: $("#pilot-feedback-blocker").value || null,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-readiness-evaluate").addEventListener("click", async () => {
      try {
        const readiness = await api("/api/pilot/readiness", { method: "POST", body: "{}" });
        state.pilot.readiness = readiness;
        pilotRenderGates(readiness);
      } catch (error) {
        pilotLoadError(error);
      }
    });
    $("#pilot-manifest-create").addEventListener("click", () => pilotPost("/api/pilot/manifests", {
      label: $("#pilot-manifest-label").value,
    }, "pilot-status", true).catch(pilotLoadError));
    $("#pilot-package-create").addEventListener("click", async () => {
      try {
        const result = await pilotPost("/api/pilot/packages", {
          label: $("#pilot-package-label").value, formats: [$("#pilot-package-format").value],
        }, "pilot-package-status");
        pilotSet("pilot-exports", (result.files || []).map((item) => `${item.format}: ${item.path} (${item.sha256})`).join("\n") || "No export artifacts.");
        await pilotRefresh();
      } catch (error) {
        pilotLoadError(error);
      }
    });
    $("#pilot-package-verify").addEventListener("click", () => pilotPost(`/api/pilot/packages/${$("#pilot-verify-id").value}/verify`, {}, "pilot-verify-status").catch(pilotLoadError));
    $("#pilot-audit-load").addEventListener("click", async () => {
      try {
        const data = await api("/api/pilot/audit?limit=100");
        pilotSet("pilot-audit", data.events || []);
      } catch (error) {
        pilotLoadError(error);
      }
    });
    $("#pilot-hardware-load").addEventListener("click", async () => {
      try {
        const capabilities = await api("/api/pilot/capabilities");
        const instructions = (capabilities.hardware_instructions || []).map((item, index) => (
          `${index + 1}. ${item.title} [${item.case_type}]\n   ${item.windows_steps}\n   Tools: ${item.required_tools}`
        )).join("\n\n");
        pilotSet("pilot-hardware-instructions",
          `Required case types: ${(capabilities.hardware_required_case_types || []).join(", ")}\n\n${instructions}\n\n${capabilities.hardware_validation_state || ""}`);
      } catch (error) {
        pilotLoadError(error);
      }
    });
    $("#pilot-signing-load").addEventListener("click", async () => {
      try {
        await pilotSigningLoad();
      } catch (error) {
        pilotLoadError(error);
      }
    });

    async function pilotSigningLoad() {
      const status = await api("/api/pilot/signature");
      pilotSet("pilot-signing-status", status);
      pilotSet("about-signing", status);
      return status;
    }

    function maintenanceRender(payload) {
      pilotSet("maint-capabilities", payload.capabilities || {});
      fillTable($("#maint-jobs"), (payload.jobs || []).map((row) => [
        row.id, row.name, row.scope, String(row.enabled), row.next_run_at || "not scheduled",
      ]));
      pilotSet("maint-history", payload.history || []);
    }

    async function maintLoad() {
      const payload = await api("/api/maintenance");
      maintenanceRender(payload);
      return payload;
    }

    async function maintJobPost(suffix, body) {
      const result = await api(`/api/maintenance/jobs/${$("#maint-job-id").value}${suffix}`, {
        method: "POST", body: JSON.stringify(body),
      });
      pilotSet("maint-status", result);
      await maintLoad();
      return result;
    }

    $("#maint-load").addEventListener("click", () => maintLoad().catch(showError));
    $("#maint-job-create").addEventListener("click", async () => {
      try {
        const result = await api("/api/maintenance/jobs", {
          method: "POST",
          body: JSON.stringify({
            name: $("#maint-job-name").value, scope: $("#maint-job-scope").value,
            retention_days: $("#maint-retention-days").value,
            interval_hours: $("#maint-interval-hours").value,
            enabled: $("#maint-enabled").checked,
            dry_run_default: $("#maint-dry-default").checked,
          }),
        });
        pilotSet("maint-status", result);
        await maintLoad();
      } catch (error) {
        showError(error);
      }
    });
    $("#maint-job-preview").addEventListener("click", () => maintJobPost("/preview", {}).catch(showError));
    $("#maint-job-run").addEventListener("click", () => maintJobPost("/run", {
      dry_run: $("#maint-dry-run").checked,
    }).catch(showError));
    $("#maint-job-enable").addEventListener("click", () => maintJobPost("/enable", {}).catch(showError));
    $("#maint-job-disable").addEventListener("click", () => maintJobPost("/disable", {}).catch(showError));

    async function aboutLoad() {
      const index = await api("/");
      pilotSet("about-version", {
        version: index.version,
        endpoints: index.endpoints ? `${index.endpoints.length} local endpoints` : "none",
      });
      try {
        await pilotSigningLoad();
      } catch (error) {
        pilotSet("about-signing", `Not available: ${error.message}`);
      }
      try {
        const instruments = await api("/api/diagnostics/instrument-capabilities");
        pilotSet("about-instruments", instruments);
      } catch (error) {
        pilotSet("about-instruments", `Not available: ${error.message}`);
      }
      try {
        const maintenance = await api("/api/maintenance");
        pilotSet("about-scheduler", maintenance.capabilities?.scheduler || maintenance.capabilities || {});
      } catch (error) {
        pilotSet("about-scheduler", `Not available: ${error.message}`);
      }
    }
    $("#about-load").addEventListener("click", () => aboutLoad().catch(showError));

    $("#dash-quick-import").addEventListener("click", () => {
      if (!state.security.permissions.has("firmware.manage")) {
        dashQuickStatus("Firmware import permission is required. Sign in with an authorised firmware-management account.");
        return;
      }
      showTab("import");
      $("#import-path").focus();
      dashQuickStatus("Firmware Import opened. Choose a package and complete the validation form; importing does not flash the phone.");
    });
    $("#dash-quick-reports").addEventListener("click", () => dashQuickReports().catch(showError));
    $("#dash-device-details-button").addEventListener("click", () => showTab("diagnostics"));
    $("#dash-device-diagnostics").addEventListener("click", () => dashQuickDiagnostics().catch(showError));
    $("#dash-device-results").addEventListener("click", () => showTab("diagnostics"));
    $("#dash-connectivity-open").addEventListener("click", () => showTab("connectivity"));
    $("#dash-pending-repair").addEventListener("click", () => showTab("repair"));
    $("#dash-pending-quality").addEventListener("click", () => showTab("quality"));
    $("#dash-connectivity-refresh").addEventListener("click", () => {
      connRefresh().then(() => dashRefresh()).catch(showError);
    });
    $("#mirror-refresh").addEventListener("click", () => mirrorLoadDevices().catch(showError));
    $("#mirror-start").addEventListener("click", mirrorStart);
    $("#mirror-stop").addEventListener("click", mirrorStop);
    $("#mirror-text-send").addEventListener("click", mirrorSendText);
    $("#mirror-text").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        mirrorSendText();
      }
    });
    mirrorRenderKeys();
    mirrorBindScreen();
    $("#dash-activity-all").addEventListener("click", () => {
      showTab("admin");
      $("#sec-load").click();
    });
    $("#dash-user").addEventListener("click", () => {
      showTab("admin");
      $("#sec-load").click();
    });

    dashClock();
    setInterval(dashClock, 1000);
    state.dashboard.timer = setInterval(() => {
      if ($("#dashboard").classList.contains("active")) dashRefresh().catch(() => {});
    }, 30000);
    dashRefresh().catch(() => {});

    refreshAuth().catch(() => {});
    refreshAll().catch(showError);
    refreshDiagnostics().catch(showError);
    refreshRepair().catch(showError);
    refreshQuality().catch(showError);
