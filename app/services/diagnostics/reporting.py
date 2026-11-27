"""HTML and dependency-free PDF report generation for diagnostic sessions."""

import html
import json
import re
from pathlib import Path

from .config import DIAGNOSTIC_MODULES
from .redaction import REDACTION_RULES


def safe_filename(value):
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "diagnostic")).strip("._")
    return (text or "diagnostic")[:120]


def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _pretty(value):
    return html.escape(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _badge(status):
    css = {
        "detected": "#166534", "instrument": "#075985", "manual": "#854d0e", "inferred": "#6b21a8",
        "unavailable": "#475569", "unsupported": "#475569", "error": "#991b1b",
        "passed": "#166534", "warning": "#854d0e", "failed": "#991b1b",
    }.get(str(status), "#334155")
    return f'<span style="background:{css};color:#fff;padding:2px 7px;border-radius:10px;font-size:11px">{_esc(status)}</span>'


def render_html_report(session, session_id=None, repair_record=None, observations=None):
    """Return a complete standalone HTML report."""
    device = session.device.to_dict()
    rows = []
    for test in session.tests:
        evidence_rows = "".join(
            f"<tr><td>{_badge(item['status'])}</td><td>{_esc(item['name'])}</td>"
            f"<td>{_esc(item['value'])}</td><td>{_esc(item['source'])}</td>"
            f"<td>{_esc(item['confidence'])}</td><td>{_esc(item['reason'] or '')}</td></tr>"
            for item in (test.to_dict()["observed_evidence"])
        )
        rows.append(
            f"<tr><td>{_esc(test.key)}</td><td>{_badge(test.status)}</td>"
            f"<td>{_esc(test.title)}</td><td>{_esc('; '.join(test.instructions))}</td>"
            f"<td>{_esc('; '.join(test.limitations))}</td></tr>"
            f'<tr><td colspan="5"><table width="100%"><thead><tr><th>Status</th><th>Field</th>'
            f"<th>Value</th><th>Source</th><th>Confidence</th><th>Reason</th></tr></thead>"
            f"<tbody>{evidence_rows}</tbody></table></td></tr>"
        )
    finding_rows = "".join(
        f"<tr><td>{_esc(item.finding_id)}</td><td>{_esc(item.severity)}</td><td>{_esc(item.title)}</td>"
        f"<td>{_pretty(item.observed_evidence)}</td><td>{_esc('; '.join(item.possible_causes))}</td>"
        f"<td>{_esc(item.confidence_level)} — {_esc(item.confidence_rationale)}</td>"
        f"<td>{_esc('; '.join(item.recommended_inspection_steps))}</td>"
        f"<td>{_esc('; '.join(item.required_tools))}</td>"
        f"<td>{_esc(item.physical_inspection_required)}</td><td>{_esc('; '.join(item.limitations))}</td></tr>"
        for item in session.findings
    ) or '<tr><td colspan="10">No rule-based findings were triggered.</td></tr>'
    observation_rows = "".join(
        f"<tr><td>{_esc(item.get('kind'))}</td><td>{_esc(item.get('created_at'))}</td>"
        f"<td>{_esc(item.get('author'))}</td><td>{_esc(item.get('text'))}</td></tr>"
        for item in (observations or [])
    ) or '<tr><td colspan="4">No technician observations recorded.</td></tr>'
    not_run = sorted(set(DIAGNOSTIC_MODULES) - set(session.modules))
    device_fields = "".join(
        f"<tr><td>{_esc(name)}</td><td>{_badge(item['status'])}</td><td>{_esc(item['value'])}</td>"
        f"<td>{_esc(item['source'])}</td><td>{_esc(item['confidence'])}</td>"
        f"<td>{_esc(item['reason'] or '')}</td></tr>"
        for name, item in device["fields"].items()
    )
    redaction_note = " ".join(REDACTION_RULES.values())
    repair_text = _pretty(repair_record) if repair_record else "Not associated with a repair record."
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Diagnostic report {_esc(session_id or '')}</title>
<style>
body{{font:13px/1.5 Segoe UI,Arial,sans-serif;color:#1e293b;margin:24px;background:#fff}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:28px;border-bottom:1px solid #cbd5e1;padding-bottom:5px}}
table{{border-collapse:collapse;width:100%;margin-bottom:14px;font-size:12px}}
th,td{{border:1px solid #cbd5e1;padding:6px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}} .muted{{color:#64748b}} pre{{white-space:pre-wrap;word-break:break-word}}
</style></head><body>
<h1>Android Hardware Diagnostic Report</h1>
<p class="muted">Session {_esc(session_id or 'unsaved')} · Created {_esc(session.created_at)} · Status {_esc(session.status)}</p>
<p><strong>Repair record association:</strong> {repair_text}</p>
<p><strong>Safety:</strong> Read-only diagnostics. No flashing, unlocking, device writes, destructive storage tests, audio recording or personal image capture were performed.</p>
<h2>Device identification with provenance</h2>
<p>Masked identifier: {_esc(device['serial'])} · Connection: {_esc(device['connection_mode'])}</p>
<table><thead><tr><th>Field</th><th>Status</th><th>Value</th><th>Source</th><th>Confidence</th><th>Reason</th></tr></thead><tbody>{device_fields}</tbody></table>
<h2>Tests run</h2><p>Modules: {_esc(', '.join(session.modules))}</p><p>Not run: {_esc(', '.join(not_run) or 'none')}</p>
<table><thead><tr><th>Key</th><th>Status</th><th>Title</th><th>Instructions</th><th>Limitations</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>Rule-based findings</h2>
<table><thead><tr><th>ID</th><th>Severity</th><th>Title</th><th>Evidence</th><th>Possible causes</th><th>Confidence</th><th>Next steps</th><th>Tools</th><th>Physical</th><th>Limitations</th></tr></thead><tbody>{finding_rows}</tbody></table>
<h2>Technician observations and recommendations</h2>
<table><thead><tr><th>Kind</th><th>Created</th><th>Author</th><th>Text</th></tr></thead><tbody>{observation_rows}</tbody></table>
<h2>Log intelligence</h2><pre>{_pretty(session.log_summary.to_dict() if session.log_summary else {'status': 'unavailable', 'reason': 'No logs were analysed.'})}</pre>
<h2>Instrument state</h2><pre>{_pretty(session.instrument_states)}</pre>
<h2>Privacy and redaction note</h2><p>{_esc(redaction_note)}</p>
</body></html>"""


class _PDF:
    """Minimal PDF 1.4 writer using only the standard library."""

    def __init__(self, title):
        self.title = title
        self.pages = []
        self.lines = []
        self.y = 760

    def _escape(self, text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    def add_text(self, text, size=10, bold=False, colour=(0.1, 0.15, 0.2)):
        font = "F2" if bold else "F1"
        max_chars = max(20, int(95 * 10 / size))
        chunks = text.splitlines() or [""]
        wrapped = []
        for chunk in chunks:
            while len(chunk) > max_chars:
                cut = chunk.rfind(" ", 0, max_chars)
                cut = cut if cut > 0 else max_chars
                wrapped.append(chunk[:cut])
                chunk = chunk[cut:].lstrip()
            wrapped.append(chunk)
        for chunk in wrapped:
            if self.y < 60:
                self.new_page()
            r, g, b = colour
            self.lines.append(
                f"BT /{font} {size} Tf {r:.2f} {g:.2f} {b:.2f} rg 48 {self.y} Td ({self._escape(chunk)}) Tj ET"
            )
            self.y -= size + 4

    def heading(self, text):
        self.y -= 8
        self.add_text(text, size=14, bold=True, colour=(0.06, 0.35, 0.47))
        self.y -= 4

    def new_page(self):
        self.pages.append("\n".join(self.lines))
        self.lines = []
        self.y = 760

    def build(self, path):
        if self.lines or not self.pages:
            self.new_page()
        objects = {}
        object_id = 1
        font_regular = object_id
        objects[object_id] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        object_id += 1
        font_bold = object_id
        objects[object_id] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
        object_id += 1
        pages_id = object_id
        object_id += 1
        page_ids = []
        content_ids = []
        for content in self.pages:
            content_id = object_id
            object_id += 1
            encoded = content.encode("latin-1", errors="replace")
            objects[content_id] = f"<< /Length {len(encoded)} >>\nstream\n{content}\nendstream"
            content_ids.append(content_id)
            page_id = object_id
            object_id += 1
            objects[page_id] = (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_regular} 0 R /F2 {font_bold} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            )
            page_ids.append(page_id)
        objects[pages_id] = (
            f"<< /Type /Pages /Kids [{' '.join(f'{item} 0 R' for item in page_ids)}] /Count {len(page_ids)} >>"
        )
        catalog_id = object_id
        objects[catalog_id] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>"
        object_id += 1
        info_id = object_id
        objects[info_id] = f"<< /Title ({self._escape(self.title)}) /Producer (Penrose Mobile Service Lab) >>"

        output = ["%PDF-1.4"]
        offsets = {}
        for number in sorted(objects):
            offsets[number] = sum(len(part.encode("latin-1", errors="replace")) + 1 for part in output)
            output.append(f"{number} 0 obj\n{objects[number]}\nendobj")
        xref_offset = sum(len(part.encode("latin-1", errors="replace")) + 1 for part in output)
        count = max(objects) + 1
        output.append(f"xref\n0 {count}\n0000000000 65535 f ")
        for number in range(1, count):
            output.append(f"{offsets.get(number, 0):010d} 00000 n ")
        output.append(
            f"trailer\n<< /Size {count} /Root {catalog_id} 0 R /Info {info_id} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF"
        )
        path.write_bytes("\n".join(output).encode("latin-1", errors="replace"))
        return path


def write_html_report(session, path, session_id=None, repair_record=None, observations=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_html_report(session, session_id, repair_record, observations), encoding="utf-8"
    )
    return path


def write_pdf_report(session, path, session_id=None, repair_record=None, observations=None):
    """Generate a text-only PDF. Missing data is listed explicitly."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = _PDF(f"Penrose diagnostic report {session_id or ''}")
    pdf.add_text("Penrose Mobile Service Lab", size=16, bold=True, colour=(0.06, 0.35, 0.47))
    pdf.add_text(f"Diagnostic report — session {session_id or 'unsaved'}")
    pdf.add_text(f"Created: {session.created_at}    Status: {session.status}")
    if repair_record:
        pdf.add_text("Repair record: " + json.dumps(repair_record, ensure_ascii=False, default=str))
    else:
        pdf.add_text("Repair record: not associated")
    pdf.add_text("Read-only diagnostics. No device writes, flashing, destructive tests, audio recording or image capture.")
    pdf.heading("Device identification (masked identifier)")
    pdf.add_text(f"Identifier: {session.device.serial}    Connection: {session.device.connection_mode}")
    for name, item in session.device.fields.items():
        pdf.add_text(f"{name}: {item.value if item.value is not None else 'unavailable'} [{item.status}] source={item.source} confidence={item.confidence}", size=9)
        if item.reason:
            pdf.add_text("  reason: " + str(item.reason), size=8)
    pdf.heading("Tests run")
    pdf.add_text("Modules: " + ", ".join(session.modules))
    pdf.add_text("Not run: " + ", ".join(sorted(set(DIAGNOSTIC_MODULES) - set(session.modules))))
    for test in session.tests:
        pdf.add_text(f"{test.key}: {test.status} — {test.title}", size=11, bold=True)
        for item in test.observed_evidence:
            pdf.add_text(f"  {item.name}: {item.value if item.value is not None else 'unavailable'} [{item.status}] source={item.source}", size=8)
        for limitation in test.limitations:
            pdf.add_text("  limitation: " + limitation, size=8)
    pdf.heading("Findings")
    if session.findings:
        for finding in session.findings:
            pdf.add_text(f"{finding.finding_id} — {finding.title} ({finding.severity})", size=11, bold=True)
            pdf.add_text("Possible causes: " + "; ".join(finding.possible_causes), size=9)
            pdf.add_text(f"Confidence: {finding.confidence_level} — {finding.confidence_rationale}", size=9)
            pdf.add_text("Next steps: " + "; ".join(finding.recommended_inspection_steps), size=9)
            pdf.add_text("Tools: " + "; ".join(finding.required_tools), size=9)
            pdf.add_text(f"Physical inspection: {finding.physical_inspection_required}", size=9)
            pdf.add_text("Limitations: " + "; ".join(finding.limitations), size=8)
    else:
        pdf.add_text("No rule-based findings were triggered.")
    pdf.heading("Technician observations")
    if observations:
        for item in observations:
            pdf.add_text(f"{item.get('kind')} / {item.get('created_at')} / {item.get('author')}: {item.get('text')}", size=9)
    else:
        pdf.add_text("No technician observations recorded.")
    pdf.heading("Privacy and redaction note")
    for rule in REDACTION_RULES.values():
        pdf.add_text("- " + rule, size=8)
    pdf.heading("Log intelligence summary")
    if session.log_summary:
        pdf.add_text("Categories: " + json.dumps(session.log_summary.categories, ensure_ascii=False), size=8)
        pdf.add_text("Severities: " + json.dumps(session.log_summary.severities, ensure_ascii=False), size=8)
        pdf.add_text(f"Repeated groups: {len(session.log_summary.repeated_events)}", size=8)
    else:
        pdf.add_text("No logs were analysed.")
    return pdf.build(path)


__all__ = [
    "render_html_report",
    "safe_filename",
    "write_html_report",
    "write_pdf_report",
]
