import { browserZone } from "../components/format";
import { BASE_PATH } from "../basePath";
import { currentProjectId } from "./project";

// Raw calls to the Tripwire API. Pages don't use this file directly: they use src/api/index.js.

export class ApiError extends Error {
  constructor(status, detail) {
    super(Array.isArray(detail) ? detail.join("; ") : String(detail));
    this.status = status; // 0 when the API couldn't be reached at all
    this.detail = detail; // a list of problems for a 422, otherwise a sentence
  }
}

async function request(method, path, body, project = currentProjectId()) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  // Which project the call is about (the backend's projects.py): the one the page is on.
  if (project) headers["X-Tripwire-Project"] = project;
  let res;
  try {
    res = await fetch(`${BASE_PATH}api${path}`, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Can't reach the API. Is the backend running?");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data?.detail ?? res.statusText);
  return data;
}

// Pages use the mock's time format: UTC without a zone ("2026-11-11T09:30:00"). The API wants a zone.
const utc = (time) => (/Z|[+-]\d\d:\d\d$/.test(time) ? time : `${time}Z`);

// A query string from a range and extra parameters; empty values are left out.
function query(range, extra = {}) {
  const params = new URLSearchParams();
  if (range?.start) params.set("since", utc(range.start));
  if (range?.end) params.set("until", utc(range.end));
  for (const [key, value] of Object.entries(extra)) {
    if (value !== null && value !== undefined && value !== "") params.set(key, value);
  }
  return params.toString();
}

export const listSignals = (range) => request("GET", `/signals?${query(range)}`);
export const getSignal = (id) => request("GET", `/signals/${id}`);
// Every version of a signal, newest first, each with `changed` (fields that differ from the one before).
export const listVersions = (id) => request("GET", `/signals/${id}/versions`);
// filters: { severity, cluster, q, offset, limit }. Returns { total, events }.
export const listEvents = (id, range, filters) =>
  request("GET", `/signals/${id}/events?${query(range, filters)}`);
// filters: { severity, cluster, q }. Returns [{ bucket, cluster_id, events }].
export const countEvents = (id, range, bucketMinutes, filters) =>
  request("GET", `/signals/${id}/event-counts?${query(range, { ...filters, bucket_minutes: bucketMinutes, tz: browserZone() })}`);
// filters: { status, source, outcome, q, offset, limit }. Returns { total, runs }.
export const listRuns = (id, range, filters) =>
  request("GET", `/signals/${id}/runs?${query(range, filters)}`);
export const countRuns = (id, range, bucketMinutes, filters) =>
  request("GET", `/signals/${id}/run-counts?${query(range, { ...filters, bucket_minutes: bucketMinutes, tz: browserZone() })}`);
// One event with its signal and its version's field names: for an event panel opened outside its signal's list.
export const getEvent = (eventId) => request("GET", `/events/${eventId}`);
// An event's trace, read live from Laminar: { laminar_trace_id, spans, earlier_turns }.
export const getEventTrace = (eventId) => request("GET", `/events/${eventId}/trace`);
// The Traces page. filters: { signals ("fired" | "none"), status, user_id, session_id, q, offset, limit }.
// Returns { total, traces }; each trace has its previews and the signals that fired on it.
export const listTraces = (range, filters) => request("GET", `/traces?${query(range, filters)}`);
export const countTraces = (range, bucketMinutes, filters) =>
  request("GET", `/traces/counts?${query(range, { ...filters, bucket_minutes: bucketMinutes, tz: browserZone() })}`);
export const getTrace = (id) => request("GET", `/traces/${id}`);
// The Traces page by conversation. filters: { signals, user_id, session_id, q, offset, limit }. Returns { total, conversations }.
export const listConversations = (range, filters) => request("GET", `/conversations?${query(range, filters)}`);
// One whole conversation read live from Laminar: { session_id, turns: [{ trace_id, spans, ... }], earlier_turns_left_out }.
export const getConversationSpans = (sessionId) =>
  request("GET", `/conversations/spans?${query(null, { session_id: sessionId })}`);
// One trace read live from Laminar, every span its events cited marked: same shape as getEventTrace.
export const getTraceSpans = (id) => request("GET", `/traces/${id}/spans`);
export const listClusters = (id, range) => request("GET", `/signals/${id}/clusters?${query(range)}`);
export const getOverview = (range, bucketMinutes) =>
  request("GET", `/overview?${query(range, { bucket_minutes: bucketMinutes, tz: browserZone() })}`);
// The built-in signal templates (signals/backend/tripwire/signal_templates/), in display order.
export const listTemplates = () => request("GET", "/templates");
export const listModels = () => request("GET", "/models");
export const checkModel = (model) => request("POST", "/models/check", { model });
export const createSignal = (body) => request("POST", "/signals", body);
export const editSignal = (id, body) => request("PUT", `/signals/${id}`, body);
export const setActive = (id, active) =>
  request("PATCH", `/signals/${id}`, { active });
export const testRun = (laminarTraceId, definition) =>
  request("POST", "/test-run", {
    laminar_trace_id: laminarTraceId,
    definition,
  });
// Settings: kind is "laminar" or "openai". Responses carry hints only, never a key.
export const getSettings = () => request("GET", "/settings");
export const setKey = (kind, apiKey) => request("PUT", `/settings/${kind}`, { api_key: apiKey });
export const clearKey = (kind) => request("DELETE", `/settings/${kind}`);
// Slack: responses carry a hint of the webhook, never the URL.
export const getSlack = () => request("GET", "/settings/slack");
export const setSlack = (webhookUrl) => request("PUT", "/settings/slack", { webhook_url: webhookUrl });
export const clearSlack = () => request("DELETE", "/settings/slack");
// Who is logged in: { auth: "cognito" | "off", email, dev }. "off" when running locally.
export const getMe = () => request("GET", "/me");
// The pretend login of local development (TRIPWIRE_DEV_LOGIN in the backend's .env).
export const getDevLogin = () => request("GET", "/dev-login");
export const devLogin = (email, password) => request("POST", "/dev-login", { email, password });
export const devLogout = () => request("DELETE", "/dev-login");
// Setup: is anything set up, who the account owner is, the live projects. Without a login, a
// project made in Laminar is connected with two pasted keys.
export const getSetup = () => request("GET", "/setup");
export const connectProject = (laminarKey, ingestKey) =>
  request("POST", "/setup", { laminar_api_key: laminarKey, ingest_api_key: ingestKey });
// A project's agent setup prompt values, and a new agent key for it (made by Tripwire in Laminar).
export const getAgent = (project) => request("GET", "/setup/agent", undefined, project);
export const makeAgentKey = (project) => request("POST", "/setup/agent-key", undefined, project);
// Workspaces and projects (Tripwire's own). `project` is a project's Laminar id.
export const getWorkspaces = () => request("GET", "/workspaces");
export const createWorkspace = (name, projectName) =>
  request("POST", "/workspaces", { name, project_name: projectName });
export const renameWorkspace = (workspaceId, name) => request("PATCH", `/workspaces/${workspaceId}`, { name });
export const createProject = (workspaceId, name) => request("POST", `/workspaces/${workspaceId}/projects`, { name });
export const renameProject = (project, name) => request("PATCH", "/project", { name }, project);
export const deleteProject = (project, confirmName) =>
  request("DELETE", "/project", { confirm_name: confirmName }, project);
// The install script's sign-in, approved in the browser (for `project`).
export const getSignIn = (code) => request("GET", `/sign-ins/${encodeURIComponent(code)}`);
export const approveSignIn = (code, project) =>
  request("POST", `/sign-ins/${encodeURIComponent(code)}/approve`, undefined, project);
export const denySignIn = (code) => request("POST", `/sign-ins/${encodeURIComponent(code)}/deny`);
// Members (AWS, or the pretend login). Each returns the workspace's new list.
export const getMembers = (workspaceId) => request("GET", `/members?workspace_id=${encodeURIComponent(workspaceId)}`);
export const inviteMember = (workspaceId, email, role) =>
  request("POST", "/members", { workspace_id: workspaceId, email, role });
export const setMemberRole = (workspaceId, email, role) =>
  request("PATCH", `/members/${encodeURIComponent(email)}/role`, { workspace_id: workspaceId, role });
export const removeMember = (workspaceId, email) =>
  request("DELETE", `/members/${encodeURIComponent(email)}?workspace_id=${encodeURIComponent(workspaceId)}`);
