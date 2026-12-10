"""Phase 24 remote-device workstation (Penrose-owned implementation).

The workstation is deliberately opt-in. Importing this package never touches a
device; the caller must construct :class:`RemoteWorkstationService` with an
enabled configuration.
"""

from .config import FEATURE_FLAG, RemoteWorkstationConfig

__all__ = ["FEATURE_FLAG", "RemoteWorkstationConfig"]
