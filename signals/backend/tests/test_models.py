"""The judge model picker: the curated list, the typed-in model check, and the server's re-check on
create, edit and test run. The OpenAI key check is faked everywhere: no test calls OpenAI."""

from unittest.mock import Mock

import httpx
import openai
import pytest
from openai import APIConnectionError, AuthenticationError, NotFoundError, PermissionDeniedError

from tripwire.api.app import app, get_judge, get_key_access_check
from tripwire.judge.types import JudgeResult, Usage
from tripwire.llm import models
from tripwire.llm.models import (CURATED, JUDGE_MAX_OUTPUT_TOKENS, ModelCheckUnavailable,
                                 capability_problem, key_access_problem, price_per_1m)
from tests.test_api import VALID, add_turn, client, create, fake_judge, test_keys, versions  # noqa: F401


# ---------------------------------------------------------------- the curated list (real prices.json)

@pytest.mark.parametrize("model", CURATED)
def test_every_curated_model_is_priced_and_passes_the_capability_check(model):
    assert price_per_1m(model) is not None
    assert capability_problem(model) is None


def test_the_shipped_default_model_is_on_the_curated_list():
    from pathlib import Path
    env = (Path(__file__).resolve().parents[1] / ".env.example").read_text()
    assert "JUDGE_DEFAULT_MODEL=gpt-6-luna" in env.splitlines()
    assert CURATED[0] == "gpt-6-luna"      # the cheapest, first in the picker


def test_curated_prices_per_1m_tokens():
    assert [(m, price_per_1m(m).input_per_1m, price_per_1m(m).output_per_1m) for m in CURATED] == [
        ("gpt-6-luna", 0.1, 0.5), ("gpt-6.1-terra", 1.0, 5.0),
        ("gpt-6.2-sol", 2.0, 10.0), ("gpt-6.2-astra", 8.0, 40.0)]


# ---------------------------------------------------------------- checks 1-2 (each refusal has its own message)

@pytest.mark.parametrize(("model", "says"), [
    ("gpt-4o-mnii", "isn't in Tripwire's price list"),                   # a typo
    ("claude-opus-4-1", "isn't in Tripwire's price list"),               # priced, but not OpenAI
    ("text-embedding-3-small", "isn't in Tripwire's price list"),        # OpenAI, but not a chat model
    ("gpt-3.5-turbo", "Can't confirm that gpt-3.5-turbo supports structured output"),  # no data = refuse
])
def test_real_models_the_judge_cant_use_are_refused(model, says):
    assert says in capability_problem(model)


@pytest.mark.parametrize("model", ["gpt-4o-mini", "gpt-5.4-mini", "o3"])
def test_real_capable_models_pass(model):
    assert capability_problem(model) is None


CAPABLE = {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
           "output_cost_per_token": 2e-6, "supports_response_schema": True}


@pytest.mark.parametrize(("changes", "says"), [
    ({}, None),
    ({"supported_endpoints": ["/v1/chat/completions", "/v1/responses"]}, None),
    ({"supported_endpoints": ["/v1/chat/completions"]}, "doesn't support OpenAI's Responses API"),
    ({"max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS}, None),                     # exactly enough
    ({"max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS - 1}, "at most 7,999 tokens"),
    ({"supports_response_schema": False}, "Can't confirm"),
    ({"output_cost_per_token": None}, "isn't in Tripwire's price list"),    # half-priced: no cost shown
    ({"mode": "responses"}, None),                                          # Responses-only models count
])
def test_capability_rules(monkeypatch, changes, says):
    monkeypatch.setattr(models, "_table", lambda: {"models": {"m": {**CAPABLE, **changes}}})
    monkeypatch.setattr(models, "rates_for", lambda m: {**CAPABLE, **changes})
    problem = capability_problem("m")
    assert problem is None if says is None else says in problem


# ---------------------------------------------------------------- check 3 (OpenAI faked)

def _error(cls, status):
    request = httpx.Request("GET", "https://api.openai.com/v1/models/m")
    return cls("no", response=httpx.Response(status, request=request), body=None)


class FakeOpenAI:
    raises = None
    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.models = self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def retrieve(self, model):
        FakeOpenAI.calls.append((model, self.kwargs["api_key"]))
        if FakeOpenAI.raises:
            raise FakeOpenAI.raises


@pytest.fixture
def fake_openai(monkeypatch):
    FakeOpenAI.raises, FakeOpenAI.calls = None, []
    monkeypatch.setattr(models, "OpenAI", FakeOpenAI)
    return FakeOpenAI


def test_key_check_passes_when_openai_knows_the_model(fake_openai):
    assert key_access_problem("gpt-4o-mini", "sk-1") is None
    assert fake_openai.calls == [("gpt-4o-mini", "sk-1")]


@pytest.mark.parametrize(("error", "says"), [
    (_error(NotFoundError, 404), "doesn't exist or isn't available to this project's key"),
    (_error(AuthenticationError, 401), "OpenAI rejected this project's key"),
    (_error(PermissionDeniedError, 403), "isn't allowed to use gpt-4o-mini"),
])
def test_key_check_refusals_each_say_why(fake_openai, error, says):
    fake_openai.raises = error
    assert says in key_access_problem("gpt-4o-mini", "sk-1")


@pytest.mark.parametrize("error", [
    APIConnectionError(request=httpx.Request("GET", "https://api.openai.com")),
    _error(openai.InternalServerError, 500),
    _error(openai.RateLimitError, 429),
])
def test_openai_unreachable_is_not_blamed_on_the_model(fake_openai, error):
    fake_openai.raises = error
    with pytest.raises(ModelCheckUnavailable):
        key_access_problem("gpt-4o-mini", "sk-1")


# ---------------------------------------------------------------- the API

def key_check(outcome="ok"):
    """A fake check 3 that records its calls. outcome: 'ok', a refusal message, or an exception."""
    calls = []

    def check(model, key):
        calls.append((model, key))
        if isinstance(outcome, Exception):
            raise outcome
        return None if outcome == "ok" else outcome
    check.calls = calls
    app.dependency_overrides[get_key_access_check] = lambda: check
    return check


def test_models_lists_the_curated_models_with_prices_and_the_default(client):
    body = client.get("/api/models").json()
    assert [m["id"] for m in body["models"]] == list(CURATED)
    assert body["models"][0] == {"id": "gpt-6-luna", "input_per_1m": 0.1, "output_per_1m": 0.5}
    assert body["default"] == "gpt-6-luna"
    assert body["prices_as_of"]


def test_an_off_list_default_is_still_offered(client, monkeypatch):
    monkeypatch.setenv("JUDGE_DEFAULT_MODEL", "gpt-4o-mini")
    body = client.get("/api/models").json()
    assert [m["id"] for m in body["models"]] == [*CURATED, "gpt-4o-mini"]
    assert body["default"] == "gpt-4o-mini"


def test_no_configured_default_still_lists_the_models(client, monkeypatch):
    monkeypatch.delenv("JUDGE_DEFAULT_MODEL")
    body = client.get("/api/models").json()
    assert (len(body["models"]), body["default"]) == (len(CURATED), None)


def test_check_a_curated_model_never_asks_openai(client):
    check = key_check(AssertionError("curated models skip the key check"))
    body = client.post("/api/models/check", json={"model": " gpt-6.1-terra "}).json()
    assert (body["model"], body["ok"], body["input_per_1m"], body["output_per_1m"]) == \
        ("gpt-6.1-terra", True, 1.0, 5.0)
    assert check.calls == []


def test_check_a_typed_in_model_uses_the_projects_saved_key(client, test_keys):
    check = key_check()
    body = client.post("/api/models/check", json={"model": "gpt-4o-mini"}).json()
    assert (body["ok"], body["message"], body["retryable"]) == (True, None, False)
    assert check.calls == [("gpt-4o-mini", "sk-env-openai-key-1111")]


def test_check_stops_at_the_first_failure(client, test_keys):
    check = key_check()
    body = client.post("/api/models/check", json={"model": "gpt-3.5-turbo"}).json()
    assert body["ok"] is False and "structured output" in body["message"]
    assert check.calls == []                      # refused locally: OpenAI never asked


def test_check_a_model_the_key_cant_use(client, test_keys):
    key_check("OpenAI says gpt-4o-mini doesn't exist")
    body = client.post("/api/models/check", json={"model": "gpt-4o-mini"}).json()
    assert (body["ok"], body["message"], body["retryable"]) == \
        (False, "OpenAI says gpt-4o-mini doesn't exist", False)


def test_check_when_openai_is_unreachable_says_try_again(client, test_keys):
    key_check(ModelCheckUnavailable("timed out"))
    body = client.post("/api/models/check", json={"model": "gpt-4o-mini"}).json()
    assert (body["ok"], body["retryable"]) == (False, True)
    assert "Couldn't reach OpenAI" in body["message"]


def test_check_without_a_saved_key_asks_for_one(client):
    key_check(AssertionError("no key: nothing to check with"))
    body = client.post("/api/models/check", json={"model": "gpt-4o-mini"}).json()
    assert body["ok"] is False and "add it in Settings" in body["message"]


def test_check_a_blank_model_is_422(client):
    assert client.post("/api/models/check", json={"model": "  "}).status_code == 422


# ---------------------------------------------------------------- create, edit, test run re-check

@pytest.mark.parametrize(("model", "outcome", "status"), [
    ("gpt-3.5-turbo", "ok", 422),                                        # checks 1-2
    ("gpt-4o-mini", "OpenAI says no", 422),                              # check 3
    ("gpt-4o-mini", ModelCheckUnavailable("down"), 503),                 # OpenAI unreachable
])
def test_create_with_a_refused_model_saves_nothing(client, conn, test_keys, model, outcome, status):
    key_check(outcome)
    r = create(client, model=model)
    assert r.status_code == status
    assert conn.execute("SELECT count(*) FROM signals").fetchone()[0] == 0
    assert versions(conn) == 0


def test_create_with_a_curated_or_blank_model_never_asks_openai(client, test_keys):
    key_check(AssertionError("must not be called"))
    assert create(client, model="gpt-6.2-sol").json()["model"] == "gpt-6.2-sol"
    assert create(client, name="Second", model="").json()["model"] == "gpt-6-luna"


def test_edit_that_changes_only_the_model_makes_a_version_that_says_so(client, test_keys):
    signal_id = create(client).json()["id"]
    edited = client.put(f"/api/signals/{signal_id}", json={**VALID, "model": "gpt-6.1-terra"}).json()
    assert (edited["model"], edited["version_number"]) == ("gpt-6.1-terra", 2)
    newest = client.get(f"/api/signals/{signal_id}/versions").json()[0]
    assert newest["changed"] == ["model"]


def test_edit_to_a_refused_model_makes_no_version(client, conn, test_keys):
    signal_id = create(client).json()["id"]
    key_check("OpenAI says no")
    r = client.put(f"/api/signals/{signal_id}", json={**VALID, "name": "Renamed", "model": "gpt-4o-mini"})
    assert (r.status_code, r.json()["detail"]) == (422, ["OpenAI says no"])
    assert versions(conn) == 1
    assert client.get(f"/api/signals/{signal_id}").json()["name"] == VALID["name"]   # rename not saved either


def test_edit_keeping_a_model_that_left_the_lists_still_saves(client, conn, test_keys):
    """A signal made on a model later dropped from prices.json keeps working: only a newly chosen
    model is checked."""
    signal = create(client, model="gpt-4o-mini").json()
    conn.execute("UPDATE signal_versions SET model = 'gpt-retired' WHERE id = %s", (signal["version_id"],))
    key_check(AssertionError("an unchanged model isn't re-checked"))
    r = client.put(f"/api/signals/{signal['id']}",
                   json={**VALID, "instruction": "New wording.", "model": "gpt-retired"})
    assert (r.status_code, r.json()["model"], r.json()["version_number"]) == (200, "gpt-retired", 2)


def test_run_judges_with_the_forms_model_not_the_default(client, conn, test_keys):
    laminar_id, _ = add_turn(conn, create(client).json()["version_id"])
    judge_fn = Mock(return_value=JudgeResult(findings=[], analysis="", raw_output="{}", judge_input="",
                                             dropped_findings=0, model="m", usage=Usage(1, 0, 1, 0.0)))
    app.dependency_overrides[get_judge] = lambda: judge_fn
    r = client.post("/api/test-run", json={"laminar_trace_id": laminar_id,
                                            "definition": {**VALID, "model": "gpt-6.1-terra"}})
    assert r.status_code == 200
    assert judge_fn.call_args.args[2].model == "gpt-6.1-terra"


def test_run_with_a_model_the_judge_cant_use_is_refused_before_judging(client, conn, test_keys):
    laminar_id, _ = add_turn(conn, create(client).json()["version_id"])
    app.dependency_overrides[get_judge] = fake_judge(AssertionError("the judge must not be called"))
    key_check(AssertionError("test run skips the key check: the run itself is the real check"))
    r = client.post("/api/test-run", json={"laminar_trace_id": laminar_id,
                                            "definition": {**VALID, "model": "gpt-3.5-turbo"}})
    assert r.status_code == 422 and "structured output" in r.json()["detail"][0]


def test_the_deployments_default_model_is_never_checked(client, test_keys, monkeypatch):
    """The form starts a new signal on the default; an operator's off-list default must save."""
    monkeypatch.setenv("JUDGE_DEFAULT_MODEL", "gpt-3.5-turbo")     # would fail check 2
    key_check(AssertionError("must not be called"))
    assert client.post("/api/models/check", json={"model": "gpt-3.5-turbo"}).json()["ok"] is True
    assert create(client, model="gpt-3.5-turbo").status_code == 201


def test_events_and_runs_say_which_model_judged_them_even_after_the_signal_changes_model(client, conn, test_keys):
    """The Model columns: each row keeps the model its own version asked for, so editing the signal's
    model doesn't rewrite older rows. OpenAI's exact (dated) model rides along for the tooltip;
    a failed run has none, but still shows what it asked for."""
    signal = create(client, model="gpt-6-luna").json()
    _, old_run = add_turn(conn, signal["version_id"], events=1, hours_ago=3)
    conn.execute("UPDATE signal_runs SET model = 'gpt-6-luna-2026-05-14' WHERE id = %s", (old_run,))
    edited = client.put(f"/api/signals/{signal['id']}", json={**VALID, "model": "gpt-6.2-sol"}).json()
    _, new_run = add_turn(conn, edited["version_id"], events=1, hours_ago=2)
    conn.execute("UPDATE signal_runs SET model = 'gpt-6.2-sol' WHERE id = %s", (new_run,))
    add_turn(conn, edited["version_id"], status="failed", error="timed out", hours_ago=1)

    events = client.get(f"/api/signals/{signal['id']}/events").json()["events"]
    assert [(e["version_number"], e["version_model"], e["model"]) for e in events] == [
        (2, "gpt-6.2-sol", "gpt-6.2-sol"), (1, "gpt-6-luna", "gpt-6-luna-2026-05-14")]
    runs = client.get(f"/api/signals/{signal['id']}/runs").json()["runs"]
    assert [(r["status"], r["version_model"], r["model"]) for r in runs] == [
        ("failed", "gpt-6.2-sol", None), ("done", "gpt-6.2-sol", "gpt-6.2-sol"),
        ("done", "gpt-6-luna", "gpt-6-luna-2026-05-14")]
