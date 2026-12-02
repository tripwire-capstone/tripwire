"""Who is calling the API: the Cognito user the load balancer logged in.

On AWS the load balancer logs every browser in with Cognito before it reaches /tripwire, and adds
an `x-amzn-oidc-data` header: a JWT it signs itself (ES256) with the user's claims. Its public key
is published per region at https://public-keys.auth.elb.<region>.amazonaws.com/<kid>. The token
is checked here, including that our own load balancer signed it, so a request that reached the
container some other way can't claim to be someone.

Settings (both or neither):
    TRIPWIRE_ALB_REGION   the load balancer's region
    TRIPWIRE_ALB_ARN      the load balancer's ARN (the token's `signer`)

Without them, login is off (local development): there's no user, and pages that need one say so.

    TRIPWIRE_DEV_LOGIN=true    local development only: a pretend login page so the setup and Members
                               pages can be tried against a local Laminar. The email is kept in a
                               cookie. Refused when the load balancer settings are set, so it can't
                               replace the real login on AWS.
    TRIPWIRE_DEV_LOGIN_USERS   its test users, "email:password,email:password". Empty: any email
                               logs in, with no password.

Requests from inside the process (the MCP server's own calls, which it has already authenticated)
carry INTERNAL_TOKEN in x-tripwire-internal: a secret made when the process starts, so nothing
outside it can know it. When the MCP server's login is on, it also sends the logged-in person's
email in x-tripwire-internal-user, and the request is then that person's: they see only their own
workspaces. Without it (MCP login off, local only), everything is allowed. The user header counts
only next to the internal token, so a request from outside can't claim to be someone with it.

    GET /api/me           {"auth": "cognito", "email": "...", "dev": false} or {"auth": "off", ...}
    GET /api/dev-login    {"enabled": true|false}
    POST /api/dev-login   {"email": "..."}: log in (pretend)
    DELETE /api/dev-login log out (pretend)

"""

import base64
import hmac
import secrets
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import httpx
import jwt
from jwt.algorithms import ECAlgorithm
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

log = logging.getLogger("api.identity")
router = APIRouter(prefix="/api")

HEADER = "x-amzn-oidc-data"
DEV_COOKIE = "tripwire_dev_login"
KEY_TIMEOUT_SECONDS = 5
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


INTERNAL_HEADER = "x-tripwire-internal"
INTERNAL_USER_HEADER = "x-tripwire-internal-user"
INTERNAL_TOKEN = secrets.token_urlsafe(32)


@dataclass(frozen=True)
class Identity:
    auth: Literal["cognito", "off", "internal"]
    email: str | None
    dev: bool = False            # the pretend login of local development


class MeOut(BaseModel):
    auth: Literal["cognito", "off"]
    email: str | None
    dev: bool


class DevLoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str = ""


class DevLoginOut(BaseModel):
    enabled: bool
    any_email: bool              # no test users configured: any email logs in, without a password


class AlbVerifier:
    """Checks the load balancer's token. `fetch_key(region, kid)` returns a PEM public key; tests
    replace it."""

    def __init__(self, region, alb_arn, fetch_key=None):
        self.region = region
        self.alb_arn = alb_arn
        self.fetch_key = fetch_key or _fetch_alb_key

    def email(self, token, now=None):
        # Checked by hand rather than with jwt.decode: the load balancer pads its base64 segments
        # with "=", which strict JWT parsers refuse, and the signature covers the padded text.
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64decode(header_b64))
        if header.get("alg") != "ES256":
            raise ValueError(f"unexpected algorithm {header.get('alg')!r}")
        if header.get("signer") != self.alb_arn:
            raise ValueError("signed by another load balancer")
        algorithm = ECAlgorithm(ECAlgorithm.SHA256)
        key = algorithm.prepare_key(self.fetch_key(self.region, header["kid"]))
        if not algorithm.verify(f"{header_b64}.{payload_b64}".encode(), key, _b64decode(signature_b64)):
            raise ValueError("bad signature")
        claims = json.loads(_b64decode(payload_b64))
        if claims.get("exp", 0) < (now if now is not None else time.time()):
            raise ValueError("expired")
        email = claims.get("email")
        if not email:
            raise ValueError("no email in the token")
        return email.strip().lower()


def _b64decode(segment):
    segment = segment.rstrip("=")
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


@lru_cache(maxsize=32)
def _fetch_alb_key(region, kid):
    response = httpx.get(f"https://public-keys.auth.elb.{region}.amazonaws.com/{kid}", timeout=KEY_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.text


@lru_cache(maxsize=1)
def _verifier_from_environment():
    region = os.environ.get("TRIPWIRE_ALB_REGION", "").strip()
    arn = os.environ.get("TRIPWIRE_ALB_ARN", "").strip()
    if not region and not arn:
        return None
    if not (region and arn):
        raise RuntimeError("set both TRIPWIRE_ALB_REGION and TRIPWIRE_ALB_ARN, or neither")
    return AlbVerifier(region, arn)


def get_verifier():
    """The token checker, or None when login is off. Tests replace this."""
    return _verifier_from_environment()


def dev_login_enabled():
    """True when the pretend login is on (local development). Tests replace this."""
    on = os.environ.get("TRIPWIRE_DEV_LOGIN", "").strip().lower() in ("1", "true", "yes")
    if on and (os.environ.get("TRIPWIRE_ALB_REGION", "").strip() or os.environ.get("TRIPWIRE_ALB_ARN", "").strip()):
        raise RuntimeError("TRIPWIRE_DEV_LOGIN is for local development: unset it where the load balancer logs users in")
    return on


def dev_login_users():
    """The pretend login's test users, {email: password}; empty means any email. Tests replace this."""
    users = {}
    for entry in os.environ.get("TRIPWIRE_DEV_LOGIN_USERS", "").split(","):
        email, _, password = entry.strip().partition(":")
        if email.strip():
            users[email.strip().lower()] = password.strip()
    return users


def get_identity(request: Request, verifier=Depends(get_verifier), dev=Depends(dev_login_enabled)) -> Identity:
    if hmac.compare_digest(request.headers.get(INTERNAL_HEADER, ""), INTERNAL_TOKEN):
        email = request.headers.get(INTERNAL_USER_HEADER, "").strip().lower()
        return Identity("cognito", email) if email else Identity("internal", None)
    if verifier is None:
        if not dev:
            return Identity("off", None)
        email = request.cookies.get(DEV_COOKIE, "").strip().lower()
        if not email:
            raise HTTPException(401, "Not logged in.")
        return Identity("cognito", email, dev=True)
    token = request.headers.get(HEADER)
    if not token:
        raise HTTPException(401, "Not logged in.")
    try:
        return Identity("cognito", verifier.email(token))
    except (jwt.PyJWTError, ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        log.warning("refused the load balancer's login header: %s", error)
        raise HTTPException(401, "Your login couldn't be checked. Reload the page to log in again.")


@router.get("/me", response_model=MeOut)
def me(identity: Identity = Depends(get_identity)):
    return MeOut(auth=identity.auth, email=identity.email, dev=identity.dev)


# ------------------------------------------------------------------ the pretend login (local only)

def _require_dev(dev):
    if not dev:
        raise HTTPException(404, "Not found")


@router.get("/dev-login", response_model=DevLoginOut)
def dev_login_status(dev=Depends(dev_login_enabled), users=Depends(dev_login_users)):
    return DevLoginOut(enabled=dev, any_email=dev and not users)


@router.post("/dev-login", response_model=MeOut)
def dev_login(body: DevLoginIn, response: Response, dev=Depends(dev_login_enabled), users=Depends(dev_login_users)):
    _require_dev(dev)
    email = body.email.strip().lower()
    if not EMAIL.match(email):
        raise HTTPException(422, ["Enter an email address."])
    if users and not (email in users and hmac.compare_digest(users[email], body.password)):
        raise HTTPException(401, "Incorrect username or password.")  # Cognito's own wording
    response.set_cookie(DEV_COOKIE, email, httponly=True, samesite="lax")
    return MeOut(auth="cognito", email=email, dev=True)


@router.delete("/dev-login", status_code=204)
def dev_logout(response: Response, dev=Depends(dev_login_enabled)):
    _require_dev(dev)
    response.delete_cookie(DEV_COOKIE)
