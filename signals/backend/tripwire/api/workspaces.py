"""Workspaces and projects: Tripwire's own (projects.py says who may do what).

    GET    /api/workspaces                    the caller's workspaces and their projects
    POST   /api/workspaces                    a new workspace and its first project (account owner;
                                              anyone on a new install with no owner set)
    PATCH  /api/workspaces/{id}               rename a workspace (account owner)
    POST   /api/workspaces/{id}/projects      a new project (owner or the workspace's admins)
    PATCH  /api/project                       rename the current project (owner or admins)
    DELETE /api/project                       delete the current project (project_deletion.py)

Making a project makes its Laminar side first, through Tripwire's own Laminar account
(laminar_admin.py): a Laminar project and two keys, the full one for the poller and judge and an
ingest-only one for the agent. Only then are Tripwire's rows written, so a project always has its
Laminar side; if writing them fails, the Laminar project is deleted again.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from .. import crypto
from .. import project_deletion
from ..laminar_admin import LaminarAdminError, laminar_admin
from ..project_keys import save_key
from .db import get_conn
from .identity import Identity, get_identity
from .projects import Project, account_owner, get_project, is_owner, require_role, role_in

log = logging.getLogger("api.workspaces")
router = APIRouter()

MAX_NAME_LENGTH = 100


def get_laminar_admin():
    """Tripwire's Laminar account. Tests replace this."""
    return laminar_admin()


# ------------------------------------------------------------------ shapes

class ProjectOut(BaseModel):
    id: str            # the Laminar project id, which pages use (/p/<id>/...)
    name: str


class WorkspaceOut(BaseModel):
    id: int
    name: str
    role: str          # the caller's: owner | admin | member
    projects: list[ProjectOut]


class WorkspacesOut(BaseModel):
    owner: str | None  # the account owner's email
    is_owner: bool
    workspaces: list[WorkspaceOut]


class NewWorkspaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    project_name: str


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class DeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_name: str  # the project's name, typed to confirm


class CreatedOut(BaseModel):
    workspace_id: int
    project: str       # the new project's Laminar id


class DeletedOut(BaseModel):
    deleted: bool            # False: marked, and Laminar's side finishes later
    workspace_deleted: bool


# ------------------------------------------------------------------ helpers

def _name(value, what):
    name = value.strip()
    if not name:
        raise HTTPException(422, [f"Name the {what}."])
    if len(name) > MAX_NAME_LENGTH:
        raise HTTPException(422, [f"Keep the {what} name under {MAX_NAME_LENGTH} characters."])
    return name


def _laminar(laminar):
    if laminar is None:
        raise HTTPException(503, "Tripwire can't make projects here: LAMINAR_FRONTEND_URL isn't set.")
    return laminar


def _project_name_free(conn, workspace_id, name):
    if conn.execute("SELECT 1 FROM projects WHERE workspace_id = %s AND name = %s",
                    (workspace_id, name)).fetchone():
        raise HTTPException(409, f'This workspace already has a project called "{name}".')


def _workspace_name_free(conn, name, except_id=None):
    if conn.execute("SELECT 1 FROM workspaces WHERE name = %s AND id IS DISTINCT FROM %s",
                    (name, except_id)).fetchone():
        raise HTTPException(409, f'There\'s already a workspace called "{name}".')


def _make_laminar_project(laminar):
    """A Laminar project and its two keys: (laminar id, full key, ingest key)."""
    try:
        laminar_project_id = laminar.create_project()
    except LaminarAdminError as error:
        raise HTTPException(502, f"Laminar didn't make the project: {error}")
    try:
        full_key = laminar.create_key(laminar_project_id, "tripwire", ingest_only=False)
        ingest_key = laminar.create_key(laminar_project_id, "agent-ingest", ingest_only=True)
    except LaminarAdminError as error:
        _undo(laminar, laminar_project_id)
        raise HTTPException(502, f"Laminar didn't make the project's keys: {error}")
    return laminar_project_id, full_key, ingest_key


def _undo(laminar, laminar_project_id):
    try:
        laminar.delete_project(laminar_project_id)
    except LaminarAdminError as error:
        log.error("couldn't delete Laminar project %s after a failed create: %s", laminar_project_id, error)


def _insert_project(conn, workspace_id, name, made, created_by):
    from .setup import laminar_urls   # setup.py imports this module
    laminar_project_id, full_key, ingest_key = made
    api_url, ui_url = laminar_urls()
    project_id = conn.execute(
        """INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url, laminar_project_id,
                                 setup_by_email)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (workspace_id, name, api_url, ui_url, laminar_project_id, created_by)).fetchone()[0]
    save_key(conn, project_id, "laminar", full_key)
    save_key(conn, project_id, "laminar_ingest", ingest_key)


def workspaces_for(conn, identity):
    if is_owner(conn, identity):
        rows = conn.execute("SELECT id, name, 'owner' FROM workspaces ORDER BY name, id").fetchall()
    else:
        rows = conn.execute("""SELECT w.id, w.name, m.role FROM workspaces w
                               JOIN workspace_members m ON m.workspace_id = w.id AND m.email = %s
                               ORDER BY w.name, w.id""", (identity.email,)).fetchall()
    projects = {}
    for workspace_id, laminar_id, name in conn.execute(
            """SELECT workspace_id, laminar_project_id::text, name FROM projects
               WHERE deleting_since IS NULL AND laminar_project_id IS NOT NULL ORDER BY name, id"""):
        projects.setdefault(workspace_id, []).append(ProjectOut(id=laminar_id, name=name))
    return [WorkspaceOut(id=w, name=n, role=r, projects=projects.get(w, [])) for w, n, r in rows]


# ------------------------------------------------------------------ routes

@router.get("/api/workspaces", response_model=WorkspacesOut)
def list_workspaces(conn=Depends(get_conn), identity: Identity = Depends(get_identity)):
    # The UI asks on every page load: this is when someone counts as having logged in (Members page).
    if identity.auth == "cognito":
        conn.execute("""INSERT INTO logins (email) VALUES (%s)
                        ON CONFLICT (email) DO UPDATE SET last_login_at = now()""", (identity.email,))
    return WorkspacesOut(owner=account_owner(conn), is_owner=is_owner(conn, identity),
                         workspaces=workspaces_for(conn, identity))


@router.post("/api/workspaces", response_model=CreatedOut, status_code=201)
def create_workspace(body: NewWorkspaceIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                     laminar=Depends(get_laminar_admin)):
    name = _name(body.name, "workspace")
    project_name = _name(body.project_name, "project")
    # On a new install with no owner set, whoever makes the first workspace becomes the owner.
    if account_owner(conn) is not None and not is_owner(conn, identity):
        raise HTTPException(403, "Only the account owner can create workspaces.")
    _workspace_name_free(conn, name)
    made = _make_laminar_project(_laminar(laminar))
    created = {}
    try:
        with conn.transaction():
            created["workspace"] = conn.execute(
                "INSERT INTO workspaces (name, created_by) VALUES (%s, %s) RETURNING id",
                (name, identity.email or "local")).fetchone()[0]
            _insert_project(conn, created["workspace"], project_name, made, identity.email)
    except crypto.SecretKeyError as error:
        _undo(laminar, made[0])
        raise HTTPException(503, str(error))
    except Exception:
        _undo(laminar, made[0])
        raise
    log.info("made workspace %s with its first project", created["workspace"])
    return CreatedOut(workspace_id=created["workspace"], project=made[0])


@router.patch("/api/workspaces/{workspace_id}", response_model=WorkspacesOut)
def rename_workspace(workspace_id: int, body: NameIn, conn=Depends(get_conn),
                     identity: Identity = Depends(get_identity)):
    require_role(conn, identity, workspace_id, ("owner",), "rename workspaces")
    name = _name(body.name, "workspace")
    _workspace_name_free(conn, name, except_id=workspace_id)
    conn.execute("UPDATE workspaces SET name = %s WHERE id = %s", (name, workspace_id))
    return list_workspaces(conn, identity)


@router.post("/api/workspaces/{workspace_id}/projects", response_model=CreatedOut, status_code=201)
def create_project(workspace_id: int, body: NameIn, conn=Depends(get_conn),
                   identity: Identity = Depends(get_identity), laminar=Depends(get_laminar_admin)):
    require_role(conn, identity, workspace_id, doing="create projects")
    name = _name(body.name, "project")
    _project_name_free(conn, workspace_id, name)
    made = _make_laminar_project(_laminar(laminar))
    try:
        with conn.transaction():
            _insert_project(conn, workspace_id, name, made, identity.email)
    except crypto.SecretKeyError as error:
        _undo(laminar, made[0])
        raise HTTPException(503, str(error))
    except Exception:
        _undo(laminar, made[0])
        raise
    log.info("made project %s in workspace %s", made[0], workspace_id)
    return CreatedOut(workspace_id=workspace_id, project=made[0])


@router.patch("/api/project", response_model=ProjectOut)
def rename_project(body: NameIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                   project: Project = Depends(get_project)):
    require_role(conn, identity, project.workspace_id, doing="rename projects")
    name = _name(body.name, "project")
    if name != project.name:
        _project_name_free(conn, project.workspace_id, name)
        conn.execute("UPDATE projects SET name = %s WHERE id = %s", (name, project.id))
    return ProjectOut(id=project.laminar_project_id, name=name)


@router.delete("/api/project", response_model=DeletedOut)
def delete_project(body: DeleteIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                   project: Project = Depends(get_project), laminar=Depends(get_laminar_admin)):
    require_role(conn, identity, project.workspace_id, doing="delete projects")
    if body.confirm_name.strip() != project.name:
        raise HTTPException(422, ["Type the project's name exactly to confirm."])
    others = conn.execute("""SELECT count(*) FROM projects WHERE workspace_id = %s AND id <> %s
                             AND deleting_since IS NULL""", (project.workspace_id, project.id)).fetchone()[0]
    last = others == 0
    if last:
        if role_in(conn, identity, project.workspace_id) != "owner":
            raise HTTPException(403, "This is the workspace's last project: deleting it deletes the workspace, "
                                     "which only the account owner can do.")
        workspaces = conn.execute("SELECT count(*) FROM workspaces").fetchone()[0]
        if workspaces <= 1:
            raise HTTPException(409, "This is the last project of the only workspace, so it can't be deleted.")
    project_deletion.mark(conn, project.id)
    deleted = project_deletion.finish(conn, project.id, laminar)
    log.info("project %s %s", project.laminar_project_id, "deleted" if deleted else "marked for deletion")
    return DeletedOut(deleted=deleted, workspace_deleted=deleted and last)
