import { $, state, pretty, api } from "./core.js";

export function createIntelligence() {
    async function aiLoadStatus() {
      const status = await api("/api/intelligence/status");
      const badge = $("#ai-provider-status");
      badge.textContent = status.cloud_configured ? "Hybrid cloud + local ready" : "Local AI ready · cloud not configured";
      badge.className = "badge " + (status.cloud_configured ? "success" : "instrument");
      $("#ai-provider-details").textContent = status.cloud_configured
        ? "Cloud reasoning is configured on the server. Only the question, bounded conversation history and explicitly attached allowlisted context are sent."
        : "The four local specialists are active. Configure PENROSE_AI_BASE_URL, PENROSE_AI_MODEL and PENROSE_AI_API_KEY in the server environment to enable cloud reasoning.";
      return status;
    }

    function aiAppendMessage(role, content) {
      const row = document.createElement("div");
      row.className = "panel";
      row.style.margin = "0";
      row.style.maxWidth = role === "user" ? "88%" : "100%";
      row.style.alignSelf = role === "user" ? "flex-end" : "stretch";
      const heading = document.createElement("strong");
      heading.textContent = role === "user" ? "You" : "Penrose Intelligence";
      const body = document.createElement("pre");
      body.style.whiteSpace = "pre-wrap";
      body.style.margin = "7px 0 0";
      body.textContent = content;
      row.append(heading, body);
      $("#ai-conversation").appendChild(row);
      $("#ai-conversation").scrollTop = $("#ai-conversation").scrollHeight;
    }

    async function aiSendMessage() {
      if (state.intelligence.sending) return;
      const input = $("#ai-message");
      const message = input.value.trim();
      if (!message) { $("#ai-status").textContent = "Enter a question first."; return; }
      state.intelligence.sending = true;
      $("#ai-send").disabled = true;
      input.disabled = true;
      aiAppendMessage("user", message);
      input.value = "";
      $("#ai-status").textContent = "Penrose Intelligence is analysing your question…";
      try {
        const result = await api("/api/intelligence/chat", {
          method: "POST",
          body: JSON.stringify({
            message,
            history: state.intelligence.history.slice(-8),
            context: state.intelligence.context || {},
          }),
        });
        state.intelligence.history.push({ role: "user", content: message });
        state.intelligence.history.push({ role: "assistant", content: result.answer });
        state.intelligence.history = state.intelligence.history.slice(-8);
        aiAppendMessage("assistant", result.answer);
        $("#ai-analysis").textContent = pretty(result.analysis);
        $("#ai-status").textContent = "Analysis complete · provider: " + result.provider + " · execution: " + result.execution;
      } catch (error) {
        aiAppendMessage("assistant", "I could not complete this request: " + error.message);
        $("#ai-status").textContent = "Assistant request failed: " + error.message;
      } finally {
        state.intelligence.sending = false;
        $("#ai-send").disabled = false;
        input.disabled = false;
        input.focus();
      }
    }

    async function aiAttachDeviceSnapshot() {
      if (!state.security.permissions.has("diagnostics.run")) {
        $("#ai-context-status").textContent = "Your account does not have diagnostics.run permission.";
        return;
      }
      const selected = state.connectivity.selected;
      if (!selected || !selected.target ||
          !["usb_adb", "wifi_adb"].includes(selected.transport) ||
          !["authorized", "connected"].includes(selected.connection_state)) {
        $("#ai-context-status").textContent = "Open Connectivity, refresh devices and select an authorised USB ADB or Wi-Fi ADB endpoint first.";
        return;
      }
      $("#ai-use-device-snapshot").disabled = true;
      $("#ai-context-status").textContent = "Collecting a fresh read-only snapshot. The server will recheck ADB authorisation.";
      try {
        const report = await connRunDeviceDiagnostics();
        if (!report) throw new Error("No device snapshot was returned.");
        state.intelligence.context = {
          device: report.sections?.device_info || {},
          battery: report.sections?.battery || {},
          storage: report.sections?.storage || {},
          connectivity: { transport: report.transport, read_only: report.read_only },
        };
        $("#ai-context-status").textContent = "Fresh authorised device snapshot attached (device identity, battery and /data storage). No raw endpoint is shared with the AI.";
        $("#ai-analysis").textContent = "Snapshot attached. Ask a question to analyse this evidence.";
      } catch (error) {
        $("#ai-context-status").textContent = "Snapshot collection failed: " + error.message;
      } finally {
        $("#ai-use-device-snapshot").disabled = false;
      }
    }


  return {
    aiLoadStatus,
    aiAppendMessage,
    aiSendMessage,
    aiAttachDeviceSnapshot,
  };
}
