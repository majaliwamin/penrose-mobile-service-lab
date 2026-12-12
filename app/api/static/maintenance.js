import { $, api } from "./core.js";

export function createMaintenance(dependencies) {
  const { fillTable, showError, pilotSet, pilotSigningLoad } = dependencies;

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

  return {
    maintenanceRender,
    maintLoad,
    maintJobPost,
    aboutLoad,
  };
}
