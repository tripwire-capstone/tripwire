"""Tripwire's own account in Laminar: the only way anything reaches Laminar's workspace and project
routes. People never have a Laminar account; Laminar just stores each project's traces and keys.

    laminar = laminar_admin()            # None when LAMINAR_FRONTEND_URL isn't set
    project_id = laminar.create_project()
    key = laminar.create_key(project_id, "tripwire", ingest_only=False)
    laminar.delete_project(project_id)   # its keys and traces too; safe to repeat

The account signs in with Laminar's passwordless sign-in for self-hosted installs (the same one the
browser used before), from inside the network. Its session is kept in memory and renewed when
Laminar stops accepting it.

The session cookies are kept here, not in an httpx cookie jar. On AWS Laminar's address is https, so
its sign-in sets Secure cookies (__Secure-better-auth.session_token), but this account reaches
Laminar's frontend over plain http inside the VPC: a cookie jar would never send them back, and
every call after the sign-in would get a 401. The traffic never leaves the private network. All projects live in one Laminar workspace the account owns, which
Laminar creates with a first project of its own: that one is never used or deleted, because
Laminar won't delete a workspace's last project.

These are Laminar's internal routes (its own UI uses them), not a public API: Laminar's image is
pinned, so they only change when it's upgraded. Laminar's project names are never shown, so each
project gets a random one and renaming in Tripwire doesn't touch Laminar.

Settings (env):
    LAMINAR_FRONTEND_URL            Laminar's frontend as this container reaches it
    LMNR_UI_URL                     Laminar's own address, which its sign-in expects as the Origin
    TRIPWIRE_LAMINAR_ACCOUNT        the account's email (default tripwire-service@tripwire.local)
"""

import logging
import os
import threading
import uuid

import httpx

log = logging.getLogger("laminar_admin")

TIMEOUT_SECONDS = 20
WORKSPACE_NAME = "Tripwire"
DEFAULT_ACCOUNT = "tripwire-service@tripwire.local"


class LaminarAdminError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status   # 0 when Laminar couldn't be reached


class LaminarAdmin:
    def __init__(self, base_url, origin, email, transport=None):
        self.base = base_url.rstrip("/")
        self.origin = origin.rstrip("/")
        self.email = email
        self.transport = transport
        self.lock = threading.Lock()
        self.cookies = {}            # name -> value, sent on every call whatever their Secure flag
        self.workspace_id = None

    # ------------------------------------------------------------------ calls

    def _send(self, method, path, **kwargs):
        headers = {"origin": self.origin}
        if self.cookies:
            headers["cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self.transport, headers=headers) as http:
                response = http.request(method, f"{self.base}{path}", **kwargs)
        except httpx.TransportError as error:
            raise LaminarAdminError(0, f"can't reach Laminar: {error}") from error
        self._keep_cookies(response)
        return response

    def _keep_cookies(self, response):
        """Laminar's Set-Cookie headers: new or refreshed values replace old ones, cleared ones go."""
        for header in response.headers.get_list("set-cookie"):
            name, _, rest = header.partition("=")
            value, _, attributes = rest.partition(";")
            name, value = name.strip(), value.strip()
            cleared = not value or "max-age=0" in attributes.lower().replace(" ", "")
            if cleared:
                self.cookies.pop(name, None)
            elif name:
                self.cookies[name] = value

    def _sign_in(self):
        response = self._send("POST", "/api/auth/sign-in/local-email", json={"email": self.email})
        if response.status_code >= 400:
            raise LaminarAdminError(response.status_code, f"Laminar refused Tripwire's sign-in: {_message(response)}")
        log.info("signed in to Laminar as %s", self.email)

    def _call(self, method, path, **kwargs):
        """One call, signing in first when there's no session or Laminar stopped accepting it."""
        with self.lock:
            if not self.cookies:
                self._sign_in()
            response = self._send(method, path, **kwargs)
            if response.status_code in (401, 403):
                self.cookies = {}
                self._sign_in()
                response = self._send(method, path, **kwargs)
        if response.status_code >= 400:
            raise LaminarAdminError(response.status_code, _message(response))
        return response.json() if response.content else None

    # ------------------------------------------------------------------ the account's workspace

    def workspace(self):
        """The id of the workspace every project goes in, made the first time it's needed."""
        if self.workspace_id:
            return self.workspace_id
        found = next((w for w in self._call("GET", "/api/workspaces") if w.get("name") == WORKSPACE_NAME), None)
        if found is None:
            found = self._call("POST", "/api/workspaces",
                               json={"name": WORKSPACE_NAME, "projectName": "kept by Tripwire, unused"})
            log.info("made Tripwire's workspace in Laminar")
        self.workspace_id = str(found["id"])
        return self.workspace_id

    # ------------------------------------------------------------------ projects and keys

    def create_project(self):
        """A new Laminar project; returns its id."""
        name = f"tripwire-{uuid.uuid4().hex[:12]}"
        project = self._call("POST", f"/api/workspaces/{self.workspace()}/projects", json={"name": name})
        return str(project["id"])

    def create_key(self, project_id, name, ingest_only):
        """A new key for the project; returns its value, which Laminar shows only this once."""
        key = self._call("POST", f"/api/projects/{project_id}/api-keys",
                         json={"name": name, "isIngestOnly": ingest_only})
        return key["value"]

    def delete_project(self, project_id):
        """Deletes the project, its keys and its traces. Done again it's a no-op, which is how a
        delete that stopped half way (Laminar purges traces after removing the project) finishes."""
        self._call("DELETE", f"/api/projects/{project_id}")


def _message(response):
    try:
        body = response.json()
        if isinstance(body, dict) and (body.get("error") or body.get("message")):
            return str(body.get("error") or body.get("message"))
    except ValueError:
        pass
    return response.text.strip()[:300] or f"HTTP {response.status_code}"


_ADMIN = None
_ADMIN_LOCK = threading.Lock()


def laminar_admin():
    """The deploy's Laminar account (one per process), or None when Laminar's frontend isn't set."""
    global _ADMIN
    base = os.environ.get("LAMINAR_FRONTEND_URL", "").strip()
    if not base:
        return None
    with _ADMIN_LOCK:
        if _ADMIN is None or _ADMIN.base != base.rstrip("/"):
            origin = os.environ.get("LMNR_UI_URL", "").strip() or base
            email = os.environ.get("TRIPWIRE_LAMINAR_ACCOUNT", "").strip() or DEFAULT_ACCOUNT
            _ADMIN = LaminarAdmin(base, origin, email)
        return _ADMIN
