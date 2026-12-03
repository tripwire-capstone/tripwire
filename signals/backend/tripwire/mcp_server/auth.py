"""Checks Cognito access tokens sent to the MCP server, and finds out whose they are.

Two claims tie a token to this server:
- `client_id`: the MCP app client. A token from the Laminar UI's login has another one.
- `aud`: this server's URL. Agents send it to Cognito as `resource` (RFC 8707), and Cognito copies it
  into the token's `aud` (and keeps it when the token is renewed). Cognito does this because the URL
  is registered as a resource server (infra/stack/cognito.tf). A token for any other resource,
  or one asked for without `resource`, is refused.

Tripwire's workspaces are shared by email, and Cognito access tokens don't carry one, so the email
comes from Cognito's user info endpoint (which the token's `openid` and `email` scopes allow). It's
kept in the token's claims as `email`, where the tools read it to act as that person. A token whose
email can't be found is refused: without it the tools couldn't tell which projects are the user's.
"""

import logging
import threading
import time

import anyio
import httpx
import jwt
from mcp.server.auth.provider import AccessToken

from .settings import USER_SCOPES, Cognito

log = logging.getLogger("mcp_server.auth")

EMAIL_CACHE_SECONDS = 3600   # an email rarely changes; this saves a lookup on every tool call
LOOKUP_TIMEOUT_SECONDS = 5


class CognitoVerifier:
    def __init__(self, cognito: Cognito, audience: str, jwks_client: jwt.PyJWKClient | None = None,
                 user_info=None):
        self.cognito = cognito
        self.audience = audience   # this server's URL (MCP_PUBLIC_URL)
        # Fetches the pool's public keys once and caches them; tests pass a client with their own keys.
        self.jwks = jwks_client or jwt.PyJWKClient(cognito.jwks_url, cache_keys=True)
        # user_info(access_token) -> the user's claims, from Cognito; tests pass their own.
        self.user_info = user_info or CognitoUserInfo(cognito)
        self._emails: dict[str, tuple[str, float]] = {}   # sub -> (email, when it was looked up)
        self._lock = threading.Lock()

    async def verify_token(self, token: str) -> AccessToken | None:
        """The token's details when it's a valid access token for this server, else None (a 401)."""
        try:
            return await anyio.to_thread.run_sync(self.check, token)
        except (jwt.PyJWTError, ValueError, httpx.HTTPError) as e:
            # The token's aud and client_id, unchecked, show why a login that should work is refused
            # (say an aud that differs from MCP_PUBLIC_URL by a trailing slash)
            log.info("refused a token: %s (aud %r, client_id %r; expected aud %r)", e,
                     *unverified(token, "aud", "client_id"), self.audience)
            return None

    def check(self, token: str) -> AccessToken:
        key = self.jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.cognito.issuer,
                            audience=self.audience,
                            options={"require": ["exp", "iss", "aud", "token_use", "client_id", "sub"]})
        if claims["token_use"] != "access":
            raise ValueError(f"token_use is {claims['token_use']!r}, not 'access'")
        if claims["client_id"] != self.cognito.client_id:
            raise ValueError("issued to another app client")
        scopes = claims.get("scope", "").split()
        missing = [scope for scope in USER_SCOPES if scope not in scopes]
        if missing:
            raise ValueError(f"no {' or '.join(missing)} scope")
        email = self.email(claims["sub"], token)
        return AccessToken(token=token, client_id=claims["client_id"], scopes=scopes,
                           expires_at=claims["exp"], subject=claims["sub"], claims={**claims, "email": email})

    def email(self, sub: str, token: str) -> str:
        with self._lock:
            cached = self._emails.get(sub)
        if cached and time.monotonic() - cached[1] < EMAIL_CACHE_SECONDS:
            return cached[0]
        info = self.user_info(token)
        if info.get("sub") != sub:
            raise ValueError("the user info is for someone else")
        email = str(info.get("email") or "").strip().lower()
        if not email:
            raise ValueError("Cognito has no email for this user")
        with self._lock:
            self._emails[sub] = (email, time.monotonic())
        return email


def unverified(token: str, *names: str) -> list:
    """Claims read from a token without checking it, only for logging why it was refused."""
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        claims = {}
    return [claims.get(name) for name in names]


class CognitoUserInfo:
    """Cognito's user info endpoint, found once from the pool's OpenID configuration (the endpoint
    lives on the pool's login domain, which the pool id alone doesn't give)."""

    def __init__(self, cognito: Cognito):
        self.cognito = cognito
        self._endpoint: str | None = None

    def __call__(self, token: str) -> dict:
        if self._endpoint is None:
            config = httpx.get(f"{self.cognito.issuer}/.well-known/openid-configuration",
                               timeout=LOOKUP_TIMEOUT_SECONDS)
            config.raise_for_status()
            endpoint = config.json().get("userinfo_endpoint")
            if not endpoint:
                raise ValueError("the user pool has no user info endpoint (it needs a login domain)")
            self._endpoint = endpoint
        response = httpx.get(self._endpoint, headers={"Authorization": f"Bearer {token}"},
                             timeout=LOOKUP_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()
