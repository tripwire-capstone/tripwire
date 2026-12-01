"""Tests for Tripwire's Laminar account (tripwire/laminar_admin.py), against a fake Laminar over HTTP."""

import json

import httpx
import pytest

from tripwire.laminar_admin import LaminarAdmin, LaminarAdminError, WORKSPACE_NAME


class FakeLaminar:
    """Laminar's sign-in, workspace, project and key routes, with a session cookie."""

    def __init__(self):
        self.requests = []
        self.sessions = set()
        self.workspaces = []
        self.projects = {}
        self.down = False

    def __call__(self, request: httpx.Request):
        self.requests.append((request.method, request.url.path, request.headers.get("origin")))
        if self.down:
            raise httpx.ConnectError("refused")
        path = request.url.path
        if path == "/api/auth/sign-in/local-email":
            token = f"s{len(self.sessions)}"
            self.sessions.add(token)
            return httpx.Response(200, json={"ok": True}, headers={"set-cookie": f"session={token}; Path=/"})
        if request.headers.get("cookie", "").replace("session=", "") not in self.sessions:
            return httpx.Response(401, json={"error": "Unauthorized"})
        body = json.loads(request.content) if request.content else {}
        if path == "/api/workspaces" and request.method == "GET":
            return httpx.Response(200, json=self.workspaces)
        if path == "/api/workspaces" and request.method == "POST":
            workspace = {"id": f"ws{len(self.workspaces)}", "name": body["name"]}
            self.workspaces.append(workspace)
            return httpx.Response(200, json={**workspace, "projectId": "placeholder"})
        if path.endswith("/projects") and request.method == "POST":
            project_id = f"p{len(self.projects)}"
            self.projects[project_id] = body["name"]
            return httpx.Response(200, json={"id": project_id, "name": body["name"]})
        if path.endswith("/api-keys"):
            return httpx.Response(200, json={"value": f"key-for-{path.split('/')[3]}-{body['isIngestOnly']}"})
        if request.method == "DELETE":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"error": "no such route"})


@pytest.fixture
def laminar():
    return FakeLaminar()


@pytest.fixture
def admin(laminar):
    return LaminarAdmin("http://frontend:5667/", "https://laminar.example.com", "tripwire@x.local",
                        transport=httpx.MockTransport(laminar))


def test_signs_in_once_and_makes_its_workspace_once(admin, laminar):
    first = admin.create_project()
    second = admin.create_project()
    paths = [(method, path) for method, path, _ in laminar.requests]
    assert paths.count(("POST", "/api/auth/sign-in/local-email")) == 1
    assert paths.count(("POST", "/api/workspaces")) == 1
    assert [w["name"] for w in laminar.workspaces] == [WORKSPACE_NAME]
    assert first != second and all(name.startswith("tripwire-") for name in laminar.projects.values())


def test_sends_laminars_own_address_as_the_origin(admin, laminar):
    admin.create_project()
    assert {origin for _, _, origin in laminar.requests} == {"https://laminar.example.com"}


def test_uses_a_workspace_made_earlier(admin, laminar):
    laminar.workspaces.append({"id": "existing", "name": WORKSPACE_NAME})
    admin.create_project()
    assert ("POST", "/api/workspaces/existing/projects") in [(m, p) for m, p, _ in laminar.requests]


def test_signs_in_again_when_laminar_stops_accepting_the_session(admin, laminar):
    admin.create_project()
    laminar.sessions.clear()                     # e.g. Laminar restarted
    admin.create_key("p0", "agent", ingest_only=True)
    paths = [(m, p) for m, p, _ in laminar.requests]
    assert paths.count(("POST", "/api/auth/sign-in/local-email")) == 2


def test_makes_keys_and_deletes_projects(admin):
    project = admin.create_project()
    assert admin.create_key(project, "tripwire", ingest_only=False) == f"key-for-{project}-False"
    admin.delete_project(project)
    admin.delete_project(project)                # again: a no-op, how a half-done delete finishes


def test_says_when_laminar_cant_be_reached(admin, laminar):
    laminar.down = True
    with pytest.raises(LaminarAdminError) as raised:
        admin.create_project()
    assert raised.value.status == 0
