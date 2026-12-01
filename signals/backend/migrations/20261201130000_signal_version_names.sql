-- Migration: each signal version records the signal's name (Dec 1 2026, signal version history;
-- Design Decisions Phase 2, "Signal version history"). Owner: Clusters pair.
--
-- Laminar's Versions view shows renames ("Name and Schema changed"), so a rename is now an edit that
-- makes a new version, like a changed instruction. signals.name stays the current name (lists, the
-- unique-name check); this column is the name each version had.
--
-- Existing versions get the signal's current name: renames made before this migration weren't
-- recorded, so they can't be shown. Nullable so older rows written by tests without a name still
-- load; the API always writes it.

ALTER TABLE signal_versions ADD COLUMN name text;

UPDATE signal_versions v SET name = s.name FROM signals s WHERE s.id = v.signal_id;

COMMENT ON COLUMN signal_versions.name IS 'The signal''s name in this version (signals.name is the current one)';
