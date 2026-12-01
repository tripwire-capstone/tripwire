import { createContext, useContext, useEffect } from 'react';
import { Navigate, Outlet, useLocation, useParams } from 'react-router-dom';
import { defaultProject, findProject, rememberProject, setCurrentProject } from '../api';
import { SessionWait, useSession } from './Session';
import { projectUrl, setupUrl } from './links';

// The project a page is on, from the address: /p/<Laminar project id>/... . Pages read it with
// useCurrentProject(); the API client and links.js read it from src/api/project.js.
const ProjectContext = createContext(null);

// { workspace, project }: the workspace (with the caller's role) and the project ({ id, name }).
export const useCurrentProject = () => useContext(ProjectContext);

// Where people land before any setup, or with nothing they can open.
const toSetup = () => <Navigate to={setupUrl()} replace />;

// "/" and addresses from before projects were in the address ("/signals/12"): the same page in the
// project the app opens on (the last one used, else the first).
export function OpenDefaultProject() {
  const session = useSession();
  const { pathname, search } = useLocation();
  if (session.status !== 'ready') return <SessionWait session={session} />;
  const id = defaultProject(session.data);
  if (!id) return toSetup();
  return <Navigate to={`${projectUrl(id)}${pathname.replace(/^\//, '')}${search}`} replace />;
}

// Around every page of a project. Sets the current project before the pages render, and keys them
// by it, so switching projects reloads every page's data.
export function ProjectScope() {
  const session = useSession();
  const { projectId } = useParams();
  const known = session.status === 'ready' && Boolean(findProject(session.data, projectId).project);

  useEffect(() => {
    if (known) rememberProject(projectId);
  }, [known, projectId]);

  if (session.status !== 'ready') return <SessionWait session={session} />;
  const current = findProject(session.data, projectId);
  if (!current.project) {
    // Not in any of the caller's workspaces, deleted, or never there: open their default project.
    const fallback = defaultProject(session.data);
    return fallback && fallback !== projectId ? <Navigate to={projectUrl(fallback)} replace /> : toSetup();
  }

  setCurrentProject(projectId);
  return (
    <ProjectContext.Provider value={current}>
      <Outlet key={projectId} />
    </ProjectContext.Provider>
  );
}
