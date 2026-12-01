"""Tests for tripwire/poller/poll.py: a fake Laminar and a real Postgres.

The Postgres tests need TEST_DATABASE_URL (a database with the pgvector extension
available, e.g. the compose `db` service). Each test runs in its own throwaway schema,
dropped afterwards, so real tables are never touched. Without TEST_DATABASE_URL
they're skipped.

Adapted from the prototype's sync tests: same polling rules (marker, overlap,
settling delay), without the conversation rebuilding.
"""

from datetime import datetime, timedelta, timezone

import pytest

from tripwire.poller.poll import NEW_TRACES_SQL, ROOT_PARENT_ID, poll_once

NOW = datetime(2026, 10, 26, 19, 0, tzinfo=timezone.utc)

# Three traces of one conversation (times from the prototype's smoke run), as Laminar
# returns them: root span rows only.
TRACES = [
    {"trace_id": "25452952-65fa-dee1-0659-1516e32c2387", "start": "2026-10-26 18:32:46.549806073",
     "end": "2026-10-26 18:32:49.312142973"},
    {"trace_id": "364f7d71-4ae8-5abf-9f9c-39cb8b95134a", "start": "2026-10-26 18:32:50.942769640",
     "end": "2026-10-26 18:32:52.060158448"},
    {"trace_id": "bf482284-34d2-c490-4973-66d011fce2ca", "start": "2026-10-26 18:32:53.628183409",
     "end": "2026-10-26 18:32:54.688809751"},
]


def root(t, session_id="convo-1", status="success"):
    return {"trace_id": t["trace_id"], "session_id": session_id, "started_utc": t["start"],
            "ended_utc": t["end"], "status": status, "parent_span_id": ROOT_PARENT_ID}


# ------------------------------------------------------------------ fake Laminar

class FakeLaminar:
    """Answers the poll query from a list of root-span rows, honoring since/until."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def query(self, sql, parameters=None):
        self.calls.append((sql, parameters))
        assert sql == NEW_TRACES_SQL, f"unexpected query: {sql[:60]}"
        since = _t(parameters["since"])
        until = _t(parameters["until"])
        return [{k: v for k, v in r.items() if k != "parent_span_id"}
                for r in self.rows if since < _t(r["ended_utc"]) <= until]


def _t(text):
    return datetime.fromisoformat(text[:26]).replace(tzinfo=timezone.utc)


PROJECT = 1


def stored(conn):
    return conn.execute("SELECT laminar_trace_id::text, session_id, status FROM traces "
                        "ORDER BY ended_at").fetchall()


# ------------------------------------------------------------------ polling

def test_first_poll_writes_every_finished_trace(conn):
    laminar = FakeLaminar([root(t) for t in TRACES])
    result = poll_once(laminar, conn, PROJECT, now=NOW)

    assert result.written == 3
    assert result.since == NOW - timedelta(hours=24) - timedelta(seconds=60)
    assert [r[0] for r in stored(conn)] == [t["trace_id"] for t in TRACES]
    assert len(laminar.calls) == 1


def test_times_are_stored_in_utc_with_microseconds(conn):
    poll_once(FakeLaminar([root(TRACES[0])]), conn, PROJECT, now=NOW)
    started, ended = conn.execute("SELECT started_at, ended_at FROM traces").fetchone()
    assert started == datetime(2026, 10, 26, 18, 32, 46, 549806, tzinfo=timezone.utc)
    assert ended == datetime(2026, 10, 26, 18, 32, 49, 312142, tzinfo=timezone.utc)


def test_second_poll_writes_nothing(conn):
    laminar = FakeLaminar([root(t) for t in TRACES])
    poll_once(laminar, conn, PROJECT, now=NOW)
    result = poll_once(laminar, conn, PROJECT, now=NOW)
    assert (result.written, result.already_stored) == (0, 3)
    assert len(stored(conn)) == 3


def test_since_is_marker_minus_overlap(conn):
    laminar = FakeLaminar([root(t) for t in TRACES])
    poll_once(laminar, conn, PROJECT, now=NOW)
    result = poll_once(laminar, conn, PROJECT, now=NOW)
    # The newest trace ended at 18:32:54.688809; marker - 60 s = 18:31:54.688809.
    assert result.since == datetime(2026, 10, 26, 18, 31, 54, 688809, tzinfo=timezone.utc)
    assert laminar.calls[-1][1] == {"since": "2026-10-26 18:31:54.688809",
                                    "until": "2026-10-26 18:59:45.000000"}


def test_trace_arriving_late_inside_the_overlap_is_still_written(conn):
    # It ended at 18:32:50, before the marker (18:32:54.7), but only shows up in
    # Laminar after the first poll.
    late = root({"trace_id": "cccccccc-0000-0000-0000-000000000001",
                 "start": "2026-10-26 18:32:48.000000000", "end": "2026-10-26 18:32:50.000000000"},
                session_id="convo-2")
    laminar = FakeLaminar([root(t) for t in TRACES])
    poll_once(laminar, conn, PROJECT, now=NOW)
    laminar.rows.append(late)
    assert poll_once(laminar, conn, PROJECT, now=NOW).written == 1
    assert len(stored(conn)) == 4


def test_trace_arriving_later_than_the_overlap_is_missed(conn):
    # The documented limit: arriving more than 60 s behind the marker.
    late = root({"trace_id": "cccccccc-0000-0000-0000-000000000002",
                 "start": "2026-10-26 18:31:00.000000000", "end": "2026-10-26 18:31:30.000000000"},
                session_id="convo-2")
    laminar = FakeLaminar([root(t) for t in TRACES])
    poll_once(laminar, conn, PROJECT, now=NOW)
    laminar.rows.append(late)
    assert poll_once(laminar, conn, PROJECT, now=NOW).written == 0


def test_trace_waits_for_the_settling_delay(conn):
    # Traces ended at 18:32:49.3, 52.1 and 54.7. At 18:33:08 (settled up to 18:32:53)
    # the first two have settled; at 18:33:10 all three have.
    laminar = FakeLaminar([root(t) for t in TRACES])
    early = poll_once(laminar, conn, PROJECT, now=datetime(2026, 10, 26, 18, 33, 8, tzinfo=timezone.utc))
    assert early.written == 2
    later = poll_once(laminar, conn, PROJECT, now=datetime(2026, 10, 26, 18, 33, 10, tzinfo=timezone.utc))
    assert later.written == 1


def test_errored_trace_is_stored_with_status_error(conn):
    poll_once(FakeLaminar([root(TRACES[0], status="error")]), conn, PROJECT, now=NOW)
    assert stored(conn)[0][2] == "error"


def test_trace_without_session_id_is_stored_with_null(conn):
    poll_once(FakeLaminar([root(TRACES[0], session_id="")]), conn, PROJECT, now=NOW)
    assert stored(conn)[0][1] is None


def test_successful_poll_sets_last_polled_at_even_with_nothing_new(conn):
    assert conn.execute("SELECT last_polled_at FROM projects").fetchone()[0] is None
    poll_once(FakeLaminar([]), conn, PROJECT, now=NOW)
    assert conn.execute("SELECT last_polled_at FROM projects").fetchone()[0] is not None


def test_failed_poll_leaves_marker_and_last_polled_at_alone(conn):
    class DownLaminar:
        def query(self, sql, parameters=None):
            raise RuntimeError("Laminar is down")

    with pytest.raises(RuntimeError):
        poll_once(DownLaminar(), conn, PROJECT, now=NOW)
    assert conn.execute("SELECT last_polled_at FROM projects").fetchone()[0] is None
    assert stored(conn) == []

# ------------------------------------------------------------------ fan-out


def add_signal(conn, name, filters="[]", active=True, versions=1):
    signal_id = conn.execute(
        "INSERT INTO signals (project_id, name, active) VALUES (%s, %s, %s) RETURNING id",
        (PROJECT, name, active)).fetchone()[0]
    for n in range(1, versions + 1):
        conn.execute(
            """INSERT INTO signal_versions (signal_id, version_number, instruction, output_schema,
                                            filters, model)
               VALUES (%s, %s, 'x', '[]', %s, 'm')""", (signal_id, n, filters))
    return signal_id


def runs(conn):
    return conn.execute("""SELECT s.name, v.version_number, r.status FROM signal_runs r
                           JOIN signal_versions v ON v.id = r.signal_version_id
                           JOIN signals s ON s.id = v.signal_id
                           ORDER BY s.name""").fetchall()


def test_new_trace_gets_a_pending_run_per_active_signal(conn):
    add_signal(conn, "A")
    add_signal(conn, "B")
    result = poll_once(FakeLaminar([root(TRACES[0])]), conn, PROJECT, now=NOW)
    assert result.runs_created == 2
    assert runs(conn) == [("A", 1, "pending"), ("B", 1, "pending")]


def test_run_uses_the_current_version(conn):
    add_signal(conn, "A", versions=3)
    poll_once(FakeLaminar([root(TRACES[0])]), conn, PROJECT, now=NOW)
    assert runs(conn) == [("A", 3, "pending")]


def test_filters_decide_which_signals_run(conn):
    add_signal(conn, "errors only", filters='[{"field": "status", "op": "eq", "value": "error"}]')
    poll_once(FakeLaminar([root(TRACES[0], status="success"), root(TRACES[1], status="error")]),
              conn, PROJECT, now=NOW)
    assert conn.execute("""SELECT t.status FROM signal_runs r
                           JOIN traces t ON t.id = r.trace_id""").fetchall() == [("error",)]


def test_inactive_signal_gets_no_runs(conn):
    add_signal(conn, "off", active=False)
    assert poll_once(FakeLaminar([root(TRACES[0])]), conn, PROJECT, now=NOW).runs_created == 0


def test_re_reading_a_trace_creates_no_more_runs(conn):
    add_signal(conn, "A")
    laminar = FakeLaminar([root(TRACES[0])])
    poll_once(laminar, conn, PROJECT, now=NOW)
    assert poll_once(laminar, conn, PROJECT, now=NOW).runs_created == 0
    assert len(runs(conn)) == 1


def test_signal_created_later_gets_no_runs_for_old_traces(conn):
    laminar = FakeLaminar([root(TRACES[0])])
    poll_once(laminar, conn, PROJECT, now=NOW)
    add_signal(conn, "late")
    poll_once(laminar, conn, PROJECT, now=NOW)
    assert runs(conn) == []


def test_broken_filter_skips_only_that_signal(conn):
    add_signal(conn, "broken", filters='[{"field": "nope", "op": "eq", "value": 1}]')
    add_signal(conn, "fine")
    poll_once(FakeLaminar([root(TRACES[0])]), conn, PROJECT, now=NOW)
    assert runs(conn) == [("fine", 1, "pending")]

# ------------------------------------------------------------------ previews (Traces page)

def previews_of(conn):
    return conn.execute("SELECT name, user_id, input_preview, output_preview FROM traces "
                        "ORDER BY ended_at").fetchall()


def test_trace_is_stored_with_its_previews(conn):
    row = {**root(TRACES[0]), "name": "park_chat", "user_id": "visitor-1",
           "input_head": '"Can I camp at\\nYosemite?"', "output_head": '{"answer": "Yes, at Upper Pines."}'}
    poll_once(FakeLaminar([row]), conn, PROJECT, now=NOW)
    assert previews_of(conn) == [("park_chat", "visitor-1", "Can I camp at Yosemite?",
                                  '{"answer": "Yes, at Upper Pines."}')]


def test_trace_without_previews_is_stored_with_nulls(conn):
    row = {**root(TRACES[0]), "name": "", "user_id": "", "input_head": "", "output_head": ""}
    poll_once(FakeLaminar([row]), conn, PROJECT, now=NOW)
    assert previews_of(conn) == [(None, None, None, None)]


def test_broken_preview_still_stores_the_trace_and_its_runs(conn, monkeypatch):
    def broken(raw):
        raise RuntimeError("boom")
    monkeypatch.setattr("tripwire.poller.poll.preview", broken)
    add_signal(conn, "A")
    row = {**root(TRACES[0]), "name": "park_chat", "input_head": '"hi"', "output_head": '"hello"'}
    result = poll_once(FakeLaminar([row]), conn, PROJECT, now=NOW)
    assert result.written == 1 and result.runs_created == 1
    assert previews_of(conn) == [(None, None, None, None)]


def test_poll_query_reads_previews_by_characters():
    assert "name," in NEW_TRACES_SQL
    assert "lmnr.association.properties.user_id" in NEW_TRACES_SQL
    assert "leftUTF8(toString(input), 2000) AS input_head" in NEW_TRACES_SQL
    assert "leftUTF8(toString(output), 2000) AS output_head" in NEW_TRACES_SQL
