"""Calls to the Tripwire API. Every failure becomes a ToolError with a message the agent can pass on.

Each call is made as the logged-in person (`user`, their email), so the API shows them only their
own workspaces' projects, as it does in the UI. `user` is None only when the MCP server's login is
off (local), and then everything is visible.
"""

from datetime import datetime, timedelta, timezone

import httpx

from ..api.identity import INTERNAL_HEADER, INTERNAL_TOKEN, INTERNAL_USER_HEADER
from ..api.projects import HEADER as PROJECT_HEADER
from mcp.server.mcpserver.exceptions import ToolError


class TripwireAPI:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url
        self._transport = transport          # tests pass an httpx.MockTransport
        # In-process calls: the MCP server has already checked who is asking (identity.py).
        self._headers = {INTERNAL_HEADER: INTERNAL_TOKEN}

    async def projects(self, user: str | None) -> list[dict]:
        """The projects this person can see: [{"id", "name", "workspace"}], by workspace."""
        answer = await self._get("/api/workspaces", {}, user=user)
        return [{"id": p["id"], "name": p["name"], "workspace": w["name"]}
                for w in answer["workspaces"] for p in w["projects"]]

    async def problem_clusters(self, days: int, project: str | None, user: str | None) -> list[dict]:
        """Clusters with warning or critical events in the last `days` days, most problem events first."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        # The overview's charts aren't used here; day buckets keep them small.
        overview = await self._get("/api/overview", {"bucket_minutes": 1440, "since": since.isoformat()},
                                   project=await self._project(project, user), user=user)
        return overview["problem_clusters"]

    async def cluster(self, cluster_id: int, examples: int, project: str | None, user: str | None) -> dict:
        return await self._get(f"/api/clusters/{cluster_id}", {"examples": examples},
                               not_found=f"No cluster {cluster_id}.",
                               project=await self._project(project, user), user=user)

    async def _project(self, project: str | None, user: str | None) -> str:
        """The project to ask about: the one given, else the person's only project."""
        if project:
            return project.strip()
        mine = await self.projects(user)
        if len(mine) == 1:
            return mine[0]["id"]
        if not mine:
            raise ToolError("No projects found.")
        raise ToolError("You can see several projects: say which with `project` (list_projects lists "
                        "them, and a connected folder's .env has it as TRIPWIRE_PROJECT).")

    async def _get(self, path: str, params: dict, not_found: str | None = None,
                   project: str | None = None, user: str | None = None) -> dict:
        headers = {**self._headers, **({PROJECT_HEADER: project} if project else {}),
                   **({INTERNAL_USER_HEADER: user} if user else {})}
        try:
            async with httpx.AsyncClient(base_url=self.base_url, transport=self._transport,
                                         headers=headers, timeout=20) as client:
                response = await client.get(path, params=params)
        except httpx.TransportError:
            raise ToolError(f"Can't reach the Tripwire API at {self.base_url}. Is it running?")
        if response.status_code == 404 and project and reason(response) == "No such project.":
            raise ToolError("No project found.")
        if response.status_code == 422 and project and PROJECT_HEADER in reason(response):
            raise ToolError(f"{project!r} isn't a project id. list_projects lists the projects and their ids.")
        if response.status_code == 404 and not_found:
            raise ToolError(not_found)
        if response.status_code != 200:
            raise ToolError(f"The Tripwire API answered {response.status_code}: {reason(response)}")
        return response.json()


def reason(response: httpx.Response) -> str:
    """The API's own explanation when it gave one, else the start of the body."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    text = detail if isinstance(detail, str) else str(detail) if detail else response.text
    return (text or response.reason_phrase or "no reason given").strip().splitlines()[0][:200]
