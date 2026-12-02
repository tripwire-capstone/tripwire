---
name: tripwire-setup
description: Instruments an AI agent so its traces reach a self-hosted Laminar watched by Tripwire, then checks the SDK recorded a turn properly. Works for Python and TypeScript (Laminar's SDKs and their framework integrations) and for any other language through OpenTelemetry. Use after Tripwire's install script (or a Tripwire setup prompt) asks you to, or when adding Laminar tracing for a Tripwire install.
---

# Set up Tripwire tracing

You're setting up Tripwire for this agent, and you know how it works: Tripwire watches the agent's
conversations and flags problems with signals (an LLM judge looking for one kind of problem each).
It reads them from traces the agent sends to a self-hosted Laminar. Your job is to make every user
turn arrive as one clean trace, and to prove it with Tripwire's check. Speak as the one doing the
work ("I'll wrap `handle_turn` so each turn is one trace"), not as someone following instructions.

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
- **Safe.** Never print or read out secrets: grep env files for names, don't show their contents.

## Progress checklist

Copy this into your first reply and tick items off as you go. If one doesn't apply, say why.

- [ ] 1. Explore: language, framework at the call site, package manager, how one user turn starts,
  steps inside it, existing tracing
- [ ] 1. Load the one matching reference file
- [ ] 1. Name the entry point back to the user (ask if there's more than one)
- [ ] 2. Present the plan, with the session ID question and the extras, and get a yes
- [ ] 3. Settings reach the process; SDK (or OpenTelemetry exporter) installed and initialized
- [ ] 3. One clean trace per turn; session; tools
- [ ] 3. Extras: named steps, trace metadata, user, handled errors, tags, feedback, personal data
  (or why not)
- [ ] 3. Flush for short-lived processes; the app still imports or builds
- [ ] 4. Run one turn and get `healthy` from Tripwire's check
- [ ] 5. Report back

## The settings

Tripwire's install script has usually written these to the project's `.env` (grep for the names).
If you came from a pasted setup prompt instead, it gives the same values.

| Variable | Example | What it is |
|---|---|---|
| `LMNR_BASE_URL` | `https://laminar.example.com` | where traces go |
| `LMNR_HTTP_PORT` | `443` | |
| `LMNR_GRPC_PORT` | `8443` | |
| `LMNR_PROJECT_API_KEY` | (secret) | the project's ingest-only key: it can send traces, not read them |
| `TRIPWIRE_URL` | `https://laminar.example.com/tripwire` | Tripwire, for the check in phase 4 |
| `TRIPWIRE_PROJECT` | (an id) | the project, for `/tripwire-investigate` |

## Phase 1: Explore

Find out enough to write a plan you'd defend. Skip anything one grep answers.

- **One user turn.** The function that takes the user's message and returns the reply. That's what
  gets wrapped: every LLM and tool call inside it lands in one trace.
- **The language and framework at that call site,** not just the repo's top-level manifest: a repo
  can run its agent from a different package, a subprocess or a service in another language. Note
  the LLM client or framework the turn actually uses (OpenAI, Anthropic, LangChain, the Vercel AI
  SDK, ...), its version if it matters, and the package manager.
- **What identifies a conversation:** a thread, chat or session ID the code already has. Tripwire
  links a conversation's turns through it, so the judge sees what came before.
- **Tools** the model can call, and where they run.
- **Steps inside a turn,** whatever shape the app has. Each becomes its own named span, so the
  trace says which call did what. For example:
  - a retrieval app: classify or rewrite the question, search, rerank, answer
  - a tool-calling agent: plan, each loop iteration, a final summarize or format call
  - a router or multi-agent app: the routing decision, then the sub-agent or chain it hands to
  - a chat app with guardrails: a moderation or policy check before or after the main call
- **Turn context worth keeping:** what the turn decides or finds along the way, for example the
  route or sub-agent chosen, a rewritten query, retrieved or cited document IDs, the number of
  tool-loop iterations, a refusal or guardrail block, a fallback after an error. Also whether the
  app knows who the user is.
- **Feedback the app already collects:** thumbs up/down, ratings, "regenerate", a report button.
- **Personal data:** whether users' messages are likely to contain it.
- **Existing tracing:** Laminar already, OpenTelemetry, Raindrop, Langfuse, Sentry. Leave other
  tools as they are. If Laminar is already set up, check it against this skill and fix only what's
  missing. If the app sets up its own OpenTelemetry tracer, tell the user and ask before adding
  Laminar next to it.

### Load the reference for the call site's language

| The turn runs in | Load |
|---|---|
| Python | `references/python.md` |
| TypeScript / JavaScript on Node.js, including Next.js server code, Bun and Deno | `references/typescript.md` |
| Any other language (Go, Java, Kotlin, C#, Ruby, Rust, PHP, Elixir, ...) | `references/opentelemetry.md` |

The reference files are in a `references/` folder next to this file. If it's missing (an older
install), read them from `$TRIPWIRE_URL/api/connect/skills/tripwire-setup/references/<name>.md`.

Laminar's two SDKs instrument many LLM clients and agent frameworks on their own once initialized;
the reference file lists them and the few that need an extra line. For a framework it doesn't
mention, check Laminar's integration list (https://laminar.sh/docs/integrations) before falling
back to manual spans. Code running in a browser or an edge runtime can't be traced by the SDKs:
trace the server side of the turn instead, or ask the user where the turn really runs.

**Name the entry point back** in one sentence ("I'll instrument `respond()` in `app.py`: each chat
message runs through it"). If there's more than one place a user's turn starts (a chat endpoint
and a background job, two apps), stop and ask which one comes first.

## Phase 2: Plan, and get a yes

Before changing anything, show the user:

- **What I found:** the entry point, the language and LLM client or framework, tools, steps inside
  a turn, existing tracing.
- **Plan:** the package to install and how; the files to change and why; where tracing is
  initialized; what wraps the turn; the session ID; which tools become TOOL spans; flushing, if
  needed.
- **Extras:** for each of Phase 3's steps 7–13 (named steps, trace metadata, user, handled
  errors, tags, feedback, personal data), include it if the code clearly supports it; otherwise
  say why not. Don't drop one because another observability tool already captures it: each tool
  needs its own complete picture.
- **One question, if a real choice is left,** usually the session ID: offer the ID the code already
  has as the recommended answer. Never invent a placeholder ("anonymous", "session-1") to get past
  it. If nothing in the code identifies a conversation, ask what should.

Then ask whether to go ahead, and wait for the answer.

## Phase 3: Instrument

Each step below has its calls in the reference file, under the same number.

1. **Settings reach the process, never in code.** If they aren't in `.env` (pasted prompt), add
   them, and add the names without values to the example env file. If `.env` isn't git-ignored,
   tell the user. If the app doesn't load `.env` by itself, load it the way it already loads
   settings.

2. **Install** Laminar's SDK, or for other languages the OpenTelemetry SDK and exporter, with the
   project's package manager.

3. **Initialize once, at the entry point, before the LLM client is created or imported.** Pass the
   base URL and ports from the settings: the defaults point at Laminar's hosted service.

4. **One trace per turn, with a clean input and output.** Wrap the turn function so its span's
   input is the user's message alone and its output is the reply text alone. The judge reads them
   as the conversation, so not a dict of arguments, the history or a request object going in, and
   not HTML, a sources list, a UI object or a response with extra fields coming out. When the
   function returns more than the reply (what a UI displays), or returns nothing because the reply
   is streamed, don't record the return value: record the reply text yourself, before returning.

5. **The session ID** agreed in the plan, the same for every turn of one conversation.

6. **Tools as TOOL spans,** where they run, so their arguments, results and errors are in the trace.

7. **Name every step** found in Phase 1. Wrap each LLM call site and pipeline stage inside the turn
   in its own span, named for what it does (`route`, `plan`, `rerank`, `answer`). Without this,
   several `openai.chat` spans sit side by side and nobody can tell which call did what. Keep a
   step's recorded input and output small and useful: leave out `self`, clients and whole document
   lists, and don't record a step's raw LLM response as its output (the LLM span inside it already
   has it): record what the step decided instead (the route, the tool calls requested, the IDs).

8. **Turn context as trace metadata, not output.** Record what the turn decided or found. Use short
   values: strings, numbers, booleans or lists of them, such as IDs rather than whole documents.
   Keep the turn's input and output clean for the judge (step 4).

9. **The user,** if the app has a real identity (a login, an account, an auth header), set inside
   the turn. Never invent a user ID, and don't use a value that identifies no one (a shared login,
   a name typed at a prompt that accepts anything).

10. **Handled errors.** If the turn, or a step inside it, catches an exception and carries on (a
    fallback reply, a retry, a default value), the span looks successful. Record the exception on
    the span where it's caught and tag it `error`, or something more specific for a step's
    fallback (`triage_fallback`, `tool_retry`). When the turn fails and the user gets a fallback
    reply, that reply is the turn's output (step 4): a failed turn with no output fails Tripwire's
    `assistant_reply` check and shows the judge a turn with no answer. If the `catch` that produces
    the fallback is outside the span you wrapped (a server handler around the turn function), don't
    widen the span over the whole handler: that also traces requests that never become a turn
    (malformed input, auth failures), as empty traces Tripwire would judge. Instead, inside the
    turn's span, catch the error, record it, set the span's output to the fallback reply the app
    will send, and re-throw it, so the app's own `catch` runs exactly as before.

11. **Tags for the kind of turn,** when the code already knows it (refused, guardrail blocked,
    routed to a human, fallback), so those turns can be filtered in Laminar and Tripwire.

12. **Feedback,** only if the app already collects it (thumbs, ratings, regenerate, report). Keep
    the turn's trace ID with the reply, and when feedback arrives, tag that trace
    (`thumbs_down`, `regenerated`). Tripwire's key is ingest-only and may refuse this: if it does,
    say so in the report rather than working around it. Don't add a feedback UI that isn't there.

13. **Personal data.** Laminar has no general redaction: what the turn sends is stored as-is. If
    users' messages are likely to hold personal data, tell the user in the plan. Don't strip it
    yourself: the judge needs the real conversation.

14. **Flush before short-lived processes exit:** scripts, CLIs, serverless handlers. Long-running
    servers don't need it.

15. **Check it still runs:** import the module or run the project's build and type check. If it was
    already broken before your changes, say so and don't mix the two up. Two tries at fixing your own
    breakage at most, then explain and let the user decide.

## Phase 4: Check with Tripwire

Run one turn with a short real input (one that makes the agent use a tool, if it has tools). If
the agent is a server or UI you can't drive, ask the user to send one message and tell you when
it's done. A server or UI that was already running still has the old code: tell the user to
restart it first, or nothing is traced. Wait 20 seconds, then ask Tripwire how the newest trace
was recorded:

```bash
set -a; . ./.env; set +a
curl -fsS -X POST -H "Authorization: Bearer $LMNR_PROJECT_API_KEY" "$TRIPWIRE_URL/api/connect/check"
```

- `healthy`: done.
- `needs_attention`: each check with `"ok": false` carries a `fix`. Make it, run another turn and
  check again, three rounds at most. The checks: `one_trace_per_turn` (the turn is wrapped),
  `llm_calls` (the client is instrumented), `user_message` and `assistant_reply` (the wrapped
  turn's input and output: present, and the reply free of HTML), `session_id`, and
  `tool_results` (only when a tool's result went back to the model). The fixes name the Python and
  TypeScript calls; for other languages, the reference file says which attribute each check reads.
- `no_traces`: Laminar may still be writing: wait 20 seconds and ask again, twice at most. Then:
  - `Connection refused` or a timeout: wrong ports, or a base URL with a trailing path.
  - `401`/`403` from Laminar: the key was copied wrong.
  - No error but no trace: the process exited before flushing, or tracing was initialized after the
    LLM client was imported.

Without `TRIPWIRE_URL` (pasted prompt), ask the user to open their project in Tripwire instead.

## Phase 5: Report back

Use these sections, short:

- **Done** (one line): what's traced now, and the check's result.
- **What changed:** each file and what it does now; the package added.
- **Left alone:** what you deliberately didn't touch (other observability tools, behavior), and why.
- **Not added yet:** any of Phase 3's steps 7–13 you skipped, each with the reason and what it
  would take.
- **The check:** each check and its result. If something still fails, what it means and what to try.
- **Restart:** if the app runs as a server or UI, it has to be restarted to load the tracing code;
  until then nothing is traced.
- **Going to production:** this changed the code here, not where the app runs for real users.
  - Ship it like any other change: commit, review, deploy. A rolling deploy restarts the app with
    no downtime, and tracing never blocks it: if Laminar can't be reached, spans are dropped.
  - Add the 4 `LMNR_*` settings wherever production gets its settings (its secrets store or the
    host's environment variables), with the names your code reads: production doesn't read this
    machine's `.env`.
  - Optionally, a second project in the same Tripwire for production: with one project, the test
    chats sent while setting up land next to real users' conversations and get judged with them.
    Create it in Tripwire; its setup page shows its key and settings.
- **Next steps:** open the project in Tripwire (the check's `tripwire_url`); add an OpenAI key in
  Settings and turn on a signal so Tripwire starts judging conversations; later,
  `/tripwire-investigate` looks into what signals find, from this coding agent.

Don't commit unless the user asks.
