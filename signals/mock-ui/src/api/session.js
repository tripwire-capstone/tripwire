import * as client from "./client";
import { agentFromApi, setupFromApi, workspacesFromApi } from "./adapt";
import { LOCAL, lastProject } from "./project";

// Who is using the app, and what they can open. Loaded once when the app opens (SessionProvider)
// and again after something changes (a project created, renamed or deleted).
//
// On AWS the load balancer has already logged the user in with Cognito. Workspaces, projects and
// roles are Tripwire's own (the API's /workspaces); the browser never talks to Laminar. Without a
// login (locally) the caller owns everything.
//
// Locally with the pretend login on and nobody logged in, returns { needsLogin: true } instead.
//
// Returns { auth, email, dev, owner, isOwner, setup, workspaces } where
//   setup       { connected, owner, projects }   (projects: Laminar ids of every live project)
//   workspaces  [{ id, name, role, projects: [{ id, name }] }]   (role: owner | admin | member)
export async function loadSession() {
  let me;
  try {
    me = await client.getMe();
  } catch (error) {
    const devLogin = error.status === 401 ? await client.getDevLogin().catch(() => null) : null;
    if (devLogin?.enabled) return { needsLogin: true, anyEmail: devLogin.any_email };
    throw error;
  }
  const [setup, { owner, isOwner, workspaces }] = await Promise.all([
    client.getSetup().then(setupFromApi),
    client.getWorkspaces().then(workspacesFromApi),
  ]);
  const auth = me.auth === "cognito" ? "cognito" : "off";
  return { auth, email: me.email, dev: me.dev, owner, isOwner, setup, workspaces };
}

// ------------------------------------------------------------------ reading the session

export const canManage = (workspace) => workspace?.role === "owner" || workspace?.role === "admin";
export const canCreateWorkspace = (data) => data.isOwner;

// { workspace, project } for a Laminar project id, or {} when the caller can't see it.
export function findProject(data, id) {
  for (const workspace of data.workspaces) {
    const project = workspace.projects.find((p) => p.id === id);
    if (project) return { workspace, project };
  }
  return {};
}

// Where the app opens: the last project used if it's still there, else the first project of the
// first workspace that has one. null: nothing to open yet (setup comes first).
export function defaultProject(data) {
  const last = lastProject();
  if (last && findProject(data, last).project) return last;
  return data.workspaces.find((w) => w.projects.length)?.projects[0].id ?? null;
}

// ------------------------------------------------------------------ creating, renaming, deleting

// Each returns { workspaceId, projectId } of what it made. The API makes the Laminar side too.
const made = (body) => ({ workspaceId: body.workspace_id, projectId: body.project });
export const createWorkspace = (name, projectName) => client.createWorkspace(name, projectName).then(made);
export const createProject = (workspaceId, name) => client.createProject(workspaceId, name).then(made);
export const renameWorkspace = (workspaceId, name) => client.renameWorkspace(workspaceId, name);
export const renameProject = (projectId, name) => client.renameProject(projectId, name);
// { deleted, workspaceDeleted }: deleted false = Tripwire finishes Laminar's side shortly.
export const deleteProject = (projectId, confirmName) =>
  client.deleteProject(projectId, confirmName).then((d) => ({ deleted: d.deleted, workspaceDeleted: d.workspace_deleted }));

// Without a login (locally): connect the Laminar project two keys made in Laminar belong to.
// Returns its Laminar id.
export const connectWithKeys = (laminarKey, ingestKey) =>
  client.connectProject(laminarKey, ingestKey).then((body) => body.laminar_project_id);

// A project's agent setup prompt values, and a new agent key for it (made by Tripwire in Laminar).
export const loadAgent = (projectId) => client.getAgent(projectId === LOCAL ? null : projectId).then(agentFromApi);
export const createAgentKey = (projectId) => client.makeAgentKey(projectId).then(agentFromApi);

// The on-ramp's terminal sign-in: { userCode, status: pending|approved|denied|expired, expiresAt }.
const deviceFromApi = (d) => ({ userCode: d.user_code, status: d.status, expiresAt: d.expires_at });
export const loadDevice = (code) => client.getDevice(code).then(deviceFromApi);
export const approveDevice = (code, projectId) =>
  client.approveDevice(code, projectId === LOCAL ? null : projectId).then(deviceFromApi);
export const denyDevice = (code) => client.denyDevice(code).then(deviceFromApi);

// The pretend login of local development.
export const devLogin = (email, password) => client.devLogin(email, password);
export const devLogout = () => client.devLogout();
