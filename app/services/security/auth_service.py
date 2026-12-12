"""Local authentication, password hashing and session management.

New passwords are stored as Argon2id hashes. Existing PBKDF2-HMAC-SHA256
hashes remain verifiable and are upgraded after a successful login. Session tokens are generated with ``secrets.token_urlsafe`` and stored
only as SHA-256 digests. No raw password or raw token reaches the database,
logs, reports or audit events.
"""

import hashlib
import hmac
import os
import re
import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.database import get_session, session_scope
from app.core.redaction import snippet

from .rbac_service import RBACService, normalise_role

PBKDF2_ALGORITHM = "pbkdf2_sha256"
PASSWORD_ALGORITHM = "argon2id"
DEFAULT_ITERATIONS = 210_000
_ARGON2 = PasswordHasher(time_cost=3, memory_cost=65_536, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)
MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 30
MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_LENGTH = 128
PASSWORD_LENGTH_ENV = "PENROSE_MIN_PASSWORD_LENGTH"
USERNAME_LENGTH_ENV = "PENROSE_MAX_USERNAME_LENGTH"
SESSION_TTL_SECONDS = 8 * 60 * 60
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{3,80}$")


def _env_int(name, default, minimum, maximum):
    """Read one whole number from the environment inside fixed limits."""
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def min_password_length():
    """Password floor. It is 6 by default and never lower."""
    return _env_int(
        PASSWORD_LENGTH_ENV, MIN_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, MAX_PASSWORD_LENGTH
    )


def max_username_length():
    """Username ceiling. It is 30 by default."""
    return _env_int(USERNAME_LENGTH_ENV, MAX_USERNAME_LENGTH, MIN_USERNAME_LENGTH, 80)


def _now():
    return datetime.now(UTC)


def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _hash_password(password, salt=None, iterations=DEFAULT_ITERATIONS):
    """Create a current Argon2id password hash with an embedded random salt."""
    return _ARGON2.hash(password)


def _verify_password(password, stored_hash, salt, iterations):
    """Verify current Argon2id or legacy PBKDF2 hashes."""
    if str(stored_hash or "").startswith("$argon2id$"):
        try:
            return _ARGON2.verify(stored_hash, str(password or ""))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
    if str(stored_hash or "").startswith(f"{PBKDF2_ALGORITHM}$"):
        digest = str(stored_hash).split("$", 1)[1]
        supplied = hashlib.pbkdf2_hmac(
            "sha256", str(password or "").encode("utf-8"),
            bytes.fromhex(salt), int(iterations or DEFAULT_ITERATIONS),
        ).hex()
        return hmac.compare_digest(digest, supplied)
    return False


def _password_hash_needs_rehash(stored_hash):
    if not str(stored_hash or "").startswith("$argon2id$"):
        return True
    try:
        return _ARGON2.check_needs_rehash(stored_hash)
    except (VerificationError, InvalidHashError):
        return True


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _validate_username(username):
    value = snippet(username or "", 80).strip()
    maximum = max_username_length()
    if not _USERNAME_RE.fullmatch(value) or len(value) > maximum:
        raise ValueError(
            f"username must be {MIN_USERNAME_LENGTH}-{maximum} characters "
            "using letters, digits, . _ @ or -"
        )
    return value


def _validate_password(password):
    minimum = min_password_length()
    if not isinstance(password, str) or len(password) < minimum:
        raise ValueError(f"password must be at least {minimum} characters")
    if not any(char.isalnum() for char in password):
        raise ValueError("password must contain at least one letter or digit")
    return password


class AuthService:
    """Password, lockout and session handling for local users."""

    def __init__(self, db_path=None, audit=None, rbac=None, settings=None):
        self.db_path = db_path
        self.audit = audit
        self.rbac = rbac or RBACService(db_path)
        self.settings = settings

    def _audit(self, action, **kwargs):
        if self.audit is not None:
            self.audit.record(action, **kwargs)

    def _ttl_seconds(self):
        if self.settings is None:
            return SESSION_TTL_SECONDS
        minutes = self.settings.get_number("security.session_ttl_minutes", 480)
        try:
            return max(60, int(float(minutes) * 60))
        except (TypeError, ValueError):
            return SESSION_TTL_SECONDS

    def _max_failed(self):
        if self.settings is None:
            return MAX_FAILED_ATTEMPTS
        value = self.settings.get_number("security.max_failed_attempts", MAX_FAILED_ATTEMPTS)
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            return MAX_FAILED_ATTEMPTS

    def _lockout_seconds(self):
        if self.settings is None:
            return LOCKOUT_SECONDS
        minutes = self.settings.get_number("security.lockout_minutes", 15)
        try:
            return max(60, int(float(minutes) * 60))
        except (TypeError, ValueError):
            return LOCKOUT_SECONDS

    def user_count(self):
        with get_session(self.db_path) as session:
            from app.models.security import SecurityUser

            return session.query(SecurityUser).count()

    def status(self):
        users = self.user_count()
        return {
            "status": "bootstrap_required" if users == 0 else "configured",
            "auth_mode": "legacy_local" if users == 0 else "authenticated",
            "user_count": users,
            "bootstrap_allowed": users == 0,
            "session_ttl_seconds": self._ttl_seconds(),
            "max_failed_attempts": self._max_failed(),
            "lockout_seconds": self._lockout_seconds(),
            "password_min_length": min_password_length(),
            "username_max_length": max_username_length(),
            "password_algorithm": PASSWORD_ALGORITHM,
            "legacy_password_algorithms_accepted": [PBKDF2_ALGORITHM],
            "session_token_storage": "sha256_digest_only",
        }

    def bootstrap_admin(self, username, password, *, display_name="Local Administrator",
                        actor="local-user"):
        """Create the first administrator. Allowed only when no users exist."""
        from app.models.security import SecurityUser

        username = _validate_username(username)
        password = _validate_password(password)
        self.rbac.ensure_defaults()
        now = _now()
        salt = secrets.token_hex(16)
        with session_scope(self.db_path) as session:
            if session.query(SecurityUser).count():
                raise PermissionError("bootstrap is only allowed before the first user exists")
            user = SecurityUser(
                username=username,
                display_name_redacted=snippet(display_name or "", 120) or username,
                role="administrator",
                is_active=True,
                password_hash=_hash_password(password, salt),
                password_salt=salt,
                password_iterations=0,
                failed_attempts=0,
                locked_until=None,
                created_at=now,
                updated_at=now,
                password_changed_at=now,
            )
            session.add(user)
            session.flush()
            result = user.to_dict()
        self._audit(
            "auth.bootstrap_admin", actor=actor, role="administrator",
            target_type="user", target_id=username, outcome="created",
            evidence_ref=f"user:{result['id']}", display_name=result["display_name"],
        )
        token = self._new_session(result["id"])
        return {**result, "token": token, "auth_mode": "authenticated"}

    def login(self, username, password):
        """Authenticate a local user without revealing username existence."""
        from app.models.security import SecurityUser

        candidate = snippet(username or "", 80).strip()
        failure = PermissionError("invalid credentials or disabled account")
        failed = False
        with session_scope(self.db_path) as session:
            user = session.query(SecurityUser).filter_by(username=candidate).first()
            if user is None:
                self._audit(
                    "auth.login", actor=candidate or "unknown", role="unknown",
                    target_type="user", target_id=candidate, outcome="failed",
                    reason="credential_check_failed",
                )
                failed = True
            else:
                locked_until = _as_utc(user.locked_until)
                if locked_until and locked_until > _now():
                    self._audit(
                        "auth.login", actor=candidate, role=user.role,
                        target_type="user", target_id=candidate, outcome="blocked",
                        reason="account_locked",
                    )
                    raise PermissionError("account is temporarily locked")
                valid_password = _verify_password(
                    password, user.password_hash, user.password_salt,
                    user.password_iterations,
                )
                if not user.is_active or not valid_password:
                    user.failed_attempts = int(user.failed_attempts or 0) + 1
                    if user.failed_attempts >= self._max_failed():
                        user.locked_until = _now() + timedelta(seconds=self._lockout_seconds())
                        outcome = "locked"
                    else:
                        outcome = "failed"
                    self._audit(
                        "auth.login", actor=candidate, role=user.role,
                        target_type="user", target_id=candidate, outcome=outcome,
                        reason="credential_check_failed",
                    )
                    session.flush()
                    failed = True
                else:
                    user.failed_attempts = 0
                    user.locked_until = None
                    user.last_login_at = _now()
                    if _password_hash_needs_rehash(user.password_hash):
                        user.password_hash = _hash_password(password)
                        user.password_salt = secrets.token_hex(16)
                        user.password_iterations = 0
                        user.password_changed_at = _now()
                    session.flush()
                    user_id, role, display_name = user.id, user.role, user.display_name_redacted
        # Defer the failure until after session_scope commits; raising inside
        # would roll back the failed-attempt counter and the lockout timestamp.
        if failed:
            raise failure
        token = self._new_session(user_id)
        self._audit(
            "auth.login", actor=candidate, role=role,
            target_type="user", target_id=candidate, outcome="success",
            evidence_ref=f"user:{user_id}", display_name=display_name,
        )
        return {
            "token": token,
            "username": candidate,
            "role": normalise_role(role),
            "auth_mode": "authenticated",
            "expires_in_seconds": self._ttl_seconds(),
        }

    def _new_session(self, user_id):
        token = secrets.token_urlsafe(32)
        now = _now()
        with session_scope(self.db_path) as session:
            from app.models.security import AuthSession

            session.add(AuthSession(
                token_hash=_token_hash(token),
                user_id=int(user_id),
                created_at=now,
                expires_at=now + timedelta(seconds=self._ttl_seconds()),
                last_seen_at=now,
            ))
        return token

    def _session_user(self, token):
        from app.models.security import AuthSession, SecurityUser

        if not token:
            return None
        with get_session(self.db_path) as session:
            row = (
                session.query(AuthSession, SecurityUser)
                .join(SecurityUser, AuthSession.user_id == SecurityUser.id)
                .filter(AuthSession.token_hash == _token_hash(str(token)))
                .first()
            )
            if row is None:
                return None
            auth_session, user = row
            now = _now()
            if auth_session.invalidated_at is not None:
                return None
            if _as_utc(auth_session.expires_at) <= now:
                return None
            if not user.is_active:
                return None
            return {
                "session_id": auth_session.id,
                "user_id": user.id,
                "username": user.username,
                "role": normalise_role(user.role),
                "actor": user.username,
                "auth_mode": "authenticated",
                "token": str(token),
                "permissions": self.rbac.permissions_for(user.role),
            }

    def resolve(self, *, token=None, role=None, actor=None, permission=None,
                allow_legacy=True):
        """Resolve a request identity and optionally require one permission."""
        identity = self._session_user(token)
        if identity is None:
            if token:
                raise PermissionError("session is invalid, expired or revoked")
            if self.user_count() == 0 and allow_legacy:
                canonical = normalise_role(role or "technician")
                identity = {
                    "session_id": None,
                    "user_id": None,
                    "username": None,
                    "role": canonical,
                    "actor": snippet(actor or "local-user", 120),
                    "auth_mode": "legacy_local",
                    "token": None,
                    "permissions": self.rbac.permissions_for(canonical),
                }
            else:
                raise PermissionError("authentication is required")
        if permission and permission not in set(identity["permissions"]):
            raise PermissionError(
                f"role '{identity['role']}' is not permitted to {permission}"
            )
        return identity

    def logout(self, token, *, actor=None, role=None):
        from app.models.security import AuthSession

        identity = self._session_user(token)
        with session_scope(self.db_path) as session:
            row = (
                session.query(AuthSession)
                .filter_by(token_hash=_token_hash(str(token or "")))
                .first()
            )
            if row is None or row.invalidated_at is not None:
                return {"status": "invalid", "invalidated": False}
            row.invalidated_at = _now()
            session.flush()
        self._audit(
            "auth.logout", actor=(identity or {}).get("actor", actor or "local-user"),
            role=(identity or {}).get("role", normalise_role(role)),
            target_type="session", target_id=str((identity or {}).get("session_id", "")),
            outcome="invalidated", evidence_ref="session:logout",
        )
        return {"status": "invalidated", "invalidated": True}

    def invalidate_user_sessions(self, user_id, *, actor="local-user", role="administrator"):
        from app.models.security import AuthSession

        now = _now()
        with session_scope(self.db_path) as session:
            rows = (
                session.query(AuthSession)
                .filter(AuthSession.user_id == int(user_id), AuthSession.invalidated_at.is_(None))
                .all()
            )
            for row in rows:
                row.invalidated_at = now
            count = len(rows)
        self._audit(
            "auth.sessions_invalidated", actor=actor, role=role,
            target_type="user", target_id=str(user_id), outcome="invalidated",
            evidence_ref=f"user:{user_id}", session_count=count,
        )
        return count

    def change_password(self, token, current_password, new_password):
        from app.models.security import SecurityUser

        identity = self._session_user(token)
        if identity is None:
            raise PermissionError("session is invalid, expired or revoked")
        new_password = _validate_password(new_password)
        now = _now()
        salt = secrets.token_hex(16)
        with session_scope(self.db_path) as session:
            user = session.get(SecurityUser, identity["user_id"])
            if not _verify_password(
                current_password, user.password_hash, user.password_salt,
                user.password_iterations,
            ):
                raise PermissionError("current password is incorrect")
            user.password_hash = _hash_password(new_password, salt, user.password_iterations)
            user.password_salt = salt
            user.password_iterations = 0
            user.password_changed_at = now
            user.updated_at = now
            user.failed_attempts = 0
            user.locked_until = None
            session.flush()
        invalidated = self.invalidate_user_sessions(
            identity["user_id"], actor=identity["actor"], role=identity["role"]
        )
        self._audit(
            "auth.password_changed", actor=identity["actor"], role=identity["role"],
            target_type="user", target_id=str(identity["user_id"]), outcome="updated",
            evidence_ref=f"user:{identity['user_id']}", sessions_invalidated=invalidated,
        )
        return {"status": "changed", "sessions_invalidated": invalidated}


__all__ = [
    "MAX_USERNAME_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "MIN_USERNAME_LENGTH",
    "PASSWORD_ALGORITHM",
    "PBKDF2_ALGORITHM",
    "SESSION_TTL_SECONDS",
    "AuthService",
    "max_username_length",
    "min_password_length",
]
