from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


GOOGLE_SCOPES = "openid email https://www.googleapis.com/auth/gmail.readonly " \
                "https://www.googleapis.com/auth/gmail.send"
MICROSOFT_SCOPES = "openid profile offline_access User.Read Mail.Read Mail.Send"


class AuthError(RuntimeError):
    pass


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _post_form(url: str, fields: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read(1_000_000))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise AuthError(f"OAuth request failed: {error}") from error
    if "error" in result:
        raise AuthError(result.get("error_description", result["error"]))
    return result


@dataclass
class PendingAuth:
    provider: str
    state: str
    verifier: str
    redirect_uri: str
    created: float


class OAuth:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.pending: dict[str, PendingAuth] = {}

    def begin(self, provider: str, redirect_uri: str) -> str:
        if provider not in ("gmail", "outlook"):
            raise AuthError("Unsupported email provider.")
        client_id = self.config.get(provider, {}).get("client_id", "").strip()
        if not client_id:
            name = "Google" if provider == "gmail" else "Microsoft"
            raise AuthError(
                f"{name} sign-in is not configured in this distribution. "
                "The app developer must register the public OAuth client."
            )
        state = secrets.token_urlsafe(32)
        verifier = _b64(secrets.token_bytes(48))
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        self.pending[state] = PendingAuth(provider, state, verifier, redirect_uri, time.time())
        if provider == "gmail":
            params = {
                "client_id": client_id, "redirect_uri": redirect_uri,
                "response_type": "code", "scope": GOOGLE_SCOPES,
                "access_type": "offline", "prompt": "consent", "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256",
            }
            base = "https://accounts.google.com/o/oauth2/v2/auth"
        else:
            params = {
                "client_id": client_id, "redirect_uri": redirect_uri,
                "response_type": "code", "response_mode": "query",
                "scope": MICROSOFT_SCOPES, "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256",
            }
            base = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
        return base + "?" + urllib.parse.urlencode(params)

    def finish(self, state: str, code: str) -> tuple[str, dict[str, Any]]:
        pending = self.pending.pop(state, None)
        if not pending or pending.created < time.time() - 600:
            raise AuthError("OAuth state is invalid or expired; please connect again.")
        provider = pending.provider
        client_id = self.config[provider]["client_id"].strip()
        if provider == "gmail":
            url = "https://oauth2.googleapis.com/token"
        else:
            url = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
        fields = {
            "client_id": client_id, "grant_type": "authorization_code",
            "code": code, "redirect_uri": pending.redirect_uri,
            "code_verifier": pending.verifier,
        }
        client_secret = self.config.get(provider, {}).get("client_secret", "").strip()
        if client_secret:
            fields["client_secret"] = client_secret
        token = _post_form(url, fields)
        if not token.get("access_token"):
            raise AuthError("OAuth response did not contain an access token.")
        return provider, token

    def refresh(self, provider: str, refresh_token: str) -> dict[str, Any]:
        base = ("https://oauth2.googleapis.com/token" if provider == "gmail" else
                "https://login.microsoftonline.com/common/oauth2/v2.0/token")
        fields = {
            "client_id": self.config[provider]["client_id"].strip(),
            "grant_type": "refresh_token", "refresh_token": refresh_token,
            "scope": GOOGLE_SCOPES if provider == "gmail" else MICROSOFT_SCOPES,
        }
        client_secret = self.config.get(provider, {}).get("client_secret", "").strip()
        if client_secret:
            fields["client_secret"] = client_secret
        return _post_form(base, fields)
