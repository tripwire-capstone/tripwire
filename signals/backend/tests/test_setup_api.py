"""Tests for connecting projects (tripwire/api/setup.py) and picking a request's project
(tripwire/api/projects.py)."""

import pytest
from fastapi.testclient import TestClient

from tripwire.api.app import app
from tripwire.api.db import get_conn
from tripwire.api.identity import Identity, get_identity
from tripwire.api.members import get_laminar
from tripwire.api.projects import Access, get_access
from tripwire.api.settings import CheckUnavailable, KeyRejected, get_key_checks

SECRET = "ab" * 32
FIRST = "42fc1e36-6c0e-4a69-9850-b0e849bb4656"
SECOND = "9d0b3b1e-2b0a-4c43-8f3c-6f1d5c0e7a11"
ELSEWHERE = "5c1f0a2e-7d44-4e8b-9a61-0e3b2d4c5f66"   # in a workspace the user isn't in
WS = "11111111-1111-1111-1111-111111111111"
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


class FakeLaminar:
    """Laminar as the user sees it: one workspace with two projects."""

    def __init__(self, session_email):
        self.roles = {"owner@example.com": "owner", "admin@example.com": "admin", "member@example.com": "member"}
        self.email = session_email

    def session_email(self):
        return self.email

    def workspaces(self):
        return [{"id": WS, "name": "Acme"}]

    def projects(self, workspace_id):
        return [{"id": FIRST, "name": "support-agent"}, {"id": SECOND, "name": "billing-agent"}]

    def members(self, workspace_id):
        return [{"id": f"u-{role}", "email": email, "role": role} for email, role in self.roles.items()]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_SECRET_KEY", SECRET)
    for name in ("LMNR_PROJECT_API_KEY", "LMNR_INGEST_API_KEY", "LMNR_PROJECT_ID", "LAMINAR_AGENT_BASE_URL",
                 "LAMINAR_AGENT_HTTP_PORT", "LAMINAR_AGENT_GRPC_PORT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def checks():
    return FakeChecks()


@pytest.fixture
def as_user(conn, env, checks):
    """A client for one logged-in user: as_user("admin@example.com")."""
    def make(email="owner@example.com", laminar_session=None):
        app.dependency_overrides[get_conn] = lambda: conn
        app.dependency_overrides[get_key_checks] = lambda: checks
        app.dependency_overrides[get_identity] = lambda: Identity("cognito", email)
        app.dependency_overrides[get_laminar] = lambda: FakeLaminar(laminar_session or email)
        access = Access()
        app.dependency_overrides[get_access] = lambda: access
        return TestClient(app)
    yield make
    app.dependency_overrides.clear()


@pytest.fixture
def client(as_user):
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
    assert client.get("/api/setup").json() == {"connected": False, "setup_by": None, "projects": []}


def test_setup_saves_the_project_and_both_keys(client, conn, checks):
    body = connect(client, checks, FIRST).json()
    assert checks.asked == [("http://laminar.test:8000", FULL_KEY)]  # the full key is checked, not the ingest one
    assert body == {"connected": True, "setup_by": "owner@example.com", "projects": [FIRST],
                    "laminar_project_id": FIRST}
    stored = conn.execute("SELECT laminar_api_key_encrypted, laminar_ingest_key_encrypted FROM projects").fetchone()
    assert all(value is not None and FULL_KEY.encode() not in bytes(value) for value in stored)


def test_the_agent_prompt_values_are_the_projects(client, checks):
    connect(client, checks, FIRST)
    agent = client.get("/api/setup/agent", headers=on(FIRST)).json()
    assert agent == {"laminar_project_id": FIRST,
                     "laminar_project_url": f"http://laminar.test:5667/project/{FIRST}/traces",
                     "base_url": "http://laminar.test:5667", "http_port": 443, "grpc_port": 8443,
                     "ingest_key": INGEST_KEY, "ingest_key_hint": "inge...1111"}
    assert FULL_KEY not in str(agent)


def test_an_install_connected_from_the_environment_counts_as_connected(client, conn, checks, monkeypatch):
    monkeypatch.setenv("LMNR_PROJECT_API_KEY", "env-key-0000000000")
    conn.execute("UPDATE projects SET laminar_project_id = %s", (FIRST,))
    assert client.get("/api/setup").json()["projects"] == [FIRST]
    assert connect(client, checks, FIRST).status_code == 409


# ------------------------------------------------------------------ more projects

def test_a_second_project_gets_its_own_row_and_keys(client, conn, checks):
    connect(client, checks, FIRST)
    body = connect(client, checks, SECOND, key="second-laminar-key-22222222").json()
    assert body["projects"] == [FIRST, SECOND] and body["laminar_project_id"] == SECOND
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 2
    assert client.get("/api/setup/agent", headers=on(SECOND)).json()["laminar_project_id"] == SECOND


def test_a_project_is_connected_only_once(client, checks):
    connect(client, checks, FIRST)
    again = connect(client, checks, FIRST)
    assert again.status_code == 409 and "already connected" in again.json()["detail"]


def test_admins_can_connect_projects(as_user, checks):
    assert connect(as_user("admin@example.com"), checks, FIRST).status_code == 200


def test_members_cannot_connect_projects(as_user, checks):
    response = connect(as_user("member@example.com"), checks, FIRST)
    assert response.status_code == 403
    assert as_user().get("/api/setup").json()["connected"] is False


def test_a_project_outside_your_workspaces_cannot_be_connected(client, checks):
    assert connect(client, checks, ELSEWHERE).status_code == 404


def test_someone_elses_laminar_session_is_refused(as_user, checks):
    owner = as_user()
    connect(owner, checks, FIRST)
    # Logged in to Tripwire as one person, but holding another person's Laminar session.
    mixed = as_user("member@example.com", laminar_session="owner@example.com")
    assert mixed.get("/api/signals", headers=on(FIRST)).status_code == 403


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


def test_a_connected_project_outside_your_workspaces_is_not_found(client, conn, checks, monkeypatch):
    monkeypatch.setenv("LMNR_PROJECT_API_KEY", "env-key-0000000000")
    conn.execute("UPDATE projects SET laminar_project_id = %s", (ELSEWHERE,))
    assert client.get("/api/signals", headers=on(ELSEWHERE)).status_code == 404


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

def test_agent_values_come_from_the_environment(client, checks, monkeypatch):
    connect(client, checks, FIRST)
    monkeypatch.setenv("LAMINAR_AGENT_BASE_URL", "http://localhost/")
    monkeypatch.setenv("LAMINAR_AGENT_HTTP_PORT", "8000")
    monkeypatch.setenv("LAMINAR_AGENT_GRPC_PORT", "nope")
    agent = client.get("/api/setup/agent", headers=on(FIRST)).json()
    assert (agent["base_url"], agent["http_port"], agent["grpc_port"]) == ("http://localhost", 8000, 8443)


def test_a_new_agent_key_needs_setup_first(as_user, conn, env):
    # Locally with no login, the seeded project is used without a header.
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[get_identity] = lambda: Identity("off", None)
    response = TestClient(app).put("/api/setup/agent-key", json={"ingest_api_key": INGEST_KEY})
    app.dependency_overrides.clear()
    assert response.status_code == 409


def test_a_new_agent_key_replaces_the_old_one(client, checks):
    connect(client, checks, FIRST)
    body = client.put("/api/setup/agent-key", headers=on(FIRST),
                      json={"ingest_api_key": "new-ingest-key-22222222"}).json()
    assert body["ingest_key"] == "new-ingest-key-22222222"
    assert body["ingest_key_hint"] == "new-...2222"
