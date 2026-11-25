"""The Members page: who is in the workspace, and inviting or removing teammates.

    GET    /api/members?workspace_id=...                    members, their roles, pending invitations
    POST   /api/members/invitations                          invite: Laminar invitation + Cognito login
    DELETE /api/members/invitations/{email}?workspace_id=... revoke: delete the login
    PATCH  /api/members/{user_id}/role                       make someone an admin or a member
    DELETE /api/members/{user_id}?workspace_id=...           remove from the workspace, delete the login

A teammate needs two things: a Cognito login (to get past the load balancer) and a place in the
Laminar workspace (to see the project). Laminar's side goes through Laminar's own routes, called as
the user: their browser cookies are forwarded to Laminar's frontend inside the network, so Laminar
applies its own permission rules. Cognito's side is done here, and only after Laminar's list of
members says the caller is an owner or admin: anyone past the login can call this API.

Laminar has no route to list or delete pending invitations by email, so Tripwire keeps its own list
(member_invitations, per workspace). An invited teammate joins the workspace on their first sign-in.

One login works for every workspace, so revoking or removing deletes it only when the person has
nothing else here: no other workspace the caller can see, and no other pending invitation. Without
the login, Laminar's invitation can't be used. Known limit: an admin may not see every workspace the
person is in; the owner, who creates every workspace, does.

Settings (AWS only; without them the page says members are managed on the deploy):
    LAMINAR_FRONTEND_URL            Laminar's frontend as this container reaches it
    TRIPWIRE_COGNITO_USER_POOL_ID   the pool teammates' logins are created in

Locally, with TRIPWIRE_DEV_LOGIN (identity.py) and LAMINAR_FRONTEND_URL set but no pool, logins
are only logged, so the page can be tried against a local Laminar.
"""

import logging
import os
import re
from datetime import datetime
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from .db import get_conn
from .identity import Identity, get_identity

log = logging.getLogger("api.members")
router = APIRouter(prefix="/api/members")

LAMINAR_TIMEOUT_SECONDS = 10
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MANAGERS = ("owner", "admin")


# ------------------------------------------------------------------ shapes

class MemberOut(BaseModel):
    id: str
    email: str
    name: str | None
    role: str
    added_at: str | None


class PendingOut(BaseModel):
    email: str
    invited_by: str
    invited_at: datetime


class MembersOut(BaseModel):
    me: str
    my_role: str
    can_manage: bool
    members: list[MemberOut]
    pending: list[PendingOut]


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: str
    email: str


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: str
    role: Literal["admin", "member"]


# ------------------------------------------------------------------ Laminar, as the calling user

class LaminarError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class LaminarAsUser:
    """Laminar's workspace routes, called with the user's own cookies."""

    def __init__(self, base_url, cookie, transport=None):
        self.base = base_url.rstrip("/")
        self.headers = {"cookie": cookie} if cookie else {}
        self.transport = transport

    def _call(self, method, path, **kwargs):
        try:
            with httpx.Client(headers=self.headers, timeout=LAMINAR_TIMEOUT_SECONDS,
                              transport=self.transport) as http:
                response = http.request(method, f"{self.base}{path}", **kwargs)
        except httpx.TransportError as error:
            raise LaminarError(502, f"can't reach Laminar: {error}") from error
        if response.status_code >= 400:
            raise LaminarError(response.status_code, _message(response))
        return response

    def members(self, workspace_id):
        return self._call("GET", f"/api/workspaces/{workspace_id}/users").json()

    def workspaces(self):
        return self._call("GET", "/api/workspaces").json()

    def session_email(self):
        """Whose Laminar session the cookies are, lowercased; None when there's none."""
        user = (self._call("GET", "/api/auth/get-session").json() or {}).get("user") or {}
        return str(user.get("email") or "").lower() or None

    def projects(self, workspace_id):
        return self._call("GET", f"/api/workspaces/{workspace_id}/projects").json()

    def invite(self, workspace_id, email):
        self._call("POST", f"/api/workspaces/{workspace_id}/invite", json={"email": email})

    def remove(self, workspace_id, user_id):
        self._call("DELETE", f"/api/workspaces/{workspace_id}/remove-user", params={"id": user_id})

    def set_role(self, workspace_id, user_id, role):
        self._call("PATCH", f"/api/workspaces/{workspace_id}/update-user-role",
                   json={"userId": user_id, "role": role})


def _message(response):
    try:
        body = response.json()
        if isinstance(body, dict) and body.get("error"):
            return str(body["error"])
    except ValueError:
        pass
    return response.text.strip() or f"HTTP {response.status_code}"


# ------------------------------------------------------------------ Cognito

class Logins:
    """Cognito logins in the deploy's user pool."""

    def __init__(self, user_pool_id, client=None):
        self.pool = user_pool_id
        if client is None:
            import boto3  # only on AWS
            client = boto3.client("cognito-idp")
        self.client = client

    def create(self, email):
        """Creates the login; AWS emails a temporary password. False when it already exists."""
        try:
            self.client.admin_create_user(
                UserPoolId=self.pool, Username=email, DesiredDeliveryMediums=["EMAIL"],
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])
        except self.client.exceptions.UsernameExistsException:
            return False
        return True

    def delete(self, email):
        try:
            self.client.admin_delete_user(UserPoolId=self.pool, Username=email)
        except self.client.exceptions.UserNotFoundException:
            pass


class LoggedLogins:
    """Local development's stand-in for Cognito: says what it would do, does nothing."""

    def create(self, email):
        log.info("local development: would create a Cognito login for %s", email)
        return True

    def delete(self, email):
        log.info("local development: would delete the Cognito login of %s", email)


# ------------------------------------------------------------------ dependencies (tests replace these)

def get_laminar(request: Request):
    url = os.environ.get("LAMINAR_FRONTEND_URL", "").strip()
    return LaminarAsUser(url, request.headers.get("cookie", "")) if url else None


def get_logins():
    pool = os.environ.get("TRIPWIRE_COGNITO_USER_POOL_ID", "").strip()
    if pool:
        return Logins(pool)
    return LoggedLogins() if os.environ.get("TRIPWIRE_DEV_LOGIN", "").strip().lower() in ("1", "true", "yes") else None


def _ready(identity, laminar, logins):
    if identity.auth != "cognito" or laminar is None or logins is None:
        raise HTTPException(404, "Members are managed on the AWS deploy, where everyone logs in with Cognito.")


# ------------------------------------------------------------------ helpers

def _clean_email(value):
    email = value.strip().lower()
    if not EMAIL.match(email):
        raise HTTPException(422, [f'"{value}" isn\'t an email address.'])
    return email


def _members(laminar, workspace_id):
    try:
        rows = laminar.members(workspace_id)
    except LaminarError as error:
        if error.status in (401, 403, 404):
            raise HTTPException(403, "You aren't a member of this workspace.")
        raise HTTPException(502, f"Couldn't load the workspace's members: {error}")
    return [MemberOut(id=str(row["id"]), email=str(row["email"]).lower(), name=row.get("name"),
                      role=row["role"], added_at=row.get("createdAt")) for row in rows]


def _me(members, identity):
    for member in members:
        if member.email == identity.email:
            return member
    raise HTTPException(403, "You aren't a member of this workspace.")


def _manager(laminar, workspace_id, identity):
    members = _members(laminar, workspace_id)
    me = _me(members, identity)
    if me.role not in MANAGERS:
        raise HTTPException(403, "Only owners and admins can change who has access.")
    return members, me


def _members_out(conn, laminar, workspace_id, identity):
    members = _members(laminar, workspace_id)
    me = _me(members, identity)
    joined = [member.email for member in members]
    # Invitations of people who have since joined are done.
    conn.execute("DELETE FROM member_invitations WHERE workspace_id = %s AND email = ANY(%s)",
                 (workspace_id, joined))
    pending = [PendingOut(email=email, invited_by=invited_by, invited_at=invited_at)
               for email, invited_by, invited_at in conn.execute(
                   """SELECT email, invited_by, invited_at FROM member_invitations WHERE workspace_id = %s
                      ORDER BY invited_at""", (workspace_id,)).fetchall()]
    return MembersOut(me=me.email, my_role=me.role, can_manage=me.role in MANAGERS,
                      members=members, pending=pending)


def _delete_login_if_unused(conn, laminar, logins, email, workspace_id):
    """Delete the person's login unless they still have another workspace or invitation here."""
    if conn.execute("SELECT 1 FROM member_invitations WHERE email = %s AND workspace_id <> %s",
                    (email, workspace_id)).fetchone():
        return
    try:
        others = [w for w in laminar.workspaces() if str(w["id"]) != workspace_id]
        for workspace in others:
            if any(str(m["email"]).lower() == email for m in laminar.members(workspace["id"])):
                return
    except LaminarError as error:
        # Keep the login: a login too many is safer than locking someone out of their other workspaces.
        log.warning("couldn't check the person's other workspaces, so their login stays: %s", error)
        return
    logins.delete(email)


def _laminar_failed(doing, error):
    status = 403 if error.status in (401, 403) else 502
    return HTTPException(status, f"Laminar refused to {doing}: {error}")


# ------------------------------------------------------------------ routes

@router.get("", response_model=MembersOut)
def list_members(workspace_id: str = Query(...), conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                 laminar=Depends(get_laminar), logins=Depends(get_logins)):
    _ready(identity, laminar, logins)
    return _members_out(conn, laminar, workspace_id, identity)


@router.post("/invitations", response_model=MembersOut)
def invite(body: InviteIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
           laminar=Depends(get_laminar), logins=Depends(get_logins)):
    _ready(identity, laminar, logins)
    email = _clean_email(body.email)
    members, _ = _manager(laminar, body.workspace_id, identity)
    is_member = any(member.email == email for member in members)
    if not is_member:
        try:
            laminar.invite(body.workspace_id, email)
        except LaminarError as error:
            # Inviting again (say, after a restore lost the login) only needs the login back.
            if "already" not in str(error).lower():
                raise _laminar_failed("invite them", error)
    created = logins.create(email)
    if not is_member:
        conn.execute("""INSERT INTO member_invitations (workspace_id, email, invited_by) VALUES (%s, %s, %s)
                        ON CONFLICT (workspace_id, email) DO NOTHING""", (body.workspace_id, email, identity.email))
    log.info("invited a teammate (%s)", "new login" if created else "login already existed")
    return _members_out(conn, laminar, body.workspace_id, identity)


@router.delete("/invitations/{email}", response_model=MembersOut)
def revoke(email: str, workspace_id: str = Query(...), conn=Depends(get_conn),
           identity: Identity = Depends(get_identity), laminar=Depends(get_laminar), logins=Depends(get_logins)):
    _ready(identity, laminar, logins)
    email = _clean_email(email)
    members, _ = _manager(laminar, workspace_id, identity)
    if any(member.email == email for member in members):
        raise HTTPException(409, f"{email} has already joined. Remove them from the members list instead.")
    conn.execute("DELETE FROM member_invitations WHERE workspace_id = %s AND email = %s", (workspace_id, email))
    _delete_login_if_unused(conn, laminar, logins, email, workspace_id)
    log.info("revoked an invitation")
    return _members_out(conn, laminar, workspace_id, identity)


@router.patch("/{user_id}/role", response_model=MembersOut)
def set_role(user_id: str, body: RoleIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
             laminar=Depends(get_laminar), logins=Depends(get_logins)):
    _ready(identity, laminar, logins)
    _manager(laminar, body.workspace_id, identity)
    try:
        laminar.set_role(body.workspace_id, user_id, body.role)
    except LaminarError as error:
        raise _laminar_failed("change the role", error)
    return _members_out(conn, laminar, body.workspace_id, identity)


@router.delete("/{user_id}", response_model=MembersOut)
def remove(user_id: str, workspace_id: str = Query(...), conn=Depends(get_conn),
           identity: Identity = Depends(get_identity), laminar=Depends(get_laminar), logins=Depends(get_logins)):
    _ready(identity, laminar, logins)
    members, me = _manager(laminar, workspace_id, identity)
    target = next((member for member in members if member.id == user_id), None)
    if target is None:
        raise HTTPException(404, "That person isn't in the workspace.")
    if target.email == me.email:
        raise HTTPException(409, "You can't remove yourself.")
    if target.role == "owner":
        raise HTTPException(409, "The owner can't be removed.")
    if me.role == "admin" and target.role != "member":
        raise HTTPException(403, "Admins can only remove members.")
    try:
        laminar.remove(workspace_id, user_id)
    except LaminarError as error:
        raise _laminar_failed("remove them", error)
    # Without a workspace they'd land on setup; without a login they can't get in at all.
    conn.execute("DELETE FROM member_invitations WHERE workspace_id = %s AND email = %s",
                 (workspace_id, target.email))
    _delete_login_if_unused(conn, laminar, logins, target.email, workspace_id)
    log.info("removed a member")
    return _members_out(conn, laminar, workspace_id, identity)
