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

// The last project opened in this browser: where the app opens next time.
const LAST = "tripwire.lastProject";

export function rememberProject(projectId) {
  try {
    if (projectId && projectId !== LOCAL) localStorage.setItem(LAST, projectId);
  } catch {
    // private mode: the app opens the first project instead
  }
}

export function lastProject() {
  try {
    return localStorage.getItem(LAST);
  } catch {
    return null;
  }
}
