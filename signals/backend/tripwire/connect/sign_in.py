"""The install script's sign-in: a device-code login, approved in the browser for one project.

The script's side (public):
    POST /api/connect/sign-in             start: a secret device code for the script, and a short
                                          code for the person to approve in the browser
    POST /api/connect/sign-in/poll        the script asks until the code is approved; then, once, it
                                          gets the project's agent settings (its ingest-only key)

The browser's side (logged in; the UI's /device page, which the script opens):
    GET  /api/sign-ins/{user_code}          the code's state
    POST /api/sign-ins/{user_code}/approve  for the current project (projects.py: the person must
                                            be able to see it)
    POST /api/sign-ins/{user_code}/deny

The device code is random and stored only as a hash (table device_logins); the short code alone
can't collect anything.
"""

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import BaseModel

from ..api.db import get_conn
from ..api.identity import Identity, get_identity
from ..api.projects import Project, find_by_id, get_project
from ..api.setup import _agent
from ..mcp_server import settings as mcp_settings
from ..project_keys import project_key
from . import lines, public_url

log = logging.getLogger("connect.sign_in")
router = APIRouter()

CODE_LIFETIME = timedelta(minutes=10)
POLL_SECONDS = 2
# No vowels or look-alikes (0/O, 1/I): codes can't spell words and are easy to read out.
CODE_LETTERS = "BCDFGHJKLMNPQRSTVWXZ23456789"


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


# ------------------------------------------------------------------ the script's side

@router.post("/api/connect/sign-in")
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


@router.post("/api/connect/sign-in/poll")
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
    return lines(STATUS="approved", TRIPWIRE_PROJECT=project.laminar_project_id,
                 **_mcp(f"{base}/api/mcp"),
                 LMNR_PROJECT_API_KEY=agent.ingest_key, LMNR_BASE_URL=agent.base_url,
                 LMNR_HTTP_PORT=agent.http_port, LMNR_GRPC_PORT=agent.grpc_port)


def _mcp(request_url: str) -> dict:
    """The MCP server's address, and what a coding agent needs to log in to it through Cognito: the
    MCP app client's ID, the local port Cognito sends the browser back to, and Codex's callback.
    Cognito can't register clients on the fly, so without these Claude Code fails with "does not
    support dynamic client registration". The client ID isn't a secret: it's a public client, and
    logging in still takes the person's own password.

    With login on, the address is MCP_PUBLIC_URL: the one the login document names and that
    cognito.tf computes Codex's allowed callback from. With login off (local) it's the address the
    request came in on (e.g. through the Vite dev server), and nothing else is sent."""
    try:
        settings = mcp_settings.load()
    except mcp_settings.SettingsError:
        return {"MCP_URL": request_url}
    if settings.cognito is None:
        return {"MCP_URL": request_url}
    return {"MCP_URL": settings.public_url, "MCP_CLIENT_ID": settings.cognito.client_id,
            "MCP_CALLBACK_PORT": mcp_settings.CALLBACK_PORT,
            "MCP_CODEX_CALLBACK_URL": mcp_settings.codex_callback_url(settings.public_url)}


# ------------------------------------------------------------------ the browser's side

class SignInOut(BaseModel):
    user_code: str
    status: str                  # pending | approved | denied | expired
    expires_at: datetime


def _sign_in(conn, user_code):
    row = conn.execute("""SELECT user_code, project_id, denied_at, expires_at FROM device_logins
                          WHERE user_code = %s""", (_clean_user_code(user_code),)).fetchone()
    if row is None:
        raise HTTPException(404, "No sign-in with this code. Check it against your terminal.")
    code, project_id, denied_at, expires_at = row
    status = ("denied" if denied_at else "approved" if project_id
              else "expired" if expires_at < datetime.now(timezone.utc) else "pending")
    return SignInOut(user_code=code, status=status, expires_at=expires_at)


@router.get("/api/sign-ins/{user_code}", response_model=SignInOut)
def read_sign_in(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    return _sign_in(conn, user_code)


@router.post("/api/sign-ins/{user_code}/approve", response_model=SignInOut)
def approve_sign_in(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                    project: Project = Depends(get_project)):
    if _sign_in(conn, user_code).status != "pending":
        raise HTTPException(409, "This code can't be approved any more. Run the script again.")
    if project_key(conn, project.id, "laminar_ingest").value is None:
        raise HTTPException(409, "The project has no agent key yet: create one on its setup page first.")
    conn.execute("""UPDATE device_logins SET project_id = %s, approved_by = %s, approved_at = now()
                    WHERE user_code = %s""", (project.id, identity.email, _clean_user_code(user_code)))
    log.info("a terminal sign-in was approved for project %s", project.laminar_project_id)
    return _sign_in(conn, user_code)


@router.post("/api/sign-ins/{user_code}/deny", response_model=SignInOut)
def deny_sign_in(user_code: str, conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    if _sign_in(conn, user_code).status != "pending":
        raise HTTPException(409, "This code can't be changed any more.")
    conn.execute("UPDATE device_logins SET denied_at = now() WHERE user_code = %s", (_clean_user_code(user_code),))
    return _sign_in(conn, user_code)
