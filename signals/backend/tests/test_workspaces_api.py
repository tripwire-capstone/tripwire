"""Tests for workspaces and projects (tripwire/api/workspaces.py, projects.py, project_deletion.py)."""

import asyncio

import httpx
import pytest
from fastapi import Request
from mcp.server.mcpserver.exceptions import ToolError
from fastapi.testclient import TestClient

from tests.laminar_fakes import FakeLaminarAdmin
from tripwire import project_deletion
from tripwire.api.app import app
from tripwire.api.db import get_conn
from tripwire.api.identity import Identity, get_identity
from tripwire.api.workspaces import get_laminar_admin
from tripwire.mcp_server.api import TripwireAPI
from tripwire.project_keys import project_key

OWNER = "owner@example.com"


def identity_from_header(request: Request):
    """Each test client says who it is (overrides are global, so one client can't switch the others)."""
    email = request.headers.get("x-test-user", "")
    return Identity("cognito", email) if email else Identity("off", None)


@pytest.fixture
def laminar():
    return FakeLaminarAdmin()


@pytest.fixture
def as_user(conn, laminar, monkeypatch):
    """as_user(email): a client logged in as that person; as_user(None): no login (local)."""
    monkeypatch.setenv("TRIPWIRE_SECRET_KEY", "ab" * 32)
    monkeypatch.setenv("TRIPWIRE_OWNER_EMAIL", OWNER)
    monkeypatch.setenv("LMNR_API_URL", "http://laminar.test:8000")
    monkeypatch.setenv("LMNR_UI_URL", "http://laminar.test:5667")
    # A new install: no workspace, no project.
    conn.execute("DELETE FROM workspaces")

    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_identity] = identity_from_header
    app.dependency_overrides[get_laminar_admin] = lambda: laminar

    def make(email=OWNER):
        return TestClient(app, headers={"x-test-user": email or ""})
    yield make
    app.dependency_overrides.clear()


@pytest.fixture
def owner(as_user):
    return as_user()


def on(project):
    return {"x-tripwire-project": project}


def new_workspace(client, name="Acme", project="support"):
    response = client.post("/api/workspaces", json={"name": name, "project_name": project})
    assert response.status_code == 201, response.text
    return response.json()


def new_project(client, workspace_id, name):
    response = client.post(f"/api/workspaces/{workspace_id}/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["project"]


def add_member(conn, workspace_id, email, role="member"):
    conn.execute("INSERT INTO workspace_members (workspace_id, email, role, invited_by) VALUES (%s, %s, %s, %s)",
                 (workspace_id, email, role, OWNER))


def delete(client, project, name):
    return client.request("DELETE", "/api/project", headers=on(project), json={"confirm_name": name})


# ------------------------------------------------------------------ creating

def test_the_owner_makes_a_workspace_with_its_first_project(owner, conn, laminar):
    made = new_workspace(owner)
    # Laminar: one project and its two keys, made by Tripwire's account
    assert laminar.calls == ["create_project", ("create_key", "tripwire", False), ("create_key", "agent-ingest", True)]
    row = conn.execute("""SELECT id, name, laminar_project_id::text, laminar_api_url, laminar_ui_url, setup_by_email
                          FROM projects""").fetchone()
    assert row[1:] == ("support", made["project"], "http://laminar.test:8000", "http://laminar.test:5667", OWNER)
    full, ingest = laminar.projects[made["project"]]
    assert project_key(conn, row[0], "laminar").value == full
    assert project_key(conn, row[0], "laminar_ingest").value == ingest
    assert owner.get("/api/workspaces").json() == {
        "owner": OWNER, "is_owner": True,
        "workspaces": [{"id": made["workspace_id"], "name": "Acme", "role": "owner",
                        "projects": [{"id": made["project"], "name": "support"}]}]}


def test_only_the_owner_makes_workspaces(as_user, laminar):
    response = as_user("someone@example.com").post("/api/workspaces", json={"name": "X", "project_name": "y"})
    assert response.status_code == 403
    assert laminar.calls == []


def test_without_an_owner_set_the_first_workspace_makes_its_maker_the_owner(as_user, monkeypatch):
    monkeypatch.delenv("TRIPWIRE_OWNER_EMAIL")
    first = as_user("first@example.com")
    new_workspace(first)
    assert first.get("/api/workspaces").json()["owner"] == "first@example.com"
    assert as_user("second@example.com").post("/api/workspaces", json={"name": "B", "project_name": "b"}).status_code == 403


def test_admins_make_projects_and_members_cannot(owner, as_user, conn):
    workspace = new_workspace(owner)["workspace_id"]
    add_member(conn, workspace, "admin@example.com", "admin")
    add_member(conn, workspace, "member@example.com")
    new_project(as_user("admin@example.com"), workspace, "billing")
    assert as_user("member@example.com").post(f"/api/workspaces/{workspace}/projects",
                                              json={"name": "x"}).status_code == 403
    assert as_user("stranger@example.com").post(f"/api/workspaces/{workspace}/projects",
                                                json={"name": "x"}).status_code == 404


def test_names_are_unique_and_checked_before_laminar_is_asked(owner, laminar):
    workspace = new_workspace(owner)["workspace_id"]
    laminar.calls.clear()
    assert owner.post(f"/api/workspaces/{workspace}/projects", json={"name": "support"}).status_code == 409
    assert owner.post("/api/workspaces", json={"name": "Acme", "project_name": "z"}).status_code == 409
    assert owner.post(f"/api/workspaces/{workspace}/projects", json={"name": "  "}).status_code == 422
    assert laminar.calls == []


@pytest.mark.parametrize("failing", ["project", "key"])
def test_a_laminar_failure_leaves_nothing_behind(owner, conn, laminar, failing):
    laminar.fail = failing
    assert owner.post("/api/workspaces", json={"name": "Acme", "project_name": "support"}).status_code == 502
    assert conn.execute("SELECT (SELECT count(*) FROM workspaces), (SELECT count(*) FROM projects)").fetchone() == (0, 0)
    assert laminar.projects == {}   # a project made before the key failed is deleted again


# ------------------------------------------------------------------ seeing

def test_people_see_only_their_workspaces(owner, as_user, conn):
    mine = new_workspace(owner, "Mine", "a")["workspace_id"]
    new_workspace(owner, "Theirs", "b")
    add_member(conn, mine, "kyle@example.com", "admin")
    seen = as_user("kyle@example.com").get("/api/workspaces").json()
    assert seen["is_owner"] is False
    assert [(w["name"], w["role"]) for w in seen["workspaces"]] == [("Mine", "admin")]


def test_a_project_outside_your_workspaces_is_not_found(owner, as_user):
    project = new_workspace(owner)["project"]
    assert as_user("stranger@example.com").get("/api/signals", headers=on(project)).status_code == 404
    assert owner.get("/api/signals", headers=on(project)).status_code == 200


# ------------------------------------------------------------------ renaming

def test_renaming(owner, as_user, conn):
    made = new_workspace(owner)
    add_member(conn, made["workspace_id"], "admin@example.com", "admin")
    admin = as_user("admin@example.com")
    assert admin.patch("/api/project", headers=on(made["project"]), json={"name": "Support bot"}).json()["name"] == "Support bot"
    assert admin.patch(f"/api/workspaces/{made['workspace_id']}", json={"name": "New"}).status_code == 403
    owner.patch(f"/api/workspaces/{made['workspace_id']}", json={"name": "Acme Inc"})
    assert conn.execute("SELECT w.name, p.name FROM workspaces w JOIN projects p ON p.workspace_id = w.id").fetchone() \
        == ("Acme Inc", "Support bot")


# ------------------------------------------------------------------ deleting

def test_deleting_a_project_deletes_its_laminar_project_and_data(owner, conn, laminar):
    made = new_workspace(owner)
    second = new_project(owner, made["workspace_id"], "billing")
    conn.execute("INSERT INTO signals (project_id, name) SELECT id, 'Frustration' FROM projects WHERE name = 'billing'")
    body = delete(owner, second, "billing").json()
    assert body == {"deleted": True, "workspace_deleted": False}
    assert laminar.deleted == [second]
    assert conn.execute("SELECT count(*) FROM signals").fetchone() == (0,)
    assert [p["name"] for p in owner.get("/api/workspaces").json()["workspaces"][0]["projects"]] == ["support"]


def test_deleting_needs_the_projects_name(owner):
    made = new_workspace(owner)
    new_project(owner, made["workspace_id"], "billing")
    assert delete(owner, made["project"], "billing").status_code == 422


def test_admins_delete_projects_but_not_a_workspaces_last(owner, as_user, conn):
    made = new_workspace(owner)
    new_workspace(owner, "Other", "x")
    second = new_project(owner, made["workspace_id"], "billing")
    add_member(conn, made["workspace_id"], "admin@example.com", "admin")
    add_member(conn, made["workspace_id"], "member@example.com")
    assert delete(as_user("member@example.com"), second, "billing").status_code == 403
    assert delete(as_user("admin@example.com"), second, "billing").status_code == 200
    # Now "support" is the workspace's last project: deleting it deletes the workspace, the owner's call.
    assert delete(as_user("admin@example.com"), made["project"], "support").status_code == 403


def test_the_owner_deleting_a_workspaces_last_project_deletes_the_workspace(owner, conn):
    made = new_workspace(owner)
    new_workspace(owner, "Other", "x")
    assert delete(owner, made["project"], "support").json() == {"deleted": True, "workspace_deleted": True}
    assert [w["name"] for w in owner.get("/api/workspaces").json()["workspaces"]] == ["Other"]


def test_the_only_workspaces_last_project_cannot_be_deleted(owner, laminar):
    made = new_workspace(owner)
    response = delete(owner, made["project"], "support")
    assert response.status_code == 409
    assert laminar.deleted == []


def test_a_delete_laminar_stops_is_finished_later(owner, conn, laminar):
    made = new_workspace(owner)
    second = new_project(owner, made["workspace_id"], "billing")
    laminar.fail = "delete"
    assert delete(owner, second, "billing").json() == {"deleted": False, "workspace_deleted": False}
    # Hidden at once, and its workers skip it, while the row waits for Laminar.
    assert [p["name"] for p in owner.get("/api/workspaces").json()["workspaces"][0]["projects"]] == ["support"]
    assert owner.get("/api/signals", headers=on(second)).status_code == 404
    assert conn.execute("SELECT count(*) FROM projects WHERE deleting_since IS NOT NULL").fetchone() == (1,)

    project_deletion.finish_pending(conn, laminar)          # Laminar still failing: kept
    assert conn.execute("SELECT count(*) FROM projects").fetchone() == (2,)
    laminar.fail = None
    project_deletion.finish_pending(conn, laminar)          # the poller's next loop
    assert conn.execute("SELECT count(*) FROM projects").fetchone() == (1,)
    assert laminar.deleted == [second]


def test_deleting_a_project_with_clustering_costs_deletes_them(owner, conn, laminar):
    # llm_usage once linked to projects without cascading, so this was a 500 (Dec 3 2026)
    made = new_workspace(owner)
    second = new_project(owner, made["workspace_id"], "billing")
    conn.execute("""INSERT INTO signals (project_id, name) SELECT id, 'Frustration' FROM projects WHERE name = 'billing'""")
    conn.execute("""INSERT INTO llm_usage (project_id, signal_id, kind, model)
                    SELECT project_id, id, 'embedding', 'text-embedding-3-small' FROM signals""")
    assert delete(owner, second, "billing").json() == {"deleted": True, "workspace_deleted": False}
    assert conn.execute("SELECT count(*) FROM llm_usage").fetchone() == (0,)


def test_a_deletion_that_fails_doesnt_stop_the_others(owner, conn, laminar):
    made = new_workspace(owner)
    blocked = new_project(owner, made["workspace_id"], "blocked")
    other = new_project(owner, made["workspace_id"], "other")
    # A table whose link doesn't cascade, the way llm_usage's didn't: deleting "blocked" fails
    conn.execute("CREATE TABLE stuck (project_id bigint NOT NULL REFERENCES projects (id))")
    conn.execute("INSERT INTO stuck SELECT id FROM projects WHERE name = 'blocked'")
    conn.execute("UPDATE projects SET deleting_since = now() WHERE name IN ('blocked', 'other')")

    project_deletion.finish_pending(conn, laminar)   # the poller's loop: no exception
    assert [name for (name,) in conn.execute("SELECT name FROM projects ORDER BY name")] == ["blocked", "support"]
    assert sorted(laminar.deleted) == sorted([blocked, other])


def test_a_failed_deletion_on_the_pollers_kind_of_connection_keeps_the_rest_of_the_poll(owner, conn, laminar,
                                                                                         monkeypatch):
    # The poller's connection isn't autocommit: the poll is one transaction, committed at the end. A
    # failure before finish's own savepoint (here in place of its first SELECT) must not abort it.
    made = new_workspace(owner)
    new_project(owner, made["workspace_id"], "blocked")
    other = new_project(owner, made["workspace_id"], "other")
    conn.execute("UPDATE projects SET deleting_since = now() WHERE name IN ('blocked', 'other')")
    conn.execute("CREATE TABLE poll_writes (note text)")
    (blocked_row_id,) = conn.execute("SELECT id FROM projects WHERE name = 'blocked'").fetchone()
    real_finish = project_deletion.finish

    def finish(conn, project_id, laminar):
        if project_id == blocked_row_id:
            conn.execute("SELECT 1 / 0")
        return real_finish(conn, project_id, laminar)
    monkeypatch.setattr(project_deletion, "finish", finish)
    monkeypatch.setattr(project_deletion, "_failures_logged", set())

    conn.autocommit = False
    try:
        conn.execute("INSERT INTO poll_writes VALUES ('written by the poll')")   # like poll_all's writes
        project_deletion.finish_pending(conn, laminar)
        conn.commit()
    finally:
        conn.rollback()
        conn.autocommit = True
    assert conn.execute("SELECT note FROM poll_writes").fetchall() == [("written by the poll",)]
    assert [name for (name,) in conn.execute("SELECT name FROM projects ORDER BY name")] == ["blocked", "support"]
    assert laminar.deleted == [other]


def test_a_stuck_deletion_logs_its_traceback_once_then_one_line(owner, conn, laminar, monkeypatch, caplog):
    made = new_workspace(owner)
    new_project(owner, made["workspace_id"], "blocked")
    conn.execute("CREATE TABLE stuck (project_id bigint NOT NULL REFERENCES projects (id))")
    conn.execute("INSERT INTO stuck SELECT id FROM projects WHERE name = 'blocked'")
    conn.execute("UPDATE projects SET deleting_since = now() WHERE name = 'blocked'")
    monkeypatch.setattr(project_deletion, "_failures_logged", set())

    with caplog.at_level("ERROR", logger="project_deletion"):
        for _ in range(3):
            project_deletion.finish_pending(conn, laminar)
    assert [record.exc_info is not None for record in caplog.records] == [True, False, False]
    assert "still couldn't finish deleting it" in caplog.records[1].getMessage()

    conn.execute("DELETE FROM stuck")
    project_deletion.finish_pending(conn, laminar)
    assert conn.execute("SELECT count(*) FROM projects WHERE name = 'blocked'").fetchone() == (0,)
    assert project_deletion._failures_logged == set()


def test_every_link_down_from_projects_cascades(conn):
    # project_deletion.py deletes a project's row and relies on every table under it following. A
    # new table linked without ON DELETE CASCADE (or SET NULL) would make projects undeletable again.
    links = conn.execute("""
        SELECT parent.relname, child.relname, c.conname, c.confdeltype
        FROM pg_constraint c
        JOIN pg_class parent ON parent.oid = c.confrelid
        JOIN pg_class child ON child.oid = c.conrelid
        WHERE c.contype = 'f' AND child.relnamespace = current_schema()::regnamespace""").fetchall()
    under, todo, wrong = {"projects"}, ["projects"], []
    while todo:
        parent = todo.pop()
        for link_parent, child, name, on_delete in links:
            if link_parent != parent:
                continue
            if on_delete not in ("c", "n"):   # cascade, set null
                wrong.append(f"{child}.{name}")
            elif on_delete == "c" and child not in under:
                under.add(child)
                todo.append(child)
    assert wrong == []


# ------------------------------------------------------------------ no login (local)

def test_without_a_login_everything_is_allowed(as_user):
    local = as_user(None)
    made = new_workspace(local)
    assert local.get("/api/workspaces").json()["workspaces"][0]["role"] == "owner"
    assert local.get("/api/signals", headers=on(made["project"])).status_code == 200


# ------------------------------------------------------------------ links to Laminar (development only)

def test_the_deploy_turns_links_to_laminar_off(owner, monkeypatch):
    project = new_workspace(owner)["project"]
    assert owner.get("/api/settings", headers=on(project)).json()["laminar"]["project_url"].endswith("/traces")
    monkeypatch.setenv("TRIPWIRE_LAMINAR_LINKS", "false")
    assert owner.get("/api/settings", headers=on(project)).json()["laminar"]["project_url"] is None
    assert owner.get("/api/setup/agent", headers=on(project)).json()["laminar_project_url"] is None


# ------------------------------------------------------------------ the MCP server (in-process, as the person)

def test_the_mcp_server_sees_only_the_logged_in_persons_projects(owner, conn):
    mine = new_workspace(owner, "Mine", "support")
    theirs = new_workspace(owner, "Theirs", "billing")
    add_member(conn, mine["workspace_id"], "kyle@example.com")
    # The real identity check, as the MCP server's own calls meet it (no load balancer locally)
    del app.dependency_overrides[get_identity]
    api = TripwireAPI("http://tripwire", httpx.ASGITransport(app=app))

    assert asyncio.run(api.projects("kyle@example.com")) == [
        {"id": mine["project"], "name": "support", "workspace": "Mine"}]
    with pytest.raises(ToolError, match="No project found."):
        asyncio.run(api.problem_clusters(7, theirs["project"], "kyle@example.com"))
    # Without a project, his only one is used
    assert asyncio.run(api.problem_clusters(7, None, "kyle@example.com")) == []
    assert asyncio.run(api.projects("stranger@example.com")) == []
    # MCP login off (local only): everything
    assert {p["name"] for p in asyncio.run(api.projects(None))} == {"support", "billing"}
