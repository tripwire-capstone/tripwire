"""Tests for the install script's sign-in (tripwire/connect/sign_in.py): a device code the script
polls with, approved in the browser for one project."""

import pytest

from tests.test_workspaces_api import add_member, as_user, laminar, new_project, new_workspace, on  # noqa: F401


@pytest.fixture
def owner(as_user, laminar, monkeypatch):
    """The account owner, with a workspace and its first project (client.project, its Laminar id).
    client.keys(project) is that project's (full, ingest) keys in Laminar."""
    for name in ("LAMINAR_AGENT_BASE_URL", "LAMINAR_AGENT_HTTP_PORT", "LAMINAR_AGENT_GRPC_PORT", "TRIPWIRE_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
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
    return answer(client.post("/api/connect/sign-in"))


def poll(client, device_code):
    return answer(client.post("/api/connect/sign-in/poll", data={"device_code": device_code}))



def test_a_new_sign_in_waits_for_approval(owner):
    started = start(owner)
    assert started["USER_CODE"][4] == "-" and len(started["USER_CODE"]) == 9
    assert started["VERIFY_URL"] == f"http://testserver/device?code={started['USER_CODE']}"
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "pending"}
    assert owner.get(f"/api/sign-ins/{started['USER_CODE']}").json()["status"] == "pending"


def test_an_approved_sign_in_hands_over_the_projects_settings_once(owner):
    started = start(owner)
    approved = owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project))
    assert approved.json()["status"] == "approved"
    settings = poll(owner, started["DEVICE_CODE"])
    _, ingest = owner.keys(owner.project)
    assert settings == {"STATUS": "approved", "TRIPWIRE_PROJECT": owner.project, "MCP_URL": "http://testserver/api/mcp",
                        "LMNR_PROJECT_API_KEY": ingest, "LMNR_BASE_URL": "http://laminar.test:5667",
                        "LMNR_HTTP_PORT": "443", "LMNR_GRPC_PORT": "8443"}
    assert poll(owner, started["DEVICE_CODE"])["STATUS"] == "used"


def test_with_mcp_login_on_the_settings_say_how_to_log_in(owner, monkeypatch):
    # On AWS: Claude Code and Codex need the MCP app client's ID, since Cognito can't register
    # clients on the fly, and the address is MCP_PUBLIC_URL, not the one the request came in on
    monkeypatch.setenv("MCP_PUBLIC_URL", "https://tripwire.example/tripwire/api/mcp")
    monkeypatch.setenv("MCP_COGNITO_REGION", "us-east-1")
    monkeypatch.setenv("MCP_COGNITO_USER_POOL_ID", "us-east-1_pool")
    monkeypatch.setenv("MCP_COGNITO_CLIENT_ID", "mcp-client")
    started = start(owner)
    owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project))
    settings = poll(owner, started["DEVICE_CODE"])
    assert settings["MCP_CLIENT_ID"] == "mcp-client"
    assert settings["MCP_CALLBACK_PORT"] == "53682"
    assert settings["MCP_URL"] == "https://tripwire.example/tripwire/api/mcp"
    assert settings["MCP_CODEX_CALLBACK_URL"].startswith("http://localhost:53682/callback/")


def test_login_on_without_a_public_url_falls_back_to_the_request_address(owner, monkeypatch):
    # A safety net: the API won't start with login on and no MCP_PUBLIC_URL. If it ever did, the
    # sign-in answer still wouldn't hand out the localhost default as if it were the deployment's
    monkeypatch.setenv("MCP_COGNITO_REGION", "us-east-1")
    monkeypatch.setenv("MCP_COGNITO_USER_POOL_ID", "us-east-1_pool")
    monkeypatch.setenv("MCP_COGNITO_CLIENT_ID", "mcp-client")
    started = start(owner)
    owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project))
    settings = poll(owner, started["DEVICE_CODE"])
    assert settings["MCP_URL"] == "http://testserver/api/mcp"
    assert "MCP_CLIENT_ID" not in settings


def test_codes_can_be_typed_loosely(owner):
    started = start(owner)
    loose = started["USER_CODE"].replace("-", "").lower()
    assert owner.get(f"/api/sign-ins/{loose}").json()["user_code"] == started["USER_CODE"]


def test_a_denied_sign_in_hands_over_nothing(owner):
    started = start(owner)
    owner.post(f"/api/sign-ins/{started['USER_CODE']}/deny")
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "denied"}
    assert owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 409


def test_an_expired_code_cannot_be_approved(owner, conn):
    started = start(owner)
    conn.execute("UPDATE device_logins SET expires_at = now() - interval '1 second'")
    assert poll(owner, started["DEVICE_CODE"]) == {"STATUS": "expired"}
    assert owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 409


def test_an_unknown_device_code_gets_nothing(owner):
    assert poll(owner, "made-up")["STATUS"] == "unknown"


def test_only_people_who_can_see_the_project_approve_it(owner, as_user, conn):
    add_member(conn, owner.workspace_id, "member@example.com")
    elsewhere = new_workspace(owner, name="Other", project="billing")["project"]
    member = as_user("member@example.com")
    started = start(member)
    assert member.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(elsewhere)).status_code == 404
    assert poll(member, started["DEVICE_CODE"]) == {"STATUS": "pending"}
    assert member.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project)).status_code == 200


def test_a_project_without_an_agent_key_cannot_be_approved(owner, conn):
    conn.execute("UPDATE projects SET laminar_ingest_key_encrypted = NULL, laminar_ingest_key_hint = NULL")
    started = start(owner)
    response = owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(owner.project))
    assert response.status_code == 409 and "agent key" in response.json()["detail"]


def test_each_project_hands_over_its_own_key(owner):
    second = new_project(owner, owner.workspace_id, "billing")
    started = start(owner)
    owner.post(f"/api/sign-ins/{started['USER_CODE']}/approve", headers=on(second))
    settings = poll(owner, started["DEVICE_CODE"])
    assert (settings["TRIPWIRE_PROJECT"], settings["LMNR_PROJECT_API_KEY"]) == (second, owner.keys(second)[1])
