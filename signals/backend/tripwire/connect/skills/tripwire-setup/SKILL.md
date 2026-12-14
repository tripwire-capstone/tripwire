---
name: tripwire-setup
description: Instruments an AI agent so its traces reach Tripwire. Works for Python and TypeScript (Tripwire's SDK, tripwire-sdk, and its framework integrations) and for any other language through OpenTelemetry. Use after Tripwire's install script (or a Tripwire setup prompt) asks you to, or when adding Tripwire tracing to an agent.
---

# Set up Tripwire tracing

You're setting up Tripwire for this agent, and you know how it works: Tripwire watches the agent's
conversations and flags problems with signals (an LLM judge looking for one kind of problem each).
It reads them from traces the agent sends to Tripwire. Your job is to make every user
message arrive as one clean trace. Speak as the one doing the work ("I'll wrap `handle_message` so each
message is one trace"), not as someone following instructions.

This file says **what** to record and why, in any language. The **how**, the calls for the
project's language, is in one reference file next to it: load only that one (see Phase 1).

## Principles

- **Collaborative.** When something is a real choice (which entry point, what identifies a
  conversation), ask with a recommendation instead of guessing. One short question beats a wrong
  assumption.
- **Non-invasive.** Tracing observes the agent; it never changes what the agent does. Don't change
  control flow, function signatures, prompts, responses or the runtime, and don't add wrapper files
  or new abstractions. Instrument at the existing call sites.
- **Minimal.** Touch only the files tracing needs. Install with the project's own package manager;
  never hand-edit a lock file.
- **Safe.** Don't open, read, grep or write `.env`: the developer fills it in. Never print or
  read out secrets.

## Progress checklist

Copy this into your first reply and tick items off as you go. If one doesn't apply, say why.

- [ ] 1. Explore: language, framework at the call site, package manager, how one user message comes in,
  steps inside it, existing tracing
- [ ] 1. Load the one matching reference file
- [ ] 1. Name the entry point back to the user (ask if there's more than one)
- [ ] 2. Present the plan, with the session ID question and the extras, and get a yes
- [ ] 3. Settings reach the process; SDK (or OpenTelemetry exporter) installed and initialized
- [ ] 3. One clean trace per user message; session; tools
- [ ] 3. Extras: nested work, trace metadata, user, handled errors, tags, feedback, personal data
  (or why not)
- [ ] 3. Flush for short-lived processes; the app still imports or builds
- [ ] 4. Give the user the verification checks
- [ ] 5. Report back

## The settings

The developer copies the settings from the project's setup page in Tripwire into the project's
`.env` themselves. Tripwire's SDK reads them from the environment by name (OpenTelemetry code
reads the same names); you never need their values.

| Variable | Example | What it is |
|---|---|---|
| `TRIPWIRE_URL` | `https://tripwire.example.com` | Tripwire's address, where traces go, without a port |
| `TRIPWIRE_INGEST_KEY` | (secret) | the project's ingest-only key: it can send traces, not read them |

Traces go to ports 443 (HTTP) and 8443 (gRPC). A Tripwire running on the developer's own machine
uses others, and its setup page adds them: `TRIPWIRE_HTTP_PORT` and `TRIPWIRE_GRPC_PORT`.

Traces go over gRPC (`TRIPWIRE_GRPC_PORT`) unless HTTP is turned on (Phase 3, step 3).

## Phase 1: Explore

Find out enough to write a plan you'd defend. Skip anything one grep answers.

- **One user message.** The function that takes the user's message and returns the reply. That's what
  gets wrapped: every LLM and tool call inside it lands in one trace.
- **The language and framework at that call site,** not just the repo's top-level manifest: a repo
  can run its agent from a different package, a subprocess or a service in another language. Note
  the LLM client or framework the agent actually uses (OpenAI, Anthropic, LangChain, the Vercel AI
  SDK, ...), its version if it matters, and the package manager.
- **What identifies a conversation:** a thread, chat or session ID the code already has. Tripwire
  links a session's traces through it, so the judge sees what came before.
- **Tools** the model can call, and where they run.
- **Nested work:** whether the AI pipeline has multiple steps (tool calls, retrieval, chained
  prompts), such as `retrieve_docs`, `web_search`, `document_reranker` and `summarization`.
- **Trace context worth keeping:** what the agent decides or finds along the way, for example the
  route or sub-agent chosen, a rewritten query, retrieved or cited document IDs, the number of
  tool-loop iterations, a refusal or guardrail block, a fallback after an error. Also whether the
  app knows who the user is.
- **Feedback the app already collects:** thumbs up/down, ratings, "regenerate", a report button.
- **Personal data:** whether users' messages are likely to contain it.
- **Existing tracing:** Tripwire's SDK already, Laminar's SDK (`lmnr`, `@lmnr-ai/lmnr`),
  OpenTelemetry, Raindrop, Langfuse, Sentry. Leave other tools as they are. If Tripwire's SDK is
  already set up, check it against this skill and fix only what's missing. If Laminar's SDK is set
  up from an earlier Tripwire setup (`LMNR_*` settings), propose moving it to `tripwire-sdk` in the
  plan: the same calls under Tripwire's names, and the settings renamed. If the app sets up its own
  OpenTelemetry tracer, tell the user and ask before adding Tripwire's SDK next to it.

### Load the reference for the call site's language

| The agent runs in | Load |
|---|---|
| Python | `references/python.md` |
| TypeScript / JavaScript on Node.js, including Next.js server code, Bun and Deno | `references/typescript.md` |
| Any other language (Go, Java, Kotlin, C#, Ruby, Rust, PHP, Elixir, ...) | `references/opentelemetry.md` |

The reference files are in a `references/` folder next to this file. If it's missing and you
fetched this skill from a URL, read them from the same address with `/references/<name>.md` in
place of `.md` (`.../skills/tripwire-setup/references/python.md`). Otherwise ask the user to run
Tripwire's install command again.

Tripwire's SDK, in Python and TypeScript, instruments many LLM clients and agent frameworks on its
own once initialized; the reference file lists them and the few that need an extra line. For a
framework it doesn't mention, wrap the calls in steps yourself (step 7). Code running in a browser
or an edge runtime can't be traced by the SDK: trace the server side instead, or ask
the user where the agent really runs.

**Name the entry point back** in one sentence ("I'll instrument `respond()` in `app.py`: each chat
message runs through it"). If there's more than one place a user's message comes in (a chat endpoint
and a background job, two apps), stop and ask which one comes first.

## Phase 2: Plan, and get a yes

Before changing anything, show the user:

- **What I found:** the entry point, the language and LLM client or framework, tools, steps inside
  a trace, existing tracing.
- **Plan:** the package to install and how; the files to change and why; where tracing is
  initialized; which function becomes the trace; the session ID; which tools become TOOL spans; flushing, if
  needed.
- **Extras:** for each of Phase 3's steps 7–13 (nested work, trace metadata, user, handled
  errors, tags, feedback, personal data), include it if the code clearly supports it; otherwise
  say why not. Don't drop one because another observability tool already captures it: each tool
  needs its own complete picture.
- **One question, if a real choice is left,** usually the session ID: offer the ID the code already
  has as the recommended answer. Never invent a placeholder ("anonymous", "session-1") to get past
  it. If nothing in the code identifies a conversation, ask what should.

Then ask whether to go ahead, and wait for the answer.

## Phase 3: Instrument

Each step below has its calls in the reference file, under the same number.

1. **Settings reach the process, never in code.** Tripwire's SDK reads them from the environment
   itself; OpenTelemetry code reads them by name. If the app doesn't load `.env` by itself, load it
   the way it already loads settings, before tracing is initialized. Add the names without values
   to the example env file (`.env.example`), if the project has one.

2. **Install** Tripwire's SDK (`tripwire-sdk`), or for other languages the OpenTelemetry SDK and
   exporter, with the project's package manager.

3. **Initialize once, at the entry point, before the LLM client is created or imported.** The
   SDK's `init()` reads the settings, and while the URL or the key isn't set it does nothing: until
   the developer adds the settings, and anywhere they aren't (a teammate's machine, production
   before its settings are added), the app runs as before, untraced, instead of crashing on a
   missing setting. With OpenTelemetry, skip setting up the exporter in that case yourself.
   Traces go over gRPC. Turn on HTTP only when the user asks for it or gRPC can't get through (a
   proxy or host that only passes HTTPS, gRPC errors in the app's logs): then only
   `TRIPWIRE_HTTP_PORT` is used. Make sure the LLM call that writes the reply is one the SDK
   records: the judge reads the reply from it. The reference file lists calls it doesn't record
   (OpenAI's `responses.parse`, for one).

4. **One trace per user message, with a clean input and output.** Wrap the function that
   handles one message so its span's
   input is the user's message alone and its output is the reply text alone. The judge reads the
   input as the user's message, and the output as the reply when it shows this trace as context for
   later ones (the current trace's reply comes from the LLM call, step 3); the Traces list shows
   both. So not a dict of arguments, the history or a request object going in, and
   not HTML, a sources list, a UI object or a response with extra fields coming out. When the
   function returns more than the reply (what a UI displays), or returns nothing because the reply
   is streamed, don't record the return value: record the reply text yourself, before returning.

5. **The session ID** agreed in the plan, the same for every trace of one session.

6. **Tools as TOOL spans,** where they run, so their arguments, results and errors are in the trace.

7. **Spans for nested work,** if the AI pipeline has multiple steps (tool calls, retrieval, chained
   prompts), so the trace shows the structure. Give each a descriptive name, for example
   `retrieve_docs`, `document_reranker` or `summarization` (tools such as `web_search` are TOOL
   spans, step 6). Pass the actual input and output: the query and documents in, the top document
   or summary out, not `self` or clients.

8. **Context as trace metadata, not output.** Record what the agent decided or found. Use short
   values: strings, numbers, booleans or lists of them, such as IDs rather than whole documents.
   Keep the trace's input and output clean for the judge (step 4).

9. **The user,** if the app has a real identity (a login, an account, an auth header), set inside
   the trace. Never invent a user ID, and don't use a value that identifies no one (a shared login,
   a name typed at a prompt that accepts anything).

10. **Handled errors.** If the traced function, or a step inside it, catches an exception and carries on (a
    fallback reply, a retry, a default value), the span looks successful. Record the exception on
    the span where it's caught and tag it `error`, or something more specific for a step's
    fallback (`triage_fallback`, `tool_retry`). When the trace fails and the user gets a fallback
    reply, that reply is the trace's output (step 4): a failed trace with no output shows
    the judge a trace with no answer. If the `catch` that produces
    the fallback is outside the span you wrapped (a server handler around the traced function), don't
    widen the span over the whole handler: that also traces requests that never reach the agent
    (malformed input, auth failures), as empty traces Tripwire would judge. Instead, inside the
    trace's top span, catch the error, record it, set the span's output to the fallback reply the app
    will send, and re-throw it, so the app's own `catch` runs exactly as before.

11. **Tags for the kind of trace,** when the code already knows it (refused, guardrail blocked,
    routed to a human, fallback), so those traces can be filtered in Tripwire.

12. **Feedback,** only if the app already collects it (thumbs, ratings, regenerate, report). Keep
    the trace ID with the reply, and when feedback arrives, tag that trace
    (`thumbs_down`, `regenerated`). Tripwire's key is ingest-only and may refuse this: if it does,
    say so in the report rather than working around it. Don't add a feedback UI that isn't there.

13. **Personal data.** Tripwire has no general redaction: what the trace sends is stored as-is. If
    users' messages are likely to hold personal data, tell the user in the plan. Don't strip it
    yourself: the judge needs the real conversation.

14. **Flush before short-lived processes exit:** scripts, CLIs, serverless handlers. Long-running
    servers don't need it.

15. **Check it still runs:** import the module or run the project's build and type check. The
    settings may not be in `.env` yet, and that must not break it (step 3). If it was
    already broken before your changes, say so and don't mix the two up. Two tries at fixing your own
    breakage at most, then explain and let the user decide.

## Phase 4: Verification

Don't run the agent yourself: a message you make up lands in the project next to real users' and gets
judged with them. A setup that silently sends nothing looks the same as one that works, so walk
the user through these checks for after their first message (a server or UI has to be restarted
first). They look on the project's Traces page in Tripwire:

1. **A trace arrives.** After one message, one row for that message shows up within a minute.
2. **One trace per message.** The message is one row, not several, with no "Not wrapped" tag or notice.
   Opening it, Steps shows the LLM calls inside it.
3. **Input and output.** The row's Input is the user's message and its Output the reply: not
   empty, not `self`, not HTML.
4. **Session.** The traces of one conversation share a Session.
5. **Tools** (if it has tools). Opening the trace, each tool call shows with its input and output.

If no trace arrives:
- `Connection refused` or a timeout in the app's logs: wrong ports, a port written in
  `TRIPWIRE_URL` instead of the port settings, or a URL with a trailing path. If the network
  blocks gRPC, turn on HTTP (Phase 3, step 3).
- `401`/`403` in the app's logs: the key was copied wrong.
- No error but no trace: the process exited before flushing, or tracing was initialized after the
  LLM client was imported.

## Phase 5: Report back

Use these sections, short:

- **Done** (one line): what's traced now.
- **What changed:** each file and what it does now; the package added.
- **Left alone:** what you deliberately didn't touch (other observability tools, behavior), and why.
- **Not added yet:** any of Phase 3's steps 7–13 you skipped, each with the reason and what it
  would take.
- **Verification:** Phase 4's checks and what to do if no trace arrives.
- **Settings:** copy the settings from the project's setup page in Tripwire into `.env`, if
  you haven't already. Until they're there the app runs as before, untraced.
- **Restart:** if the app runs as a server or UI, it has to be restarted to load the tracing code;
  until then nothing is traced.
- **Going to production:** this changed the code here, not where the app runs for real users.
  - Ship it like any other change: commit, review, deploy. A rolling deploy restarts the app with
    no downtime, and tracing never blocks it: if Tripwire can't be reached, spans are dropped.
  - Add the `TRIPWIRE_*` settings wherever production gets its settings (its secrets store or the
    host's environment variables), with the names your code reads: production doesn't read this
    machine's `.env`.
  - Optionally, a second project in the same Tripwire for production: with one project, the messages
    you send while trying it out land next to real users' conversations and get judged with them.
    Create it in Tripwire; its setup page shows its key and settings.
- **Next steps:** open the project in Tripwire; add an OpenAI key in
  Settings and turn on a signal so Tripwire starts judging conversations; later,
  `/tripwire-investigate` looks into what signals find, from this coding agent.

Don't commit unless the user asks.
