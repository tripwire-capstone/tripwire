"""Real spans from Laminar's SDK, sent over HTTP to a fake Tripwire."""

import asyncio

import pytest

import tripwire
from conftest import NO_TAG_KEY

INPUT = "lmnr.span.input"
OUTPUT = "lmnr.span.output"
SESSION = "lmnr.association.properties.session_id"
USER = "lmnr.association.properties.user_id"
TAGS = "lmnr.association.properties.tags"


def test_a_trace_records_only_the_named_argument(spans):
    @tripwire.trace(input="message")
    def handle_message(message, history, session_id):
        tripwire.set_session(session_id)
        return "Hi there"

    handle_message("Hello", ["earlier"], "conv-1")
    trace = spans.take()["handle_message"]
    assert trace.json(INPUT) == "Hello"
    assert trace.json(OUTPUT) == "Hi there"
    assert trace.attributes[SESSION] == "conv-1"


def test_input_can_be_a_function_of_the_arguments(spans):
    @tripwire.trace(input=lambda request, **_: request["message"])
    def handle(request):
        return "ok"

    handle({"message": "Hello", "token": "secret"})
    assert spans.take()["handle"].json(INPUT) == "Hello"


def test_an_unknown_argument_name_fails_at_once():
    with pytest.raises(TypeError, match="no argument named 'msg'"):
        @tripwire.trace(input="msg")
        def handle_message(message):
            pass


def test_manual_output_keeps_the_reply_not_the_return_value(spans):
    @tripwire.trace(input="message", output="manual")
    def handle_message(message):
        tripwire.set_output("The reply")
        return {"html": "<p>The reply</p>", "sources": []}

    handle_message("Hello")
    assert spans.take()["handle_message"].json(OUTPUT) == "The reply"


def test_a_bare_trace_records_all_arguments(spans):
    @tripwire.trace
    def respond(message):
        return "ok"

    respond("Hello")
    assert spans.take()["respond"].json(INPUT) == {"message": "Hello"}


def test_async_traces_work(spans):
    @tripwire.trace(input="message")
    async def handle_message(message):
        return "async reply"

    assert asyncio.run(handle_message("Hello")) == "async reply"
    assert spans.take()["handle_message"].json(OUTPUT) == "async reply"


def test_steps_and_tools_land_in_the_same_trace(spans):
    class Pipeline:
        @tripwire.step(ignore=["self"])
        def retrieve_docs(self, query):
            return [{"id": 1}, {"id": 2}]

        @tripwire.step(name="document_reranker", output=lambda docs: [d["id"] for d in docs])
        def rerank(self, docs):
            return docs

    @tripwire.tool
    def web_search(query):
        return "results"

    @tripwire.trace(input="message")
    def handle_message(message):
        pipeline = Pipeline()
        pipeline.rerank(pipeline.retrieve_docs(message))
        web_search(message)
        return "done"

    handle_message("Hello")
    got = spans.take()
    assert got["retrieve_docs"].json(INPUT) == {"query": "Hello"}
    assert got["document_reranker"].json(OUTPUT) == [1, 2]
    assert got["web_search"].attributes["lmnr.span.type"] == "TOOL"
    assert len({span.trace_id for span in got.values()}) == 1


def test_input_and_ignore_together_are_refused():
    with pytest.raises(TypeError, match="input or ignore"):
        tripwire.step(input="query", ignore=["self"])


def test_a_trace_as_a_block(spans):
    with tripwire.start_trace(input="Hello", session="conv-2", user="u-7"):
        tripwire.set_output("Hi")
    trace = spans.take()["trace"]
    assert trace.json(INPUT) == "Hello"
    assert trace.json(OUTPUT) == "Hi"
    assert (trace.attributes[SESSION], trace.attributes[USER]) == ("conv-2", "u-7")


def test_user_metadata_and_tags(spans):
    @tripwire.trace(input="message")
    def handle_message(message):
        tripwire.set_user("u-1")
        tripwire.set_metadata({"route": "billing", "tool_iterations": 2})
        tripwire.tag("off_topic", "refused")
        return "ok"

    handle_message("Hello")
    attributes = spans.take()["handle_message"].attributes
    assert attributes[USER] == "u-1"
    assert attributes["lmnr.association.properties.metadata.route"] == "billing"
    assert set(attributes[TAGS]) == {"off_topic", "refused"}


def test_a_handled_error_is_recorded_and_tagged(spans):
    @tripwire.trace(input="message")
    def handle_message(message):
        try:
            raise TimeoutError("model timed out")
        except TimeoutError as error:
            tripwire.record_error(error)
            tripwire.set_output("Sorry, try again.")
            return "Sorry, try again."

    handle_message("Hello")
    trace = spans.take()["handle_message"]
    assert "exception" in trace.events
    assert "error" in trace.attributes[TAGS]


def test_trace_id_inside_and_outside_a_trace(spans):
    @tripwire.trace
    def handle_message():
        return tripwire.trace_id()

    found = handle_message()
    assert tripwire.trace_id() is None
    assert found.replace("-", "") == spans.take()["handle_message"].trace_id


def test_tag_trace_goes_over_http_with_the_key(spans):
    @tripwire.trace
    def handle_message():
        return tripwire.trace_id()

    found = handle_message()
    spans.take()
    tripwire.tag_trace(found, "thumbs_down")
    assert spans.tags[-1] == {"traceId": found, "names": ["thumbs_down"]}


def test_tag_trace_refused_raises_not_allowed(spans, monkeypatch):
    from tripwire import _tracing
    s = _tracing._settings_in_use
    monkeypatch.setattr(_tracing, "_settings_in_use",
                        type(s)(s.url, NO_TAG_KEY, s.http_port, s.grpc_port))
    monkeypatch.setattr(_tracing, "_client", None)
    with pytest.raises(tripwire.NotAllowed):
        tripwire.tag_trace("01234567-89ab-cdef-0123-456789abcdef", "thumbs_down")
