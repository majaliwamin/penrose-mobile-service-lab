import { $, state, pretty, api } from "./core.js";

export function createRepair(dependencies) {
  const { showError } = dependencies;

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


  return {
    repairStatus,
    repairAssertions,
    repairOperationIds,
    repairActor,
    repairSerial,
    requireRepairPlan,
    fillRepairSelect,
    renderRepairActions,
    syncRepairButtons,
    renderRepairCapabilities,
    renderRepairDetail,
    loadRepairPlan,
    refreshRepairSelects,
    refreshRepair,
    repairAction,
    exportRepairReport,
  };
}
