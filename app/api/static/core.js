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
    function readStoredToken() {
      try {
        return localStorage.getItem(SESSION_KEY) || sessionStorage.getItem(SESSION_KEY) || "";
      } catch (_error) {
        return sessionStorage.getItem(SESSION_KEY) || "";
      }
    }
    function sessionToken() { return readStoredToken(); }
    function setSessionToken(token) {
      try {
        if (token) {
          localStorage.setItem(SESSION_KEY, token);
          sessionStorage.removeItem(SESSION_KEY);
        } else {
          localStorage.removeItem(SESSION_KEY);
          sessionStorage.removeItem(SESSION_KEY);
        }
      } catch (_error) {
        if (token) sessionStorage.setItem(SESSION_KEY, token);
        else sessionStorage.removeItem(SESSION_KEY);
      }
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

export { $, state, sessionToken, setSessionToken, pretty, api };
