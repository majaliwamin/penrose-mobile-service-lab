"""Email-verified account creation for the Identity Service.

Verification codes are short-lived, one-time values. Only a salted digest is
stored; SMTP credentials and the code are never persisted or logged.

Local development needs no SMTP server and no environment variables. When
``PENROSE_SMTP_HOST`` is not set, the code is printed in the server console and
a stable verification secret is created once in the data directory. When
``PENROSE_SMTP_HOST`` is set, or ``PENROSE_EMAIL_DELIVERY=smtp``, delivery stays
strict: a missing secret or a mail failure is an error.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from app.core.config import data_dir, log_dir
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
CONSOLE_DELIVERY = "console"
SMTP_DELIVERY = "smtp"
DELIVERY_ENV = "PENROSE_EMAIL_DELIVERY"
SECRET_ENV = "PENROSE_EMAIL_VERIFICATION_SECRET"
LOCAL_SECRET_FILE = "email_verification_secret"
MIN_SECRET_LENGTH = 32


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


def delivery_mode():
    """Return ``smtp`` or ``console``. A configured SMTP host means email."""
    if os.environ.get("PENROSE_SMTP_HOST", "").strip():
        return SMTP_DELIVERY
    chosen = os.environ.get(DELIVERY_ENV, "").strip().lower()
    return SMTP_DELIVERY if chosen == SMTP_DELIVERY else CONSOLE_DELIVERY


def local_secret_path(base=None):
    """Return the path of the generated development secret."""
    root = Path(base) if base else data_dir()
    return root / LOCAL_SECRET_FILE


def _load_or_create_local_secret(path):
    """Return a stable local secret, and create the file once when it is absent."""
    try:
        existing = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if len(existing) >= MIN_SECRET_LENGTH:
        return existing
    value = secrets.token_hex(MIN_SECRET_LENGTH)
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(value + "\n", encoding="utf-8")
        try:
            Path(path).chmod(0o600)
        except OSError:
            pass
    except OSError:
        return ""
    return value


def _append_to_service_log(message):
    """Write one JSON line to the service log file; never raise.

    The console of the identity service can be hidden, so the same message is
    kept in the rotating log file next to it.
    """
    payload = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": "INFO",
        "logger": "penrose.identity.email",
        "message": message,
    }
    try:
        with (log_dir() / "penrose.log").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _print_verification_code(email, code):
    """Write the code to the server console and the service log file."""
    message = (
        f"[penrose] Development email delivery: no PENROSE_SMTP_HOST is set, "
        f"so the code is shown here. Code for {email}: {code}. "
        f"It expires in {CODE_TTL_MINUTES} minutes."
    )
    print(message, flush=True)
    _append_to_service_log(message)


def deliver_verification_code(email, code):
    """Print the code locally, or send it by email when SMTP is configured."""
    if delivery_mode() == CONSOLE_DELIVERY:
        _print_verification_code(email, code)
        return
    _send_verification_email(email, code)


def _as_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _send_verification_email(email, code):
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
        self.delivery = delivery_mode()
        self.mailer = mailer or deliver_verification_code
        self.local_secret_path = local_secret_path(
            Path(db_path).parent if db_path else None
        )
        self.verification_secret = os.environ.get(SECRET_ENV, "").strip()
        self.verification_secret_source = "environment" if self.verification_secret else ""
        if len(self.verification_secret) < MIN_SECRET_LENGTH and self.delivery == CONSOLE_DELIVERY:
            self.verification_secret = _load_or_create_local_secret(self.local_secret_path)
            if self.verification_secret:
                self.verification_secret_source = "local-file"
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
