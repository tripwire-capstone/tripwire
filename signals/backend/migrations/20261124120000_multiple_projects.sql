-- Several projects per deploy: each Laminar project is connected to Tripwire at most once, and
-- pending invitations belong to the workspace they were sent for.

CREATE UNIQUE INDEX projects_laminar_project_id_key ON projects (laminar_project_id)
    WHERE laminar_project_id IS NOT NULL;

-- Invitations from before this change have no workspace (''): no Members page lists them.
ALTER TABLE member_invitations ADD COLUMN workspace_id text NOT NULL DEFAULT '';
ALTER TABLE member_invitations ALTER COLUMN workspace_id DROP DEFAULT;
ALTER TABLE member_invitations DROP CONSTRAINT member_invitations_pkey;
ALTER TABLE member_invitations ADD PRIMARY KEY (workspace_id, email);
