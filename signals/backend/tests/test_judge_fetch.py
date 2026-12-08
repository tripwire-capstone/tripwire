import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx

from tripwire.judge.fetch import (
    EARLIER_SPANS_SQL, EARLIER_TRACES_SQL, EarlierTurns, fetch_earlier_turns_async,
)
from tripwire.judge.judge import _prepare_judge_input
from tripwire.judge.laminar import JudgeLaminarSQL, LaminarUnavailable
from tripwire.judge.types import JudgeError, SignalVersion, TraceRow
from tripwire.poller.laminar import LaminarError


class JudgeFetchTests(unittest.IsolatedAsyncioTestCase):
    async def prepare(self, handler):
        now = datetime.now(timezone.utc)
        trace = TraceRow(1, "trace-1", None, now, now, "success")
        version = SignalVersion(None, None, "Failure", "Find failures.", None, [], "model")
        client = JudgeLaminarSQL(
            "test-key", "http://laminar.test", transport=httpx.MockTransport(handler)
        )
        try:
            return await _prepare_judge_input(client, trace, version)
        finally:
            await client.aclose()

    async def test_rate_limits_and_server_errors_give_back_attempt_without_retrying(self):
        for status in (429, 500, 503):
            with self.subTest(status=status):
                requests = []

                def handler(request):
                    requests.append(request)
                    return httpx.Response(status)

                with self.assertRaisesRegex(JudgeError, f"HTTP {status}") as caught:
                    await self.prepare(handler)

                self.assertTrue(caught.exception.retryable)
                self.assertFalse(caught.exception.uses_attempt)
                self.assertEqual(len(requests), 1)

    async def test_connection_failure_gives_back_attempt(self):
        def handler(request):
            raise httpx.ConnectError("connection refused", request=request)

        with self.assertRaisesRegex(JudgeError, "Could not reach Laminar") as caught:
            await self.prepare(handler)

        self.assertTrue(caught.exception.retryable)
        self.assertFalse(caught.exception.uses_attempt)

    async def test_fetch_deadline_gives_back_attempt(self):
        async def handler(request):
            await asyncio.Event().wait()

        with patch.dict("os.environ", {"JUDGE_FETCH_TIMEOUT_SECONDS": "0.05"}):
            with self.assertRaisesRegex(JudgeError, "deadline expired") as caught:
                await self.prepare(handler)

        self.assertTrue(caught.exception.retryable)
        self.assertFalse(caught.exception.uses_attempt)

    async def test_bad_query_and_auth_errors_remain_laminar_errors(self):
        for status in (400, 401, 403):
            with self.subTest(status=status):
                def handler(request):
                    return httpx.Response(status, json={"error": "request rejected"})

                with self.assertRaisesRegex(LaminarError, f"HTTP {status}: request rejected") as caught:
                    await self.prepare(handler)

                self.assertNotIsInstance(caught.exception, LaminarUnavailable)


ROOT = "00000000-0000-0000-0000-000000000000"


class FakeLaminar:
    """Answers the two earlier-turn queries with canned rows and records what was asked."""

    def __init__(self, traces, rows):
        self.traces, self.rows, self.queries = traces, rows, []

    async def query(self, sql, params, deadline=None):
        self.queries.append((sql, params))
        return self.traces if "FROM traces" in sql else self.rows


def earlier_trace(n):
    """Earlier trace n of a session; a higher n is newer, as Laminar returns them newest first."""
    return {"trace_id": f"t{n}", "started_utc": f"2026-12-07 10:0{n}:00.000000000"}


def root(trace_id, said, replied):
    return {"trace_id": trace_id, "span_id": f"{trace_id}-root", "parent_span_id": ROOT,
            "span_type": "DEFAULT", "name": "turn", "input": said, "output": replied,
            "status": "success", "started_utc": "2026-12-07 10:00:00.000000000"}


def tool(trace_id, name, started, status="success", output='{"long": "tool output"}'):
    return {"trace_id": trace_id, "span_id": f"{trace_id}-{name}", "parent_span_id": f"{trace_id}-root",
            "span_type": "TOOL", "name": name, "input": f'{{"tool": "{name}"}}', "output": output,
            "status": status, "started_utc": f"2026-12-07 10:00:0{started}.000000000"}


class EarlierToolCallTests(unittest.IsolatedAsyncioTestCase):
    """SIG-122: earlier turns carry their tool calls (name and input, never the output)."""

    async def fetch(self, traces, rows):
        laminar = FakeLaminar(traces, rows)
        now = datetime.now(timezone.utc)
        earlier = await fetch_earlier_turns_async(laminar, "session-1", now, deadline=0)
        return earlier, laminar

    async def test_turns_oldest_first_with_tool_calls_in_the_order_they_ran(self):
        rows = [
            tool("t2", "book", 3), root("t2", '"book it"', '"booked"'), tool("t2", "check", 1),
            root("t1", '"is it free?"', '"yes"'), tool("t1", "lookup", 2, status="error"),
        ]
        earlier, _ = await self.fetch([earlier_trace(2), earlier_trace(1)], rows)
        self.assertFalse(earlier.older_left_out)
        self.assertEqual([t["input"] for t in earlier.turns], ['"is it free?"', '"book it"'])
        self.assertEqual(earlier.turns[0]["tool_calls"],
                         [{"name": "lookup", "input": '{"tool": "lookup"}', "failed": True}])
        self.assertEqual([c["name"] for c in earlier.turns[1]["tool_calls"]], ["check", "book"])
        self.assertNotIn("tool output", repr(earlier.turns))

    async def test_trace_without_a_root_span_is_skipped(self):
        rows = [root("t2", '"second"', '"ok"'), tool("t1", "orphan", 1)]
        earlier, _ = await self.fetch([earlier_trace(2), earlier_trace(1)], rows)
        self.assertEqual([t["input"] for t in earlier.turns], ['"second"'])

    async def test_a_sixth_earlier_trace_only_flags_that_older_turns_exist(self):
        traces = [earlier_trace(n) for n in range(6, 0, -1)]   # newest first
        rows = [root(f"t{n}", f'"turn {n}"', '"ok"') for n in range(1, 7)]
        earlier, laminar = await self.fetch(traces, rows)
        self.assertTrue(earlier.older_left_out)
        self.assertEqual([t["input"] for t in earlier.turns], [f'"turn {n}"' for n in range(2, 7)])
        _, span_params = laminar.queries[1]
        self.assertEqual(span_params["trace_ids"], [f"t{n}" for n in range(6, 1, -1)])

    async def test_five_earlier_traces_are_all_shown_without_the_flag(self):
        traces = [earlier_trace(n) for n in range(5, 0, -1)]
        rows = [root(f"t{n}", f'"turn {n}"', '"ok"') for n in range(1, 6)]
        earlier, _ = await self.fetch(traces, rows)
        self.assertFalse(earlier.older_left_out)
        self.assertEqual(len(earlier.turns), 5)

    async def test_no_session_or_no_earlier_traces_means_no_turns(self):
        laminar = FakeLaminar([], [])
        now = datetime.now(timezone.utc)
        self.assertEqual(await fetch_earlier_turns_async(laminar, None, now, deadline=0), EarlierTurns())
        self.assertEqual(await fetch_earlier_turns_async(laminar, "s", now, deadline=0), EarlierTurns())
        self.assertEqual(len(laminar.queries), 1)   # no span query when there are no earlier traces

    def test_span_query_asks_for_root_and_tool_spans(self):
        self.assertIn("span_type = 'TOOL'", EARLIER_SPANS_SQL)
        self.assertIn("LIMIT 6", EARLIER_TRACES_SQL)
