"""Evidence-based diagnostics, including dead-phone assessment workflows."""

from .dead_phone_assessment import assess_dead_phone
from .service import DiagnosticsWorkspaceService

__all__ = ["DiagnosticsWorkspaceService", "assess_dead_phone"]
