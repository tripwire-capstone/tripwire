# Python: Laminar's `lmnr` SDK

The calls for each Phase 3 step in `SKILL.md`, under the same numbers.

## What it instruments on its own

Once `Laminar.initialize()` has run, these are traced with no further code, as long as they're
imported after it: OpenAI, Anthropic, Google GenAI and Vertex AI, Cohere, Groq, LiteLLM,
OpenRouter, LangChain, LangGraph, Pydantic AI, the OpenAI Agents SDK, Google ADK, deepagents,
Microsoft Agent Framework, the Claude Agent SDK, MCP, Temporal, Browser Use, Playwright, Patchright,
Skyvern, Kernel and Daytona. For anything else, wrap the call in a span yourself (step 7) and check
https://laminar.sh/docs/integrations for a newer integration.

### Calls it doesn't record

Tripwire's judge reads the reply from the LLM call that wrote it, so that call must be recorded.
Laminar (lmnr 0.9) doesn't record these; change the call, keeping what it returns:

- **OpenAI `client.responses.parse(..., text_format=Model)`.** Use `responses.create`, and parse
  the text yourself (`chat.completions.parse` *is* recorded):

  ```python
  from openai.lib._parsing._responses import type_to_text_format_param

  response = client.responses.create(model=model, input=messages,
                                     text={"format": type_to_text_format_param(Reply)})
  reply = Reply.model_validate_json(response.output_text)
  ```

  `type_to_text_format_param` is the function `responses.parse` uses to turn the model into a
  schema, so the request is the same as before, for any model. Don't build the schema by hand:
  OpenAI's strict mode rejects a plain `model_json_schema()` once the model has an optional field
  or a nested model. The import path is private; if an OpenAI release moves it, the import fails
  loudly. A refusal leaves `output_text` empty and `model_validate_json` raises, as `parse` would
  have failed one step later.

## 1–3. Settings, install, initialize

Load `.env` the way the app already does (python-dotenv, the framework's settings), then:

```bash
pip install lmnr        # or: uv add lmnr / poetry add lmnr
```

```python
import os
from lmnr import Laminar

# Both, or the app would crash on a half-copied .env: run untraced until then
if os.environ.get("LMNR_PROJECT_API_KEY") and os.environ.get("LMNR_BASE_URL"):
    Laminar.initialize(
        project_api_key=os.environ["LMNR_PROJECT_API_KEY"],
        base_url=os.environ["LMNR_BASE_URL"],
        http_port=int(os.environ.get("LMNR_HTTP_PORT", 443)),
        grpc_port=int(os.environ.get("LMNR_GRPC_PORT", 8443)),
    )
```

Without `initialize`, `@observe` and the span calls still run the code and record nothing.

Put it at the entry point (the module the app starts from), before any module that imports the LLM
client or framework is imported, even if that means moving those imports below it.

## 4–5. One trace per turn, session

`@observe` works on plain functions, `async def` functions and (async) generators.

```python
from lmnr import Laminar, observe

@observe(name="handle_turn", input_formatter=lambda message, *args, **kwargs: message)
def handle_turn(message, history, session_id):
    Laminar.set_trace_session_id(session_id)
    ...
    return reply
```

When the function returns more than the reply (what a UI shows), or streams it, record the reply
text yourself, and stop the return value from overwriting it:

```python
@observe(name="handle_turn", input_formatter=lambda message, *args, **kwargs: message,
         ignore_output=True)
def handle_turn(message, history, session_id):
    ...
    Laminar.set_span_output(answer.text)        # the turn's reply, as Tripwire shows it
    return render_for_ui(answer)                # what the user sees, unchanged
```

Setting the output without `ignore_output=True` doesn't work: the return value is recorded after
the function ends and replaces it.

The turn can't be decorated (it's a loop body, a callback you don't own)? Use a block instead:

```python
with Laminar.start_as_current_span(name="handle_turn", input=message, session_id=session_id):
    ...
    Laminar.set_span_output(reply)
```

## 6. Tools

```python
@observe(span_type="TOOL")
def web_search(query: str): ...
```

## 7. Nested work

```python
@observe(name="retrieve_docs", ignore_inputs=["self"])
def retrieve_docs(self, query): ...

@observe(name="document_reranker", ignore_inputs=["self"])
def rerank(self, documents, query): ...

@observe(name="summarization", ignore_inputs=["self"])
def summarize(self, document): ...
```

`ignore_inputs` drops arguments by name; `input_formatter` / `output_formatter` reshape what's
recorded (for example `output_formatter=lambda docs: [d.id for d in docs]`).

## 8. Trace metadata

Inside the turn, once the values are known:

```python
Laminar.set_trace_metadata({
    "route": route,
    "retrieved_ids": [doc.id for doc in docs],
    "tool_iterations": iterations,
})
```

Values must be strings, numbers, booleans or lists of them.

## 9. User

```python
Laminar.set_trace_user_id(current_user.id)
```

## 10. Handled errors

Where the exception is caught, inside the span:

```python
except SomeError as e:
    Laminar.get_current_span().record_exception(e)
    Laminar.add_span_tags(["error"])
    Laminar.set_span_output(fallback_reply)   # on the turn's span, the reply the user actually got
    return fallback_reply
```

When the fallback is produced by a `try`/`except` outside the turn function (a request handler),
don't move the span out to the handler. Catch inside the turn's span, record the reply the app will
send, and re-raise so the handler runs as before. `observe` records the re-raised exception and
marks the span as an error itself:

```python
@observe(name="handle_turn", input_formatter=lambda message, *args, **kwargs: message)
def handle_turn(message, history, session_id):
    Laminar.set_trace_session_id(session_id)
    try:
        return run_turn(message, history)
    except Exception:
        Laminar.add_span_tags(["error"])
        Laminar.set_span_output(FALLBACK_REPLY)   # the same text the handler sends
        raise
```

## 11. Tags

```python
Laminar.add_span_tags(["off_topic"])
```

Tags the span that's current when it runs. Call it inside the turn (or a step) so it lands in the
trace; outside any span it does nothing.

## 12. Feedback

Inside the turn, keep the trace ID with the reply (store it with the message, return it to the
client):

```python
trace_id = Laminar.get_trace_id()
```

When feedback arrives (a later request):

```python
import os
from lmnr import LaminarClient

client = LaminarClient(
    base_url=os.environ["LMNR_BASE_URL"],
    project_api_key=os.environ["LMNR_PROJECT_API_KEY"],
    port=int(os.environ.get("LMNR_HTTP_PORT", 443)),
)
client.tags.tag(trace_id, "thumbs_down")
```

If Laminar refuses it (401/403), the ingest-only key can't tag: report it, don't swap in another key.

## 14. Flush

Scripts, CLIs, serverless handlers, before they exit:

```python
Laminar.flush()
```
