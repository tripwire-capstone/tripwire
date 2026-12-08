"""Read trace spans from Laminar for the judge."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from tripwire.poller.poll import ROOT_PARENT_ID, parse_laminar_time

# How many earlier turns of the session the judge sees. One more is fetched, only to learn whether
# older turns exist (SIG-122: the judge is told when facts may come from turns it can't see).
EARLIER_TURNS_SHOWN = 5

EARLIER_TRACES_SQL = """
SELECT id AS trace_id, toString(start_time, 'UTC') AS started_utc
FROM traces
WHERE session_id = {session_id:String}
  AND start_time < toDateTime64({before:String}, 6, 'UTC')
  AND end_time < toDateTime64({before:String}, 6, 'UTC')
ORDER BY end_time DESC, id DESC
LIMIT %d
""" % (EARLIER_TURNS_SHOWN + 1)

# Each earlier turn's root span (the user's message and the final reply) and its TOOL spans
# (SIG-122: which tools the agent called, so a fact looked up in an earlier turn isn't mistaken for
# an invented one). Tool outputs come back too but are dropped in _assemble_earlier_turns.
EARLIER_SPANS_SQL = """
SELECT trace_id, span_id, parent_span_id, span_type, name, input, output, status,
       toString(start_time, 'UTC') AS started_utc
FROM spans
WHERE trace_id IN {trace_ids:Array(UUID)}
  AND (parent_span_id = {root_parent_id:UUID} OR span_type = 'TOOL')
  AND start_time >= toDateTime64({since:String}, 6, 'UTC')
"""


@dataclass
class EarlierTurns:
    """The earlier turns of a trace's session, oldest first. Each turn is
    {"input", "output", "tool_calls": [{"name", "input", "failed"}]}, tool calls in the order they ran.
    older_left_out: the session has turns older than these, which the judge doesn't see."""
    turns: list[dict] = field(default_factory=list)
    older_left_out: bool = False

SPANS_SQL = """
SELECT
    span_id, parent_span_id, name, span_type,
    toString(start_time, 'UTC') AS started_utc,
    toString(end_time, 'UTC') AS ended_utc,
    input, output, status, events, model
FROM spans
WHERE trace_id = {trace_id:UUID}
  AND start_time >= toDateTime64({since:String}, 6, 'UTC')
ORDER BY start_time, span_id
"""


def fetch_spans(laminar, trace_id: str, started_at: datetime) -> list[dict]:
    """Return the current turn's raw spans in start-time order."""
    spans = laminar.query(SPANS_SQL, _span_parameters(trace_id, started_at))
    return _require_spans(trace_id, spans)


async def fetch_spans_async(
    laminar, trace_id: str, started_at: datetime, *, deadline: float
) -> list[dict]:
    """Fetch the current turn's spans within the caller's deadline."""
    spans = await laminar.query(
        SPANS_SQL,
        _span_parameters(trace_id, started_at),
        deadline=deadline,
    )
    return _require_spans(trace_id, spans)


def fetch_earlier_turns(
    laminar, session_id: str | None, started_at: datetime
) -> EarlierTurns:
    """Return up to EARLIER_TURNS_SHOWN earlier turns, oldest first, with their tool calls."""
    if not session_id:
        return EarlierTurns()

    traces = laminar.query(
        EARLIER_TRACES_SQL, _earlier_trace_parameters(session_id, started_at)
    )
    if not traces:
        return EarlierTurns()

    shown = traces[:EARLIER_TURNS_SHOWN]
    rows = laminar.query(EARLIER_SPANS_SQL, _earlier_root_parameters(shown))
    return _assemble_earlier_turns(traces, rows)


async def fetch_earlier_turns_async(
    laminar, session_id: str | None, started_at: datetime, *, deadline: float
) -> EarlierTurns:
    """Fetch earlier turns using one deadline for the trace and span queries."""
    if not session_id:
        return EarlierTurns()

    traces = await laminar.query(
        EARLIER_TRACES_SQL,
        _earlier_trace_parameters(session_id, started_at),
        deadline=deadline,
    )
    if not traces:
        return EarlierTurns()

    shown = traces[:EARLIER_TURNS_SHOWN]
    rows = await laminar.query(
        EARLIER_SPANS_SQL, _earlier_root_parameters(shown), deadline=deadline
    )
    return _assemble_earlier_turns(traces, rows)


def _utc_start(started_at: datetime) -> datetime:
    if started_at.utcoffset() is None:
        raise ValueError("Trace start time must include a timezone")
    return started_at.astimezone(timezone.utc)


def _span_parameters(trace_id: str, started_at: datetime) -> dict:
    lower_bound = _utc_start(started_at) - timedelta(hours=1)
    return {
        "trace_id": trace_id,
        "since": lower_bound.strftime("%Y-%m-%d %H:%M:%S.%f"),
    }


def _require_spans(trace_id: str, spans: list[dict]) -> list[dict]:
    if not spans:
        raise LookupError(f"No spans found for Laminar trace {trace_id}")
    return spans


def _earlier_trace_parameters(session_id: str, started_at: datetime) -> dict:
    before = _utc_start(started_at).strftime("%Y-%m-%d %H:%M:%S.%f")
    return {"session_id": session_id, "before": before}


def _earlier_root_parameters(traces: list[dict]) -> dict:
    lower_bound = min(parse_laminar_time(trace["started_utc"]) for trace in traces)
    lower_bound -= timedelta(hours=1)
    return {
        "trace_ids": [trace["trace_id"] for trace in traces],
        "root_parent_id": ROOT_PARENT_ID,
        "since": lower_bound.strftime("%Y-%m-%d %H:%M:%S.%f"),
    }


def _assemble_earlier_turns(traces: list[dict], rows: list[dict]) -> EarlierTurns:
    """traces: newest first, up to EARLIER_TURNS_SHOWN + 1. rows: root and TOOL spans of the shown ones.
    A trace whose root span is missing is skipped, as before."""
    shown = traces[:EARLIER_TURNS_SHOWN]
    roots, tools = {}, defaultdict(list)
    for row in rows:
        if row["parent_span_id"] == ROOT_PARENT_ID:
            roots[row["trace_id"]] = row
        elif row["span_type"] == "TOOL":
            tools[row["trace_id"]].append(row)

    turns = []
    for trace in reversed(shown):
        root = roots.get(trace["trace_id"])
        if root is None:
            continue
        calls = sorted(tools[trace["trace_id"]], key=lambda t: (t["started_utc"], t["span_id"]))
        turns.append({
            "input": root["input"],
            "output": root["output"],
            "tool_calls": [{"name": t["name"], "input": t["input"], "failed": t["status"] == "error"}
                           for t in calls],
        })
    return EarlierTurns(turns=turns, older_left_out=len(traces) > EARLIER_TURNS_SHOWN)
