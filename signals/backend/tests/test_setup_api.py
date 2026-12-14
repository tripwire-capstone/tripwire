"""Tests for setup (tripwire/api/setup.py) and picking a request's project (tripwire/api/projects.py).

Connecting with two pasted keys is the no-login path (local development); with a login, projects
are made on the workspace routes (test_workspaces_api.py)."""

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from tests.laminar_fakes import FakeLaminarAdmin
from tripwire.api.app import app
from tripwire.api.db import get_conn
from tripwire.api.identity import Identity, get_identity
from tripwire.api.settings import CheckUnavailable, KeyRejected, get_key_checks
from tripwire.api.workspaces import get_laminar_admin

SECRET = "ab" * 32
FIRST = "42fc1e36-6c0e-4a69-9850-b0e849bb4656"
SECOND = "9d0b3b1e-2b0a-4c43-8f3c-6f1d5c0e7a11"
FULL_KEY = "full-laminar-key-0000000000"
INGEST_KEY = "ingest-laminar-key-111111111"


class FakeChecks:
    """Laminar's key check: which project a key belongs to."""

    def __init__(self):
        self.error = None
        self.project = FIRST
        self.asked = []

    def laminar(self, api_url, api_key):
        self.asked.append((api_url, api_key))
        if self.error:
            raise self.error
        return self.project


def identity_from_header(request: Request):
    """Each test client says who it is (overrides are global, so one client can't switch the others)."""
    email = request.headers.get("x-test-user", "")
    return Identity("cognito", email) if email else Identity("off", None)


@pytest.fixture
def env(conn, monkeypatch):
    """A new install: no workspace or project, and the deploy's Laminar address in its settings."""
    conn.execute("DELETE FROM workspaces")
    monkeypatch.setenv("TRIPWIRE_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("TRIPWIRE_SECRET_KEY", SECRET)
    monkeypatch.setenv("LMNR_API_URL", "http://laminar.test:8000")
    monkeypatch.setenv("LMNR_UI_URL", "http://laminar.test:5667")
    for name in ("TRIPWIRE_PUBLIC_URL", "TRIPWIRE_AGENT_HTTP_PORT", "TRIPWIRE_AGENT_GRPC_PORT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def checks():
    return FakeChecks()


@pytest.fixture
def laminar():
    return FakeLaminarAdmin()


@pytest.fixture
def as_user(conn, env, checks, laminar):
    """as_user(None): no login, local development; as_user(email): a logged-in person."""
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_key_checks] = lambda: checks
    app.dependency_overrides[get_identity] = identity_from_header
    app.dependency_overrides[get_laminar_admin] = lambda: laminar

    def make(email=None):
        return TestClient(app, headers={"x-test-user": email or ""})
    yield make
    app.dependency_overrides.clear()


@pytest.fixture
def client(as_user):
    """No login: the path that connects projects with pasted keys."""
    return as_user()


def setup_body(**changes):
    return {"laminar_api_key": FULL_KEY, "ingest_api_key": INGEST_KEY, **changes}


def on(project):
    return {"x-tripwire-project": project}


def connect(client, checks, project, key=FULL_KEY):
    checks.project = project
    return client.post("/api/setup", json=setup_body(laminar_api_key=key))


# ------------------------------------------------------------------ first-time setup

def test_a_new_install_is_not_connected(client):
    assert client.get("/api/setup").json() == {"connected": False, "owner": "owner@example.com", "projects": []}


def test_setup_saves_the_project_and_both_keys(client, conn, checks):
    body = connect(client, checks, FIRST).json()
    assert checks.asked == [("http://laminar.test:8000", FULL_KEY)]  # the full key is checked, not the ingest one
    assert body == {"connected": True, "owner": "owner@example.com", "projects": [FIRST],
                    "laminar_project_id": FIRST}
    # In a "Default" workspace: without a login, nobody names one.
    assert conn.execute("SELECT w.name FROM projects p JOIN workspaces w ON w.id = p.workspace_id").fetchone() == ("Default",)
    assert conn.execute("SELECT name FROM projects").fetchone() == (f"project-{FIRST[:8]}",)
    stored = conn.execute("SELECT laminar_api_key_encrypted, laminar_ingest_key_encrypted FROM projects").fetchone()
    assert all(value is not None and FULL_KEY.encode() not in bytes(value) for value in stored)


def test_the_agent_prompt_values_are_the_projects(client, checks):
    connect(client, checks, FIRST)
    agent = client.get("/api/setup/agent", headers=on(FIRST)).json()
    assert agent == {"tripwire_url": "http://testserver", "http_port": None, "grpc_port": None,
                     "ingest_key": INGEST_KEY, "ingest_key_hint": "inge...1111"}
    assert FULL_KEY not in str(agent)
    assert not any("laminar" in name for name in agent)


def test_keys_in_the_environment_never_connect_a_project(client, conn, monkeypatch):
    monkeypatch.setenv("LMNR_PROJECT_API_KEY", "env-key-0000000000")
    conn.execute("INSERT INTO workspaces (name, created_by) VALUES ('Old', 'o')")
    conn.execute("""INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url, laminar_project_id)
                    SELECT id, 'old', 'http://laminar.test:8000', 'http://laminar.test:5667', %s FROM workspaces""",
                 (FIRST,))
    assert client.get("/api/setup").json()["projects"] == []


def test_a_project_whose_key_was_removed_is_connected_again_in_its_own_row(client, conn, checks):
    connect(client, checks, FIRST)
    conn.execute("UPDATE projects SET laminar_api_key_encrypted = NULL, laminar_api_key_hint = NULL")
    assert connect(client, checks, FIRST).status_code == 200
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 1


# ------------------------------------------------------------------ more projects

def test_a_second_project_gets_its_own_row_and_keys(client, conn, checks):
    connect(client, checks, FIRST)
    body = connect(client, checks, SECOND, key="second-laminar-key-22222222").json()
    assert body["projects"] == [FIRST, SECOND] and body["laminar_project_id"] == SECOND
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 2
    assert client.get("/api/setup/agent", headers=on(SECOND)).status_code == 200


def test_a_project_is_connected_only_once(client, checks):
    connect(client, checks, FIRST)
    again = connect(client, checks, FIRST)
    assert again.status_code == 409 and "already connected" in again.json()["detail"]


def test_with_a_login_pasted_keys_connect_nothing(as_user, checks):
    response = connect(as_user("owner@example.com"), checks, FIRST)
    assert response.status_code == 409
    assert checks.asked == []


# ------------------------------------------------------------------ which project a request is about

def test_pages_use_the_project_in_the_header(client, conn, checks):
    connect(client, checks, FIRST)
    connect(client, checks, SECOND, key="second-laminar-key-22222222")
    second = conn.execute("SELECT id FROM projects WHERE laminar_project_id = %s", (SECOND,)).fetchone()[0]
    signal = conn.execute("INSERT INTO signals (project_id, name) VALUES (%s, 'Only in the second') RETURNING id",
                          (second,)).fetchone()[0]
    conn.execute("""INSERT INTO signal_versions (signal_id, version_number, instruction, output_schema, model)
                    VALUES (%s, 1, 'Flag frustrated users.', '[]', 'gpt-6-luna')""", (signal,))
    assert [s["name"] for s in client.get("/api/signals", headers=on(SECOND)).json()] == ["Only in the second"]
    assert client.get("/api/signals", headers=on(FIRST)).json() == []


def test_another_projects_signal_is_not_found(client, conn, checks):
    connect(client, checks, FIRST)
    connect(client, checks, SECOND, key="second-laminar-key-22222222")
    second = conn.execute("SELECT id FROM projects WHERE laminar_project_id = %s", (SECOND,)).fetchone()[0]
    signal = conn.execute("INSERT INTO signals (project_id, name) VALUES (%s, 'Theirs') RETURNING id",
                          (second,)).fetchone()[0]
    assert client.get(f"/api/signals/{signal}", headers=on(FIRST)).status_code == 404
    assert client.patch(f"/api/signals/{signal}", headers=on(FIRST), json={"active": True}).status_code == 404


def test_without_a_header_several_projects_need_one(client, checks):
    connect(client, checks, FIRST)
    connect(client, checks, SECOND, key="second-laminar-key-22222222")
    assert client.get("/api/signals").status_code == 400


def test_an_unconnected_project_is_not_found(client, checks):
    connect(client, checks, FIRST)
    assert client.get("/api/signals", headers=on(SECOND)).status_code == 404


def test_a_bad_project_header_is_refused(client):
    assert client.get("/api/signals", headers=on("not-a-uuid")).status_code == 422


# ------------------------------------------------------------------ bad input, Laminar down

@pytest.mark.parametrize("changes, problem", [
    ({"ingest_api_key": FULL_KEY}, "separate"),
    ({"laminar_api_key": "has space"}, "spaces"),
])
def test_bad_input_saves_nothing(client, checks, changes, problem):
    response = client.post("/api/setup", json=setup_body(**changes))
    assert response.status_code == 422
    assert problem in str(response.json()["detail"])
    assert checks.asked == []
    assert client.get("/api/setup").json()["connected"] is False


def test_a_refused_key_saves_nothing(client, checks):
    checks.error = KeyRejected("Laminar rejected this key.")
    assert client.post("/api/setup", json=setup_body()).status_code == 422
    assert client.get("/api/setup").json()["connected"] is False


def test_laminar_down_saves_nothing(client, checks):
    checks.error = CheckUnavailable("timed out")
    assert client.post("/api/setup", json=setup_body()).status_code == 502
    assert client.get("/api/setup").json()["connected"] is False


# ------------------------------------------------------------------ the agent prompt

@pytest.mark.parametrize("public, expected", [
    ("https://tripwire.example.com/tripwire/", "https://tripwire.example.com"),
    ("http://localhost:5174", "http://localhost"),
])
def test_agents_send_traces_to_tripwires_own_host(client, checks, monkeypatch, public, expected):
    connect(client, checks, FIRST)
    monkeypatch.setenv("TRIPWIRE_PUBLIC_URL", public)
    agent = client.get("/api/setup/agent", headers=on(FIRST)).json()
    assert agent["tripwire_url"] == expected
    assert "laminar.test" not in agent["tripwire_url"]


def test_ports_are_listed_only_when_the_deploy_sets_them(client, checks, monkeypatch):
    connect(client, checks, FIRST)
    monkeypatch.setenv("TRIPWIRE_AGENT_HTTP_PORT", "8000")
    monkeypatch.setenv("TRIPWIRE_AGENT_GRPC_PORT", "nope")
    agent = client.get("/api/setup/agent", headers=on(FIRST)).json()
    assert (agent["http_port"], agent["grpc_port"]) == (8000, None)


def test_no_laminar_address_means_no_project_not_laminar_cloud(client, checks, monkeypatch):
    monkeypatch.delenv("LMNR_API_URL")
    r = client.post("/api/setup", json=setup_body())
    assert r.status_code == 503
    assert "LMNR_API_URL" in r.json()["detail"]
    assert checks.asked == []


def test_a_new_agent_key_needs_setup_first(as_user, conn, env):
    # Locally with no login, the only project is used without a header; a new install has none.
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_identity] = lambda: Identity("off", None)
    response = TestClient(app).put("/api/setup/agent-key", json={"ingest_api_key": INGEST_KEY})
    app.dependency_overrides.clear()
    assert response.status_code == 404 and "set one up first" in response.json()["detail"]


def test_a_new_agent_key_replaces_the_old_one(client, checks):
    connect(client, checks, FIRST)
    body = client.put("/api/setup/agent-key", headers=on(FIRST),
                      json={"ingest_api_key": "new-ingest-key-22222222"}).json()
    assert body["ingest_key"] == "new-ingest-key-22222222"
    assert body["ingest_key_hint"] == "new-...2222"


def test_the_owner_and_admins_make_a_new_agent_key_through_tripwires_laminar_account(as_user, conn, laminar):
    owner = as_user("owner@example.com")
    made = owner.post("/api/workspaces", json={"name": "Acme", "project_name": "support"}).json()
    workspace, project = made["workspace_id"], made["project"]
    conn.execute("""INSERT INTO workspace_members (workspace_id, email, role, invited_by)
                    VALUES (%s, 'member@example.com', 'member', 'owner@example.com')""", (workspace,))
    body = owner.post("/api/setup/agent-key", headers=on(project)).json()
    assert body["ingest_key"] == laminar.projects[project][-1]       # the newest key Laminar made
    assert as_user("member@example.com").post("/api/setup/agent-key", headers=on(project)).status_code == 403
    assert owner.put("/api/setup/agent-key", headers=on(project),
                     json={"ingest_api_key": "pasted-key-0000000000"}).status_code == 409   # no pasting with a login

