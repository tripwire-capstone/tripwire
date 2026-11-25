"""The on-ramp: connecting an agent's code to Tripwire from a terminal, like Laminar's
`npx lmnr-cli setup` and Raindrop's install script.

    curl -fsSL https://<deploy>/tripwire/api/onramp/install | bash

Public routes (no login: a terminal or a coding agent can't get past Cognito; the load balancer lets
/tripwire/api/onramp/* through, infra/stack/tripwire.tf):
    GET  /api/onramp/install              the install script (tripwire/onramp/install.sh), with this
                                          deploy's address filled in
    GET  /api/onramp/skills/{name}.md     the coding-agent skills it installs (tripwire/onramp/skills/)
    POST /api/onramp/device               start a sign-in: a secret device code for the script, and a
                                          short code for the person to approve in the browser
    POST /api/onramp/device/poll          the script asks until the code is approved; then, once, it
                                          gets the project's agent settings (its ingest-only key)
    POST /api/onramp/check                "did a trace arrive?", asked with the project's ingest key:
                                          how many traces Laminar got in the last minutes

Logged-in routes (the browser page the script opens, UI /device):
    GET  /api/device/{user_code}          the code's state
    POST /api/device/{user_code}/approve  for the current project (projects.py: the person must be
                                          able to see it)
    POST /api/device/{user_code}/deny

The public answers for the script are KEY=VALUE lines, so the script needs no JSON tools. The device
code is random and stored only as a hash; the short code alone can't collect anything.

Settings (env):
    TRIPWIRE_PUBLIC_URL   Tripwire's own address as people reach it (AWS: https://<domain>/tripwire/);
                          default: the address the request came in on (local development)
"""

import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .. import crypto
from ..poller.laminar import LaminarError, LaminarSQL
from ..poller.poll import ROOT_PARENT_ID
from ..project_keys import project_key
from .db import get_conn
from .identity import Identity, get_identity
from .projects import Project, find_by_id, get_project
from .setup import _agent

log = logging.getLogger("api.onramp")
router = APIRouter()

FILES = Path(__file__).resolve().parent.parent / "onramp"
SKILLS = ("tripwire-setup", "tripwire-investigate")
CODE_LIFETIME = timedelta(minutes=10)
POLL_SECONDS = 2
CHECK_MINUTES = 15
# No vowels or look-alikes (0/O, 1/I): codes can't spell words and are easy to read out.
CODE_LETTERS = "BCDFGHJKLMNPQRSTVWXZ23456789"


def public_url(request: Request) -> str:
    """Tripwire's address as people reach it, without a trailing slash."""
    configured = os.environ.get("TRIPWIRE_PUBLIC_URL", "").strip()
    if configured:
        return configured.rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}{request.scope.get('root_path', '')}".rstrip("/")


def lines(**values) -> PlainTextResponse:
    """The script's answer format: KEY=VALUE, one per line."""
    return PlainTextResponse("".join(f"{key}={value}\n" for key, value in values.items() if value is not None))


def _hash(device_code: str) -> str:
    return hashlib.sha256(device_code.encode()).hexdigest()


def _user_code() -> str:
    letters = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
    return f"{letters[:4]}-{letters[4:]}"


def _clean_user_code(value: str) -> str:
    code = value.strip().upper().replace(" ", "")
    if len(code) == 8 and "-" not in code:
        code = f"{code[:4]}-{code[4:]}"
    return code


# ------------------------------------------------------------------ files

@router.get("/api/onramp/install", response_class=PlainTextResponse)
def install_script(request: Request):
    script = (FILES / "install.sh").read_text().replace("__TRIPWIRE_URL__", public_url(request))
    return PlainTextResponse(script, media_type="text/x-shellscript")


@router.get("/api/onramp/skills/{name}.md", response_class=PlainTextResponse)
def skill(name: str):
    if name not in SKILLS:
        raise HTTPException(404, "No such skill.")
    return PlainTextResponse((FILES / "skills" / name / "SKILL.md").read_text(), media_type="text/markdown")


# ------------------------------------------------------------------ the script's side of the sign-in

@router.post("/api/onramp/device")
def start_sign_in(request: Request, conn=Depends(get_conn)):
    device_code = secrets.token_urlsafe(32)
    for _ in range(5):   # a clash of short codes is unlikely; try a few before giving up
        user_code = _user_code()
        row = conn.execute("""INSERT INTO device_logins (device_code_hash, user_code, expires_at)
                              VALUES (%s, %s, now() + %s) ON CONFLICT (user_code) DO NOTHING
                              RETURNING user_code""", (_hash(device_code), user_code, CODE_LIFETIME)).fetchone()
        if row:
            break
    else:
        raise HTTPException(503, "Couldn't make a sign-in code. Try again.")
    # Old codes go when new ones come: nothing else reads them.
    conn.execute("DELETE FROM device_logins WHERE expires_at < now() - interval '1 day'")
    return lines(DEVICE_CODE=device_code, USER_CODE=user_code,
                 VERIFY_URL=f"{public_url(request)}/device?code={user_code}",
                 INTERVAL=POLL_SECONDS, EXPIRES_IN=int(CODE_LIFETIME.total_seconds()))


@router.post("/api/onramp/device/poll")
def poll_sign_in(request: Request, device_code: str = Form(...), conn=Depends(get_conn)):
    with conn.transaction():
        row = conn.execute("""SELECT project_id, denied_at, collected_at, expires_at < now()
                              FROM device_logins WHERE device_code_hash = %s FOR UPDATE""",
                           (_hash(device_code),)).fetchone()
        if row is None:
            return lines(STATUS="unknown", MESSAGE="Tripwire doesn't know this sign-in.")
        project_id, denied_at, collected_at, expired = row
        if denied_at:
            return lines(STATUS="denied")
        if collected_at:
            return lines(STATUS="used", MESSAGE="These settings were already collected.")
        if project_id is None:
            return lines(STATUS="expired") if expired else lines(STATUS="pending")
        conn.execute("UPDATE device_logins SET collected_at = now() WHERE device_code_hash = %s",
                     (_hash(device_code),))
        project = find_by_id(conn, project_id)
        agent = _agent(conn, project)
    if agent.ingest_key is None:
        return lines(STATUS="failed", MESSAGE="The project has no agent key yet: create one on its setup page.")
    base = public_url(request)
    log.info("the install script collected the settings of project %s", project.laminar_project_id)
    return lines(STATUS="approved", TRIPWIRE_PROJECT=project.laminar_project_id, MCP_URL=f"{base}/api/mcp",
                 LMNR_PROJECT_API_KEY=agent.ingest_key, LMNR_BASE_URL=agent.base_url,
                 LMNR_HTTP_PORT=agent.http_port, LMNR_GRPC_PORT=agent.grpc_port)


# ------------------------------------------------------------------ the browser's side

class DeviceOut(BaseModel):
    user_code: str
    status: str                  # pending | approved | denied | expired
    expires_at: datetime


def _device(conn, user_code):
    row = conn.execute("""SELECT user_code, project_id, denied_at, expires_at FROM device_logins
                          WHERE user_code = %s""", (_clean_user_code(user_code),)).fetchone()
    if row is None:
        raise HTTPException(404, "No sign-in with this code. Check it against your terminal.")
    code, project_id, denied_at, expires_at = row
    status = ("denied" if denied_at else "approved" if project_id
              else "expired" if expires_at < datetime.now(timezone.utc) else "pending")
    return DeviceOut(user_code=code, status=status, expires_at=expires_at)


@router.get("/api/device/{user_code}", response_model=DeviceOut)
def read_device(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    return _device(conn, user_code)


@router.post("/api/device/{user_code}/approve", response_model=DeviceOut)
def approve_device(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                   project: Project = Depends(get_project)):
    if _device(conn, user_code).status != "pending":
        raise HTTPException(409, "This code can't be approved any more. Run the script again.")
    if project_key(conn, project.id, "laminar_ingest").value is None:
        raise HTTPException(409, "The project has no agent key yet: create one on its setup page first.")
    conn.execute("""UPDATE device_logins SET project_id = %s, approved_by = %s, approved_at = now()
                    WHERE user_code = %s""", (project.id, identity.email, _clean_user_code(user_code)))
    log.info("a terminal sign-in was approved for project %s", project.laminar_project_id)
    return _device(conn, user_code)


@router.post("/api/device/{user_code}/deny", response_model=DeviceOut)
def deny_device(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    if _device(conn, user_code).status != "pending":
        raise HTTPException(409, "This code can't be changed any more.")
    conn.execute("UPDATE device_logins SET denied_at = now() WHERE user_code = %s", (_clean_user_code(user_code),))
    return _device(conn, user_code)


# ------------------------------------------------------------------ "did a trace arrive?"

# Root spans only: one per trace.
RECENT_TRACES_SQL = f"""
SELECT count() AS traces
FROM spans
WHERE start_time > now() - INTERVAL {{minutes:UInt32}} MINUTE
  AND toString(parent_span_id) = '{ROOT_PARENT_ID}'
"""


def get_laminar_sql():
    """How the check asks Laminar. Tests replace this."""
    return lambda api_key, api_url: LaminarSQL(api_key, api_url, retries=0, timeout=10)


def _project_by_ingest_key(conn, key):
    """The project whose ingest key this is. Every project's key is compared, in constant time."""
    found = None
    for (project_id,) in conn.execute("SELECT id FROM projects WHERE laminar_ingest_key_encrypted IS NOT NULL"):
        try:
            stored = project_key(conn, project_id, "laminar_ingest").value
        except crypto.SecretKeyError:
            stored = None
        if stored and hmac.compare_digest(stored.encode(), key.encode()):
            found = project_id
    return found


@router.post("/api/onramp/check")
def check_traces(request: Request, conn=Depends(get_conn), make_laminar=Depends(get_laminar_sql)):
    auth = request.headers.get("authorization", "")
    key = auth[len("Bearer "):].strip() if auth.startswith("Bearer ") else ""
    project_id = _project_by_ingest_key(conn, key) if key else None
    if project_id is None:
        raise HTTPException(401, "Send the project's agent key: Authorization: Bearer $LMNR_PROJECT_API_KEY")
    project = find_by_id(conn, project_id)
    full_key = project_key(conn, project_id, "laminar").value
    if full_key is None:
        raise HTTPException(409, "Tripwire has no Laminar key for this project.")
    laminar = make_laminar(full_key, project.api_url)
    try:
        rows = laminar.query(RECENT_TRACES_SQL, {"minutes": CHECK_MINUTES})
    except LaminarError as error:
        raise HTTPException(502, f"Couldn't ask Laminar: {error}")
    finally:
        laminar.close()
    traces = int(rows[0]["traces"]) if rows else 0
    return {"traces": traces, "minutes": CHECK_MINUTES, "laminar_url": project.traces_url,
            "tripwire_url": f"{public_url(request)}/p/{project.laminar_project_id}/"}
