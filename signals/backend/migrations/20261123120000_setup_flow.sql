-- The setup page (/setup) connects Tripwire to a Laminar project it creates.
--
--   * The ingest-only key shown in the agent setup prompt is kept, encrypted like the other keys
--     (tripwire/crypto.py), because Laminar shows a key's value only once and the prompt must be
--     shown again later. Its hint is the first 4 and last 4 characters.
--   * setup_by_email: who ran setup, so a user without a workspace knows whom to ask for an invite.
--   * member_invitations: teammates invited from the Members page who haven't joined yet. Laminar
--     keeps its own invitation; this row is what Tripwire shows as pending and can revoke.

ALTER TABLE projects
    ADD COLUMN laminar_ingest_key_encrypted bytea,
    ADD COLUMN laminar_ingest_key_hint text,
    ADD COLUMN setup_by_email text,
    ADD CONSTRAINT projects_ingest_key_with_hint
        CHECK ((laminar_ingest_key_encrypted IS NULL) = (laminar_ingest_key_hint IS NULL));

CREATE TABLE member_invitations (
    email       text PRIMARY KEY,                   -- lowercased
    invited_by  text NOT NULL,
    invited_at  timestamptz NOT NULL DEFAULT now()
);
