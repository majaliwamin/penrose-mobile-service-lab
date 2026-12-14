import { $, state, pretty, api, sessionToken } from "./core.js";

export function createDashboard(dependencies) {
  const {
    showTab, showError, connBadge, inspectPackage,
    refreshDiagDevices, renderDiagSession, refreshDiagHistory,
  } = dependencies;

    // Dashboard view, rendering and quick actions.
    const DASH_COLORS = ["#3d8bfd", "#3ed372", "#f5b94c", "#8a6df0", "#d8ad5d", "#5ec6d6", "#ff6b6b"];

    function dashEscape(value) {
      return String(value ?? "").replace(/[&<>"']/g, (char) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
      }[char]));
    }

    async function dashFetch(path, options = {}) {
      // api() already clears an expired/revoked token. Never replay the same
      // request without credentials: that only creates a second 403.
      return api(path, options);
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

    function dashRenderSignedOut(message) {
      const note = message || "Sign in from Administration to load dashboard data.";
      $("#dash-ready").className = "dash-ready warning";
      $("#dash-ready").lastChild.textContent = "Sign in required";
      dashSetText("dash-device-state", "Sign in required");
      dashSetText("dash-phone-model", "Sign in required");
      dashSetText("dash-phone-sub", "Dashboard data loads after sign-in");
      dashSetText("dash-connectivity-state", "Sign in required");
      dashSetText("dash-pending-count", "Sign in required");
      dashSetText("dash-health-status", "Sign in required");
      dashSetText("dash-health-label", "Sign in required");
      dashSetText("dash-health-detail", note);
      dashSetText("dash-health-score", "--");
      $("#dash-health-ring").setAttribute("stroke-dasharray", "0 251.3");
      $("#dash-health-ring").setAttribute("stroke", "#65739c");
      dashPanelMessage("#dash-health-checks", note);
      dashPanelMessage("#dash-activity-feed", note);
      dashPanelMessage("#dash-summary-recommendations", note);
      dashPanelMessage("#dash-pending-list", note);
    }

    async function dashRefresh() {
      if (state.dashboard.loading) return;
      // No token means the session expired or the user signed out. Asking
      // again only adds another 403 on every auto-refresh tick.
      if (!sessionToken()) {
        dashSetText("dash-updated", "Sign in to load dashboard data.");
        dashRenderSignedOut();
        return;
      }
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
        const authProblem = /session (expired|no longer valid)|sign in again|authentication is required/i.test(error.message || "");
        if (authProblem) {
          dashRenderSignedOut("Your session has expired or is missing. Sign in from Administration to reload dashboard data.");
          const adminNav = document.querySelector('.dash-nav button[data-goto="admin"]');
          if (adminNav) adminNav.click();
        } else {
          $("#dash-ready").className = "dash-ready failed";
          $("#dash-ready").lastChild.textContent = "Refresh failed";
        }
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


  return {
    dashApplyPermissions,
    dashRefresh,
    dashRefreshFirmware,
    dashQuickConnect,
    dashQuickDiagnostics,
    dashQuickReports,
    dashQuickStatus,
    dashClock,
  };
}
