# Tripwire Mock UI Spec

*Copy of the "Tripwire Mock UI Spec" doc, Nov 4, 2026. The doc is the source of truth; refresh this file when the doc changes. Rules for AIs are in AGENTS.md.*

> **Nov 12, 2026:** every page now reads the real Tripwire API, and the fake data, story day picker,
> Notifications page and `/style` page are gone. The "Fake data", "Story day" and "Where things are" sections
> below describe the Nov 5 mock and are kept for history. How the pages use the API: `SIGNALS_API.md`.

A clickable React mock of Tripwire's agreed core features, running on fake data, for the demo on Nov 5, 2026. Not connected to Laminar or our services. 

## Terms

"Tripwire" is the product name (header only). In the UI: **signal**, **event** (signal event), **cluster**. Decided Nov 4; may change.

## Screens

Five screens, agreed Nov 4 (plus Settings, Nov 17). Each follows Laminar where Laminar has the same thing. Reports are not decided yet, so no screen for them.

| Screen | Route | Shows |
| --- | --- | --- |
| Home | `/` | A fixed dashboard for signals, built from Laminar's dashboard card types (not customizable). Top bar: time range (default 24 hours), By hour / By day (default: hour up to 7 days, day beyond), Refresh. "Problem" = critical or warning, so signals that produce an event for every trace don't turn event cards into a traffic count. Cards: **Problem events by signal**, **Top problem clusters**, **Signal run cost** (ranked lists, top 5 by the card's number in the range; ties by name; zeros hidden; "View all signals →"), **Problem events over time** (top 5 signals + Other; legend items hide/show lines, ↗ opens the signal), **What visitors asked for** (Intent Classifier's clusters with share; only when a signal made from the Intent template exists), **Signal runs (all signals)** (each run = one signal reading one trace; found an event / found nothing / failed, with a tooltip on Failed). Works with any set of signals; only Failure Detector is created by default in Laminar. Rows and legend links open the signal on the same time range. |
| Traces | `/traces` (sidebar, under Home) | *Added Dec 1, 2026.* Every trace the poller stored, so people rarely need Laminar's own trace pages. Modeled on Raindrop's Events page, kept simple: a switch **All traces / By session** (the UI says session, the glossary's word; code and API say conversation), search, time range (default 7 days), Refresh, one **Filter** button (a signal fired / none fired); clicking a user or session ID filters to it. *Dec 2:* a bar chart above the table (All traces only): traces per bar in grey, those with a problem (a warning or critical event, as on Home) stacked in red, about 60 bars per range, hover for the bar's time and counts. Table of Time, Input, Output (the first ~200 characters, stored when the trace is polled; one line of JSON when the app didn't send text), Events (one badge per severity with its count, e.g. 2 critical · 1 warning), Name, User, Session (narrow; long IDs abbreviated, full on hover); no Status column: an errored trace has a red marker next to its time. Clicking a session ID shows that session's traces. A row opens a panel: one line of time · user · "whole session" (*Dec 3:* opens the session panel on top of the trace panel), **Events on this trace** (severity, signal, "Open event N" opens the event panel on top of the trace panel, with a link to the event on its signal's page). Panels opened from the trace panel stack on top of it; Escape or a click outside closes the top one first. Links from these panels to a signal's page (the event's "Open on its page", the session's signal badges) show "← Back to Traces" at the top of that page, which reopens the same address (trace, panels, filters), then the trace read live from Laminar (Transcript; Steps one click away), cited spans flagged. Traces from before previews existed show "—". **By session**: one row per session (session ID) with traces in the range, most recently active first: Last activity, Session (abbreviated), User, Traces, First message, Signals (every signal that fired in it, worst severity, event count); clicking one opens a wide panel with the whole session (modeled on Raindrop's, trimmed): User, Started, Last activity, Duration, Traces, Total cost, Model, Session ID; the signals that fired (each opens the signal); "Show its traces one by one" (All traces filtered to it); then every trace as chat (user message, tool calls, reply; cited ones flagged), read live from Laminar in one request, newest 50 traces. No AI summary, search, export or previous/next. Traces with no session ID only appear in All traces. *Dec 4: trace shape warnings.* Tripwire's judge expects one back-and-forth per trace, under the app's own step (`@observe`). Two other shapes give it a wrong picture, so the page says so, each time with **Fix your setup →** to the project's setup page: (1) **no `@observe` step**, so each LLM call is its own trace and the judge can't see the reply: a yellow notice above the list ("1 of 99 traces starts with an LLM call…", counted by the API with the list's filters), a **No @observe** badge in the trace's Input cell, and the same notice in its trace panel. Decided by the API from the stored previews (input and output both look like an LLM call's), so the list and the panel always agree. (2) **a whole conversation in one trace**, so the judge misses the user's later messages: a notice in the trace panel only, read from the trace once it loads (a later chat call repeats an earlier one's messages and adds one the user typed; embedding calls, instructions and tool items without a role, such as Responses API tool calls, are left out). The list, By session and signal pages don't show it. Warnings never change the judge's results. |
| Signals list | `/signals` | Modeled on Laminar's Signals list: table with Status, Name, Events, Clusters, Activity (sparkline), Last event, Runs, Created. Search by name, time range (default 7 days), "New tripwire" button. Click a row to open its detail. |
| New signal | `/signals/new` | Start from a preset or blank; name; plain-language instruction; **model** (*Dec 1, 2026*: the judge model, starting on the default; a curated list with prices per 1M tokens, or any OpenAI model typed in, checked with OpenAI when the field loses focus, without a generation call; Create stays off until it passes); payload fields (name + description each); trigger filters and sample rate (which traces it reads); test on a sample trace (pick a trace, see the event it would produce); run on past traces (backfill); Create. |
| Signal detail | `/signals/:id` | Modeled on Laminar's Signal page. Under the title row, a dim line names the signal's model (*Dec 1, 2026*). Tabs: **Events** (cluster strip with drill-down into sub-clusters; stacked events-over-time bars by cluster, gray = not in a cluster; app version markers; signal version markers (*Dec 1, 2026*: a line labeled "v3" where the signal changed, so a jump after an edit reads as the signal changing); Add filter, Columns, Refresh; search; table of Timestamp, Severity, the tripwire's payload fields, Model (hidden by default, in Columns), Trace ID (opens Laminar), ID; row opens an event panel), **Runs** (runs chart: event / no event / failed, total, signal version markers; table of Status, Source, Event, Clusters, Model, Cost, Updated at, Event ID; Model is what the run's version asked for, with OpenAI's exact model in a tooltip), **Settings** (Laminar's sections: General / Versions / Alerts / Backfill. General is the shared signal form in edit mode: Save stays off until something changes, then "Unsaved changes" and **Discard changes** show beside it; a save shows a short popup ("Saved: X is now on version N."). *Versions (Dec 1, 2026)*, modeled on Laminar's: a timeline of versions, newest first; one open at a time, the newest at first, sliding open and shut; each says what changed ("Name and Output schema changed") and opens to a side-by-side diff of each changed field, long unchanged stretches folded; the first version shows its whole definition. Alerts and Backfill are placeholders). Time range picker on Events and Runs (default: past 3 days): typed duration, presets, absolute dates; bar size follows the range. |
| Settings | `/settings` (sidebar, bottom) | *Added Nov 17, 2026 (SIG-103).* Modeled on Laminar's settings: a "Project settings" menu (Laminar, OpenAI, Slack), and per section a title, one sentence, an **API key** button and a one-row table: Project (Laminar only; ID linking to Laminar), Key (first 4 + last 4, like Laminar), Source (**Saved**: a project only uses keys saved for it, never ones from `.env`), and a trash icon for a saved key. The button opens a dialog with one field, the key; the API checks it with the provider before saving and its error shows in the dialog. The Laminar project comes from the key itself, so the user never types a project URL. While a key is missing, every other page shows a "Not connected yet" banner linking here. **Slack** (Nov 18): a **Connect Slack** button opens a dialog for an incoming webhook URL, with three steps for making one in Slack; the API posts a connect message (which mentions critical events from the last 24 hours) and saves the webhook only if Slack accepts it, else Slack's reason shows in the dialog. A one-row table: Webhook (hint only), Status (Connected / Not set / Can't be read), Alerts since connecting (sent, skipped as repeats, retrying, failed, last error), and a trash icon to disconnect (confirmed; a goodbye goes to the channel). Replacing a webhook says goodbye to the old channel. |
| Notifications | `/notifications` + bell in the header | In-app list of both alert types; alert settings per tripwire: new cluster on/off, new critical event on/off, "skip similar events" on/off, Slack on/off; a mock Slack message. |

Not screens: sync, backfill jobs, reliability and AWS deployment. The demo can mention them while showing the screens.

**Notifications model (agreed):** like Laminar, two alert types. **New cluster** fires when a cluster forms. **New event** fires only for Critical tripwire events, with "skip similar events" on by default: only the first critical event in a cluster notifies.

"Open in Laminar" links can point at real local Laminar URLs if handy; otherwise a placeholder is fine for the mock.

## Look

Agreed: the style sample as it is. Mantine components keep everyone's pages consistent.

- **Stack:** React + Vite + Mantine (components, theme) + Mantine Charts. React Router for the five routes.
- **Layout:** left sidebar (Home, Tripwires, Notifications; Settings at the bottom, as in Laminar), header with "Tripwire" and the notification bell. Sidebar icons from `@tabler/icons-react` (Nov 17).
  *Dec 6, 2026:* the project picker sits at the top of the sidebar: a "Project" box with the project, its workspace under it ("Acme workspace"), and a workspace badge; long names are cut, in full in its tooltip. It opens the same menu as before. On phones the header names the project.
- **Theme:** `theme.js` from the style sample (teal accent, medium corners). Dark mode only, with a darker background close to Laminar's.
- **Conventions:** main action = filled button; secondary = `variant="light"`; severity badges Critical red, Warning yellow, Info gray; preset vs custom badges blue vs grape.
- **Tone:** plain labels a newcomer understands ("Tripwire events this week").
- **Where it lives:** a `mock-ui/` folder in our repo, separate from the existing prototype frontend.

## Fake data

Every screen reads one file, `mock-ui/src/mock/data.js`. Proposed story: the Olympic bug from the Nov 3 mentor demo, over 7 days (not final yet).

**The story**

1. Day 1: a content update leaves some Olympic trails without a length. The trail lookup tool errors, the assistant gives vague answers, visitors get frustrated. Friction Detector events form the cluster "Trail details missing for Olympic" → **new cluster** notification.
2. Day 3: the first fix stops the error, but the assistant now invents trail lengths. No error anywhere. The custom tripwire "Made-up park facts" fires with **Critical** events → **new critical event** notification (once; later similar events are skipped).
3. Day 6: the real fix lands; both clusters go quiet.
4. Background: ordinary events (sold-out campsites, large-party bookings) so lists don't look staged.

**Data shape** (a starting point; plain JS objects)

| Object | Fields |
| --- | --- |
| tripwire | id, name, kind (preset / custom), status, createdAt, templateId, instruction, payloadFields [{name, description, type, choices}], trigger (trace / span) + spanName, filters [{field, operator, value}], sampling (%), alerts {newCluster, newCriticalEvent, skipSimilar, slack}, backfill? |
| tripwireEvent | id, tripwireId, traceId, conversationId, time, appVersion, severity (critical / warning / info), payload {…}, excerpt (visitor message + reply), clusterId |
| cluster | id, tripwireId, parentId (null for top level), name, summary |
| run | id, tripwireId, traceId, time, source (trigger / backfill), status (completed / failed), eventId (null = no event), clusterId, cost |
| tripwireTemplate | the built-in templates from `GET /api/templates` (Issues, Friction, Intent, with Laminar's wording): instruction + payloadFields; preset tripwires use them |
| sampleTrace | scripted traces for "Test on a sample trace", with each template's result |
| version | app version + when it was first seen (version markers on charts) |
| notification | id, time, type (new cluster / new critical event), tripwireId, clusterId, text, read |

Tripwires on the list: Failure Detector, Friction Detector, Intent Classifier, Task Evaluator (Laminar's presets), plus the custom "Made-up park facts". Intent Classifier and Task Evaluator produce an event for every trace they read, as in Laminar. Task Evaluator samples 20% of traces to keep its cost down.

## Story day and links

- **Story day picker** (header): Day 1 (Oct 29, 6 pm), Day 3 (Oct 31, 6 pm), Day 6 (Nov 3, 6 pm), Today (Nov 4, 9:30 am).
  Every screen shows only what had happened by then. A demo control, not a product feature. A notification is unread for 48 hours.
- **Developer's path** the screens must support: notification → Signal detail with that cluster selected and the event
  highlighted → "Open in Laminar".
- **Signal detail URL:** `/signals/<id>?cluster=<clusterId>&event=<eventId>` (both optional). Build links with
  `src/components/links.js`.

## Where things are in the code

- Data: `src/mock/data.js`. Pages read it with `useStoryData()` (`src/components/StoryClock.jsx`): `tripwireSummary`, `eventsFor`, `eventsPerDay`, `topClusters`, `subClusters`, `eventsInCluster`, `notifications`, `unreadCount`, ...
- Links: `src/components/links.js`.
- Shared components: `src/components/` (`AppLayout`, `PageHeader`, `Badges`, `Charts`, `LaminarLink`, `StoryClock`, `format`).
- Reference page with every component: `/style` (`src/pages/StyleSample.jsx`).
