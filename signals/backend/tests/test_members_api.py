"""Tests for the Members page's endpoints (tripwire/api/members.py)."""

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from tripwire.api.app import app
from tripwire.api.db import get_conn
from tripwire.api.identity import Identity, get_identity
from tripwire.api.members import get_logins

OWNER = "owner@example.com"


class FakeLogins:
    def __init__(self):
        self.calls = []

    def create(self, email):
        self.calls.append(("create", email))
        return True

    def delete(self, email):
        self.calls.append(("delete", email))


def identity_from_header(request: Request):
    email = request.headers.get("x-test-user", "")
    return Identity("cognito", email) if email else Identity("off", None)


@pytest.fixture
def logins():
    return FakeLogins()


@pytest.fixture
def workspace(conn):
    return conn.execute("SELECT id FROM workspaces").fetchone()[0]


@pytest.fixture
def as_user(conn, logins, monkeypatch):
    monkeypatch.setenv("TRIPWIRE_OWNER_EMAIL", OWNER)
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_identity] = identity_from_header
    app.dependency_overrides[get_logins] = lambda: logins

    def make(email=OWNER):
        return TestClient(app, headers={"x-test-user": email or ""})
    yield make
    app.dependency_overrides.clear()


def add_member(conn, workspace, email, role="member"):
    conn.execute("INSERT INTO workspace_members (workspace_id, email, role, invited_by) VALUES (%s, %s, %s, %s)",
                 (workspace, email, role, OWNER))


def invite(client, workspace, email, role="member"):
    return client.post("/api/members", json={"workspace_id": workspace, "email": email, "role": role})


def people(body):
    return [(m["email"], m["role"], m["logged_in"]) for m in body["members"]]


def test_the_owner_is_listed_first_and_everyone_sees_the_list(as_user, conn, workspace):
    add_member(conn, workspace, "member@example.com")
    conn.execute("INSERT INTO logins (email) VALUES (%s)", (OWNER,))
    body = as_user("member@example.com").get(f"/api/members?workspace_id={workspace}").json()
    assert people(body) == [(OWNER, "owner", True), ("member@example.com", "member", False)]
    assert (body["my_role"], body["can_manage"]) == ("member", False)


def test_people_outside_the_workspace_get_nothing(as_user, workspace):
    assert as_user("stranger@example.com").get(f"/api/members?workspace_id={workspace}").status_code == 404


def test_inviting_creates_the_login_and_the_membership(as_user, logins, workspace):
    body = invite(as_user(), workspace, "  New@Example.com ").json()
    assert logins.calls == [("create", "new@example.com")]
    assert ("new@example.com", "member", False) in people(body)


def test_logging_in_marks_them_as_logged_in(as_user, conn, workspace):
    invite(as_user(), workspace, "new@example.com")
    as_user("new@example.com").get("/api/workspaces")   # the UI loads this on every page
    assert ("new@example.com", "member", True) in people(as_user().get(f"/api/members?workspace_id={workspace}").json())


@pytest.mark.parametrize("email, status", [
    (OWNER, 409),                  # the owner is in every workspace
    ("member@example.com", 409),   # already in
    ("not an email", 422),
])
def test_invites_that_are_refused(as_user, conn, workspace, email, status):
    add_member(conn, workspace, "member@example.com")
    assert invite(as_user(), workspace, email).status_code == status


def test_admins_invite_members_only_and_members_invite_nobody(as_user, conn, workspace):
    add_member(conn, workspace, "admin@example.com", "admin")
    add_member(conn, workspace, "member@example.com")
    assert invite(as_user("admin@example.com"), workspace, "a@example.com").status_code == 200
    assert invite(as_user("admin@example.com"), workspace, "b@example.com", "admin").status_code == 403
    assert invite(as_user("member@example.com"), workspace, "c@example.com").status_code == 403


def test_the_owner_makes_admins_and_admins_cannot(as_user, conn, workspace):
    add_member(conn, workspace, "admin@example.com", "admin")
    add_member(conn, workspace, "member@example.com")
    path = "/api/members/member@example.com/role"
    assert as_user("admin@example.com").patch(path, json={"workspace_id": workspace, "role": "admin"}).status_code == 403
    assert as_user().patch(path, json={"workspace_id": workspace, "role": "admin"}).status_code == 200
    # Now an admin: other admins can't change them back.
    assert as_user("admin@example.com").patch(path, json={"workspace_id": workspace, "role": "member"}).status_code == 403


def test_removing_deletes_the_membership_and_a_login_with_no_other_workspace(as_user, conn, logins, workspace):
    add_member(conn, workspace, "member@example.com")
    body = as_user().delete(f"/api/members/member@example.com?workspace_id={workspace}").json()
    assert "member@example.com" not in [m["email"] for m in body["members"]]
    assert ("delete", "member@example.com") in logins.calls


def test_removing_keeps_the_login_while_another_workspace_has_them(as_user, conn, logins, workspace):
    other = conn.execute("INSERT INTO workspaces (name, created_by) VALUES ('Other', %s) RETURNING id", (OWNER,)).fetchone()[0]
    add_member(conn, workspace, "member@example.com")
    add_member(conn, other, "member@example.com")
    as_user().delete(f"/api/members/member@example.com?workspace_id={workspace}")
    assert ("delete", "member@example.com") not in logins.calls


@pytest.mark.parametrize("caller, target, status", [
    ("admin@example.com", "other-admin@example.com", 403),   # admins can't remove admins
    ("admin@example.com", "admin@example.com", 409),         # nor themselves
    ("member@example.com", "other@example.com", 403),        # members remove nobody
    (OWNER, OWNER, 409),                                     # the owner can't be removed
    (OWNER, "nobody@example.com", 404),
])
def test_removals_that_are_refused(as_user, conn, workspace, caller, target, status):
    add_member(conn, workspace, "admin@example.com", "admin")
    add_member(conn, workspace, "other-admin@example.com", "admin")
    add_member(conn, workspace, "member@example.com")
    add_member(conn, workspace, "other@example.com")
    assert as_user(caller).delete(f"/api/members/{target}?workspace_id={workspace}").status_code == status


def test_members_need_logins(as_user, workspace):
    app.dependency_overrides[get_logins] = lambda: None
    assert as_user().get(f"/api/members?workspace_id={workspace}").status_code == 404
    assert as_user(None).get(f"/api/members?workspace_id={workspace}").status_code == 404
