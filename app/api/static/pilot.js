import { $, state, pretty, api } from "./core.js";

export function createPilot(dependencies) {
  const { fillTable } = dependencies;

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


  return {
    pilotSet,
    pilotLoadError,
    pilotApplyPermissions,
    pilotRenderGates,
    pilotRender,
    pilotRefresh,
    pilotPost,
    pilotSigningLoad,
  };
}
