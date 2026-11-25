import { createContext, useContext, useEffect } from 'react';
import { Navigate, Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { LOCAL, defaultProject, findProject, lastProject, rememberProject, setCurrentProject } from '../api';
import ConnectProject from '../pages/ConnectProject';
import { SessionWait, useSession } from './Session';
import { projectUrl, setupUrl } from './links';

// The project a page is on, from the address: /p/<Laminar project id>/... . Pages read it with
// useCurrentProject(); the API client and links.js read it from src/api/project.js.
const ProjectContext = createContext(null);

// { workspace, project }: the workspace is null and the project's name unknown locally (no login).
export const useCurrentProject = () => useContext(ProjectContext);

// Where people land before any setup, or with nothing they can open.
const toSetup = () => <Navigate to={setupUrl()} replace />;

// "/" and addresses from before projects were in the address ("/signals/12"): the same page in the
// project the app opens on (the last one used, else the first).
export function OpenDefaultProject() {
  const session = useSession();
  const { pathname, search } = useLocation();
  if (session.status !== 'ready') return <SessionWait session={session} />;
  const id = needsSetup(session.data) ? null : defaultProject(session.data);
  if (!id) return toSetup();
  return <Navigate to={`${projectUrl(id)}${pathname.replace(/^\//, '')}${search}`} replace />;
}

// Logged in, with nothing connected yet or no workspace: first-time setup (or "ask to be invited").
function needsSetup(data) {
  return data.auth === 'cognito' && (!data.setup.connected || data.workspaces.length === 0);
}

// Around every page of a project. Sets the current project before the pages render, and keys them
// by it, so switching projects reloads every page's data.
export function ProjectScope() {
  const session = useSession();
  const { projectId } = useParams();
  const navigate = useNavigate();
  const data = session.status === 'ready' ? session.data : null;
  const workspaceId = data && findProject(data, projectId).workspace?.id;

  // Opening a project here makes it Laminar's last project too (shared cookies, src/api/project.js).
  useEffect(() => {
    if (workspaceId) rememberProject(projectId, workspaceId);
  }, [projectId, workspaceId]);

  // After a refresh (coming back to the tab): if a project was picked in Laminar meanwhile, follow it.
  // Runs after the effect above, so opening a project here never counts as a switch in Laminar.
  useEffect(() => {
    if (!data || data.auth !== 'cognito') return;
    const picked = lastProject();
    if (picked && picked !== projectId && findProject(data, picked).project) navigate(projectUrl(picked));
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  if (session.status !== 'ready') return <SessionWait session={session} />;
  if (needsSetup(data)) return toSetup();

  let current;
  if (data.auth === 'cognito') {
    const { workspace, project } = findProject(data, projectId);
    if (!project) {
      // Not in any of the user's workspaces (or gone): open their default project instead.
      const fallback = defaultProject(data);
      return fallback && fallback !== projectId ? <Navigate to={projectUrl(fallback)} replace /> : toSetup();
    }
    current = { workspace, project };
  } else {
    const known = projectId === LOCAL || data.setup.projects.includes(projectId);
    if (!known) return <Navigate to={projectUrl(defaultProject(data))} replace />;
    current = { workspace: null, project: { id: projectId, name: null, connected: true } };
  }

  setCurrentProject(projectId);
  if (!current.project.connected) {
    return (
      <ProjectContext.Provider value={current}>
        <ConnectProject key={projectId} />
      </ProjectContext.Provider>
    );
  }
  return (
    <ProjectContext.Provider value={current}>
      <Outlet key={projectId} />
    </ProjectContext.Provider>
  );
}
