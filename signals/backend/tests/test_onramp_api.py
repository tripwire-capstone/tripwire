"""Tests for the on-ramp (tripwire/api/onramp.py): the install script, its terminal sign-in, and the
"did a trace arrive?" check."""

import pytest

from tests.test_workspaces_api import add_member, as_user, laminar, new_project, new_workspace, on  # noqa: F401
from tripwire.api.app import app
from tripwire.api.onramp import get_laminar_sql
from tripwire.poller.laminar import LaminarError


class FakeLaminarSQL:
    def __init__(self, traces=1, error=None):
        self.traces, self.error, self.asked = traces, error, []

    def __call__(self, api_key, api_url):
        self.asked.append((api_key, api_url))
        return self

    def query(self, sql, parameters=None):
        if self.error:
            raise self.error
        return [{"traces": self.traces}]

    def close(self):
        pass


@pytest.fixture
def laminar_sql():
    return FakeLaminarSQL()


@pytest.fixture
def owner(as_user, laminar, laminar_sql, monkeypatch):
    """The account owner, with a workspace and its first project (client.project, its Laminar id).
    client.keys(project) is that project's (full, ingest) keys in Laminar."""
    for name in ("LAMINAR_AGENT_BASE_URL", "LAMINAR_AGENT_HTTP_PORT", "LAMINAR_AGENT_GRPC_PORT", "TRIPWIRE_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    app.dependency_overrides[get_laminar_sql] = lambda: laminar_sql
    client = as_user()
    made = new_workspace(client)
    client.project, client.workspace_id = made["project"], made["workspace_id"]
    client.keys = lambda project: tuple(laminar.projects[project])
    return client


def answer(response):
    """The script's KEY=VALUE answer as a dict."""
    assert response.status_code == 200, response.text
    return dict(line.split("=", 1) for line in response.text.splitlines())


def start(client):
    return answer(client.post("/api/onramp/device"))


def poll(client, device_code):
    return answer(client.post("/api/onramp/device/poll", data={"device_code": device_code}))


# ------------------------------------------------------------------ files

def test_the_install_script_points_at_this_deploy(owner, monkeypatch):
    script = owner.get("/api/onramp/install").text
    assert script.startswith("#!/usr/bin/env bash")
    assert 'TRIPWIRE_URL="http://testserver"' in script
    monkeypatch.setenv("TRIPWIRE_PUBLIC_URL", "https://laminar.example.com/tripwire/")
    assert 'TRIPWIRE_URL="https://laminar.example.com/tripwire"' in owner.get("/api/onramp/install").text


def test_the_skills_are_served(owner):
    assert owner.get("/api/onramp/skills/tripwire-setup.md").text.startswith("---\nname: tripwire-setup")
    assert "name: tripwire-investigate" in owner.get("/api/onramp/skills/tripwire-investigate.md").text
    assert owner.get("/api/onramp/skills/other.md").status_code == 404


# ------------------------------------------------------------------ the sign-in

def test_a_new_sign_in_waits_for_approval(owner):
    started = start(owner)
    assert started["USER_CODE"][4] == "-" and len(started["USER_CODE"]) == 9
    assert started["VERIFY_URL"] == f"http://testserver/device?code={started['USER_CODE']}"
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "pending"}
    assert owner.get(f"/api/device/{started['USER_CODE']}").json()["status"] == "pending"


def test_an_approved_sign_in_hands_over_the_projects_settings_once(owner):
    started = start(owner)
    approved = owner.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(owner.project))
    assert approved.json()["status"] == "approved"
    settings = poll(owner, started["DEVICE_CODE"])
    _, ingest = owner.keys(owner.project)
    assert settings == {"STATUS": "approved", "TRIPWIRE_PROJECT": owner.project, "MCP_URL": "http://testserver/api/mcp",
                        "LMNR_PROJECT_API_KEY": ingest, "LMNR_BASE_URL": "http://laminar.test:5667",
                        "LMNR_HTTP_PORT": "443", "LMNR_GRPC_PORT": "8443"}
    assert poll(owner, started["DEVICE_CODE"])["STATUS"] == "used"


def test_codes_can_be_typed_loosely(owner):
    started = start(owner)
    loose = started["USER_CODE"].replace("-", "").lower()
    assert owner.get(f"/api/device/{loose}").json()["user_code"] == started["USER_CODE"]


def test_a_denied_sign_in_hands_over_nothing(owner):
    started = start(owner)
    owner.post(f"/api/device/{started['USER_CODE']}/deny")
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "denied"}
    assert owner.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 409


def test_an_expired_code_cannot_be_approved(owner, conn):
    started = start(owner)
    conn.execute("UPDATE device_logins SET expires_at = now() - interval '1 second'")
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "expired"}
    assert owner.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 409


def test_an_unknown_device_code_gets_nothing(owner):
    assert poll(owner, "made-up")["STATUS"] == "unknown"


def test_only_people_who_can_see_the_project_approve_it(owner, as_user, conn):
    add_member(conn, owner.workspace_id, "member@example.com")
    elsewhere = new_workspace(owner, name="Other", project="billing")["project"]
    member = as_user("member@example.com")
    started = start(member)
    assert member.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(elsewhere)).status_code == 404
    assert poll(member, started["DEVICE_CODE"]) == {"STATUS": "pending"}
    assert member.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 200


def test_a_project_without_an_agent_key_cannot_be_approved(owner, conn):
    conn.execute("UPDATE projects SET laminar_ingest_key_encrypted = NULL, laminar_ingest_key_hint = NULL")
    started = start(owner)
    response = owner.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(owner.project))
    assert response.status_code == 409 and "agent key" in response.json()["detail"]


def test_each_project_hands_over_its_own_key(owner):
    second = new_project(owner, owner.workspace_id, "billing")
    started = start(owner)
    owner.post(f"/api/device/{started['USER_CODE']}/approve", headers=on(second))
    settings = poll(owner, started["DEVICE_CODE"])
    assert (settings["TRIPWIRE_PROJECT"], settings["LMNR_PROJECT_API_KEY"]) == (second, owner.keys(second)[1])


# ------------------------------------------------------------------ "did a trace arrive?"

def check(client, key="ingest"):
    if key == "ingest":
        key = client.keys(client.project)[1]
    return client.post("/api/onramp/check", headers={"Authorization": f"Bearer {key}"} if key else {})


def test_the_check_counts_recent_traces_with_the_projects_full_key(owner, laminar_sql):
    laminar_sql.traces = 3
    body = check(owner).json()
    assert body == {"traces": 3, "minutes": 15,
                    "laminar_url": f"http://laminar.test:5667/project/{owner.project}/traces",
                    "tripwire_url": f"http://testserver/p/{owner.project}/"}
    # Laminar is asked with Tripwire's own full key, never the ingest key sent here.
    assert laminar_sql.asked == [(owner.keys(owner.project)[0], "http://laminar.test:8000")]


@pytest.mark.parametrize("key", [None, "not-a-key-of-any-project"])
def test_the_check_needs_a_projects_agent_key(owner, key):
    assert check(owner, key).status_code == 401


def test_the_check_says_when_laminar_cannot_answer(owner, laminar_sql):
    laminar_sql.error = LaminarError("HTTP 500: down")
    assert check(owner).status_code == 502
