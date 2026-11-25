import * as client from "./client";
import * as laminar from "./laminar";
import { agentFromApi, setupFromApi } from "./adapt";
import { LOCAL, lastProject } from "./project";

// Who is using the app, and what they can open. Loaded once when the app opens (SessionProvider)
// and again after something changes (a project created, a key saved).
//
// On AWS the load balancer has already logged the user in with Cognito. Laminar keeps its own
// session, so this signs them in to Laminar with the same email (always that email: one person is
// one Laminar user), then lists their workspaces, each one's projects, and their role in it.
// Locally ("auth off") there's no login and no Laminar session: the projects are the connected ones.
//
// Locally with the pretend login on and nobody logged in, returns { needsLogin: true } instead.
//
// Returns { auth, email, dev, setup, workspaces } where
//   setup       { connected, setupBy, projects }   (projects: Laminar ids Tripwire is connected to)
//   workspaces  [{ id, name, role, projects: [{ id, name, connected }] }]   ([] when auth is off)
export async function loadSession() {
  let me;
  try {
    me = await client.getMe();
  } catch (error) {
    const devLogin = error.status === 401 ? await client.getDevLogin().catch(() => null) : null;
    if (devLogin?.enabled) return { needsLogin: true, anyEmail: devLogin.any_email };
    throw error;
  }
  const setup = await client.getSetup().then(setupFromApi);
  if (me.auth !== "cognito") return { auth: "off", email: null, dev: false, setup, workspaces: [] };

  let user = await laminar.currentUser().catch(() => null);
  if (user?.email?.toLowerCase() !== me.email) {
    await laminar.signIn(me.email);
    user = await laminar.currentUser();
    // Without this check a refused cookie would send the user round Laminar's sign-in forever.
    if (user?.email?.toLowerCase() !== me.email) throw new Error("Couldn't sign you in to Laminar.");
  }

  const connected = new Set(setup.projects);
  const workspaces = await Promise.all((await laminar.listWorkspaces()).map(async (workspace) => {
    const [projects, users] = await Promise.all([
      laminar.listProjects(workspace.id),
      laminar.listUsers(workspace.id).catch(() => []),
    ]);
    const role = users.find((u) => u.email?.toLowerCase() === me.email)?.role ?? "member";
    return {
      id: workspace.id,
      name: workspace.name,
      role,
      projects: projects.map((p) => ({ id: p.id, name: p.name, connected: connected.has(p.id) })),
    };
  }));
  return { auth: "cognito", email: me.email, dev: me.dev, setup, workspaces };
}

// ------------------------------------------------------------------ reading the session

export const canManage = (workspace) => workspace?.role === "owner" || workspace?.role === "admin";
// Creating workspaces is for owners (the person who set the deploy up owns every workspace).
export const canCreateWorkspace = (data) => data.workspaces.some((w) => w.role === "owner");

// { workspace, project } for a Laminar project id, or {} when the user can't see it.
export function findProject(data, id) {
  for (const workspace of data.workspaces) {
    const project = workspace.projects.find((p) => p.id === id);
    if (project) return { workspace, project };
  }
  return {};
}

// Where the app opens: the last project used if it's still there, else the first connected project
// of the first workspace that has one, else any of their projects. Locally, the first connected
// project (LOCAL if it has no id). null: nothing to open yet (setup comes first).
export function defaultProject(data) {
  if (data.auth !== "cognito") return data.setup.projects[0] ?? LOCAL;
  const last = lastProject();
  if (last && findProject(data, last).project?.connected) return last;
  for (const workspace of data.workspaces) {
    const project = workspace.projects.find((p) => p.connected);
    if (project) return project.id;
  }
  // Nothing connected in their workspaces yet: a project they can connect (or ask to have connected).
  return data.workspaces.find((w) => w.projects.length)?.projects[0].id ?? null;
}

// ------------------------------------------------------------------ creating and connecting

// The setup steps shared by first-time setup, "Create workspace", "Create project" and "Connect to
// Tripwire": make what's missing in Laminar, make the two keys, connect Tripwire. `done` holds what
// earlier attempts already made, so trying again after a failure doesn't make a second workspace,
// project or key. onStep(name) reports progress: "workspace", "keys", "connect".
//
//   { workspaceName, projectName }      a new workspace and its first project
//   { workspace, projectName }          a new project in an existing workspace
//   { projectId }                       an existing Laminar project (made in Laminar itself)
//
// Returns what was made ({ workspaceId, projectId, ... }); on failure the error carries it as .created.
export async function runSetup({ workspace, workspaceName, projectName, projectId }, done, onStep) {
  const created = { projectId, ...done };
  try {
    onStep("workspace");
    if (!created.projectId) {
      if (workspace) {
        const project = await laminar.createProject(workspace.id, projectName);
        created.workspaceId = workspace.id;
        created.projectId = project.id;
      } else {
        const result = await laminar.createWorkspace(workspaceName, projectName);
        created.workspaceId = result.id;
        created.projectId = result.projectId;
      }
    }
    onStep("keys");
    if (!created.fullKey) created.fullKey = (await laminar.createApiKey(created.projectId, "tripwire", false)).value;
    if (!created.ingestKey) created.ingestKey = (await laminar.createApiKey(created.projectId, "agent-ingest", true)).value;
    onStep("connect");
    await client.connectProject(created.fullKey, created.ingestKey);
  } catch (error) {
    error.created = created;
    throw error;
  }
  return created;
}

// A project's agent setup prompt values.
export const loadAgent = (projectId) => client.getAgent(projectId).then(agentFromApi);

// For projects connected before the setup page: a new ingest-only key for the agent prompt.
export async function createAgentKey(projectId) {
  const key = await laminar.createApiKey(projectId, "agent-ingest", true);
  return client.saveAgentKey(projectId, key.value).then(agentFromApi);
}

// The pretend login of local development.
export const devLogin = (email, password) => client.devLogin(email, password);
export const devLogout = () => client.devLogout();
