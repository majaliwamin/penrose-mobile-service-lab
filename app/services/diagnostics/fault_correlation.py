"""Declarative, rule-based fault correlation. Rules never confirm hardware failure."""

import json
import os
from pathlib import Path

from .models import Finding
from .redaction import snippet

DEFAULT_RULES_PATH = Path(__file__).with_name("rules.json")
RULES_PATH_ENV = "PENROSE_DIAGNOSTICS_RULES"


def load_rules(path=None):
    """Load rules from the bundled JSON file or an explicit override path."""
    target = Path(path or os.environ.get(RULES_PATH_ENV) or DEFAULT_RULES_PATH)
    with target.open("r", encoding="utf-8") as handle:
        rules = json.load(handle)
    if not isinstance(rules, list):
        raise TypeError("diagnostic rules file must contain a JSON list")
    return rules


def _threshold(value, thresholds):
    if isinstance(value, str):
        values = thresholds.to_dict()
        if value in values:
            return values[value]
        try:
            return float(value)
        except ValueError as exc:
            raise TypeError(f"unknown rule threshold: {value}") from exc
    return value


def _flatten(session):
    context = {"tests": {}, "device": {}, "logs": {"categories": {}, "repeats": []}}
    for test in session.tests:
        values = {}
        for item in test.observed_evidence:
            values[item.name] = item
        context["tests"][test.key] = {"status": test.status, "severity": test.severity, "values": values}
    for name, item in session.device.fields.items():
        context["device"][name] = item
    if session.log_summary:
        context["logs"]["categories"] = session.log_summary.categories
        context["logs"]["repeats"] = session.log_summary.repeated_events
    return context


def _resolve(path, context):
    """Resolve a rule path, allowing keys that themselves contain dots."""
    current = context
    parts = path.split(".")
    while parts:
        if not isinstance(current, dict):
            return None, None
        matched = None
        for length in range(len(parts), 0, -1):
            candidate = ".".join(parts[:length])
            if candidate in current:
                matched = candidate
                current = current[candidate]
                parts = parts[length:]
                break
        if matched is None:
            # Test contexts expose evidence under `values`; rule paths may omit it.
            values = current.get("values")
            if isinstance(values, dict):
                for length in range(len(parts), 0, -1):
                    candidate = ".".join(parts[:length])
                    if candidate in values:
                        current = values[candidate]
                        parts = parts[length:]
                        matched = candidate
                        break
        if matched is None:
            return None, None
    if hasattr(current, "to_dict") and hasattr(current, "status"):
        data = current.to_dict()
        usable = current.status not in {"unavailable", "unsupported", "error"}
        return (current.value if usable else None), data
    if isinstance(current, dict) and "value" in current and "status" in current:
        usable = current["status"] not in {"unavailable", "unsupported", "error"}
        return (current["value"] if usable else None), current
    return current, {"field": path, "value": current, "status": "detected"}


def _evidence_record(field, value, data, threshold=None, note=None):
    record = {
        "field": field,
        "value": value,
        "status": (data or {}).get("status", "detected"),
        "source": (data or {}).get("source", "diagnostic_context"),
    }
    if (data or {}).get("evidence_ref"):
        record["evidence_ref"] = data["evidence_ref"]
    if threshold is not None:
        record["threshold"] = threshold
    if note:
        record["note"] = note
    return record


def _numeric(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def evaluate_condition(condition, context, thresholds):
    """Return (matched, evidence_record) for one declarative condition."""
    kind = condition.get("type")
    if kind in {"value_above", "value_below", "value_equals", "value_present"}:
        field = condition.get("field", "")
        value, data = _resolve(field, context)
        threshold = _threshold(condition.get("threshold"), thresholds) if "threshold" in condition else None
        record = _evidence_record(field, value, data, threshold)
        if kind == "value_present":
            matched = value is not None and value != ""
        elif kind == "value_equals":
            matched = value is not None and str(value) == str(condition.get("value"))
        else:
            number = _numeric(value)
            bound = _numeric(threshold)
            if number is None or bound is None:
                matched = False
            elif kind == "value_above":
                matched = number >= bound
            else:
                matched = number <= bound
        record["matched"] = matched
        return matched, record
    if kind == "test_status":
        test = condition.get("test", "")
        statuses = condition.get("statuses") or [condition.get("status")]
        value, data = _resolve(f"tests.{test}.status", context)
        record = _evidence_record(f"tests.{test}.status", value, data)
        record["matched"] = value in statuses
        return value in statuses, record
    if kind == "log_category_min":
        category = condition.get("category", "")
        count = int(context["logs"]["categories"].get(category, 0))
        threshold = _threshold(condition.get("threshold"), thresholds)
        record = {
            "field": f"logs.categories.{category}", "value": count, "status": "detected",
            "source": "logcat", "threshold": threshold, "matched": count >= threshold,
        }
        return count >= threshold, record
    if kind == "log_repeat_min":
        threshold = _threshold(condition.get("threshold"), thresholds)
        contains = str(condition.get("contains") or "").lower()
        category = condition.get("category")
        matches = []
        for repeat in context["logs"]["repeats"]:
            haystack = f"{repeat.get('summary', '')} {repeat.get('correlation_key', '')}".lower()
            if category and category not in haystack.lower():
                continue
            if contains and contains not in haystack:
                continue
            if repeat.get("count", 0) >= threshold:
                matches.append(repeat)
        record = {
            "field": "logs.repeated_events", "value": len(matches), "status": "detected",
            "source": "logcat", "threshold": threshold,
            "matched": bool(matches),
            "note": "Repeated redacted event groups; no raw message content is retained.",
        }
        if matches:
            record["examples"] = [snippet(item.get("summary", ""), 120) for item in matches[:3]]
        return bool(matches), record
    return False, {"field": kind, "value": None, "status": "error", "note": "unknown condition type"}


def evaluate_rules(session, thresholds, rules=None):
    """Evaluate rules against one diagnostic session and return findings."""
    rules = rules if rules is not None else load_rules()
    context = _flatten(session)
    findings = []
    for rule in rules:
        all_conditions = rule.get("all_conditions", [])
        any_conditions = rule.get("any_conditions", [])
        evidence = []
        matched = True
        for condition in all_conditions:
            ok, record = evaluate_condition(condition, context, thresholds)
            evidence.append(record)
            if not ok:
                matched = False
        any_matched = not any_conditions
        if any_conditions:
            for condition in any_conditions:
                ok, record = evaluate_condition(condition, context, thresholds)
                evidence.append(record)
                if ok:
                    any_matched = True
        if not matched or not any_matched:
            continue
        findings.append(Finding(
            finding_id=rule.get("finding_id", "UNNAMED_RULE"),
            title=rule.get("title", "Diagnostic finding"),
            category=rule.get("category", "general"),
            severity=rule.get("severity", "info"),
            observed_evidence=evidence,
            possible_causes=rule.get("possible_causes", []),
            confidence_level=rule.get("confidence_level", "low"),
            confidence_rationale=rule.get("confidence_rationale", ""),
            recommended_inspection_steps=rule.get("recommended_inspection_steps", []),
            required_tools=rule.get("required_tools", []),
            physical_inspection_required=rule.get("physical_inspection_required", "unknown"),
            limitations=[*rule.get("limitations", []), "This is an advisory finding, not a confirmed hardware failure."],
        ))
    return findings


__all__ = ["DEFAULT_RULES_PATH", "RULES_PATH_ENV", "evaluate_condition", "evaluate_rules", "load_rules"]
