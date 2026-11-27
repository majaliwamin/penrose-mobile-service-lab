"""Advisory before/after verification for controlled repair workflows."""

SEVERITY_ORDER = {"info": 0, "warning": 1, "error": 2, "critical": 3}


def _finding_map(session):
    return {
        str(item.get("finding_id")): item
        for item in ((session or {}).get("findings") or [])
        if item.get("finding_id")
    }


def _test_map(session):
    return {
        str(item.get("key")): item
        for item in ((session or {}).get("tests") or [])
        if item.get("key")
    }


class RepairVerifier:
    """Compare two Phase 8 sessions without claiming confirmed hardware repair."""

    def compare(self, before, after, plan=None):
        before = before or {}
        after = after or {}
        before_findings = _finding_map(before)
        after_findings = _finding_map(after)
        before_tests = _test_map(before)
        after_tests = _test_map(after)

        resolved = sorted(set(before_findings) - set(after_findings))
        persistent = sorted(set(before_findings) & set(after_findings))
        new = sorted(set(after_findings) - set(before_findings))
        high_new = [
            item for item in new
            if SEVERITY_ORDER.get(str(after_findings[item].get("severity")), 0) >= 2
        ]
        test_changes = []
        for key in sorted(set(before_tests) & set(after_tests)):
            old_status = before_tests[key].get("status")
            new_status = after_tests[key].get("status")
            if old_status != new_status:
                test_changes.append({
                    "key": key,
                    "before": old_status,
                    "after": new_status,
                    "evidence_ref": f"diagnostic_session:{after.get('id')}:test:{key}",
                })
        failures = [
            key for key, item in after_tests.items()
            if item.get("status") == "failed"
            and before_tests.get(key, {}).get("status") != "failed"
        ]

        if after.get("status") == "cancelled" or not after.get("id"):
            verdict = "inconclusive"
        elif high_new or failures:
            verdict = "failed"
        elif resolved and not high_new:
            verdict = "passed"
        else:
            verdict = "inconclusive"

        evidence = [
            {
                "name": "before_session",
                "value": before.get("id"),
                "status": "detected",
                "source": "diagnostic_session",
                "evidence_ref": f"diagnostic_session:{before.get('id')}",
            },
            {
                "name": "after_session",
                "value": after.get("id"),
                "status": "detected",
                "source": "diagnostic_session",
                "evidence_ref": f"diagnostic_session:{after.get('id')}",
            },
            {
                "name": "resolved_findings",
                "value": resolved,
                "status": "detected" if resolved else "unavailable",
                "source": "rule_correlation",
            },
        ]
        summary = {
            "verdict": verdict,
            "before_findings": len(before_findings),
            "after_findings": len(after_findings),
            "resolved_findings": resolved,
            "persistent_findings": persistent,
            "new_findings": new,
            "changed_tests": len(test_changes),
            "new_failures": failures,
            "advisory_only": True,
        }
        limitations = [
            "Diagnostic findings are advisory correlations, not confirmed hardware failures.",
            "Verification compares observable evidence only; it does not certify internal component condition.",
            "Missing or manual tests remain explicit and are not treated as passes.",
        ]
        if plan:
            plan_data = plan.to_dict() if hasattr(plan, "to_dict") else dict(plan)
            limitations.append(
                f"Verification is bound to repair plan {plan_data.get('id')} and its recorded actions."
            )
        return {
            "verdict": verdict,
            "summary": summary,
            "comparison": {
                "resolved_findings": resolved,
                "persistent_findings": persistent,
                "new_findings": new,
                "test_changes": test_changes,
                "new_failures": failures,
            },
            "evidence": evidence,
            "limitations": limitations,
        }


__all__ = ["RepairVerifier"]
