"""HTML and dependency-free PDF reports for controlled repair workflows."""

import html
import json
from pathlib import Path

from app.services.diagnostics.redaction import REDACTION_RULES
from app.services.diagnostics.reporting import _PDF, safe_filename


def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _pretty(value):
    return html.escape(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _rows(items, columns):
    if not items:
        return f'<tr><td colspan="{len(columns)}">No records.</td></tr>'
    return "".join(
        "<tr>" + "".join(f"<td>{_esc(item.get(key))}</td>" for key, keys in columns) + "</tr>"
        for item in items
    )


def render_repair_html(context):
    """Return a standalone HTML repair report from redacted workflow records."""
    plan = context.get("plan") or {}
    repair = context.get("repair_record") or {}
    preflight = context.get("preflight") or {}
    steps = context.get("steps") or []
    rollbacks = context.get("rollbacks") or []
    verification = context.get("verification") or {}
    warnings = plan.get("warnings") or []
    warning_rows = "".join(f"<li>{_esc(item)}</li>" for item in warnings) or "<li>None recorded.</li>"
    check_columns = [("name", "name"), ("status", "status"), ("detail", "detail"),
                     ("timestamp", "timestamp")]
    step_columns = [("sequence", "sequence"), ("operation_id", "operation_id"),
                    ("status", "status"), ("actor", "actor"), ("started_at", "started_at"),
                    ("finished_at", "finished_at")]
    rollback_columns = [("created_at", "created_at"), ("operation_id", "operation_id"),
                        ("status", "status"), ("actor", "actor"), ("reason", "reason")]
    redaction_note = " ".join(REDACTION_RULES.values())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Repair report {_esc(plan.get('id'))}</title>
<style>
body{{font:13px/1.5 Segoe UI,Arial,sans-serif;color:#1e293b;margin:24px;background:#fff}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:26px;border-bottom:1px solid #cbd5e1;padding-bottom:5px}}
table{{border-collapse:collapse;width:100%;margin-bottom:14px;font-size:12px}}
th,td{{border:1px solid #cbd5e1;padding:6px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}} pre{{white-space:pre-wrap;word-break:break-word}}
.muted{{color:#64748b}} .blocked{{color:#991b1b;font-weight:700}}
</style></head><body>
<h1>Android Repair Workflow Report</h1>
<p class="muted">Plan {_esc(plan.get('id'))} · Repair record {_esc(repair.get('reference') or plan.get('repair_record_id'))} · Status {_esc(plan.get('status'))}</p>
<p><strong>Safety:</strong> All modifying steps were technician-initiated, confirmation-bound and preflight-gated. No bootloader, FRP, MDM, ownership or device-protection bypass was attempted.</p>
<h2>Plan and warnings</h2>
<pre>{_pretty(plan)}</pre>
<ul>{warning_rows}</ul>
<h2>Preflight</h2>
<p>Status: <span class="{'blocked' if preflight.get('status') == 'blocked' else ''}">{_esc(preflight.get('status') or 'not run')}</span></p>
<table><thead><tr><th>Check</th><th>Status</th><th>Detail</th><th>Timestamp</th></tr></thead>
<tbody>{_rows(preflight.get('checks') or [], check_columns)}</tbody></table>
<p><strong>Blockers:</strong> {_esc(', '.join(preflight.get('blockers') or []) or 'none')}</p>
<pre>{_pretty({'identity': preflight.get('identity'), 'compatibility': preflight.get('compatibility'),
               'firmware_snapshot': preflight.get('firmware_snapshot'), 'warnings': preflight.get('warnings')})}</pre>
<h2>Executed steps</h2>
<table><thead><tr><th>#</th><th>Operation</th><th>Status</th><th>Actor</th><th>Started</th><th>Finished</th></tr></thead>
<tbody>{_rows(steps, step_columns)}</tbody></table>
<pre>{_pretty([{'id': item.get('id'), 'command': item.get('command'), 'result': item.get('result'),
               'error': item.get('error')} for item in steps])}</pre>
<h2>Rollback attempts</h2>
<table><thead><tr><th>Time</th><th>Operation</th><th>Status</th><th>Actor</th><th>Reason</th></tr></thead>
<tbody>{_rows(rollbacks, rollback_columns)}</tbody></table>
<pre>{_pretty(rollbacks)}</pre>
<h2>Post-repair verification</h2>
<pre>{_pretty(verification or {'status': 'not run'})}</pre>
<h2>Privacy and redaction note</h2><p>{_esc(redaction_note)}</p>
</body></html>"""


def write_repair_html_report(context, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_repair_html(context), encoding="utf-8")
    return path


def write_repair_pdf_report(context, path):
    """Generate a text-only, dependency-free PDF repair report."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = context.get("plan") or {}
    repair = context.get("repair_record") or {}
    preflight = context.get("preflight") or {}
    verification = context.get("verification") or {}
    pdf = _PDF(f"Penrose repair report {plan.get('id') or ''}")
    pdf.add_text("Penrose Mobile Service Lab", size=16, bold=True, colour=(0.06, 0.35, 0.47))
    pdf.add_text(f"Repair plan {plan.get('id') or 'unsaved'} — status {plan.get('status') or 'unknown'}")
    pdf.add_text(f"Repair record: {repair.get('reference') or plan.get('repair_record_id') or 'not associated'}")
    pdf.add_text(f"Device: {plan.get('device_serial_masked') or 'masked identifier unavailable'}")
    pdf.add_text("No bootloader, FRP, MDM, ownership or device-protection bypass was attempted.")
    pdf.heading("Warnings")
    for item in plan.get("warnings") or []:
        pdf.add_text("- " + str(item), size=9)
    if not plan.get("warnings"):
        pdf.add_text("No warnings were recorded.")
    pdf.heading("Preflight")
    pdf.add_text(f"Status: {preflight.get('status') or 'not run'}")
    for check in preflight.get("checks") or []:
        pdf.add_text(
            f"{check.get('name')}: {check.get('status')} — {check.get('detail')} ({check.get('timestamp')})",
            size=8,
        )
    for blocker in preflight.get("blockers") or []:
        pdf.add_text("Blocker: " + str(blocker), size=8)
    pdf.heading("Executed steps")
    for step in context.get("steps") or []:
        pdf.add_text(
            f"{step.get('sequence')}. {step.get('operation_id')}: {step.get('status')} "
            f"by {step.get('actor')} at {step.get('started_at')}", size=9, bold=True
        )
        pdf.add_text("Command: " + json.dumps(step.get("command") or {}, ensure_ascii=False), size=8)
        pdf.add_text("Result: " + json.dumps(step.get("result") or {}, ensure_ascii=False), size=8)
        if step.get("error"):
            pdf.add_text("Error: " + str(step.get("error")), size=8)
    if not context.get("steps"):
        pdf.add_text("No steps were executed.")
    pdf.heading("Rollback attempts")
    for item in context.get("rollbacks") or []:
        pdf.add_text(
            f"{item.get('created_at')} {item.get('operation_id')} {item.get('status')}: "
            f"{item.get('reason')}", size=8
        )
    if not context.get("rollbacks"):
        pdf.add_text("No rollback attempts were recorded.")
    pdf.heading("Post-repair verification")
    pdf.add_text("Verdict: " + str(verification.get("verdict") or "not run"), size=11, bold=True)
    pdf.add_text("Summary: " + json.dumps(verification.get("summary") or {}, ensure_ascii=False), size=8)
    for limitation in verification.get("limitations") or []:
        pdf.add_text("Limitation: " + str(limitation), size=8)
    pdf.heading("Privacy and redaction note")
    for rule in REDACTION_RULES.values():
        pdf.add_text("- " + rule, size=8)
    return pdf.build(path)


def repair_report_filename(plan_id, created_at, report_format):
    return safe_filename(f"repair-{plan_id}-{created_at}") + "." + report_format


__all__ = [
    "render_repair_html",
    "repair_report_filename",
    "write_repair_html_report",
    "write_repair_pdf_report",
]
