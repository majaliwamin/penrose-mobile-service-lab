"""Local workstation Device Agent.

The agent runs on the computer attached to Android devices. It is separate
from the handset-side MediaProjection APK.
"""

from .service import DeviceAgentService

__all__ = ["DeviceAgentService"]
