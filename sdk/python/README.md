# tripwire-sdk (Python)

Sends an AI agent's traces to Tripwire, where signals check each one.

```bash
pip install tripwire-sdk
```

```python
import tripwire

tripwire.init()                      # before the LLM client is imported

@tripwire.trace(input="message")
def handle_message(message, history, session_id):
    tripwire.set_session(session_id)
    ...
    return reply
```

## Settings

Copied from the project's setup page in Tripwire into the agent's `.env`:

| Variable | Default | Used for |
|---|---|---|
| `TRIPWIRE_URL` | none | where traces go, without a port |
| `TRIPWIRE_INGEST_KEY` | none | the project's ingest-only key |
| `TRIPWIRE_GRPC_PORT` | 8443 | sending traces |
| `TRIPWIRE_HTTP_PORT` | 443 | `tag_trace`, and sending traces with `init(force_http=True)` |

While the URL or the key is missing, `init()` logs a warning and the app runs untraced.

## Calls

| Call | What it does |
|---|---|
| `init(force_http=False)` | start tracing; `force_http=True` sends over HTTP instead of gRPC |
| `flush()` | send waiting spans (scripts, serverless) |
| `@trace(input=, output=, name=)` | one user message and the reply = one trace |
| `start_trace(input=, session=, user=, name=)` | the same, as a `with` block |
| `@step(...)`, `@tool(...)` | a step or a tool call inside the trace; also take `ignore=` |
| `set_session`, `set_user`, `set_metadata`, `set_output` | details of the current trace |
| `tag(*tags)` | tag the current span |
| `record_error(error, tag="error")` | record a caught exception and tag the span |
| `trace_id()` | the current trace's ID, to keep for feedback |
| `tag_trace(trace_id, *tags)` | tag a finished trace; raises `NotAllowed` on 401/403 |

`input` is an argument's name or a function of the arguments. `output` is `"manual"` (record it
with `set_output`) or a function of the return value.

Runs on Laminar's SDK (`lmnr` 0.9.6), which instruments OpenAI, Anthropic, LangChain and other clients
on its own once `init()` has run.

## Development

```bash
uv sync
uv run pytest
```

The tests send real spans over HTTP to a fake server (`tests/conftest.py`).
