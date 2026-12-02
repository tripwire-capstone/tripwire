"""Refresh prices.json from LiteLLM's community-maintained price list.

    python -m tripwire.llm.refresh_prices            (from signals/backend)

Downloads the list, keeps only the providers in PROVIDERS and the standard-tier rate fields
prices.py reads, writes prices.json, and prints what changed (grouped by provider) so the
update can be reviewed like any other diff. Nothing reads the list over the network at run
time: Tripwire only ever uses the copy committed to the repo.
"""

import json
import sys
from datetime import date

import httpx

from .prices import PRICES_FILE, RATES, TIER

SOURCE = ("https://raw.githubusercontent.com/BerriAI/litellm/main/"
          "model_prices_and_context_window.json")
PROVIDERS = ("openai", "anthropic", "gemini")   # major providers; Tripwire only calls OpenAI today
# What the model picker's check reads (tripwire/llm/models.py), kept when the source lists it.
CAPABILITIES = ("supports_response_schema", "supported_endpoints", "max_input_tokens", "max_output_tokens")


def keep_fields(entry):
    """The base rates plus long-context tiers (`..._above_Nk_tokens`), no batch/flex/priority,
    plus the capability fields the model check needs."""
    kept = {"litellm_provider": entry["litellm_provider"], "mode": entry.get("mode")}
    kept.update({name: entry[name] for name in CAPABILITIES if entry.get(name) is not None})
    tiers = {m[1] for m in map(TIER.match, entry) if m}
    for name in RATES:
        for key in [name] + [f"{name}_above_{t}k_tokens" for t in sorted(tiers, key=int)]:
            if key in entry:
                kept[key] = entry[key]
    return kept


def filter_list(raw):
    return {model: keep_fields(entry) for model, entry in sorted(raw.items())
            if isinstance(entry, dict) and entry.get("litellm_provider") in PROVIDERS
            and entry.get("input_cost_per_token") is not None}


def changes(old, new):
    """Lines describing added, removed and re-priced models, grouped by provider."""
    lines = {}
    for model in sorted(old.keys() | new.keys()):
        before, after = old.get(model), new.get(model)
        if before == after:
            continue
        provider = (after or before)["litellm_provider"]
        if before is None:
            text = f"  + {model}"
        elif after is None:
            text = f"  - {model}"
        else:
            diffs = [f"{k}: {before.get(k)} -> {after.get(k)}"
                     for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k)]
            text = f"  ~ {model}: " + "; ".join(diffs)
        lines.setdefault(provider, []).append(text)
    return [line for provider in sorted(lines) for line in [provider + ":"] + lines[provider]]


def main():
    response = httpx.get(SOURCE, timeout=60, follow_redirects=True)
    response.raise_for_status()
    new = filter_list(response.json())
    if not new:
        sys.exit("refusing to write an empty price list: did the source change format?")
    old = json.loads(PRICES_FILE.read_text())["models"] if PRICES_FILE.exists() else {}
    PRICES_FILE.write_text(json.dumps({
        "_meta": {"source": SOURCE, "fetched_at": date.today().isoformat(),
                  "providers": list(PROVIDERS), "license": "MIT (LiteLLM)"},
        "models": new,
    }, indent=1) + "\n")
    report = changes(old, new)
    print(f"wrote {PRICES_FILE.name}: {len(new)} models from {', '.join(PROVIDERS)}")
    print("\n".join(report) if report else "no price changes")


if __name__ == "__main__":
    main()
