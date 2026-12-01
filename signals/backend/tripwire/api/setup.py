"""Setting Tripwire up, and each project's agent setup prompt.

    GET  /api/setup              is anything set up yet, who the account owner is, the live projects
    GET  /api/setup/agent        the current project's agent setup prompt values (projects.py says
                                 how a request picks its project)
    POST /api/setup/agent-key    a new ingest-only key for the current project's prompt, made through
                                 Tripwire's Laminar account (owner or the workspace's admins)
    POST /api/setup              without a login only (local development): connect the Laminar
                                 project two pasted keys belong to, in a "Default" workspace
    PUT  /api/setup/agent-key    without a login only: store a pasted ingest-only key

With a login, workspaces and projects are made on the workspace routes (workspaces.py), which make
the Laminar side through Tripwire's own Laminar account; nobody pastes keys. The ingest-only key is
kept encrypted so the prompt can be shown again (Laminar shows a key's value only once); it can't
read anything, so it's returned to anyone who can see the project.

Where Tripwire reaches Laminar, for every project it makes or connects (the deploy's settings):
    LMNR_API_URL    the API the key check, poller and judge call (default Laminar Cloud)
    LMNR_UI_URL     the base of "Open in Laminar" links (default Laminar Cloud)

Where agents send traces (the prompt's values):
    LAMINAR_AGENT_BASE_URL    default: the project's Laminar address (projects.laminar_ui_url)
    LAMINAR_AGENT_HTTP_PORT   default 443
    LAMINAR_AGENT_GRPC_PORT   default 8443
"""

import logging
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from .. import crypto
from ..project_keys import project_key, save_key
from .db import get_conn
from .identity import Identity, get_identity
from ..laminar_admin import LaminarAdminError
from .projects import Project, account_owner, get_project, require_role
from .settings import CheckUnavailable, KeyRejected, _clean, get_key_checks
from .workspaces import get_laminar_admin

log = logging.getLogger("api.setup")
router = APIRouter(prefix="/api/setup")


class SetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    laminar_api_key: str
    ingest_api_key: str


class AgentKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ingest_api_key: str


class SetupOut(BaseModel):
    connected: bool              # at least one project is set up: first-time setup is done
    owner: str | None            # the account owner: whom to ask for an invite
    projects: list[str]          # the Laminar ids of every live project


class AgentOut(BaseModel):
    laminar_project_id: str
    laminar_project_url: str | None
    base_url: str
    http_port: int
    grpc_port: int
    ingest_key: str | None       # None: none stored yet; the page offers to create one
    ingest_key_hint: str | None


class ConnectedOut(SetupOut):
    laminar_project_id: str      # the project just connected


def _port(name, default):
    value = os.environ.get(name, "").strip()
    try:
        return int(value) if value else default
    except ValueError:
        log.error("%s=%r isn't a port number; using %s", name, value, default)
        return default


def _connected(conn):
    """Laminar ids of every live project with a usable Laminar key, oldest first."""
    rows = conn.execute("""SELECT id, laminar_project_id::text FROM projects
                           WHERE laminar_project_id IS NOT NULL AND deleting_since IS NULL ORDER BY id""").fetchall()
    return [laminar_id for project_id, laminar_id in rows if project_key(conn, project_id, "laminar").value is not None]


def _setup(conn):
    connected = _connected(conn)
    return SetupOut(connected=bool(connected), owner=account_owner(conn), projects=connected)


def _agent(conn, project):
    ingest = project_key(conn, project.id, "laminar_ingest")
    return AgentOut(
        laminar_project_id=project.laminar_project_id,
        laminar_project_url=project.traces_url,
        base_url=(os.environ.get("LAMINAR_AGENT_BASE_URL", "").strip() or project.ui_url).rstrip("/"),
        http_port=_port("LAMINAR_AGENT_HTTP_PORT", 443),
        grpc_port=_port("LAMINAR_AGENT_GRPC_PORT", 8443),
        ingest_key=ingest.value,
        ingest_key_hint=ingest.hint,
    )


def laminar_urls():
    """(API URL, UI URL) of the Laminar this deploy connects projects from."""
    return (os.environ.get("LMNR_API_URL", "").strip() or "https://api.lmnr.ai",
            os.environ.get("LMNR_UI_URL", "").strip() or "https://laminar.sh")


def _row_for(conn, laminar_project_id):
    """The row to connect the project to: its own if it has one (409 when already connected; a row
    whose Laminar key was removed is connected again, keeping its signals), else a new row in the
    "Default" workspace."""
    row = conn.execute("SELECT id FROM projects WHERE laminar_project_id = %s", (laminar_project_id,)).fetchone()
    if row:
        if project_key(conn, row[0], "laminar").value is not None:
            raise HTTPException(409, "This project is already connected to Tripwire.")
        return row[0]
    workspace = conn.execute("SELECT id FROM workspaces WHERE name = 'Default'").fetchone()
    workspace_id = workspace[0] if workspace else conn.execute(
        "INSERT INTO workspaces (name, created_by) VALUES ('Default', 'local') RETURNING id").fetchone()[0]
    api_url, ui_url = laminar_urls()
    return conn.execute("""INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url)
                           VALUES (%s, %s, %s, %s) RETURNING id""",
                        (workspace_id, f"laminar-{laminar_project_id[:8]}", api_url, ui_url)).fetchone()[0]


def _no_login(identity):
    if identity.auth == "cognito":
        raise HTTPException(409, "With a login, projects are made from the project picker, not with pasted keys.")


@router.get("", response_model=SetupOut)
def read_setup(conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    return _setup(conn)


@router.get("/agent", response_model=AgentOut)
def read_agent(conn=Depends(get_conn), project: Project = Depends(get_project)):
    if not project.laminar_project_id:
        raise HTTPException(409, "Set up Tripwire first.")
    return _agent(conn, project)


@router.post("", response_model=ConnectedOut)
def connect_project(body: SetupIn, conn=Depends(get_conn), checks=Depends(get_key_checks),
                    identity: Identity = Depends(get_identity)):
    _no_login(identity)
    full_key = _clean(body.laminar_api_key)
    ingest_key = _clean(body.ingest_api_key)
    if full_key == ingest_key:
        raise HTTPException(422, ["The agent key must be a separate, ingest-only key."])
    try:
        laminar_project_id = checks.laminar(laminar_urls()[0], full_key)
    except KeyRejected as error:
        raise HTTPException(422, str(error))
    except CheckUnavailable as error:
        raise HTTPException(502, f"Couldn't check the key, so nothing was saved: {error}")
    try:
        with conn.transaction():
            # Two connects at once take turns, so a project can't be connected twice.
            conn.execute("LOCK TABLE projects IN SHARE ROW EXCLUSIVE MODE")
            project_id = _row_for(conn, laminar_project_id)
            save_key(conn, project_id, "laminar", full_key)
            save_key(conn, project_id, "laminar_ingest", ingest_key)
            conn.execute("UPDATE projects SET laminar_project_id = %s, setup_by_email = %s WHERE id = %s",
                         (laminar_project_id, identity.email, project_id))
    except crypto.SecretKeyError as error:
        raise HTTPException(503, str(error))
    log.info("connected Laminar project %s", laminar_project_id)
    return ConnectedOut(**_setup(conn).model_dump(), laminar_project_id=laminar_project_id)


@router.put("/agent-key", response_model=AgentOut)
def set_agent_key(body: AgentKeyIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                  project: Project = Depends(get_project)):
    _no_login(identity)
    ingest_key = _clean(body.ingest_api_key)
    _store_agent_key(conn, project, ingest_key)
    return _agent(conn, project)


@router.post("/agent-key", response_model=AgentOut)
def make_agent_key(conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                   project: Project = Depends(get_project), laminar=Depends(get_laminar_admin)):
    require_role(conn, identity, project.workspace_id, doing="make agent keys")
    if laminar is None:
        raise HTTPException(503, "Tripwire can't make keys here: LAMINAR_FRONTEND_URL isn't set.")
    if not project.laminar_project_id:
        raise HTTPException(409, "Set up Tripwire first.")
    try:
        ingest_key = laminar.create_key(project.laminar_project_id, "agent-ingest", ingest_only=True)
    except LaminarAdminError as error:
        raise HTTPException(502, f"Laminar didn't make the key: {error}")
    _store_agent_key(conn, project, ingest_key)
    return _agent(conn, project)


def _store_agent_key(conn, project, ingest_key):
    if not project.laminar_project_id or project_key(conn, project.id, "laminar").value is None:
        raise HTTPException(409, "Set up Tripwire first.")
    try:
        save_key(conn, project.id, "laminar_ingest", ingest_key)
    except crypto.SecretKeyError as error:
        raise HTTPException(503, str(error))
    log.info("stored a new agent key for project %s", project.laminar_project_id)
