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
      const isSessionResolution = path === "/api/auth/permissions";
      const isInvalidSession = /session is invalid|session token is required|authentication is required|session expired|invalid session/i.test(message);
      if (response.status === 401 || (response.status === 403 && (isSessionResolution || isInvalidSession))) {
        // Clear a rejected token so dashboard refreshes cannot replay it forever.
        // Unrelated RBAC denials must not sign the user out.
        setSessionToken(null);
        window.dispatchEvent(new CustomEvent("penrose:session-invalid"));
        throw new Error("Your session is no longer valid. Sign in again from Administration.");
      }
      if (!response.ok) throw new Error(message);
      return data;
    }

export { $, state, sessionToken, setSessionToken, pretty, api };
