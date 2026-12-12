"""QA review, defect, case intelligence, compliance and analytics routes."""

from app.api.errors import APIError


class QualityRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_quality(self, path, query):
        quality = self.quality
        if path == "/api/quality/capabilities":
            return 200, quality.capabilities()
        if path == "/api/quality/qa/queue":
            return 200, quality.qa_queue(
                limit=self._as_int(self._query_value(query, "limit"), "limit")
                if self._query_value(query, "limit") else 50,
                include_completed=str(self._query_value(query, "include_completed")).lower() == "true",
            )
        if path == "/api/quality/qa/reviews":
            filters = {}
            record = self._query_value(query, "repair_record_id")
            if record:
                filters["repair_record_id"] = self._as_int(record, "repair_record_id")
            status = self._query_value(query, "status")
            if status:
                filters["status"] = status
            limit = self._query_value(query, "limit")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, quality.list_reviews(**filters)
        if path.startswith("/api/quality/qa/review/"):
            review_id = self._as_int(path.rsplit("/", 1)[-1], "review_id")
            data = quality.get_review(review_id)
            if data is None:
                raise APIError(404, f"QA review {review_id} was not found")
            return 200, data
        if path == "/api/quality/defects":
            filters = {}
            record = self._query_value(query, "repair_record_id")
            if record:
                filters["repair_record_id"] = self._as_int(record, "repair_record_id")
            status = self._query_value(query, "status")
            if status:
                filters["status"] = status
            return 200, quality.list_defects(**filters)
        if path == "/api/quality/cases":
            filters = {}
            for key in ("device", "category", "symptom", "finding", "action",
                        "outcome", "qa_status", "date_from", "date_to"):
                value = self._query_value(query, key)
                if value:
                    filters[key] = value
            limit = self._query_value(query, "limit")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, quality.search_cases(**filters)
        if path.startswith("/api/quality/case/"):
            tail = path[len("/api/quality/case/"):]
            if tail.endswith("/similar"):
                case_id = self._as_int(tail.rsplit("/", 1)[0], "case_id")
                data = quality.similar_cases(case_id)
                if data is None:
                    raise APIError(404, f"case {case_id} was not found")
                return 200, data
            case_id = self._as_int(tail, "case_id")
            data = quality.get_case(case_id)
            if data is None:
                raise APIError(404, f"case {case_id} was not found")
            return 200, data
        if path.startswith("/api/quality/compliance/completeness/"):
            record_id = self._as_int(path.rsplit("/", 1)[-1], "repair_record_id")
            data = quality.completeness(record_id)
            if data is None:
                raise APIError(404, f"repair record {record_id} was not found")
            return 200, data
        if path.startswith("/api/quality/compliance/timeline/"):
            record_id = self._as_int(path.rsplit("/", 1)[-1], "repair_record_id")
            data = quality.audit_timeline(record_id)
            if data is None:
                raise APIError(404, f"repair record {record_id} was not found")
            return 200, data
        if path == "/api/quality/compliance/exports":
            return 200, quality.list_exports(
                limit=self._as_int(self._query_value(query, "limit"), "limit")
                if self._query_value(query, "limit") else 50,
            )
        if path == "/api/quality/analytics":
            filters = {}
            for key in ("date_from", "date_to", "device", "category", "outcome", "qa_status"):
                value = self._query_value(query, key)
                if value:
                    filters[key] = value
            return 200, quality.metrics(**filters)
        if path == "/api/quality/audit/verify":
            return 200, quality.verify_audit_chain()
        return None

    def _post_quality(self, path, body):
        quality = self.quality
        if path.startswith("/api/quality/"):
            identity = self.security.phase10_identity(
                token=self._request_token(body),
                role=body.get("role"),
                actor=body.get("actor"),
            )
            body = dict(body)
            body["role"] = identity["phase10_role"]
            body["actor"] = identity["actor"]
        if path == "/api/quality/qa/review":
            result = quality.create_review(
                repair_record_id=self._as_int(body.get("repair_record_id"), "repair_record_id"),
                plan_id=body.get("plan_id"),
                verification_id=body.get("verification_id"),
                notes=body.get("notes"),
                manual_selection=bool(body.get("manual_selection", False)),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
            return 201, result
        if path.startswith("/api/quality/qa/review/"):
            tail = path[len("/api/quality/qa/review/"):]
            parts = tail.split("/")
            review_id = self._as_int(parts[0], "review_id")
            action = parts[1] if len(parts) > 1 else ""
            if action == "start":
                return 200, quality.start_review(
                    review_id, actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "item":
                item_id = self._as_int(body.get("item_id"), "item_id")
                return 200, quality.update_checklist_item(
                    review_id, item_id, status=body.get("status"),
                    evidence_ref=body.get("evidence_ref"), notes=body.get("notes"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "signoff":
                return 200, quality.signoff(
                    review_id, decision=body.get("decision"),
                    justification=body.get("justification"),
                    evidence_ref=body.get("evidence_ref"),
                    defect=body.get("defect"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "defect":
                return 201, quality.create_defect(
                    review_id, reason=body.get("reason"), severity=body.get("severity"),
                    corrective_action=body.get("corrective_action"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "reopen":
                return 200, quality.reopen(
                    review_id, reason=body.get("reason"), severity=body.get("severity"),
                    corrective_action=body.get("corrective_action"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "override":
                return 200, quality.override(
                    review_id, new_status=body.get("new_status"),
                    justification=body.get("justification"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-user"),
                    role=body.get("role", "qa_lead"),
                )
            if action == "report":
                return 201, quality.qa_report(
                    review_id, report_format=body.get("format", "html"),
                    role=body.get("role", "qa_lead"),
                    actor=body.get("actor", "local-user"),
                )
            raise APIError(404, f"unknown QA review action: {action}")
        if path.startswith("/api/quality/qa/defect/") and path.endswith("/resolve"):
            defect_id = self._as_int(path.rsplit("/", 2)[-2], "defect_id")
            return 200, quality.resolve_defect(
                defect_id, actor=body.get("actor", "local-technician"),
                role=body.get("role", "qa_reviewer"), note=body.get("note"),
            )
        if path == "/api/quality/case/index":
            return 201, quality.index_case(
                self._as_int(body.get("repair_record_id"), "repair_record_id"),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
        if path.startswith("/api/quality/case/") and path.endswith("/feedback"):
            case_id = self._as_int(path.rsplit("/", 2)[-2], "case_id")
            return 201, quality.record_feedback(
                case_id,
                source_case_id=self._as_int(body.get("source_case_id"), "source_case_id"),
                rating=body.get("rating"), note=body.get("note"),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
        if path == "/api/quality/compliance/export":
            return 201, quality.export_package(
                scope_type=body.get("scope_type"),
                scope_value=body.get("scope_value"),
                formats=body.get("formats"),
                actor=body.get("actor", "local-user"),
                role=body.get("role", "compliance"),
                redaction_acknowledged=bool(body.get("redaction_acknowledged", False)),
                date_from=body.get("date_from"),
                date_to=body.get("date_to"),
            )
        if path == "/api/quality/analytics/drilldown":
            return 200, quality.drilldown(
                body.get("metric_key"), role=body.get("role", "qa_lead"),
                limit=self._as_int(body.get("limit"), "limit") if body.get("limit") else 25,
                value=body.get("value"), date_from=body.get("date_from"),
                date_to=body.get("date_to"), device=body.get("device"),
                category=body.get("category"), outcome=body.get("outcome"),
                qa_status=body.get("qa_status"),
            )
        return None
