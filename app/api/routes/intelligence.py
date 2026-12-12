"""Penrose Intelligence analysis routes."""

class IntelligenceRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_intelligence(self, path, query):
        if path == "/api/intelligence/status":
            self._identity(query=query, permission="diagnostics.view")
            return 200, {
                "assistant": "Penrose Intelligence",
                "local_specialists": 4,
                "cloud_configured": self.server.intelligence.cloud.configured(),
                "mode": "hybrid",
                "execution": "analysis_only",
            }
        return None

    def _post_intelligence(self, path, body):
        if path == "/api/intelligence/chat":
            identity = self._identity(body=body, permission="diagnostics.view")
            return 200, self.server.intelligence.chat(
                message=body.get("message"), history=body.get("history"),
                context=body.get("context"), actor=identity.get("actor", "local-user"),
            )
        return None
