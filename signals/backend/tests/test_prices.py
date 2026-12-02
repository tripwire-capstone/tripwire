"""The shared price table (tripwire/llm/prices.py) and the judge's use of it."""

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from tripwire.clusterer.settings import DEFAULTS
from tripwire.llm import LLMBadOutput, prices
from tripwire.llm._openai import _parse_openai_response
from tripwire.llm.prices import as_of, price, rates_for
from tripwire.llm.refresh_prices import changes, filter_list

M = 1_000_000


def env_example_value(name):
    text = (Path(__file__).parent.parent / ".env.example").read_text()
    return re.search(rf"^#?\s*{name}=(\S+)", text, re.M)[1]


# ---------------------------------------------------------------- every model we use has a price

@pytest.mark.parametrize("model", [
    env_example_value("JUDGE_DEFAULT_MODEL"),   # judge
    DEFAULTS["SUMMARIZER_MODEL"][0],            # clusterer: summaries
    DEFAULTS["NAMING_MODEL"][0],                # clusterer: cluster names
    "text-embedding-3-small",                   # clusterer: embeddings (embed.EMBEDDING_MODEL)
])
def test_every_model_tripwire_uses_is_priced(model):
    assert rates_for(model) is not None, f"{model} has no price: refresh prices.json or add an override"


def test_embedding_model_name_matches_the_one_checked_above():
    from tripwire.clusterer.embed import EMBEDDING_MODEL
    assert EMBEDDING_MODEL == "text-embedding-3-small"


def test_price_file_says_when_it_was_fetched():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of())


# ---------------------------------------------------------------- the arithmetic

def test_known_base_rates_for_gpt_6_luna():
    # $0.10 input, $0.01 cached read, $0.125 cache write, $0.50 output per 1M (checked Nov 8 + Nov 30).
    # 100k tokens: under the 272k long-context threshold (1M tokens would be priced at that tier).
    n = 100_000
    assert price("gpt-6-luna", n, 0, 0, 0) == pytest.approx(0.010)
    assert price("gpt-6-luna", n, n, 0, 0) == pytest.approx(0.001)
    assert price("gpt-6-luna", n, 0, n, 0) == pytest.approx(0.0125)
    assert price("gpt-6-luna", 0, 0, 0, n) == pytest.approx(0.050)


def test_cached_tokens_are_part_of_input_tokens_not_extra():
    # 1000 input, 400 of them cached: 600 at the input rate + 400 at the cached rate
    assert price("gpt-6-luna", 1000, 400, 0, 0) == pytest.approx((600 * 0.10 + 400 * 0.01) / M)


def test_input_above_272k_tokens_prices_the_whole_request_at_the_long_context_rate():
    at_limit = price("gpt-6-luna", 272_000, 0, 0, 1000)
    above = price("gpt-6-luna", 272_001, 0, 0, 1000)
    assert at_limit == pytest.approx((272_000 * 0.10 + 1000 * 0.50) / M, abs=1e-6)   # $0.0277
    assert above == pytest.approx((272_001 * 0.20 + 1000 * 0.75) / M, abs=1e-6)      # $0.05515


def test_300k_token_trace_costs_twice_what_the_old_table_said():
    # 300,000 input + 1,000 output on gpt-6-luna. Whole request at long-context rates:
    #   300,000 x $0.20/M + 1,000 x $0.75/M = $0.06000 + $0.00075 = $0.06075
    # Tokens past 272k only would be $0.0333; ignoring tiers (the old table) $0.0305.
    assert price("gpt-6-luna", 300_000, 0, 0, 1_000) == pytest.approx(0.06075, abs=1e-6)


def test_cache_writes_are_part_of_input_tokens():
    # OpenAI's own example: input 15,000 = 12,000 cached reads + 3,000 cache writes (+ 0 plain)
    assert price("gpt-6-luna", 15_000, 12_000, 3_000, 0) == pytest.approx(
        (12_000 * 0.01 + 3_000 * 0.125) / M, abs=1e-6)


def test_embedding_has_no_output_rate_and_still_gets_a_price():
    assert price("text-embedding-3-small", M, 0, 0, 0) == pytest.approx(0.02)   # no long-context tier


def test_unknown_model_is_not_priced_never_zero_and_is_logged_once(caplog):
    prices._warned.discard("no-such-model")
    with caplog.at_level(logging.WARNING, logger="tripwire.llm.prices"):
        assert price("no-such-model", 100, 0, 0, 10) is None
        assert price("no-such-model", 100, 0, 0, 10) is None
    assert [r.getMessage() for r in caplog.records].count(
        "no price for model 'no-such-model': its calls are stored as 'not priced'") == 1


def test_dated_snapshot_name_is_not_guessed():
    # Callers pass the model they asked for; a snapshot name we never asked for isn't matched loosely.
    assert price("gpt-6-luna-2026-11-01", 100, 0, 0, 10) is None


def test_chat_model_with_no_output_rate_is_not_priced(monkeypatch):
    monkeypatch.setitem(prices.OVERRIDES, "half-priced", {"input_cost_per_token": 1e-6})
    assert price("half-priced", 100, 0, 0, 0) == pytest.approx(0.0001)
    assert price("half-priced", 100, 0, 0, 10) is None


def test_missing_cache_rate_falls_back_to_the_input_rate(monkeypatch):
    monkeypatch.setitem(prices.OVERRIDES, "no-cache-rates",
                        {"input_cost_per_token": 1e-6, "output_cost_per_token": 2e-6})
    assert price("no-cache-rates", 100, 100, 0, 0) == pytest.approx(0.0001)


def test_override_wins_over_the_list(monkeypatch):
    monkeypatch.setitem(prices.OVERRIDES, "gpt-6-luna",
                        {"input_cost_per_token": 1e-6, "output_cost_per_token": 0.0})
    assert price("gpt-6-luna", 100_000, 0, 0, 0) == pytest.approx(0.10)   # list says $0.01


# ---------------------------------------------------------------- the judge now prices its calls

def response(model_returned="gpt-6-luna-2026-11-01", status="completed", text='{"ok": true}',
             input_tokens=1000, cached=0, output_tokens=100):
    usage = SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens,
                            input_tokens_details=SimpleNamespace(cached_tokens=cached))
    return SimpleNamespace(model=model_returned, usage=usage, output=[], status=status,
                           output_text=text, incomplete_details=None, error=None)


def test_judge_call_is_priced_by_the_model_asked_for():
    parsed, usage = _parse_openai_response(response(), "gpt-6-luna")
    assert parsed == {"ok": True}
    assert usage.cost_usd == pytest.approx((1000 * 0.10 + 100 * 0.50) / M)


def test_judge_cached_tokens_use_the_cached_rate():
    _, usage = _parse_openai_response(response(cached=800), "gpt-6-luna")
    assert usage.cached_input_tokens == 800
    assert usage.cost_usd == pytest.approx((200 * 0.10 + 800 * 0.01 + 100 * 0.50) / M)


def test_judge_failure_after_a_paid_call_still_carries_its_cost():
    with pytest.raises(LLMBadOutput) as caught:
        _parse_openai_response(response(text="not json"), "gpt-6-luna")
    assert caught.value.usage.cost_usd == pytest.approx((1000 * 0.10 + 100 * 0.50) / M)


def test_judge_with_unpriced_model_reports_cost_none():
    _, usage = _parse_openai_response(response(), "no-such-model")
    assert usage.cost_usd is None and usage.input_tokens == 1000


# ---------------------------------------------------------------- the refresh script (no network)

def test_refresh_keeps_chosen_providers_and_standard_rates_only():
    raw = {
        "sample_spec": {"note": "not a model"},
        "gpt-x": {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
                  "output_cost_per_token": 2e-6, "input_cost_per_token_batches": 5e-7,
                  "input_cost_per_token_above_272k_tokens": 2e-6, "max_tokens": 100},
        "bedrock/x": {"litellm_provider": "bedrock", "input_cost_per_token": 1e-6},
        "free-thing": {"litellm_provider": "openai", "mode": "moderation"},
    }
    assert filter_list(raw) == {"gpt-x": {
        "litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
        "input_cost_per_token_above_272k_tokens": 2e-6, "output_cost_per_token": 2e-6}}


def test_refresh_reports_added_removed_and_repriced_models_by_provider():
    old = {"a": {"litellm_provider": "openai", "input_cost_per_token": 1},
           "b": {"litellm_provider": "openai", "input_cost_per_token": 1}}
    new = {"a": {"litellm_provider": "openai", "input_cost_per_token": 2},
           "c": {"litellm_provider": "gemini", "input_cost_per_token": 1}}
    assert changes(old, new) == ["gemini:", "  + c",
                                 "openai:", "  ~ a: input_cost_per_token: 1 -> 2", "  - b"]


def test_refresh_keeps_the_capability_fields_the_model_check_reads():
    raw = {"gpt-x": {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
                     "output_cost_per_token": 2e-6, "supports_response_schema": True,
                     "supported_endpoints": ["/v1/responses"], "max_input_tokens": 1000,
                     "max_output_tokens": 9000, "supports_vision": True, "supports_tool_choice": None}}
    kept = filter_list(raw)["gpt-x"]
    assert {k: kept[k] for k in ("supports_response_schema", "supported_endpoints",
                                 "max_input_tokens", "max_output_tokens")} == \
        {"supports_response_schema": True, "supported_endpoints": ["/v1/responses"],
         "max_input_tokens": 1000, "max_output_tokens": 9000}
    assert "supports_vision" not in kept


def test_a_field_the_source_leaves_out_stays_out():
    """Missing, not null: the model check refuses a model with no structured-output data."""
    raw = {"gpt-old": {"litellm_provider": "openai", "mode": "chat", "input_cost_per_token": 1e-6,
                       "output_cost_per_token": 2e-6, "supports_response_schema": None}}
    assert "supports_response_schema" not in filter_list(raw)["gpt-old"]
