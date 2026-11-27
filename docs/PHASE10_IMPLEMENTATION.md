# Phase 10 — QA, Case Intelligence, Compliance Reporting and Analytics

## Scope and safety boundary

Phase 10 is additive. It extends Phases 1–9 in place and reuses the existing
Phase 8 diagnostics, Phase 9 repair workflows, repair records, database,
reporting helpers and audit infrastructure. It does not recreate earlier work,
revisit bypass analysis, add iPhone support, or expose any device-modifying
command. The Phase 10 facade reports `device_modification: disabled`; QA,
case search, compliance reporting and analytics only read stored records.

QA findings are derived from linked diagnostic sessions, findings, repair
plans, preflights, confirmations, step executions, verifications and QA
records. Missing evidence is reported as `insufficient_data`, `incomplete`,
`no_eligible_cases`, `no_similar_cases` or `unavailable`; no value is guessed
or simulated. Historical suggestions are labelled:

> Historical pattern / similar case for review only — not a confirmed
> diagnosis, root cause or guaranteed fix.

## New services

- `app/services/quality/qa_workflow.py` — QA queue, checklist templates and
  scoring, evidence review, signoff, defect/reopen tracking and overrides.
- `app/services/quality/case_intelligence.py` — indexing, search/filters,
  transparent similarity scoring, source case IDs, match reasons and feedback.
- `app/services/quality/compliance.py` — completeness checks, unified audit
  timeline and permissioned HTML/PDF/JSON/CSV evidence packages.
- `app/services/quality/analytics.py` — read-only metrics with explicit scope,
  filters, record counts and insufficient-data states.
- `app/services/quality/redaction_service.py` — shared redaction policy for
  notes, previews and exports.
- `app/services/quality/reporting.py` — extends the existing dependency-free
  HTML/PDF helpers; no parallel report framework.
- `app/services/quality/audit.py` — separate append-only SHA-256 hash-chained
  Phase 10 audit log. Corrections are appended annotations, never mutations.
- `app/services/quality/service.py` — `QualityWorkspaceService` facade used by
  the API, browser workspace and desktop tab.

## Persistence

`app/models/quality.py` and `alembic/versions/004_phase10_quality.py` add only
new tables after `003_phase9`:

- `qa_reviews`, `qa_checklist_items`, `qa_signoffs`, `qa_defects`,
  `qa_overrides`
- `case_index`, `case_feedback`
- `compliance_exports`
- `quality_audit_events`

No earlier table or row is altered. `init_db()` remains non-destructive and
`create_all(checkfirst=True)`. Downgrade removes only Phase 10 tables.

## QA workflow

- Eligibility requires a stored post-repair verification or a repair record
  explicitly marked ready for QA.
- Checklist templates are derived from the recorded Phase 9 action types
  (`general`, `firmware_flash`, `boot_recovery`).
- Items support `pass`, `fail`, `n/a`, `needs_review`, with evidence reference
  and redacted notes. A `pass` item without evidence is rejected.
- States: `pending_qa`, `in_review`, `qa_passed`, `qa_failed`,
  `qa_conditional`, `reopened`. Transitions are validated and audited.
- Failed or conditional signoff requires reason, severity and corrective
  action. Reopen creates a linked defect. Overrides require `qa_lead`, an
  explicit justification and an audit event.
- Permissions: `technician`, `qa_reviewer`, `qa_lead`, `compliance`.
  Compliance exports require `compliance` or `qa_lead`; analytics drill-down
  requires `qa_reviewer`, `qa_lead` or `compliance`.

## Case intelligence

Indexing uses only stored fields: masked device identity from diagnostics,
Phase 8 findings/categories/results/observations, Phase 9 plans/steps and
verdicts, firmware metadata (no paths), QA outcome and redacted notes. Text is
redacted before tokenization. Search filters by device, category, symptom,
finding, action, outcome, QA status and date range.

Similarity uses a documented 0–100 rubric (device, model, category, token
overlap, matching outcomes and transparent feedback bonus) with a minimum
score of 25. Results include source case IDs, score, match reasons and the
historical-pattern label. Cases without real evidence return
`insufficient_evidence`.

## Compliance exports

Completeness checks require device identification, Phase 8 diagnostics,
preflight, confirmation where modifying actions are declared, execution audit,
post-repair verification and QA signoff where applicable. The audit timeline
aggregates Phase 8/9/10 records into redacted entries with actor, timestamp,
evidence reference and outcome.

Exports require `redaction_acknowledged=True` and write to the configured data
directory under `compliance_exports/`. Every package carries a privacy/redaction
note and a SHA-256 manifest for HTML/PDF/CSV/JSON files, plus a manifest digest
in the `compliance_exports` row and audit event.

## Analytics

Computed at request time from stored records only: case volume, QA rates,
turnaround, fault categories, frequent actions, verification outcomes, repeat
indicators and workflow action success/failure. Every response includes scope,
filters and record count. Drill-down returns redacted previews and is
permission-gated.

## UI and API

- Browser workspace: new **QA & Compliance** tab with queue, review/checklist,
  signoff/defect/reopen/override, case search/similarity/feedback, completeness,
  timeline, export builder and analytics.
- Desktop workspace: new **QA & Compliance** tab with permission-aware actions
  and explicit redaction acknowledgement.
- JSON API: all `/api/quality/*` GET and POST routes are listed at `/`.
  `PermissionError` maps to HTTP 403 and validation errors to HTTP 400.

## Validation on Windows

```powershell
python -m ruff check .
python -m pytest -q
python -m compileall -q app alembic tests tools
alembic upgrade head
alembic current
python -m app.api.server --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/ui`, select **QA & Compliance**, refresh the queue,
and use only stored cases. With an empty database the UI explicitly reports no
eligible cases and insufficient analytics data.

## Known limitations

- Append-only integrity is local SHA-256 chaining, not external signing or a
  distributed ledger.
- Multi-case HTML/PDF compliance context currently renders the first QA detail
  section; all cases, timeline events and counts are still listed.
- Analytics are reported separately and are not embedded in the compliance
  export body.
- Similarity is lexical/token based; it does not infer causality or guarantee
  an outcome.
- Desktop runtime behaviour requires the optional PySide6 dependency; the
  default validation is compile/import checked when that dependency is absent.
