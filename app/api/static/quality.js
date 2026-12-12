import { $, state, pretty, api } from "./core.js";

export function createQuality(dependencies) {
  const { fillTable, showError } = dependencies;

    function qaStatus(message) {
      $("#qa-status").textContent = message;
    }

    function fillTableWithIds(selector, rows, ids, idKey = "id") {
      const table = $(selector);
      fillTable(table, rows);
      const trs = table.querySelectorAll("tbody tr");
      trs.forEach((tr, index) => {
        if (ids[index] !== undefined && ids[index] !== null) tr.dataset.id = String(ids[index]);
      });
      return trs;
    }

    function qaPayload(extra = {}) {
      return {
        actor: $("#qa-actor").value || "local-technician",
        role: $("#qa-role").value,
        ...extra,
      };
    }

    async function qaAction(label, path, payload) {
      try {
        qaStatus(`${label}…`);
        const result = await api(path, { method: "POST", body: JSON.stringify(payload) });
        qaStatus(`${label} completed.`);
        return result;
      } catch (error) {
        qaStatus(`${label} failed: ${error.message}`);
        showError(error);
        return null;
      }
    }

    async function loadQAQueue() {
      const data = await api(`/api/quality/qa/queue?include_completed=${$("#qa-include-completed").checked}`);
      const rows = data.cases || [];
      const tableRows = fillTableWithIds("#qa-queue", rows.map((row) => [
        `${row.reference} (#${row.repair_record_id})`, row.device || "unidentified",
        row.verification_verdict || "not_run", row.qa_status,
      ]), rows.map((row) => row.qa_review_id || row.repair_record_id));
      tableRows.forEach((tr, index) => {
        tr.dataset.recordId = String(rows[index].repair_record_id);
      });
      qaStatus(data.status === "no_eligible_cases"
        ? "No eligible cases: QA requires a recorded verification or a technician-ready repair record."
        : `QA queue loaded: ${data.count} case(s).`);
      return data;
    }

    function renderChecklist(detail) {
      const host = $("#qa-checklist");
      host.replaceChildren();
      const items = detail.checklist || [];
      if (!items.length) {
        host.textContent = "No checklist was rendered for this review.";
        return;
      }
      const table = document.createElement("table");
      const head = document.createElement("thead");
      head.innerHTML = "<tr><th>Check</th><th>Status</th><th>Evidence</th><th>Notes</th><th></th></tr>";
      const body = document.createElement("tbody");
      items.forEach((item) => {
        const tr = document.createElement("tr");
        tr.dataset.itemId = String(item.id);
        const label = document.createElement("td");
        label.textContent = `${item.key} (${item.category})${item.required ? " *" : ""}`;
        const statusCell = document.createElement("td");
        const select = document.createElement("select");
        ["needs_review", "pass", "fail", "n/a"].forEach((value) => {
          select.appendChild(new Option(value, value, false, item.status === value));
        });
        statusCell.appendChild(select);
        const evidenceCell = document.createElement("td");
        const evidence = document.createElement("input");
        evidence.value = item.evidence_ref || "";
        evidence.placeholder = "evidence reference";
        evidenceCell.appendChild(evidence);
        const notesCell = document.createElement("td");
        const notes = document.createElement("input");
        notes.value = item.notes || "";
        notes.placeholder = "redacted note";
        notesCell.appendChild(notes);
        const actionCell = document.createElement("td");
        const save = document.createElement("button");
        save.textContent = "Save";
        save.className = "secondary";
        save.dataset.saveItem = String(item.id);
        actionCell.appendChild(save);
        tr.append(label, statusCell, evidenceCell, notesCell, actionCell);
        body.appendChild(tr);
      });
      table.append(head, body);
      host.appendChild(table);
      const checklist = detail.checklist_status || {};
      const summary = document.createElement("p");
      summary.className = "muted";
      summary.textContent = `Checklist: ${checklist.status || "unknown"} · score ${checklist.score_percent ?? "n/a"}% · ${checklist.message || "ready for review"}`;
      host.appendChild(summary);
    }

    async function loadQAReview(reviewId) {
      const detail = await api(`/api/quality/qa/review/${reviewId}`);
      state.quality.reviewId = Number(reviewId);
      $("#qa-review-id").value = String(reviewId);
      $("#qa-review").textContent = pretty(detail);
      renderChecklist(detail);
      qaStatus(`QA review #${reviewId} loaded. Checklist evidence is required before a pass signoff.`);
      return detail;
    }

    async function refreshDefects() {
      const defects = await api("/api/quality/defects?limit=50");
      const rows = defects || [];
      const tableRows = fillTableWithIds("#qa-defects", rows.map((row) => [
        row.id, row.repair_record_id, row.severity, row.status, row.reason, "",
      ]), rows.map((row) => row.id));
      tableRows.forEach((tr, index) => {
        if (rows[index].status === "resolved") return;
        const button = document.createElement("button");
        button.textContent = "Resolve";
        button.className = "secondary";
        button.dataset.resolveDefect = String(rows[index].id);
        tr.lastElementChild.appendChild(button);
      });
      if (!rows.length) {
        $("#qa-defects").innerHTML = '<tr><td colspan="6">No defects recorded.</td></tr>';
      }
    }

    function qaReviewId() {
      if (!state.quality.reviewId) {
        showError(new Error("Load or select a QA review first."));
        return null;
      }
      return state.quality.reviewId;
    }

    async function refreshQuality() {
      const capabilities = await api("/api/quality/capabilities");
      state.quality.capabilities = capabilities;
      await loadQAQueue();
      await loadCases();
      await loadExports();
      await loadMetrics();
      await refreshDefects();
      qaStatus(`Quality workspace ready. Audit chain: ${(capabilities.audit_chain || {}).status || "unknown"}. ${capabilities.safety || ""}`);
    }

    function qaDefectPayload() {
      return {
        reason: $("#qa-justification").value,
        severity: $("#qa-severity").value,
        corrective_action: $("#qa-corrective").value,
        evidence_ref: $("#qa-evidence").value || null,
      };
    }

    async function loadCases() {
      const query = new URLSearchParams();
      [["device", "#ci-device"], ["category", "#ci-category"], ["symptom", "#ci-symptom"],
       ["finding", "#ci-finding"], ["action", "#ci-action"],
       ["date_from", "#ci-date-from"], ["date_to", "#ci-date-to"]].forEach(([key, selector]) => {
        const value = $(selector).value.trim();
        if (value) query.set(key, value);
      });
      const data = await api(`/api/quality/cases?${query.toString()}`);
      fillTableWithIds("#ci-results", (data.cases || []).map((row) => [
        `${row.reference || row.id} (#${row.id})`, row.model || row.manufacturer || "unidentified",
        row.category, row.verification_outcome, row.qa_outcome,
      ]), (data.cases || []).map((row) => row.id));
      if (!data.cases || !data.cases.length) {
        $("#ci-results").innerHTML = '<tr><td colspan="5">No indexed cases match the filters.</td></tr>';
      }
      qaStatus(data.status === "no_cases_found"
        ? "No indexed cases found. Index a completed repair record from stored evidence."
        : `Case search loaded: ${data.scope.record_count} case(s).`);
    }

    async function loadCase(caseId) {
      const data = await api(`/api/quality/case/${caseId}`);
      state.quality.caseId = Number(caseId);
      state.quality.sourceCaseId = Number(caseId);
      $("#ci-detail").textContent = pretty(data);
      qaStatus(`Case #${caseId} loaded. Select “Find similar cases” to inspect transparent match reasons.`);
    }

    async function loadSimilar() {
      if (!state.quality.sourceCaseId) {
        showError(new Error("Select a case first."));
        return;
      }
      const data = await api(`/api/quality/case/${state.quality.sourceCaseId}/similar`);
      const host = $("#ci-similar-list");
      host.replaceChildren();
      if (data.status === "insufficient_evidence") {
        host.textContent = data.message;
        return;
      }
      if (!data.suggestions || !data.suggestions.length) {
        host.textContent = data.message || "No similar cases found.";
        return;
      }
      const table = document.createElement("table");
      const head = document.createElement("thead");
      head.innerHTML = "<tr><th>Case</th><th>Score</th><th>Match reasons</th><th>Feedback</th></tr>";
      const body = document.createElement("tbody");
      data.suggestions.forEach((item) => {
        const tr = document.createElement("tr");
        const caseCell = document.createElement("td");
        caseCell.textContent = `${item.reference || item.id} (#${item.id})`;
        const scoreCell = document.createElement("td");
        scoreCell.textContent = `${item.score}%`;
        const reasonsCell = document.createElement("td");
        reasonsCell.textContent = (item.match_reasons || []).join(" · ");
        const feedbackCell = document.createElement("td");
        ["helpful", "not_helpful", "relevant"].forEach((rating) => {
          const button = document.createElement("button");
          button.textContent = rating;
          button.className = "secondary";
          button.dataset.feedbackCase = String(item.id);
          button.dataset.feedbackRating = rating;
          feedbackCell.appendChild(button);
        });
        tr.append(caseCell, scoreCell, reasonsCell, feedbackCell);
        body.appendChild(tr);
      });
      table.append(head, body);
      host.appendChild(table);
      const label = document.createElement("p");
      label.className = "muted";
      label.textContent = data.label || "Historical patterns only; not confirmed diagnoses.";
      host.appendChild(label);
      qaStatus(`Similar cases loaded: ${data.suggestions.length} evidence-linked pattern(s).`);
    }

    async function loadCompliance() {
      const record = Number($("#co-record").value);
      if (!record) {
        showError(new Error("Enter a repair record ID."));
        return;
      }
      const [completeness, timeline] = await Promise.all([
        api(`/api/quality/compliance/completeness/${record}`),
        api(`/api/quality/compliance/timeline/${record}`),
      ]);
      $("#co-completeness").textContent = pretty(completeness);
      $("#co-timeline").textContent = pretty(timeline);
      qaStatus(`Compliance loaded: ${completeness.overall} · ${timeline.record_count} timeline event(s).`);
    }

    async function loadExports() {
      const exports = await api("/api/quality/compliance/exports?limit=20");
      $("#co-exports").textContent = exports.length ? pretty(exports) : "No compliance exports recorded.";
    }

    function analyticsFilters() {
      const params = new URLSearchParams();
      [["date_from", "#an-date-from"], ["date_to", "#an-date-to"], ["device", "#an-device"],
       ["category", "#an-category"], ["outcome", "#an-outcome"], ["qa_status", "#an-qa"]]
        .forEach(([key, selector]) => {
          const value = $(selector).value.trim();
          if (value) params.set(key, value);
        });
      return params;
    }

    async function loadMetrics() {
      const data = await api(`/api/quality/analytics?${analyticsFilters().toString()}`);
      $("#an-metrics").textContent = pretty(data);
      qaStatus(data.status === "insufficient_data"
        ? "Insufficient analytics data for the current filters; no values were inferred."
        : `Analytics loaded from ${data.scope.record_count} case record(s).`);
      return data;
    }

    $("#qa-refresh").addEventListener("click", () => loadQAQueue().catch(showError));
    $("#qa-create-review").addEventListener("click", async () => {
      const recordId = Number($("#qa-record-id").value);
      if (!recordId) return showError(new Error("Enter a repair record ID or select a QA queue row."));
      const result = await qaAction("Create review", "/api/quality/qa/review",
        qaPayload({ repair_record_id: recordId, notes: $("#qa-justification").value || null }));
      if (result) {
        await loadQAQueue().catch(() => {});
        await loadQAReview(result.id);
      }
    });
    $("#qa-load-review").addEventListener("click", () => {
      const value = Number($("#qa-review-id").value);
      if (!value) return showError(new Error("Enter a QA review ID."));
      loadQAReview(value).catch(showError);
    });
    $("#qa-queue").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr || !tr.dataset.id) return;
      if (tr.dataset.recordId) $("#qa-record-id").value = tr.dataset.recordId;
      loadQAReview(tr.dataset.id).catch(showError);
    });
    $("#qa-start-review").addEventListener("click", async () => {
      const id = qaReviewId();
      if (id) {
        const result = await qaAction("Start review", `/api/quality/qa/review/${id}/start`, qaPayload());
        if (result) await loadQAReview(id);
      }
    });
    $("#qa-checklist").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-save-item]");
      if (!button || !state.quality.reviewId) return;
      const tr = button.closest("tr");
      const selects = tr.querySelectorAll("select, input");
      const result = await qaAction("Save checklist item",
        `/api/quality/qa/review/${state.quality.reviewId}/item`,
        qaPayload({
          item_id: Number(button.dataset.saveItem),
          status: selects[0].value,
          evidence_ref: selects[1].value || null,
          notes: selects[2].value || null,
        }));
      if (result) await loadQAReview(state.quality.reviewId);
    });
    $("#qa-signoff").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const decision = $("#qa-decision").value;
      if (!decision) return showError(new Error("Select a QA decision."));
      const payload = qaPayload({
        decision,
        justification: $("#qa-justification").value,
        evidence_ref: $("#qa-evidence").value || null,
      });
      if (decision === "qa_failed" || decision === "qa_conditional") payload.defect = qaDefectPayload();
      const result = await qaAction("Record signoff", `/api/quality/qa/review/${id}/signoff`, payload);
      if (result) {
        await loadQAReview(id);
        await loadQAQueue().catch(() => {});
        await refreshDefects().catch(() => {});
      }
    });
    $("#qa-defect").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const result = await qaAction("Create defect", `/api/quality/qa/review/${id}/defect`,
        qaPayload(qaDefectPayload()));
      if (result) await refreshDefects().catch(() => {});
    });
    $("#qa-reopen").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const result = await qaAction("Reopen case", `/api/quality/qa/review/${id}/reopen`,
        qaPayload(qaDefectPayload()));
      if (result) {
        await loadQAReview(id);
        await refreshDefects().catch(() => {});
      }
    });
    $("#qa-override").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      const newStatus = $("#qa-override-status").value;
      if (!newStatus) return showError(new Error("Select an override target status."));
      const result = await qaAction("Record override", `/api/quality/qa/review/${id}/override`,
        qaPayload({ new_status: newStatus, justification: $("#qa-justification").value,
                    evidence_ref: $("#qa-evidence").value || null, role: "qa_lead" }));
      if (result) await loadQAReview(id);
    });
    $("#qa-report").addEventListener("click", async () => {
      const id = qaReviewId();
      if (!id) return;
      await qaAction("Export QA report", `/api/quality/qa/review/${id}/report`,
        qaPayload({ format: "html", role: "qa_lead" }));
    });
    $("#qa-defects").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-resolve-defect]");
      if (!button) return;
      const result = await qaAction("Resolve defect",
        `/api/quality/qa/defect/${button.dataset.resolveDefect}/resolve`,
        qaPayload({ note: "Resolved from QA workspace." }));
      if (result) await refreshDefects().catch(() => {});
    });
    $("#qa-defects-refresh").addEventListener("click", () => refreshDefects().catch(showError));

    $("#ci-search").addEventListener("click", () => loadCases().catch(showError));
    $("#ci-results").addEventListener("click", (event) => {
      const tr = event.target.closest("tbody tr");
      if (!tr || !tr.dataset.id) return;
      loadCase(tr.dataset.id).catch(showError);
    });
    $("#ci-index").addEventListener("click", async () => {
      const record = Number($("#ci-index-record").value);
      if (!record) return showError(new Error("Enter a repair record ID to index."));
      const result = await qaAction("Index case", "/api/quality/case/index", qaPayload({ repair_record_id: record }));
      if (result) {
        await loadCases().catch(() => {});
        await loadCase(result.id).catch(() => {});
      }
    });
    $("#ci-similar").addEventListener("click", () => loadSimilar().catch(showError));
    $("#ci-similar-list").addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-feedback-case]");
      if (!button || !state.quality.sourceCaseId) return;
      await qaAction("Record feedback", `/api/quality/case/${button.dataset.feedbackCase}/feedback`,
        qaPayload({ source_case_id: state.quality.sourceCaseId, rating: button.dataset.feedbackRating,
                    note: "Feedback recorded from QA workspace." }));
      await loadSimilar().catch(() => {});
    });

    $("#co-load").addEventListener("click", () => loadCompliance().catch(showError));
    $("#co-export").addEventListener("click", async () => {
      if (!$("#co-redaction").checked) {
        return showError(new Error("Confirm redaction acknowledgement before exporting."));
      }
      const formats = ["html", "pdf", "json", "csv"].filter((format) => $(`#co-${format}`).checked);
      if (!formats.length) return showError(new Error("Select at least one export format."));
      const scopeType = $("#co-scope").value;
      const payload = qaPayload({
        scope_type: scopeType,
        scope_value: $("#co-scope-value").value || (scopeType === "case" ? $("#co-record").value : "range"),
        formats,
        redaction_acknowledged: true,
        date_from: $("#co-date-from").value || null,
        date_to: $("#co-date-to").value || null,
        role: "compliance",
      });
      const result = await qaAction("Generate compliance package", "/api/quality/compliance/export", payload);
      if (result) await loadExports().catch(() => {});
    });
    $("#an-load").addEventListener("click", () => loadMetrics().catch(showError));
    $("#an-drill").addEventListener("click", async () => {
      const payload = qaPayload({
        metric_key: $("#an-drill-metric").value,
        value: $("#an-drill-value").value || null,
      });
      try {
        const data = await api("/api/quality/analytics/drilldown", {
          method: "POST", body: JSON.stringify(payload),
        });
        fillTableWithIds("#an-drill-results", (data.cases || []).map((row) => [
          `${row.reference} (#${row.repair_record_id})`, row.device || "unidentified",
          row.status, row.created_at,
        ]), (data.cases || []).map((row) => row.repair_record_id));
        if (!data.cases || !data.cases.length) {
          $("#an-drill-results").innerHTML = '<tr><td colspan="4">No underlying case records available.</td></tr>';
        }
        qaStatus(`Drill-down loaded: ${data.cases?.length || 0} case(s).`);
      } catch (error) {
        qaStatus(`Drill-down unavailable: ${error.message}`);
        showError(error);
      }
    });


  return {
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
  };
}
