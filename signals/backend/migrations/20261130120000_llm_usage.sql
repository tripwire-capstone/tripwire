-- Migration: llm_usage, one row per paid model call that has no row of its own to hold its cost
-- (Nov 30 2026, cost display step 3; Design Decisions Phase 2, "Cost display"). Owner: Clusters pair.
--
-- Judge runs (signal_runs) and summaries (event_summaries) keep their own cost columns. This table
-- holds the rest: cluster naming (new names and renames) and embeddings (one call per signal per
-- pass). Home adds these to each signal's clustering cost, by when the call was made (created_at):
-- a name or an embedding call covers many traces, so there's no single trace time to use.
--
-- A row is written right after the call, whatever happens next (e.g. the name isn't saved because
-- another pass named the cluster first): the money was spent either way. Calls OpenAI didn't bill
-- (an outage, a timeout) report no usage and get no row.

CREATE TABLE llm_usage (
    id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id           bigint NOT NULL REFERENCES projects (id),
    signal_id            bigint NOT NULL REFERENCES signals (id) ON DELETE CASCADE,
    kind                 text NOT NULL CHECK (kind IN ('cluster_naming', 'embedding')),
    cluster_id           bigint REFERENCES clusters (id) ON DELETE SET NULL,  -- naming only
    model                text NOT NULL,
    input_tokens         integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    cached_input_tokens  integer NOT NULL DEFAULT 0 CHECK (cached_input_tokens >= 0),
    output_tokens        integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    cost_usd             numeric(12, 6),   -- NULL = not priced (model missing from prices.json)
    created_at           timestamptz NOT NULL DEFAULT now()
);

-- Home sums one signal's rows over a time range.
CREATE INDEX llm_usage_signal_time_idx ON llm_usage (signal_id, created_at);
