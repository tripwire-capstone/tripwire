
// Links between screens. Use these instead of writing URLs by hand, so every page links the same way.
//
// Tripwire detail reads these optional query parameters:
//   ?tab=events|runs|settings  which tab is open (default events)
//   ?cluster=<clusterId>       the selected cluster (filters the chart and the events table)
//   ?event=<eventId>           an event to open in the side panel
//   ?pastHours=168 or ?startDate=&endDate=   the time range (see timeRange.js)
// Read them on the detail page with: const [params] = useSearchParams(); params.get('cluster')
//
// The Traces page reads ?view=conversations, ?trace=<id> (a trace to open), ?session=<id> (one
// conversation) and the range.

//
// A project's pages live under /p/<Laminar project id>/ (projectBase in src/api/project.js). These
// links stay in the project the page is on; projectUrl(id) goes to another one.

import { projectBase } from '../api/project';

export const projectUrl = (projectId) => `${projectBase(projectId)}/`;
export const homeUrl = () => `${projectBase()}/`;
export const tripwireListUrl = () => `${projectBase()}/signals`;
// The Traces page. Optional: `view: 'conversations'` groups it by conversation; `traceId` (Tripwire's)
// opens that trace's panel; `sessionId` shows one conversation; `range` keeps the time range.
export function tracesUrl({ view, traceId, sessionId, range } = {}) {
  const params = new URLSearchParams();
  if (view && view !== 'traces') params.set('view', view);
  if (traceId) params.set('trace', traceId);
  if (sessionId) params.set('session', sessionId);
  if (range?.absolute) { params.set('startDate', range.start); params.set('endDate', range.end); }
  else if (range) params.set('pastHours', String(range.hours));
  const query = params.toString();
  return `${projectBase()}/traces${query ? `?${query}` : ''}`;
}
export const newTripwireUrl = () => `${projectBase()}/signals/new`;
export const settingsUrl = (section) =>
  `${projectBase()}/settings${section && section !== 'project' ? `?section=${section}` : ''}`;
export const membersUrl = () => `${projectBase()}/members`;
export const devUrl = () => `${projectBase()}/dev`; // dev view
// A project's agent setup prompt (the current one's, or `projectId`'s).
export const projectSetupUrl = (projectId) => `${projectBase(projectId)}/setup`;
// Outside any project: first-time setup, and the page Laminar's sign-in sends people to.
export const setupUrl = () => '/setup';
export const signInUrl = () => '/signin';
// Where the install script's sign-in code is approved (the script opens it).
export const deviceUrl = () => '/device';

// `range` (optional): a range from rangeFromParams(), so the signal page opens on the same time range.
export function tripwireUrl(tripwireId, { tab, clusterId, eventId, range } = {}) {
  const params = new URLSearchParams();
  if (tab && tab !== 'events') params.set('tab', tab);
  if (clusterId) params.set('cluster', clusterId);
  if (eventId) params.set('event', eventId);
  if (range?.absolute) { params.set('startDate', range.start); params.set('endDate', range.end); }
  else if (range) params.set('pastHours', String(range.hours));
  const query = params.toString();
  return `${projectBase()}/signals/${tripwireId}${query ? `?${query}` : ''}`;
}


