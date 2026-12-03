"""The MCP server's settings, read from the environment.

Auth is on when all three Cognito settings are given and off when none are. Giving only some of
them is refused, so a typo in one name can't silently leave the server open.
"""

import base64
import hashlib
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

COGNITO_SETTINGS = ("MCP_COGNITO_REGION", "MCP_COGNITO_USER_POOL_ID", "MCP_COGNITO_CLIENT_ID")
# The scopes a token needs: they let the server look up who the user is (auth.py), since workspaces
# are shared by email. There's no custom MCP scope; the token's `aud` ties it to this server.
USER_SCOPES = ("openid", "email")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# The local port a coding agent listens on for the end of the Cognito login. It must match
# local.mcp_callback_port in infra/stack/cognito.tf.
CALLBACK_PORT = 53682


def codex_callback_url(mcp_url: str) -> str:
    """The login callback Codex must use, and that the MCP app client in cognito.tf allows: Codex
    ends its callback in an ID computed from the MCP URL (the first 9 bytes of its SHA-256,
    base64url without padding; callback_id_from_server_url in Codex's
    codex-rs/rmcp-client/src/oauth_callback.rs). Left alone Codex uses 127.0.0.1, which Cognito
    doesn't accept for http, so the install script sets this one in Codex's config."""
    callback_id = base64.urlsafe_b64encode(hashlib.sha256(mcp_url.encode()).digest()[:9]).decode().rstrip("=")
    return f"http://localhost:{CALLBACK_PORT}/callback/{callback_id}"


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Cognito:
    region: str
    user_pool_id: str
    client_id: str

    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/.well-known/jwks.json"


@dataclass(frozen=True)
class Settings:
    public_url: str           # the address clients connect to, e.g. http://localhost:8080/api/mcp
    cognito: Cognito | None   # None = auth off

    @property
    def is_local(self) -> bool:
        """Only this machine uses the address, so running without auth is acceptable."""
        return urlsplit(self.public_url).hostname in LOCAL_HOSTS


def load(env=os.environ) -> Settings:
    given = {name: env.get(name, "").strip() for name in COGNITO_SETTINGS}
    present = [name for name, value in given.items() if value]
    if present and len(present) < len(COGNITO_SETTINGS):
        missing = [name for name in COGNITO_SETTINGS if name not in present]
        raise SettingsError(f"auth needs all of {', '.join(COGNITO_SETTINGS)}; missing {', '.join(missing)}")
    cognito = Cognito(*(given[name] for name in COGNITO_SETTINGS)) if present else None

    given_url = env.get("MCP_PUBLIC_URL", "").strip()
    if cognito and not given_url:
        # The login document and the install script hand this address out (and Codex's callback is
        # computed from it), so with login on a wrong default would break logins without an error
        raise SettingsError("auth needs MCP_PUBLIC_URL: the address clients connect to")
    public_url = given_url or "http://localhost:8080/api/mcp"
    if urlsplit(public_url).scheme not in ("http", "https") or not urlsplit(public_url).netloc:
        raise SettingsError(f"MCP_PUBLIC_URL must be a full http(s) URL, got {public_url!r}")
    return Settings(public_url=public_url, cognito=cognito)
