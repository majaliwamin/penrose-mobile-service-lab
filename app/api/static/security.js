import { $, state, pretty, api } from "./core.js";

export function createSecurity(dependencies) {
  const { fillTable, showError, showTab, connBadge } = dependencies;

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
      $("#sec-register-box").style.display = boot ? "none" : "block";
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

    $("#sec-register").addEventListener("click", async () => {
      const status = $("#sec-register-status");
      try {
        status.textContent = "Sending verification email…";
        await api("/api/auth/register", {
          method: "POST",
          body: JSON.stringify({
            username: $("#sec-register-user").value.trim(),
            email: $("#sec-register-email").value.trim(),
            display_name: $("#sec-register-name").value.trim(),
            password: $("#sec-register-pass").value,
          }),
        });
        $("#sec-verify-box").hidden = false;
        status.textContent = "If the address can be registered, a verification code has been sent. Check your inbox and enter it below.";
      } catch (error) {
        status.textContent = error.message;
      }
    });

    $("#sec-verify-email").addEventListener("click", async () => {
      const status = $("#sec-register-status");
      try {
        status.textContent = "Verifying email…";
        const result = await api("/api/auth/verify-email", {
          method: "POST",
          body: JSON.stringify({
            email: $("#sec-register-email").value.trim(),
            code: $("#sec-verify-code").value.trim(),
          }),
        });
        setSessionToken(result.token);
        $("#sec-register-pass").value = "";
        $("#sec-verify-code").value = "";
        status.textContent = "Email verified. Your account is ready and you are signed in.";
        await refreshAdmin();
      } catch (error) {
        status.textContent = error.message;
      }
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

    const {
      dashApplyPermissions, dashRefresh, dashRefreshFirmware,
      dashQuickConnect, dashQuickDiagnostics, dashQuickReports, dashQuickStatus,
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

  return {
    secStatus,
    secBackupStatus,
    applyAdminPermissions,
    refreshAuth,
    refreshUsers,
    refreshBackups,
    refreshAdmin,
    adminLoadError,
    setUserActive,
  };
}
