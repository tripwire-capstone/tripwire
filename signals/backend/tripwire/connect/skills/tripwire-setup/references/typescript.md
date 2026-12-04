# TypeScript / JavaScript: Laminar's `@lmnr-ai/lmnr` SDK

The calls for each Phase 3 step in `SKILL.md`, under the same numbers. First find which setup case
the project is in: most of the work is getting step 3 right.

## Which setup case

| The project | Setup |
|---|---|
| Node.js, CommonJS (`require`, no `"type": "module"`) | `Laminar.initialize()` before the client is required. Auto-instrumentation works. |
| Node.js, ESM (`"type": "module"`, `.mjs`) or bundled (esbuild, webpack, Vite, tsup) | Laminar's `require` hook never sees ESM or bundled imports: pass the modules in `instrumentModules` (below). |
| Next.js | `instrumentation.ts` (below), plus `instrumentModules` or `Laminar.patch(...)`. |
| Vercel AI SDK (`ai`, `@ai-sdk/*`) | Its own telemetry hook (below); depends on the `ai` version. |
| LangChain / LangGraph JS | `instrumentModules.langchain` (below). |
| OpenAI Agents SDK (`@openai/agents`) | Auto in CommonJS; in ESM `instrumentModules: { openAIAgents: agents }`. |
| Claude Agent SDK (`@anthropic-ai/claude-agent-sdk`) | Auto in CommonJS; in ESM or when imported before initialize, wrap `query` with `Laminar.wrapClaudeAgentQuery(query)`. |
| Mastra | Laminar's `MastraExporter` in Mastra's observability config: https://laminar.sh/docs/integrations/mastra |
| Temporal | Interceptors on the worker and client: https://laminar.sh/docs/integrations/temporal |
| Edge runtime (Vercel Edge, Cloudflare Workers) | Not supported by the SDK: trace the turn where it runs on Node.js, or ask the user. |
| Anything else | Check https://laminar.sh/docs/integrations, otherwise wrap the call in a span yourself (step 7). |

When in doubt, pass `instrumentModules`: it works in CommonJS too, and the SDK recommends it
"if you don't see the autoinstrumentation working".

## 1–3. Settings, install, initialize

```bash
npm install @lmnr-ai/lmnr      # or pnpm add / yarn add / bun add
```

Load `.env` the way the app already does (`dotenv/config`, the framework's own), then, at the entry
point, before the LLM client is imported or created:

```ts
import { Laminar } from "@lmnr-ai/lmnr";

// Both, or a half-copied .env would send to Laminar's cloud: run untraced until then
if (process.env.LMNR_PROJECT_API_KEY && process.env.LMNR_BASE_URL) {
  Laminar.initialize({
    projectApiKey: process.env.LMNR_PROJECT_API_KEY,
    baseUrl: process.env.LMNR_BASE_URL,
    httpPort: Number(process.env.LMNR_HTTP_PORT ?? 443),
    grpcPort: Number(process.env.LMNR_GRPC_PORT ?? 8443),
  });
}
```

### ESM or bundled: `instrumentModules`

Pass each library the turn uses. The keys: `OpenAI`, `anthropic`, `cohere`, `langchain`,
`openAIAgents`, `claudeAgentSDK`, `openrouter`, `typesafe`, `playwright`, `puppeteer`, `stagehand`,
`kernel`, `opencode`, `piDurable`, `temporal`.

```ts
import { OpenAI } from "openai";
import * as anthropic from "@anthropic-ai/sdk";

Laminar.initialize({
  /* settings as above */
  instrumentModules: { OpenAI, anthropic },
});
```

### Next.js

`instrumentation.ts` at the project root (Next.js below 15 also needs
`experimental: { instrumentationHook: true }` in `next.config`):

```ts
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { Laminar } = await import("@lmnr-ai/lmnr");
    Laminar.initialize({ /* settings as above */ });
  }
}
```

And in `next.config`: `serverExternalPackages: ["@lmnr-ai/lmnr"]`. Imports inside
`instrumentation.ts` may not be the copies your routes use: if LLM calls don't show up, call
`Laminar.patch({ OpenAI, anthropic })` in the route or server module that makes them.

### Vercel AI SDK

- **`ai` v7:** once at the entry point (it initializes Laminar for you):
  ```ts
  import { registerTelemetry } from "ai";
  import { LaminarAiSdkTelemetry } from "@lmnr-ai/lmnr";

  registerTelemetry(new LaminarAiSdkTelemetry({ laminarOptions: { /* settings as above */ } }));
  ```
- **`ai` v5 / v6:** `Laminar.initialize(...)` as above, then on every `generateText` /
  `streamText` / `generateObject` call:
  ```ts
  import { getTracer } from "@lmnr-ai/lmnr";

  await generateText({ model, prompt, experimental_telemetry: { isEnabled: true, tracer: getTracer() } });
  ```

Either way, still wrap the turn in `observe` (step 4) so its calls land in one trace with the
session ID.

### LangChain / LangGraph

```ts
import * as CallbackManagerModule from "@langchain/core/callbacks/manager";
import * as ChatModelsModule from "@langchain/core/language_models/chat_models";
import * as LlmsModule from "@langchain/core/language_models/llms";
import * as SingletonsModule from "@langchain/core/singletons";
import * as LanggraphModule from "@langchain/langgraph";   // only if the app uses LangGraph

Laminar.initialize({
  /* settings as above */
  instrumentModules: {
    langchain: {
      callbackManagerModule: CallbackManagerModule,
      singletonsModule: SingletonsModule,
      chatModelsModule: ChatModelsModule,
      llmsModule: LlmsModule,
      langgraphModule: LanggraphModule,
    },
  },
});
```

## 4–5. One trace per turn, session

```ts
import { observe } from "@lmnr-ai/lmnr";

const reply = await observe(
  { name: "handle_turn", input: message, sessionId: conversationId },
  () => handleTurn(message, history),
);
```

When the function returns more than the reply (what a UI shows), or streams it, record the reply
text yourself:

```ts
await observe({ name: "handle_turn", input: message, sessionId, ignoreOutput: true }, async () => {
  ...
  Laminar.setSpanOutput(answer.text);   // the turn's reply, as Tripwire shows it
  return renderForUi(answer);           // what the user sees, unchanged
});
```

Setting the output without `ignoreOutput: true` doesn't work: the return value is recorded after
the function ends and replaces it. Inside a turn that's already wrapped, `Laminar.setTraceSessionId`
sets the session too.

## 6. Tools

```ts
const results = await observe({ name: "web_search", spanType: "TOOL", input: { query } }, () => webSearch(query));
```

## 7. Nested work

```ts
const docs = await observe({ name: "retrieve_docs", input: { query } }, () => retrieveDocs(query));
const bestDoc = await observe({ name: "document_reranker", input: { documents: docs, query } },
  () => rerank(docs, query));
const summary = await observe({ name: "summarization", input: { document: bestDoc } },
  () => summarize(bestDoc));
```

Pass `input` explicitly to choose what's recorded; without it, the function's arguments are.
Class methods can use the `observeDecorator({ name: "summarization" })` decorator instead.

## 8. Trace metadata

```ts
Laminar.setTraceMetadata({ route, retrievedIds: docs.map((d) => d.id), toolIterations });
```

Or `metadata: {...}` in `observe`'s options when the values are known up front.

## 9. User

```ts
Laminar.setTraceUserId(user.id);   // or userId in observe's options
```

## 10. Handled errors

```ts
} catch (e) {
  Laminar.getCurrentSpan()?.recordException(e as Error);
  Laminar.addSpanTags(["error"]);
  Laminar.setSpanOutput(fallbackReply);   // on the turn's span, the reply the user actually got
  return fallbackReply;
}
```

When the fallback is produced by a `try`/`catch` outside the turn (a request handler), don't move
the span out to the handler: requests that never became a turn (bad input) would become empty
traces. Catch inside the turn's span, record the reply the app will send, and re-throw so the
handler's own `catch` runs as before. `observe` records the re-thrown exception itself:

```ts
const reply = await observe({ name: "handle_turn", input: message, sessionId: conversationId }, async () => {
  try {
    return await runTurn(history, message);
  } catch (e) {
    Laminar.addSpanTags(["error"]);
    Laminar.setSpanOutput(FALLBACK_REPLY);   // the same text the handler sends
    throw e;
  }
});
```

## 11. Tags

```ts
Laminar.addSpanTags(["off_topic"]);   // or tags: [...] in observe's options
```

## 12. Feedback

Inside the turn, keep the trace ID with the reply: `const traceId = Laminar.getTraceId();`. When
feedback arrives:

```ts
import { LaminarClient } from "@lmnr-ai/lmnr";

const client = new LaminarClient({
  baseUrl: process.env.LMNR_BASE_URL,
  port: Number(process.env.LMNR_HTTP_PORT ?? 443),
  projectApiKey: process.env.LMNR_PROJECT_API_KEY,
});
await client.tags.tag(traceId, "thumbs_down");
```

If Laminar refuses it (401/403), the ingest-only key can't tag: report it, don't swap in another key.

## 14. Flush

Scripts, CLIs and serverless handlers, before they exit: `await Laminar.shutdown();` (or
`await Laminar.flush();` to send without shutting down, between serverless invocations).
