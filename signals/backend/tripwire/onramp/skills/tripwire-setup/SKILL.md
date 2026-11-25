---
name: tripwire-setup
description: Instruments an AI agent so its traces reach a self-hosted Laminar watched by Tripwire, then checks a trace arrived. Use after Tripwire's install script (or a Tripwire setup prompt) asks you to, or when adding Laminar tracing for a Tripwire install.
---

# Set up Tripwire tracing

Tripwire watches an agent's traces in a self-hosted Laminar and flags problems with signals. Your job
is to send this agent's traces there, then check that one arrived.

Tripwire's install script has usually written these to the project's `.env` already (grep for the
names; don't print the file, it holds secrets). If you were sent here by a pasted setup prompt
instead, it gives the same values.

| Variable | Example | What it is |
|---|---|---|
| `LMNR_BASE_URL` | `https://laminar.example.com` | where traces go |
| `LMNR_HTTP_PORT` | `443` | |
| `LMNR_GRPC_PORT` | `8443` | |
| `LMNR_PROJECT_API_KEY` | (secret) | the project's ingest-only key |
| `TRIPWIRE_URL` | `https://laminar.example.com/tripwire` | Tripwire, for the check in step 7 |

The key is ingest-only: it can send traces but not read them. Still, treat it as a secret.

## Steps

1. **Find the agent's language and its LLM calls.** Python or TypeScript/JavaScript. Note the entry
   point (where the process starts) and which LLM client it uses (OpenAI, Anthropic, LangChain, the
   Vercel AI SDK, ...). If it's neither language, stop and tell the user.

2. **Make sure the values reach the process, never in code.** If they aren't in `.env` yet (pasted
   prompt), add them, and add the names to the example env file without the key. Check that `.env`
   is git-ignored; if it isn't, tell the user. If the app doesn't load `.env` by itself, load it the
   way the project already loads settings (python-dotenv, `dotenv/config`, the framework's own).

3. **Install the SDK** with the project's package manager.
   - Python: `lmnr` (for example `pip install lmnr` or `uv add lmnr`)
   - TypeScript: `@lmnr-ai/lmnr` (for example `npm install @lmnr-ai/lmnr`)

4. **Initialize Laminar once, at the entry point, before the LLM client is created or imported.**
   Pass the base URL and both ports: the defaults point at Laminar's hosted service.

   Python:

   ```python
   import os
   from lmnr import Laminar

   Laminar.initialize(
       project_api_key=os.environ["LMNR_PROJECT_API_KEY"],
       base_url=os.environ["LMNR_BASE_URL"],
       http_port=int(os.environ["LMNR_HTTP_PORT"]),
       grpc_port=int(os.environ["LMNR_GRPC_PORT"]),
   )
   ```

   TypeScript:

   ```ts
   import { Laminar } from "@lmnr-ai/lmnr";

   Laminar.initialize({
     projectApiKey: process.env.LMNR_PROJECT_API_KEY,
     baseUrl: process.env.LMNR_BASE_URL,
     httpPort: Number(process.env.LMNR_HTTP_PORT),
     grpcPort: Number(process.env.LMNR_GRPC_PORT),
   });
   ```

   Laminar instruments the common LLM clients by itself once initialized. For a client or framework
   it doesn't cover, follow Laminar's integration docs: https://docs.laminar.sh

5. **Group each conversation into one trace.** Tripwire judges whole conversations, so wrap the
   function that handles one user turn or one task with `@observe()` (Python) or `observe()`
   (TypeScript), and set a session ID that stays the same for the whole conversation
   (`Laminar.set_trace_session_id(...)` in Python, `sessionId` in TypeScript's `observe` options).
   If the agent already has a conversation or thread ID, use it.

6. **Flush before short-lived processes exit.** Scripts, CLIs and serverless handlers must call
   `Laminar.flush()` (Python) or `await Laminar.shutdown()` (TypeScript) before they exit, or the
   last spans are lost. Long-running servers don't need it.

7. **Check that a trace arrives.** Run the agent once with a short real input, then ask Tripwire
   (it answers with how many traces the project got in the last 15 minutes):

   ```bash
   set -a; . ./.env; set +a
   curl -fsS -X POST -H "Authorization: Bearer $LMNR_PROJECT_API_KEY" "$TRIPWIRE_URL/api/onramp/check"
   ```

   `"traces": 0` right after the run can mean Laminar is still writing it: wait 20 seconds and ask
   again, twice at most. Without `TRIPWIRE_URL` (pasted prompt), ask the user to open Tripwire and
   click "Laminar's free tier features" instead. If nothing arrives:
   - `Connection refused` or a timeout: the ports are wrong, or the base URL has a trailing path.
   - `401`/`403`: the key was copied wrong.
   - No error but no trace: the process exited before flushing (step 6), or `initialize` runs after
     the LLM client was imported.

8. **Report back** with the files you changed, where `initialize` is called, and whether the test
   trace arrived. Don't commit unless the user asks. Mention that once signals find problems,
   `/tripwire-investigate` can look into them from this coding agent.
