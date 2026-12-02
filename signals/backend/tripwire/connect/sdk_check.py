"""Is the SDK set up? Asked by /tripwire-setup once it has added tracing:

    POST /api/connect/check    with the project's ingest key (Authorization: Bearer ...)

It counts the traces Laminar got in the last minutes and checks how the SDK recorded the newest
one: healthy, needs_attention (each failed check carries a fix for the coding agent) or no_traces.
It reads spans only, through Tripwire's own Laminar key: no judge, so no OpenAI key needed.
"""

import hmac
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import crypto
from ..api.db import get_conn
from ..api.projects import find_by_id
from ..judge.fetch import fetch_spans
from ..poller.laminar import LaminarError, LaminarSQL
from ..poller.poll import ROOT_PARENT_ID, SESSION_ID, parse_laminar_time
from ..project_keys import project_key
from . import public_url

router = APIRouter()

CHECK_MINUTES = 15

# Root spans only: one per trace.
RECENT_TRACES_SQL = f"""
SELECT count() AS traces
FROM spans
WHERE start_time > now() - INTERVAL {{minutes:UInt32}} MINUTE
  AND toString(parent_span_id) = '{ROOT_PARENT_ID}'
"""

# The newest finished trace's root span, with its session ID as the poller reads it.
NEWEST_ROOT_SQL = f"""
SELECT trace_id, {SESSION_ID} AS session_id, toString(start_time, 'UTC') AS started_utc
FROM spans
WHERE start_time > now() - INTERVAL {{minutes:UInt32}} MINUTE
  AND toString(parent_span_id) = '{ROOT_PARENT_ID}'
ORDER BY end_time DESC
LIMIT 1
"""

# What each failed check tells the coding agent to change.
FIXES = {
    "one_trace_per_turn": "The trace is a lone LLM call: each call becomes its own trace. Wrap the function "
                          "that handles one user turn in observe() so the turn's calls share one trace.",
    "llm_calls": "No LLM call was recorded. Call Laminar.initialize before the LLM client is imported or "
                 "created; for a client Laminar doesn't instrument, see https://docs.laminar.sh",
    "user_message": "The turn's root span has no input. observe() records the wrapped function's "
                    "arguments: wrap the function that receives the user's message.",
    "assistant_reply": "The turn's root span has no output. Return the reply from the observed function "
                       "(for a streamed reply, set it with Laminar.set_span_output / Laminar.setSpanOutput).",
    "session_id": "No session ID, so turns of one conversation can't be linked. Set one that stays the "
                  "same for the whole conversation: Laminar.set_trace_session_id(...) in Python, "
                  "sessionId in observe's options in TypeScript.",
    "tool_results": "Tool results went back to the model, but no tool ran inside the trace. Wrap each "
                    "tool function with observe(span_type=\"TOOL\") in Python, observe({ spanType: "
                    "\"TOOL\" }, ...) in TypeScript.",
}
# assistant_reply's other failure: the output is what a UI displays, not the reply alone.
REPLY_MARKUP_FIX = ("The turn's output holds display markup (HTML), not just the reply: the observed function "
                    "returns what a UI shows. Record the reply text instead: observe(ignore_output=True) and "
                    "Laminar.set_span_output(reply) in Python, observe({ ignoreOutput: true }, ...) and "
                    "Laminar.setSpanOutput(reply) in TypeScript.")

# HTML tags a UI wraps a reply in. Markdown, "a < b" and "<your id>" aren't tags.
HTML_TAG = re.compile(r"</?(?:a|b|i|p|br|hr|em|strong|span|div|details|summary|ul|ol|li|table|thead|"
                      r"tbody|tr|td|th|img|h[1-6]|pre|code|section|article|button|form|input|iframe|script|"
                      r"style|html|body)\b[^<>]*>", re.IGNORECASE)

# How a tool's result is marked in an LLM call's input, per library (Laminar stores the messages).
TOOL_ROLES = {"tool", "function"}                           # OpenAI, LiteLLM, LangChain, AI SDK
TOOL_PART_TYPES = {"tool_result", "tool-result", "function_response"}   # Anthropic, AI SDK
TOOL_PART_KEYS = {"toolResult", "functionResponse"}         # Bedrock, Gemini


def _json(value):
    """JSON text decoded; anything else as it is."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _empty(value) -> bool:
    value = _json(value)
    return value is None or value == [] or value == {} or (isinstance(value, str) and not value.strip())


def _reply_problem(top):
    """None when the turn's output is a clean reply; else what's wrong with it."""
    if top is None or _empty(top["output"]):
        return FIXES["assistant_reply"]
    output = _json(top["output"])
    if isinstance(output, str) and HTML_TAG.search(output):
        return REPLY_MARKUP_FIX
    return None


def _is_tool_result(message) -> bool:
    if not isinstance(message, dict):
        return False
    if message.get("role") in TOOL_ROLES or message.get("tool_call_id"):
        return True
    # Content blocks Laminar doesn't know (Anthropic's) stay as JSON text.
    parts = _json(message.get("content"))
    return isinstance(parts, list) and any(
        isinstance(part, dict) and (part.get("type") in TOOL_PART_TYPES or TOOL_PART_KEYS & part.keys())
        for part in parts)


def _tools_ran(spans) -> bool:
    """Whether a tool's result went back to the model in this turn: read from LLM inputs, which
    every library fills, rather than replies, whose layout differs per library."""
    for span in spans:
        messages = _json(span["input"]) if span["span_type"] == "LLM" else None
        if not isinstance(messages, list):
            continue
        # Only after the newest user message: earlier ones are resent history.
        asked = [i for i, m in enumerate(messages)
                 if isinstance(m, dict) and m.get("role") == "user" and not _is_tool_result(m)]
        if any(_is_tool_result(m) for m in messages[asked[-1] + 1 if asked else 0:]):
            return True
    return False


def sdk_checks(root: dict, spans: list[dict]) -> list[dict]:
    """How the SDK recorded one trace: each check is ok or carries a fix. The tool check only
    counts when a tool's result went back to the model."""
    top = next((s for s in spans if s["parent_span_id"] == ROOT_PARENT_ID), None)
    fail = FIXES.get   # a check maps to None when ok, else to its fix
    problems = {
        "one_trace_per_turn": None if top is not None and top["span_type"] != "LLM" else fail("one_trace_per_turn"),
        "llm_calls": None if any(s["span_type"] == "LLM" for s in spans) else fail("llm_calls"),
        "user_message": None if top is not None and not _empty(top["input"]) else fail("user_message"),
        "assistant_reply": _reply_problem(top),
        "session_id": None if root.get("session_id") else fail("session_id"),
    }
    if _tools_ran(spans):
        problems["tool_results"] = None if any(s["span_type"] == "TOOL" for s in spans) else fail("tool_results")
    return [{"name": name, "ok": True} if fix is None else {"name": name, "ok": False, "fix": fix}
            for name, fix in problems.items()]


def get_laminar_sql():
    """How the check asks Laminar. Tests replace this."""
    return lambda api_key, api_url: LaminarSQL(api_key, api_url, retries=0, timeout=10)


def _project_by_ingest_key(conn, key):
    """The project whose ingest key this is. Every project's key is compared, in constant time."""
    found = None
    for (project_id,) in conn.execute("SELECT id FROM projects WHERE laminar_ingest_key_encrypted IS NOT NULL"):
        try:
            stored = project_key(conn, project_id, "laminar_ingest").value
        except crypto.SecretKeyError:
            stored = None
        if stored and hmac.compare_digest(stored.encode(), key.encode()):
            found = project_id
    return found


@router.post("/api/connect/check")
def check_sdk(request: Request, conn=Depends(get_conn), make_laminar=Depends(get_laminar_sql)):
    auth = request.headers.get("authorization", "")
    key = auth[len("Bearer "):].strip() if auth.startswith("Bearer ") else ""
    project_id = _project_by_ingest_key(conn, key) if key else None
    if project_id is None:
        raise HTTPException(401, "Send the project's agent key: Authorization: Bearer $LMNR_PROJECT_API_KEY")
    project = find_by_id(conn, project_id)
    full_key = project_key(conn, project_id, "laminar").value
    if full_key is None:
        raise HTTPException(409, "Tripwire has no Laminar key for this project.")
    laminar = make_laminar(full_key, project.api_url)
    root, checks = None, []
    try:
        rows = laminar.query(RECENT_TRACES_SQL, {"minutes": CHECK_MINUTES})
        traces = int(rows[0]["traces"]) if rows else 0
        if traces:
            newest = laminar.query(NEWEST_ROOT_SQL, {"minutes": CHECK_MINUTES})
            root = newest[0] if newest else None
        if root:
            spans = fetch_spans(laminar, root["trace_id"], parse_laminar_time(root["started_utc"]))
            checks = sdk_checks(root, spans)
    except LaminarError as error:
        raise HTTPException(502, f"Couldn't ask Laminar: {error}")
    finally:
        laminar.close()
    status = ("no_traces" if root is None else
              "healthy" if all(c["ok"] for c in checks) else "needs_attention")
    return {"status": status, "traces": traces, "minutes": CHECK_MINUTES,
            "trace_id": root["trace_id"] if root else None, "checks": checks,
            "laminar_url": project.traces_url,
            "tripwire_url": f"{public_url(request)}/p/{project.laminar_project_id}/"}
