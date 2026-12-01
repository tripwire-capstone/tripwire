"""Migration 20261130120000_tripwire_owns_workspaces: workspaces and members move into Tripwire,
projects join a workspace, and deleting a project deletes all of its data."""

import os
import uuid
from pathlib import Path

import psycopg
import pytest

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
THIS = "20261130120000_tripwire_owns_workspaces.sql"


@pytest.fixture
def before_this_migration():
    """A schema with every migration before this one, and no projects yet."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run the Postgres tests")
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


def run_this(conn):
    conn.execute((MIGRATIONS / THIS).read_text())


def test_projects_from_before_go_into_one_workspace(before_this_migration):
    conn = before_this_migration
    conn.execute("""INSERT INTO projects (name, laminar_api_url, laminar_ui_url, setup_by_email)
                    VALUES ('support', 'http://x', 'http://x', 'kyle@example.com'),
                           ('billing', 'http://x', 'http://x', NULL)""")
    run_this(conn)
    assert conn.execute("SELECT name, created_by FROM workspaces").fetchall() == [("Default", "kyle@example.com")]
    assert conn.execute("SELECT count(DISTINCT workspace_id) FROM projects WHERE workspace_id IS NOT NULL").fetchone() == (1,)


def test_a_new_install_starts_with_no_workspace(before_this_migration):
    run_this(before_this_migration)
    assert before_this_migration.execute("SELECT count(*) FROM workspaces").fetchone() == (0,)


def test_laminars_invitations_are_gone(before_this_migration):
    run_this(before_this_migration)
    # Only this test's schema: the database's own public schema may have its own copy.
    assert before_this_migration.execute(
        "SELECT to_regclass(current_schema() || '.member_invitations')").fetchone() == (None,)


# The tests below use the full schema (conftest's `conn`: one workspace, one project).

def workspace(conn):
    return conn.execute("SELECT id FROM workspaces").fetchone()[0]


def test_project_names_are_unique_per_workspace(conn):
    other = conn.execute("INSERT INTO workspaces (name, created_by) VALUES ('Other', 'o') RETURNING id").fetchone()[0]
    conn.execute("""INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url)
                    VALUES (%s, 'test', 'http://x', 'http://x')""", (other,))   # same name, other workspace
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("""INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url)
                        VALUES (%s, 'test', 'http://x', 'http://x')""", (workspace(conn),))


def test_deleting_a_project_deletes_all_of_its_data(conn):
    from tests.clustering_data import add_event, add_signal
    signal_id, version_id = add_signal(conn)
    event_id = add_event(conn, version_id, [0.1] * 1536)
    conn.execute("INSERT INTO clusters (signal_id, name) VALUES (%s, 'c') RETURNING id", (signal_id,))
    cluster = conn.execute("SELECT id FROM clusters").fetchone()[0]
    conn.execute("INSERT INTO clusters (signal_id, parent_id, name) VALUES (%s, %s, 'child')", (signal_id, cluster))
    conn.execute("INSERT INTO cluster_members (cluster_id, event_id) VALUES (%s, %s)", (cluster, event_id))

    conn.execute("DELETE FROM projects")

    tables = ("signals", "signal_versions", "signal_runs", "signal_events", "event_embeddings", "traces",
              "clusters", "cluster_members")
    assert {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables} == dict.fromkeys(tables, 0)


def test_deleting_a_workspace_deletes_its_projects_and_members(conn):
    conn.execute("""INSERT INTO workspace_members (workspace_id, email, role, invited_by)
                    VALUES (%s, 'kyle@example.com', 'admin', 'owner@example.com')""", (workspace(conn),))
    conn.execute("DELETE FROM workspaces")
    assert conn.execute("SELECT (SELECT count(*) FROM projects), (SELECT count(*) FROM workspace_members)").fetchone() == (0, 0)


def test_member_emails_are_lowercase_and_roles_known(conn):
    for email, role in (("Kyle@Example.com", "admin"), ("kyle@example.com", "owner")):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("""INSERT INTO workspace_members (workspace_id, email, role, invited_by)
                            VALUES (%s, %s, %s, 'o')""", (workspace(conn), email, role))
