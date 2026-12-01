---
name: tripwire-setup
description: Instruments an AI agent so its traces reach a self-hosted Laminar watched by Tripwire. Use when a Tripwire setup prompt asks you to, or when adding Laminar tracing for a Tripwire install.
---

# Set up Tripwire tracing

Tripwire watches an agent's traces in a self-hosted Laminar and flags problems with signals. Your job
is to send this agent's traces there. The setup prompt that sent you here gives four values:

| Value | Example | Use |
|---|---|---|
| Base URL | `https://laminar.example.com` | `LMNR_BASE_URL` |
| HTTP port | `443` | `LMNR_HTTP_PORT` |
| gRPC port | `8443` | `LMNR_GRPC_PORT` |
| Project API key | `ingest key from the prompt` | `LMNR_PROJECT_API_KEY` |

The key is ingest-only: it can send traces but not read them. Still, treat it as a secret.

## Steps

1. **Find the agent's language and its LLM calls.** Python or TypeScript/JavaScript. Note the entry
   point (where the process starts) and which LLM client it uses (OpenAI, Anthropic, LangChain, the
   Vercel AI SDK, ...). If it's neither language, stop and tell the user.

2. **Put the values in the environment, never in code.** Add the four variables to the project's
   `.env` (or whatever it uses for local settings), and to its example env file without the key.
   Check that `.env` is git-ignored; if it isn't, tell the user before writing the key there.

   ```bash
   LMNR_PROJECT_API_KEY=<key>
   LMNR_BASE_URL=<base URL>
   LMNR_HTTP_PORT=<HTTP port>
   LMNR_GRPC_PORT=<gRPC port>
   ```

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
   Make that function's input the user's message and its output the reply text, not a request object
   or a structured result: Tripwire's Traces page lists the start of both. If the function takes or
   returns more, record just those: in Python, `@observe(input_formatter=lambda ...: message,
   ignore_output=True)` and `Laminar.set_span_output(reply_text)` inside the function.

6. **Flush before short-lived processes exit.** Scripts, CLIs and serverless handlers must call
   `Laminar.flush()` (Python) or `await Laminar.shutdown()` (TypeScript) before they exit, or the
   last spans are lost. Long-running servers don't need it.

7. **Check that a trace arrives.** Run the agent once with a short real input. Then ask the user to
   open Tripwire and click "Laminar's free tier features": the trace should be listed within a
   minute. If nothing arrives:
   - `Connection refused` or a timeout: the ports are wrong, or the base URL has a trailing path.
   - `401`/`403`: the key was copied wrong.
   - No error but no trace: the process exited before flushing (step 6), or `initialize` runs after
     the LLM client was imported.

8. **Report back** with the files you changed, where `initialize` is called, and whether the test
   trace arrived. Don't commit unless the user asks.
