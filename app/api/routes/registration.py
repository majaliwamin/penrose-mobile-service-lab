"""HTTP routes for remote email registrations (Phase 26).

The mixin is composed into :class:`app.api.server.FirmwareAPIHandler`. It relies
on the handler supplying ``registration``, ``_identity``, ``_query_value`` and
``_as_bool``; it owns no server state of its own.
"""

from app.api.errors import APIError
from app.services.registration import (
    RegistrationError,
    RegistrationNotFound,
    RegistrationRateLimited,
)


class RegistrationRoutes:
    """Read and moderation endpoints for the registration service."""

    def _get_registrations(self, path, query):
        if path == "/api/registrations":
            return self._registration_list(query)
        if path == "/api/registrations/stats":
            self._identity(query=query, permission="user.manage", legacy_enforce=True)
            return 200, self.registration.stats()
        if path == "/api/registrations/capabilities":
            return 200, self.registration.capabilities()
        return None

    def _post_registrations(self, path, body):
        if path == "/api/registrations":
            return self._registration_submit(body)
        if path.startswith("/api/registrations/") and path.endswith("/verify"):
            return self._registration_moderate(path, body, "verify")
        if path.startswith("/api/registrations/") and path.endswith("/archive"):
            return self._registration_moderate(path, body, "archive")
        raise APIError(404, f"unknown registration endpoint: {path}")

    def _registration_list(self, query):
        identity = self._identity(
            query=query, permission="user.manage", legacy_enforce=True
        )
        registrations = self.registration.list_registrations(
            status=self._query_value(query, "status"),
            domain=self._query_value(query, "domain"),
            limit=self._query_value(query, "limit") or 200,
        )
        return 200, {
            "registrations": registrations,
            "count": len(registrations),
            "stats": self.registration.stats(),
            "viewer": identity["role"],
        }

    def _registration_submit(self, body):
        if not isinstance(body, dict):
            raise APIError(400, "a JSON object is required")
        client = "|".join(
            (
                str(self.client_address[0] or ""),
                str(self.headers.get("User-Agent", ""))[:400],
            )
        )
        try:
            result = self.registration.submit(
                email=body.get("email"),
                consent=self._as_bool(body.get("consent", False), "consent"),
                source=body.get("source") or "remote",
                notes=body.get("notes"),
                client=client,
            )
        except RegistrationRateLimited as exc:
            raise APIError(429, str(exc)) from exc
        except RegistrationError as exc:
            raise APIError(400, str(exc)) from exc
        # The response is identical for a new and an existing address so the
        # public endpoint cannot be used to enumerate registrations.
        return 202, {
            "status": "accepted",
            "registration": {"status": result["status"]},
        }

    def _registration_moderate(self, path, body, action):
        identity = self._identity(
            body=body, permission="user.manage", legacy_enforce=True
        )
        parts = path.strip("/").split("/")
        try:
            registration_id = int(parts[2])
        except (IndexError, ValueError) as exc:
            raise APIError(400, "registration id must be an integer") from exc
        try:
            if action == "verify":
                payload = self.registration.verify(
                    registration_id,
                    actor=identity.get("actor") or identity.get("username"),
                    role=identity["role"],
                )
            else:
                payload = self.registration.archive(
                    registration_id,
                    actor=identity.get("actor") or identity.get("username"),
                    role=identity["role"],
                )
        except RegistrationNotFound as exc:
            raise APIError(404, str(exc)) from exc
        return 200, {
            "status": "verified" if action == "verify" else "archived",
            "registration": payload,
        }
