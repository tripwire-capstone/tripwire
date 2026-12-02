"""Checks Cognito access tokens sent to the MCP server, and finds out whose they are.

Cognito access tokens carry no audience, so the token's `client_id` (the MCP app client) and its
`tripwire-mcp/read` scope are what tie it to this server. A token from the Laminar UI's login has
neither, so it's refused here.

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

from .settings import READ_SCOPE, USER_SCOPES, Cognito

log = logging.getLogger("mcp_server.auth")

EMAIL_CACHE_SECONDS = 3600   # an email rarely changes; this saves a lookup on every tool call
LOOKUP_TIMEOUT_SECONDS = 5


class CognitoVerifier:
    def __init__(self, cognito: Cognito, jwks_client: jwt.PyJWKClient | None = None, user_info=None):
        self.cognito = cognito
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
            log.info("refused a token: %s", e)
            return None

    def check(self, token: str) -> AccessToken:
        key = self.jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.cognito.issuer,
                            options={"require": ["exp", "iss", "token_use", "client_id", "sub"],
                                     "verify_aud": False})
        if claims["token_use"] != "access":
            raise ValueError(f"token_use is {claims['token_use']!r}, not 'access'")
        if claims["client_id"] != self.cognito.client_id:
            raise ValueError("issued to another app client")
        scopes = claims.get("scope", "").split()
        missing = [scope for scope in (READ_SCOPE, *USER_SCOPES) if scope not in scopes]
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
