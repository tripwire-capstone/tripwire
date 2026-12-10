# Any other language: OpenTelemetry straight to Tripwire

Tripwire's SDK covers Python and TypeScript. From any other language, Tripwire takes standard
OpenTelemetry traces (OTLP) and reads a few `lmnr.*` span attributes for what the SDK would set:
they're what its judge sees. Write the attribute names exactly as below. The calls for each
Phase 3 step in `SKILL.md` are below, under the same numbers.

Use the language's own OpenTelemetry SDK (Go `go.opentelemetry.io/otel`, Java
`io.opentelemetry`, .NET `OpenTelemetry`, Ruby `opentelemetry-sdk`, Rust `opentelemetry`, ...). If
the app already sets up OpenTelemetry, tell the user and ask before adding Tripwire's exporter
next to it (`SKILL.md`, Phase 1).

## Attributes Tripwire reads

| Attribute | On | Value | Used for |
|---|---|---|---|
| `lmnr.span.input` | the top span (and any step) | JSON text: the user's message as a JSON string, e.g. `"\"How do I...\""` | Tripwire's judge |
| `lmnr.span.output` | the top span (and any step) | JSON text: the reply as a JSON string | the judge |
| `lmnr.association.properties.session_id` | the top span | the conversation's ID | how Tripwire links a session's traces. The standard `session.id` **isn't read**: use this name. |
| `lmnr.association.properties.user_id` | the top span | the user's ID | the Traces page |
| `lmnr.association.properties.tags` | the top span | string array | filters |
| `lmnr.association.properties.metadata.<key>` | the top span | one attribute per key; JSON text for anything but a plain value | trace metadata |
| `lmnr.span.type` | any span | `DEFAULT`, `LLM` or `TOOL` | span kind; usually inferred (below) |

Tripwire JSON-parses `lmnr.span.input` / `lmnr.span.output` and falls back to the plain text if
that fails, so always JSON-encode them: a message like `42` or `true` would otherwise turn into a
number or a boolean.

## 1–3. Settings, install, initialize

Install the language's OpenTelemetry SDK and its OTLP trace exporter with the project's package
manager. Configure one exporter, from the `TRIPWIRE_*` settings (read them from the environment;
never paste the key into code). The ports are only set when they aren't the defaults: use 8443 for
`TRIPWIRE_GRPC_PORT` and 443 for `TRIPWIRE_HTTP_PORT` when they're missing.

- **gRPC (the default):** endpoint `$TRIPWIRE_URL:$TRIPWIRE_GRPC_PORT`, with gRPC metadata
  `authorization: Bearer $TRIPWIRE_INGEST_KEY`. The key must be lowercase `authorization`, and it
  must go in gRPC metadata: plain HTTP headers on a gRPC exporter aren't read.
- **HTTP (protobuf or JSON),** only when the user asks for it or gRPC can't get through (`SKILL.md`,
  Phase 3, step 3): endpoint `$TRIPWIRE_URL:$TRIPWIRE_HTTP_PORT/v1/traces` (spell out the path:
  HTTP exporters don't add it), header `Authorization: Bearer $TRIPWIRE_INGEST_KEY`.

When `TRIPWIRE_INGEST_KEY` or `TRIPWIRE_URL` isn't set, skip setting up the tracer provider:
OpenTelemetry's default records nothing, and the app runs untraced instead of failing.

Most OpenTelemetry SDKs read the standard variables, so this can be done without code by deriving
them from the `TRIPWIRE_*` settings where the app's environment is set up:

```bash
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=grpc
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=$TRIPWIRE_URL:$TRIPWIRE_GRPC_PORT
OTEL_EXPORTER_OTLP_TRACES_HEADERS=authorization=Bearer%20$TRIPWIRE_INGEST_KEY
OTEL_SERVICE_NAME=<the app's name>
```

Register the tracer provider with a batch span processor at the entry point, before the LLM client
is created.

### The LLM calls

Each trace needs at least one LLM span. Tripwire marks a span as LLM
when it carries OpenTelemetry's GenAI attributes, so in order of preference:

1. The LLM client or framework already emits GenAI spans (some do, behind a setting), or the
   language has an OpenTelemetry instrumentation for it: turn that on.
2. Otherwise wrap each LLM call in a span and set:
   - `gen_ai.operation.name` = `chat`
   - `gen_ai.system` (`openai`, `anthropic`, ...) and `gen_ai.request.model` (needed for cost)
   - `gen_ai.input.messages` and `gen_ai.output.messages`: JSON text, a list of
     `{"role": ..., "parts": [{"type": "text", "content": ...}]}`
   - `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` when the response has them

## 4–5. One trace per user message, session

Start a span around the function that handles one user message, make it current so every span inside
becomes its child, and set on it:

- `lmnr.span.input` = the user's message alone, JSON-encoded
- `lmnr.association.properties.session_id` = the conversation's ID
- before it ends, `lmnr.span.output` = the reply text alone, JSON-encoded (not what a UI shows)

If the LLM calls start their own traces instead of nesting under the top span, that span isn't
current where they run (a lost context across threads, goroutines or async tasks): pass the
context along.

## 6. Tools

A span per tool call with `gen_ai.operation.name` = `execute_tool` (or `lmnr.span.type` = `TOOL`),
its arguments in `lmnr.span.input` and its result in `lmnr.span.output`, both JSON-encoded. When a
tool's result goes back to the model, put it in the next LLM span's `gen_ai.input.messages` as a
message with role `tool`: that's how Tripwire's judge sees it.

## 7. Nested work

A child span per step, with a descriptive name (`retrieve_docs`, `document_reranker`,
`summarization`), and `lmnr.span.input` / `lmnr.span.output` holding the actual input and output.

## 8. Trace metadata

On the top span: `lmnr.association.properties.metadata.<key>` per value, for example
`lmnr.association.properties.metadata.route` = `billing`.

## 9. User

On the top span: `lmnr.association.properties.user_id`.

## 10. Handled errors

Where the exception is caught: record it on the current span (`RecordError` / `recordException`,
depending on the language), set the span's status to error, and add `error` to
`lmnr.association.properties.tags` on the top span. Set `lmnr.span.output` to the fallback reply
the user actually got. If the fallback comes from error handling outside the traced function (a request
handler), don't start the top span in the handler, where requests that never reach the agent
(bad input) would make empty traces: set the fallback output and the tag on the top span when
the error comes out of the traced function, then return or re-raise the error as the code already does.

## 11. Tags

`lmnr.association.properties.tags` on the top span, as a string array. Set the whole array
once, when the trace knows its tags: setting the attribute again replaces it.

## 12. Feedback

Keep the trace ID (from the top span's context, as 32 hex characters) with the reply. When
feedback arrives, tag that trace over HTTP (whichever way traces are sent):

```
POST $TRIPWIRE_URL:$TRIPWIRE_HTTP_PORT/v1/tag
Authorization: Bearer $TRIPWIRE_INGEST_KEY
Content-Type: application/json

{"traceId": "<the trace ID as a UUID: 8-4-4-4-12 hex>", "names": ["thumbs_down"]}
```

If it's refused (401/403), the ingest-only key can't tag: report it, don't swap in another key.

## 14. Flush

Before a short-lived process exits, call the tracer provider's `Shutdown` / `ForceFlush`: a batch
processor otherwise drops the spans it hasn't sent yet.
