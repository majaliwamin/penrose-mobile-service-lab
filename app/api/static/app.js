import { $, state, sessionToken, setSessionToken, pretty, api } from "./core.js";
import { createDashboard } from "./dashboard.js";
import { createConnectivity } from "./connectivity.js";
import { createQuality } from "./quality.js";
import { createSecurity } from "./security.js";
import { createPilot } from "./pilot.js";
import { createDiagnostics } from "./diagnostics.js";
import { createRepair } from "./repair.js";
import { createMirroring } from "./mirroring.js";
import { createIntelligence } from "./intelligence.js";
import { createRepository } from "./repository.js";
import { createMaintenance } from "./maintenance.js";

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

    const {
      aiLoadStatus,
      aiAppendMessage,
      aiSendMessage,
      aiAttachDeviceSnapshot,
    } = createIntelligence();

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

    const {
      refreshOverview,
      refreshRepository,
      inspectPackage,
      refreshAll,
    } = createRepository({ fillTable, setText, showTab });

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

    const {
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
    } = createConnectivity({ fillTable });

    // ------------------------------------------------------- screen mirroring
    const mirrorState = { timer: null, serial: "", url: "", busy: false, press: null };
    const MIRROR_KEYS = [
      ["back", "Back"], ["home", "Home"], ["recents", "Recents"],
      ["enter", "Enter"], ["delete", "Delete"], ["tab", "Tab"],
      ["menu", "Menu"], ["notifications", "Notifications"],
      ["volume_up", "Vol +"], ["volume_down", "Vol -"],
      ["power", "Power"], ["wakeup", "Wake"],
    ];

    const {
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
      mirrorSendText,
    } = createMirroring();

    const {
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
    } = createDiagnostics({ fillTable, showError });

    const {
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
    } = createRepair({ showError });

    // ---------------------------------------------------------------- Phase 10
    const {
      qaStatus,
      fillTableWithIds,
      qaPayload,
      qaAction,
      loadQAQueue,
      renderChecklist,
      loadQAReview,
      refreshDefects,
      qaReviewId,
      refreshQuality,
      qaDefectPayload,
      loadCases,
      loadCase,
      loadSimilar,
      loadCompliance,
      loadExports,
      analyticsFilters,
      loadMetrics,
    } = createQuality({ fillTable, showError });

    // ---------------------------------------------------------------- Phase 11
    const {
      secStatus,
      secBackupStatus,
      applyAdminPermissions,
      refreshAuth,
      refreshUsers,
      refreshBackups,
      refreshAdmin,
      adminLoadError,
      setUserActive,
    } = createSecurity({ fillTable, showError, showTab, connBadge });

    const {
      dashApplyPermissions, dashRefresh, dashRefreshFirmware, dashQuickConnect,
      dashQuickDiagnostics, dashQuickReports, dashQuickStatus, dashClock,
    } = createDashboard({
      showTab, showError, connBadge, inspectPackage,
      refreshDiagDevices, renderDiagSession, refreshDiagHistory,
    });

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
    const {
      pilotSet,
      pilotLoadError,
      pilotApplyPermissions,
      pilotRenderGates,
      pilotRender,
      pilotRefresh,
      pilotPost,
      pilotSigningLoad,
    } = createPilot({ fillTable });

    const {
      maintenanceRender,
      maintLoad,
      maintJobPost,
      aboutLoad,
    } = createMaintenance({ fillTable, showError, pilotSet, pilotSigningLoad });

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
