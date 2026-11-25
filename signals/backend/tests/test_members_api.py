"""Tests for the Members page's endpoints (tripwire/api/members.py)."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from tripwire.api.app import app
from tripwire.api.db import get_conn
from tripwire.api.identity import Identity, get_identity
from tripwire.api.members import LaminarAsUser, LaminarError, get_laminar, get_logins

WS = "11111111-1111-1111-1111-111111111111"


class FakeLaminar:
    """A workspace as Laminar's routes describe it."""

    def __init__(self):
        self.users = [
            {"id": "u-owner", "email": "owner@example.com", "name": "Owner", "role": "owner", "createdAt": "2026-11-01"},
            {"id": "u-admin", "email": "admin@example.com", "name": "Admin", "role": "admin", "createdAt": "2026-11-02"},
            {"id": "u-member", "email": "member@example.com", "name": "Member", "role": "member", "createdAt": "2026-11-03"},
        ]
        self.calls = []
        self.invite_error = None
        self.other_workspaces = {}   # workspace id -> its users, for the one-login-many-workspaces rule

    def members(self, workspace_id):
        if workspace_id in self.other_workspaces:
            return self.other_workspaces[workspace_id]
        if workspace_id != WS:
            raise LaminarError(403, "Forbidden")
        return self.users

    def workspaces(self):
        return [{"id": WS}] + [{"id": workspace_id} for workspace_id in self.other_workspaces]

    def invite(self, workspace_id, email):
        self.calls.append(("invite", email))
        if self.invite_error:
            raise self.invite_error

    def remove(self, workspace_id, user_id):
        self.calls.append(("remove", user_id))
        self.users = [user for user in self.users if user["id"] != user_id]

    def set_role(self, workspace_id, user_id, role):
        self.calls.append(("role", user_id, role))


class FakeLogins:
    def __init__(self):
        self.existing = {"owner@example.com", "admin@example.com", "member@example.com"}
        self.calls = []

    def create(self, email):
        self.calls.append(("create", email))
        new = email not in self.existing
        self.existing.add(email)
        return new

    def delete(self, email):
        self.calls.append(("delete", email))
        self.existing.discard(email)


@pytest.fixture
def laminar():
    return FakeLaminar()


@pytest.fixture
def logins():
    return FakeLogins()


@pytest.fixture
def as_user(conn, laminar, logins):
    """A client for one logged-in user: as_user("admin@example.com")."""
    def make(email="owner@example.com"):
        app.dependency_overrides[get_conn] = lambda: conn
        app.dependency_overrides[get_identity] = lambda: Identity("cognito", email)
        app.dependency_overrides[get_laminar] = lambda: laminar
        app.dependency_overrides[get_logins] = lambda: logins
        return TestClient(app)
    yield make
    app.dependency_overrides.clear()


def invite(client, email):
    return client.post("/api/members/invitations", json={"workspace_id": WS, "email": email})


def test_members_lists_roles_and_who_can_manage(as_user):
    body = as_user("member@example.com").get(f"/api/members?workspace_id={WS}").json()
    assert [m["email"] for m in body["members"]] == ["owner@example.com", "admin@example.com", "member@example.com"]
    assert (body["me"], body["my_role"], body["can_manage"]) == ("member@example.com", "member", False)
    assert body["pending"] == []


def test_someone_outside_the_workspace_sees_nothing(as_user):
    assert as_user("stranger@example.com").get(f"/api/members?workspace_id={WS}").status_code == 403
    assert as_user().get("/api/members?workspace_id=other").status_code == 403


def test_members_are_aws_only(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_identity] = lambda: Identity("off", None)
    app.dependency_overrides[get_laminar] = lambda: None
    app.dependency_overrides[get_logins] = lambda: None
    try:
        assert TestClient(app).get(f"/api/members?workspace_id={WS}").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_invite_creates_the_invitation_and_the_login(as_user, laminar, logins):
    body = invite(as_user("admin@example.com"), "  New@Example.com ").json()
    assert laminar.calls == [("invite", "new@example.com")]
    assert logins.calls == [("create", "new@example.com")]
    assert [(p["email"], p["invited_by"]) for p in body["pending"]] == [("new@example.com", "admin@example.com")]


def test_members_cant_invite(as_user, laminar, logins):
    response = invite(as_user("member@example.com"), "new@example.com")
    assert response.status_code == 403
    assert laminar.calls == [] and logins.calls == []


def test_inviting_again_after_a_lost_login_only_restores_the_login(as_user, laminar, logins):
    laminar.invite_error = LaminarError(500, "An invitation for this email is already pending.")
    assert invite(as_user(), "new@example.com").status_code == 200
    assert logins.calls == [("create", "new@example.com")]


def test_a_current_member_gets_their_login_back_without_an_invitation(as_user, laminar, logins):
    body = invite(as_user(), "member@example.com").json()
    assert laminar.calls == []
    assert logins.calls == [("create", "member@example.com")]
    assert body["pending"] == []


def test_a_laminar_failure_creates_no_login(as_user, laminar, logins):
    laminar.invite_error = LaminarError(500, "database down")
    assert invite(as_user(), "new@example.com").status_code == 502
    assert logins.calls == []


def test_a_bad_email_is_refused(as_user, laminar):
    assert invite(as_user(), "nope").status_code == 422
    assert laminar.calls == []


def test_revoke_deletes_the_login_and_the_pending_row(as_user, logins):
    client = as_user()
    invite(client, "new@example.com")
    body = client.delete(f"/api/members/invitations/new@example.com?workspace_id={WS}").json()
    assert ("delete", "new@example.com") in logins.calls
    assert body["pending"] == []


def test_revoke_refuses_someone_who_joined(as_user):
    response = as_user().delete(f"/api/members/invitations/member@example.com?workspace_id={WS}")
    assert response.status_code == 409


def test_a_pending_invitation_disappears_once_they_join(as_user, laminar):
    client = as_user()
    invite(client, "new@example.com")
    laminar.users.append({"id": "u-new", "email": "new@example.com", "name": None, "role": "member", "createdAt": None})
    assert client.get(f"/api/members?workspace_id={WS}").json()["pending"] == []


def test_remove_takes_them_out_and_deletes_the_login(as_user, laminar, logins):
    body = as_user().delete(f"/api/members/u-member?workspace_id={WS}").json()
    assert laminar.calls == [("remove", "u-member")]
    assert logins.calls == [("delete", "member@example.com")]
    assert "member@example.com" not in [m["email"] for m in body["members"]]


@pytest.mark.parametrize("caller, target, status", [
    ("owner@example.com", "u-owner", 409),     # yourself
    ("admin@example.com", "u-owner", 409),     # the owner
    ("admin@example.com", "u-admin", 409),     # yourself, as an admin
    ("member@example.com", "u-admin", 403),    # members can't remove anyone
    ("owner@example.com", "u-nobody", 404),
])
def test_remove_refuses(as_user, laminar, logins, caller, target, status):
    assert as_user(caller).delete(f"/api/members/{target}?workspace_id={WS}").status_code == status
    assert laminar.calls == [] and logins.calls == []


def test_admins_can_only_remove_members(as_user, laminar):
    laminar.users.append({"id": "u-admin2", "email": "admin2@example.com", "name": None, "role": "admin", "createdAt": None})
    assert as_user("admin@example.com").delete(f"/api/members/u-admin2?workspace_id={WS}").status_code == 403


def test_set_role_goes_through_laminar(as_user, laminar):
    response = as_user().patch("/api/members/u-member/role", json={"workspace_id": WS, "role": "admin"})
    assert response.status_code == 200
    assert laminar.calls == [("role", "u-member", "admin")]


# ------------------------------------------------------------------ LaminarAsUser

def test_laminar_calls_forward_the_users_cookies():
    seen = []

    def answer(request):
        seen.append((request.method, request.url.path, request.url.query.decode(), request.headers.get("cookie"),
                     request.content.decode()))
        if request.url.path.endswith("/invite"):
            return httpx.Response(500, json={"error": "already a member"})
        return httpx.Response(200, json=[])

    laminar = LaminarAsUser("http://frontend:5667/", "session=abc", transport=httpx.MockTransport(answer))
    assert laminar.members(WS) == []
    laminar.remove(WS, "u-1")
    with pytest.raises(LaminarError, match="already a member") as error:
        laminar.invite(WS, "x@example.com")
    assert error.value.status == 500
    assert seen[0] == ("GET", f"/api/workspaces/{WS}/users", "", "session=abc", "")
    assert seen[1][:3] == ("DELETE", f"/api/workspaces/{WS}/remove-user", "id=u-1")
    assert json.loads(seen[2][4]) == {"email": "x@example.com"}


OTHER_WS = "22222222-2222-2222-2222-222222222222"


def test_removing_someone_who_is_in_another_workspace_keeps_their_login(as_user, laminar, logins):
    laminar.other_workspaces[OTHER_WS] = [{"id": "u-member-2", "email": "member@example.com",
                                          "name": "Member", "role": "member", "createdAt": "2026-11-03"}]
    as_user().delete(f"/api/members/u-member?workspace_id={WS}")
    assert laminar.calls == [("remove", "u-member")]
    assert ("delete", "member@example.com") not in logins.calls


def test_revoking_keeps_the_login_while_another_workspace_still_invites_them(as_user, conn, logins):
    client = as_user()
    invite(client, "new@example.com")
    conn.execute("""INSERT INTO member_invitations (workspace_id, email, invited_by)
                    VALUES (%s, 'new@example.com', 'owner@example.com')""", (OTHER_WS,))
    client.delete(f"/api/members/invitations/new@example.com?workspace_id={WS}")
    assert ("delete", "new@example.com") not in logins.calls


def test_pending_invitations_belong_to_their_workspace(as_user, conn):
    conn.execute("""INSERT INTO member_invitations (workspace_id, email, invited_by)
                    VALUES (%s, 'elsewhere@example.com', 'owner@example.com')""", (OTHER_WS,))
    body = as_user().get(f"/api/members?workspace_id={WS}").json()
    assert body["pending"] == []
