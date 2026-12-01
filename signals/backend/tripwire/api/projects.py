"""Which project a request is about, and what the caller may do with it.

Every page works on one project. The UI sends that project's Laminar id in the X-Tripwire-Project
header, and Tripwire's own row is found by it. Without the header, a deploy with exactly one project
uses that one: local copies with no login, and the MCP server. Projects being deleted are gone as
far as requests are concerned.

Who may do what comes from Tripwire's own tables (workspaces, workspace_members):
    owner    the account owner (TRIPWIRE_OWNER_EMAIL; without it, whoever made the first workspace):
             every workspace, and creating, renaming and deleting workspaces
    admin    in a workspace: creating, renaming and deleting its projects (not its last one: that
             deletes the workspace, which is the owner's), and managing its members
    member   in a workspace: using its projects
Without a login (locally), and for the MCP server's own calls, everything is allowed.
"""

import os
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from ..laminar_links import laminar_links
from .db import get_conn
from .identity import Identity, get_identity

HEADER = "x-tripwire-project"
MANAGERS = ("owner", "admin")

PROJECT_SQL = """SELECT id, laminar_project_id::text, laminar_api_url, laminar_ui_url, workspace_id, name
                 FROM projects"""
LIVE = "deleting_since IS NULL"


@dataclass(frozen=True)
class Project:
    id: int                         # Tripwire's row
    laminar_project_id: str | None  # None only for a project whose Laminar side wasn't made yet
    api_url: str
    ui_url: str
    workspace_id: int
    name: str

    @property
    def traces_url(self):
        if not self.laminar_project_id or not laminar_links():
            return None
        return f"{self.ui_url.rstrip('/')}/project/{self.laminar_project_id}/traces"


def find_by_id(conn, project_id):
    return Project(*conn.execute(PROJECT_SQL + " WHERE id = %s", (project_id,)).fetchone())


def find_project(conn, laminar_project_id):
    """The live project with this Laminar id, or None."""
    row = conn.execute(PROJECT_SQL + f" WHERE laminar_project_id = %s AND {LIVE}", (laminar_project_id,)).fetchone()
    return Project(*row) if row else None


# ------------------------------------------------------------------ who may do what

def account_owner(conn):
    """The account owner's email: TRIPWIRE_OWNER_EMAIL, else whoever made the first workspace."""
    configured = os.environ.get("TRIPWIRE_OWNER_EMAIL", "").strip().lower()
    if configured:
        return configured
    row = conn.execute("SELECT created_by FROM workspaces ORDER BY id LIMIT 1").fetchone()
    return row[0] if row else None


def is_owner(conn, identity: Identity):
    """Owner of everything: the account owner, or anyone without a login (local, MCP)."""
    if identity.auth != "cognito":
        return True
    owner = account_owner(conn)
    return owner is not None and identity.email == owner


def role_in(conn, identity: Identity, workspace_id):
    """'owner', 'admin', 'member', or None when the person isn't in the workspace."""
    if is_owner(conn, identity):
        return "owner"
    row = conn.execute("SELECT role FROM workspace_members WHERE workspace_id = %s AND email = %s",
                       (workspace_id, identity.email)).fetchone()
    return row[0] if row else None


def require_role(conn, identity, workspace_id, roles=MANAGERS, doing="do that"):
    role = role_in(conn, identity, workspace_id)
    if role is None:
        raise HTTPException(404, "No such workspace.")
    if role not in roles:
        allowed = "the account owner" if roles == ("owner",) else "the workspace's admins"
        raise HTTPException(403, f"Only {allowed} can {doing}.")
    return role


# ------------------------------------------------------------------ the request's project

def get_project(request: Request, conn=Depends(get_conn), identity: Identity = Depends(get_identity)) -> Project:
    wanted = request.headers.get(HEADER, "").strip()
    if wanted:
        try:
            wanted = str(uuid.UUID(wanted))
        except ValueError:
            raise HTTPException(422, f"{HEADER} must be a Laminar project id.")
        project = find_project(conn, wanted)
        if project is None:
            raise HTTPException(404, "No such project.")
    else:
        rows = conn.execute(PROJECT_SQL + f" WHERE {LIVE} ORDER BY id LIMIT 2").fetchall()
        if not rows:
            raise HTTPException(404, "No project yet: set one up first.")
        if len(rows) > 1:
            raise HTTPException(400, f"This deploy has several projects: say which in the {HEADER} header.")
        project = Project(*rows[0])
    if role_in(conn, identity, project.workspace_id) is None:
        raise HTTPException(404, "No such project.")
    return project
