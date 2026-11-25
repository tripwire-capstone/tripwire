// Calls to Laminar's own routes, from the browser. Only on AWS, where Tripwire is served under
// Laminar's address, so these paths are Laminar's (the load balancer sends everything outside
// /tripwire/ there) and the browser sends Laminar's session cookie with them.
//
// This is the one place that writes a raw "/api/..." path on purpose: every Tripwire call goes
// through client.js instead. The routes are Laminar's internal ones, not a public API; the Laminar
// image is pinned, so they only change when it's upgraded.

export class LaminarError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status; // 0 when Laminar couldn't be reached
  }
}

async function call(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new LaminarError(0, "Can't reach Laminar.");
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) throw new LaminarError(res.status, data?.error ?? data?.message ?? (text || res.statusText));
  return data;
}

// The signed-in Laminar user, or null.
export async function currentUser() {
  const data = await call("GET", "/api/auth/get-session");
  return data?.user ?? null;
}

// Laminar's passwordless sign-in for self-hosted installs: signs in (or creates) the user with this
// email. Cognito has already checked who they are before the request gets here.
export const signIn = (email) => call("POST", "/api/auth/sign-in/local-email", { email });

export const listWorkspaces = () => call("GET", "/api/workspaces");
export const listProjects = (workspaceId) => call("GET", `/api/workspaces/${workspaceId}/projects`);
// [{ id, email, role }]: the workspace's members, which is where the user's own role is found.
export const listUsers = (workspaceId) => call("GET", `/api/workspaces/${workspaceId}/users`);

// Creates the workspace (the signed-in user becomes its owner) and its first project.
// Returns { id, name, projectId }.
export const createWorkspace = (name, projectName) =>
  call("POST", "/api/workspaces", { name, projectName });

export const createProject = (workspaceId, name) =>
  call("POST", `/api/workspaces/${workspaceId}/projects`, { name });

// Returns { value, ... }: the key itself, which Laminar shows only this once.
export const createApiKey = (projectId, name, ingestOnly) =>
  call("POST", `/api/projects/${projectId}/api-keys`, { name, isIngestOnly: ingestOnly });
