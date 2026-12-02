-- The install script's sign-in from a terminal (tripwire/connect/sign_in.py): the script asks for a code,
-- the person approves it in the browser for one project, and the script collects that project's
-- agent settings once.

CREATE TABLE device_logins (
    device_code_hash  text        PRIMARY KEY,         -- sha256 of the secret only the script knows
    user_code         text        NOT NULL UNIQUE,     -- what the person sees and approves, "ABCD-2345"
    created_at        timestamptz NOT NULL DEFAULT now(),
    expires_at        timestamptz NOT NULL,
    project_id        bigint      REFERENCES projects (id) ON DELETE CASCADE,
    approved_by       text,
    approved_at       timestamptz,
    denied_at         timestamptz,
    collected_at      timestamptz,                     -- the script picked up the settings: never again
    CONSTRAINT device_logins_approved CHECK ((approved_at IS NULL) = (project_id IS NULL))
);
