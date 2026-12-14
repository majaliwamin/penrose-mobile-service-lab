import { $, state, sessionToken, setSessionToken, pretty, api } from "./core.js";

export function createSecurity(dependencies) {
  const { fillTable, showError, onSignedIn, onSignedOut } = dependencies;

  function esc(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }
  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }
  function setCard(id, value, tone) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = value;
    el.classList.remove("good", "warn", "bad", "neutral");
    el.classList.add(tone || "neutral");
  }
  function fmtWhen(value) {
    if (!value) return "—";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value);
    return d.toLocaleString();
  }
  function pill(value) {
    const v = String(value ?? "unknown").toLowerCase();
    const good = ["success","verified","created","updated","recorded","active","pass","ready","configured","protected","ok","signed_in"].includes(v);
    const bad = ["failed","blocked","fail","error","disabled","locked","missing"].includes(v);
    const warn = ["warn","warning","degraded","bootstrap_required","not_configured","unavailable","empty","info"].includes(v);
    const tone = good ? "good" : bad ? "bad" : warn ? "warn" : "neutral";
    return '<span class="status-pill ' + tone + '">' + esc(value ?? "unknown") + '</span>';
  }
  function adminTab(name) {
    document.querySelectorAll(".admin-tab").forEach((tab) => tab.classList.toggle("active", tab.id === name));
    document.querySelectorAll("[data-admin-tab]").forEach((btn) => {
      const active = btn.getAttribute("data-admin-tab") === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
  }
  document.querySelectorAll("[data-admin-tab]").forEach((btn) => {
    btn.addEventListener("click", () => adminTab(btn.getAttribute("data-admin-tab")));
  });
  function renderKvTable(tbodyId, rows, empty, cols) {
    const body = document.getElementById(tbodyId);
    if (!body) return;
    const c = cols || 2;
    if (!rows.length) { body.innerHTML = '<tr><td colspan="' + c + '">' + esc(empty) + '</td></tr>'; return; }
    body.innerHTML = rows.map((r) => '<tr>' + r.map((cell) => '<td>' + esc(cell) + '</td>').join('') + '</tr>').join('');
  }

  let lastAuth = null;
  let lastCaps = null;
  let lastHealth = null;
  let lastAudit = [];
  let lastBackups = [];

  function syncOverview() {
    const auth = lastAuth || {};
    const caps = lastCaps || {};
    const health = lastHealth || {};
    const configured = auth.status === "configured";
    const signedIn = !!sessionToken();
    const role = state.security.role || "not signed in";
    const actor = state.security.actor || "—";

    setCard("adm-card-service", "Active", "good");
    setText("adm-card-service-sub", "Local API responding");

    if (configured) {
      setCard("adm-card-auth", signedIn ? "Signed in" : "Configured", signedIn ? "good" : "warn");
      setText("adm-card-auth-sub", signedIn ? "Authenticated session active" : "Sign-in required");
    } else if (auth.status === "bootstrap_required") {
      setCard("adm-card-auth", "Bootstrap required", "warn");
      setText("adm-card-auth-sub", "Create the first local administrator");
    } else {
      setCard("adm-card-auth", "Checking…", "neutral");
      setText("adm-card-auth-sub", "Session / bootstrap state");
    }

    setCard("adm-card-users", String(auth.user_count ?? "—"), configured ? "neutral" : "warn");
    setText("adm-card-users-sub", configured ? "Registered local users" : "No users configured yet");

    setCard("adm-card-session", signedIn ? actor : "Not signed in", signedIn ? "good" : "warn");
    setText("adm-card-session-sub", signedIn ? ("Role: " + role) : "Sign in required for protected actions");

    if (health && health.status) {
      const good = health.status === "ready";
      setCard("adm-card-security", good ? "Ready" : "Attention", good ? "good" : "warn");
      const n = (health.blocking_checks || []).length;
      setText("adm-card-security-sub", n ? (n + " blocking check(s)") : "No blocking checks reported");
    } else {
      setCard("adm-card-security", signedIn ? "Not loaded" : "Sign in required", signedIn ? "neutral" : "warn");
      setText("adm-card-security-sub", "Confirmed by readiness checks");
    }

    if (lastAudit.length) {
      const a = lastAudit[lastAudit.length - 1];
      setCard("adm-card-audit", a.outcome || "recorded", (a.outcome === "failed" || a.outcome === "blocked") ? "bad" : "neutral");
      setText("adm-card-audit-sub", (a.action || "event") + " · " + fmtWhen(a.timestamp));
    } else {
      setCard("adm-card-audit", signedIn ? "Not loaded" : "Sign in required", signedIn ? "neutral" : "warn");
      setText("adm-card-audit-sub", "Append-only audit chain");
    }

    if (lastBackups.length) {
      const b = lastBackups[lastBackups.length - 1];
      setCard("adm-card-backup", b.status || "recorded", b.status === "failed" ? "bad" : "good");
      setText("adm-card-backup-sub", "Last: " + fmtWhen(b.created_at));
    } else {
      setCard("adm-card-backup", signedIn ? "None loaded" : "Sign in required", signedIn ? "neutral" : "warn");
      setText("adm-card-backup-sub", "Local data only; never a device");
    }

    const ver = caps.app_version || (window.__PENROSE_VERSION__ || "—");
    setCard("adm-card-version", ver, "neutral");
    setText("adm-card-version-sub", "Running application");

    setText("adm-auth-mode", caps.auth_mode || auth.auth_mode || "—");
    setText("adm-bootstrap", String(auth.bootstrap_allowed === true ? "Required (no users yet)" : (configured ? "Completed" : "—")));
    setText("adm-roles-count", Array.isArray(caps.roles) ? (caps.roles.length + " roles") : "—");
    setText("adm-device-mod", caps.device_modification || "disabled");
    setText("adm-imei", caps.imei_tracking === "not_implemented" ? "Not implemented" : (caps.imei_tracking || "Not implemented"));
    setText("adm-backup-cap", (caps.backup && caps.backup.status) ? caps.backup.status : "—");
    setText("adm-status-note", signedIn ? "Administration data loaded from the local service." : "Sign in to load protected administration data.");

    // Security config
    setText("adm-sec-auth-mode", auth.auth_mode || "—");
    setText("adm-sec-hash", (auth.password_algorithm || "—") + (Array.isArray(auth.legacy_password_algorithms_accepted) && auth.legacy_password_algorithms_accepted.length ? (" (legacy accepted: " + auth.legacy_password_algorithms_accepted.join(", ") + ")") : ""));
    setText("adm-sec-token", auth.session_token_storage || "—");
    setText("adm-sec-ttl", auth.session_ttl_seconds ? (Math.round(auth.session_ttl_seconds / 3600) + " hours (" + auth.session_ttl_seconds + "s)") : "—");
    setText("adm-sec-fails", auth.max_failed_attempts != null ? String(auth.max_failed_attempts) + " attempts" : "—");
    setText("adm-sec-lockout", auth.lockout_seconds ? (Math.round(auth.lockout_seconds / 60) + " minutes") : "—");
    setText("adm-sec-minpw", auth.password_min_length != null ? String(auth.password_min_length) + " characters" : "—");
    setText("adm-sec-bootstrap", auth.bootstrap_allowed ? "Required (first administrator not created)" : "Completed / not available");

    setText("adm-session-status", signedIn ? "Signed in" : (auth.bootstrap_allowed ? "Bootstrap required" : "Not signed in"));
    setText("adm-session-user", signedIn ? actor : "—");
    setText("adm-session-role", signedIn ? role : "—");
    setText("adm-session-expiry", signedIn && auth.session_ttl_seconds ? ("Session lasts " + Math.round(auth.session_ttl_seconds/3600) + "h from sign-in") : "—");
    setText("adm-session-message", signedIn ? ("Signed in as " + actor + ".") : (auth.bootstrap_allowed ? "No users exist yet. Create the first local administrator." : "Sign in to access protected administration functions."));
  }


  const fillTableWithIds = dependencies.fillTableWithIds || ((selector, rows, ids = []) => {
    const target = $(selector);
    target.replaceChildren(...rows.map((values, index) => {
      const tr = document.createElement("tr");
      if (ids[index] !== undefined && ids[index] !== null) {
        tr.dataset.id = String(ids[index]);
      }
      values.forEach((value) => {
        const td = document.createElement("td");
        td.textContent = value === null || value === undefined ? "" : String(value);
        tr.appendChild(td);
      });
      return tr;
    }));
  });

  function secStatus(text) {
    $("#sec-status").textContent = text;
  }

  function secBackupStatus(text) {
    $("#sec-backup-status").textContent = text;
  }

  function applyAdminPermissions(identity) {
    const perms = new Set((identity && identity.permissions) || []);
    const signedIn = !!sessionToken();
    state.security.permissions = perms;
    state.security.role = (identity && identity.role) || "";
    state.security.actor = (identity && identity.actor) || "";

    $("#sec-identity").textContent = identity && identity.actor
      ? `Signed in as ${identity.actor} (${identity.role}); auth: ${identity.auth_mode}.`
      : "Session: not authenticated";

    $("#admin").querySelectorAll("[data-permission]").forEach((button) => {
      const permission = button.dataset.permission;
      const allowed = signedIn && permission && perms.has(permission);
      button.disabled = !allowed;
      button.title = allowed ? "" : (signedIn ? `Requires ${permission} permission` : "Sign in required");
    });

    const advBtn = document.querySelector('[data-admin-tab="admin-advanced"]');
    const canDiag = signedIn && (perms.has("settings.view") || perms.has("audit.view") || perms.has("user.manage") || perms.has("support.bundle"));
    if (advBtn) advBtn.style.display = canDiag ? "" : "none";
    if (!canDiag) {
      const adv = document.getElementById("admin-advanced");
      if (adv && adv.classList.contains("active")) adminTab("admin-overview");
    }
    syncOverview();
    return perms;
  }

  async function refreshAuth() {
    const data = await api("/api/auth/status");
    $("#sec-auth-status").textContent = pretty(data);
    lastAuth = data;
    const boot = data.bootstrap_allowed === true;
    const signedIn = !!sessionToken();
    $("#sec-bootstrap").style.display = boot ? "block" : "none";
    $("#sec-login-box").style.display = boot ? "none" : "block";
    $("#sec-register-box").style.display = (boot || signedIn) ? "none" : "block";
    $("#sec-password-box").style.display = (!boot && signedIn) ? "block" : "none";
    // When signed in, hide credential inputs and show sign-out.
    const loginUser = $("#sec-login-user");
    const loginPass = $("#sec-login-pass");
    const loginBtn = $("#sec-login");
    if (loginUser) loginUser.closest("label").style.display = signedIn ? "none" : "";
    if (loginPass) loginPass.closest("label").style.display = signedIn ? "none" : "";
    if (loginBtn) loginBtn.style.display = signedIn ? "none" : "";
    const logoutBtn = $("#sec-logout");
    if (logoutBtn) logoutBtn.style.display = signedIn ? "" : "none";
    const fb = $("#adm-login-feedback");
    if (fb) fb.textContent = signedIn
      ? "You are signed in. Sign out to end this local session."
      : "Accounts lock for " + Math.round((data.lockout_seconds||900)/60) + " minutes after " + (data.max_failed_attempts||5) + " failed attempts.";
    syncOverview();
    return data;
  }

  async function refreshUsers() {
    const rows = await api("/api/admin/users");

    fillTable($("#sec-users"), rows.map((row) => [
      row.id,
      row.username,
      row.role,
      row.is_active ? "yes" : "no",
      row.last_login_at || "never",
    ]));

    return rows;
  }

  async function refreshBackups() {
    const rows = await api("/api/admin/backups");
    const ids = rows.map((row) => row.id);

    fillTableWithIds("#sec-backups", rows.map((row) => [
      row.id,
      row.created_at,
      row.status,
      row.db_version,
    ]), ids);

    if (
      state.security.selectedBackup &&
      !ids.includes(state.security.selectedBackup)
    ) {
      state.security.selectedBackup = null;
    }

    return rows;
  }

  async function refreshAdmin() {
    applyAdminPermissions(null);
    await refreshAuth();

    try {
      const caps = await api("/api/security/capabilities");
      lastCaps = caps;
      secStatus(pretty({
        service: caps.service, version: caps.version, app_version: caps.app_version,
        auth_mode: caps.auth_mode, bootstrap_required: caps.bootstrap_required,
        roles: caps.roles, device_modification: caps.device_modification,
        imei_tracking: caps.imei_tracking, password_algorithm: caps.password_algorithm,
        session_token_storage: caps.session_token_storage,
      }));
      syncOverview();
    } catch (error) {
      secStatus(`Capabilities unavailable: ${error.message}`);
    }

    if (!sessionToken()) {
      const note = lastAuth && lastAuth.bootstrap_allowed ? "No users exist yet. Create the first local administrator." : "Sign in to load protected administration data.";
      setText("adm-status-note", note);
      $("#sec-roles").textContent = "Sign in to load roles.";
      $("#sec-settings").textContent = "Sign in to load settings.";
      $("#sec-secrets").textContent = "Sign in to load secret status.";
      $("#sec-health").textContent = "Sign in to run readiness checks.";
      $("#sec-audit").textContent = "Sign in to load audit events.";
      $("#sec-users").innerHTML = '<tr><td colspan="5">Sign in to load users.</td></tr>';
      $("#sec-backups").innerHTML = '<tr><td colspan="5">Sign in to load backups.</td></tr>';
      renderKvTable("sec-roles-table", [], "Sign in to load roles.", 3);
      renderKvTable("adm-settings-table", [], "Sign in to load settings.", 2);
      renderKvTable("adm-secrets-table", [], "Sign in to load secret status.", 2);
      renderKvTable("adm-health-table", [], "Sign in to load readiness checks.", 3);
      $("#adm-audit-table").innerHTML = '<tr><td colspan="6">Sign in to load audit events.</td></tr>';
      setText("adm-health-summary", "Sign in to run readiness checks.");
      setText("adm-backup-last", "Not loaded"); setText("adm-backup-last-status", "—"); setText("adm-backup-count", "—");
      lastHealth = null; lastAudit = []; lastBackups = [];
      syncOverview();
      return;
    }

    try {
      applyAdminPermissions(await api("/api/auth/permissions"));
    } catch (error) {
      secStatus($("#sec-status").textContent + "\n\nSession unavailable: " + error.message);
      return;
    }

    try {
      const [roles, settings, secrets, health] = await Promise.all([
        api("/api/admin/roles"),
        api("/api/admin/settings"),
        api("/api/admin/secrets"),
        api("/api/admin/health"),
      ]);

      $("#sec-roles").textContent = pretty(roles);
      $("#sec-settings").textContent = pretty(settings);
      $("#sec-secrets").textContent = pretty(secrets);
      $("#sec-health").textContent = pretty(health);
      lastHealth = health;

      const names = roles.map((item) => item.role);
      for (const selector of ["#sec-new-role", "#sec-new-user-role"]) {
        const el = $(selector);
        const current = el.value;
        el.replaceChildren(...names.map((name) => new Option(name, name)));
        if (names.includes(current)) el.value = current;
      }

      renderKvTable("sec-roles-table", roles.map((r) => [r.role, String((r.permissions || []).length), (r.permissions || []).slice(0,6).join(", ") + ((r.permissions||[]).length>6?" …":"")]), "No roles.", 3);
      const settingsEntries = Array.isArray(settings) ? settings.map((s) => [s.key || s.name || "", String(s.value ?? "")]) : Object.entries(settings || {}).map(([k,v]) => [k, typeof v === "string" ? v : JSON.stringify(v)]);
      renderKvTable("adm-settings-table", settingsEntries, "No settings.", 2);
      const secretRows = Array.isArray(secrets) ? secrets.map((s) => [s.name || s.key || "", (s.status || (s.configured === false ? "not configured" : "configured"))]) : Object.entries(secrets || {}).map(([k,v]) => [k, typeof v === "string" ? v : JSON.stringify(v)]);
      renderKvTable("adm-secrets-table", secretRows, "No secret references.", 2);
      const checks = (health.checks) || [];
      const hBody = $("#adm-health-table");
      if (hBody) {
        hBody.innerHTML = checks.length ? checks.map((c) => '<tr><td>' + esc(c.name) + '</td><td>' + pill(c.status) + '</td><td>' + esc(c.detail || "") + '</td></tr>').join("") : '<tr><td colspan="3">No checks returned.</td></tr>';
      }
      const hsum = $("#adm-health-summary");
      if (hsum) {
        const blocked = (health.blocking_checks || []).length;
        hsum.className = "admin-health-summary " + (health.status === "ready" ? "good" : (blocked ? "bad" : ""));
        hsum.textContent = "Overall: " + (health.status || "unknown") + (blocked ? (" — " + blocked + " blocking check(s): " + health.blocking_checks.join(", ")) : " — no blocking checks.");
      }

      await refreshUsers();
      await refreshBackups();
      syncOverview();
    } catch (error) {
      secStatus($("#sec-status").textContent + "\n\nAdministrative data unavailable: " + error.message);
      setText("adm-status-note", "Administrative data unavailable: " + error.message);
    }
  }

  function adminLoadError(error) {
    secStatus(`Unable to load administration: ${error.message}`);
    showError(error);
  }

  document
    .querySelector('[data-goto="admin"]')
    .addEventListener("click", () => refreshAdmin().catch(adminLoadError));

  $("#sec-load").addEventListener(
    "click",
    () => refreshAdmin().catch(adminLoadError)
  );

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
      await Promise.resolve(onSignedIn?.(result)).catch(() => {});
      secStatus("Local administrator created and signed in. Store the password securely.");
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-login").addEventListener("click", async () => {
    const fb = $("#adm-login-feedback");
    try {
      if (fb) fb.textContent = "Signing in?";
      const result = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: $("#sec-login-user").value.trim(),
          password: $("#sec-login-pass").value,
        }),
      });

      setSessionToken(result.token);
      $("#sec-login-pass").value = "";
      if (fb) fb.textContent = "Signed in.";

      await refreshAdmin();
      await Promise.resolve(onSignedIn?.(result)).catch(() => {});
    } catch (error) {
      const msg = error && error.message ? error.message : String(error);
      if (fb) fb.textContent = msg === "invalid_credentials" ? "Sign-in failed: incorrect username or password." : (msg === "account_locked" ? "Account temporarily locked after repeated failed attempts. Try again later." : `Sign-in failed: ${msg}`);
      // no alert: inline feedback is enough
    }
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

      status.textContent =
        "If the address can be registered, a verification code has been sent. It goes to your inbox when a mail server is set. When no mail server is set, the code is printed in the server console. Enter it below.";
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

      status.textContent =
        "Email verified. Your account is ready and you are signed in.";

      await refreshAdmin();
      await Promise.resolve(onSignedIn?.(result)).catch(() => {});
    } catch (error) {
      status.textContent = error.message;
    }
  });

  $("#sec-logout").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", {
        method: "POST",
        body: "{}",
      });
    } catch (error) {
      // Local cleanup still applies.
    }

    setSessionToken(null);
    state.security.selectedBackup = null;

    await refreshAdmin().catch(() => {});
    await Promise.resolve(onSignedOut?.()).catch(() => {});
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

      secStatus(
        `Password changed. ${result.sessions_invalidated} session(s) invalidated; sign in again.`
      );

      await refreshAuth();
    } catch (error) {
      showError(error);
    }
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
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-user-role").addEventListener("click", async () => {
    const id = Number($("#sec-target-user").value);

    if (!id) {
      return showError(new Error("Enter a user ID."));
    }

    try {
      await api(`/api/admin/users/${id}/role`, {
        method: "POST",
        body: JSON.stringify({
          new_role: $("#sec-new-user-role").value,
        }),
      });

      await refreshUsers();
    } catch (error) {
      showError(error);
    }
  });

  async function setUserActive(active) {
    const id = Number($("#sec-target-user").value);

    if (!id) {
      return showError(new Error("Enter a user ID."));
    }

    try {
      await api(`/api/admin/users/${id}/status`, {
        method: "POST",
        body: JSON.stringify({ is_active: active }),
      });

      await refreshUsers();
    } catch (error) {
      showError(error);
    }
  }

  $("#sec-user-disable").addEventListener(
    "click",
    () => setUserActive(false)
  );

  $("#sec-user-enable").addEventListener(
    "click",
    () => setUserActive(true)
  );

  $("#sec-user-reset").addEventListener("click", async () => {
    const id = Number($("#sec-reset-user").value);

    if (!id) {
      return showError(new Error("Enter a user ID."));
    }

    try {
      const result = await api(`/api/admin/users/${id}/reset-password`, {
        method: "POST",
        body: JSON.stringify({
          new_password: $("#sec-reset-pass").value,
        }),
      });

      $("#sec-reset-pass").value = "";

      secStatus(
        `Password reset for user #${id}; ${result.sessions_invalidated} session(s) invalidated.`
      );
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-perm-set").addEventListener("click", async () => {
    try {
      await api(
        `/api/admin/roles/${encodeURIComponent($("#sec-perm-role").value.trim())}/permission`,
        {
          method: "POST",
          body: JSON.stringify({
            permission: $("#sec-perm-name").value.trim(),
            enabled: $("#sec-perm-enabled").checked,
          }),
        }
      );

      $("#sec-roles").textContent = pretty(
        await api("/api/admin/roles")
      );
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-setting-set").addEventListener("click", async () => {
    const key = $("#sec-setting-key").value.trim();
    const raw = $("#sec-setting-value").value;

    let value = raw;

    if (raw.toLowerCase() === "true") value = true;
    else if (raw.toLowerCase() === "false") value = false;
    else if (raw !== "" && Number.isFinite(Number(raw))) {
      value = Number(raw);
    }

    try {
      await api("/api/admin/settings", {
        method: "POST",
        body: JSON.stringify({ key, value }),
      });

      $("#sec-setting-value").value = "";

      $("#sec-settings").textContent = pretty(
        await api("/api/admin/settings")
      );
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-support").addEventListener("click", async () => {
    try {
      const result = await api("/api/admin/support-bundle", {
        method: "POST",
        body: "{}",
      });

      secStatus(
        `${$("#sec-status").textContent}\n\nSupport bundle: ${result.path}`
      );
    } catch (error) {
      showError(error);
    }
  });

  $("#sec-backup-create").addEventListener("click", async () => {
    try {
      secBackupStatus("Creating backup…");

      const result = await api("/api/admin/backups", {
        method: "POST",
        body: JSON.stringify({
          label: $("#sec-backup-label").value,
        }),
      });

      $("#sec-backup-label").value = "";

      secBackupStatus(`Backup #${result.id} created.`);

      await refreshBackups();
    } catch (error) {
      secBackupStatus(`Backup failed: ${error.message}`);
      showError(error);
    }
  });

  $("#sec-backups").addEventListener("click", (event) => {
    const tr = event.target.closest("tr[data-id]") || event.target.closest("tbody tr");
    if (!tr || !tr.dataset.id) return;
    $("#sec-backups").querySelectorAll("tr").forEach((row) => row.classList.remove("selected"));
    tr.classList.add("selected");
    state.security.selectedBackup = Number(tr.dataset.id);
    const sel = $("#adm-backup-selected"); if (sel) sel.value = String(state.security.selectedBackup);
    secBackupStatus(`Selected backup #${state.security.selectedBackup}.`);
  });

  $("#sec-backup-validate").addEventListener("click", async () => {
    if (!state.security.selectedBackup) {
      return secBackupStatus("Select a backup first.");
    }

    try {
      const result = await api(
        `/api/admin/backups/${state.security.selectedBackup}/validate`,
        {
          method: "POST",
          body: "{}",
        }
      );

      secBackupStatus(
        `Validation: ${result.status}; ${result.checked_files}/${result.expected_files} files checked.${result.issues?.length ? `\nIssues: ${result.issues.join("; ")}` : ""}`
      );
    } catch (error) {
      secBackupStatus(`Validation failed: ${error.message}`);
      showError(error);
    }
  });

  $("#sec-backup-restore").addEventListener("click", async () => {
    if (!state.security.selectedBackup) {
      return secBackupStatus("Select a backup first.");
    }

    if (!$("#sec-backup-confirm").checked) {
      return secBackupStatus(
        "Restore blocked: explicit confirmation is required."
      );
    }

    try {
      secBackupStatus("Restoring…");

      const result = await api(
        `/api/admin/backups/${state.security.selectedBackup}/restore`,
        {
          method: "POST",
          body: JSON.stringify({ confirm: true }),
        }
      );

      secBackupStatus(
        `Restore ${result.status}: ${pretty(result)}`
      );

      $("#sec-backup-confirm").checked = false;

      await refreshAdmin();
    } catch (error) {
      secBackupStatus(`Restore failed: ${error.message}`);
      showError(error);
    }
  });

  $("#sec-audit-load").addEventListener("click", async () => {
    try {
      const params = new URLSearchParams();
      const action = $("#adm-audit-action")?.value.trim();
      const actor = $("#adm-audit-actor")?.value.trim();
      const outcome = $("#adm-audit-outcome")?.value;
      const limit = $("#adm-audit-limit")?.value || "200";
      if (action) params.set("action", action);
      if (actor) params.set("actor", actor);
      if (outcome) params.set("outcome", outcome);
      params.set("limit", limit);
      const rows = await api("/api/admin/audit?" + params.toString());
      lastAudit = rows || [];
      $("#sec-audit").textContent = pretty(rows);
      const body = $("#adm-audit-table");
      if (body) {
        body.innerHTML = lastAudit.length ? lastAudit.slice().reverse().map((r) => '<tr><td>' + esc(fmtWhen(r.timestamp)) + '</td><td>' + esc(r.actor||"") + '</td><td>' + esc(r.role||"") + '</td><td>' + esc(r.action||"") + '</td><td>' + pill(r.outcome) + '</td><td>' + esc((r.target_type||"") + (r.target_id?(":"+r.target_id):"")) + '</td></tr>').join("") : '<tr><td colspan="6">No audit events match the filter.</td></tr>';
      }
      setText("adm-audit-status", "Loaded " + lastAudit.length + " event(s). Showing newest first.");
      syncOverview();
    } catch (error) {
      setText("adm-audit-status", "Unable to load audit events: " + error.message);
      showError(error);
    }
  });

  $("#sec-audit-verify").addEventListener("click", async () => {
    try {
      const result = await api("/api/admin/audit/verify");
      $("#sec-audit").textContent = pretty(result);
      const ok = result && (result.status === "verified" || result.status === "empty");
      setText("adm-audit-status", "Chain verification: " + (result.status || "unknown") + (result.event_count != null ? (" (" + result.verified_count + "/" + result.event_count + " verified)") : "") + (result.reason ? (". " + result.reason) : ""));
      setCard("adm-card-audit", result.status || "unknown", ok ? "good" : "bad");
    } catch (error) {
      $("#sec-audit").textContent = `Unavailable: ${error.message}`;
      setText("adm-audit-status", "Chain verification unavailable: " + error.message);
      showError(error);
    }
  });


  const copyBtn = document.getElementById("adm-copy-diag");
  if (copyBtn) copyBtn.addEventListener("click", async () => {
    const payload = {
      auth_status: lastAuth,
      capabilities: lastCaps,
      readiness: lastHealth,
      audit_events_loaded: lastAudit,
      backups_loaded: lastBackups,
      identity: { actor: state.security.actor, role: state.security.role },
    };
    const txt = pretty(payload);
    try { await navigator.clipboard.writeText(txt); copyBtn.textContent = "Copied"; setTimeout(() => { copyBtn.textContent = "Copy diagnostics JSON"; }, 1500); }
    catch (_e) { window.prompt("Copy diagnostics JSON:", txt); }
  });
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
