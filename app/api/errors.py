"""HTTP-facing error type shared by the server and route modules.

Keeping this in its own module lets route mixins import it without importing
``app.api.server`` (which would create an import cycle).
"""


class APIError(Exception):
    """An error that must be rendered as a JSON response with ``status``."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message
