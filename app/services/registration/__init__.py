"""Remote email registrations.

A registration is a stored expression of interest captured from a remote client.
It is deliberately separate from :class:`app.models.security.SecurityUser`: it
is not an account and it holds no credential or password material.

Both the SQLite default workspace and PostgreSQL deployments use the same model
and the same service because all statements go through SQLAlchemy.
"""

from .service import (
    RegistrationError,
    RegistrationNotFound,
    RegistrationRateLimited,
    RegistrationService,
    normalise_email,
)

__all__ = [
    "RegistrationError",
    "RegistrationNotFound",
    "RegistrationRateLimited",
    "RegistrationService",
    "normalise_email",
]
