"""The Members page: who is in a workspace, and inviting or removing people.

    GET    /api/members?workspace_id=...                 the account owner and the workspace's members
    POST   /api/members                                  invite: a Cognito login and a membership
    PATCH  /api/members/{email}/role                     make someone an admin or a member
    DELETE /api/members/{email}?workspace_id=...         take them out of the workspace

Memberships are Tripwire's own (workspace_members). Inviting creates the person's Cognito login (AWS
emails them a temporary password) and their membership at once; until they first log in the page
says so (logins). One login works for every workspace, so removing someone deletes their login only
when they're in no other workspace. The account owner is in every workspace and can't be removed.

The account owner and the workspace's admins manage members (projects.py); admins can't change or
remove other admins. Everyone else in the workspace sees the list.

Settings (AWS only; without them the page says members are managed on the deploy):
    TRIPWIRE_COGNITO_USER_POOL_ID   the pool logins are created in
Locally, with TRIPWIRE_DEV_LOGIN (identity.py) and no pool, logins are only logged.
"""

import logging
import os
import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from .db import get_conn
from .identity import Identity, get_identity
from .projects import account_owner, require_role, role_in

log = logging.getLogger("api.members")
router = APIRouter(prefix="/api/members")

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ------------------------------------------------------------------ shapes

class MemberOut(BaseModel):
    email: str
    role: str                    # owner | admin | member
    invited_by: str | None
    invited_at: datetime | None
    logged_in: bool              # False: hasn't logged in yet


class MembersOut(BaseModel):
    me: str
    my_role: str
    can_manage: bool
    members: list[MemberOut]     # the account owner first


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    email: str
    role: Literal["admin", "member"] = "member"


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: int
    role: Literal["admin", "member"]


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


def get_logins():
    """Tests replace this."""
    pool = os.environ.get("TRIPWIRE_COGNITO_USER_POOL_ID", "").strip()
    if pool:
        return Logins(pool)
    return LoggedLogins() if os.environ.get("TRIPWIRE_DEV_LOGIN", "").strip().lower() in ("1", "true", "yes") else None


# ------------------------------------------------------------------ helpers

def _ready(identity, logins):
    if identity.auth != "cognito" or logins is None:
        raise HTTPException(404, "Members are managed on the AWS deploy, where everyone logs in with Cognito.")


def _clean_email(value):
    email = value.strip().lower()
    if not EMAIL.match(email):
        raise HTTPException(422, [f'"{value}" isn\'t an email address.'])
    return email


def _members_out(conn, workspace_id, identity):
    my_role = role_in(conn, identity, workspace_id)
    if my_role is None:
        raise HTTPException(404, "No such workspace.")
    logged_in = {email for (email,) in conn.execute("SELECT email FROM logins")}
    owner = account_owner(conn)
    members = [MemberOut(email=owner, role="owner", invited_by=None, invited_at=None,
                         logged_in=owner in logged_in)] if owner else []
    members += [MemberOut(email=email, role=role, invited_by=invited_by, invited_at=invited_at,
                          logged_in=email in logged_in)
                for email, role, invited_by, invited_at in conn.execute(
                    """SELECT email, role, invited_by, invited_at FROM workspace_members
                       WHERE workspace_id = %s ORDER BY role, email""", (workspace_id,))]
    return MembersOut(me=identity.email, my_role=my_role, can_manage=my_role in ("owner", "admin"),
                      members=members)


def _member_role(conn, workspace_id, email):
    row = conn.execute("SELECT role FROM workspace_members WHERE workspace_id = %s AND email = %s",
                       (workspace_id, email)).fetchone()
    if row is None:
        raise HTTPException(404, "That person isn't in the workspace.")
    return row[0]


def _check_can_change(conn, identity, workspace_id, email, doing):
    """The caller may change this person: owner or admin, not themselves, and admins only members."""
    my_role = require_role(conn, identity, workspace_id, doing=doing)
    if email == account_owner(conn):
        raise HTTPException(409, "The account owner is in every workspace and can't be changed.")
    their_role = _member_role(conn, workspace_id, email)
    if email == identity.email:
        raise HTTPException(409, "You can't change yourself.")
    if my_role == "admin" and their_role != "member":
        raise HTTPException(403, "Admins can only change members.")
    return their_role


# ------------------------------------------------------------------ routes

@router.get("", response_model=MembersOut)
def list_members(workspace_id: int = Query(...), conn=Depends(get_conn), identity: Identity = Depends(get_identity),
                 logins=Depends(get_logins)):
    _ready(identity, logins)
    return _members_out(conn, workspace_id, identity)


@router.post("", response_model=MembersOut)
def invite(body: InviteIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
           logins=Depends(get_logins)):
    _ready(identity, logins)
    my_role = require_role(conn, identity, body.workspace_id, doing="invite people")
    email = _clean_email(body.email)
    if my_role == "admin" and body.role != "member":
        raise HTTPException(403, "Admins can only invite members.")
    if email == account_owner(conn):
        raise HTTPException(409, "That's the account owner, who is in every workspace already.")
    if conn.execute("SELECT 1 FROM workspace_members WHERE workspace_id = %s AND email = %s",
                    (body.workspace_id, email)).fetchone():
        raise HTTPException(409, f"{email} is already in this workspace.")
    created = logins.create(email)
    conn.execute("""INSERT INTO workspace_members (workspace_id, email, role, invited_by)
                    VALUES (%s, %s, %s, %s)""", (body.workspace_id, email, body.role, identity.email))
    log.info("invited someone to workspace %s (%s)", body.workspace_id,
             "new login" if created else "login already existed")
    return _members_out(conn, body.workspace_id, identity)


@router.patch("/{email}/role", response_model=MembersOut)
def set_role(email: str, body: RoleIn, conn=Depends(get_conn), identity: Identity = Depends(get_identity),
             logins=Depends(get_logins)):
    _ready(identity, logins)
    email = _clean_email(email)
    _check_can_change(conn, identity, body.workspace_id, email, "change roles")
    if role_in(conn, identity, body.workspace_id) == "admin" and body.role != "member":
        raise HTTPException(403, "Only the account owner can make admins.")
    conn.execute("UPDATE workspace_members SET role = %s WHERE workspace_id = %s AND email = %s",
                 (body.role, body.workspace_id, email))
    return _members_out(conn, body.workspace_id, identity)


@router.delete("/{email}", response_model=MembersOut)
def remove(email: str, workspace_id: int = Query(...), conn=Depends(get_conn),
           identity: Identity = Depends(get_identity), logins=Depends(get_logins)):
    _ready(identity, logins)
    email = _clean_email(email)
    _check_can_change(conn, identity, workspace_id, email, "remove people")
    conn.execute("DELETE FROM workspace_members WHERE workspace_id = %s AND email = %s", (workspace_id, email))
    # One login is for every workspace: it goes only with the last one.
    if not conn.execute("SELECT 1 FROM workspace_members WHERE email = %s", (email,)).fetchone():
        logins.delete(email)
        conn.execute("DELETE FROM logins WHERE email = %s", (email,))
    log.info("removed someone from workspace %s", workspace_id)
    return _members_out(conn, workspace_id, identity)
