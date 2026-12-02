-- Migration: trace previews, so the Traces page lists traces without asking Laminar
-- (Dec 1 2026, Traces tab). Owner: Signals pair.
--
-- The poller fills these when it stores a trace, from the root span it already reads: the
-- span's name, the user ID the app sent, and the first ~200 characters of the root span's
-- input and output (text as text; anything else as one line of JSON, the way the judge reads
-- it). Opening a trace still reads the whole trace from Laminar.
--
-- All four stay NULL for traces stored before this migration, and when the app sends no user
-- ID or the root span has no input/output. Deleting a project deletes its traces, previews
-- included.

ALTER TABLE traces
    ADD COLUMN name            text,
    ADD COLUMN user_id         text,
    ADD COLUMN input_preview   text,
    ADD COLUMN output_preview  text;

-- The Traces page lists by trace end, like every other list: traces_marker_idx covers it.
