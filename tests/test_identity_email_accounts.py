"""Verified email account creation and one-time code handling."""
import pytest

from app.core.database import get_session
from app.models.identity_email import EmailVerificationChallenge, IdentityEmail
from app.models.security import SecurityUser
from app.services.security import SecurityWorkspaceService
from app.services.security.email_accounts import EmailDeliveryError

PASSWORD = "CorrectHorseBattery9!"


@pytest.fixture(autouse=True)
def verification_secret(monkeypatch):
    monkeypatch.setenv("PENROSE_EMAIL_VERIFICATION_SECRET", "test-only-secret-with-at-least-32-bytes")


def test_email_verification_creates_technician_account_and_session(tmp_path):
    service = SecurityWorkspaceService(tmp_path / "identity.sqlite3")
    delivered = []
    service.email_accounts.mailer = lambda email, code: delivered.append((email, code))

    result = service.register_email_account(
        username="new-tech", email="New.Tech@Example.com",
        password=PASSWORD, display_name="New Technician",
    )
    assert result == {"status": "verification_sent"}
    assert delivered[0][0] == "new.tech@example.com"
    code = delivered[0][1]
    assert len(code) == 6 and code.isdigit()

    with get_session(tmp_path / "identity.sqlite3") as session:
        challenge = session.query(EmailVerificationChallenge).one()
        assert code not in challenge.code_hash
        assert len(challenge.code_hash) == 64
        assert challenge.code_key_version == "v1"
        assert session.query(SecurityUser).count() == 0

    verified = service.verify_email_account(email="new.tech@example.com", code=code)
    assert verified["status"] == "verified"
    assert verified["role"] == "technician"
    assert verified["token"]
    assert service.resolve(token=verified["token"])["username"] == "new-tech"
    assert service.login("new-tech", PASSWORD)["username"] == "new-tech"

    with get_session(tmp_path / "identity.sqlite3") as session:
        binding = session.query(IdentityEmail).one()
        assert binding.email == "new.tech@example.com"
        assert session.query(SecurityUser).count() == 1
        challenge = session.query(EmailVerificationChallenge).one()
        assert challenge.consumed_at is not None

    with pytest.raises(ValueError, match="invalid or expired"):
        service.verify_email_account(email="new.tech@example.com", code=code)


def test_failed_codes_increment_attempts_and_do_not_create_accounts(tmp_path):
    service = SecurityWorkspaceService(tmp_path / "attempts.sqlite3")
    delivered = []
    service.email_accounts.mailer = lambda email, code: delivered.append(code)
    service.register_email_account(
        username="attempt-user", email="attempt@example.com", password=PASSWORD
    )
    wrong_code = "000000" if delivered[0] != "000000" else "000001"
    for _ in range(2):
        with pytest.raises(ValueError, match="invalid or expired"):
            service.verify_email_account(email="attempt@example.com", code=wrong_code)

    with get_session(tmp_path / "attempts.sqlite3") as session:
        challenge = session.query(EmailVerificationChallenge).one()
        assert challenge.attempts == 2
        assert session.query(SecurityUser).count() == 0


def test_email_delivery_failure_never_returns_verification_code(tmp_path):
    service = SecurityWorkspaceService(tmp_path / "delivery.sqlite3")

    def fail(_email, _code):
        raise EmailDeliveryError("mail transport down")

    service.email_accounts.mailer = fail
    with pytest.raises(EmailDeliveryError):
        service.register_email_account(
            username="mail-user", email="mail@example.com", password=PASSWORD
        )
    with get_session(tmp_path / "delivery.sqlite3") as session:
        challenge = session.query(EmailVerificationChallenge).one()
        assert challenge.consumed_at is not None
        assert session.query(SecurityUser).count() == 0


def test_registration_rate_limits_repeated_requests_for_same_email(tmp_path):
    service = SecurityWorkspaceService(tmp_path / "rate.sqlite3")
    service.email_accounts.mailer = lambda _email, _code: None
    for index in range(3):
        service.register_email_account(
            username=f"rate-user-{index}", email="rate@example.com", password=PASSWORD
        )
    with pytest.raises(ValueError, match="too many verification requests"):
        service.register_email_account(
            username="rate-user-four", email="rate@example.com", password=PASSWORD
        )



def test_missing_hmac_secret_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("PENROSE_EMAIL_VERIFICATION_SECRET", raising=False)
    service = SecurityWorkspaceService(tmp_path / "missing-secret.sqlite3")
    service.email_accounts.mailer = lambda _email, _code: None
    with pytest.raises(EmailDeliveryError, match="PENROSE_EMAIL_VERIFICATION_SECRET"):
        service.register_email_account(
            username="no-secret", email="no-secret@example.com", password=PASSWORD
        )
    with get_session(tmp_path / "missing-secret.sqlite3") as session:
        assert session.query(EmailVerificationChallenge).count() == 0
