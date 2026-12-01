-- Tripwire owns workspaces, projects and members. Laminar only stores each project's traces and
-- keys, behind one service account that only Tripwire's backend uses; people never have a Laminar
-- account. The account owner (TRIPWIRE_OWNER_EMAIL) owns every workspace and isn't listed in
-- workspace_members; everyone else is an admin or a member of each workspace they were invited to.

CREATE TABLE workspaces (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text        NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    created_by  text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workspace_members (
    workspace_id  bigint      NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    email         text        NOT NULL CHECK (email = lower(email)),
    role          text        NOT NULL CHECK (role IN ('admin', 'member')),
    invited_by    text        NOT NULL,
    invited_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, email)
);
CREATE INDEX workspace_members_email ON workspace_members (email);

-- When each person first and last logged in: until the first, Members says "hasn't logged in yet".
CREATE TABLE logins (
    email           text        PRIMARY KEY CHECK (email = lower(email)),
    first_login_at  timestamptz NOT NULL DEFAULT now(),
    last_login_at   timestamptz NOT NULL DEFAULT now()
);

-- Invitations were Laminar's; inviting is now a membership straight away.
DROP TABLE member_invitations;

-- Every project is in a workspace, and its name (shown in Tripwire; Laminar's copy is never seen)
-- is unique within it. Projects from before this change go into one workspace.
ALTER TABLE projects ADD COLUMN workspace_id bigint REFERENCES workspaces (id) ON DELETE CASCADE;
INSERT INTO workspaces (name, created_by)
SELECT 'Default', coalesce(min(setup_by_email), 'unknown') FROM projects HAVING count(*) > 0;
UPDATE projects SET workspace_id = (SELECT id FROM workspaces WHERE name = 'Default') WHERE workspace_id IS NULL;
ALTER TABLE projects ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE projects DROP CONSTRAINT projects_name_key;
ALTER TABLE projects ADD CONSTRAINT projects_name_per_workspace UNIQUE (workspace_id, name);
CREATE INDEX projects_workspace ON projects (workspace_id);

-- Deleting a project: set while its Laminar project is being deleted (that's retried until Laminar
-- confirms); the project is hidden and its workers skip it meanwhile. Then its row goes, and with
-- it everything below.
ALTER TABLE projects ADD COLUMN deleting_since timestamptz;

-- So that deleting a project's row deletes all of its data, every link down from it cascades.
-- Nothing else deletes signals, versions or clusters.
ALTER TABLE signals DROP CONSTRAINT signals_project_id_fkey,
    ADD CONSTRAINT signals_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE traces DROP CONSTRAINT traces_project_id_fkey,
    ADD CONSTRAINT traces_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE signal_versions DROP CONSTRAINT signal_versions_signal_id_fkey,
    ADD CONSTRAINT signal_versions_signal_id_fkey FOREIGN KEY (signal_id) REFERENCES signals (id) ON DELETE CASCADE;
ALTER TABLE signal_runs DROP CONSTRAINT signal_runs_signal_version_id_fkey,
    ADD CONSTRAINT signal_runs_signal_version_id_fkey
        FOREIGN KEY (signal_version_id) REFERENCES signal_versions (id) ON DELETE CASCADE;
ALTER TABLE clusters DROP CONSTRAINT clusters_signal_id_fkey,
    ADD CONSTRAINT clusters_signal_id_fkey FOREIGN KEY (signal_id) REFERENCES signals (id) ON DELETE CASCADE;
ALTER TABLE clusters DROP CONSTRAINT clusters_parent_id_fkey,
    ADD CONSTRAINT clusters_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES clusters (id) ON DELETE CASCADE;
ALTER TABLE cluster_members DROP CONSTRAINT cluster_members_cluster_id_fkey,
    ADD CONSTRAINT cluster_members_cluster_id_fkey
        FOREIGN KEY (cluster_id) REFERENCES clusters (id) ON DELETE CASCADE;
