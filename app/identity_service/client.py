"""Trusted HTTP client used by the API gateway to call Identity Service."""

from __future__ import annotations

import ipaddress
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.api.errors import APIError


class IdentityServiceClient:
    """Small fail-closed client for the versioned local identity API."""

    def __init__(self, base_url, service_token, *, timeout=3.0):
        self.base_url = str(base_url or "").rstrip("/")
        self.service_token = str(service_token or "")
        self.timeout = float(timeout)
        parsed = urlsplit(self.base_url)
        try:
            address = ipaddress.ip_address(parsed.hostname or "")
        except ValueError as exc:
            raise ValueError("Identity Service URL must use a loopback IP address") from exc
        if (
            parsed.scheme != "http"
            or not address.is_loopback
            or parsed.port is None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError("Identity Service URL must be a loopback HTTP origin with an explicit port")
        if len(self.service_token) < 32:
            raise ValueError("Identity Service token must contain at least 32 characters")

    def _request(self, method, path, payload=None):
        data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
        request = Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={
                "Authorization": "Bearer " + self.service_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", "identity request failed")
            except (ValueError, AttributeError):
                detail = "identity request failed"
            if exc.code in (401, 403):
                raise PermissionError(detail) from exc
            if exc.code == 400:
                raise ValueError(detail) from exc
            raise APIError(503, "Identity Service is unavailable") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError):
                raise
            raise APIError(503, "Identity Service is unavailable") from exc

    def auth_status(self):
        return self._request("GET", "/v1/auth/status")

    def capabilities(self):
        return self._request("GET", "/v1/identity/capabilities")

    def bootstrap_admin(self, **payload):
        return self._request("POST", "/v1/auth/bootstrap", payload)

    def login(self, username, password):
        return self._request("POST", "/v1/auth/login", {"username": username, "password": password})

    def logout(self, token, **_kwargs):
        return self._request("POST", "/v1/auth/logout", {"session_token": token})

    def resolve(self, *, token=None, **_kwargs):
        return self._request("POST", "/v1/auth/resolve", {"session_token": token})

    def permissions(self, *, token=None, **_kwargs):
        return self._request("POST", "/v1/auth/permissions", {"session_token": token})

    def register_email(self, **payload):
        return self._request("POST", "/v1/auth/register", payload)

    def verify_email(self, email, code):
        return self._request("POST", "/v1/auth/verify-email", {"email": email, "code": code})

    def change_password(self, token, current_password, new_password):
        return self._request(
            "POST",
            "/v1/auth/password",
            {
                "session_token": token,
                "current_password": current_password,
                "new_password": new_password,
            },
        )
