# TypeScript / JavaScript: Tripwire's SDK (`tripwire-sdk`)

The calls for each Phase 3 step in `SKILL.md`, under the same numbers. First find which setup case
the project is in: most of the work is getting step 3 right.

## Which setup case

| The project | Setup |
|---|---|
| Node.js, CommonJS (`require`, no `"type": "module"`) | `tripwire.init()` before the client is required. Auto-instrumentation works. |
| Node.js, ESM (`"type": "module"`, `.mjs`) or bundled (esbuild, webpack, Vite, tsup) | The SDK's `require` hook never sees ESM or bundled imports: pass the modules in `instrument` (below). |
| Next.js | `instrumentation.ts` (below), plus `instrument` or `tripwire.patch(...)`. |
| Vercel AI SDK (`ai`, `@ai-sdk/*`) | Its own telemetry hook (below); depends on the `ai` version. |
| LangChain / LangGraph JS | `instrument.langchain` (below). |
| OpenAI Agents SDK (`@openai/agents`) | Auto in CommonJS; in ESM `instrument: { openaiAgents: agents }`. |
| Claude Agent SDK (`@anthropic-ai/claude-agent-sdk`) | Auto in CommonJS; in ESM or when imported before `init()`, wrap `query` with `tripwire.wrapClaudeAgentQuery(query)`. |
| Mastra, Temporal | Not covered by `tripwire-sdk` yet. Tell the user and ask before going on: the way in is Laminar's own exporter or interceptors (https://laminar.sh/docs/integrations), given the `TRIPWIRE_*` settings. |
| Edge runtime (Vercel Edge, Cloudflare Workers) | Not supported by the SDK: trace the agent where it runs on Node.js, or ask the user. |
| Anything else | Wrap the calls in steps yourself (step 7). |

When in doubt, pass `instrument`: it works in CommonJS too.

## 1–3. Settings, install, initialize

```bash
npm install tripwire-sdk      # or pnpm add / yarn add / bun add
```

Load `.env` the way the app already does (`dotenv/config`, the framework's own), then, at the entry
point, before the LLM client is imported or created:

```ts
import { tripwire } from "tripwire-sdk";

tripwire.init();
```

`init()` reads `TRIPWIRE_URL`, `TRIPWIRE_INGEST_KEY`, `TRIPWIRE_HTTP_PORT` and
`TRIPWIRE_GRPC_PORT`. While the URL or the key is missing (and on an edge runtime) it logs one
warning and does nothing, so the app runs untraced: don't add your own check around it.

### HTTP instead of gRPC

Traces go over gRPC by default. Only when the user asks for it, or gRPC can't get through (a proxy
or host that only passes HTTPS, gRPC errors in the app's logs):

```ts
tripwire.init({ forceHttp: true });
```

Traces then go over HTTP to `TRIPWIRE_HTTP_PORT`, and `TRIPWIRE_GRPC_PORT` isn't used. Pass the
same option everywhere the SDK is initialized (`init`, `aiSdkTelemetry`).

### ESM or bundled: `instrument`

Pass each library the agent uses. The keys: `openai`, `anthropic`, `cohere`, `langchain`,
`openaiAgents`, `claudeAgentSdk`, `openrouter`, `typesafe`, `playwright`, `puppeteer`, `stagehand`,
`kernel`, `opencode`, `piDurable`, `temporal`.

```ts
import { OpenAI } from "openai";
import * as anthropic from "@anthropic-ai/sdk";

tripwire.init({ instrument: { openai: OpenAI, anthropic } });
```

### Next.js

`instrumentation.ts` at the project root (Next.js below 15 also needs
`experimental: { instrumentationHook: true }` in `next.config`):

```ts
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { tripwire } = await import("tripwire-sdk");
    tripwire.init();
  }
}
```

And in `next.config`: `serverExternalPackages: ["tripwire-sdk", "@lmnr-ai/lmnr"]` (the second is
the tracing library the SDK runs on). Imports inside `instrumentation.ts` may not be the copies
your routes use: if LLM calls don't show up, call `tripwire.patch({ openai: OpenAI, anthropic })`
in the route or server module that makes them (same keys as `instrument`).

### Vercel AI SDK

- **`ai` v7:** once at the entry point (it initializes the SDK for you, in place of `init()`):
  ```ts
  import { registerTelemetry } from "ai";
  import { tripwire } from "tripwire-sdk";

  registerTelemetry(tripwire.aiSdkTelemetry());     // aiSdkTelemetry({ forceHttp: true }) for HTTP
  ```
- **`ai` v5 / v6:** `tripwire.init()` as above, then on every `generateText` /
  `streamText` / `generateObject` call:
  ```ts
  await generateText({ model, prompt, experimental_telemetry: { isEnabled: true, tracer: tripwire.tracer() } });
  ```

Either way, still wrap the function in `tripwire.trace` (step 4) so its calls land in one trace with
the session ID.

### LangChain / LangGraph

```ts
import * as CallbackManagerModule from "@langchain/core/callbacks/manager";
import * as ChatModelsModule from "@langchain/core/language_models/chat_models";
import * as LlmsModule from "@langchain/core/language_models/llms";
import * as SingletonsModule from "@langchain/core/singletons";
import * as LanggraphModule from "@langchain/langgraph";   // only if the app uses LangGraph

tripwire.init({
  instrument: {
    langchain: {
      callbackManager: CallbackManagerModule,
      singletons: SingletonsModule,
      chatModels: ChatModelsModule,
      llms: LlmsModule,
      langgraph: LanggraphModule,
    },
  },
});
```

## 4–5. One trace per user message, session

```ts
import { tripwire } from "tripwire-sdk";

const reply = await tripwire.trace(
  { name: "handle_message", input: message, session: conversationId },
  () => handleMessage(message, history),
);
```

Always pass `name`: an arrow function has none of its own.

When the function returns more than the reply (what a UI shows), or streams it, record the reply
text yourself:

```ts
await tripwire.trace({ name: "handle_message", input: message, session, output: "manual" }, async () => {
  ...
  tripwire.setOutput(answer.text);      // the trace's reply, as Tripwire shows it
  return renderForUi(answer);           // what the user sees, unchanged
});
```

Setting the output without `output: "manual"` doesn't work: the return value is recorded after
the function ends and replaces it. Inside a trace that's already wrapped, `tripwire.setSession`
sets the session too.

## 6. Tools

```ts
const results = await tripwire.tool({ name: "web_search", input: { query } }, () => webSearch(query));
```

## 7. Nested work

```ts
const docs = await tripwire.step({ name: "retrieve_docs", input: { query } }, () => retrieveDocs(query));
const bestDoc = await tripwire.step({ name: "document_reranker", input: { documents: docs, query } },
  () => rerank(docs, query));
const summary = await tripwire.step({ name: "summarization", input: { document: bestDoc } },
  () => summarize(bestDoc));
```

Pass `input` explicitly to choose what's recorded; without it, the function's arguments are.
Class methods can use the `@tripwire.stepMethod({ name: "summarization" })` decorator instead.

## 8. Trace metadata

```ts
tripwire.setMetadata({ route, retrievedIds: docs.map((d) => d.id), toolIterations });
```

Or `metadata: {...}` in `trace`'s options when the values are known up front.

## 9. User

```ts
tripwire.setUser(user.id);   // or user in trace's options
```

## 10. Handled errors

```ts
} catch (e) {
  tripwire.recordError(e);                // records it on the span and tags it `error`
  tripwire.setOutput(fallbackReply);      // on the trace's top span, the reply the user actually got
  return fallbackReply;
}
```

For a step's fallback, a more specific tag: `tripwire.recordError(e, "triage_fallback")`.

When the fallback is produced by a `try`/`catch` outside the traced function (a request handler), don't move
the span out to the handler: requests that never reach the agent (bad input) would become empty
traces. Catch inside the trace's top span, record the reply the app will send, and re-throw so the
handler's own `catch` runs as before. `trace` records the re-thrown exception itself:

```ts
const reply = await tripwire.trace({ name: "handle_message", input: message, session: conversationId }, async () => {
  try {
    return await runTurn(history, message);
  } catch (e) {
    tripwire.tag("error");
    tripwire.setOutput(FALLBACK_REPLY);   // the same text the handler sends
    throw e;
  }
});
```

## 11. Tags

```ts
tripwire.tag("off_topic");   // or tags: [...] in trace's options
```

## 12. Feedback

Inside the trace, keep the trace ID with the reply: `const traceId = tripwire.traceId();`. When
feedback arrives:

```ts
await tripwire.tagTrace(traceId, "thumbs_down");
```

It uses the same settings as `init()`, over `TRIPWIRE_HTTP_PORT` whether or not HTTP is turned on
for traces. If it throws `NotAllowed`, the ingest-only key can't tag: report it, don't swap in
another key.

## 14. Flush

Scripts, CLIs and serverless handlers, before they exit: `await tripwire.shutdown();` (or
`await tripwire.flush();` to send without shutting down, between serverless invocations).
