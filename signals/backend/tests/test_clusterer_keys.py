"""The clusterer's OpenAI keys: each project's own, looked up every pass, clients swapped in place
when a key changes."""

import logging

import pytest

from tripwire.clusterer.__main__ import OpenAISteps, ProjectSteps, skip_naming, skip_prepare
from tripwire.clusterer.llm_naming import Namer
from tripwire.clusterer.settings import load_settings
from tripwire.project_keys import KeyWatch, save_key

BASE = {"DATABASE_URL": "postgresql://unused"}


class Client:
    """Stands in for OpenAIClient / OpenAIEmbedder: remembers the key it was built with."""

    def __init__(self, api_key):
        self.api_key = api_key


@pytest.fixture
def keys_env(monkeypatch):
    monkeypatch.setenv("TRIPWIRE_SECRET_KEY", "ab" * 32)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-openai-key-1111")


def project(conn):
    return conn.execute("SELECT id FROM projects").fetchone()[0]


def steps(conn, **settings):
    """The test database's one project's steps."""
    return ProjectSteps(load_settings({**BASE, **settings}), KeyWatch(logging.getLogger("clusterer-test")),
                        project(conn), "test", make_llm=Client, make_embedder=Client)


def test_clusterer_without_a_key_skips_the_openai_steps(conn, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert steps(conn).for_pass(conn) == (skip_prepare, skip_naming)


def test_clusterer_without_a_key_still_runs_naming_when_it_needs_no_llm(conn, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    prepare, name = steps(conn, NAMING_MODEL="off").for_pass(conn)
    assert prepare is skip_prepare and name is not skip_naming


def test_clusterer_builds_its_clients_with_the_environment_key(conn, keys_env):
    openai = steps(conn)
    prepare, name = openai.for_pass(conn)
    assert prepare == openai.preparer.prepare_events and isinstance(name, Namer)
    assert (openai.preparer.llm.api_key, openai.preparer.embedder.api_key, name.llm.api_key) == \
        ("sk-env-openai-key-1111",) * 3
    assert openai.preparer.project_id == project(conn) and name.project_id == project(conn)


def test_clusterer_keeps_its_clients_while_the_key_is_unchanged(conn, keys_env):
    openai = steps(conn)
    openai.for_pass(conn)
    llm = openai.preparer.llm
    openai.for_pass(conn)
    assert openai.preparer.llm is llm


def test_clusterer_swaps_in_a_key_saved_in_settings_and_keeps_its_preparer(conn, keys_env):
    openai = steps(conn)
    openai.for_pass(conn)
    preparer, namer = openai.preparer, openai.name
    preparer.skipped.add(42)   # state kept between passes (Q21)

    save_key(conn, project(conn), "openai", "sk-saved-key-2222222")
    openai.for_pass(conn)

    assert openai.preparer is preparer and openai.name is namer and preparer.skipped == {42}
    assert (preparer.llm.api_key, preparer.embedder.api_key, namer.llm.api_key) == ("sk-saved-key-2222222",) * 3


def test_clusterer_starts_working_once_a_key_is_saved(conn, keys_env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    openai = steps(conn)
    assert openai.for_pass(conn)[0] is skip_prepare
    save_key(conn, project(conn), "openai", "sk-saved-key-2222222")
    assert openai.for_pass(conn)[0] == openai.preparer.prepare_events


def test_clusterer_builds_its_preparer_with_the_summary_threads_setting(conn, keys_env):
    default = steps(conn)
    default.for_pass(conn)
    assert default.preparer.threads == 4
    three = steps(conn, CLUSTERER_SUMMARY_THREADS="3")
    three.for_pass(conn)
    assert three.preparer.threads == 3


def test_each_project_uses_its_own_key(conn, keys_env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    first = project(conn)
    second = conn.execute("""INSERT INTO projects (name, laminar_api_url, laminar_ui_url)
                             VALUES ('second', 'http://laminar.test:8000', 'http://laminar.test:5667')
                             RETURNING id""").fetchone()[0]
    save_key(conn, first, "openai", "sk-first-key-11111111")
    save_key(conn, second, "openai", "sk-second-key-2222222")
    all_steps = OpenAISteps(load_settings(BASE), KeyWatch(logging.getLogger("clusterer-test")),
                            make_llm=Client, make_embedder=Client)
    all_steps.for_pass(conn)
    keys = {project_id: steps.preparer.llm.api_key for project_id, steps in all_steps.projects.items()}
    assert keys == {first: "sk-first-key-11111111", second: "sk-second-key-2222222"}


def test_a_project_without_a_key_waits_while_others_run(conn, keys_env, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    conn.execute("""INSERT INTO projects (name, laminar_api_url, laminar_ui_url)
                    VALUES ('no-key', 'http://laminar.test:8000', 'http://laminar.test:5667')""")
    save_key(conn, project(conn), "openai", "sk-first-key-11111111")
    all_steps = OpenAISteps(load_settings(BASE), KeyWatch(logging.getLogger("clusterer-test")),
                            make_llm=Client, make_embedder=Client)
    prepare, name = all_steps.for_pass(conn)
    assert prepare(conn, 10) is None and name(conn) == 0   # nothing to do, and no error
    assert [steps.preparer is not None for steps in all_steps.projects.values()] == [True, False]
