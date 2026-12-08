// Turns API responses into the shapes the pages were built on, and form values into API bodies.
// When the API changes, this is the one file to update.

// API times -> the pages' format: UTC without a zone ("2026-11-11T22:30:43"), which formatTime,
// rangeFromParams and the charts expect. Converts any offset to UTC first: the API sends times in
// the database's time zone, which is UTC in Docker but not on every machine ("15:00:00-08:00").
const pageTime = (iso) => (iso ? new Date(iso).toISOString().slice(0, 19) : null);

const kindOf = (template) => (template ? "preset" : "custom");
const statusOf = (active) => (active ? "active" : "paused");

// One row of the Signals list.
export function summaryFromApi(s) {
  return {
    id: s.id,
    name: s.name,
    kind: kindOf(s.template),
    templateId: s.template,
    status: statusOf(s.active),
    createdAt: pageTime(s.created_at),
    events: s.events,
    problemEvents: s.problem_events,
    runs: s.runs,
    lastEventAt: pageTime(s.last_event_at),
    clusters: s.clusters, // clusters with events in the range
    activity: s.activity, // events per slice of the range, oldest first (24 slices)
  };
}

// A signal with its current version, as the signal page and the edit form use it.
export function signalFromApi(s) {
  return {
    id: s.id,
    name: s.name,
    kind: kindOf(s.template),
    templateId: s.template,
    status: statusOf(s.active),
    createdAt: pageTime(s.created_at),
    instruction: s.instruction,
    criticalGuidance: s.critical_guidance,
    model: s.model,
    versionNumber: s.version_number,
    payloadFields: s.output_schema.map((f) => ({
      name: f.name,
      type: f.type,
      description: f.description,
      choices: f.choices ?? [],
      nullable: f.nullable,
    })),
    filters: s.filters.map((f) => ({
      field: f.field,
      operator: f.op,
      value: f.value,
    })),
    trigger: "trace",
    spanName: "",
    sampling: 100,
  };
}

// One saved version of a signal (Settings → Versions). Fields keep the API's stored form, since the
// Versions view shows them as they were saved (the schema and filters as JSON, like Laminar).
export function versionFromApi(v) {
  return {
    number: v.version_number,
    createdAt: pageTime(v.created_at),
    changed: v.changed, // API field names: name, instruction, output_schema, filters, critical_guidance, model
    fields: {
      name: v.name,
      instruction: v.instruction,
      output_schema: v.output_schema,
      filters: v.filters,
      critical_guidance: v.critical_guidance,
      model: v.model,
    },
  };
}

export function eventFromApi(e, signalId) {
  return {
    id: e.id,
    tripwireId: signalId,
    runId: e.run_id,
    findingIndex: e.finding_index,
    severity: e.severity,
    payload: e.payload,
    evidenceLabels: e.evidence_labels,
    spanIds: e.span_ids, // the spans this event cites, flagged in its trace
    traceId: e.laminar_trace_id,
    laminarUrl: e.laminar_url,
    conversationId: e.session_id,
    time: pageTime(e.trace_ended_at), // when the turn happened
    createdAt: pageTime(e.created_at), // when the judge found it
    versionNumber: e.version_number,
    model: e.version_model, // the model its version asked for (what the picker showed)
    exactModel: e.model, // what OpenAI reported, often a dated snapshot; null until the run finishes
    source: e.source,
    clusterId: e.cluster_id,
    appVersion: null, // not stored yet (FEATURES.appVersions)
    excerpt: null, // not in the API; the trace is one click away in Laminar
  };
}

// One event from GET /events/{id}: the list's shape plus its signal and its version's field names.
export function eventDetailFromApi(e) {
  return { ...eventFromApi(e, e.signal_id), signalName: e.signal_name, fields: e.fields };
}

const RUN_STATUS = {
  done: "completed",
  failed: "failed",
  pending: "pending",
  running: "running",
};

export function runFromApi(r, signalId) {
  return {
    id: r.id,
    tripwireId: signalId,
    status: RUN_STATUS[r.status] ?? r.status,
    source: r.source === "live" ? "trigger" : "backfill",
    events: r.events,
    eventId: null, // a run can have several events; the Runs tab shows the count
    attempts: r.attempts,
    model: r.version_model, // the model its version asked for (what the picker showed)
    exactModel: r.model, // what OpenAI reported, often a dated snapshot; null until the run finishes
    cost: r.cost_usd,
    error: r.last_error,
    traceId: r.laminar_trace_id,
    laminarUrl: r.laminar_url,
    time: pageTime(r.finished_at ?? r.created_at),
    versionNumber: r.version_number,
    clusterId: null,
  };
}

// The form's saved values (TripwireForm's onSubmit) -> the API's signal definition.
export function definitionToApi(values) {
  return {
    name: values.name,
    instruction: values.instruction,
    output_schema: values.payloadFields.map((f) => ({
      name: f.name,
      type: f.type,
      description: f.description,
      ...(f.type === "enum" ? { choices: f.choices } : {}),
      ...(f.nullable !== undefined ? { nullable: f.nullable } : {}),
    })),
    filters: values.filters.map((f) => ({
      field: f.field,
      op: f.op,
      value: f.value,
    })),
    // Blank on a new signal = the deployment's default model. (The form never sends a blank edit.)
    ...(values.model ? { model: values.model } : {}),
  };
}

// The model picker's list: { models: [{ id, inputPer1m, outputPer1m }], defaultModel, pricesAsOf }.
export function modelsFromApi(m) {
  return {
    models: m.models.map(modelPriceFromApi),
    defaultModel: m.default,
    pricesAsOf: m.prices_as_of,
  };
}

const modelPriceFromApi = (m) => ({ id: m.id, inputPer1m: m.input_per_1m, outputPer1m: m.output_per_1m });

// A typed-in model's check: { model, ok, message, retryable, inputPer1m, outputPer1m }.
export function modelCheckFromApi(c) {
  return { ...modelPriceFromApi({ ...c, id: c.model }), model: c.model, ok: c.ok, message: c.message,
           retryable: c.retryable };
}

// A built-in template -> the form's template shape (its fields in the same shape as a signal's).
export function templateFromApi(t) {
  return {
    id: t.id,
    name: t.name,
    shortName: t.short_name,
    icon: t.icon,
    description: t.description,
    instruction: t.instruction,
    payloadFields: t.output_schema.map((f) => ({
      name: f.name,
      type: f.type,
      description: f.description,
      choices: f.choices ?? [],
      nullable: f.nullable,
    })),
  };
}

export const templateToApi = (templateId) =>
  templateId && templateId !== "blank" ? templateId : null;

// The run statuses and sources the pages use -> the API's words, for filters.
const RUN_STATUS_TO_API = { completed: "done", failed: "failed", pending: "pending", running: "running" };
const SOURCE_TO_API = { trigger: "live", backfill: "backfill" };

export const eventPageFromApi = (page, signalId) => ({
  total: page.total,
  events: page.events.map((e) => eventFromApi(e, signalId)),
});

export const runPageFromApi = (page, signalId) => ({
  total: page.total,
  runs: page.runs.map((r) => runFromApi(r, signalId)),
});

// The Runs tab's filters (page words) -> API parameters.
export const runFiltersToApi = ({ status, source, outcome, ...rest }) => ({
  ...rest,
  status: status ? RUN_STATUS_TO_API[status] ?? status : null,
  source: source ? SOURCE_TO_API[source] ?? source : null,
  outcome: outcome || null,
});

// [{ bucket, cluster_id, events }] -> [{ bucket (page time), clusterId, count }]
export const eventCountsFromApi = (rows) =>
  rows.map((r) => ({ bucket: pageTime(r.bucket), clusterId: r.cluster_id, count: r.events }));

// [{ bucket, event, nothing, failed }] -> the chart's names: event, noEvent, failed
export const runCountsFromApi = (rows) =>
  rows.map((r) => ({ bucket: pageTime(r.bucket), event: r.event, noEvent: r.nothing, failed: r.failed }));

// [{ bucket, traces, with_problems }] -> the Traces chart's rows: { bucket, traces, withProblems }
export const traceCountsFromApi = (rows) =>
  rows.map((r) => ({ bucket: pageTime(r.bucket), traces: r.traces, withProblems: r.with_problems }));

export const clustersFromApi = (body) => ({
  events: body.events,
  clusteredEvents: body.clustered_events,
  clusters: body.clusters.map((c) => ({
    id: c.id,
    name: c.name ?? `Cluster ${c.id}`, // named moments after it forms
    count: c.events,
    problemCount: c.problem_events,
    firstEventAt: pageTime(c.first_event_at),
    lastEventAt: pageTime(c.last_event_at),
  })),
});

export const overviewFromApi = (body) => ({
  signals: body.signals.map((s) => ({
    id: s.id,
    name: s.name,
    problemEvents: s.problem_events,
    cost: s.cost_usd,                       // runCost + clusteringCost
    runCost: s.run_cost_usd,
    clusteringCost: s.clustering_cost_usd,
    unpricedRuns: s.unpriced_runs,
    unpricedSummaries: s.unpriced_summaries,
    unpricedClusteringCalls: s.unpriced_clustering_calls,
  })),
  problemClusters: body.problem_clusters.map((c) => ({
    id: c.id,
    name: c.name ?? `Cluster ${c.id}`,
    signalId: c.signal_id,
    signalName: c.signal_name,
    problemEvents: c.problem_events,
  })),
  problemCounts: body.problem_counts.map((r) => ({
    bucket: pageTime(r.bucket),
    signalId: r.signal_id,
    count: r.problem_events,
  })),
  runCounts: runCountsFromApi(body.run_counts),
  pricesAsOf: body.prices_as_of,             // 'YYYY-MM-DD': date of the price list behind the costs
});

// Settings: which key each provider uses. source is "saved" or "missing".
const keyFromApi = (k) => ({ source: k.source, hint: k.hint, unreadable: k.unreadable });

// Slack: connected or not, and how alerts since connecting went. Times are ISO strings.
export const slackFromApi = (s) => ({
  connected: s.configured,
  hint: s.hint, // e.g. "hooks.slack.com/…a1B2": never the webhook URL
  unreadable: s.unreadable, // saved, but the server can't decrypt it: connect again
  connectedAt: s.enabled_at,
  verifiedAt: s.verified_at, // when a message last proved the webhook works
  sent: s.sent,
  retrying: s.retrying,
  failed: s.failed,
  skipped: s.skipped, // repeats of a problem that already alerted
  lastError: s.last_error,
  lastFailedAt: s.last_failed_at,
});

export function settingsFromApi(s) {
  return {
    connected: s.connected, // both keys usable; otherwise the layout shows "not connected yet"
    laminar: { ...keyFromApi(s.laminar), projectId: s.laminar.project_id, projectUrl: s.laminar.project_url },
    openai: keyFromApi(s.openai),
  };
}

// GET /api/setup: is anything set up yet, the account owner, the live projects.
export const setupFromApi = (s) => ({
  connected: s.connected, // first-time setup is done
  owner: s.owner, // the account owner: whom to ask for an invite
  projects: s.projects, // Laminar ids of every live project
});

// GET /api/workspaces: the caller's workspaces and their projects.
export const workspacesFromApi = (w) => ({
  owner: w.owner,
  isOwner: w.is_owner,
  workspaces: w.workspaces.map((x) => ({
    id: x.id,
    name: x.name,
    role: x.role, // the caller's: owner | admin | member
    projects: x.projects.map((p) => ({ id: p.id, name: p.name })),
  })),
});

// GET /api/setup/agent: a project's agent setup prompt values.
export const agentFromApi = (a) => ({
  laminarProjectId: a.laminar_project_id,
  laminarProjectUrl: a.laminar_project_url, // the project's traces in Laminar
  baseUrl: a.base_url,
  httpPort: a.http_port,
  grpcPort: a.grpc_port,
  ingestKey: a.ingest_key, // null: none stored yet
  ingestKeyHint: a.ingest_key_hint,
});

// GET /api/members: the workspace's members and pending invitations.
export const membersFromApi = (m) => ({
  me: m.me,
  myRole: m.my_role,
  canManage: m.can_manage,
  // The account owner first. loggedIn false: invited, hasn't logged in yet.
  members: m.members.map((x) => ({
    email: x.email, role: x.role, invitedBy: x.invited_by, invitedAt: x.invited_at, loggedIn: x.logged_in,
  })),
});

// ------------------------------------------------------------------ an event's trace
// GET /api/events/{id}/trace -> what the event panel's Transcript and Steps views show. Laminar keeps a
// span's input and output in whatever layout the app's library produced, so this is the one place that
// knows those layouts (plain text, chat messages, OpenAI choices, JSON).

const SPAN_TYPE = { LLM: "LLM", TOOL: "Tool" };

// The message objects in a value, or null when it isn't a list of chat messages.
function messagesIn(value) {
  if (!Array.isArray(value) || value.length === 0) return null;
  const messages = value.map((item) => (item && typeof item === "object" && item.message ? item.message : item));
  return messages.every((m) => m && typeof m === "object" && "role" in m) ? messages : null;
}

const contentText = (content) =>
  typeof content === "string" ? content : content == null ? "" : JSON.stringify(content);

// Any input or output as readable text: chat messages as "role: text" lines, other JSON indented.
function displayText(value) {
  if (value == null) return "";
  if (typeof value === "string") return value;
  const messages = messagesIn(value);
  if (messages) return messages.map((m) => `${m.role}: ${messageText(m)}`).join("\n\n");
  return JSON.stringify(value, null, 2);
}

// One chat message's text, with any tool calls it makes as name(arguments) lines.
function messageText(m) {
  const calls = (m.tool_calls ?? []).map((c) => `${c.function?.name ?? "tool"}(${contentText(c.function?.arguments)})`);
  return [contentText(m.content), ...calls].filter(Boolean).join("\n");
}

// One chat message for the Steps view: { role, text, calls }, each call as { name, args }.
function messagePart(m) {
  const calls = (m.tool_calls ?? []).map((c) => ({ name: c.function?.name ?? "tool", args: contentText(c.function?.arguments) }));
  return { role: m.role, text: contentText(m.content), calls };
}

// Any input or output as message parts: one per chat message, or one part with no role for anything else.
function messageParts(value) {
  const messages = messagesIn(value);
  if (messages) return messages.map(messagePart);
  const text = displayText(value);
  return text ? [{ role: null, text, calls: [] }] : [];
}

// What the assistant said in a span's output ("" when it only called tools).
function assistantText(value) {
  if (typeof value === "string") return value.trim();
  const messages = messagesIn(value);
  if (!messages) return "";
  return messages
    .filter((m) => m.role === "assistant" && typeof m.content === "string" && m.content.trim())
    .map((m) => m.content.trim())
    .join("\n\n");
}

// What the user said: the turn's input, or the last user message in a list of messages.
function userText(value) {
  if (typeof value === "string") return value;
  const messages = messagesIn(value);
  const last = messages?.filter((m) => m.role === "user").at(-1);
  return last ? contentText(last.content) : displayText(value);
}

// A span's input split in three, for the Steps view: its system prompt, the earlier messages (both folded),
// and what's new in this step, from the user's latest message on. The system prompt and earlier messages
// are text (null when empty); what's new is a list of { role, text } (role is null for input that isn't chat).
function splitInput(value) {
  const messages = messagesIn(value);
  if (!messages) return { system: null, earlier: null, earlierCount: 0, latest: messageParts(value) };
  const system = messages.filter((m) => m.role === "system");
  const rest = messages.filter((m) => m.role !== "system");
  const cut = Math.max(rest.map((m) => m.role).lastIndexOf("user"), 0);
  const earlier = rest.slice(0, cut);
  return {
    system: system.length ? system.map((m) => contentText(m.content)).join("\n\n") : null,
    earlier: earlier.length ? displayText(earlier) : null,
    earlierCount: earlier.length,
    latest: rest.slice(cut).map(messagePart),
  };
}

// A message the user typed. A user message holding only tool results (how Anthropic's API returns them)
// isn't one.
const typedByUser = (m) => m.role === "user" && !(
  Array.isArray(m.content) && m.content.length > 0 && m.content.every((part) => part?.type === "tool_result")
);

// A message's identity for comparing two calls' inputs: its role and what it says.
const messageKey = (m) => JSON.stringify([m.role, m.content ?? null]);

// The chat messages in an LLM call's input that the comparison below uses, or null when there are none.
// Items without a role are left out: OpenAI's Responses API puts tool calls and their results in the
// input as items of their own ({"type": "function_call"}), and Laminar records embedding calls as LLM
// calls with input [{"content": ...}], which leaves nothing. So are instructions (system, developer):
// apps often change them each turn, for example to add retrieved context.
function chatMessagesIn(value) {
  if (!Array.isArray(value)) return null;
  const messages = value
    .map((item) => (item && typeof item === "object" && item.message ? item.message : item))
    .filter((m) => m && typeof m === "object" && "role" in m && m.role !== "system" && m.role !== "developer");
  return messages.length > 0 ? messages : null;
}

// Does this trace hold more than one back-and-forth? When it does, a later chat call repeats an earlier
// call's messages in full and then adds a message the user typed: the user spoke again inside the same
// trace. Within one back-and-forth only the agent's messages and tool results get added between calls.
// The earlier call must hold something the user typed, and must be repeated in full, so a small first
// call (such as rewriting the question) followed by a main call that carries the chat history isn't a match.
//
// Long agent traces hold hundreds of calls, each repeating the chat so far, so comparing every pair of
// calls would freeze the page. Instead each call's messages are added to a tree, one branch per message,
// where calls that start with the same messages share a path. A call that ends where a later call's path
// passes through is a prefix of it. Each message is turned into a key once: linear in the trace's size.
export function holdsWholeConversation(spans) {
  const ids = new Map();   // message key → a small number
  const idOf = (m) => {
    const key = messageKey(m);
    if (!ids.has(key)) ids.set(key, ids.size);
    return ids.get(key);
  };
  const newNode = () => ({ next: new Map(), endsTypedCall: false });
  const tree = newNode();
  for (const span of spans) {
    if (span.span_type !== "LLM") continue;
    const messages = chatMessagesIn(span.input);
    if (!messages) continue;
    const lastTyped = messages.findLastIndex(typedByUser);
    let node = tree;
    for (let k = 0; k < messages.length; k++) {
      // An earlier call with something the user typed holds exactly this call's first k messages, and
      // this call adds a message the user typed after them.
      if (node.endsTypedCall && lastTyped >= k) return true;
      const id = idOf(messages[k]);
      if (!node.next.has(id)) node.next.set(id, newNode());
      node = node.next.get(id);
    }
    if (lastTyped >= 0) node.endsTypedCall = true;
  }
  return false;
}

function systemPrompt(spans) {
  for (const s of spans) {
    const system = s.span_type === "LLM" ? messagesIn(s.input)?.find((m) => m.role === "system") : null;
    if (system) return contentText(system.content);
  }
  return "";
}

// A row of the Traces page (GET /api/traces, /api/traces/{id}). Previews are null for traces stored
// before the poller kept them, and when the app sent nothing for them.
export function traceRowFromApi(t) {
  return {
    id: t.id,
    laminarTraceId: t.laminar_trace_id,
    name: t.name,
    userId: t.user_id,
    sessionId: t.session_id,
    status: t.status,
    time: pageTime(t.ended_at), // when the turn happened, like every list
    startedAt: pageTime(t.started_at),
    inputPreview: t.input_preview,
    outputPreview: t.output_preview,
    signals: t.signals.map((s) => ({
      signalId: s.signal_id, name: s.name, severity: s.severity, eventIds: s.event_ids,
    })),
    // Every event on the trace, worst severity first: the Events column's dots and the panel's list.
    events: t.events.map((e) => ({ id: e.id, signalId: e.signal_id, signal: e.signal_name, severity: e.severity })),
    evidenceSpanIds: t.evidence_span_ids, // every span any of its events cites
    llmCallOnTop: t.llm_call_on_top, // no @observe step: the judge can't see this trace's reply
    laminarUrl: t.laminar_url,
  };
}

export const tracePageFromApi = (page) => ({
  total: page.total,
  llmCallOnTop: page.llm_call_on_top, // how many of the matching traces have no @observe step
  traces: page.traces.map(traceRowFromApi),
});

// A row of the Traces page grouped by conversation (GET /api/conversations).
export const conversationPageFromApi = (page) => ({
  total: page.total,
  conversations: page.conversations.map((c) => ({
    sessionId: c.session_id,
    userId: c.user_id,
    traces: c.traces,
    startedAt: pageTime(c.started_at),
    lastActivity: pageTime(c.last_activity),
    firstInput: c.first_input,
    signals: c.signals.map((s) => ({ signalId: s.signal_id, name: s.name, severity: s.severity, events: s.events })),
  })),
});

// A whole conversation (GET /api/conversations/spans): each turn as traceFromApi's chat (null when
// Laminar no longer has it), plus the conversation's cost and models.
export function conversationSpansFromApi(c) {
  const turns = c.turns.map((t) => {
    const trace = t.spans.length ? traceFromApi({ laminar_trace_id: t.laminar_trace_id, spans: t.spans, earlier_turns: [] }) : null;
    return { traceId: t.trace_id, laminarTraceId: t.laminar_trace_id, time: pageTime(t.started_at), chat: trace?.chat ?? null, totals: trace?.totals ?? null };
  });
  const spans = c.turns.flatMap((t) => t.spans);
  return {
    sessionId: c.session_id,
    turns,
    earlierLeftOut: c.earlier_turns_left_out,
    cost: spans.some((s) => s.cost_usd != null) ? spans.reduce((n, s) => n + (s.cost_usd ?? 0), 0) : null,
    models: [...new Set(spans.map((s) => s.model).filter(Boolean))],
  };
}

export function traceFromApi(t) {
  const startOf = (s) => Date.parse(s.started_at);
  const t0 = Math.min(...t.spans.map(startOf));
  const seconds = (iso) => (Date.parse(iso) - t0) / 1000;
  const byId = Object.fromEntries(t.spans.map((s) => [s.span_id, s]));
  const depthOf = (s) => {
    let depth = 0;
    for (let p = s.parent_span_id; p && byId[p] && depth < 20; p = byId[p].parent_span_id) depth += 1;
    return depth;
  };

  const spans = t.spans.map((s) => {
    const { system, earlier, earlierCount, latest } = splitInput(s.input);
    return {
      id: s.span_id,
      name: s.name,
      type: s.parent_span_id === null ? "Trace" : SPAN_TYPE[s.span_type] ?? "Step",
      depth: depthOf(s),
      start: seconds(s.started_at),
      end: seconds(s.ended_at),
      status: s.status ?? "success",
      model: s.model,
      tokens: (s.input_tokens ?? 0) + (s.output_tokens ?? 0) || null,
      cost: s.cost_usd,
      error: s.error,
      evidence: s.evidence,
      system,
      earlier,
      earlierCount,
      input: latest,
      output: s.output == null ? null : messageParts(s.output),
    };
  });

  // The turn as a chat, in start order: assistant messages and tool calls between the user's message
  // and the reply. A tool call is flagged when it, or the LLM call that made it, is evidence.
  const root = t.spans.find((s) => s.parent_span_id === null) ?? t.spans[0];
  const items = [];
  let lastLlm = null;
  for (const s of t.spans) {
    if (s === root) continue;
    if (s.span_type === "LLM") {
      lastLlm = s;
      const text = assistantText(s.output);
      if (text) items.push({ kind: "message", id: s.span_id, text, flagged: s.evidence });
    } else if (s.span_type === "TOOL") {
      items.push({
        kind: "tool", id: s.span_id, name: s.name,
        args: displayText(s.input), result: s.output == null ? null : displayText(s.output),
        error: s.error, failed: s.status === "error",
        seconds: (Date.parse(s.ended_at) - startOf(s)) / 1000,
        flagged: s.evidence || Boolean(lastLlm?.evidence),
      });
    }
  }
  if (!items.some((i) => i.kind === "message") && root.output != null) {
    items.push({ kind: "message", id: `${root.span_id}-reply`, text: assistantText(root.output) || displayText(root.output), flagged: root.evidence });
  }

  return {
    traceId: t.laminar_trace_id,
    spans,
    // The trace holds a whole conversation, a shape the judge can't read well (the Traces page warns about
    // it). The other one, no @observe step, comes from the API with the trace's row (llmCallOnTop), so the
    // list and an opened trace always agree.
    wholeConversation: holdsWholeConversation(t.spans),
    chat: {
      system: systemPrompt(t.spans),
      user: userText(root.input),
      userFlagged: root.evidence,
      items,
      earlier: t.earlier_turns.map((turn) => ({
        user: userText(turn.input),
        assistant: assistantText(turn.output) || displayText(turn.output),
        // SIG-122: the tools the judge sees for an earlier trace: name and input on one line, never the output.
        tools: (turn.tool_calls ?? []).map((c) => ({
          name: c.name,
          args: typeof c.input === "string" ? c.input : JSON.stringify(c.input) ?? "",
          failed: c.failed,
        })),
      })),
      // The session has older traces than these; the judge is told so too.
      olderLeftOut: Boolean(t.older_turns_left_out),
    },
    totals: {
      seconds: Math.max(0, ...spans.map((s) => s.end)),
      tokens: spans.reduce((n, s) => n + (s.tokens ?? 0), 0),
      cost: spans.some((s) => s.cost != null) ? spans.reduce((n, s) => n + (s.cost ?? 0), 0) : null,
      errors: spans.filter((s) => s.status === "error").length,
    },
  };
}
