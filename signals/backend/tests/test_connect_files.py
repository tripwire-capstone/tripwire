"""Tests for the files the install script needs (tripwire/connect/files.py)."""

from tests.test_connect_sign_in import owner  # noqa: F401
from tests.test_workspaces_api import as_user, laminar  # noqa: F401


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
