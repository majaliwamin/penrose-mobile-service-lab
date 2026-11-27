"""Firmware intelligence services (Phase 7)."""

from .compatibility import CompatibilityEngine
from .detector import FirmwareFormatDetector
from .importer import FirmwareImporter
from .integrity import FirmwareIntegrityEngine, safe_extract
from .metadata import FirmwareMetadataExtractor
from .repository import FirmwareRepository
from .workspace import FirmwareWorkspaceService

__all__ = [
    "CompatibilityEngine",
    "FirmwareFormatDetector",
    "FirmwareImporter",
    "FirmwareIntegrityEngine",
    "FirmwareMetadataExtractor",
    "FirmwareRepository",
    "FirmwareWorkspaceService",
    "safe_extract",
]
