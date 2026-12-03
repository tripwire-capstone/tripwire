-- Migration: llm_usage's rows go with their project (Dec 3 2026, project deletion fix).
--
-- 20261130120000_tripwire_owns_workspaces made every link down from projects cascade, so deleting
-- a project's row deletes all of its data (project_deletion.py). llm_usage came a day later and
-- linked to projects without ON DELETE CASCADE, so a project whose signals had clustering costs
-- couldn't be deleted: the API answered 500 and the poller crashed on every retry. Its other link,
-- signal_id, already cascades; this makes project_id match. A project left half deleted by the bug
-- finishes on the poller's next loop.

ALTER TABLE llm_usage DROP CONSTRAINT llm_usage_project_id_fkey,
    ADD CONSTRAINT llm_usage_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE CASCADE;
