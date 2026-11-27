"""Optional external authenticity layer for Phase 14 manifests and audit exports.

The Phase 11/14 append-only SHA-256 chains remain local integrity controls. This
module adds an independently configured HMAC-SHA256 signer. Key bytes are read
from an environment variable at call time and are never persisted, logged,
returned or placed in an audit event. With no configured key the honest status
is ``unsigned_local_hash_chain``.
"""

import hashlib
import hmac
import os
import re
from typing import ClassVar

from .common import canonical_json, redact

UNSIGNED = "unsigned_local_hash_chain"
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,78}$")
_DEFAULT_KEY_ENV = "PENROSE_RELEASE_HMAC_KEY"
_KEY_ENV_OVERRIDE = "PENROSE_RELEASE_HMAC_ENV"


class ManifestSigningError(ValueError):
    """Raised when signing configuration is invalid."""


class ManifestSigningService:
    """Pluggable HMAC signer with a safe, explicit unsigned default."""

    ALGORITHM: ClassVar[str] = "HMAC-SHA256"
    UNSIGNED: ClassVar[str] = UNSIGNED

    def __init__(self, *, env_name=None, resolver=None):
        self._env_name = str(env_name or os.environ.get(_KEY_ENV_OVERRIDE) or _DEFAULT_KEY_ENV)
        if not _ENV_NAME_RE.match(self._env_name):
            raise ManifestSigningError("signing key environment name must be an uppercase variable name")
        self._resolver = resolver or (lambda name: os.environ.get(name))

    @property
    def env_name(self):
        return self._env_name

    def _key(self):
        raw = self._resolver(self._env_name)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            key = raw
        else:
            key = str(raw).strip().encode("utf-8")
        return key or None

    def status(self):
        key = self._key()
        if key is None:
            return {
                "status": UNSIGNED,
                "algorithm": "none",
                "key_ref": self._env_name,
                "key_value": "",
                "configured": False,
                "reason": "No signing key is configured; only local SHA-256 hash chains exist.",
            }
        return {
            "status": "configured",
            "algorithm": self.ALGORITHM,
            "key_ref": self._env_name,
            "key_value": "[MASKED]",
            "configured": True,
            "reason": "Signing key loaded from environment; value is never stored or displayed.",
            "key_length_bytes": len(key),
        }

    def sign(self, payload):
        key = self._key()
        if key is None:
            return {
                "status": UNSIGNED,
                "algorithm": "none",
                "key_ref": self._env_name,
                "signature": "",
                "signed_at": "",
                "reason": "No signing key is configured; artifact is not externally signed.",
            }
        from .common import now_iso

        material = canonical_json(payload).encode("utf-8")
        return {
            "status": "signed",
            "algorithm": self.ALGORITHM,
            "key_ref": self._env_name,
            "signature": hmac.new(key, material, hashlib.sha256).hexdigest(),
            "signed_at": now_iso(),
            "reason": "HMAC-SHA256 over canonical manifest payload; key value is not stored.",
        }

    def verify(self, payload, signature):
        key = self._key()
        if key is None:
            return {
                "status": UNSIGNED,
                "verified": False,
                "algorithm": "none",
                "key_ref": self._env_name,
                "reason": "No signing key is configured; external authenticity is unavailable.",
            }
        supplied = str((signature or {}).get("signature") or "")
        if not re.match(r"^[0-9a-f]{64}$", supplied):
            return {
                "status": "failed",
                "verified": False,
                "algorithm": self.ALGORITHM,
                "key_ref": self._env_name,
                "reason": "Signature is missing or malformed.",
            }
        expected = hmac.new(
            key, canonical_json(payload).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        verified = hmac.compare_digest(expected, supplied)
        return {
            "status": "verified" if verified else "failed",
            "verified": verified,
            "algorithm": self.ALGORITHM,
            "key_ref": self._env_name,
            "reason": (
                "Signature verified with configured key."
                if verified else "Signature does not match the canonical payload."
            ),
        }


def document_without_signature(document):
    """Return the checksum-stable manifest payload.

    The stored document is enriched with its own checksum and signature after
    hashing; both volatile fields are excluded so verification can recompute
    the original digest deterministically.
    """
    return {
        key: value for key, value in (document or {}).items()
        if key not in {"signature", "checksum_sha256"}
    }


def signing_payload(document, checksum):
    """Stable signed payload; excludes the signature object and volatile metadata."""
    return {
        "format": "penrose-external-signature-v1",
        "manifest_format": document.get("format", ""),
        "label": redact(document.get("label"), 120),
        "release_candidate": redact(document.get("release_candidate"), 80),
        "app_version": redact(document.get("app_version"), 40),
        "schema_version": redact(document.get("schema_version"), 40),
        "checksum_sha256": redact(checksum, 64),
        "artifacts": document.get("artifacts") or [],
    }


__all__ = [
    "UNSIGNED", "ManifestSigningError", "ManifestSigningService",
    "document_without_signature", "signing_payload",
]
