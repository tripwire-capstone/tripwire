"""What one model call cost, in USD, worked out from its token counts.

Prices come from `prices.json`: a filtered copy of LiteLLM's community-maintained price list
(https://github.com/BerriAI/litellm, MIT), refreshed by hand with
`python -m tripwire.llm.refresh_prices` so every change shows up as a reviewed diff. `OVERRIDES`
below wins over the file, for a model the list lacks or gets wrong.

Rules:
  * A model we have no price for costs None ("not priced"), never 0, and is logged once.
  * Price by the model we ASKED for: providers may answer with a dated snapshot name.
  * Long-context pricing: when a request's input is above a model's threshold (e.g. 272k tokens),
    the WHOLE request is billed at that tier's rates, not just the tokens past the threshold.
    OpenAI's rule for GPT-5.4 and later: above 272K input tokens, input and cached input cost 2x
    and output 1.5x, for the full request (help.openai.com/en/articles/20001415, checked Nov 30).
  * The cost is worked out once, when the call happens, and stored on its row; changing the
    table later never rewrites history.
"""

import json
import logging
import re
from functools import cache
from pathlib import Path

log = logging.getLogger(__name__)

PRICES_FILE = Path(__file__).with_name("prices.json")

# USD per token; same keys as prices.json. Empty: every model we use is in LiteLLM's list (Nov 30).
OVERRIDES: dict[str, dict] = {}

RATES = ("input_cost_per_token", "cache_read_input_token_cost",
         "cache_creation_input_token_cost", "output_cost_per_token")
TIER = re.compile(r"^input_cost_per_token_above_(\d+)k_tokens$")

_warned: set[str] = set()


@cache
def _table():
    with PRICES_FILE.open() as f:
        return json.load(f)


def as_of():
    """The date prices.json was refreshed (for disclaimers), e.g. '2026-11-30'."""
    return _table()["_meta"]["fetched_at"]


def rates_for(model):
    """{rate name: USD per token} for `model`, or None if we have no price."""
    entry = OVERRIDES.get(model) or _table()["models"].get(model)
    if not entry or entry.get("input_cost_per_token") is None:
        return None
    return entry


def price(model, input_tokens, cached_tokens, cache_write_tokens, output_tokens):
    """USD for one call, rounded to 6 places, or None if the model isn't priced.

    `input_tokens` counts every input token, cached reads and cache writes included (as both
    OpenAI APIs report it), so the plain part is what's left after taking those out.
    """
    entry = rates_for(model)
    if entry is None:
        if model not in _warned:
            _warned.add(model)
            log.warning("no price for model %r: its calls are stored as 'not priced'", model)
        return None
    rate = _tier_rates(entry, input_tokens)
    if rate["output_cost_per_token"] is None:
        if output_tokens:
            return None     # a chat model with no output price: better unknown than too low
        rate["output_cost_per_token"] = 0.0     # embeddings: no output tokens, no output rate
    plain = input_tokens - cached_tokens - cache_write_tokens
    total = (plain * rate["input_cost_per_token"]
             + cached_tokens * rate["cache_read_input_token_cost"]
             + cache_write_tokens * rate["cache_creation_input_token_cost"]
             + output_tokens * rate["output_cost_per_token"])
    return round(total, 6)


def _tier_rates(entry, input_tokens):
    """The four rates that apply to a request of this size.

    Uses the highest threshold the input is above (`..._above_272k_tokens` = more than 272,000
    input tokens). A rate the tier doesn't list falls back to the base rate. A missing cache rate
    falls back to the plain input rate, so cached tokens are never priced at 0 by accident.
    """
    thresholds = [int(m[1]) for m in map(TIER.match, entry) if m and input_tokens > int(m[1]) * 1000]
    suffix = f"_above_{max(thresholds)}k_tokens" if thresholds else ""
    chosen = {name: entry.get(name + suffix, entry.get(name)) for name in RATES}
    for cache_rate in ("cache_read_input_token_cost", "cache_creation_input_token_cost"):
        if chosen[cache_rate] is None:
            chosen[cache_rate] = chosen["input_cost_per_token"]
    return chosen
