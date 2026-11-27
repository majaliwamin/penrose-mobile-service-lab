"""HTML/PDF/JSON/CSV rendering for Phase 14 release-candidate packages.

All content passed to these helpers is already redacted by the calling
services. Missing evidence is rendered explicitly; no screenshot values or
invented pilot results are produced.
"""

import csv
import html
import json
from pathlib import Path

from app.services.diagnostics.reporting import _PDF, safe_filename


def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _pretty(value):
    return html.escape(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _table(items, columns, empty="No records were stored."):
    if not items:
        return f'<tr><td colspan="{len(columns)}">{_esc(empty)}</td></tr>'
    return "".join(
        "<tr>" + "".join(f"<td>{_esc(item.get(key))}</td>" for key, _label in columns) + "</tr>"
        for item in items
    )


def render_pilot_html(context):
    manifest = context.get("manifest") or {}
    gates = manifest.get("gates") or context.get("gates") or []
    validation = context.get("validation") or {}
    feedback = context.get("feedback") or {}
    limitations = context.get("limitations") or []
    gate_columns = [("name", "Gate"), ("status", "Status"),
                    ("detail", "Evidence-derived detail"), ("evidence_ref", "Evidence")]
    run_columns = [("id", "Run"), ("plan_id", "Plan"), ("status", "Signoff"),
                   ("actor", "Actor"), ("signed_off_at", "Signed off")]
    item_columns = [("id", "Item"), ("title", "Checklist item"), ("status", "Status"),
                    ("evidence_ref", "Evidence"), ("observed", "Observed"),
                    ("reason", "Reason"), ("limitations", "Limitations")]
    feedback_columns = [("id", "ID"), ("source_type", "Source"), ("rating", "Rating"),
                        ("status", "Status"), ("note", "Redacted note")]
    limitation_columns = [("id", "ID"), ("title", "Limitation"),
                          ("status", "Status"), ("detail", "Detail")]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{_esc(manifest.get('label') or 'Penrose release candidate')}</title>
<style>
body{{font:13px/1.5 Segoe UI,Arial,sans-serif;color:#1e293b;margin:24px;background:#fff}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:26px;border-bottom:1px solid #cbd5e1;padding-bottom:5px}}
table{{border-collapse:collapse;width:100%;margin-bottom:14px;font-size:12px}}
th,td{{border:1px solid #cbd5e1;padding:6px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}} pre{{white-space:pre-wrap;word-break:break-word}}
.muted{{color:#64748b}} .warning{{color:#8a5a00;font-weight:700}}
</style></head><body>
<h1>{_esc(manifest.get('label') or 'Penrose release candidate')}</h1>
<p class="muted">Generated {_esc(manifest.get('generated_at'))} · Version {_esc(manifest.get('app_version'))} · Schema {_esc(manifest.get('schema_version'))}</p>
<p><strong>Safety:</strong> Phase 14 reports stored evidence only. It performs no device modification, flashing, IMEI/carrier lookup or external telemetry.</p>
<h2>Release-candidate summary</h2><pre>{_pretty({
    'overall_status': manifest.get('overall_status'),
    'ready': manifest.get('ready'),
    'blocking_checks': manifest.get('blocking_checks') or [],
    'incomplete_checks': manifest.get('incomplete_checks') or [],
    'checksum_sha256': manifest.get('checksum_sha256'),
    'build_id': manifest.get('build_id'),
    'commit_hash': manifest.get('commit_hash'),
    'commit_source': manifest.get('commit_source'),
    'signature_status': (manifest.get('signature') or {}).get('status', 'unsigned_local_hash_chain'),
})}</pre>
<h2>Readiness gates</h2>
<table><thead><tr><th>Gate</th><th>Status</th><th>Detail</th><th>Evidence</th></tr></thead>
<tbody>{_table(gates, gate_columns, 'No gates were evaluated.')}</tbody></table>
<h2>Validation runs and checklist</h2>
<table><thead><tr><th>Run</th><th>Plan</th><th>Signoff</th><th>Actor</th><th>Signed off</th></tr></thead>
<tbody>{_table(validation.get('runs') or [], run_columns, 'No validation runs were recorded.')}</tbody></table>
<table><thead><tr><th>Item</th><th>Checklist item</th><th>Status</th><th>Evidence</th><th>Notes</th></tr></thead>
<tbody>{_table(validation.get('items') or [], item_columns, 'No checklist results were recorded.')}</tbody></table>
<h2>Feedback incorporation</h2>
<table><thead><tr><th>ID</th><th>Source</th><th>Rating</th><th>Status</th><th>Redacted note</th></tr></thead>
<tbody>{_table(feedback.get('feedback') or [], feedback_columns, 'No pilot feedback was recorded.')}</tbody></table>
<h2>Known limitations</h2>
<table><thead><tr><th>ID</th><th>Limitation</th><th>Status</th><th>Detail</th></tr></thead>
<tbody>{_table(limitations, limitation_columns, 'No limitations were recorded.')}</tbody></table>
<h2>Artifacts and privacy</h2><pre>{_pretty(manifest.get('artifacts') or [])}</pre>
<p>{_esc(manifest.get('privacy_note') or context.get('privacy_note') or '')}</p>
</body></html>"""


def write_pilot_html_report(context, path):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_pilot_html(context), encoding="utf-8")
    return target


def write_pilot_pdf_report(context, path):
    """Generate a text-only PDF from redacted release evidence."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = context.get("manifest") or {}
    pdf = _PDF("Penrose release candidate report")
    pdf.add_text("Penrose Mobile Service Lab", size=16, bold=True, colour=(0.06, 0.35, 0.47))
    pdf.add_text(f"Release candidate: {manifest.get('label') or 'unavailable'}")
    pdf.add_text(f"Generated: {manifest.get('generated_at') or 'unavailable'}")
    pdf.add_text("No device modification, flashing, IMEI/carrier lookup or telemetry.")
    pdf.heading("Release-candidate summary")
    pdf.add_text(json.dumps({
        "overall_status": manifest.get("overall_status"),
        "ready": manifest.get("ready"),
        "blocking_checks": manifest.get("blocking_checks") or [],
        "incomplete_checks": manifest.get("incomplete_checks") or [],
        "build_id": manifest.get("build_id"),
        "commit_hash": manifest.get("commit_hash"),
        "signature_status": (manifest.get("signature") or {}).get("status", "unsigned_local_hash_chain"),
    }, ensure_ascii=False), size=8)
    pdf.heading("Readiness gates")
    for item in manifest.get("gates") or []:
        pdf.add_text(f"{item.get('name')}: {item.get('status')} — {item.get('detail')}", size=8)
    pdf.heading("Validation runs")
    for item in (context.get("validation") or {}).get("runs") or []:
        pdf.add_text(
            f"Run {item.get('id')} plan {item.get('plan_id')}: {item.get('status')} "
            f"by {item.get('actor')}", size=8,
        )
    pdf.heading("Validation checklist")
    for item in (context.get("validation") or {}).get("items") or []:
        pdf.add_text(f"{item.get('title')}: {item.get('status')} evidence={item.get('evidence_ref')}", size=8)
    pdf.heading("Feedback incorporation")
    for item in (context.get("feedback") or {}).get("feedback") or []:
        pdf.add_text(
            f"{item.get('id')} {item.get('rating')} {item.get('status')}: {item.get('note')}", size=8,
        )
    pdf.heading("Known limitations")
    for item in context.get("limitations") or []:
        pdf.add_text(f"{item.get('title')}: {item.get('detail')}", size=8)
    pdf.heading("Privacy note")
    pdf.add_text(str(manifest.get("privacy_note") or context.get("privacy_note") or ""), size=8)
    return pdf.build(target)


def write_pilot_json(context, path):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(context, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return target


def write_pilot_csv(context, path):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in (context.get("manifest") or {}).get("gates") or []:
        rows.append(["gate", item.get("name", ""), item.get("status", ""),
                     item.get("detail", ""), item.get("evidence_ref", "")])
    for item in (context.get("validation") or {}).get("runs") or []:
        rows.append(["validation_run", item.get("id", ""), item.get("status", ""),
                     item.get("summary", ""), item.get("evidence_ref", "")])
    for item in (context.get("validation") or {}).get("items") or []:
        rows.append(["validation_item", item.get("id", ""), item.get("status", ""),
                     item.get("title", ""), item.get("evidence_ref", "")])
    for item in (context.get("feedback") or {}).get("feedback") or []:
        rows.append(["feedback", item.get("id", ""), item.get("rating", ""),
                     item.get("status", ""), item.get("note", "")])
    for item in context.get("limitations") or []:
        rows.append(["limitation", item.get("id", ""), item.get("status", ""),
                     item.get("title", ""), item.get("detail", "")])
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["record_type", "id", "status", "label", "evidence_or_detail"])
        writer.writerows(rows)
    return target


def pilot_report_filename(label, report_format):
    return safe_filename(f"release-{label}") + "." + report_format


__all__ = [
    "pilot_report_filename", "render_pilot_html", "write_pilot_csv",
    "write_pilot_html_report", "write_pilot_json", "write_pilot_pdf_report",
]
