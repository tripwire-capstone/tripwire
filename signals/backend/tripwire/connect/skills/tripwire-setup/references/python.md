# Python: Tripwire's SDK (`tripwire-sdk`)

The calls for each Phase 3 step in `SKILL.md`, under the same numbers. The package is
`tripwire-sdk`; the import is `tripwire`.

## What it instruments on its own

Once `tripwire.init()` has run, these are traced with no further code, as long as they're
imported after it: OpenAI, Anthropic, Google GenAI and Vertex AI, Cohere, Groq, LiteLLM,
OpenRouter, LangChain, LangGraph, Pydantic AI, the OpenAI Agents SDK, Google ADK, deepagents,
Microsoft Agent Framework, the Claude Agent SDK, MCP, Temporal, Browser Use, Playwright, Patchright,
Skyvern, Kernel and Daytona. For anything else, wrap the call in a step yourself (step 7).

### Calls it doesn't record

Tripwire's judge reads the reply from the LLM call that wrote it, so that call must be recorded.
The SDK doesn't record these; change the call, keeping what it returns:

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

Load `.env` the way the app already does (python-dotenv, the framework's settings), before
`init()`: it reads the settings from the environment. Then:

```bash
pip install tripwire-sdk        # or: uv add tripwire-sdk / poetry add tripwire-sdk
```

```python
import tripwire

tripwire.init()
```

`init()` reads `TRIPWIRE_URL`, `TRIPWIRE_INGEST_KEY`, `TRIPWIRE_HTTP_PORT` and
`TRIPWIRE_GRPC_PORT`. While the URL or the key is missing it logs one warning and does nothing,
so the app runs untraced: don't add your own check around it. Without `init()`, the decorators
and calls below still run the code and record nothing.

Put it at the entry point (the module the app starts from), before any module that imports the LLM
client or framework is imported, even if that means moving those imports below it.

### HTTP instead of gRPC

Traces go over gRPC by default. Only when the user asks for it, or gRPC can't get through (a proxy
or host that only passes HTTPS, gRPC errors in the app's logs):

```python
tripwire.init(force_http=True)
```

Traces then go over HTTP to `TRIPWIRE_HTTP_PORT`, and `TRIPWIRE_GRPC_PORT` isn't used.

## 4–5. One trace per user message, session

`@tripwire.trace` works on plain functions, `async def` functions and (async) generators.

```python
import tripwire

@tripwire.trace(input="message")
def handle_message(message, history, session_id):
    tripwire.set_session(session_id)
    ...
    return reply
```

`input` names the argument that holds the user's message: only that argument is recorded as the
trace's input. It can also be a function of the arguments, for a message inside an object:
`input=lambda request, **_: request.message`. The span is named after the function; pass
`name="..."` to change it.

When the function returns more than the reply (what a UI shows), or streams it, record the reply
text yourself, and stop the return value from overwriting it:

```python
@tripwire.trace(input="message", output="manual")
def handle_message(message, history, session_id):
    ...
    tripwire.set_output(answer.text)        # the trace's reply, as Tripwire shows it
    return render_for_ui(answer)            # what the user sees, unchanged
```

Setting the output without `output="manual"` doesn't work: the return value is recorded after
the function ends and replaces it.

The function can't be decorated (it's a loop body, a callback you don't own)? Use a block instead:

```python
with tripwire.start_trace(input=message, session=session_id):
    ...
    tripwire.set_output(reply)
```

## 6. Tools

```python
@tripwire.tool
def web_search(query: str): ...
```

## 7. Nested work

```python
@tripwire.step(ignore=["self"])
def retrieve_docs(self, query): ...

@tripwire.step(name="document_reranker", ignore=["self"])
def rerank(self, documents, query): ...

@tripwire.step(name="summarization", ignore=["self"])
def summarize(self, document): ...
```

`ignore` drops arguments by name. `input` chooses what's recorded instead, as in `trace`: an
argument's name or a function of the arguments (use one or the other, not both). `output` is a
function of the return value (for example `output=lambda docs: [d.id for d in docs]`), or
`"manual"`. `@tripwire.tool` takes the same options.

## 8. Trace metadata

Inside the trace, once the values are known:

```python
tripwire.set_metadata({
    "route": route,
    "retrieved_ids": [doc.id for doc in docs],
    "tool_iterations": iterations,
})
```

Values must be strings, numbers, booleans or lists of them.

## 9. User

```python
tripwire.set_user(current_user.id)
```

## 10. Handled errors

Where the exception is caught, inside the span:

```python
except SomeError as e:
    tripwire.record_error(e)                  # records it on the span and tags it `error`
    tripwire.set_output(fallback_reply)       # on the trace's top span, the reply the user actually got
    return fallback_reply
```

For a step's fallback, a more specific tag: `tripwire.record_error(e, tag="triage_fallback")`.

When the fallback is produced by a `try`/`except` outside the traced function (a request handler),
don't move the span out to the handler. Catch inside the trace's top span, record the reply the app will
send, and re-raise so the handler runs as before. `trace` records the re-raised exception and
marks the span as an error itself:

```python
@tripwire.trace(input="message")
def handle_message(message, history, session_id):
    tripwire.set_session(session_id)
    try:
        return run_turn(message, history)
    except Exception:
        tripwire.tag("error")
        tripwire.set_output(FALLBACK_REPLY)   # the same text the handler sends
        raise
```

## 11. Tags

```python
tripwire.tag("off_topic")
```

Tags the span that's current when it runs. Call it inside the trace (or a step) so it lands in the
trace; outside any span it does nothing.

## 12. Feedback

Inside the trace, keep the trace ID with the reply (store it with the message, return it to the
client):

```python
trace_id = tripwire.trace_id()
```

When feedback arrives (a later request):

```python
tripwire.tag_trace(trace_id, "thumbs_down")
```

It uses the same settings as `init()`, over `TRIPWIRE_HTTP_PORT` whether or not HTTP is turned
on for traces. If it raises `tripwire.NotAllowed`, the ingest-only key can't tag: report it, don't
swap in another key.

## 14. Flush

Scripts, CLIs, serverless handlers, before they exit:

```python
tripwire.flush()
```
