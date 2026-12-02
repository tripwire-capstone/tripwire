import { useEffect, useState } from "react";
import * as client from "./client";
import {
  clustersFromApi,
  eventCountsFromApi,
  eventDetailFromApi,
  eventPageFromApi,
  overviewFromApi,
  runCountsFromApi,
  runFiltersToApi,
  runPageFromApi,
  membersFromApi,
  modelsFromApi,
  settingsFromApi,
  signalFromApi,
  slackFromApi,
  summaryFromApi,
  templateFromApi,
  traceFromApi,
  tracePageFromApi,
  traceCountsFromApi,
  traceRowFromApi,
  conversationPageFromApi,
  conversationSpansFromApi,
  versionFromApi,
} from "./adapt";

// Loads data when the page opens or a dependency changes. Returns { data, error, loading, reload }.
function useApi(load, deps) {
  const [state, setState] = useState({
    data: null,
    error: null,
    loading: true,
  });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let current = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    load().then(
      (data) => current && setState({ data, error: null, loading: false }),
      (error) => current && setState({ data: null, error, loading: false }),
    );
    // An answer that arrives after the page moved on (another signal, another range) is ignored.
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);
  return { ...state, reload: () => setVersion((v) => v + 1) };
}

// `range` is { start, end } as rangeFromParams() returns it. Keep it stable between renders,
// or the page reloads forever.
export const useSignals = (range) =>
  useApi(
    () => client.listSignals(range).then((rows) => rows.map(summaryFromApi)),
    [range?.start, range?.end],
  );

export const useSignal = (id) =>
  useApi(() => client.getSignal(id).then(signalFromApi), [id]);

// A signal's versions, newest first (Settings → Versions).
export const useVersions = (id) =>
  useApi(() => client.listVersions(id).then((rows) => rows.map(versionFromApi)), [id]);

// `filters` is a plain object of strings and numbers; its values are the dependencies.
const valuesOf = (filters) => Object.values(filters ?? {});

// { total, events }: one page of events matching `filters` ({ severity, cluster, q, offset, limit }).
export const useEvents = (id, range, filters) =>
  useApi(
    () => client.listEvents(id, range, filters).then((page) => eventPageFromApi(page, id)),
    [id, range?.start, range?.end, ...valuesOf(filters)],
  );

// Events per bucket and cluster, with the same filters as useEvents (no paging).
export const useEventCounts = (id, range, bucketMinutes, filters) =>
  useApi(
    () => client.countEvents(id, range, bucketMinutes, filters).then(eventCountsFromApi),
    [id, range?.start, range?.end, bucketMinutes, ...valuesOf(filters)],
  );

// { total, runs }: one page of runs. Filters use the page's words (status "completed", source "trigger").
export const useRuns = (id, range, filters) =>
  useApi(
    () => client.listRuns(id, range, runFiltersToApi(filters ?? {})).then((page) => runPageFromApi(page, id)),
    [id, range?.start, range?.end, ...valuesOf(filters)],
  );

// Finished runs per bucket: { bucket, event, noEvent, failed }.
export const useRunCounts = (id, range, bucketMinutes, filters) =>
  useApi(
    () => client.countRuns(id, range, bucketMinutes, runFiltersToApi(filters ?? {})).then(runCountsFromApi),
    [id, range?.start, range?.end, bucketMinutes, ...valuesOf(filters)],
  );

// { events, clusteredEvents, clusters: [{ id, name, count, problemCount, ... }] } in the range.
export const useClusters = (id, range) =>
  useApi(() => client.listClusters(id, range).then(clustersFromApi), [id, range?.start, range?.end]);

// Everything Home shows.
export const useOverview = (range, bucketMinutes) =>
  useApi(
    () => client.getOverview(range, bucketMinutes).then(overviewFromApi),
    [range?.start, range?.end, bucketMinutes],
  );

// The New signal form's template tiles.
export const useTemplates = () =>
  useApi(() => client.listTemplates().then((rows) => rows.map(templateFromApi)), []);

// The signal form's model picker: the curated models with prices, and the deployment's default.
export const useModels = () => useApi(() => client.listModels().then(modelsFromApi), []);

// The Settings page and the "not connected yet" banner. The layout loads it once and shares it with
// the Settings page (useOutletContext), so saving a key updates the banner too.
export const useSettings = () => useApi(() => client.getSettings().then(settingsFromApi), []);

// Settings → Slack.
export const useSlack = () => useApi(() => client.getSlack().then(slackFromApi), []);

// The Members page. Null workspace (not loaded yet) loads nothing.
export const useMembers = (workspaceId) =>
  useApi(() => (workspaceId ? client.getMembers(workspaceId).then(membersFromApi) : Promise.resolve(null)), [workspaceId]);

// { total, traces }: one page of the Traces page. filters: { signals, status, user_id, session_id, q, offset, limit }.
export const useTraces = (range, filters) =>
  useApi(
    () => client.listTraces(range, filters).then(tracePageFromApi),
    [range?.start, range?.end, ...valuesOf(filters)],
  );

// [{ bucket, traces, withProblems }]: the Traces page's bar chart. Same filters as useTraces, minus paging.
export const useTraceCounts = (range, bucketMinutes, filters) =>
  useApi(
    () => client.countTraces(range, bucketMinutes, filters).then(traceCountsFromApi),
    [range?.start, range?.end, bucketMinutes, ...valuesOf(filters)],
  );

// { total, conversations }: the Traces page grouped by conversation. filters: { signals, user_id, q, offset, limit }.
export const useConversations = (range, filters) =>
  useApi(
    () => client.listConversations(range, filters).then(conversationPageFromApi),
    [range?.start, range?.end, ...valuesOf(filters)],
  );

// One Traces page row (its previews and signals), or null when none is open.
export const useTrace = (id) =>
  useApi(() => (id == null ? Promise.resolve(null) : client.getTrace(id).then(traceRowFromApi)), [id]);

// ---- traces read live from Laminar, remembered until the page reloads
// Opening a trace asks Laminar once; opening it again (here, or from the other place that shows it)
// reuses the answer. Kept by Laminar trace ID without evidence flags, because they depend on where it's
// opened: an event flags its own spans, the Traces page every event's. They're applied on each open.
const MAX_REMEMBERED_TRACES = 50;
const rememberedTraces = new Map();

function remember(laminarTraceId, trace) {
  rememberedTraces.delete(laminarTraceId);
  rememberedTraces.set(laminarTraceId, trace);
  if (rememberedTraces.size > MAX_REMEMBERED_TRACES) {
    rememberedTraces.delete(rememberedTraces.keys().next().value); // the oldest
  }
}

const withEvidence = (trace, spanIds) => {
  const evidence = new Set(spanIds ?? []);
  return { ...trace, spans: trace.spans.map((s) => ({ ...s, evidence: evidence.has(s.span_id) })) };
};

function useLiveTrace(laminarTraceId, load, evidenceSpanIds) {
  return useApi(async () => {
    if (laminarTraceId == null) return null;
    let trace = rememberedTraces.get(laminarTraceId);
    if (!trace) {
      trace = await load();
      remember(laminarTraceId, trace); // failures aren't remembered, so "Try again" asks Laminar again
    }
    return traceFromApi(withEvidence(trace, evidenceSpanIds));
  }, [laminarTraceId, (evidenceSpanIds ?? []).join(",")]);
}

// A whole conversation for the Traces page's conversation panel, or null when none is open. Remembered
// like traces (until the page reloads); a conversation's evidence doesn't depend on where it's opened.
const MAX_REMEMBERED_CONVERSATIONS = 20;
const rememberedConversations = new Map();

export const useConversationSpans = (sessionId) =>
  useApi(async () => {
    if (sessionId == null) return null;
    let conversation = rememberedConversations.get(sessionId);
    if (!conversation) {
      conversation = await client.getConversationSpans(sessionId);
      rememberedConversations.set(sessionId, conversation);
      if (rememberedConversations.size > MAX_REMEMBERED_CONVERSATIONS) {
        rememberedConversations.delete(rememberedConversations.keys().next().value);
      }
    }
    return conversationSpansFromApi(conversation);
  }, [sessionId]);

// One event by ID with its signal and field names, or null when id is null.
export const useEvent = (id) =>
  useApi(() => (id == null ? Promise.resolve(null) : client.getEvent(id).then(eventDetailFromApi)), [id]);

// An event's trace for the event panel (`event` from useEvents), or null when no event is open.
// reload() is "Try again".
export const useEventTrace = (event) =>
  useLiveTrace(event?.traceId, () => client.getEventTrace(event.id), event?.spanIds);

// A Traces page row's whole trace (`trace` from useTraces or useTrace), or null when none is open.
export const useTraceSpans = (trace) =>
  useLiveTrace(trace?.laminarTraceId, () => client.getTraceSpans(trace.id), trace?.evidenceSpanIds);
