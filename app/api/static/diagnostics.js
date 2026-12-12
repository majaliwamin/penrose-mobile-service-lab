import { $, state, pretty, api } from "./core.js";

export function createDiagnostics(dependencies) {
  const { fillTable, showError } = dependencies;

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

  return {
    diagStatus,
    diagEvidenceSummary,
    renderDiagSession,
    refreshDiagDevices,
    refreshDiagModules,
    refreshDiagHistory,
    loadDiagSession,
    refreshDiagInstruments,
    refreshDiagRepairRecords,
    exportDiagReport,
    refreshDiagnostics,
  };
}
