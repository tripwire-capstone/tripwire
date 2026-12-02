"""Which models a signal's judge may use: the picker's curated list, and the check for a typed-in one.

The judge calls OpenAI's Responses API with a strict json_schema output and up to 8,000 output
tokens (tripwire/judge/judge.py), so any OpenAI model that can do those works with no code change.
A typed-in model is confirmed WITHOUT a generation call, in this order (first failure wins):

  1. Priced: an OpenAI chat/responses model in prices.json (else its runs couldn't show a cost).
  2. Capable: LiteLLM's capability data, copied into prices.json by refresh_prices, says it supports
     structured output, lists the Responses endpoint (or lists no endpoints), and its output limit
     (when listed) fits the judge's retry. Missing structured-output data = refuse: a model we
     can't vouch for would otherwise fail every run, far from the form where it was chosen.
  3. Key access: `models.retrieve` with the project's OpenAI key, a free metadata call that
     generates nothing. Catches a model the key's project can't use, and a model OpenAI retired
     that's still in our hand-refreshed price list.

Curated models skip check 3 (a test keeps them passing 1-2), so picking one never waits on OpenAI.
"""

from dataclasses import dataclass

from openai import (APIConnectionError, APIStatusError, AuthenticationError, NotFoundError,
                    OpenAI, PermissionDeniedError)

from .prices import _table, rates_for

# The picker's list, cheapest first. Each must be priced and pass check 2 (tests/test_models.py).
CURATED = ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.2-astra")

JUDGE_MAX_OUTPUT_TOKENS = 8_000     # the judge's retry after a cut-off answer (judge.py)
RESPONSES_ENDPOINT = "/v1/responses"
KEY_CHECK_TIMEOUT = 10              # seconds; the form is waiting on it


class ModelCheckUnavailable(Exception):
    """OpenAI couldn't be asked (unreachable, timed out, or failing): try again later."""


@dataclass(frozen=True)
class ModelPrice:
    """USD per 1M tokens, as the picker shows them."""
    input_per_1m: float
    output_per_1m: float


def price_per_1m(model) -> ModelPrice | None:
    rates = rates_for(model)
    if rates is None or rates.get("output_cost_per_token") is None:
        return None
    return ModelPrice(round(rates["input_cost_per_token"] * 1e6, 4),
                      round(rates["output_cost_per_token"] * 1e6, 4))


def capability_problem(model) -> str | None:
    """Checks 1 and 2: why the judge can't use `model`, or None. Reads only prices.json."""
    entry = _table()["models"].get(model)
    if (entry is None or entry.get("litellm_provider") != "openai"
            or entry.get("mode") not in ("chat", "responses") or price_per_1m(model) is None):
        return (f"{model} isn't in Tripwire's price list of OpenAI chat models. Check the spelling "
                "(model IDs look like gpt-4o-mini), or pick one from the list.")
    if entry.get("supports_response_schema") is not True:
        return (f"Can't confirm that {model} supports structured output, which the judge needs. "
                "Pick another model.")
    endpoints = entry.get("supported_endpoints")
    if endpoints is not None and RESPONSES_ENDPOINT not in endpoints:
        return f"{model} doesn't support OpenAI's Responses API, which the judge uses. Pick another model."
    limit = entry.get("max_output_tokens")
    if limit is not None and limit < JUDGE_MAX_OUTPUT_TOKENS:
        return (f"{model} can write at most {limit:,} tokens per answer; the judge may need "
                f"{JUDGE_MAX_OUTPUT_TOKENS:,}. Pick another model.")
    return None


def key_access_problem(model, api_key) -> str | None:
    """Check 3: why the project's OpenAI key can't use `model`, or None.

    Raises ModelCheckUnavailable when OpenAI can't answer, so the caller can say "try again"
    instead of blaming the model.
    """
    try:
        with OpenAI(api_key=api_key, max_retries=1, timeout=KEY_CHECK_TIMEOUT) as client:
            client.models.retrieve(model)
    except NotFoundError:
        return (f"OpenAI says {model} doesn't exist or isn't available to this project's key. "
                "Pick another model.")
    except AuthenticationError:
        return "OpenAI rejected this project's key. Update it in Settings, then try again."
    except PermissionDeniedError:
        return f"This project's OpenAI key isn't allowed to use {model}. Pick another model."
    except (APIConnectionError, APIStatusError) as exc:    # unreachable, timeout, 429, 5xx
        raise ModelCheckUnavailable(str(exc)) from exc
    return None
