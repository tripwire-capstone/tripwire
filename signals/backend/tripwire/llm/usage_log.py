"""Record a paid model call that has no row of its own to hold its cost (table llm_usage).

Judge runs and summaries store their cost on their own rows. Cluster naming and embeddings use
this instead, so Home can add them to each signal's clustering cost.

Recording is bookkeeping, never a step the caller depends on: if the write fails, it's logged
loudly and the caller carries on (the cost is then missing from Home, not the cluster's name).
"""

import logging

import psycopg

log = logging.getLogger(__name__)

INSERT_SQL = """
INSERT INTO llm_usage (project_id, signal_id, kind, cluster_id, model, input_tokens,
                       cached_input_tokens, output_tokens, cost_usd)
SELECT s.project_id, s.id, %(kind)s, %(cluster_id)s, %(model)s, %(input_tokens)s,
       %(cached_input_tokens)s, %(output_tokens)s, %(cost_usd)s
FROM signals s WHERE s.id = %(signal_id)s
"""


def record_paid_call(conn, kind, signal_id, model, usage, *, cluster_id=None):
    """Write one llm_usage row for a call that reported usage. `usage` None = OpenAI reported
    nothing (an outage or timeout: not billed), so there's nothing to record."""
    if usage is None:
        return
    values = {"kind": kind, "signal_id": signal_id, "cluster_id": cluster_id, "model": model,
              "input_tokens": usage.input_tokens, "cached_input_tokens": usage.cached_input_tokens,
              "output_tokens": usage.output_tokens, "cost_usd": usage.cost_usd}
    try:
        # Its own transaction (a savepoint if the caller has one open), so a failed insert
        # doesn't abort the caller's work.
        with conn.transaction():
            conn.execute(INSERT_SQL, values)
    except psycopg.Error:
        log.exception("couldn't record the cost of a %s call (signal %s, %s tokens in): "
                      "it's missing from Home's cost", kind, signal_id, usage.input_tokens)
