"""Tests for "is the SDK set up?" (tripwire/connect/sdk_check.py): how the SDK recorded the newest
trace, for any LLM library."""

import json

import pytest

from tests.test_connect_sign_in import owner  # noqa: F401
from tests.test_workspaces_api import as_user, laminar  # noqa: F401
from tripwire.api.app import app
from tripwire.connect.sdk_check import NEWEST_ROOT_SQL, RECENT_TRACES_SQL, get_laminar_sql
from tripwire.judge.fetch import SPANS_SQL
from tripwire.poller.laminar import LaminarError
from tripwire.poller.poll import ROOT_PARENT_ID

TRACE_ID = "4679605f-37c9-742e-f549-afdfdf0a7854"
ROOT_ID = "11111111-1111-1111-1111-111111111111"


def span(span_type, name, input, output, parent=ROOT_ID, span_id=None):
    """A span as Laminar's SQL returns it: input and output are JSON text."""
    return {"span_id": span_id or f"{len(name):08d}-0000-0000-0000-000000000000", "parent_span_id": parent,
            "name": name, "span_type": span_type, "started_utc": "2026-12-01 10:00:00.000000",
            "ended_utc": "2026-12-01 10:00:01.000000", "input": json.dumps(input),
            "output": json.dumps(output), "status": "", "events": [], "model": ""}


QUESTION = {"role": "user", "content": "Where is my order?"}
ASKS_FOR_TOOL = {"role": "assistant", "content": "",
                 "tool_calls": [{"id": "call_1", "name": "find_order", "arguments": "{}"}]}

# How a tool's result comes back to the model in the next LLM call's input, as Laminar stores it.
TOOL_RESULTS = {
    "openai": {"role": "tool", "tool_call_id": "call_1", "content": '{"status": "shipping"}'},
    "ai_sdk": {"role": "tool", "content": [{"type": "tool-result", "toolCallId": "call_1",
                                            "toolName": "find_order", "output": "shipping"}]},
    # Laminar doesn't know Anthropic's block type, so it keeps the blocks as JSON text.
    "anthropic": {"role": "user", "content": json.dumps(
        [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "shipping"}])},
    "anthropic_parsed": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "shipping"}]},
    "bedrock": {"role": "user", "content": json.dumps(
        [{"toolResult": {"toolUseId": "t1", "content": [{"text": "shipping"}]}}])},
    "gemini": {"role": "user", "content": json.dumps(
        [{"functionResponse": {"name": "find_order", "response": {"status": "shipping"}}}])},
}


def turn(tool_result=TOOL_RESULTS["openai"], **root):
    """A well set-up turn: an observed handler, an LLM call that asks for a tool, the tool, then a
    second LLM call that gets the tool's result and replies."""
    return [
        span("DEFAULT", "handle_turn", root.get("input", {"message": "Where is my order?"}),
             root.get("output", "It ships tomorrow."), parent=ROOT_PARENT_ID, span_id=ROOT_ID),
        # The request for the tool, in a reply layout the check doesn't read: only inputs count.
        span("LLM", "chat", [QUESTION], [{"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_1", "name": "find_order", "input": {}}]}]),
        span("TOOL", "find_order", {"id": "W1"}, {"status": "shipping"}),
        span("LLM", "chat", [QUESTION, ASKS_FOR_TOOL, tool_result],
             [{"role": "assistant", "content": "It ships tomorrow."}]),
    ]


def no_tools_turn():
    """One LLM call that answers straight away."""
    spans = turn()
    return [spans[0], span("LLM", "chat", [QUESTION], [{"role": "assistant", "content": "Tomorrow."}])]


class FakeLaminarSQL:
    """Answers the check's three queries: how many traces, the newest root, and its spans."""

    def __init__(self, traces=1, error=None):
        self.traces, self.error, self.asked = traces, error, []
        self.session_id = "conversation-1"
        self.spans = turn()

    def __call__(self, api_key, api_url):
        self.asked.append((api_key, api_url))
        return self

    def query(self, sql, parameters=None):
        if self.error:
            raise self.error
        if sql is RECENT_TRACES_SQL:
            return [{"traces": self.traces}]
        if sql is NEWEST_ROOT_SQL:
            return [{"trace_id": TRACE_ID, "session_id": self.session_id,
                     "started_utc": "2026-12-01 10:00:00.000000000"}] if self.traces else []
        if sql is SPANS_SQL:
            assert parameters["trace_id"] == TRACE_ID
            return self.spans
        raise AssertionError(f"unexpected query: {sql}")

    def close(self):
        pass


@pytest.fixture(autouse=True)
def laminar_sql(as_user):
    """The fake Laminar the check asks; as_user clears the override afterwards."""
    fake = FakeLaminarSQL()
    app.dependency_overrides[get_laminar_sql] = lambda: fake
    return fake


def check(client, key="ingest"):
    if key == "ingest":
        key = client.keys(client.project)[1]
    return client.post("/api/connect/check", headers={"Authorization": f"Bearer {key}"} if key else {})


def failed(body):
    """The names of the checks that failed, and the fix each one gives."""
    return {c["name"]: c["fix"] for c in body["checks"] if not c["ok"]}


def test_a_well_set_up_trace_is_healthy(owner, laminar_sql):
    laminar_sql.traces = 3
    body = check(owner).json()
    assert body == {"status": "healthy", "traces": 3, "minutes": 15, "trace_id": TRACE_ID,
                    "checks": [{"name": name, "ok": True} for name in (
                        "one_trace_per_turn", "llm_calls", "user_message", "assistant_reply",
                        "session_id", "tool_results")],
                    "laminar_url": f"http://laminar.test:5667/project/{owner.project}/traces",
                    "tripwire_url": f"http://testserver/p/{owner.project}/"}
    # Laminar is asked with Tripwire's own full key, never the ingest key sent here.
    assert laminar_sql.asked == [(owner.keys(owner.project)[0], "http://laminar.test:8000")]


def test_no_traces_yet(owner, laminar_sql):
    laminar_sql.traces = 0
    body = check(owner).json()
    assert (body["status"], body["traces"], body["trace_id"], body["checks"]) == ("no_traces", 0, None, [])


def test_a_lone_llm_call_means_the_turn_is_not_observed(owner, laminar_sql):
    llm = no_tools_turn()[1]
    laminar_sql.spans = [{**llm, "parent_span_id": ROOT_PARENT_ID}]
    body = check(owner).json()
    assert body["status"] == "needs_attention"
    assert list(failed(body)) == ["one_trace_per_turn"]
    assert "observe()" in failed(body)["one_trace_per_turn"]


def test_no_llm_span_means_the_client_is_not_instrumented(owner, laminar_sql):
    laminar_sql.spans = turn()[:1]
    fixes = failed(check(owner).json())
    assert list(fixes) == ["llm_calls"]
    assert "initialize" in fixes["llm_calls"]


@pytest.mark.parametrize("value", [None, "", "  ", {}, []])
def test_an_empty_root_input_or_output_is_flagged(owner, laminar_sql, value):
    laminar_sql.spans = turn(input=value, output=value)
    fixes = failed(check(owner).json())
    assert list(fixes) == ["user_message", "assistant_reply"]
    assert "no output" in fixes["assistant_reply"]


# What a chat UI shows: the reply, then its sources as HTML (as Ellen's respond() returns).
SOURCES_HTML = ('It ships tomorrow. (4.A, p. 17)\n\n<details class="sources"><summary>Show sources (1)</summary>'
                '<ul><li><a href="/viewer.html#page=17">4.A</a> (p. 17)</li></ul></details>')


@pytest.mark.parametrize("output", [SOURCES_HTML, "<p>It ships tomorrow.</p>", "It ships<br>tomorrow.",
                                    "<div class='reply'>It ships tomorrow.</div>"])
def test_markup_in_the_reply_is_flagged(owner, laminar_sql, output):
    laminar_sql.spans = turn(output=output)
    fixes = failed(check(owner).json())
    assert list(fixes) == ["assistant_reply"]
    assert "ignore_output" in fixes["assistant_reply"] and "setSpanOutput" in fixes["assistant_reply"]


@pytest.mark.parametrize("output", ["**$69.29** per credited hour (4.A, p. 17)", "Use a < b when 3 > 2.",
                                    "I <3 this contract", "Type <your order id> to look it up."])
def test_plain_text_and_markdown_replies_are_clean(owner, laminar_sql, output):
    laminar_sql.spans = turn(output=output)
    assert check(owner).json()["status"] == "healthy"


def test_a_missing_session_id_is_flagged(owner, laminar_sql):
    laminar_sql.session_id = ""
    fixes = failed(check(owner).json())
    assert list(fixes) == ["session_id"]
    assert "set_trace_session_id" in fixes["session_id"]


@pytest.mark.parametrize("library", TOOL_RESULTS)
def test_tool_results_are_seen_in_any_librarys_llm_input(owner, laminar_sql, library):
    laminar_sql.spans = turn(TOOL_RESULTS[library])
    body = check(owner).json()
    assert body["status"] == "healthy"
    assert "tool_results" in [c["name"] for c in body["checks"]]


@pytest.mark.parametrize("library", TOOL_RESULTS)
def test_tools_that_ran_outside_the_trace_are_flagged(owner, laminar_sql, library):
    laminar_sql.spans = [s for s in turn(TOOL_RESULTS[library]) if s["span_type"] != "TOOL"]
    fixes = failed(check(owner).json())
    assert list(fixes) == ["tool_results"]
    assert "TOOL" in fixes["tool_results"]


@pytest.mark.parametrize("library", TOOL_RESULTS)
def test_tool_results_from_earlier_turns_dont_count(owner, laminar_sql, library):
    # The agent resends the conversation: an earlier turn's tool result, then a new question.
    history = [QUESTION, ASKS_FOR_TOOL, TOOL_RESULTS[library],
               {"role": "assistant", "content": "It ships tomorrow."}, {"role": "user", "content": "Thanks!"}]
    laminar_sql.spans = [turn()[0], span("LLM", "chat", history, [{"role": "assistant", "content": "Welcome."}])]
    body = check(owner).json()
    assert body["status"] == "healthy"
    assert "tool_results" not in [c["name"] for c in body["checks"]]


def test_the_tool_check_is_skipped_when_no_tool_ran(owner, laminar_sql):
    laminar_sql.spans = no_tools_turn()
    body = check(owner).json()
    assert body["status"] == "healthy"
    assert "tool_results" not in [c["name"] for c in body["checks"]]


@pytest.mark.parametrize("key", [None, "not-a-key-of-any-project"])
def test_the_check_needs_a_projects_agent_key(owner, key):
    assert check(owner, key).status_code == 401


def test_the_check_says_when_laminar_cannot_answer(owner, laminar_sql):
    laminar_sql.error = LaminarError("HTTP 500: down")
    assert check(owner).status_code == 502
