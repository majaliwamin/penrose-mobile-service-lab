"""Remote email registration storage.

The service stores only what is needed to contact an operator:

* the normalised email address and its domain,
* a lifecycle status (``pending`` / ``verified`` / ``archived``),
* the submission source and an explicit consent flag,
* a truncated SHA-256 digest of the client fingerprint (never the raw IP or
  user agent), and
* an optional redacted operator note.

Every statement is written with SQLAlchemy so the exact same code path works on
the SQLite workspace and on a PostgreSQL deployment selected through
``PENROSE_DATABASE_URL``.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import deque
from datetime import UTC, datetime

from sqlalchemy import func

from app.core.database import get_session, init_db, session_scope
from app.core.redaction import snippet
from app.models.registration import EmailRegistration

EMAIL_MAX_LENGTH = 254
LOCAL_MAX_LENGTH = 64
DOMAIN_MAX_LENGTH = 255
ALLOWED_STATUSES = ("pending", "verified", "archived")
ALLOWED_SOURCES = ("remote", "web", "api", "desktop", "import")

_LOCAL_PART = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+$")
_DOMAIN_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class RegistrationError(ValueError):
    """Raised when a registration request is invalid."""


class RegistrationRateLimited(RegistrationError):
    """Raised when one client submits too many registration attempts."""


class RegistrationNotFound(RegistrationError):
    """Raised when a registration id does not exist."""


def normalise_email(value):
    """Validate and normalise an email address for storage.

    The local part is lower-cased for duplicate detection. The domain is
    lower-cased and validated label by label without doing DNS lookups, so the
    function is deterministic and safe to call on untrusted input.
    """
    if not isinstance(value, str):
        raise RegistrationError("email must be a string")
    email = value.strip()
    if not email:
        raise RegistrationError("email is required")
    if len(email) > EMAIL_MAX_LENGTH:
        raise RegistrationError(f"email must be at most {EMAIL_MAX_LENGTH} characters")
    if email.count("@") != 1:
        raise RegistrationError("email must contain exactly one @")
    local, domain = email.rsplit("@", 1)
    if not local or len(local) > LOCAL_MAX_LENGTH:
        raise RegistrationError("email local part is invalid")
    if (
        not _LOCAL_PART.match(local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
    ):
        raise RegistrationError("email local part is invalid")
    domain = domain.strip().lower()
    if not domain or len(domain) > DOMAIN_MAX_LENGTH:
        raise RegistrationError("email domain is invalid")
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise RegistrationError("email domain is invalid")
    labels = domain.split(".")
    if len(labels) < 2 or any(
        not label or not _DOMAIN_LABEL.match(label) for label in labels
    ):
        raise RegistrationError("email domain is invalid")
    tld = labels[-1]
    if len(tld) < 2 or not tld.isalpha():
        raise RegistrationError("email domain is invalid")
    return f"{local.lower()}@{domain}", domain


def _clean_source(source):
    value = str(source or "remote").strip().lower()
    if value not in ALLOWED_SOURCES:
        raise RegistrationError(
            f"source must be one of {', '.join(ALLOWED_SOURCES)}"
        )
    return value


def _clean_status(status):
    value = str(status or "").strip().lower()
    if value not in ALLOWED_STATUSES:
        raise RegistrationError(
            f"status must be one of {', '.join(ALLOWED_STATUSES)}"
        )
    return value


def _client_digest(client):
    """Return a short, non-reversible digest of the client fingerprint."""
    material = str(client or "").strip()
    if not material:
        return ""
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


class RegistrationService:
    """Store and manage remote email registrations."""

    def __init__(self, db_path=None, *, audit=None, clock=None,
                 rate_limit=8, rate_window_seconds=600):
        self.db_path = db_path
        init_db(db_path)
        self.audit = audit
        self.clock = clock or (lambda: datetime.now(UTC))
        self.rate_limit = max(0, int(rate_limit))
        self.rate_window_seconds = max(1, int(rate_window_seconds))
        self._recent: dict[str, deque] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- public
    def capabilities(self):
        return {
            "service": "registration",
            "version": "phase26",
            "storage": "sqlalchemy",
            "sqlite_compatible": True,
            "postgres_supported": True,
            "statuses": list(ALLOWED_STATUSES),
            "sources": list(ALLOWED_SOURCES),
            "public_submission": True,
            "rate_limit": {
                "max_submissions": self.rate_limit,
                "window_seconds": self.rate_window_seconds,
            },
        }

    def submit(self, *, email, consent=False, source="remote", notes=None,
               client=None):
        """Record a registration.

        Returns a small result dictionary. Repeated submissions of the same
        normalised email are idempotent: the existing row is kept and
        ``created`` is ``False``. The public API deliberately does not expose
        that flag so it cannot be used to enumerate registered addresses.
        """
        client_hash = _client_digest(client)
        # Rate-limit before validation so malformed submissions cannot avoid the
        # budget while still being cheap to reject.
        self._check_rate(client_hash)
        normalised, domain = normalise_email(email)
        if consent is not True:
            raise RegistrationError("consent is required to record a registration")
        source = _clean_source(source)
        now = self.clock()
        with session_scope(self.db_path) as session:
            row = (
                session.query(EmailRegistration)
                .filter(EmailRegistration.email == normalised)
                .one_or_none()
            )
            if row is None:
                row = EmailRegistration(
                    email=normalised,
                    email_domain=domain,
                    status="pending",
                    source=source,
                    consent=True,
                    client_hash=client_hash,
                    notes_redacted=self._note(notes),
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                created = True
            else:
                row.updated_at = now
                created = False
            session.flush()
            registration_id = row.id
        self._audit("registration.received", registration_id,
                    "created" if created else "duplicate")
        return {
            "id": registration_id,
            "email": normalised,
            "domain": domain,
            "status": "pending",
            "created": created,
        }

    def status(self, email):
        """Return the public status of one address, or ``None``.

        Used by the remote client to show a neutral "pending" state without
        confirming whether a different address exists.
        """
        normalised, _domain = normalise_email(email)
        with get_session(self.db_path) as session:
            row = (
                session.query(EmailRegistration)
                .filter(EmailRegistration.email == normalised)
                .one_or_none()
            )
            return {
                "email": normalised,
                "status": row.status if row else "pending",
            }

    def list_registrations(self, *, status=None, domain=None, limit=200):
        limit = max(1, min(int(limit), 1000))
        with get_session(self.db_path) as session:
            query = session.query(EmailRegistration)
            if status:
                query = query.filter(EmailRegistration.status == _clean_status(status))
            if domain:
                query = query.filter(
                    EmailRegistration.email_domain == str(domain).strip().lower()
                )
            rows = (
                query.order_by(
                    EmailRegistration.created_at.desc(),
                    EmailRegistration.id.desc(),
                )
                .limit(limit)
                .all()
            )
            return [row.public() for row in rows]

    def verify(self, registration_id, *, actor="local-user",
               role="administrator"):
        with session_scope(self.db_path) as session:
            row = session.get(EmailRegistration, int(registration_id))
            if row is None:
                raise RegistrationNotFound(
                    f"registration {registration_id} does not exist"
                )
            if row.status != "verified":
                now = self.clock()
                row.status = "verified"
                row.verified_at = now
                row.updated_at = now
            payload = row.public()
        self._audit("registration.verified", registration_id, "verified",
                    actor=actor, role=role)
        return payload

    def archive(self, registration_id, *, actor="local-user",
                role="administrator"):
        with session_scope(self.db_path) as session:
            row = session.get(EmailRegistration, int(registration_id))
            if row is None:
                raise RegistrationNotFound(
                    f"registration {registration_id} does not exist"
                )
            row.status = "archived"
            row.updated_at = self.clock()
            payload = row.public()
        self._audit("registration.archived", registration_id, "archived",
                    actor=actor, role=role)
        return payload

    def stats(self):
        with get_session(self.db_path) as session:
            rows = (
                session.query(
                    EmailRegistration.status,
                    func.count(EmailRegistration.id),
                )
                .group_by(EmailRegistration.status)
                .all()
            )
            by_status = {status: count for status, count in rows}
            domains = (
                session.query(
                    EmailRegistration.email_domain,
                    func.count(EmailRegistration.id),
                )
                .group_by(EmailRegistration.email_domain)
                .order_by(func.count(EmailRegistration.id).desc())
                .limit(10)
                .all()
            )
        return {
            "total": sum(by_status.values()),
            "by_status": {
                status: by_status.get(status, 0) for status in ALLOWED_STATUSES
            },
            "top_domains": [
                {"domain": domain, "count": count} for domain, count in domains
            ],
        }

    # --------------------------------------------------------------- private
    def _check_rate(self, client_hash):
        if not client_hash or not self.rate_limit:
            return
        now = time.monotonic()
        cutoff = now - self.rate_window_seconds
        with self._lock:
            bucket = self._recent.setdefault(client_hash, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.rate_limit:
                raise RegistrationRateLimited(
                    "too many registration attempts; try again later"
                )
            bucket.append(now)
            # Opportunistically drop idle buckets so the map cannot grow without
            # bound on a long-running server.
            if len(self._recent) > 10_000:
                for key in list(self._recent):
                    idle = self._recent[key]
                    if not idle or idle[-1] < cutoff:
                        del self._recent[key]

    @staticmethod
    def _note(notes):
        if notes is None:
            return None
        text = snippet(str(notes), 500)
        return text or None

    def _audit(self, action, registration_id, outcome, *, actor="remote-client",
               role="system"):
        if self.audit is None:
            return
        self.audit.record(
            action,
            actor=actor,
            role=role,
            target_type="email_registration",
            target_id=str(registration_id),
            outcome=outcome,
        )


__all__ = [
    "ALLOWED_SOURCES",
    "ALLOWED_STATUSES",
    "RegistrationError",
    "RegistrationNotFound",
    "RegistrationRateLimited",
    "RegistrationService",
    "normalise_email",
]
