"""Tests for the files the install script needs (tripwire/connect/files.py)."""

import pytest

from tests.test_workspaces_api import as_user, laminar, new_workspace  # noqa: F401


@pytest.fixture
def owner(as_user, laminar, monkeypatch):
    """The account owner, with a workspace and its first project."""
    monkeypatch.delenv("TRIPWIRE_PUBLIC_URL", raising=False)
    client = as_user()
    new_workspace(client)
    return client


def answer(response):
    """The script's KEY=VALUE answer as a dict."""
    assert response.status_code == 200, response.text
    return dict(line.split("=", 1) for line in response.text.splitlines())


def test_the_install_script_hands_out_no_key(owner):
    script = owner.get("/api/connect/install").text
    assert "LMNR_PROJECT_API_KEY" not in script
    assert "sign-in" not in script


def test_without_mcp_login_only_the_address_is_sent(owner, monkeypatch):
    for name in ("MCP_PUBLIC_URL", "MCP_COGNITO_REGION", "MCP_COGNITO_USER_POOL_ID", "MCP_COGNITO_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    assert answer(owner.get("/api/connect/mcp")) == {"MCP_URL": "http://testserver/api/mcp"}


def test_with_mcp_login_on_it_says_how_to_log_in(owner, monkeypatch):
    # On AWS: Claude Code and Codex need the MCP app client's ID, since Cognito can't register
    # clients on the fly, and the address is MCP_PUBLIC_URL, not the one the request came in on
    monkeypatch.setenv("MCP_PUBLIC_URL", "https://tripwire.example/tripwire/api/mcp")
    monkeypatch.setenv("MCP_COGNITO_REGION", "us-east-1")
    monkeypatch.setenv("MCP_COGNITO_USER_POOL_ID", "us-east-1_pool")
    monkeypatch.setenv("MCP_COGNITO_CLIENT_ID", "mcp-client")
    settings = answer(owner.get("/api/connect/mcp"))
    assert settings["MCP_CLIENT_ID"] == "mcp-client"
    assert settings["MCP_CALLBACK_PORT"] == "53682"
    assert settings["MCP_URL"] == "https://tripwire.example/tripwire/api/mcp"
    assert settings["MCP_CODEX_CALLBACK_URL"].startswith("http://localhost:53682/callback/")


def test_login_on_without_a_public_url_falls_back_to_the_request_address(owner, monkeypatch):
    # A safety net: the API won't start with login on and no MCP_PUBLIC_URL. If it ever did, the
    # answer still wouldn't hand out the localhost default as if it were the deployment's
    monkeypatch.delenv("MCP_PUBLIC_URL", raising=False)
    monkeypatch.setenv("MCP_COGNITO_REGION", "us-east-1")
    monkeypatch.setenv("MCP_COGNITO_USER_POOL_ID", "us-east-1_pool")
    monkeypatch.setenv("MCP_COGNITO_CLIENT_ID", "mcp-client")
    settings = answer(owner.get("/api/connect/mcp"))
    assert settings["MCP_URL"] == "http://testserver/api/mcp"
    assert "MCP_CLIENT_ID" not in settings


def test_the_install_script_points_at_this_deploy(owner, monkeypatch):
    script = owner.get("/api/connect/install").text
    assert script.startswith("#!/usr/bin/env bash")
    assert 'TRIPWIRE_URL="http://testserver"' in script
    monkeypatch.setenv("TRIPWIRE_PUBLIC_URL", "https://laminar.example.com/tripwire/")
    assert 'TRIPWIRE_URL="https://laminar.example.com/tripwire"' in owner.get("/api/connect/install").text


def test_the_skills_are_served(owner):
    assert owner.get("/api/connect/skills/tripwire-setup.md").text.startswith("---\nname: tripwire-setup")
    assert "name: tripwire-investigate" in owner.get("/api/connect/skills/tripwire-investigate.md").text
    assert owner.get("/api/connect/skills/other.md").status_code == 404


def test_a_skills_reference_files_are_listed_and_served(owner):
    listed = owner.get("/api/connect/skills/tripwire-setup/files").text.splitlines()
    assert {"references/python.md", "references/typescript.md", "references/opentelemetry.md"} <= set(listed)
    assert "SKILL.md" not in listed
    for path in listed:
        assert owner.get(f"/api/connect/skills/tripwire-setup/{path}").text.startswith("# ")
    # SKILL.md names each reference file it tells the agent to load
    skill = owner.get("/api/connect/skills/tripwire-setup.md").text
    assert all(f"`{path}`" in skill for path in listed)


def test_a_skill_without_reference_files_lists_none(owner):
    assert owner.get("/api/connect/skills/tripwire-investigate/files").text == ""


def test_only_listed_files_are_served(owner):
    for path in ("SKILL.md", "../tripwire-investigate/SKILL.md", "../../install.sh", "references/nope.md"):
        assert owner.get(f"/api/connect/skills/tripwire-setup/{path}").status_code == 404
    assert owner.get("/api/connect/skills/other/files").status_code == 404
