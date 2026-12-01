"""Migration 20261125130000_drop_seeded_project: the old seed's blank row goes, real projects stay."""

import os
import uuid
from pathlib import Path

import pytest

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
THIS = "20261125130000_drop_seeded_project.sql"
LAMINAR_PROJECT = "42fc1e36-6c0e-4a69-9850-b0e849bb4656"


@pytest.fixture
def before_this_migration():
    """A schema with every migration before this one, and no projects yet."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run the Postgres tests")
    import psycopg
    schema = f"test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}, public")
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name >= THIS:
                break
            conn.execute(path.read_text())
        try:
            yield conn
        finally:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def add_project(conn, name, laminar_project_id=None):
    return conn.execute("""INSERT INTO projects (name, laminar_api_url, laminar_ui_url, laminar_project_id)
                           VALUES (%s, 'http://x', 'http://x', %s) RETURNING id""",
                        (name, laminar_project_id)).fetchone()[0]


def names_after_this(conn):
    conn.execute((MIGRATIONS / THIS).read_text())
    return [name for (name,) in conn.execute("SELECT name FROM projects ORDER BY id")]


def test_the_seeds_blank_row_is_removed(before_this_migration):
    add_project(before_this_migration, "default")
    assert names_after_this(before_this_migration) == []


def test_a_seeded_row_that_was_connected_stays(before_this_migration):
    add_project(before_this_migration, "default", LAMINAR_PROJECT)
    assert names_after_this(before_this_migration) == ["default"]


def test_a_blank_row_with_signals_stays(before_this_migration):
    project = add_project(before_this_migration, "default")
    before_this_migration.execute("INSERT INTO signals (project_id, name) VALUES (%s, 'Frustration')", (project,))
    assert names_after_this(before_this_migration) == ["default"]


def test_a_blank_row_with_traces_stays(before_this_migration):
    project = add_project(before_this_migration, "default")
    before_this_migration.execute(
        """INSERT INTO traces (project_id, laminar_trace_id, started_at, ended_at, status)
           VALUES (%s, %s, now(), now(), 'success')""", (project, str(uuid.uuid4())))
    assert names_after_this(before_this_migration) == ["default"]
