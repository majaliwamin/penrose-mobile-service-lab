"""HTML/PDF rendering for Phase 10 QA and compliance reports.

This extends the existing dependency-free reporting helpers; it does not
create a separate report framework. All input is already redacted by the
calling service. Missing input is shown explicitly as unavailable.
"""

import html
import json
from pathlib import Path

from app.services.diagnostics.reporting import _PDF, safe_filename
from app.services.repair.reporting import _esc as repair_esc

from .redaction_service import export_privacy_note

_esc = repair_esc


def _pretty(value):
    return html.escape(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _table(items, columns, empty="No records."):
    if not items:
        return f'<tr><td colspan="{len(columns)}">{_esc(empty)}</td></tr>'
    return "".join(
        "<tr>" + "".join(f"<td>{_esc(item.get(key))}</td>" for key, _label in columns) + "</tr>"
        for item in items
    )


def render_quality_html(context):
    """Return a standalone redacted HTML QA/compliance report."""
    scope = context.get("scope") or {}
    cases = context.get("cases") or []
    timeline = context.get("timeline") or []
    qa = context.get("qa") or {}
    similar = context.get("similar") or {}
    analytics = context.get("analytics") or {}
    manifest = context.get("manifest") or {}
    case_columns = [("reference", "Reference"), ("repair_record_id", "Case ID"),
                    ("completeness", "Completeness"), ("qa_status", "QA status")]
    timeline_columns = [("timestamp", "Timestamp"), ("source", "Source"),
                        ("action", "Action"), ("actor", "Actor"),
                        ("evidence_ref", "Evidence"), ("outcome", "Outcome")]
    item_columns = [("key", "Check"), ("status", "Status"),
                    ("evidence_ref", "Evidence"), ("notes", "Notes")]
    similar_columns = [("id", "Case"), ("score", "Score"),
                       ("match_reasons", "Match reasons")]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{_esc(context.get('title') or 'Penrose QA report')}</title>
<style>
body{{font:13px/1.5 Segoe UI,Arial,sans-serif;color:#1e293b;margin:24px;background:#fff}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:26px;border-bottom:1px solid #cbd5e1;padding-bottom:5px}}
table{{border-collapse:collapse;width:100%;margin-bottom:14px;font-size:12px}}
th,td{{border:1px solid #cbd5e1;padding:6px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}} pre{{white-space:pre-wrap;word-break:break-word}}
.muted{{color:#64748b}} .warning{{color:#8a5a00;font-weight:700}} .blocked{{color:#991b1b;font-weight:700}}
</style></head><body>
<h1>{_esc(context.get('title') or 'Penrose QA and compliance report')}</h1>
<p class="muted">Generated {_esc(context.get('generated_at'))} · Scope {_esc(scope.get('type') or scope.get('scope_type'))} {_esc(scope.get('value') or scope.get('scope_value'))}</p>
<p><strong>Safety:</strong> Phase 10 is read-only analysis and reporting. No device modification, flashing or destructive command was performed.</p>
<h2>Scope, filters and record counts</h2><pre>{_pretty({'scope': scope, 'filters': context.get('filters') or {}, 'record_counts': context.get('record_counts') or {}})}</pre>
<h2>Case evidence</h2>
<table><thead><tr><th>Reference</th><th>Case ID</th><th>Completeness</th><th>QA status</th></tr></thead>
<tbody>{_table(cases, case_columns, 'No cases in scope; no data was inferred.')}</tbody></table>
<h2>QA checklist and signoff</h2>
<table><thead><tr><th>Check</th><th>Status</th><th>Evidence</th><th>Notes</th></tr></thead>
<tbody>{_table(qa.get('checklist') or [], item_columns, 'No QA checklist recorded.')}</tbody></table>
<pre>{_pretty({'review': qa.get('review') or {}, 'signoffs': qa.get('signoffs') or [], 'defects': qa.get('defects') or [], 'overrides': qa.get('overrides') or []})}</pre>
<h2>Historical patterns (evidence-linked, not diagnoses)</h2>
<table><thead><tr><th>Case</th><th>Score</th><th>Match reasons</th></tr></thead>
<tbody>{_table(similar.get('suggestions') or [], similar_columns, 'No similar cases met the documented threshold.')}</tbody></table>
<p class="warning">{_esc(similar.get('label') or 'Historical patterns only; not confirmed diagnoses or guaranteed fixes.')}</p>
<h2>Compliance audit timeline</h2>
<table><thead><tr><th>Timestamp</th><th>Source</th><th>Action</th><th>Actor</th><th>Evidence</th><th>Outcome</th></tr></thead>
<tbody>{_table(timeline, timeline_columns, 'No audit events were stored for this scope.')}</tbody></table>
<h2>Operational analytics scope</h2><pre>{_pretty(analytics or {'status': 'insufficient_data', 'message': 'No analytics were included in this export.'})}</pre>
<h2>Integrity manifest</h2><pre>{_pretty(manifest or {'status': 'unavailable', 'message': 'No manifest was generated.'})}</pre>
<h2>Privacy and redaction note</h2><p>{_esc(export_privacy_note())}</p>
</body></html>"""


def write_quality_html_report(context, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_quality_html(context), encoding="utf-8")
    return path


def write_quality_pdf_report(context, path):
    """Generate a text-only PDF from a redacted quality context."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = _PDF("Penrose QA and compliance report")
    pdf.add_text("Penrose Mobile Service Lab", size=16, bold=True, colour=(0.06, 0.35, 0.47))
    pdf.add_text("QA / compliance report — read-only analysis")
    pdf.add_text("Generated: " + str(context.get("generated_at") or "unavailable"))
    scope = context.get("scope") or {}
    pdf.add_text(f"Scope: {scope.get('type') or scope.get('scope_type') or 'unspecified'} "
                 f"{scope.get('value') or scope.get('scope_value') or ''}")
    pdf.add_text("No device modification, flashing or destructive command was performed.")
    pdf.heading("Record counts")
    pdf.add_text(json.dumps(context.get("record_counts") or {}, ensure_ascii=False))
    pdf.heading("Case evidence")
    for case in context.get("cases") or []:
        pdf.add_text(f"{case.get('reference')} (id {case.get('repair_record_id')}): "
                     f"{case.get('completeness')} — QA {case.get('qa_status')}", size=9)
    if not context.get("cases"):
        pdf.add_text("No cases in scope; no data was inferred.")
    pdf.heading("QA checklist")
    for item in (context.get("qa") or {}).get("checklist") or []:
        pdf.add_text(f"{item.get('key')}: {item.get('status')} evidence={item.get('evidence_ref')} "
                     f"notes={item.get('notes')}", size=8)
    pdf.heading("Signoffs, defects and overrides")
    pdf.add_text(json.dumps({
        "signoffs": (context.get("qa") or {}).get("signoffs") or [],
        "defects": (context.get("qa") or {}).get("defects") or [],
        "overrides": (context.get("qa") or {}).get("overrides") or [],
    }, ensure_ascii=False, default=str), size=8)
    pdf.heading("Historical patterns (not diagnoses)")
    for item in (context.get("similar") or {}).get("suggestions") or []:
        pdf.add_text(f"Case {item.get('id')} score {item.get('score')}: "
                     f"{'; '.join(str(reason) for reason in item.get('match_reasons') or [])}", size=8)
    pdf.add_text(str((context.get("similar") or {}).get("label") or "Historical patterns only."), size=8)
    pdf.heading("Compliance audit timeline")
    for item in context.get("timeline") or []:
        pdf.add_text(f"{item.get('timestamp')} {item.get('action')} by {item.get('actor')} "
                     f"[{item.get('evidence_ref')}] -> {item.get('outcome')}", size=8)
    if not context.get("timeline"):
        pdf.add_text("No audit events were stored for this scope.", size=8)
    pdf.heading("Operational analytics")
    pdf.add_text(json.dumps(context.get("analytics") or {"status": "insufficient_data"},
                            ensure_ascii=False, default=str), size=8)
    pdf.heading("Integrity manifest")
    pdf.add_text(json.dumps(context.get("manifest") or {"status": "unavailable"},
                            ensure_ascii=False, default=str), size=8)
    pdf.heading("Privacy and redaction note")
    for rule in export_privacy_note().split(". "):
        if rule.strip():
            pdf.add_text("- " + rule.strip(), size=8)
    return pdf.build(path)


def quality_report_filename(scope_type, scope_value, report_format):
    return safe_filename(f"quality-{scope_type}-{scope_value}") + "." + report_format


__all__ = [
    "quality_report_filename",
    "render_quality_html",
    "write_quality_html_report",
    "write_quality_pdf_report",
]
