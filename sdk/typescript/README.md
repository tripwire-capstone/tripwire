# tripwire-sdk (TypeScript / JavaScript)

Sends an AI agent's traces to Tripwire, where signals check each one.

```bash
npm install tripwire-sdk        # ESM + CommonJS + types, Node.js 18+
```

```ts
import { tripwire } from "tripwire-sdk";

tripwire.init();                     // before the LLM client is imported

const reply = await tripwire.trace(
  { input: message, session: conversationId },
  () => handleMessage(message, history),
);
```

## Settings

Copied from the project's setup page in Tripwire into the agent's `.env`:

| Variable | Default | Used for |
|---|---|---|
| `TRIPWIRE_URL` | none | where traces go, without a port |
| `TRIPWIRE_INGEST_KEY` | none | the project's ingest-only key |
| `TRIPWIRE_GRPC_PORT` | 8443 | sending traces |
| `TRIPWIRE_HTTP_PORT` | 443 | `tagTrace`, and sending traces with `init({ forceHttp: true })` |

While the URL or the key is missing, `init()` logs a warning and returns `false`. Every other call
then just runs the app's code, untraced. Edge runtimes (Vercel Edge, Cloudflare Workers) aren't
supported: `init()` stays off there.

## Calls

| Call | What it does |
|---|---|
| `init({ forceHttp?, instrument? })` | start tracing; `forceHttp` sends over HTTP instead of gRPC |
| `trace({ input, session, user, metadata, tags, output, name }, fn)` | one user message and the reply = one trace |
| `step(opts, fn)`, `tool(opts, fn)` | a step or a tool call inside the trace; `opts` is `{ name, input, output }` |
| `@stepMethod({ name, input, output })` | `step` as a method decorator; `input` is a function of the arguments |
| `setSession`, `setUser`, `setMetadata`, `setOutput` | details of the current trace |
| `tag(...tags)` | tag the current span |
| `recordError(error, tag = "error")` | record a caught error and tag the span |
| `traceId()` | the current trace's ID, to keep for feedback |
| `tagTrace(traceId, ...tags)` | tag a finished trace; throws `NotAllowed` on 401/403 |
| `flush()` / `shutdown()` | send waiting spans (serverless) / and stop (scripts, CLIs) |
| `patch(modules)` | trace libraries imported after `init()` (Next.js routes) |
| `wrapClaudeAgentQuery(query)` | Claude Agent SDK, when ESM or imported before `init()` |
| `aiSdkTelemetry({ forceHttp? })` | Vercel AI SDK v7: `registerTelemetry(tripwire.aiSdkTelemetry())` |
| `tracer()` | Vercel AI SDK v5/v6: `experimental_telemetry: { isEnabled: true, tracer: tripwire.tracer() }` |

`output: "manual"` records what you pass to `setOutput` instead of the return value. Use it when
the function returns more than the reply text, or returns a stream: a stream's text isn't recorded
on its own.

Strings are recorded JSON-encoded, so a message like `42` stays a string in Tripwire.

`@stepMethod` works with standard decorators and with `experimentalDecorators`.

### ESM or bundled apps

Pass the LLM libraries in, since they can't be patched on import:

```ts
import { OpenAI } from "openai";
import * as anthropic from "@anthropic-ai/sdk";

tripwire.init({ instrument: { openai: OpenAI, anthropic } });
```

Keys: `openai`, `anthropic`, `cohere`, `openrouter`, `openaiAgents`, `claudeAgentSdk`,
`langchain: { callbackManager, singletons, chatModels, llms, langgraph }`, `playwright`,
`puppeteer`, `stagehand`, `temporal`, `typesafe`, `kernel`, `opencode`.

Runs on Laminar's SDK (`@lmnr-ai/lmnr` 0.9.13).

## Development

```bash
npm install
npm test            # real spans over HTTP to a fake server (tests/fake.ts)
npm run typecheck
npm run build       # dist/: ESM, CommonJS and types
```
