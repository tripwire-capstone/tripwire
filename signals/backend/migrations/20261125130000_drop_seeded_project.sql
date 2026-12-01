-- Projects are created by people now (the setup page), so the row the old seed made at install
-- ("default", never connected to a Laminar project) has no use. Remove it where it's still blank:
-- no Laminar project, no saved Laminar key, and nothing recorded for it. A seeded row that was
-- connected, or that has signals or traces, is a real project and stays.

DELETE FROM projects p
WHERE p.laminar_project_id IS NULL
  AND p.laminar_api_key_encrypted IS NULL
  AND NOT EXISTS (SELECT 1 FROM signals s WHERE s.project_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM traces t WHERE t.project_id = p.id);
