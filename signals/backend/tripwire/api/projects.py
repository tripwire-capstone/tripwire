"""Which project a request is about, and whether the caller may use it.

Every page works on one project. The UI sends that project's Laminar id in the X-Tripwire-Project
header (Laminar owns /api/projects on the same address, so it can't go in the path), and Tripwire's
own row is found by it. Without the header, a deploy with exactly one project uses that one: local
copies with no login, and the MCP server.

Logged-in users (Cognito, or the local pretend login) may only use projects in a Laminar workspace
they belong to. That's asked of Laminar as the user and remembered for a minute, so a page's
requests don't each ask again. Creating or connecting a project also needs the user to be an owner
or admin of its workspace (manager_of).
"""

import threading
import time
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from .db import get_conn
from .identity import Identity, get_identity
from .members import MANAGERS, LaminarError, get_laminar

HEADER = "x-tripwire-project"
REMEMBER_SECONDS = 60

PROJECT_SQL = "SELECT id, laminar_project_id::text, laminar_api_url, laminar_ui_url FROM projects"


@dataclass(frozen=True)
class Project:
    id: int                         # Tripwire's row
    laminar_project_id: str | None  # None only before first-time setup
    api_url: str
    ui_url: str

    @property
    def traces_url(self):
        if not self.laminar_project_id:
            return None
        return f"{self.ui_url.rstrip('/')}/project/{self.laminar_project_id}/traces"


class Access:
    """Which Laminar workspace holds a project, as the calling user sees it. Remembered briefly;
    None (not in any of the user's workspaces) is remembered too."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.seen = {}
        self.lock = threading.Lock()

    def workspace_of(self, laminar, email, laminar_project_id):
        key = (email, laminar_project_id)
        with self.lock:
            hit = self.seen.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        if laminar.session_email() != email:
            # Laminar's session must be the logged-in user's own (the app signs them in to it).
            raise LaminarError(403, "your Laminar session is someone else's or missing; reload the page")
        workspace_id = None
        for workspace in laminar.workspaces():
            if any(str(project["id"]) == laminar_project_id for project in laminar.projects(workspace["id"])):
                workspace_id = str(workspace["id"])
                break
        with self.lock:
            self.seen[key] = (self.clock() + REMEMBER_SECONDS, workspace_id)
        return workspace_id

    def forget(self, email):
        """After a project is created: the user's next request asks Laminar again."""
        with self.lock:
            for key in [key for key in self.seen if key[0] == email]:
                del self.seen[key]


ACCESS = Access()


def get_access():
    return ACCESS


def find_by_id(conn, project_id):
    return Project(*conn.execute(PROJECT_SQL + " WHERE id = %s", (project_id,)).fetchone())


def first_project_id(conn):
    """The seeded project: the one the environment's keys (LMNR_PROJECT_API_KEY ...) belong to."""
    row = conn.execute("SELECT id FROM projects ORDER BY id LIMIT 1").fetchone()
    return row[0] if row else None


def find_project(conn, laminar_project_id):
    row = conn.execute(PROJECT_SQL + " WHERE laminar_project_id = %s", (laminar_project_id,)).fetchone()
    return Project(*row) if row else None


def workspace_of(identity, laminar, access, laminar_project_id):
    """The workspace holding the project, if the logged-in user is in it; else 403/404."""
    if laminar is None:
        raise HTTPException(503, "LAMINAR_FRONTEND_URL isn't set, so Tripwire can't check who can see what.")
    try:
        workspace_id = access.workspace_of(laminar, identity.email, laminar_project_id)
    except LaminarError as error:
        if error.status in (401, 403):
            raise HTTPException(403, f"Laminar didn't confirm your access: {error}")
        raise HTTPException(502, f"Couldn't check your access with Laminar: {error}")
    if workspace_id is None:
        raise HTTPException(404, "This project isn't in any of your workspaces.")
    return workspace_id


def manager_of(identity, laminar, workspace_id):
    """403 unless the logged-in user is an owner or admin of the workspace."""
    try:
        members = laminar.members(workspace_id)
    except LaminarError as error:
        raise HTTPException(502, f"Couldn't check your role with Laminar: {error}")
    role = next((m["role"] for m in members if str(m["email"]).lower() == identity.email), None)
    if role not in MANAGERS:
        raise HTTPException(403, "Only the workspace's owners and admins can add projects.")
    return role


def get_project(request: Request, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                laminar=Depends(get_laminar), access=Depends(get_access)) -> Project:
    wanted = request.headers.get(HEADER, "").strip()
    if wanted:
        try:
            wanted = str(uuid.UUID(wanted))
        except ValueError:
            raise HTTPException(422, f"{HEADER} must be a Laminar project id.")
        project = find_project(conn, wanted)
        if project is None:
            raise HTTPException(404, "Tripwire isn't connected to this project yet.")
    else:
        rows = conn.execute(PROJECT_SQL + " ORDER BY id LIMIT 2").fetchall()
        if not rows:
            raise HTTPException(503, "no Laminar project yet: run the seed first")
        if len(rows) > 1:
            raise HTTPException(400, f"This deploy has several projects: say which in the {HEADER} header.")
        project = Project(*rows[0])
    if identity.auth == "cognito":
        if not project.laminar_project_id:
            raise HTTPException(404, "Tripwire isn't set up yet.")
        workspace_of(identity, laminar, access, project.laminar_project_id)
    return project
