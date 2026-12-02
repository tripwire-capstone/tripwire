# How the pages use the API

Every page reads and writes real data from the Tripwire API. There is no fake data.

| Page | Real data | Still hidden |
|---|---|---|
| Home | Problem events by signal, top problem clusters, run cost, problem events over time, finished runs by outcome | "What visitors asked for" (not built yet: it reads a signal made from the Intent template) |
| Traces | `useTraces` (`GET /api/traces`: previews, signals that fired, `events` (every event: id, signal, severity; worst first), filters `signals` fired/none, `status`, `user_id`, `session_id`, `q`, paging), `useTraceCounts` (`GET /api/traces/counts?bucket_minutes=&tz=`: traces and traces with a problem (warning or critical event) per bucket, as `with_problems`, same filters, for the bar chart), `useTrace` (`GET /api/traces/{id}`), `useTraceSpans` (`GET /api/traces/{id}/spans`, live from Laminar), `useConversations` (`GET /api/conversations`: the same traces grouped by session ID ("By session" in the UI), with trace counts, first message and signals; traces with no session ID aren't grouped), `useConversationSpans` (`GET /api/conversations/spans?session_id=`: a whole session live from Laminar in one query, newest 50 turns, drawn by `ConversationView` in `components/TraceView.jsx`; remembered until reload) | |
| Signals list | Signals, event, cluster and run counts, Activity sparkline, last event, on/off | Delete |
| Signal page → Events | Cluster strip, chart by cluster, events with severity, fields and Laminar link; severity / cluster / search filters; paging | App versions |
| Signal page → Runs | Runs with status, attempts, model, cost, error; status / source / outcome / search filters; chart of finished runs; paging | |
| Signal page → Settings | Edit the definition, turn on/off; **Versions**: every saved version, newest first, with a side-by-side diff of what changed from the one before (`GET /api/signals/{id}/versions`, `useVersions`) | Alerts, Backfill tabs |
| New signal | Create, blank or from a template (Issues, Friction, Intent), and **Test on a trace** (judges one stored trace, saves nothing) | Sampling, span trigger, most filters |
| Settings | Laminar and OpenAI API keys: hint, where each comes from, set (checked first) and remove (`GET/PUT/DELETE /api/settings`). The layout reads the same settings for the "not connected yet" banner and shares them with the page (`useOutletContext`). Slack: connect a webhook (a connect message is posted first; saved only if Slack accepts), status and alert counts, disconnect (`GET/PUT/DELETE /api/settings/slack`, `useSlack`) | |

Everything hidden is behind a flag in `src/api/features.js`. `HIDDEN_CONTROLS.md` lists each one and
what has to exist before it comes back.

## Running it

```
# 1. Backend: Postgres, API (port 8080), poller, runner, clusterer
cd signals/backend
docker compose up --build

# 2. UI
cd signals/mock-ui
npm install
npm run dev        # http://localhost:5174
```

Vite sends every `/api/...` request to `localhost:8080`, so there's no CORS or API URL to set.
If the backend isn't running, pages say they can't reach the API.

To see events, the backend needs traces: point it at a Laminar project with traffic (see
`signals/backend/.env.example`). There's no project until you connect one on the setup page, and
no signals until you create them on the New signal form, blank or from a template.

## Counting happens in the database

A page never counts the rows it loaded. Lists return one page plus the total; charts come from `*-counts`
endpoints that take the same filters as the list beside them. So the table total, the chart and the paging
always describe the whole time range, however many events it holds.

| Endpoint | Returns |
|---|---|
| `GET /api/signals?since&until` | each signal with runs, events, problem events, clusters, last event (when the judge last flagged one), `activity` (events in 24 slices of the range) |
| `GET /api/signals/{id}/events?since&until&severity&cluster&q&offset&limit` | `{ total, events }`; each event's `version_model` (what its version asked for) and `model` (OpenAI's exact model for its run, often dated) |
| `GET /api/signals/{id}/event-counts?bucket_minutes&since&until&severity&cluster&q` | `[{ bucket, cluster_id, events }]` |
| `GET /api/signals/{id}/runs?since&until&status&source&outcome&q&offset&limit` | `{ total, runs }`; each run's `version_model` and `model` (as for events; `model` is null until the run finishes) |
| `GET /api/signals/{id}/run-counts?bucket_minutes&...same filters` | finished runs per bucket: `[{ bucket, event, nothing, failed }]` |
| `GET /api/signals/{id}/clusters?since&until` | `{ events, clustered_events, clusters: [...] }`, clusters with events in the range, most first |
| `GET /api/overview?bucket_minutes&since&until` | everything Home shows |
| `GET /api/clusters/{id}?examples` | one cluster over all time: counts, conversations, first and last seen, up to 20 summaries and causes, and `examples` (default 3, max 10) example events. No page uses it yet; the MCP server does (`signals/backend/MCP.md`, served at `/api/mcp`) |
| `GET /api/models` | the form's model picker: the curated judge models with prices per 1M tokens (in/out), and `default` (the deployment's `JUDGE_DEFAULT_MODEL`, always listed) |
| `POST /api/models/check` `{ model }` | whether a signal may use a typed-in model, without a generation call: priced, capable (structured output, Responses API, output limit) and usable with the project's OpenAI key. Always 200: `{ ok, message, retryable, input_per_1m, output_per_1m }`. Create and edit run the same check again on save (a refused model is a 422, OpenAI unreachable a 503); an edit that keeps the model isn't re-checked |
| `GET /api/templates` | the built-in signal templates, in the order the form shows them: id, name, short name, icon, description, instruction, output schema. They live in `signals/backend/tripwire/signal_templates/` (one `.md` and one `.json` each). Creating a signal with an unknown `template` is a 422 |

- **Search** (`q`) is case-insensitive "contains", over field *values* (not field names), trace ID, severity
  and evidence labels for events; status, source, trace ID and error for runs. An exact ID also matches.
  The page waits 300 ms after typing stops before searching.
- **Times** are by when the turn happened (the trace's end), except "last event" on the Signals list,
  which is when the judge flagged it.
- **Buckets** are on the viewer's local clock: the page sends its time zone (`tz=America/Los_Angeles`), hour
  buckets start on local hours and day buckets at local midnight (a daylight-saving day is one 23- or 25-hour
  bucket). Same rule as `makeBuckets()`, so the page matches them by time. An unknown `tz` is a 422.
- **Runs charts and Home count finished runs only** (done or failed). A pending or running run isn't counted
  until it finishes.

## Cluster strip

One bar per cluster with events in the range, sized by its share of the *clustered* events. Events in no
cluster aren't in the strip; the caption under it says how many of the range's events are in a cluster.
The top 8 clusters get their own color (the same in the strip and the chart), the rest share "Other
clusters", events in no cluster are gray. Clicking a cluster filters the chart and table to it (`?cluster=`);
clicking it again clears it.

## Event drawer: what's available (for the Signals pair)

The drawer shows the event's fields, IDs and the Laminar link. It was left as it is on purpose, so you
can decide what it shows. Data that already exists and could go in it:

- **`event_summaries.summary`** and **`.cause`**: one sentence on what went wrong and its likely cause,
  written by the clusterer's summarizer (status `done`; may be pending or failed).
- **`signal_runs.analysis`**: the judge's reasoning. It covers the **whole run**, and a run can produce up
  to 5 events, so label it that way or it reads as an explanation of this one event.

**One event on its own:** `useEvent(id)` calls `GET /api/events/{id}`: the list's fields plus `signal_id`,
`signal_name` and `fields` (the event's version's field names, in order). The event panel (`components/EventPanel.jsx`)
uses it on the Traces page, and on a signal's page when the event in `?event=` isn't on the loaded page of rows.

**The trace** is shown in the drawer too: `useEventTrace(event)` calls `GET /api/events/{id}/trace`,
which reads the spans and up to 5 earlier traces of the same session live from Laminar (nothing is stored), marks the spans in
`span_ids` as evidence, and adds each span's error, tokens and cost. `traceFromApi` (`adapt.js`) turns it
into the Transcript (chat) and Steps (span timing) views, drawn by the shared `components/TraceView.jsx`
(also used by the Traces page). `TraceView` takes `views` (which of Transcript / Steps) and `summary`
(the totals line), so each place can show less without changing the other.

**Opened traces are remembered** until the page reloads (`hooks.js`, last 50, by Laminar trace ID), so
opening one again, here or on the Traces page, doesn't ask Laminar again. Evidence flags aren't
remembered: they're applied on each open from the event's `spanIds` or the trace row's `evidenceSpanIds`.

Adding a field takes four small steps: a column in `EVENT_COLUMNS` (`tripwire/api/app.py`), a field on
`EventOut`, one line in `eventFromApi` (`src/api/adapt.js`), and the display in `EventDrawer`
(`src/pages/TripwireDetail.jsx`).

## How the code is laid out

```
src/api/
  client.js     raw fetch calls to /api; throws ApiError (status 0 = API unreachable, 422 = list of problems)
  adapt.js      API responses -> the shapes the pages use, and form values / filters -> API parameters
  hooks.js      useSignals, useSignal, useEvents, useEventCounts, useRuns, useRunCounts, useClusters,
                useOverview, useSettings, useTemplates, useEvent, useEventTrace, useTraces, useTraceCounts, useTrace, useTraceSpans,
                useConversations, useConversationSpans:
                { data, error, loading, reload }
  actions.js    createSignal, editSignal, setActive, testRun: return the saved signal in page shape
  features.js   FEATURES flags for controls with no API yet
  index.js      the only file pages import from
```

- **Pages never call `fetch`.** They use the hooks and actions from `src/api/index.js`.
- **`adapt.js` is the one place that knows the API's field names.** The pages use their own names
  (`tripwireId`, `status: "paused"`, `payloadFields`, run status `completed`, source `trigger`...), so if the
  API changes, only `adapt.js` changes.
- **Times:** inside the pages every time is UTC without a zone (`2026-11-11T22:30:43`), in the address too;
  `adapt.js` converts the API's times to that, and `client.js` adds the `Z` back when sending a range.
  **Everything on screen is in the browser's time zone**: `formatTime`, `formatDay` and the chart labels
  convert, and the range picker shows the zone ("3:06 PM PST"). Picked dates are local days. Never format
  a time by hand. "Now" is the real clock, read when a page opens and on Refresh.
- **Editing a signal** sends only what the form shows (the model included). The API keeps the signal's
  model and critical guidance when a request leaves them out (send `critical_guidance: null` to clear it).
  Test run sends the form's model too, so it judges with the model being edited, not the default.
- **Validation:** the API checks a definition and answers 422 with a list of problems; the form shows them.

## Adding something

- New endpoint: add the call to `client.js`, a hook or action next to the others, the shape mapping to
  `adapt.js`, and export it from `index.js`.
- Bringing back a hidden control: build the backend piece, set its flag to `true` in `features.js`, and
  delete its row from `HIDDEN_CONTROLS.md`, in the same PR.
