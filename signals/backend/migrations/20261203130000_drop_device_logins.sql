-- Migration: drop device_logins (Dec 3 2026). Owner: Signals pair.
--
-- The install script no longer signs in or hands over a project's key: people copy the settings
-- from the project's setup page into .env themselves, and the script only installs the skills
-- and the MCP server. Nothing reads this table any more.

DROP TABLE IF EXISTS device_logins;
