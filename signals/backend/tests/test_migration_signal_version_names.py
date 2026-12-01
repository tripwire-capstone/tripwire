"""Migration 20261201130000: signal_versions.name, filled for versions saved before it."""

from tests.conftest import MIGRATIONS

MIGRATION = MIGRATIONS / "20261201130000_signal_version_names.sql"


def add_signal(conn, name, versions):
    signal_id = conn.execute("INSERT INTO signals (project_id, name) SELECT id, %s FROM projects RETURNING id",
                             (name,)).fetchone()[0]
    for number in range(1, versions + 1):
        conn.execute("""INSERT INTO signal_versions (signal_id, version_number, instruction, output_schema, model)
                        VALUES (%s, %s, 'Flag it.', '[]', 'gpt-6-luna')""", (signal_id, number))
    return signal_id


def test_existing_versions_get_their_signals_current_name(conn):
    # As on a database from before the migration: no name column yet.
    conn.execute("ALTER TABLE signal_versions DROP COLUMN name")
    add_signal(conn, "Friction", versions=2)
    add_signal(conn, "Refusals", versions=1)

    conn.execute(MIGRATION.read_text())

    assert conn.execute("""SELECT s.name, v.version_number, v.name FROM signal_versions v
                           JOIN signals s ON s.id = v.signal_id ORDER BY s.id, v.version_number""").fetchall() == [
        ("Friction", 1, "Friction"), ("Friction", 2, "Friction"), ("Refusals", 1, "Refusals")]
