"""A stand-in for Tripwire's Laminar account (tripwire/laminar_admin.py), for API tests."""

import uuid

from tripwire.laminar_admin import LaminarAdminError


class FakeLaminarAdmin:
    def __init__(self):
        self.projects = {}          # Laminar project id -> its keys
        self.deleted = []
        self.fail = None            # "project" | "key" | "delete": that call raises
        self.calls = []

    def create_project(self):
        self.calls.append("create_project")
        if self.fail == "project":
            raise LaminarAdminError(500, "Laminar is down")
        project_id = str(uuid.uuid4())
        self.projects[project_id] = []
        return project_id

    def create_key(self, project_id, name, ingest_only):
        self.calls.append(("create_key", name, ingest_only))
        if self.fail == "key":
            raise LaminarAdminError(500, "no keys today")
        value = f"{'ingest' if ingest_only else 'full'}-key-{uuid.uuid4().hex}"
        self.projects[project_id].append(value)
        return value

    def delete_project(self, project_id):
        self.calls.append(("delete_project", project_id))
        if self.fail == "delete":
            raise LaminarAdminError(500, "purge stopped half way")
        self.projects.pop(project_id, None)
        self.deleted.append(project_id)
