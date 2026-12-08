import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from tripwire.api.app import app, get_conversation_fetcher, get_judge, get_key_access_check, get_trace_fetcher
from tripwire.api.db import get_conn
from tripwire.judge.fetch import EarlierTurns
from tripwire.judge.laminar import LaminarUnavailable
from tripwire.llm.prices import as_of as prices_as_of
from tripwire.judge.types import Finding, JudgeError, JudgeResult, Usage
from tripwire.poller.laminar import LaminarError
from tripwire.poller.preview import preview

VALID = {
    "name": "Made-up facts",
    "instruction": "Flag answers that state facts no tool returned.",
    "output_schema": [
        {"name": "claim", "type": "string", "description": "The invented fact"},
        {"name": "kind", "type": "enum", "choices": ["number", "place"], "description": "Kind of fact",
         "nullable": True},
    ],
}


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    # Typed-in models' key check calls OpenAI; here every key may use every model
    # (tests/test_models.py covers the check itself).
    app.dependency_overrides[get_key_access_check] = lambda: lambda model, key: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def create(client, **changes):
    return client.post("/api/signals", json={**VALID, **changes})


def versions(conn):
    return conn.execute("SELECT count(*) FROM signal_versions").fetchone()[0]


# ------------------------------------------------------------------ create


def test_create_makes_a_signal_with_version_1(client):
    r = create(client, template="issues")
    assert r.status_code == 201
    body = r.json()
    assert (body["name"], body["version_number"], body["active"], body["template"]) == \
        ("Made-up facts", 1, True, "issues")
    assert body["output_schema"][0] == {"name": "claim", "type": "string",
                                        "description": "The invented fact", "nullable": False}


@pytest.mark.parametrize("model", [None, "", "  "])
def test_blank_model_defaults_to_the_env_var(client, model):
    response = create(client, model=model)
    assert response.status_code == 201
    assert response.json()["model"] == "gpt-6-luna"


@pytest.mark.parametrize("configured", [None, " ", "stub", "placeholder"])
def test_invalid_default_requires_an_explicit_model(client, conn, test_keys, monkeypatch, configured):
    if configured is None:
        monkeypatch.delenv("JUDGE_DEFAULT_MODEL")
    else:
        monkeypatch.setenv("JUDGE_DEFAULT_MODEL", configured)

    response = create(client)
    assert response.status_code == 503
    assert "JUDGE_DEFAULT_MODEL" in response.json()["detail"]
    assert conn.execute("SELECT count(*) FROM signals").fetchone()[0] == 0
    assert versions(conn) == 0
    assert create(client, model="gpt-5.4-mini").json()["model"] == "gpt-5.4-mini"


def test_invalid_definition_lists_every_problem(client):
    r = create(client, name=" ", output_schema=[{"name": "1bad", "type": "enum", "description": "d"}],
               filters=[{"field": "span_name", "op": "includes", "value": ["x"]}])
    assert r.status_code == 422
    detail = " | ".join(r.json()["detail"])
    for text in ["name must not be blank", "output_schema[0].name", "output_schema[0].choices",
                 "filters[0] is not a supported filter"]:
        assert text in detail


def test_unknown_key_is_rejected(client):
    assert create(client, sampling=0.5).status_code == 422


def test_duplicate_name_is_409(client):
    create(client)
    assert create(client).status_code == 409


def test_no_project_is_404(client, conn):
    conn.execute("DELETE FROM projects")
    response = create(client)
    assert response.status_code == 404 and "set one up first" in response.json()["detail"]


def test_response_never_includes_project_secrets(client):
    assert not any("key" in k or "project" in k for k in create(client).json())


# ------------------------------------------------------------------ read


def test_get_returns_the_current_version(client):
    signal_id = create(client).json()["id"]
    assert client.get(f"/api/signals/{signal_id}").json()["version_number"] == 1


def test_missing_signal_is_404(client):
    assert client.get("/api/signals/999").status_code == 404


# ------------------------------------------------------------------ edit


def test_changed_definition_makes_a_new_version_and_keeps_the_old(client, conn):
    signal_id = create(client).json()["id"]
    r = client.put(f"/api/signals/{signal_id}", json={**VALID, "instruction": "New wording."})
    assert r.json()["version_number"] == 2
    assert conn.execute("SELECT instruction FROM signal_versions ORDER BY version_number").fetchall() == \
        [(VALID["instruction"],), ("New wording.",)]


@pytest.mark.parametrize(("model_fields", "expected"), [
    ({}, "gpt-4o-mini"),                     # left out: the edit keeps the signal's model
    ({"model": "gpt-5.4-mini"}, "gpt-5.4-mini"),
])
def test_edit_selects_model_for_new_version(client, conn, test_keys, model_fields, expected):
    signal_id = create(client, model="gpt-4o-mini").json()["id"]
    response = client.put(f"/api/signals/{signal_id}",
                          json={**VALID, "instruction": "New wording.", **model_fields})
    assert response.status_code == 200
    assert response.json()["model"] == expected
    assert conn.execute("SELECT model FROM signal_versions ORDER BY version_number").fetchall() == [
        ("gpt-4o-mini",), (expected,),
    ]


def test_edit_can_replace_legacy_schema_and_model(client, conn):
    signal = create(client).json()
    legacy_schema = {"type": "object", "properties": {"claim": {"type": "string"}}}
    conn.execute("UPDATE signal_versions SET output_schema = %s, model = 'placeholder' WHERE id = %s",
                 (Jsonb(legacy_schema), signal["version_id"]))

    response = client.put(f"/api/signals/{signal['id']}", json=VALID)

    assert response.status_code == 200
    assert response.json()["version_number"] == 2
    assert response.json()["model"] == "gpt-6-luna"
    assert conn.execute("SELECT output_schema, model FROM signal_versions WHERE id = %s",
                        (signal["version_id"],)).fetchone() == (legacy_schema, "placeholder")


def test_edit_that_leaves_out_guidance_keeps_it_and_null_clears_it(client, conn):
    signal_id = create(client, critical_guidance="Critical when a booking is lost").json()["id"]

    renamed = client.put(f"/api/signals/{signal_id}", json={**VALID, "name": "Renamed"}).json()
    assert renamed["critical_guidance"] == "Critical when a booking is lost"
    assert renamed["version_number"] == 2                  # a rename is a new version (like Laminar)

    cleared = client.put(f"/api/signals/{signal_id}",
                         json={**VALID, "name": "Renamed", "critical_guidance": None}).json()
    assert cleared["critical_guidance"] is None and cleared["version_number"] == 3


def test_unchanged_save_makes_no_version(client, conn):
    signal_id = create(client).json()["id"]
    assert client.put(f"/api/signals/{signal_id}", json=VALID).json()["version_number"] == 1
    assert versions(conn) == 1


def test_rename_alone_makes_a_new_version_that_records_the_name(client, conn):
    signal_id = create(client).json()["id"]
    body = client.put(f"/api/signals/{signal_id}", json={**VALID, "name": "Invented facts"}).json()
    assert (body["name"], body["version_number"]) == ("Invented facts", 2)
    assert conn.execute("SELECT name FROM signal_versions ORDER BY version_number").fetchall() == \
        [("Made-up facts",), ("Invented facts",)]


def test_rename_with_spaces_around_is_not_a_change(client, conn):
    signal_id = create(client).json()["id"]
    body = client.put(f"/api/signals/{signal_id}", json={**VALID, "name": "  Made-up facts "}).json()
    assert body["version_number"] == 1
    assert versions(conn) == 1


# ------------------------------------------------------------------ version history

def history(client, signal_id):
    response = client.get(f"/api/signals/{signal_id}/versions")
    assert response.status_code == 200
    return response.json()


def edit(client, signal_id, **changes):
    response = client.put(f"/api/signals/{signal_id}", json={**VALID, **changes})
    assert response.status_code == 200
    return response.json()


def test_versions_newest_first_with_each_full_definition(client):
    signal_id = create(client).json()["id"]
    edit(client, signal_id, instruction="Flag invented numbers.")
    edit(client, signal_id, instruction="Flag invented numbers.", model="gpt-6.1-terra")

    v3, v2, v1 = history(client, signal_id)
    assert [v["version_number"] for v in (v3, v2, v1)] == [3, 2, 1]
    assert v1["instruction"] == VALID["instruction"] and v1["model"] == "gpt-6-luna"
    assert v3["instruction"] == "Flag invented numbers." and v3["model"] == "gpt-6.1-terra"
    assert v1["output_schema"] == v3["output_schema"] and v1["name"] == "Made-up facts"
    assert v3["created_at"] >= v2["created_at"] >= v1["created_at"]


@pytest.mark.parametrize("changes, expected", [
    ({"name": "Invented facts"}, ["name"]),
    ({"instruction": "Flag invented numbers."}, ["instruction"]),
    ({"model": "gpt-6.1-terra"}, ["model"]),
    ({"critical_guidance": "Critical when a booking is lost"}, ["critical_guidance"]),
    ({"filters": [{"field": "status", "op": "eq", "value": "error"}]}, ["filters"]),
    ({"output_schema": VALID["output_schema"][:1]}, ["output_schema"]),
    ({"name": "Invented facts", "instruction": "Flag invented numbers.", "model": "gpt-6.1-terra"},
     ["name", "instruction", "model"]),
])
def test_versions_say_what_changed_from_the_version_before(client, changes, expected):
    signal_id = create(client).json()["id"]
    edit(client, signal_id, **changes)
    newest, first = history(client, signal_id)
    assert (newest["changed"], first["changed"]) == (expected, [])


def test_reordered_schema_fields_count_as_a_change(client):
    signal_id = create(client).json()["id"]
    edit(client, signal_id, output_schema=VALID["output_schema"][::-1])
    assert history(client, signal_id)[0]["changed"] == ["output_schema"]


def test_changes_compare_with_the_version_just_before_not_the_first(client):
    signal_id = create(client).json()["id"]
    edit(client, signal_id, instruction="Flag invented numbers.")
    edit(client, signal_id, instruction="Flag invented numbers.", name="Invented facts")
    assert [v["changed"] for v in history(client, signal_id)] == [["name"], ["instruction"], []]


def test_versions_of_another_projects_signal_are_404(client, conn):
    signal_id = create(client).json()["id"]
    other = "22222222-2222-2222-2222-222222222222"
    conn.execute("""INSERT INTO projects (workspace_id, name, laminar_project_id, laminar_api_url, laminar_ui_url)
                    SELECT id, 'other', %s, 'http://laminar.test:8000', 'http://laminar.test:5667'
                    FROM workspaces LIMIT 1""", (other,))
    r = client.get(f"/api/signals/{signal_id}/versions", headers={"x-tripwire-project": other})
    assert r.status_code == 404


def test_versions_of_a_missing_signal_are_404(client):
    assert client.get("/api/signals/999999/versions").status_code == 404


def test_rename_to_a_taken_name_is_409(client):
    create(client)
    other = create(client, name="Other").json()["id"]
    assert client.put(f"/api/signals/{other}", json=VALID).status_code == 409


def test_unknown_template_is_refused(client):
    r = create(client, template="failure")
    assert r.status_code == 422
    assert r.json()["detail"] == ["unknown template: 'failure'"]


def test_templates_list_the_three_in_order(client):
    templates = client.get("/api/templates").json()
    assert [t["id"] for t in templates] == ["issues", "friction", "intent"]
    intent = templates[2]
    assert (intent["name"], intent["short_name"]) == ("Intent Classifier", "Intent")
    assert [f["name"] for f in intent["output_schema"]] == ["intent", "complexity"]


def test_template_cannot_be_changed_by_an_edit(client):
    signal_id = create(client).json()["id"]
    assert client.put(f"/api/signals/{signal_id}", json={**VALID, "template": "x"}).status_code == 422


# ------------------------------------------------------------------ on / off


def test_turn_off_and_on(client):
    signal_id = create(client).json()["id"]
    assert client.patch(f"/api/signals/{signal_id}", json={"active": False}).json()["active"] is False
    assert client.patch(f"/api/signals/{signal_id}", json={"active": True}).json()["active"] is True


def test_turning_off_a_missing_signal_is_404(client):
    assert client.patch("/api/signals/999", json={"active": False}).status_code == 404


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True}

# ------------------------------------------------------------------ lists, events, runs


def add_turn(conn, version_id, *, events=0, hours_ago=1, severity="warning", cost=0.01, status="done",
             payload=None, error=None, input_tokens=None):
    """A trace that ended `hours_ago`, a run of `version_id` on it, and `events` events.
    `input_tokens` set = the run made a paid call (so a NULL cost means "not priced")."""
    project = conn.execute("SELECT id FROM projects").fetchone()[0]
    trace_id, laminar_id = conn.execute(
        """INSERT INTO traces (project_id, laminar_trace_id, started_at, ended_at, status)
           VALUES (%s, gen_random_uuid(), now() - make_interval(hours => %s),
                   now() - make_interval(hours => %s), 'success')
           RETURNING id, laminar_trace_id::text""", (project, hours_ago, hours_ago)).fetchone()
    run_id = conn.execute(
        """INSERT INTO signal_runs (trace_id, signal_version_id, status, attempts, finished_at, cost_usd,
                                    last_error, lease_until, input_tokens)
           VALUES (%s, %s, %s, 1, CASE WHEN %s IN ('done', 'failed') THEN now() END, %s, %s,
                   CASE WHEN %s = 'running' THEN now() + interval '1 minute' END, %s)
           RETURNING id""",
        (trace_id, version_id, status, status, cost, error, status, input_tokens)).fetchone()[0]
    for i in range(events):
        conn.execute(
            """INSERT INTO signal_events (run_id, trace_id, signal_version_id, finding_index, severity,
                                          judge_input, evidence_labels, payload)
               VALUES (%s, %s, %s, %s, %s, 'input', %s, %s)""",
            (run_id, trace_id, version_id, i, severity, [f"S{i + 1}"], Jsonb(payload or {})))
    return laminar_id, run_id


def test_list_counts_activity_in_the_range(client, conn):
    version_id = create(client).json()["version_id"]
    add_turn(conn, version_id, events=2)
    add_turn(conn, version_id, events=1, severity="info")
    add_turn(conn, version_id, events=1, hours_ago=24 * 10)       # older than the default 7 days
    [summary] = client.get("/api/signals").json()
    assert (summary["runs"], summary["events"], summary["problem_events"]) == (2, 3, 2)
    assert summary["last_event_at"] is not None


def test_events_newest_first_with_laminar_links(client, conn):
    conn.execute("UPDATE projects SET laminar_project_id = '11111111-1111-1111-1111-111111111111'")
    signal = create(client).json()
    old_trace, _ = add_turn(conn, signal["version_id"], events=1, hours_ago=5)
    new_trace, _ = add_turn(conn, signal["version_id"], events=2, hours_ago=1)
    events = client.get(f"/api/signals/{signal['id']}/events").json()["events"]
    assert [e["laminar_trace_id"] for e in events] == [new_trace, new_trace, old_trace]
    assert events[0]["laminar_url"] == \
        f"http://laminar.test:5667/project/11111111-1111-1111-1111-111111111111/traces/{new_trace}"
    assert events[0]["evidence_labels"] == ["S2"] and events[0]["cluster_id"] is None


def test_events_respect_the_limit_and_other_signals(client, conn):
    first = create(client).json()
    other = create(client, name="Other").json()
    add_turn(conn, first["version_id"], events=3)
    add_turn(conn, other["version_id"], events=2)
    page = client.get(f"/api/signals/{first['id']}/events?limit=2").json()
    assert (len(page["events"]), page["total"]) == (2, 3)
    assert client.get(f"/api/signals/{other['id']}/events").json()["total"] == 2


def test_runs_show_events_found_and_cost(client, conn):
    signal = create(client).json()
    add_turn(conn, signal["version_id"], events=2, cost=0.02)
    [run] = client.get(f"/api/signals/{signal['id']}/runs").json()["runs"]
    assert (run["status"], run["events"], run["cost_usd"], run["laminar_url"]) == ("done", 2, 0.02, None)


def test_events_and_runs_of_a_missing_signal_are_404(client):
    assert client.get("/api/signals/999/events").status_code == 404
    assert client.get("/api/signals/999/runs").status_code == 404


# ------------------------------------------------------------------ test on a sample trace


@pytest.fixture
def test_keys(conn, monkeypatch):
    """The project's Laminar and OpenAI keys, saved as connecting it and the Settings page do."""
    from tripwire.project_keys import save_key
    monkeypatch.setenv("TRIPWIRE_SECRET_KEY", "ab" * 32)
    project_id = conn.execute("SELECT id FROM projects").fetchone()[0]
    save_key(conn, project_id, "laminar", "env-laminar-key-0000")
    save_key(conn, project_id, "openai", "sk-env-openai-key-1111")


def fake_judge(outcome):
    def judge_fn(laminar, trace, version, *, openai_api_key):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    return lambda: judge_fn


@pytest.mark.parametrize(("model_fields", "expected"), [
    ({}, "gpt-6-luna"),
    ({"model": "gpt-5.4-mini"}, "gpt-5.4-mini"),
])
def test_run_returns_findings_and_writes_nothing(client, conn, test_keys, model_fields, expected):
    version_id = create(client).json()["version_id"]
    laminar_id, _ = add_turn(conn, version_id)
    runs_before = conn.execute("SELECT count(*) FROM signal_runs").fetchone()[0]
    judge_fn = Mock(return_value=JudgeResult(
        findings=[Finding("critical", ["span-9"], {"claim": "17.3 miles"}, ["S4"])], analysis="why",
        raw_output="{}", judge_input="trace", dropped_findings=0, model="m", usage=Usage(10, 0, 5, 0.001)))
    app.dependency_overrides[get_judge] = lambda: judge_fn
    r = client.post("/api/test-run", json={
        "laminar_trace_id": laminar_id, "definition": {**VALID, **model_fields},
    })
    assert r.status_code == 200
    assert judge_fn.call_args.args[2].model == expected
    assert r.json()["findings"] == [{"severity": "critical", "fields": {"claim": "17.3 miles"},
                                     "evidence_labels": ["S4"], "span_ids": ["span-9"]}]
    assert conn.execute("SELECT count(*) FROM signal_runs").fetchone()[0] == runs_before
    assert conn.execute("SELECT count(*) FROM signal_events").fetchone()[0] == 0


def test_run_on_an_unknown_trace_is_404(client):
    r = client.post("/api/test-run", json={"laminar_trace_id": str(uuid.uuid4()), "definition": VALID})
    assert r.status_code == 404


def test_run_with_a_bad_trace_id_is_422(client):
    assert client.post("/api/test-run", json={"laminar_trace_id": "nope", "definition": VALID}).status_code == 422


def test_run_when_the_judge_is_unavailable_is_503(client, conn, test_keys):
    laminar_id, _ = add_turn(conn, create(client).json()["version_id"])
    app.dependency_overrides[get_judge] = fake_judge(JudgeError("429", retryable=True, uses_attempt=False))
    r = client.post("/api/test-run", json={"laminar_trace_id": laminar_id, "definition": VALID})
    assert r.status_code == 503


def test_run_uses_the_projects_saved_openai_key(client, conn, test_keys):
    from tripwire.project_keys import save_key
    laminar_id, _ = add_turn(conn, create(client).json()["version_id"])
    save_key(conn, conn.execute("SELECT id FROM projects").fetchone()[0], "openai", "sk-saved-key-2222222")
    judge_fn = Mock(return_value=JudgeResult(findings=[], analysis="", raw_output="{}", judge_input="",
                                             dropped_findings=0, model="m", usage=Usage(1, 0, 1, 0.0)))
    app.dependency_overrides[get_judge] = lambda: judge_fn
    client.post("/api/test-run", json={"laminar_trace_id": laminar_id, "definition": VALID})
    assert judge_fn.call_args.kwargs["openai_api_key"] == "sk-saved-key-2222222"
    assert judge_fn.call_args.args[0]._client.headers["Authorization"] == "Bearer env-laminar-key-0000"


def test_run_without_an_openai_key_asks_for_one_in_settings(client, conn, test_keys, monkeypatch):
    from tripwire.project_keys import clear_key
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-openai-key-1111")   # never used: it isn't the project's
    clear_key(conn, conn.execute("SELECT id FROM projects").fetchone()[0], "openai")
    laminar_id, _ = add_turn(conn, create(client).json()["version_id"])
    app.dependency_overrides[get_judge] = fake_judge(AssertionError("the judge must not be called"))
    r = client.post("/api/test-run", json={"laminar_trace_id": laminar_id, "definition": VALID})
    assert (r.status_code, r.json()["detail"]) == (503, "No OpenAI key yet: add it in Settings, then test again.")


# ------------------------------------------------------------------ filters, paging, counts, clusters, Home
# Every number the UI shows is counted in SQL, so these check that totals and charts match the
# lists, whatever the filters, and that paging never changes a total.


def event_ids(conn, laminar_id):
    return [r[0] for r in conn.execute(
        """SELECT e.id FROM signal_events e JOIN traces t ON t.id = e.trace_id
           WHERE t.laminar_trace_id = %s ORDER BY e.id""", (laminar_id,)).fetchall()]


def add_cluster(conn, signal_id, event_ids_, *, name="Wrong park", level=0):
    """A cluster of `signal_id` holding the given events (each gets a zero embedding first)."""
    cluster_id = conn.execute(
        "INSERT INTO clusters (signal_id, name, level) VALUES (%s, %s, %s) RETURNING id",
        (signal_id, name, level)).fetchone()[0]
    for event_id in event_ids_:
        conn.execute("INSERT INTO event_embeddings (event_id, model, embedding) VALUES (%s, 'm', %s)",
                     (event_id, "[" + ",".join(["0"] * 1536) + "]"))
        conn.execute("INSERT INTO cluster_members (event_id, cluster_id) VALUES (%s, %s)", (event_id, cluster_id))
    return cluster_id


def test_events_filter_by_severity_cluster_and_search_and_total_ignores_paging(client, conn):
    signal = create(client).json()
    url = f"/api/signals/{signal['id']}/events"
    trace, _ = add_turn(conn, signal["version_id"], events=3, severity="critical", payload={"claim": "Glacier Bay"})
    add_turn(conn, signal["version_id"], events=2, severity="info", payload={"claim": "sold out"})
    cluster = add_cluster(conn, signal["id"], event_ids(conn, trace)[:2])

    assert client.get(url, params={"severity": "critical"}).json()["total"] == 3
    assert client.get(url, params={"cluster": cluster}).json()["total"] == 2
    assert client.get(url, params={"q": "glacier"}).json()["total"] == 3            # field value, any case
    assert client.get(url, params={"q": "claim"}).json()["total"] == 0              # field names don't match
    assert client.get(url, params={"q": trace[:8]}).json()["total"] == 3            # part of the trace ID
    assert client.get(url, params={"q": "S2"}).json()["total"] == 2                 # evidence labels
    page = client.get(url, params={"limit": 2, "offset": 4}).json()
    assert (page["total"], len(page["events"])) == (5, 1)


def test_search_treats_like_wildcards_as_plain_text(client, conn):
    signal = create(client).json()
    add_turn(conn, signal["version_id"], events=1, payload={"claim": "100% booked"})
    add_turn(conn, signal["version_id"], events=1, payload={"claim": "1000 booked"})
    url = f"/api/signals/{signal['id']}/events"
    assert client.get(url, params={"q": "100%"}).json()["total"] == 1
    assert client.get(url, params={"q": "_"}).json()["total"] == 0


def test_bad_severity_is_422(client, conn):
    signal = create(client).json()
    assert client.get(f"/api/signals/{signal['id']}/events?severity=loud").status_code == 422


def test_event_counts_match_the_list_and_split_by_cluster(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=3, hours_ago=2)
    add_turn(conn, signal["version_id"], events=1, hours_ago=30)
    cluster = add_cluster(conn, signal["id"], event_ids(conn, trace)[:2])
    counts = client.get(f"/api/signals/{signal['id']}/event-counts",
                        params={"bucket_minutes": 60}).json()
    assert sum(c["events"] for c in counts) == client.get(f"/api/signals/{signal['id']}/events").json()["total"]
    newest = {c["cluster_id"]: c["events"] for c in counts if c["bucket"] == counts[-1]["bucket"]}
    assert newest == {cluster: 2, None: 1}
    starts = [datetime.fromisoformat(c["bucket"]) for c in counts]
    assert all(b.minute == 0 and b.second == 0 for b in starts)                     # aligned to the hour


def test_too_many_buckets_is_422(client, conn):
    signal = create(client).json()
    r = client.get(f"/api/signals/{signal['id']}/event-counts", params={"bucket_minutes": 1})  # 7 days
    assert r.status_code == 422


def test_runs_filter_and_run_counts_count_only_finished_runs(client, conn):
    signal = create(client).json()
    add_turn(conn, signal["version_id"], events=1)
    add_turn(conn, signal["version_id"])
    add_turn(conn, signal["version_id"], status="failed", error="model timed out")
    add_turn(conn, signal["version_id"], status="pending", cost=None)
    add_turn(conn, signal["version_id"], status="running", cost=None)
    url = f"/api/signals/{signal['id']}/runs"
    assert client.get(url).json()["total"] == 5
    assert client.get(url, params={"status": "pending"}).json()["total"] == 1
    assert client.get(url, params={"outcome": "event"}).json()["total"] == 1
    assert client.get(url, params={"q": "timed out"}).json()["total"] == 1
    [bucket] = client.get(f"/api/signals/{signal['id']}/run-counts", params={"bucket_minutes": 1440}).json()
    assert (bucket["event"], bucket["nothing"], bucket["failed"]) == (1, 1, 1)     # 2 unfinished left out


def test_clusters_are_counted_within_the_range_and_only_leaves(client, conn):
    signal = create(client).json()
    recent, _ = add_turn(conn, signal["version_id"], events=3, hours_ago=1, severity="critical")
    old, _ = add_turn(conn, signal["version_id"], events=2, hours_ago=24 * 10)
    add_turn(conn, signal["version_id"], events=1)                                 # not in a cluster
    near = add_cluster(conn, signal["id"], event_ids(conn, recent)[:2] + event_ids(conn, old), name="Near")
    add_cluster(conn, signal["id"], event_ids(conn, recent)[2:], name="Small")
    add_cluster(conn, signal["id"], [], name="A parent", level=1)

    body = client.get(f"/api/signals/{signal['id']}/clusters").json()             # default: past 7 days
    assert (body["events"], body["clustered_events"]) == (4, 3)
    assert [(c["id"], c["events"], c["problem_events"]) for c in body["clusters"]][0] == (near, 2, 2)
    assert [c["name"] for c in body["clusters"]] == ["Near", "Small"]


def test_list_has_cluster_count_and_activity(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=2, hours_ago=1)
    add_turn(conn, signal["version_id"], events=1, hours_ago=24 * 6)
    add_cluster(conn, signal["id"], event_ids(conn, trace))
    [summary] = client.get("/api/signals").json()
    assert summary["clusters"] == 1
    assert len(summary["activity"]) == 24 and sum(summary["activity"]) == 3
    assert summary["activity"][-1] == 2                                            # newest slice last


def test_overview_counts_problems_cost_and_finished_runs(client, conn):
    first = create(client).json()
    second = create(client, name="Other").json()
    trace, _ = add_turn(conn, first["version_id"], events=2, severity="critical", cost=0.02)
    add_turn(conn, first["version_id"], events=1, severity="info", cost=None, input_tokens=500)  # unpriced
    add_turn(conn, second["version_id"], status="pending", cost=None)              # unfinished
    cluster = add_cluster(conn, first["id"], event_ids(conn, trace))

    body = client.get("/api/overview", params={"bucket_minutes": 60}).json()
    by_name = {s["name"]: s for s in body["signals"]}
    assert (by_name["Made-up facts"]["problem_events"], by_name["Made-up facts"]["cost_usd"],
            by_name["Made-up facts"]["unpriced_runs"]) == (2, 0.02, 1)
    assert by_name["Other"]["unpriced_runs"] == 0                                   # pending isn't counted
    assert [(c["id"], c["problem_events"], c["signal_name"]) for c in body["problem_clusters"]] == \
        [(cluster, 2, "Made-up facts")]
    assert sum(c["problem_events"] for c in body["problem_counts"]) == 2
    assert sum(b["event"] + b["nothing"] + b["failed"] for b in body["run_counts"]) == 2


# ------------------------------------------------------------------ Home: cost by signal

def add_summary(conn, event_id, *, cost=0.001, status="done", input_tokens=400):
    """The clusterer's summary row for an event (done: has a summary; failed: bad output).
    `input_tokens=None` = no call was ever recorded (no tokens at all, like a crash before calling)."""
    done = status == "done"
    conn.execute(
        """INSERT INTO event_summaries (event_id, status, summary, model, prompt_version, attempts,
                                        error_kind, last_error, input_tokens, cached_input_tokens,
                                        output_tokens, cost_usd, finished_at)
           VALUES (%s, %s, %s, 'gpt-6-luna', 5, %s, %s, %s, %s, %s, %s, %s,
                   CASE WHEN %s <> 'pending' THEN now() END)""",
        (event_id, status, "A summary." if done else None, 0 if status == "pending" else 1,
         "bad_output" if status == "failed" else None, "bad json" if status == "failed" else None,
         input_tokens, None if input_tokens is None else 0, None if input_tokens is None else 20,
         cost, status))


def cost_of(client, name, **params):
    body = client.get("/api/overview", params={"bucket_minutes": 60, **params}).json()
    return {s["name"]: s for s in body["signals"]}[name]


def test_signal_cost_is_runs_plus_clustering(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=2, cost=0.02)
    first, second = event_ids(conn, trace)
    add_summary(conn, first, cost=0.004)
    add_summary(conn, second, cost=0.003)
    row = cost_of(client, "Made-up facts")
    assert (row["run_cost_usd"], row["clustering_cost_usd"], row["cost_usd"]) == \
        pytest.approx((0.02, 0.007, 0.027))


def test_summary_counts_in_its_traces_range_even_if_made_later(client, conn):
    # Trace ended 10 days ago (outside the default 7 days), summarized now: counted 10 days ago.
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=1, cost=0.02, hours_ago=24 * 10)
    add_summary(conn, event_ids(conn, trace)[0], cost=0.004)
    assert cost_of(client, "Made-up facts")["clustering_cost_usd"] == 0
    since = datetime.now(timezone.utc) - timedelta(days=11)
    old = cost_of(client, "Made-up facts", since=since.isoformat())
    assert (old["run_cost_usd"], old["clustering_cost_usd"]) == pytest.approx((0.02, 0.004))


def test_pending_summary_isnt_counted_but_a_failed_one_is(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=2, cost=0.0)
    first, second = event_ids(conn, trace)
    add_summary(conn, first, status="pending", cost=0.005)       # paid for a retried attempt, not finished
    add_summary(conn, second, status="failed", cost=0.002)       # bad output: still paid for
    assert cost_of(client, "Made-up facts")["clustering_cost_usd"] == pytest.approx(0.002)


def test_unpriced_means_a_paid_call_with_unknown_cost_not_zero(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=2, cost=None, input_tokens=900)   # paid, unpriced
    add_turn(conn, signal["version_id"], status="failed", cost=None, error="no key")        # never called
    first, second = event_ids(conn, trace)
    add_summary(conn, first, cost=None)                           # paid, unpriced
    add_summary(conn, second, status="failed", cost=None, input_tokens=None)  # crashed before calling
    row = cost_of(client, "Made-up facts")
    assert (row["unpriced_runs"], row["unpriced_summaries"]) == (1, 1)
    assert (row["run_cost_usd"], row["clustering_cost_usd"], row["cost_usd"]) == (0, 0, 0)


def test_signals_costs_dont_mix(client, conn):
    first = create(client).json()
    second = create(client, name="Other").json()
    trace, _ = add_turn(conn, first["version_id"], events=1, cost=0.02)
    add_summary(conn, event_ids(conn, trace)[0], cost=0.004)
    add_turn(conn, second["version_id"], cost=0.05)
    assert cost_of(client, "Made-up facts")["cost_usd"] == pytest.approx(0.024)
    assert (cost_of(client, "Other")["cost_usd"], cost_of(client, "Other")["clustering_cost_usd"]) == \
        pytest.approx((0.05, 0))


def add_call(conn, signal_id, kind="cluster_naming", cost=0.002, hours_ago=1, input_tokens=900, output_tokens=10):
    """An llm_usage row (a naming or embedding call) made `hours_ago`."""
    conn.execute(
        """INSERT INTO llm_usage (project_id, signal_id, kind, model, input_tokens, output_tokens,
                                  cost_usd, created_at)
           SELECT project_id, id, %s, 'gpt-6.1-sol', %s, %s, %s, now() - make_interval(hours => %s)
           FROM signals WHERE id = %s""", (kind, input_tokens, output_tokens, cost, hours_ago, signal_id))


def test_clustering_includes_naming_and_embedding_calls_by_when_they_ran(client, conn):
    signal = create(client).json()
    trace, _ = add_turn(conn, signal["version_id"], events=1, cost=0.02)
    add_summary(conn, event_ids(conn, trace)[0], cost=0.004)
    add_call(conn, signal["id"], "cluster_naming", cost=0.003)
    add_call(conn, signal["id"], "embedding", cost=0.0001)
    add_call(conn, signal["id"], "cluster_naming", cost=0.5, hours_ago=24 * 10)   # ran 10 days ago
    row = cost_of(client, "Made-up facts")
    assert (row["run_cost_usd"], row["clustering_cost_usd"], row["cost_usd"]) == \
        pytest.approx((0.02, 0.0071, 0.0271))


def test_an_unpriced_naming_call_is_counted_not_added_as_zero(client, conn):
    signal = create(client).json()
    add_call(conn, signal["id"], cost=None)
    add_call(conn, signal["id"], cost=None, input_tokens=0, output_tokens=0)   # no tokens: not a cost
    row = cost_of(client, "Made-up facts")
    assert (row["unpriced_clustering_calls"], row["clustering_cost_usd"]) == (1, 0)


def test_overview_says_which_price_list_the_costs_use(client):
    body = client.get("/api/overview", params={"bucket_minutes": 60}).json()
    assert body["prices_as_of"] == prices_as_of()


def test_day_buckets_start_at_local_midnight_in_the_given_zone(client, conn):
    # A turn at 03:00 UTC on Nov 12 is 19:00 on Nov 11 in Los Angeles: it belongs to LA's Nov 11.
    signal = create(client).json()
    _, _ = add_turn(conn, signal["version_id"], events=1)
    conn.execute("UPDATE traces SET started_at = '2026-11-12T02:59:00Z', ended_at = '2026-11-12T03:00:00Z'")
    window = {"bucket_minutes": 1440, "since": "2026-11-10T00:00:00Z", "until": "2026-11-14T00:00:00Z"}
    url = f"/api/signals/{signal['id']}/event-counts"
    [utc] = client.get(url, params=window).json()
    [la] = client.get(url, params={**window, "tz": "America/Los_Angeles"}).json()
    assert datetime.fromisoformat(utc["bucket"]) == datetime.fromisoformat("2026-11-12T00:00:00+00:00")
    assert datetime.fromisoformat(la["bucket"]) == datetime.fromisoformat("2026-11-11T00:00:00-08:00")


def test_daylight_saving_day_is_one_25_hour_bucket(client, conn):
    # Nov 1, 2026 in LA: clocks go back at 2 AM. 23:30 local that day is 07:30 UTC Nov 2, still Nov 1.
    signal = create(client).json()
    add_turn(conn, signal["version_id"], events=1)
    conn.execute("UPDATE traces SET started_at = '2026-11-02T07:29:00Z', ended_at = '2026-11-02T07:30:00Z'")
    [bucket] = client.get(f"/api/signals/{signal['id']}/event-counts",
                          params={"bucket_minutes": 1440, "tz": "America/Los_Angeles",
                                  "since": "2026-10-31T00:00:00Z", "until": "2026-11-04T00:00:00Z"}).json()
    assert datetime.fromisoformat(bucket["bucket"]) == datetime.fromisoformat("2026-11-01T00:00:00-07:00")


def test_unknown_time_zone_is_422(client, conn):
    signal = create(client).json()
    r = client.get(f"/api/signals/{signal['id']}/event-counts", params={"bucket_minutes": 60, "tz": "Mars/Base"})
    assert r.status_code == 422
    assert client.get("/api/overview", params={"bucket_minutes": 60, "tz": "Mars/Base"}).status_code == 422


# ------------------------------------------------------------------ one cluster

from tests.vectors import base_vector, vector_at  # noqa: E402


def vector(values):
    return "[" + ",".join(str(v) for v in values) + "]"


def add_placed_cluster(conn, signal_id, placed, *, name="Cancels orders"):
    """A leaf cluster centered on base_vector(), each (event_id, distance) member placed exactly that
    far from the center."""
    cluster_id = conn.execute(
        "INSERT INTO clusters (signal_id, name, centroid) VALUES (%s, %s, %s) RETURNING id",
        (signal_id, name, vector(base_vector()))).fetchone()[0]
    for axis, (event_id, distance) in enumerate(placed, start=1):
        conn.execute("INSERT INTO event_embeddings (event_id, model, embedding) VALUES (%s, 'm', %s)",
                     (event_id, vector(vector_at(distance, axis))))
        conn.execute("INSERT INTO cluster_members (event_id, cluster_id, distance) VALUES (%s, %s, %s)",
                     (event_id, cluster_id, distance))
    return cluster_id


def turn_in_session(conn, version_id, session, **kwargs):
    """One event on a new trace in `session`; returns the event's ID."""
    laminar_id, _ = add_turn(conn, version_id, events=1, **kwargs)
    conn.execute("UPDATE traces SET session_id = %s WHERE laminar_trace_id = %s", (session, laminar_id))
    return event_ids(conn, laminar_id)[0]


def summarize(conn, event_id, summary=None, cause=None):
    """A done summary when `summary` is given, else a pending one."""
    done = summary is not None
    conn.execute("""INSERT INTO event_summaries (event_id, status, summary, cause, model, prompt_version,
                                                 attempts, finished_at)
                    VALUES (%s, %s, %s, %s, 'm', 1, %s, CASE WHEN %s THEN now() END)""",
                 (event_id, "done" if done else "pending", summary, cause, int(done), done))


def test_unknown_or_parent_cluster_is_404(client, conn):
    signal = create(client).json()
    parent = add_cluster(conn, signal["id"], [], name="A parent", level=1)
    assert client.get("/api/clusters/999").status_code == 404
    assert client.get(f"/api/clusters/{parent}").status_code == 404


def test_cluster_counts_every_event_whatever_its_time(client, conn):
    signal = create(client).json()
    v = signal["version_id"]
    placed = [(turn_in_session(conn, v, "a"), 0.1),
              (turn_in_session(conn, v, "a", severity="info"), 0.2),
              (turn_in_session(conn, v, None, hours_ago=24 * 30), 0.3)]     # older than any default range
    cluster = add_placed_cluster(conn, signal["id"], placed)
    body = client.get(f"/api/clusters/{cluster}").json()
    assert (body["name"], body["signal_id"], body["signal_name"]) == ("Cancels orders", signal["id"], VALID["name"])
    # Session "a" is one conversation; the trace with no session counts as its own.
    assert (body["events"], body["problem_events"], body["conversations"]) == (3, 2, 2)
    assert body["first_event_at"] < body["last_event_at"]


def test_examples_are_the_most_typical_spread_over_conversations(client, conn):
    conn.execute("UPDATE projects SET laminar_project_id = '11111111-1111-1111-1111-111111111111'")
    signal = create(client).json()
    v = signal["version_id"]
    a1, a2, a3 = (turn_in_session(conn, v, "a") for _ in range(3))
    b1 = turn_in_session(conn, v, "b")
    c1 = turn_in_session(conn, v, "c")
    # Session a holds the three closest members; b and c are farther out.
    cluster = add_placed_cluster(conn, signal["id"], [(a1, 0.05), (a2, 0.06), (a3, 0.07), (b1, 0.2), (c1, 0.25)])
    conn.execute("UPDATE signal_runs SET analysis = 'Cancelled without asking.'")

    examples = client.get(f"/api/clusters/{cluster}").json()["examples"]
    assert [e["id"] for e in examples] == [a1, b1, c1]          # one per conversation, closest first
    assert examples[0]["analysis"] == "Cancelled without asking."
    assert examples[0]["laminar_url"].startswith("http://laminar.test:5667/project/")

    # Once every conversation has one, the next closest of the rest fill the count.
    more = client.get(f"/api/clusters/{cluster}", params={"examples": 4}).json()["examples"]
    assert [e["id"] for e in more] == [a1, a2, b1, c1]
    assert client.get(f"/api/clusters/{cluster}", params={"examples": 11}).status_code == 422


def test_summaries_are_done_ones_most_typical_first(client, conn):
    signal = create(client).json()
    v = signal["version_id"]
    near, middle, far = (turn_in_session(conn, v, s) for s in ("a", "b", "c"))
    cluster = add_placed_cluster(conn, signal["id"], [(far, 0.3), (near, 0.1), (middle, 0.2)])
    summarize(conn, far, "Refund issued twice.", "No idempotency check.")
    summarize(conn, near, "Order cancelled without confirmation.", "Prompt never asks to confirm.")
    summarize(conn, middle)

    body = client.get(f"/api/clusters/{cluster}").json()
    assert [s["event_id"] for s in body["summaries"]] == [near, far]
    assert body["summaries"][0]["cause"] == "Prompt never asks to confirm."
    by_id = {e["id"]: e for e in body["examples"]}
    assert by_id[near]["summary"] == "Order cancelled without confirmation."
    assert by_id[middle]["summary"] is None


# ------------------------------------------------------------------ an event's trace (event panel)

ROOT = "00000000-0000-0000-0000-000000000000"
EXCEPTION = '[{"name": "exception", "attributes": {"exception.type": "TimeoutError", "exception.message": "no answer in 5 s"}}]'


def span(span_id, parent, span_type, *, status="success", input='"in"', output='"out"', events="[]", model=None):
    return {"span_id": span_id, "parent_span_id": parent, "name": span_id, "span_type": span_type,
            "started_utc": "2026-11-30 10:00:00.000000", "ended_utc": "2026-11-30 10:00:01.500000",
            "input": input, "output": output, "status": status, "events": events, "model": model}


SPANS = [
    span("root", ROOT, "DEFAULT", input='"I need to cancel"'),
    span("llm-1", "root", "LLM", input='[{"role": "system", "content": "Be careful"}]', model="gpt-4o"),
    span("tool-1", "root", "TOOL", status="error", output="null", events=EXCEPTION),
]


def event_with_trace(client, conn, span_ids=("tool-1",)):
    laminar_id, run_id = add_turn(conn, create(client).json()["version_id"], events=1)
    conn.execute("UPDATE signal_events SET span_ids = %s WHERE run_id = %s", (list(span_ids), run_id))
    event_id = conn.execute("SELECT id FROM signal_events WHERE run_id = %s", (run_id,)).fetchone()[0]
    return event_id, laminar_id


def fake_fetch(outcome):
    calls = []
    def fetch(api_key, api_url, trace_id, started_at, session_id):
        calls.append((api_key, trace_id))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    app.dependency_overrides[get_trace_fetcher] = lambda: fetch
    return calls


def test_event_trace_marks_evidence_errors_and_usage(client, conn, test_keys):
    event_id, laminar_id = event_with_trace(client, conn)
    earlier = EarlierTurns(turns=[{"input": '"hi"', "output": '"hello"', "tool_calls": [
        {"name": "get_order", "input": '{"order_id": "#W1"}', "failed": False},
        {"name": "get_user", "input": '{"user_id": "u1"}', "failed": True}]}], older_left_out=True)
    usage = {"llm-1": {"span_id": "llm-1", "input_tokens": "500", "output_tokens": "40", "total_cost": 0.0031}}
    calls = fake_fetch((SPANS, earlier, usage))
    r = client.get(f"/api/events/{event_id}/trace")
    assert r.status_code == 200
    body = r.json()
    assert calls == [("env-laminar-key-0000", laminar_id)]
    assert body["laminar_trace_id"] == laminar_id
    root, llm, tool = body["spans"]
    assert root["parent_span_id"] is None and root["input"] == "I need to cancel"
    assert llm["input"] == [{"role": "system", "content": "Be careful"}]
    assert (llm["model"], llm["input_tokens"], llm["output_tokens"], llm["cost_usd"]) == ("gpt-4o", 500, 40, 0.0031)
    assert [s["evidence"] for s in body["spans"]] == [False, False, True]
    assert (tool["status"], tool["error"], tool["output"]) == ("error", "TimeoutError: no answer in 5 s", None)
    assert root["error"] is None and root["cost_usd"] is None
    assert body["earlier_turns"] == [{"input": "hi", "output": "hello", "tool_calls": [
        {"name": "get_order", "input": {"order_id": "#W1"}, "failed": False},
        {"name": "get_user", "input": {"user_id": "u1"}, "failed": True}]}]
    assert body["older_turns_left_out"] is True


def test_one_event_has_its_signal_and_its_versions_fields(client, conn):
    signal = create(client).json()
    laminar_id, run_id = add_turn(conn, signal["version_id"], events=1, severity="critical",
                                  payload={"claim": "Half Dome is 9,000 m", "kind": "number"})
    event_id = conn.execute("SELECT id FROM signal_events WHERE run_id = %s", (run_id,)).fetchone()[0]
    r = client.get(f"/api/events/{event_id}")
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["id"], e["signal_id"], e["signal_name"], e["severity"]) == (
        event_id, signal["id"], "Made-up facts", "critical")
    assert e["fields"] == ["claim", "kind"] and e["payload"]["claim"] == "Half Dome is 9,000 m"
    assert (e["laminar_trace_id"], e["run_id"], e["version_number"]) == (laminar_id, run_id, 1)
    # the same event as in its signal's events list
    listed_event = client.get(f"/api/signals/{signal['id']}/events").json()["events"][0]
    assert {k: v for k, v in e.items() if k not in ("signal_id", "signal_name", "fields")} == listed_event


def test_one_event_unknown_or_in_another_project_is_404(client, conn):
    signal = create(client).json()
    _, run_id = add_turn(conn, signal["version_id"], events=1)
    event_id = conn.execute("SELECT id FROM signal_events WHERE run_id = %s", (run_id,)).fetchone()[0]
    assert client.get("/api/events/999999").status_code == 404
    assert client.get(f"/api/events/{event_id}", headers=other_project(conn)).status_code == 404


def test_event_trace_for_an_unknown_event_is_404(client):
    fake_fetch((SPANS, EarlierTurns(), {}))
    assert client.get("/api/events/999999/trace").status_code == 404


def test_event_trace_without_a_laminar_key_is_503(client, conn, monkeypatch):
    monkeypatch.delenv("LMNR_PROJECT_API_KEY", raising=False)
    event_id, _ = event_with_trace(client, conn)
    calls = fake_fetch((SPANS, EarlierTurns(), {}))
    r = client.get(f"/api/events/{event_id}/trace")
    assert r.status_code == 503 and "no Laminar key" in r.json()["detail"]
    assert calls == []


def test_event_trace_of_another_project_is_404(client, conn, test_keys):
    event_id, _ = event_with_trace(client, conn)
    other = "22222222-2222-2222-2222-222222222222"
    conn.execute("""INSERT INTO projects (workspace_id, name, laminar_project_id, laminar_api_url, laminar_ui_url)
                    SELECT id, 'other', %s, 'http://laminar.test:8000', 'http://laminar.test:5667'
                    FROM workspaces LIMIT 1""", (other,))
    calls = fake_fetch((SPANS, EarlierTurns(), {}))
    r = client.get(f"/api/events/{event_id}/trace", headers={"x-tripwire-project": other})
    assert r.status_code == 404 and calls == []


@pytest.mark.parametrize(("error", "status"), [
    (LaminarUnavailable("Laminar returned HTTP 503"), 502),
    (TimeoutError(), 502),
    (LaminarError("HTTP 401: (empty response)"), 502),
    (LookupError("No spans"), 404),
])
def test_event_trace_when_laminar_fails(client, conn, test_keys, error, status):
    event_id, _ = event_with_trace(client, conn)
    fake_fetch(error)
    assert client.get(f"/api/events/{event_id}/trace").status_code == status


# ------------------------------------------------------------------ Traces page

def add_trace(conn, *, hours_ago=1, status="success", session_id=None, user_id=None, name="park_chat",
              input_preview=None, output_preview=None):
    """A stored trace with its previews and no runs: what the poller writes for every trace."""
    project = conn.execute("SELECT id FROM projects").fetchone()[0]
    return conn.execute(
        """INSERT INTO traces (project_id, laminar_trace_id, started_at, ended_at, status, session_id,
                               user_id, name, input_preview, output_preview)
           VALUES (%s, gen_random_uuid(), now() - make_interval(hours => %s) - interval '2 seconds',
                   now() - make_interval(hours => %s), %s, %s, %s, %s, %s, %s)
           RETURNING id""",
        (project, hours_ago, hours_ago, status, session_id, user_id, name, input_preview,
         output_preview)).fetchone()[0]


def trace_id_of(conn, laminar_id):
    return conn.execute("SELECT id FROM traces WHERE laminar_trace_id = %s", (laminar_id,)).fetchone()[0]


def listed(client, **params):
    r = client.get("/api/traces", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_traces_list_newest_first_with_previews_and_laminar_links(client, conn):
    conn.execute("UPDATE projects SET laminar_project_id = '11111111-1111-1111-1111-111111111111'")
    older = add_trace(conn, hours_ago=3, input_preview="Can I camp?", output_preview="Yes.",
                      user_id="visitor-1", session_id="convo-1")
    newer = add_trace(conn, hours_ago=1)
    body = listed(client)
    assert body["total"] == 2
    assert [t["id"] for t in body["traces"]] == [newer, older]
    first = body["traces"][1]
    assert (first["name"], first["user_id"], first["session_id"]) == ("park_chat", "visitor-1", "convo-1")
    assert (first["input_preview"], first["output_preview"], first["signals"]) == ("Can I camp?", "Yes.", [])
    assert first["laminar_url"].endswith(first["laminar_trace_id"])


def test_traces_list_marks_traces_whose_top_step_is_an_llm_call(client, conn):
    # The poller stores an LLM call's input and output (lists of messages, or OpenAI choices) as one line
    # of JSON. Cut-off JSON that wouldn't decode is stored as Laminar sent it, which has no spaces.
    chat = [{"role": "system", "content": "You are support."}, {"role": "user", "content": "Cancel order 12"}]
    as_preview = lambda value: preview(json.dumps(value))
    llm_call = add_trace(conn, input_preview=as_preview(chat),
                         output_preview=as_preview([{"content": "Done.", "role": "assistant"}]))
    openai_choices = add_trace(conn, input_preview=as_preview(chat), output_preview=as_preview(
        [{"finish_reason": "stop", "index": 0, "message": {"role": "assistant", "content": "Done."}}]))
    cut_off = add_trace(conn, input_preview='[{"content":"You are a support agent for a park, and you',
                        output_preview='[{"content":"Done.","role":"assistant"}]')
    # OpenAI's Responses API: output items lead with their ID (as Laminar recorded a real call).
    responses_reply = add_trace(conn, input_preview=as_preview(chat), output_preview=as_preview(
        [{"id": "msg_0cb8a397eafd6eae", "content": [{"annotations": [], "text": "Done.", "type": "output_text"}],
          "role": "assistant", "status": "completed", "type": "message"}]))
    responses_tool_call = add_trace(conn, input_preview=as_preview(chat), output_preview=as_preview(
        [{"id": "fc_68e1f2", "arguments": '{"order": 12}', "call_id": "call_1", "name": "cancel_order",
          "type": "function_call"}]))
    # An app's own @observe step that takes the whole chat history: it returns the reply, not messages.
    history_step = add_trace(conn, input_preview=as_preview(chat), output_preview="Done.")
    history_step_dict = add_trace(conn, input_preview=as_preview(chat),
                                  output_preview='{"answer": "Done.", "sources": []}')
    # ... or its own records, whose IDs aren't OpenAI's ("msg_..."), even with a prefix of their own
    history_step_records = add_trace(conn, input_preview=as_preview(chat),
                                     output_preview=as_preview([{"id": "12", "status": "cancelled"}]))
    history_step_docs = add_trace(conn, input_preview=as_preview(chat),
                                  output_preview=as_preview([{"id": "doc_14", "text": "Refund policy"}]))
    own_step = add_trace(conn, input_preview="Cancel order 12", output_preview="Done.")
    json_input = add_trace(conn, input_preview='{"question": "Cancel order 12"}')
    no_output = add_trace(conn, input_preview=as_preview(chat))     # the LLM call failed: no output
    no_preview = add_trace(conn)
    body = listed(client)
    on_top = {t["id"]: t["llm_call_on_top"] for t in body["traces"]}
    assert on_top == {llm_call: True, openai_choices: True, cut_off: True, responses_reply: True,
                      responses_tool_call: True, history_step: False, history_step_dict: False,
                      history_step_records: False, history_step_docs: False, own_step: False, json_input: False, no_output: False,
                      no_preview: False}
    assert body["llm_call_on_top"] == 5
    assert listed(client, q="support agent")["llm_call_on_top"] == 1   # counted with the list's filters
    assert client.get(f"/api/traces/{llm_call}").json()["llm_call_on_top"] is True


def test_traces_list_shows_signals_that_fired_with_their_worst_severity(client, conn):
    frustration = create(client, name="Frustration").json()
    made_up = create(client, name="Made-up facts").json()
    laminar_id, _ = add_turn(conn, frustration["version_id"], events=2, severity="info")
    trace = trace_id_of(conn, laminar_id)
    conn.execute("UPDATE signal_events SET severity = 'critical' WHERE finding_index = 1")
    run = conn.execute("""INSERT INTO signal_runs (trace_id, signal_version_id, status, attempts, finished_at)
                          VALUES (%s, %s, 'done', 1, now()) RETURNING id""",
                       (trace, made_up["version_id"])).fetchone()[0]
    conn.execute("""INSERT INTO signal_events (run_id, trace_id, signal_version_id, finding_index, severity,
                                               judge_input) VALUES (%s, %s, %s, 0, 'warning', 'input')""",
                 (run, trace, made_up["version_id"]))
    signals = listed(client)["traces"][0]["signals"]
    assert [(s["name"], s["severity"], len(s["event_ids"])) for s in signals] == [
        ("Frustration", "critical", 2), ("Made-up facts", "warning", 1)]
    assert signals[0]["event_ids"] == sorted(signals[0]["event_ids"], reverse=True)
    events = listed(client)["traces"][0]["events"]
    assert [(e["signal_name"], e["severity"]) for e in events] == [
        ("Frustration", "critical"), ("Made-up facts", "warning"), ("Frustration", "info")]
    assert events[0]["signal_id"] == frustration["id"]


def test_trace_counts_match_the_list_and_count_traces_with_problems(client, conn):
    signal = create(client).json()
    add_turn(conn, signal["version_id"], events=2)                  # one trace, two warnings: counts once
    add_turn(conn, signal["version_id"], events=1, severity="info")  # an event, but not a problem
    add_trace(conn, user_id="visitor-2")
    add_trace(conn, hours_ago=24 * 30)                                # outside the default range
    def totals(**params):
        r = client.get("/api/traces/counts", params={"bucket_minutes": 60, **params})
        assert r.status_code == 200, r.text
        return sum(b["traces"] for b in r.json()), sum(b["with_problems"] for b in r.json())
    assert totals() == (3, 1)
    assert totals()[0] == listed(client)["total"]
    assert listed(client, signals="fired")["total"] == 2                # the filter still counts info events
    assert totals(signals="fired") == (2, 1)
    assert totals(user_id="visitor-2") == (1, 0)
    assert client.get("/api/traces/counts", params={"bucket_minutes": 60, "tz": "Mars/Base"}).status_code == 422
    assert client.get("/api/traces/counts").status_code == 422                 # bucket_minutes is required


def test_traces_list_filters_search_and_total_ignores_paging(client, conn):
    signal = create(client).json()
    fired, _ = add_turn(conn, signal["version_id"], events=1)
    quiet = add_trace(conn, status="error", user_id="visitor-2", session_id="convo-9",
                      input_preview="Where is Half Dome?", output_preview="In Yosemite.")
    add_trace(conn, input_preview="Book a site", output_preview="Done 100% booked")

    assert [t["laminar_trace_id"] for t in listed(client, signals="fired")["traces"]] == [fired]
    assert listed(client, signals="none")["total"] == 2
    assert [t["id"] for t in listed(client, status="error")["traces"]] == [quiet]
    assert [t["id"] for t in listed(client, user_id="visitor-2")["traces"]] == [quiet]
    assert [t["id"] for t in listed(client, session_id="convo-9")["traces"]] == [quiet]
    assert [t["id"] for t in listed(client, q="half dome")["traces"]] == [quiet]     # case-insensitive
    assert [t["id"] for t in listed(client, q="yosemite")["traces"]] == [quiet]      # output too
    assert listed(client, q="100%")["total"] == 1                                     # % is plain text
    assert listed(client, q="nothing like this")["total"] == 0
    page = listed(client, limit=1, offset=1)
    assert page["total"] == 3 and len(page["traces"]) == 1
    assert client.get("/api/traces", params={"signals": "maybe"}).status_code == 422


def test_traces_list_keeps_to_the_time_range(client, conn):
    add_trace(conn, hours_ago=1)
    add_trace(conn, hours_ago=24 * 30)        # older than the default range
    assert listed(client)["total"] == 1
    since = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    assert listed(client, since=since)["total"] == 2


def other_project(conn):
    other = "22222222-2222-2222-2222-222222222222"
    conn.execute("""INSERT INTO projects (workspace_id, name, laminar_project_id, laminar_api_url, laminar_ui_url)
                    SELECT id, 'other', %s, 'http://laminar.test:8000', 'http://laminar.test:5667'
                    FROM workspaces LIMIT 1""", (other,))
    return {"x-tripwire-project": other}


def test_traces_of_another_project_are_hidden(client, conn):
    trace = add_trace(conn)
    headers = other_project(conn)
    assert client.get("/api/traces", headers=headers).json()["total"] == 0
    assert client.get(f"/api/traces/{trace}", headers=headers).status_code == 404
    calls = fake_fetch((SPANS, EarlierTurns(), {}))
    assert client.get(f"/api/traces/{trace}/spans", headers=headers).status_code == 404
    assert calls == []


def test_one_trace_is_its_list_row(client, conn):
    trace = add_trace(conn, user_id="visitor-1", input_preview="Hi")
    body = client.get(f"/api/traces/{trace}").json()
    assert (body["id"], body["user_id"], body["input_preview"], body["signals"]) == (trace, "visitor-1", "Hi", [])
    assert body["evidence_span_ids"] == []
    assert client.get("/api/traces/999999").status_code == 404


def test_trace_spans_mark_every_span_its_events_cited(client, conn, test_keys):
    signal = create(client).json()
    laminar_id, run_id = add_turn(conn, signal["version_id"], events=2)
    conn.execute("UPDATE signal_events SET span_ids = '{llm-1}' WHERE finding_index = 0")
    conn.execute("UPDATE signal_events SET span_ids = '{tool-1}' WHERE finding_index = 1")
    calls = fake_fetch((SPANS, EarlierTurns(), {}))
    trace = trace_id_of(conn, laminar_id)
    r = client.get(f"/api/traces/{trace}/spans")
    assert r.status_code == 200
    assert calls == [("env-laminar-key-0000", laminar_id)]
    assert [s["evidence"] for s in r.json()["spans"]] == [False, True, True]
    assert client.get(f"/api/traces/{trace}").json()["evidence_span_ids"] == ["llm-1", "tool-1"]


def test_trace_spans_of_a_trace_no_signal_flagged_mark_nothing(client, conn, test_keys):
    trace = add_trace(conn)
    fake_fetch((SPANS, EarlierTurns(), {}))
    body = client.get(f"/api/traces/{trace}/spans").json()
    assert [s["evidence"] for s in body["spans"]] == [False, False, False]


def test_trace_spans_when_laminar_fails_is_502(client, conn, test_keys):
    trace = add_trace(conn)
    fake_fetch(LaminarUnavailable("Laminar returned HTTP 503"))
    assert client.get(f"/api/traces/{trace}/spans").status_code == 502


# ------------------------------------------------------------------ Traces page, by conversation

def conversations(client, **params):
    r = client.get("/api/conversations", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_conversations_group_traces_most_recent_first(client, conn):
    add_trace(conn, hours_ago=5, session_id="convo-a", user_id="visitor-1", input_preview="First question")
    add_trace(conn, hours_ago=4, session_id="convo-a", user_id="visitor-1", input_preview="Follow-up")
    add_trace(conn, hours_ago=1, session_id="convo-b", user_id=None, input_preview=None)
    add_trace(conn, hours_ago=2, session_id=None)          # in no conversation: not listed
    body = conversations(client)
    assert body["total"] == 2
    b, a = body["conversations"]
    assert (b["session_id"], b["traces"], b["user_id"], b["first_input"]) == ("convo-b", 1, None, None)
    assert (a["session_id"], a["traces"], a["user_id"], a["first_input"]) == ("convo-a", 2, "visitor-1", "First question")
    assert a["started_at"] < a["last_activity"]


def test_conversations_show_every_signal_that_fired_with_worst_severity(client, conn):
    signal = create(client, name="Frustration").json()
    first, _ = add_turn(conn, signal["version_id"], events=1, severity="info")
    second, _ = add_turn(conn, signal["version_id"], events=1, severity="critical")
    conn.execute("UPDATE traces SET session_id = 'convo-a' WHERE laminar_trace_id IN (%s, %s)", (first, second))
    add_trace(conn, session_id="convo-quiet")
    rows_ = {c["session_id"]: c for c in conversations(client)["conversations"]}
    assert rows_["convo-a"]["signals"] == [
        {"signal_id": signal["id"], "name": "Frustration", "severity": "critical", "events": 2}]
    assert rows_["convo-quiet"]["signals"] == []


def test_conversations_filter_search_range_and_paging(client, conn):
    signal = create(client).json()
    fired, _ = add_turn(conn, signal["version_id"], events=1)
    conn.execute("UPDATE traces SET session_id = 'convo-fired' WHERE laminar_trace_id = %s", (fired,))
    add_trace(conn, session_id="convo-half-dome", user_id="visitor-2", output_preview="Half Dome needs a permit")
    add_trace(conn, session_id="convo-old", hours_ago=24 * 30)
    assert [c["session_id"] for c in conversations(client, signals="fired")["conversations"]] == ["convo-fired"]
    assert [c["session_id"] for c in conversations(client, signals="none")["conversations"]] == ["convo-half-dome"]
    assert [c["session_id"] for c in conversations(client, q="permit")["conversations"]] == ["convo-half-dome"]
    assert [c["session_id"] for c in conversations(client, q="HALF-DOME")["conversations"]] == ["convo-half-dome"]
    assert [c["session_id"] for c in conversations(client, user_id="visitor-2")["conversations"]] == ["convo-half-dome"]
    page = conversations(client, limit=1)
    assert page["total"] == 2 and len(page["conversations"]) == 1


def test_conversations_can_be_just_one(client, conn):
    add_trace(conn, session_id="convo-a", user_id="visitor-1")
    add_trace(conn, session_id="convo-b")
    body = conversations(client, session_id="convo-a")
    assert [(c["session_id"], c["user_id"]) for c in body["conversations"]] == [("convo-a", "visitor-1")]


def test_conversations_of_another_project_are_hidden(client, conn):
    add_trace(conn, session_id="convo-a")
    assert client.get("/api/conversations", headers=other_project(conn)).json()["total"] == 0


# ------------------------------------------------------------------ one whole conversation

def fake_conversation_fetch(outcome):
    calls = []
    def fetch(api_key, api_url, trace_ids, since):
        calls.append((api_key, list(trace_ids)))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(trace_ids) if callable(outcome) else outcome
    app.dependency_overrides[get_conversation_fetcher] = lambda: fetch
    return calls


def laminar_id_of(conn, trace_id):
    return conn.execute("SELECT laminar_trace_id::text FROM traces WHERE id = %s", (trace_id,)).fetchone()[0]


def spans_of(trace_ids):
    """Each trace gets a root and an LLM span, named after its trace."""
    out = []
    for laminar_id in trace_ids:
        for s in (span(f"root-{laminar_id}", ROOT, "DEFAULT"), span(f"llm-{laminar_id}", f"root-{laminar_id}", "LLM")):
            out.append({**s, "trace_id": laminar_id})
    return out, {}


def test_conversation_spans_are_every_turn_oldest_first(client, conn, test_keys):
    older = add_trace(conn, hours_ago=3, session_id="convo-a")
    newer = add_trace(conn, hours_ago=2, session_id="convo-a")
    add_trace(conn, hours_ago=1, session_id="convo-b")
    calls = fake_conversation_fetch(spans_of)
    r = client.get("/api/conversations/spans", params={"session_id": "convo-a"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert calls == [("env-laminar-key-0000", [laminar_id_of(conn, older), laminar_id_of(conn, newer)])]
    assert [t["trace_id"] for t in body["turns"]] == [older, newer]
    assert [s["name"] for s in body["turns"][0]["spans"]] == [f"root-{laminar_id_of(conn, older)}",
                                                              f"llm-{laminar_id_of(conn, older)}"]
    assert body["turns"][0]["spans"][0]["parent_span_id"] is None
    assert body["earlier_turns_left_out"] == 0


def test_conversation_spans_mark_each_turns_evidence(client, conn, test_keys):
    signal = create(client).json()
    flagged, _ = add_turn(conn, signal["version_id"], events=1)
    conn.execute("UPDATE traces SET session_id = 'convo-a' WHERE laminar_trace_id = %s", (flagged,))
    conn.execute("UPDATE signal_events SET span_ids = %s", ([f"llm-{flagged}"],))
    quiet = add_trace(conn, session_id="convo-a")
    fake_conversation_fetch(spans_of)
    turns = client.get("/api/conversations/spans", params={"session_id": "convo-a"}).json()["turns"]
    flags = {t["laminar_trace_id"]: [s["evidence"] for s in t["spans"]] for t in turns}
    assert flags == {flagged: [False, True], laminar_id_of(conn, quiet): [False, False]}


def test_conversation_spans_keep_the_newest_turns(client, conn, test_keys, monkeypatch):
    monkeypatch.setattr("tripwire.api.app.MAX_CONVERSATION_TURNS", 2)
    add_trace(conn, hours_ago=4, session_id="convo-a")
    middle = add_trace(conn, hours_ago=3, session_id="convo-a")
    newest = add_trace(conn, hours_ago=2, session_id="convo-a")
    fake_conversation_fetch(spans_of)
    body = client.get("/api/conversations/spans", params={"session_id": "convo-a"}).json()
    assert [t["trace_id"] for t in body["turns"]] == [middle, newest]
    assert body["earlier_turns_left_out"] == 1


def test_conversation_spans_show_a_turn_laminar_no_longer_has_as_empty(client, conn, test_keys):
    trace = add_trace(conn, session_id="convo-a")
    fake_conversation_fetch(([], {}))
    turns = client.get("/api/conversations/spans", params={"session_id": "convo-a"}).json()["turns"]
    assert [(t["trace_id"], t["spans"]) for t in turns] == [(trace, [])]


def test_conversation_spans_of_an_unknown_or_other_projects_conversation_are_404(client, conn, test_keys):
    add_trace(conn, session_id="convo-a")
    calls = fake_conversation_fetch(spans_of)
    assert client.get("/api/conversations/spans", params={"session_id": "nope"}).status_code == 404
    r = client.get("/api/conversations/spans", params={"session_id": "convo-a"}, headers=other_project(conn))
    assert r.status_code == 404 and calls == []


def test_conversation_spans_when_laminar_fails_is_502(client, conn, test_keys):
    add_trace(conn, session_id="convo-a")
    fake_conversation_fetch(LaminarUnavailable("Laminar returned HTTP 503"))
    assert client.get("/api/conversations/spans", params={"session_id": "convo-a"}).status_code == 502
