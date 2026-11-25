// The project the pages are on. The /p/:projectId route (components/Project.jsx) sets it before its
// pages render; the API client sends it on every call (the backend's X-Tripwire-Project header) and
// links.js keeps every link inside it, so pages never pass it around themselves.

// "local": the deploy's only project when it has no Laminar id yet (locally, no login). No header
// is sent for it, and the backend uses its one project.
export const LOCAL = "local";

let current = null; // a Laminar project id, or null for LOCAL

export function setCurrentProject(id) {
  current = id && id !== LOCAL ? id : null;
}

export const currentProjectId = () => current;

// Where the current project's pages are: "/p/<id>".
export const projectBase = (id = current) => `/p/${id ?? LOCAL}`;

// The last project opened, shared with Laminar: Laminar keeps it in these cookies (its
// lib/cookies.ts) and opens it next time, so Tripwire reads and writes the same ones. Both apps are
// on one address on AWS, and localhost cookies are shared across ports locally. Not httpOnly in
// Laminar either: its own project picker writes them from the page.
const LAST_PROJECT = "last-project-id";
const LAST_WORKSPACE = "last-workspace-id";
const THIRTY_DAYS = 60 * 60 * 24 * 30;

export function rememberProject(projectId, workspaceId) {
  for (const [name, value] of [[LAST_PROJECT, projectId], [LAST_WORKSPACE, workspaceId]]) {
    if (value && value !== LOCAL) document.cookie = `${name}=${encodeURIComponent(value)};path=/;max-age=${THIRTY_DAYS};samesite=lax`;
  }
}

export function lastProject() {
  const found = document.cookie.split("; ").find((c) => c.startsWith(`${LAST_PROJECT}=`));
  return found ? decodeURIComponent(found.slice(LAST_PROJECT.length + 1)) : null;
}
