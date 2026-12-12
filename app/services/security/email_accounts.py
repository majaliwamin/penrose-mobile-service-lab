"""Email-verified account creation for the Identity Service.

Verification codes are short-lived, one-time values. Only a salted digest is
stored; SMTP credentials and the code are never persisted or logged.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import smtplib
import ssl
import sys
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from app.core.config import data_dir
from app.core.database import session_scope
from app.core.redaction import snippet
from app.models.identity_email import EmailVerificationChallenge, IdentityEmail
from app.models.security import SecurityUser

from .auth_service import (
    _hash_password,
    _validate_password,
    _validate_username,
)

CODE_TTL_MINUTES = 10
MAX_CODE_ATTEMPTS = 5


class EmailDeliveryError(RuntimeError):
    """Configured email delivery is unavailable or rejected."""


def _normalise_email(value):
    email = str(value or "").strip().lower()
    if len(email) > 254 or email.count("@") != 1:
        raise ValueError("a valid email address is required")
    local, _, domain = email.partition("@")
    if not local or len(local) > 64 or "." not in domain or domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise ValueError("a valid email address is required")
    if any(ch.isspace() for ch in email):
        raise ValueError("a valid email address is required")
    return email


def _as_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _console_delivery_enabled():
    """Show codes in the server console when no SMTP server is configured.

    Set PENROSE_EMAIL_DELIVERY=smtp to force strict email delivery instead.
    """
    mode = os.environ.get("PENROSE_EMAIL_DELIVERY", "").strip().lower()
    if mode == "smtp":
        return False
    if mode == "console":
        return True
    return not os.environ.get("PENROSE_SMTP_HOST", "").strip()


def _dev_verification_secret():
    """Stable local secret for development console delivery only."""
    path = data_dir() / "dev_email_verification.secret"
    try:
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 32:
            return value
    except OSError:
        pass
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


def _send_verification_email(email, code):
    if _console_delivery_enabled():
        # Development only: no SMTP server needed. The code is shown in the
        # server console and is never returned by the API.
        print(
            f"\n[DEV EMAIL] Verification code for {email}: {code} (expires in {CODE_TTL_MINUTES} minutes)\n",
            file=sys.stderr, flush=True,
        )
        return
    host = os.environ.get("PENROSE_SMTP_HOST", "").strip()
    sender = os.environ.get("PENROSE_SMTP_FROM", "").strip()
    if not host or not sender:
        raise EmailDeliveryError("email delivery is not configured")
    try:
        port = int(os.environ.get("PENROSE_SMTP_PORT", "587"))
        timeout = float(os.environ.get("PENROSE_SMTP_TIMEOUT", "10"))
        message = EmailMessage()
        message["Subject"] = "Verify your Penrose account"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            f"Your Penrose account verification code is {code}. "
            f"It expires in {CODE_TTL_MINUTES} minutes. If you did not request this, ignore this email."
        )
        username = os.environ.get("PENROSE_SMTP_USERNAME", "")
        password = os.environ.get("PENROSE_SMTP_PASSWORD", "")
        if os.environ.get("PENROSE_SMTP_STARTTLS", "true").lower() == "true":
            with smtplib.SMTP(host, port, timeout=timeout) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                if username:
                    smtp.login(username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context()) as smtp:
                if username:
                    smtp.login(username, password)
                smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        raise EmailDeliveryError("verification email could not be delivered") from exc


class EmailAccountService:
    def __init__(self, db_path=None, *, auth, audit=None, mailer=None):
        self.db_path = db_path
        self.auth = auth
        self.audit = audit
        self.mailer = mailer or _send_verification_email
        self.verification_secret = os.environ.get("PENROSE_EMAIL_VERIFICATION_SECRET", "")
        if len(self.verification_secret) < 32 and _console_delivery_enabled():
            self.verification_secret = _dev_verification_secret()
        self.verification_key_version = "v1"

    def _code_digest(self, *, salt, email, code):
        secret = self.verification_secret.encode("utf-8")
        if len(secret) < 32:
            raise EmailDeliveryError(
                "email verification is unavailable: PENROSE_EMAIL_VERIFICATION_SECRET must contain at least 32 characters"
            )
        message = f"{self.verification_key_version}:{salt}:{email}:{code}".encode()
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    def register(self, *, username, email, password, display_name=""):
        email = _normalise_email(email)
        username = _validate_username(username)
        password = _validate_password(password)
        now = datetime.now(UTC)
        salt = secrets.token_hex(16)
        password_hash = _hash_password(password, salt)
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_salt = secrets.token_hex(16)
        code_hash = self._code_digest(salt=code_salt, email=email, code=code)
        with session_scope(self.db_path) as session:
            if session.query(SecurityUser).filter_by(username=username).first():
                raise ValueError("username is unavailable")
            if session.query(IdentityEmail).filter_by(email=email).first():
                # Same response shape as a fresh request; do not reveal account state.
                return {"status": "verification_sent"}
            recent = session.query(EmailVerificationChallenge).filter(
                EmailVerificationChallenge.email == email,
                EmailVerificationChallenge.created_at >= now - timedelta(hours=1),
            ).count()
            if recent >= 3:
                raise ValueError("too many verification requests; try again later")
            session.query(EmailVerificationChallenge).filter(
                EmailVerificationChallenge.email == email,
                EmailVerificationChallenge.consumed_at.is_(None),
            ).update({"consumed_at": now}, synchronize_session=False)
            challenge = EmailVerificationChallenge(
                email=email, username=username,
                display_name=snippet(display_name or "", 120),
                password_hash=password_hash, password_salt=salt,
                password_iterations=0,
                code_salt=code_salt, code_hash=code_hash,
                code_key_version=self.verification_key_version, attempts=0,
                created_at=now, expires_at=now + timedelta(minutes=CODE_TTL_MINUTES),
            )
            session.add(challenge)
            session.flush()
            challenge_id = challenge.id
        try:
            self.mailer(email, code)
        except EmailDeliveryError:
            with session_scope(self.db_path) as session:
                row = session.get(EmailVerificationChallenge, challenge_id)
                if row:
                    row.consumed_at = datetime.now(UTC)
            raise
        except Exception as exc:
            with session_scope(self.db_path) as session:
                row = session.get(EmailVerificationChallenge, challenge_id)
                if row:
                    row.consumed_at = datetime.now(UTC)
            raise EmailDeliveryError("verification email could not be delivered") from exc
        return {"status": "verification_sent"}

    def verify(self, *, email, code):
        email = _normalise_email(email)
        code = str(code or "").strip()
        if len(code) != 6 or not code.isdigit():
            raise ValueError("verification code is invalid or expired")
        now = datetime.now(UTC)
        invalid_code = False
        unavailable = False
        secret_unavailable = False
        with session_scope(self.db_path) as session:
            challenge = (
                session.query(EmailVerificationChallenge)
                .filter_by(email=email, consumed_at=None)
                .order_by(EmailVerificationChallenge.created_at.desc())
                .first()
            )
            if challenge is None or _as_utc(challenge.expires_at) <= now or challenge.attempts >= MAX_CODE_ATTEMPTS:
                invalid_code = True
            else:
                try:
                    if challenge.code_key_version != self.verification_key_version:
                        raise EmailDeliveryError("unsupported verification key version")
                    supplied = self._code_digest(
                        salt=challenge.code_salt, email=email, code=code
                    )
                except EmailDeliveryError:
                    secret_unavailable = True
                    supplied = ""
                if secret_unavailable:
                    pass
                elif not hmac.compare_digest(challenge.code_hash, supplied):
                    challenge.attempts += 1
                    session.flush()
                    invalid_code = True
                elif session.query(SecurityUser).filter_by(username=challenge.username).first() or session.query(IdentityEmail).filter_by(email=email).first():
                    challenge.consumed_at = now
                    unavailable = True
                else:
                    user = SecurityUser(
                        username=challenge.username, display_name_redacted=challenge.display_name,
                        role="technician", is_active=True, password_hash=challenge.password_hash,
                        password_salt=challenge.password_salt,
                        password_iterations=challenge.password_iterations,
                        failed_attempts=0, created_at=now, updated_at=now,
                        password_changed_at=now,
                    )
                    session.add(user)
                    session.flush()
                    session.add(IdentityEmail(user_id=user.id, email=email, verified_at=now))
                    challenge.consumed_at = now
                    user_id, username = user.id, user.username
        if invalid_code:
            raise ValueError("verification code is invalid or expired")
        if secret_unavailable:
            raise EmailDeliveryError(
                "email verification secret is unavailable or invalid; configure the same secret on every Identity Service instance"
            )
        if unavailable:
            raise ValueError("registration can no longer be completed")
        token = self.auth._new_session(user_id)
        return {"status": "verified", "token": token, "username": username,
                "role": "technician", "auth_mode": "authenticated",
                "expires_in_seconds": self.auth._ttl_seconds()}
