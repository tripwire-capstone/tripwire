"""Connecting Laminar projects to Tripwire, and each project's agent setup prompt.

    GET  /api/setup              is anything connected yet, who set the deploy up, which projects
                                 are connected
    GET  /api/setup/agent        the current project's agent setup prompt values (projects.py says
                                 how a request picks its project)
    POST /api/setup              connect the Laminar project a key belongs to
    PUT  /api/setup/agent-key    store a new ingest-only key for the current project's prompt
                                 (projects connected before the setup page existed)

The browser creates the workspace or project and its two keys with Laminar's own routes (it already
has a Laminar session on the same address), then posts the keys here. First-time setup, "Create
project", "Create workspace" and "Connect to Tripwire" all end with that same POST:

  * the full key, for the poller and judge. It's checked with Laminar like the Settings page does,
    and Laminar's answer, not the browser, says which project it belongs to. Never returned.
  * the ingest-only key, for the agent setup prompt. Laminar shows a key's value only once, so it's
    kept encrypted to show the prompt again later. Ingest-only keys can't read anything, so it's
    returned to anyone who can see the project.

Only the project's workspace owners and admins may connect it (checked with Laminar as the user).
Each Laminar project is connected once. The first one fills the seeded row; later ones get a row
of their own. The project's name isn't kept here: Laminar has it (and it can be renamed there).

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
from .members import get_laminar
from .projects import Access, Project, get_access, get_project, manager_of, workspace_of
from .settings import CheckUnavailable, KeyRejected, _clean, get_key_checks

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
    connected: bool              # at least one project is connected: first-time setup is done
    setup_by: str | None         # who set the deploy up; None for installs connected before the setup page
    projects: list[str]          # the Laminar ids of every connected project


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
    """(row id, Laminar id, setup_by) of every connected project, oldest first."""
    rows = conn.execute("""SELECT id, laminar_project_id::text, setup_by_email FROM projects
                           WHERE laminar_project_id IS NOT NULL ORDER BY id""").fetchall()
    return [row for row in rows if project_key(conn, row[0], "laminar").value is not None]


def _setup(conn):
    connected = _connected(conn)
    return SetupOut(connected=bool(connected), setup_by=connected[0][2] if connected else None,
                    projects=[laminar_id for _, laminar_id, _ in connected])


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


def _row_for(conn, laminar_project_id):
    """The row to connect the project to: its own if it has one (409 when already connected), else
    the seeded row while it's still blank, else a new row."""
    row = conn.execute("SELECT id FROM projects WHERE laminar_project_id = %s", (laminar_project_id,)).fetchone()
    if row:
        if project_key(conn, row[0], "laminar").value is not None:
            raise HTTPException(409, "This project is already connected to Tripwire.")
        return row[0]
    blank = conn.execute("""SELECT id FROM projects WHERE laminar_project_id IS NULL
                            AND laminar_api_key_encrypted IS NULL ORDER BY id LIMIT 1""").fetchone()
    if blank and project_key(conn, blank[0], "laminar").value is None:
        return blank[0]
    # Same Laminar as the first project; the name only shows in logs (Laminar has the real one).
    return conn.execute("""INSERT INTO projects (name, laminar_api_url, laminar_ui_url)
                           SELECT %s, laminar_api_url, laminar_ui_url FROM projects ORDER BY id LIMIT 1
                           RETURNING id""", (f"laminar-{laminar_project_id[:8]}",)).fetchone()[0]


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
                    identity: Identity = Depends(get_identity), laminar=Depends(get_laminar),
                    access: Access = Depends(get_access)):
    full_key = _clean(body.laminar_api_key)
    ingest_key = _clean(body.ingest_api_key)
    if full_key == ingest_key:
        raise HTTPException(422, ["The agent key must be a separate, ingest-only key."])
    api_url = conn.execute("SELECT laminar_api_url FROM projects ORDER BY id LIMIT 1").fetchone()
    if api_url is None:
        raise HTTPException(503, "no Laminar project yet: run the seed first")
    try:
        laminar_project_id = checks.laminar(api_url[0], full_key)
    except KeyRejected as error:
        raise HTTPException(422, str(error))
    except CheckUnavailable as error:
        raise HTTPException(502, f"Couldn't check the key, so nothing was saved: {error}")
    if identity.auth == "cognito":
        # A project made a moment ago: ask Laminar again instead of trusting what was remembered.
        access.forget(identity.email)
        manager_of(identity, laminar, workspace_of(identity, laminar, access, laminar_project_id))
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
def set_agent_key(body: AgentKeyIn, conn=Depends(get_conn), project: Project = Depends(get_project)):
    ingest_key = _clean(body.ingest_api_key)
    if not project.laminar_project_id or project_key(conn, project.id, "laminar").value is None:
        raise HTTPException(409, "Set up Tripwire first.")
    try:
        save_key(conn, project.id, "laminar_ingest", ingest_key)
    except crypto.SecretKeyError as error:
        raise HTTPException(503, str(error))
    log.info("stored a new agent key for project %s", project.laminar_project_id)
    return _agent(conn, project)
