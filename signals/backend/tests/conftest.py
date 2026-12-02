"""Shared test setup.

Reads only TEST_DATABASE_URL from .env: the app's own settings there (a local login, say) would
change how the tests run. The `conn` fixture gives each test a
throwaway schema with every migration applied and one project row (no saved keys) in one workspace,
dropped afterwards, so real tables are never touched. Without TEST_DATABASE_URL, database tests are skipped.
"""

import os
import uuid
from pathlib import Path

import pytest
from dotenv import dotenv_values

if test_url := dotenv_values().get("TEST_DATABASE_URL"):
    os.environ.setdefault("TEST_DATABASE_URL", test_url)

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


@pytest.fixture(autouse=True)
def _restore_environ():
    """The services' main()s load .env; put the environment back so it can't reach later tests."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def conn(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run the Postgres tests")
    monkeypatch.setenv("JUDGE_DEFAULT_MODEL", "gpt-6-luna")
    import psycopg
    schema = f"test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(url, autocommit=True) as c:
        # The extension lives in public, shared by every test schema; the migration's
        # own CREATE EXTENSION IF NOT EXISTS is then a no-op.
        c.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        c.execute(f"CREATE SCHEMA {schema}")
        c.execute(f"SET search_path TO {schema}, public")
        for f in sorted(MIGRATIONS.glob("*.sql")):
            c.execute(f.read_text())
        c.execute("INSERT INTO workspaces (name, created_by) VALUES ('Test', 'owner@example.com')")
        c.execute("""INSERT INTO projects (workspace_id, name, laminar_api_url, laminar_ui_url)
                     SELECT id, 'test', 'http://laminar.test:8000', 'http://laminar.test:5667' FROM workspaces""")
        try:
            yield c
        finally:
            c.execute(f"DROP SCHEMA {schema} CASCADE")
