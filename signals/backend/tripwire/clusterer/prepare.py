"""Step 1 of the clusterer: prepare new events (summarize, then embed). Design Notes Q21.

One Preparer is built at startup (__main__.py) and handed to the loop as
`run_pass(conn, settings, prepare=preparer.prepare_events)`. It lives as long as the clusterer
because it keeps things between passes: the OpenAI clients and, as a last resort, a skip list.

One pass of prepare_events():
  1. Summarize events that need it (no summary row yet, or `pending` with its wait over),
     live before backfill, then oldest first. One call per event, `threads` calls at a time
     (CLUSTERER_SUMMARY_THREADS, SIG-111): the batch is cut into chunks of `threads` events; a
     chunk's calls run at the same time and the next chunk starts when all of them have finished.
     The database is only used on this thread (load before the calls, decide + save after).
     - Stops starting new chunks after TIME_BUDGET (the loop's --alive check restarts the
       clusterer if no pass finishes for 3 minutes).
     - Stops after a chunk with a service error (rate limit, outage): the shared OpenAI key would
       only collect more errors, and the judge uses the same key. The chunk's other results are
       still saved.
     - An unexpected error (a bug in our code) is logged with its traceback and saved on the event
       as a `failed` summary with error_kind 'crashed' (migration 004), so it can't block the queue
       or be paid for again, and the health check doesn't warn about it forever. If the health
       check's "last N summaries all failed" rule trips, it's a bug hitting every event.
     - A database error is NOT a crash: it ends the step (the loop logs it and retries next pass),
       so an outage can't mark a whole batch as crashed.
  2. Embed summaries that are `done` but have no vector: one call for the whole batch.
"""

import logging
import time
from datetime import datetime, timezone

import psycopg

from ..llm import LLMServiceError
from .embed import save_embedding
from ..llm.usage_log import record_paid_call
from .parallel import run_in_parallel
from .sql import event_signal
from .summarize import (call_summarizer, crash_update, finish_summary, load_prompt, load_row, save,
                        start_summary)

log = logging.getLogger("clusterer.prepare")

TIME_BUDGET_SECONDS = 60      # MVP constant (Q21)

# A lost or broken database connection ends the step (the loop retries next pass); it's never
# saved as a crashed summary, so an outage can't mark a whole batch as crashed.
DATABASE_OUTAGES = (psycopg.OperationalError, psycopg.InterfaceError)

# `source = 'backfill'` is false for live runs, and false sorts first: live before backfill.
# %(project)s limits both to one project's events (each project has its own OpenAI key); NULL = all.
NEEDS_SUMMARY_SQL = """
SELECT e.id
FROM signal_events e
JOIN signal_runs r ON r.id = e.run_id
JOIN traces t ON t.id = r.trace_id
LEFT JOIN event_summaries s ON s.event_id = e.id
WHERE (s.event_id IS NULL
       OR (s.status = 'pending' AND (s.not_before IS NULL OR s.not_before <= %(now)s)))
  AND (%(project)s::bigint IS NULL OR t.project_id = %(project)s)
ORDER BY r.source = 'backfill', e.created_at, e.id
LIMIT %(limit)s
"""

NEEDS_EMBEDDING_SQL = f"""
SELECT s.event_id, s.summary, v.signal_id
FROM event_summaries s
JOIN signal_events e ON e.id = s.event_id
{event_signal("e", "v")}
JOIN signal_runs r ON r.id = e.run_id
JOIN traces t ON t.id = r.trace_id
WHERE s.status = 'done'
  AND NOT EXISTS (SELECT 1 FROM event_embeddings x WHERE x.event_id = s.event_id)
  AND (%(project)s::bigint IS NULL OR t.project_id = %(project)s)
ORDER BY r.source = 'backfill', e.created_at, e.id
LIMIT %(limit)s
"""


class Preparer:
    def __init__(self, llm, embedder, model, prompt_version, threads=1,
                 clock=time.monotonic, now=lambda: datetime.now(timezone.utc), project_id=None):
        if threads < 1:
            raise ValueError(f"threads must be at least 1, got {threads}")
        self.llm = llm
        self.embedder = embedder
        self.model = model
        self.prompt = load_prompt(prompt_version)
        # Summaries requested at once. 1 (tests' default) = one at a time, as before SIG-111;
        # __main__ passes CLUSTERER_SUMMARY_THREADS (default 4).
        self.threads = threads
        self.clock = clock            # for the time budget; tests pass a fake one
        self.now = now                # for waits and timestamps; tests pass a fixed time
        self.project_id = project_id  # only this project's events; None = every project's
        # Last resort only: events whose crash couldn't even be saved. Cleared on restart.
        self.skipped = set()

    def prepare_events(self, conn, limit):
        """Summarize and embed up to `limit` events. Returns the non-zero counts (empty = nothing)."""
        counts = {}
        self._summarize(conn, limit, counts)
        self._embed(conn, limit, counts)
        return {name: value for name, value in counts.items() if value}

    def _summarize(self, conn, limit, counts):
        started = self.clock()
        # Skipped events (their crash couldn't be saved) wait for a restart, so they don't fill
        # a chunk or count as left for the next pass.
        event_ids = [row[0] for row in conn.execute(
            NEEDS_SUMMARY_SQL, {"now": self.now(), "limit": limit, "project": self.project_id}) if row[0] not in self.skipped]

        for position in range(0, len(event_ids), self.threads):
            if self.clock() - started >= TIME_BUDGET_SECONDS:
                counts["left_for_next_pass"] = len(event_ids) - position
                log.info("prepare: time budget used; %d events left for the next pass",
                         len(event_ids) - position)
                return
            chunk = event_ids[position:position + self.threads]
            if self._summarize_chunk(conn, chunk, counts):
                left = len(event_ids) - position - len(chunk)
                counts["left_for_next_pass"] = left
                log.warning("prepare: OpenAI service problem; stopping summaries for this pass "
                            "(%d events left)", left)
                return

    def _summarize_chunk(self, conn, chunk, counts):
        """Summarize one chunk: build here, call at the same time, save here. Returns True if any
        call hit a service error (the caller then starts no more chunks this pass)."""
        # 1. This thread: each event's messages. A bug for one event crashes only that event.
        jobs = []
        for event_id in chunk:
            try:
                jobs.append((event_id, start_summary(conn, event_id, self.prompt)))
            except DATABASE_OUTAGES:
                raise
            except Exception as error:
                self._crashed(conn, event_id, error, counts)

        # 2. The calls, all at the same time. Returns only when every call has finished.
        results = run_in_parallel(
            lambda job: call_summarizer(self.llm, self.model, job[1], self.prompt.schema),
            jobs, self.threads, self.clock)

        # 3. This thread, in chunk order: decide + save each outcome.
        service_error = False
        for (event_id, _), result in zip(jobs, results):
            if isinstance(result.error, DATABASE_OUTAGES):
                raise result.error
            if result.error is not None:
                self._crashed(conn, event_id, result.error, counts)
                continue
            try:
                update = finish_summary(conn, event_id, result.outcome, self.model, self.prompt,
                                        self.now())
            except DATABASE_OUTAGES:
                raise
            except Exception as error:
                self._crashed(conn, event_id, error, counts)
                continue
            outcome = {"done": "summarized", "failed": "failed"}.get(update.status, "retrying")
            counts[outcome] = counts.get(outcome, 0) + 1
            if update.status == "pending" and update.error_kind == "service":
                service_error = True

        if results:
            seconds = [result.seconds for result in results]
            # The chunk waits for its slowest call; slowest vs average shows the time lost to that.
            log.info("prepare: %d summaries in %.1f s (slowest call %.1f s, average %.1f s)",
                     len(results), max(seconds), max(seconds), sum(seconds) / len(seconds))
        return service_error

    def _crashed(self, conn, event_id, error, counts):
        log.error("prepare: event %s hit a bug in our code; saved as a crashed summary", event_id,
                  exc_info=error)
        self._record_crash(conn, event_id, error)
        counts["crashed"] = counts.get("crashed", 0) + 1

    def _record_crash(self, conn, event_id, error):
        try:
            save(conn, event_id, crash_update(load_row(conn, event_id), error, self.now()),
                 self.model, self.prompt.version, self.now())
        except Exception:
            # Even saving the crash failed (e.g. the bug is in save itself): skip the event until
            # restart so it isn't retried, and possibly paid for, every pass.
            log.exception("prepare: couldn't save the crash for event %s; skipping it until restart",
                          event_id)
            self.skipped.add(event_id)

    def _embed(self, conn, limit, counts):
        """One embedding call per signal (cost display step 3), so each call's cost belongs to one
        signal. A failed call leaves that signal's summaries for the next pass; the other signals'
        calls still go out (at most one call per signal with new summaries, usually 1-3)."""
        rows = conn.execute(NEEDS_EMBEDDING_SQL, {"limit": limit, "project": self.project_id}).fetchall()
        by_signal = {}
        for event_id, summary, signal_id in rows:     # dicts keep order: oldest signal first
            by_signal.setdefault(signal_id, []).append((event_id, summary))
        embedded = 0
        for signal_id, batch in by_signal.items():
            try:
                vectors, usage = self.embedder.embed_with_usage([summary for _, summary in batch])
            except LLMServiceError as error:
                log.warning("prepare: embedding call for signal %s failed (%s); %d summaries wait "
                            "for the next pass", signal_id, error, len(batch))
                continue
            record_paid_call(conn, "embedding", signal_id, self.embedder.model, usage)
            for (event_id, _), vector in zip(batch, vectors):
                save_embedding(conn, event_id, vector, self.embedder.model)
            embedded += len(batch)
        if embedded:
            counts["embedded"] = embedded
